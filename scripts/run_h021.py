"""H-021 CCI9 A2 x PIT 가치/수급배제/RS60 x CoreRegime v2 Stage 1 IS 1-Run 러너."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pandas as pd
import structlog

from scripts.run_h017 import (
    _GateInputs,
    _gates,
    _json_safe,
    _round_or_none,
)
from scripts.run_h019 import _regime_trade_breakdown, _sortino_ratio
from scripts.step0_h016_flow_tiers import (
    DEFAULT_BENCH,
    DEFAULT_DART_QMJ,
    DEFAULT_FLOW_CACHE,
    DEFAULT_PIT_MCAP,
    DEFAULT_STOCKS_DIR,
)
from src.regime.core_regime import DEFAULT_CORE_REGIME_CONFIG
from src.research.allocator_validation import compute_residual_attribution
from src.research.flow_tier_signals import IS_END, IS_START
from src.research.g0_checks import (
    cost_double_count_ok,
    reentry_gap_ok,
    state_integrity_ok,
)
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
from src.research.h021_signals import (
    H021_CCI_CONFIRM_LEVEL,
    H021_CCI_LEVEL,
    H021_DEFAULT_CONFIG,
    H021_SELL_TAX,
    H021UniverseData,
    check_h021_prefix_invariance,
    load_h021_universe_data,
)
from src.research.validation_v2 import (
    append_experiment_ledger,
    count_ledger_trials,
    deflated_sharpe_ratio,
    evaluate_block_wfo,
)

HYPOTHESIS_ID = "H-021"
ARM_NAME = "h021_krx_top150_value_flow_rsi2_cci9_a2_single100"
DEFAULT_OUT_MD = Path("docs/research/h021-is-20261218.md")
DEFAULT_OUT_JSON = Path("docs/research/h021-is-20261218.json")
DEFAULT_LEDGER = Path("docs/research/experiment_ledger.jsonl")
G0_CASH_TOL = 1e-6

JITTER_CONFIGS_H021: tuple[H017Config, ...] = (
    H017Config(w_max=0.34, entry_mode="single_100", k_sl=2.50),
    H017Config(w_max=0.34, entry_mode="single_100", k_tp1=2.00),
    H017Config(w_max=0.34, entry_mode="single_100", k_trail=2.50),
    H017Config(w_max=0.34, entry_mode="single_100", k_arm=1.50),
)

logger = structlog.get_logger(__name__)


def _git_commit() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL
        )
        return out.decode("utf-8").strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1_048_576), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run H-021 Stage 1 IS validation")
    parser.add_argument("--bench-file", type=Path, default=DEFAULT_BENCH)
    parser.add_argument("--stocks-dir", type=Path, default=DEFAULT_STOCKS_DIR)
    parser.add_argument("--flow-cache", type=Path, default=DEFAULT_FLOW_CACHE)
    parser.add_argument("--pit-mcap", type=Path, default=DEFAULT_PIT_MCAP)
    parser.add_argument("--dart-qmj", type=Path, default=DEFAULT_DART_QMJ)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--allow-oos", action="store_true")
    return parser.parse_args(argv)


def _verify_execution_g0_h021(
    port: PortfolioRunResult, cfg: H017Config, codes: Sequence[str]
) -> dict[str, tuple[bool, str]]:
    """H-021 전 종목 대상 G0 3종(상태·비용 이중계상·재진입 락아웃)을 검증한다."""
    eq_vals = [float(val) for val in port.equity.to_numpy(dtype=float)]
    state_ok, state_reason = state_integrity_ok(
        eq_vals, port.total_cash, port.invested, tol=G0_CASH_TOL
    )
    if state_ok and any(val < -G0_CASH_TOL for val in port.available_cash):
        state_ok = False
        state_reason = "negative_available_cash"
    if state_ok and any(val < -G0_CASH_TOL for val in port.reserved_cash):
        state_ok = False
        state_reason = "negative_reserved_cash"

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

    reentry_ok = True
    reentry_reason = "ok"
    for code in codes:
        ok_stop, reason_stop = reentry_gap_ok(
            port.stop_exit_fill_positions_by_code.get(code, ()),
            port.entry_signal_positions_by_code.get(code, ()),
            min_gap_bars=cfg.stop_lockout_bars,
        )
        if not ok_stop:
            reentry_ok = False
            reentry_reason = f"{code}:stop:{reason_stop}"
            break
        ok_all, reason_all = reentry_gap_ok(
            port.exit_fill_positions_by_code.get(code, ()),
            port.entry_signal_positions_by_code.get(code, ()),
            min_gap_bars=cfg.profit_lockout_bars,
        )
        if not ok_all:
            reentry_ok = False
            reentry_reason = f"{code}:all:{reason_all}"
            break

    return {
        "state_integrity_ok": (state_ok, state_reason),
        "cost_double_count_ok": (cost_ok, cost_reason),
        "reentry_gap_ok": (reentry_ok, reentry_reason),
    }


def _write_reports(
    args: argparse.Namespace,
    payload: dict[str, Any],
    base: PortfolioRunResult,
    stressed: PortfolioRunResult,
    meta: dict[str, Any],
) -> None:
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(
        json.dumps(_json_safe(payload), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    attribution = meta["attribution"]
    alpha_ann = attribution.get("alpha_annualized")
    alpha_t = attribution.get("alpha_t_stat")
    bd = payload["regime_breakdown"]
    md_lines = [
        f"# {HYPOTHESIS_ID} Stage 1 IS 검증 리포트 ({IS_START.isoformat()} ~ {IS_END.isoformat()})",
        "",
        "- Mode: `is_only` (`CCI9 A2` + `B/P` + `flow20` 배제 + `RSI2 ratio` + "
        "`CoreRegime v2` + `single_100`)",
        f"- Stage 1 Passed: `{meta['stage1_passed']}`",
        "- Stage 2 Passed: `False` (`oos_not_evaluated`)",
        f"- n_trials: `{meta['n_trials']}`",
        f"- DSR: `{meta['dsr']:.4f}`",
        f"- Git Commit: `{meta['git_commit']}`",
        f"- G0: `{payload['g0']}`",
        "",
        "## 1. 핵심 성과 (`cost_1x 0.68%` vs `cost_2x 1.36%`)",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Net Return (%) | {base.summary.net_return_pct:.2f} |",
        f"| CAGR (%) | {base.summary.cagr_pct:.2f} |",
        f"| Sharpe (summary / raw) | {base.summary.sharpe_ratio:.2f} / {meta['raw_sharpe']:.4f} |",
        (
            f"| Sortino / Profit Factor | {payload['summary']['sortino_ratio']} / "
            f"{payload['summary']['profit_factor']} |"
        ),
        f"| MDD (%) | {base.summary.max_drawdown_pct:.2f} |",
        (
            f"| Total Trades / Hit Ratio | {base.summary.total_trades} / "
            f"{base.summary.hit_ratio_pct:.1f}% |"
        ),
        (
            f"| Avg Hold Days / Fees (KRW) | {base.summary.avg_hold_days:.1f} / "
            f"{base.summary.total_fees_krw} |"
        ),
        (
            f"| Cost 2x Net (%) / Sharpe | {stressed.summary.net_return_pct:.2f} / "
            f"{stressed.summary.sharpe_ratio:.2f} |"
        ),
        f"| Trend Spread (20d) | {meta['spread'] * 100.0:+.4f}% (n={meta['n_sig']}) |",
        (
            f"| Placebo (raw Sharpe) | strat {meta['raw_sharpe']:.4f} "
            f"vs max {meta['placebo_max']:.4f} |"
        ),
        f"| Alpha ann / t (`102110`) | {alpha_ann} / {alpha_t} |",
        f"| Block WFO | {meta['wfo_ratio']:.4f} ({meta['wfo_pos']}/{meta['wfo_n']}) |",
        "",
        "## 2. `CoreRegime v2` 장세별 분해표",
        "",
        "| 장세 | 거래 수 | 승률 (%) | 평균 수익 (%) | 장세 구간 Sharpe |",
        "|---|---:|---:|---:|---:|",
        (
            f"| `NORMAL_TREND` | {bd['NORMAL_TREND']['trades']} | "
            f"{bd['NORMAL_TREND']['win_rate_pct']} | "
            f"{bd['NORMAL_TREND']['avg_return_pct']:+.2f} | "
            f"{bd['NORMAL_TREND']['regime_sharpe']} |"
        ),
        (
            f"| `NORMAL_RANGE` | {bd['NORMAL_RANGE']['trades']} | "
            f"{bd['NORMAL_RANGE']['win_rate_pct']} | "
            f"{bd['NORMAL_RANGE']['avg_return_pct']:+.2f} | "
            f"{bd['NORMAL_RANGE']['regime_sharpe']} |"
        ),
        "",
        "## 3. 게이트 · 종료 사유 · 진단",
        "",
        f"- Gates: `{meta['gates']}`",
        f"- Failures: `{meta['failures']}`",
        f"- Jitters: `{meta['jitter_rets']}`",
        f"- Exit Reasons (Trades): `{payload['exit_reason_counts']}`",
        f"- Diagnostics: `{base.diagnostics}`",
    ]
    args.out_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")


def _check_prefix_invariance(universe: H021UniverseData) -> tuple[bool, str]:
    return check_h021_prefix_invariance(universe.features)


def main(argv: Sequence[str] | None = None) -> None:  # noqa: PLR0915
    """H-021 Stage 1 IS 1회 실행 및 실험 원장 1행 기록."""
    args = _parse_args(argv)
    if args.allow_oos:
        raise SystemExit("H-021 OOS execution is sealed until Stage 1 PASS")
    if args.ledger.exists():
        for line in args.ledger.read_text(encoding="utf-8").splitlines():
            if line.strip() and json.loads(line).get("hypothesis_id") == HYPOTHESIS_ID:
                raise SystemExit("H-021 already evaluated in ledger")

    start_ts, end_ts = pd.Timestamp(IS_START), pd.Timestamp(IS_END)
    cfg = H021_DEFAULT_CONFIG
    cost = H017Cost(commission=COMMISSION, slippage=SLIPPAGE, sell_tax=H021_SELL_TAX)
    cost_2x = H017Cost(
        commission=COMMISSION * 2.0, slippage=SLIPPAGE * 2.0, sell_tax=H021_SELL_TAX * 2.0
    )
    universe = load_h021_universe_data(
        bench_file=args.bench_file,
        pit_mcap=args.pit_mcap,
        dart_qmj=args.dart_qmj,
        stocks_dir=args.stocks_dir,
        flow_cache=args.flow_cache,
        cfg=cfg,
    )
    bench_df = universe.bench
    inds = universe.inds
    signals = universe.signals
    codes = tuple(sorted(inds))

    g0: dict[str, tuple[bool, str]] = {
        "prefix_invariance_ok": _check_prefix_invariance(universe),
    }
    if not g0["prefix_invariance_ok"][0]:
        raise SystemExit(f"G0 prefix failed: {g0['prefix_invariance_ok']}")

    base_spec = RunSpec(cost=cost, cfg=cfg, start=start_ts, end=end_ts, starting_capital=CAPITAL)
    base = run_portfolio(inds, signals, bench_df, base_spec)
    g0.update(_verify_execution_g0_h021(base, cfg, codes))
    broken = {k: v for k, v in g0.items() if not v[0]}
    if broken:
        raise SystemExit(f"G0 execution invariant failed: {broken}")

    stressed = run_portfolio(
        inds,
        signals,
        bench_df,
        RunSpec(cost=cost_2x, cfg=cfg, start=start_ts, end=end_ts),
    )
    jitter_rets: list[float] = []
    jitter_sharpes: list[float] = []
    for jcfg in JITTER_CONFIGS_H021:
        j_port = run_portfolio(
            inds,
            signals,
            bench_df,
            RunSpec(cost=cost, cfg=jcfg, start=start_ts, end=end_ts),
        )
        jitter_rets.append(j_port.summary.net_return_pct)
        jitter_sharpes.append(j_port.summary.sharpe_ratio)

    placebo_max = max(
        raw_sharpe(
            run_portfolio(
                inds, placebo_masks(inds, signals, s, (start_ts, end_ts)), bench_df, base_spec
            ).equity_curve
        )
        for s in PLACEBO_SEEDS
    )
    raw_sharpe_val = raw_sharpe(base.equity_curve)
    spread, n_sig, n_inactive = g1_trend_spread(inds, signals, start=start_ts, end=end_ts)
    attribution = compute_residual_attribution(
        base.equity_curve, bench_df, start=IS_START, end=IS_END
    )
    wfo = evaluate_block_wfo(base.equity_curve, block_days=BLOCK_DAYS, purge_days=PURGE_DAYS)
    gates, failures = _gates(
        _GateInputs(
            summary=base.summary,
            raw_sharpe_val=raw_sharpe_val,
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
                "sell_tax": H021_SELL_TAX,
                "cci_level": H021_CCI_LEVEL,
                "cci_confirm": H021_CCI_CONFIRM_LEVEL,
                "filters": "bp60_flow20ex80_rsi2ratio50_trend_regime_exp60",
                "core_regime": DEFAULT_CORE_REGIME_CONFIG.stress_min_hv20,
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    data_manifest = {
        "pit_mcap_sha256": _sha256_file(args.pit_mcap),
        "dart_qmj_sha256": _sha256_file(args.dart_qmj),
    }

    bench_dates = [pd.Timestamp(ts).date() for ts in bench_df.index]
    breakdown = _regime_trade_breakdown(base, bench_dates, universe.regime_by_day)
    exit_counts = dict(Counter(tr.exit_reason.value for tr in base.trades))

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
        "data_manifest_sha256": data_manifest,
        "candidate_codes": universe.candidate_codes,
        "universe_snapshot_count": universe.universe_snapshot_count,
        "raw_signal_count": int(sum(int(v.sum()) for v in signals.values())),
        "g0": {k: ok for k, (ok, _) in g0.items()},
        "summary": {
            "net_return_pct": base.summary.net_return_pct,
            "cagr_pct": base.summary.cagr_pct,
            "sharpe_ratio": base.summary.sharpe_ratio,
            "raw_sharpe": _round_or_none(raw_sharpe_val, 4),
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
        "regime_breakdown": breakdown,
        "exit_reason_counts": exit_counts,
        "diagnostics": base.diagnostics,
    }
    meta = {
        "stage1_passed": stage1_passed,
        "n_trials": n_trials,
        "dsr": dsr,
        "git_commit": git_commit,
        "raw_sharpe": raw_sharpe_val,
        "spread": spread,
        "n_sig": n_sig,
        "placebo_max": placebo_max,
        "attribution": attribution,
        "wfo_ratio": float(wfo.positive_ratio),
        "wfo_pos": int(wfo.positive_blocks),
        "wfo_n": int(wfo.blocks_evaluated),
        "gates": gates,
        "failures": failures,
        "jitter_rets": jitter_rets,
    }
    _write_reports(args, payload, base, stressed, meta)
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
    logger.info(
        "h021_complete",
        stage1=stage1_passed,
        n_trials=n_trials,
        sharpe=base.summary.sharpe_ratio,
        net_return_pct=base.summary.net_return_pct,
        mdd=base.summary.max_drawdown_pct,
        failures=failures,
    )


if __name__ == "__main__":
    main(sys.argv[1:])
