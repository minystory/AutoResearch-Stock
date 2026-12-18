"""H-019 통합(Flow5 + CoreRegime 장세 분기 CCI9 + single_100) Stage 1 IS 1-Run 러너."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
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
from src.regime.core_regime import DEFAULT_CORE_REGIME_CONFIG, EngineRegime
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
    g1_trend_spread,
    placebo_masks,
    prefix_cuts,
    raw_sharpe,
    run_portfolio,
    strategy_fingerprint,
)
from src.research.h019_cci_signals import (
    H019_SELL_TAX,
    H019_SINGLE_CONFIG,
    H019SignalContext,
    build_h019_flow_regime_universe,
    compute_h019_flow_regime_stock,
)
from src.research.validation_v2 import (
    append_experiment_ledger,
    count_ledger_trials,
    deflated_sharpe_ratio,
    evaluate_block_wfo,
)

HYPOTHESIS_ID = "H-019"
ARM_NAME = "h019_krx_top100_cci9_flow_regime_single100"
DEFAULT_OUT_MD = Path("docs/research/h019-is-20261218.md")
DEFAULT_OUT_JSON = Path("docs/research/h019-is-20261218.json")
DEFAULT_LEDGER = Path("docs/research/experiment_ledger.jsonl")
_TRADING_DAYS = 252.0
_MIN_RET_SAMPLES = 2

JITTER_CONFIGS_H019: tuple[H017Config, ...] = (
    H017Config(w_max=0.25, entry_mode="single_100", k_sl=2.50),
    H017Config(w_max=0.25, entry_mode="single_100", k_tp1=2.00),
    H017Config(w_max=0.25, entry_mode="single_100", k_trail=2.50),
    H017Config(w_max=0.25, entry_mode="single_100", k_arm=1.50),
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
    parser = argparse.ArgumentParser(description="Run H-019 Stage 1 IS validation")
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


def _sortino_ratio(equity_curve: pd.DataFrame) -> float:
    rets = equity_curve["equity"].astype(float).pct_change().dropna()
    if len(rets) < _MIN_RET_SAMPLES:
        return float("nan")
    downside = rets[rets < 0.0]
    if len(downside) < 1:
        return float("nan")
    down_std = float(np.sqrt(np.mean(np.square(downside.to_numpy(dtype=float))))) * math.sqrt(
        _TRADING_DAYS
    )
    ann_ret = float(rets.mean()) * _TRADING_DAYS
    return ann_ret / down_std if down_std > 0.0 else float("nan")


def _check_prefix_invariance(
    stock_frames: dict[str, pd.DataFrame],
    flow_frames: dict[str, pd.DataFrame],
    sample_codes: Sequence[str],
    regime_series: pd.Series,
    cfg: H017Config,
) -> tuple[bool, str]:
    for code in sample_codes:
        frame = stock_frames.get(code)
        if frame is None or len(frame) < cfg.min_position:
            continue
        cuts = prefix_cuts(len(frame))
        if not cuts:
            continue
        fdf = flow_frames.get(code)

        def _sig_fn(sub: pd.DataFrame, flow_df: pd.DataFrame | None = fdf) -> pd.Series:
            flow_slice = flow_df.reindex(sub.index) if flow_df is not None else None
            _, sig, _ = compute_h019_flow_regime_stock(
                sub, flow_slice, regime_series.reindex(sub.index), cfg=cfg
            )
            return sig

        ok, reason = prefix_invariance_ok(_sig_fn, frame, cuts)
        if not ok:
            return False, f"{code}:{reason}"
    return True, "ok"


def _regime_trade_breakdown(
    base: PortfolioRunResult,
    bench_dates: Sequence[date],
    regime_by_day: dict[date, str],
) -> dict[str, dict[str, Any]]:
    pos_map = {d: idx for idx, d in enumerate(bench_dates)}
    buckets: dict[str, list[Any]] = {
        EngineRegime.NORMAL_TREND.value: [],
        EngineRegime.NORMAL_RANGE.value: [],
    }
    for tr in base.trades:
        idx = pos_map.get(tr.entry_date)
        sig_day = bench_dates[idx - 1] if (idx is not None and idx > 0) else tr.entry_date
        st = regime_by_day.get(sig_day, EngineRegime.UNKNOWN.value)
        if st in buckets:
            buckets[st].append(tr)

    rets = base.equity_curve["equity"].astype(float).pct_change().dropna()
    out: dict[str, dict[str, Any]] = {}
    for st_name, trs in buckets.items():
        n_tr = len(trs)
        win_rate = (sum(1 for t in trs if t.profit_krw > 0) / n_tr * 100.0) if n_tr else 0.0
        avg_ret = float(np.mean([t.return_pct for t in trs])) if n_tr else 0.0
        day_mask = pd.Series(
            [regime_by_day.get(pd.Timestamp(ts).date()) == st_name for ts in rets.index],
            index=rets.index,
            dtype=bool,
        )
        sub_r = rets[day_mask]
        sr = float("nan")
        if len(sub_r) >= _MIN_RET_SAMPLES and float(sub_r.std(ddof=1)) > 0.0:
            sr = float(sub_r.mean() * _TRADING_DAYS) / float(
                sub_r.std(ddof=1) * math.sqrt(_TRADING_DAYS)
            )
        out[st_name] = {
            "trades": n_tr,
            "win_rate_pct": round(win_rate, 1),
            "avg_return_pct": round(avg_ret, 2),
            "regime_sharpe": _round_or_none(sr, 2),
        }
    return out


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
    bd = payload["regime_breakdown"]
    md_lines = [
        f"# {HYPOTHESIS_ID} Stage 1 IS 검증 리포트 ({IS_START.isoformat()} ~ {IS_END.isoformat()})",
        "",
        "- Mode: `is_only` (`single_100` + `Flow5` + `CoreRegime v2` 장세 분기)",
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
        f"| Sortino | {payload['summary']['sortino_ratio']} |",
        f"| Profit Factor | {payload['summary']['profit_factor']} |",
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


def main(argv: Sequence[str] | None = None) -> None:
    """H-019 Stage 1 IS 1회 실행 및 실험 원장 1행 기록."""
    args = _parse_args(argv)
    if args.allow_oos:
        raise SystemExit("H-019 OOS execution is sealed until Stage 1 PASS")

    start_ts, end_ts = pd.Timestamp(IS_START), pd.Timestamp(IS_END)
    cfg = H019_SINGLE_CONFIG
    cost = H017Cost(commission=COMMISSION, slippage=SLIPPAGE, sell_tax=H019_SELL_TAX)
    cost_2x = H017Cost(
        commission=COMMISSION * 2.0, slippage=SLIPPAGE * 2.0, sell_tax=H019_SELL_TAX * 2.0
    )

    bench = _load_is_sealed_ohlcv(args.bench_file, label="102110")
    baskets, dropped_shares, stock_frames, flow_frames = _load_universe_panels(args)
    qmj_by_code = index_qmj_by_code(load_qmj_pit_records(args.dart_qmj))
    ctx = H019SignalContext(
        bench=bench, baskets=baskets, qmj_by_code=qmj_by_code, use_qmj=False, cfg=cfg
    )
    inds, signals, entry_scores, regime_by_day = build_h019_flow_regime_universe(
        stock_frames, flow_frames, ctx
    )
    regime_series = pd.Series(
        list(regime_by_day.values()),
        index=pd.DatetimeIndex([pd.Timestamp(d) for d in regime_by_day]),
        dtype=object,
    )

    g0: dict[str, tuple[bool, str]] = {
        "prefix_invariance_ok": _check_prefix_invariance(
            stock_frames, flow_frames, sorted(inds)[:5], regime_series, cfg
        )
    }
    if not g0["prefix_invariance_ok"][0]:
        raise SystemExit(f"G0 prefix failed: {g0['prefix_invariance_ok']}")

    base_spec = RunSpec(cost=cost, cfg=cfg, start=start_ts, end=end_ts, starting_capital=CAPITAL)
    base = run_portfolio(inds, signals, bench, base_spec, entry_scores=entry_scores)
    g0.update(_verify_execution_g0(base, cfg))
    broken = {k: v for k, v in g0.items() if not v[0]}
    if broken:
        raise SystemExit(f"G0 execution invariant failed: {broken}")

    stressed = run_portfolio(
        inds,
        signals,
        bench,
        RunSpec(cost=cost_2x, cfg=cfg, start=start_ts, end=end_ts),
        entry_scores=entry_scores,
    )
    jitter_rets: list[float] = []
    jitter_sharpes: list[float] = []
    for jcfg in JITTER_CONFIGS_H019:
        j_port = run_portfolio(
            inds,
            signals,
            bench,
            RunSpec(cost=cost, cfg=jcfg, start=start_ts, end=end_ts),
            entry_scores=entry_scores,
        )
        jitter_rets.append(j_port.summary.net_return_pct)
        jitter_sharpes.append(j_port.summary.sharpe_ratio)

    placebo_max = max(
        raw_sharpe(
            run_portfolio(
                inds, placebo_masks(inds, signals, s, (start_ts, end_ts)), bench, base_spec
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
                "sell_tax": H019_SELL_TAX,
                "flow": "sum5_gt0_score_adtv20",
                "regime_branch": "TREND[-130,-100]_RANGE[<=-150_CLV>=0.65]",
                "core_regime": DEFAULT_CORE_REGIME_CONFIG.stress_min_hv20,
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()

    bench_dates = [pd.Timestamp(ts).date() for ts in bench.index]
    breakdown = _regime_trade_breakdown(base, bench_dates, regime_by_day)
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
        "h019_complete",
        stage1=stage1_passed,
        n_trials=n_trials,
        sharpe=base.summary.sharpe_ratio,
        net_return_pct=base.summary.net_return_pct,
        mdd=base.summary.max_drawdown_pct,
        failures=failures,
    )


if __name__ == "__main__":
    main(sys.argv[1:])
