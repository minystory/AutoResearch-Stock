"""H-018 KRX Top-100 Donchian 60일 + CoreRegime v2 + 40/30/30 Stage 1 러너."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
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
    _verify_execution_g0,
)
from scripts.step0_h016_flow_tiers import (
    DEFAULT_BENCH,
    DEFAULT_DART_QMJ,
    DEFAULT_FLOW_CACHE,
    DEFAULT_PIT_MCAP,
    DEFAULT_STOCKS_DIR,
    _load_is_sealed_ohlcv,
    _load_universe_panels,
)
from src.collector.dart_qmj_pit import load_qmj_pit_records
from src.regime.core_regime import DEFAULT_CORE_REGIME_CONFIG
from src.research.allocator_validation import compute_residual_attribution
from src.research.flow_tier_signals import IS_END, IS_START, index_qmj_by_code
from src.research.g0_checks import prefix_invariance_ok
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
    compute_signal_series,
    g1_trend_spread,
    placebo_masks,
    prefix_cuts,
    raw_sharpe,
    run_portfolio,
    strategy_fingerprint,
)
from src.research.h018_signals import (
    H018_DEFAULT_CONFIG,
    H018_SELL_TAX,
    H018SignalContext,
    build_h018_indicators_and_signals,
)
from src.research.validation_v2 import (
    append_experiment_ledger,
    count_ledger_trials,
    deflated_sharpe_ratio,
    evaluate_block_wfo,
)

HYPOTHESIS_ID = "H-018"
ARM_NAME = "h018_krx_top100_don60_regime_split_atr"
DEFAULT_OUT_MD = Path("docs/research/h018-is-20261218.md")
DEFAULT_OUT_JSON = Path("docs/research/h018-is-20261218.json")
DEFAULT_LEDGER = Path("docs/research/experiment_ledger.jsonl")

JITTER_CONFIGS_H018: tuple[H017Config, ...] = (
    H017Config(donchian_window=60, w_max=0.25, k_buy1=0.50, k_buy2=1.00),
    H017Config(donchian_window=60, w_max=0.25, k_sl=2.50),
    H017Config(donchian_window=60, w_max=0.25, k_tp1=2.00),
    H017Config(donchian_window=60, w_max=0.25, k_trail=2.50),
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


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run H-018 Stage 1 IS validation")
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


def _check_prefix_invariance(
    stock_frames: dict[str, pd.DataFrame],
    sample_codes: Sequence[str],
    cfg: H017Config,
    start: pd.Timestamp,
    end: pd.Timestamp,
) -> tuple[bool, str]:
    def _signal_fn(frame: pd.DataFrame) -> pd.Series:
        return compute_signal_series(frame, cfg, start=start, end=end)

    for code in sample_codes:
        frame = stock_frames.get(code)
        if frame is None or len(frame) < cfg.min_position:
            continue
        cuts = prefix_cuts(len(frame))
        if not cuts:
            continue
        ok, reason = prefix_invariance_ok(_signal_fn, frame, cuts)
        if not ok:
            return False, f"{code}:{reason}"
    return True, "ok"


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
    alpha_ann = meta["attribution"].get("alpha_annualized")
    alpha_t = meta["attribution"].get("alpha_t_stat")
    md_lines = [
        f"# {HYPOTHESIS_ID} Stage 1 IS 검증 리포트 ({IS_START.isoformat()} ~ {IS_END.isoformat()})",
        "",
        "- Mode: `is_only`",
        f"- Stage 1 Passed: `{meta['stage1_passed']}`",
        "- Stage 2 Passed: `False` (`oos_not_evaluated`)",
        f"- n_trials: `{meta['n_trials']}`",
        f"- DSR: `{meta['dsr']:.4f}`",
        f"- Git Commit: `{meta['git_commit']}`",
        f"- G0: `{payload['g0']}`",
        "",
        "## 핵심 지표",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Net Return (%) | {base.summary.net_return_pct:.2f} |",
        f"| CAGR (%) | {base.summary.cagr_pct:.2f} |",
        f"| Sharpe (summary / raw) | {base.summary.sharpe_ratio:.2f} / {meta['raw_sharpe']:.4f} |",
        f"| MDD (%) | {base.summary.max_drawdown_pct:.2f} |",
        f"| Total Trades | {base.summary.total_trades} |",
        f"| Hit Ratio (%) | {base.summary.hit_ratio_pct:.1f} |",
        f"| Avg Hold Days | {base.summary.avg_hold_days:.1f} |",
        f"| Fees (KRW) | {base.summary.total_fees_krw} |",
        f"| Trend Spread (20d) | {meta['spread'] * 100.0:+.4f}% (n={meta['n_sig']}) |",
        f"| Cost 2x Net (%) | {stressed.summary.net_return_pct:.2f} |",
        (
            f"| Placebo (raw Sharpe) | strat {meta['raw_sharpe']:.4f} "
            f"vs max {meta['placebo_max']:.4f} |"
        ),
        f"| Alpha ann / t | {alpha_ann} / {alpha_t} |",
        f"| Block WFO | {meta['wfo_ratio']:.4f} ({meta['wfo_pos']}/{meta['wfo_n']}) |",
        "",
        "## 게이트 및 진단",
        "",
        f"- Gates: `{meta['gates']}`",
        f"- Failures: `{meta['failures']}`",
        f"- Jitters: `{meta['jitter_rets']}`",
        f"- Diagnostics: `{base.diagnostics}`",
    ]
    args.out_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> None:
    """H-018 Stage 1 IS 1회 실행 및 실험 원장 1행 기록."""
    args = _parse_args(argv)
    if args.allow_oos:
        raise SystemExit("H-018 OOS execution is sealed until Stage 1 PASS")

    start_ts, end_ts = pd.Timestamp(IS_START), pd.Timestamp(IS_END)
    cfg = H018_DEFAULT_CONFIG
    cost = H017Cost(commission=COMMISSION, slippage=SLIPPAGE, sell_tax=H018_SELL_TAX)
    cost_2x = H017Cost(
        commission=COMMISSION * 2.0, slippage=SLIPPAGE * 2.0, sell_tax=H018_SELL_TAX * 2.0
    )

    bench = _load_is_sealed_ohlcv(args.bench_file, label="102110")
    baskets, dropped_shares, stock_frames, _ = _load_universe_panels(args)
    qmj_by_code = index_qmj_by_code(load_qmj_pit_records(args.dart_qmj))
    ctx = H018SignalContext(bench=bench, baskets=baskets, qmj_by_code=qmj_by_code, cfg=cfg)
    inds, signals, core_on = build_h018_indicators_and_signals(stock_frames, ctx)

    g0: dict[str, tuple[bool, str]] = {
        "prefix_invariance_ok": _check_prefix_invariance(
            stock_frames, sorted(inds)[:5], cfg, start_ts, end_ts
        )
    }
    if not g0["prefix_invariance_ok"][0]:
        raise SystemExit(f"G0 prefix failed: {g0['prefix_invariance_ok']}")

    base_spec = RunSpec(cost=cost, cfg=cfg, start=start_ts, end=end_ts, starting_capital=CAPITAL)
    base = run_portfolio(inds, signals, bench, base_spec)
    g0.update(_verify_execution_g0(base, cfg))
    broken = {k: v for k, v in g0.items() if not v[0]}
    if broken:
        raise SystemExit(f"G0 execution invariant failed: {broken}")

    stressed = run_portfolio(
        inds, signals, bench, RunSpec(cost=cost_2x, cfg=cfg, start=start_ts, end=end_ts)
    )
    jitter_rets: list[float] = []
    jitter_sharpes: list[float] = []
    for jcfg in JITTER_CONFIGS_H018:
        j_ctx = H018SignalContext(
            bench=bench, baskets=baskets, qmj_by_code=qmj_by_code, cfg=jcfg
        )
        j_inds, j_sigs, _ = build_h018_indicators_and_signals(stock_frames, j_ctx)
        j_port = run_portfolio(
            j_inds, j_sigs, bench, RunSpec(cost=cost, cfg=jcfg, start=start_ts, end=end_ts)
        )
        jitter_rets.append(j_port.summary.net_return_pct)
        jitter_sharpes.append(j_port.summary.sharpe_ratio)

    placebo_max = max(
        raw_sharpe(
            run_portfolio(
                inds,
                placebo_masks(inds, signals, s, (start_ts, end_ts)),
                bench,
                base_spec,
            ).equity_curve
        )
        for s in PLACEBO_SEEDS
    )
    raw_sharpe_val = raw_sharpe(base.equity_curve)
    spread, n_sig, n_inactive = g1_trend_spread(inds, signals, start=start_ts, end=end_ts)
    attribution = compute_residual_attribution(base.equity_curve, bench, start=IS_START, end=IS_END)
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
                "sell_tax": H018_SELL_TAX,
                "core_regime": DEFAULT_CORE_REGIME_CONFIG.stress_min_hv20,
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()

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
        "g0": {k: ok for k, (ok, _) in g0.items()},
        "summary": {
            "net_return_pct": base.summary.net_return_pct,
            "cagr_pct": base.summary.cagr_pct,
            "sharpe_ratio": base.summary.sharpe_ratio,
            "raw_sharpe": _round_or_none(raw_sharpe_val, 4),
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
        "jitter_rets": jitter_rets,
        "placebo_max_raw_sharpe": _round_or_none(placebo_max, 4),
        "attribution": attribution,
        "wfo_pos": int(wfo.positive_blocks),
        "wfo_n": int(wfo.blocks_evaluated),
        "wfo_ratio": round(float(wfo.positive_ratio), 4),
        "core_on_days": int(core_on.loc[start_ts:end_ts].sum()),
        "dropped_shares": dropped_shares,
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
        "h018_complete",
        stage1=stage1_passed,
        n_trials=n_trials,
        sharpe=base.summary.sharpe_ratio,
        net_return_pct=base.summary.net_return_pct,
        mdd=base.summary.max_drawdown_pct,
        failures=failures,
    )


if __name__ == "__main__":
    main(sys.argv[1:])
