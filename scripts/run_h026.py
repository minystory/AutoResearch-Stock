"""H-026 sector ETF CCI9 A2 breadth + 069500 trend/ADTV Stage 1 IS runner."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import pandas as pd
import structlog

from scripts.run_h017 import _GateInputs, _gates, _json_safe, _round_or_none
from scripts.run_h019 import _regime_trade_breakdown, _sortino_ratio
from src.regime.core_regime import evaluate_series
from src.research.allocator_validation import compute_residual_attribution
from src.research.flow_tier_signals import IS_END, IS_START
from src.research.g0_checks import cost_double_count_ok, reentry_gap_ok, state_integrity_ok
from src.research.h017_core import (
    BLOCK_DAYS,
    CAPITAL,
    COMMISSION,
    PLACEBO_SEEDS,
    PURGE_DAYS,
    SLIPPAGE,
    H017Config,
    H017Cost,
    PortfolioRunResult,
    RunSpec,
    g1_trend_spread,
    placebo_masks,
    raw_sharpe,
    run_portfolio,
    strategy_fingerprint,
)
from src.research.h026_signals import (
    H026_ARM_NAME,
    H026_BENCH_CODE,
    H026_BREADTH_MIN,
    H026_CCI_CONFIRM_LEVEL,
    H026_CCI_LEVEL,
    H026_CCI_PERIOD,
    H026_DEFAULT_CONFIG,
    H026_HYPOTHESIS_ID,
    H026_MA_TREND,
    H026_MIN_ADTV,
    H026_MIN_HISTORY_BARS,
    H026_SECTOR_CODES,
    H026_SELL_TAX,
    H026_TRADE_CODE,
    check_h026_prefix_invariance,
    load_h026_universe_data,
)
from src.research.validation_v2 import (
    append_experiment_ledger,
    count_ledger_trials,
    deflated_sharpe_ratio,
    evaluate_block_wfo,
)

HYPOTHESIS_ID = H026_HYPOTHESIS_ID
ARM_NAME = H026_ARM_NAME
DEFAULT_SECTOR_DIR = Path("data/shared_cache/krx_etf_h024_is")
DEFAULT_TRADE_FILE = DEFAULT_SECTOR_DIR / "069500.pkl"
DEFAULT_BENCH_FILE = Path("data/shared_cache/krx_etf/102110.pkl")
DEFAULT_OUT_MD = Path("docs/research/h026-is-20261220.md")
DEFAULT_OUT_JSON = Path("docs/research/h026-is-20261220.json")
DEFAULT_LEDGER = Path("docs/research/experiment_ledger.jsonl")
G0_CASH_TOL = 1e-6

JITTER_CONFIGS_H026: tuple[H017Config, ...] = (
    H017Config(w_max=0.50, entry_mode="single_100", k_sl=2.50),
    H017Config(w_max=0.50, entry_mode="single_100", k_tp1=2.00),
    H017Config(w_max=0.50, entry_mode="single_100", k_trail=2.50),
    H017Config(w_max=0.50, entry_mode="single_100", k_arm=1.50),
)
logger = structlog.get_logger(__name__)


def _git_commit() -> str:
    try:
        return (
            subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL
            )
            .decode("utf-8")
            .strip()
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1_048_576), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run H-026 Stage 1 IS validation")
    parser.add_argument("--sector-dir", type=Path, default=DEFAULT_SECTOR_DIR)
    parser.add_argument("--trade-file", type=Path, default=DEFAULT_TRADE_FILE)
    parser.add_argument("--bench-file", type=Path, default=DEFAULT_BENCH_FILE)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--allow-oos", action="store_true")
    return parser.parse_args(argv)


def _verify_execution_g0(port: PortfolioRunResult, cfg: H017Config) -> dict[str, tuple[bool, str]]:
    eq_vals = [float(val) for val in port.equity.to_numpy(dtype=float)]
    state_ok, state_reason = state_integrity_ok(
        eq_vals, port.total_cash, port.invested, tol=G0_CASH_TOL
    )
    if state_ok and any(val < -G0_CASH_TOL for val in port.available_cash):
        state_ok, state_reason = False, "negative_available_cash"
    if state_ok and any(val < -G0_CASH_TOL for val in port.reserved_cash):
        state_ok, state_reason = False, "negative_reserved_cash"
    cost_ok, cost_reason = cost_double_count_ok(port.cost_counts)
    if cost_ok:
        fifo_qty = sum(lot.qty for lot in port.fifo_lots)
        if port.diagnostics.get("stale", 0) == 0 and (
            port.total_buy_qty != port.total_sell_qty or port.total_buy_qty != fifo_qty
        ):
            cost_ok = False
            cost_reason = (
                f"qty_mismatch:buy={port.total_buy_qty},sell={port.total_sell_qty},fifo={fifo_qty}"
            )
    reentry_ok, reentry_reason = True, "ok"
    code = H026_TRADE_CODE
    ok_stop, reason_stop = reentry_gap_ok(
        port.stop_exit_fill_positions_by_code.get(code, ()),
        port.entry_signal_positions_by_code.get(code, ()),
        min_gap_bars=cfg.stop_lockout_bars,
    )
    if not ok_stop:
        reentry_ok, reentry_reason = False, f"{code}:stop:{reason_stop}"
    if reentry_ok:
        ok_all, reason_all = reentry_gap_ok(
            port.exit_fill_positions_by_code.get(code, ()),
            port.entry_signal_positions_by_code.get(code, ()),
            min_gap_bars=cfg.profit_lockout_bars,
        )
        if not ok_all:
            reentry_ok, reentry_reason = False, f"{code}:all:{reason_all}"
    return {
        "state_integrity_ok": (state_ok, state_reason),
        "cost_double_count_ok": (cost_ok, cost_reason),
        "reentry_gap_ok": (reentry_ok, reentry_reason),
    }


def main(argv: Sequence[str] | None = None) -> None:
    args = _parse_args(argv)
    if args.allow_oos:
        raise SystemExit("H-026 OOS execution is sealed until Stage 1 PASS")
    if args.ledger.exists():
        for line in args.ledger.read_text(encoding="utf-8").splitlines():
            if line.strip() and json.loads(line).get("hypothesis_id") == HYPOTHESIS_ID:
                raise SystemExit("H-026 already evaluated in ledger")
    start_ts, end_ts = pd.Timestamp(IS_START), pd.Timestamp(IS_END)
    cfg = H026_DEFAULT_CONFIG
    cost = H017Cost(commission=COMMISSION, slippage=SLIPPAGE, sell_tax=H026_SELL_TAX)
    cost_2x = H017Cost(
        commission=COMMISSION * 2.0, slippage=SLIPPAGE * 2.0, sell_tax=H026_SELL_TAX
    )
    sector_paths = {code: args.sector_dir / f"{code}.pkl" for code in H026_SECTOR_CODES}
    paths = {
        f"BENCH_{H026_BENCH_CODE}": args.bench_file,
        f"TRADE_{H026_TRADE_CODE}": args.trade_file,
        **{f"SECTOR_{code}": path for code, path in sector_paths.items()},
    }
    universe = load_h026_universe_data(
        trade_path=args.trade_file,
        bench_path=args.bench_file,
        sector_paths=sector_paths,
        cfg=cfg,
    )
    g0: dict[str, tuple[bool, str]] = {
        "prefix_invariance_ok": check_h026_prefix_invariance(
            universe.trade, universe.sector_frames, cfg
        )
    }
    if not g0["prefix_invariance_ok"][0]:
        raise SystemExit(f"G0 prefix failed: {g0['prefix_invariance_ok']}")
    base_spec = RunSpec(
        cost=cost, cfg=cfg, start=start_ts, end=end_ts, starting_capital=CAPITAL
    )
    base = run_portfolio(universe.inds, universe.signals, universe.bench, base_spec)
    g0.update(_verify_execution_g0(base, cfg))
    broken = {k: v for k, v in g0.items() if not v[0]}
    if broken:
        raise SystemExit(f"G0 execution invariant failed: {broken}")
    stressed = run_portfolio(
        universe.inds,
        universe.signals,
        universe.bench,
        RunSpec(cost=cost_2x, cfg=cfg, start=start_ts, end=end_ts),
    )
    jitter_rets, jitter_sharpes = [], []
    for jcfg in JITTER_CONFIGS_H026:
        jp = run_portfolio(
            universe.inds,
            universe.signals,
            universe.bench,
            RunSpec(cost=cost, cfg=jcfg, start=start_ts, end=end_ts),
        )
        jitter_rets.append(jp.summary.net_return_pct)
        jitter_sharpes.append(jp.summary.sharpe_ratio)
    placebo_max = max(
        raw_sharpe(
            run_portfolio(
                universe.inds,
                placebo_masks(universe.inds, universe.signals, s, (start_ts, end_ts)),
                universe.bench,
                base_spec,
            ).equity_curve
        )
        for s in PLACEBO_SEEDS
    )
    raw_sr = raw_sharpe(base.equity_curve)
    spread, n_sig, n_inactive = g1_trend_spread(
        universe.inds, universe.signals, start=start_ts, end=end_ts
    )
    attribution = compute_residual_attribution(
        base.equity_curve, universe.bench, start=IS_START, end=IS_END
    )
    wfo = evaluate_block_wfo(base.equity_curve, block_days=BLOCK_DAYS, purge_days=PURGE_DAYS)
    gates, failures = _gates(
        _GateInputs(
            summary=base.summary,
            raw_sharpe_val=raw_sr,
            spread=spread,
            stressed_ret=stressed.summary.net_return_pct,
            jitter_rets=jitter_rets,
            jitter_sharpes=jitter_sharpes,
            placebo_max=placebo_max,
            attribution=attribution,
            wfo_ratio=float(wfo.positive_ratio),
        )
    )
    stage1_passed = not failures
    returns = base.equity_curve["equity"].astype(float).pct_change().dropna().tolist()
    n_trials = count_ledger_trials(args.ledger) + 1
    dsr = deflated_sharpe_ratio(returns, n_trials)
    git_commit = _git_commit()
    strat_fp = strategy_fingerprint(cfg)
    cfg_fp = hashlib.sha256(
        json.dumps(
            {
                "hypothesis": HYPOTHESIS_ID,
                "strategy_fp": strat_fp,
                "sell_tax": H026_SELL_TAX,
                "cci_period": H026_CCI_PERIOD,
                "cci_level": H026_CCI_LEVEL,
                "cci_confirm": H026_CCI_CONFIRM_LEVEL,
                "breadth_min": H026_BREADTH_MIN,
                "ma_trend": H026_MA_TREND,
                "min_adtv": H026_MIN_ADTV,
                "min_history_bars": H026_MIN_HISTORY_BARS,
                "trade_code": H026_TRADE_CODE,
                "bench_code": H026_BENCH_CODE,
                "sector_codes": list(H026_SECTOR_CODES),
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    manifests = {k: _sha256_file(v) for k, v in paths.items()}
    snaps = evaluate_series(universe.bench)
    regime_by_day = {s.asof: s.state.value for s in snaps}
    payload = {
        "hypothesis_id": HYPOTHESIS_ID,
        "arm_name": ARM_NAME,
        "mode": "is_only",
        "start": IS_START.isoformat(),
        "end": IS_END.isoformat(),
        "stage1_passed": stage1_passed,
        "stage2_passed": False,
        "not_tested": ["oos_not_evaluated"],
        "n_trials": n_trials,
        "dsr": round(dsr, 4),
        "git_commit": git_commit,
        "config_fingerprint": cfg_fp,
        "strategy_fingerprint": strat_fp,
        "data_manifest_sha256": manifests,
        "sector_etf_count": universe.sector_count,
        "raw_signal_count": int(sum(int(v.sum()) for v in universe.signals.values())),
        "g0": {k: ok for k, (ok, _) in g0.items()},
        "summary": {
            "net_return_pct": base.summary.net_return_pct,
            "cagr_pct": base.summary.cagr_pct,
            "sharpe_ratio": base.summary.sharpe_ratio,
            "raw_sharpe": _round_or_none(raw_sr, 4),
            "sortino_ratio": _round_or_none(_sortino_ratio(base.equity_curve), 2),
            "profit_factor": _round_or_none(base.summary.profit_factor, 2),
            "max_drawdown_pct": base.summary.max_drawdown_pct,
            "total_trades": base.summary.total_trades,
            "hit_ratio_pct": base.summary.hit_ratio_pct,
            "avg_hold_days": base.summary.avg_hold_days,
            "total_fees_krw": base.summary.total_fees_krw,
        },
        "gates": gates,
        "failures": failures,
        "spread_20d_pct": _round_or_none(spread * 100.0, 4),
        "n_sig": n_sig,
        "n_inactive": n_inactive,
        "cost_2x_net_pct": stressed.summary.net_return_pct,
        "cost_2x_sharpe": stressed.summary.sharpe_ratio,
        "jitter_rets": jitter_rets,
        "placebo_max_raw_sharpe": _round_or_none(placebo_max, 4),
        "attribution": attribution,
        "wfo_pos": int(wfo.positive_blocks),
        "wfo_n": int(wfo.blocks_evaluated),
        "wfo_ratio": round(float(wfo.positive_ratio), 4),
        "regime_breakdown": _regime_trade_breakdown(
            base,
            [pd.Timestamp(ts).date() for ts in universe.bench.index],
            regime_by_day,
        ),
        "exit_reason_counts": dict(Counter(tr.exit_reason.value for tr in base.trades)),
        "diagnostics": base.diagnostics,
    }
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(
        json.dumps(_json_safe(payload), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    md = [
        f"# {HYPOTHESIS_ID} Stage 1 IS 검증 리포트 ({IS_START.isoformat()} ~ {IS_END.isoformat()})",
        "",
        "- Mode: `is_only` (`sector 21-ETF CCI9 A2 breadth >= 1` + "
        "`069500 MA120/ADTV20` + `single_100` + 2단 ATR)",
        f"- Stage 1 Passed: `{stage1_passed}`",
        "- Stage 2 Passed: `False` (`oos_not_evaluated`)",
        f"- n_trials: `{n_trials}`",
        f"- DSR: `{dsr:.4f}`",
        f"- Git Commit: `{git_commit}`",
        f"- G0: `{payload['g0']}`",
        "",
        "## 1. 핵심 성과",
        "| Metric | Value |",
        "|---|---|",
        f"| Net Return (%) | {base.summary.net_return_pct:.2f} |",
        f"| CAGR (%) | {base.summary.cagr_pct:.2f} |",
        f"| Sharpe (summary / raw) | {base.summary.sharpe_ratio:.2f} / {raw_sr:.4f} |",
        f"| MDD (%) | {base.summary.max_drawdown_pct:.2f} |",
        (
            f"| Trades / Hit / Fees | {base.summary.total_trades} / "
            f"{base.summary.hit_ratio_pct:.1f}% / {base.summary.total_fees_krw} |"
        ),
        (
            f"| Cost 2x Net / Sharpe | {stressed.summary.net_return_pct:.2f} / "
            f"{stressed.summary.sharpe_ratio:.2f} |"
        ),
        f"| Trend Spread (20d) | {spread * 100.0:+.4f}% (n={n_sig}) |",
        f"| Placebo raw Sharpe | strat {raw_sr:.4f} vs max {placebo_max:.4f} |",
        (
            f"| Alpha ann / t (`102110`) | {attribution.get('alpha_annualized')} / "
            f"{attribution.get('alpha_t_stat')} |"
        ),
        f"| Block WFO | {wfo.positive_ratio:.4f} ({wfo.positive_blocks}/{wfo.blocks_evaluated}) |",
        "",
        f"- Gates: `{gates}`",
        f"- Failures: `{failures}`",
        f"- Jitters: `{jitter_rets}`",
        f"- Exit Reasons: `{payload['exit_reason_counts']}`",
    ]
    args.out_md.write_text("\n".join(md) + "\n", encoding="utf-8")
    append_experiment_ledger(
        args.ledger,
        {
            "hypothesis_id": HYPOTHESIS_ID,
            "arm_name": ARM_NAME,
            "mode": "is_only",
            "stage1_passed": stage1_passed,
            "stage2_passed": False,
            "n_trials": n_trials,
            "dsr": round(dsr, 4),
            "net_return_pct": base.summary.net_return_pct,
            "sharpe_ratio": base.summary.sharpe_ratio,
            "max_drawdown_pct": base.summary.max_drawdown_pct,
            "total_trades": base.summary.total_trades,
            "alpha_t_stat": attribution.get("alpha_t_stat"),
            "wfo_ratio": round(float(wfo.positive_ratio), 4),
            "failures": failures,
            "git_commit": git_commit,
            "config_fingerprint": cfg_fp,
        },
    )
    logger.info("h026_complete", stage1=stage1_passed, n_trials=n_trials, failures=failures)


if __name__ == "__main__":
    main(sys.argv[1:])
