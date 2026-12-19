"""H-023 단기자금 코어 + 미국 ETF CCI9 A2 Stage 1 IS 공식 러너."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pandas as pd
import structlog

from scripts.run_h017 import _GateInputs, _gates, _json_safe, _round_or_none
from scripts.run_h019 import _regime_trade_breakdown, _sortino_ratio
from src.backtest.summary import BacktestSummary, TradeRecord, compute_summary
from src.research.allocator_validation import compute_residual_attribution
from src.research.flow_tier_signals import IS_END, IS_START
from src.research.g0_checks import cost_double_count_ok, reentry_gap_ok, state_integrity_ok
from src.research.h017_core import (
    BLOCK_DAYS,
    PLACEBO_SEEDS,
    PURGE_DAYS,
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
from src.research.h023_signals import (
    DEFAULT_BENCH_PATH,
    DEFAULT_CORE_PATH,
    DEFAULT_FX_PATH,
    DEFAULT_US_DIR,
    H023_ARM_NAME,
    H023_BENCH_CODE,
    H023_CCI_CONFIRM_LEVEL,
    H023_CCI_LEVEL,
    H023_CORE_CAPITAL,
    H023_CORE_CODE,
    H023_CORE_COMMISSION,
    H023_CORE_COST,
    H023_CORE_SLIPPAGE,
    H023_CORE_WEIGHT,
    H023_DEFAULT_CONFIG,
    H023_FX_HALF,
    H023_HYPOTHESIS_ID,
    H023_MA_TREND,
    H023_MIN_ADTV,
    H023_SATELLITE_CAPITAL,
    H023_SATELLITE_CODES,
    H023_SATELLITE_WEIGHT,
    H023_SELL_TAX,
    H023_TOTAL_CAPITAL,
    H023_US_COMMISSION,
    H023_US_COST,
    H023_US_SLIPPAGE,
    H023_W_MAX,
    H023_WITHHOLD,
    H023CoreSleeve,
    H023UniverseData,
    build_core_curve,
    check_h023_prefix_invariance,
    load_h023_universe_data,
)
from src.research.validation_v2 import (
    append_experiment_ledger,
    count_ledger_trials,
    deflated_sharpe_ratio,
    evaluate_block_wfo,
)

HYPOTHESIS_ID = H023_HYPOTHESIS_ID
ARM_NAME = H023_ARM_NAME
DEFAULT_OUT_MD = Path("docs/research/h023-is-20261219.md")
DEFAULT_OUT_JSON = Path("docs/research/h023-is-20261219.json")
DEFAULT_LEDGER = Path("docs/research/experiment_ledger.jsonl")
G0_CASH_TOL = 1e-6

JITTER_CONFIGS_H023: tuple[H017Config, ...] = (
    H017Config(w_max=H023_W_MAX, entry_mode="single_100", k_sl=2.50),
    H017Config(w_max=H023_W_MAX, entry_mode="single_100", k_tp1=2.00),
    H017Config(w_max=H023_W_MAX, entry_mode="single_100", k_trail=2.50),
    H017Config(w_max=H023_W_MAX, entry_mode="single_100", k_arm=1.50),
)
logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class CombinedResult:
    """코어 130730 + 미국 ETF 위성 합산 결과."""

    summary: BacktestSummary
    equity_curve: pd.DataFrame
    trades: list[TradeRecord]
    total_fees: int
    satellite_fees: int
    core_fees: int
    core_qty: int
    core_cash: float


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


def _double_cost(cost: H017Cost) -> H017Cost:
    return H017Cost(
        commission=cost.commission * 2.0,
        slippage=cost.slippage * 2.0,
        sell_tax=cost.sell_tax * 2.0,
    )


def _combine_sleeves(sat: PortfolioRunResult, core: H023CoreSleeve) -> CombinedResult:
    """15M 위성 포트폴리오 평가액 + 35M 코어 평가액을 일별 합산한다."""
    sat_curve = sat.equity_curve
    if sat_curve.empty or not sat_curve.index.equals(core.equity.index):
        raise ValueError("satellite/core equity index mismatch")
    equity = sat_curve["equity"].astype(float) + core.equity.astype(float)
    curve = pd.DataFrame({"equity": equity.astype(float)}, index=sat_curve.index)
    total_fees = int(sat.total_fees) + int(core.fees)
    summary = compute_summary(
        equity.astype(float).tolist(),
        sat.trades,
        [pd.Timestamp(ts).date() for ts in equity.index],
        H023_TOTAL_CAPITAL,
        total_fees,
    )
    return CombinedResult(
        summary=summary,
        equity_curve=curve,
        trades=list(sat.trades),
        total_fees=total_fees,
        satellite_fees=int(sat.total_fees),
        core_fees=int(core.fees),
        core_qty=int(core.qty),
        core_cash=float(core.cash),
    )


def _run_satellite(  # noqa: PLR0913
    universe: H023UniverseData,
    *,
    cfg: H017Config,
    cost: H017Cost,
    start_ts: pd.Timestamp,
    end_ts: pd.Timestamp,
    signals: Mapping[str, pd.Series] | None = None,
) -> PortfolioRunResult:
    sigs = universe.signals if signals is None else signals
    spec = RunSpec(
        cost=cost,
        cfg=cfg,
        start=start_ts,
        end=end_ts,
        starting_capital=H023_SATELLITE_CAPITAL,
    )
    return run_portfolio(universe.inds, sigs, universe.bench, spec)


def _run_combined(  # noqa: PLR0913
    universe: H023UniverseData,
    *,
    cfg: H017Config,
    sat_cost: H017Cost,
    core_cost: H017Cost,
    start_ts: pd.Timestamp,
    end_ts: pd.Timestamp,
    signals: Mapping[str, pd.Series] | None = None,
) -> tuple[PortfolioRunResult, H023CoreSleeve, CombinedResult]:
    sat = _run_satellite(
        universe,
        cfg=cfg,
        cost=sat_cost,
        start_ts=start_ts,
        end_ts=end_ts,
        signals=signals,
    )
    core = build_core_curve(
        universe.core_frame,
        sat.equity_curve.index,
        capital=H023_CORE_CAPITAL,
        cost=core_cost,
    )
    return sat, core, _combine_sleeves(sat, core)


def _verify_execution_g0(
    sat: PortfolioRunResult,
    core: H023CoreSleeve,
    core_frame: pd.DataFrame,
    cfg: H017Config,
) -> dict[str, tuple[bool, str]]:
    """위성·코어 합산 G0(상태·비용 이중계상·재진입 락아웃)을 검증한다."""
    eq_vals = [float(val) for val in sat.equity.to_numpy(dtype=float)]
    state_ok, state_reason = state_integrity_ok(
        eq_vals, sat.total_cash, sat.invested, tol=G0_CASH_TOL
    )
    if state_ok and any(val < -G0_CASH_TOL for val in sat.available_cash):
        state_ok, state_reason = False, "negative_available_cash"
    if state_ok and any(val < -G0_CASH_TOL for val in sat.reserved_cash):
        state_ok, state_reason = False, "negative_reserved_cash"
    core_ok = (
        core.qty > 0
        and core.cash >= -G0_CASH_TOL
        and bool(np.isfinite(core.equity.to_numpy(dtype=float)).all())
        and bool((core.equity.to_numpy(dtype=float) >= 0.0).all())
    )
    if core_ok:
        closes = pd.to_numeric(core_frame.reindex(core.equity.index)["close"], errors="coerce")
        expected = core.cash + core.qty * closes.astype(float)
        core_ok = bool(
            closes.notna().all()
            and (closes > 0.0).all()
            and np.allclose(
                expected.to_numpy(dtype=float),
                core.equity.to_numpy(dtype=float),
                rtol=1e-9,
                atol=1e-6,
            )
        )
    if state_ok and not core_ok:
        state_ok, state_reason = False, "core_sleeve_invariant"

    cost_ok, cost_reason = cost_double_count_ok(sat.cost_counts)
    if cost_ok:
        fifo_qty = sum(lot.qty for lot in sat.fifo_lots)
        if sat.diagnostics.get("stale", 0) == 0 and (
            sat.total_buy_qty != sat.total_sell_qty or sat.total_buy_qty != fifo_qty
        ):
            cost_ok = False
            cost_reason = (
                f"qty_mismatch:buy={sat.total_buy_qty},sell={sat.total_sell_qty},fifo={fifo_qty}"
            )
    if cost_ok and core.fees < 0:
        cost_ok, cost_reason = False, "negative_core_fee"

    reentry_ok, reentry_reason = True, "ok"
    for code in H023_SATELLITE_CODES:
        ok_stop, reason_stop = reentry_gap_ok(
            sat.stop_exit_fill_positions_by_code.get(code, ()),
            sat.entry_signal_positions_by_code.get(code, ()),
            min_gap_bars=cfg.stop_lockout_bars,
        )
        if not ok_stop:
            reentry_ok, reentry_reason = False, f"{code}:stop:{reason_stop}"
            break
        ok_all, reason_all = reentry_gap_ok(
            sat.exit_fill_positions_by_code.get(code, ()),
            sat.entry_signal_positions_by_code.get(code, ()),
            min_gap_bars=cfg.profit_lockout_bars,
        )
        if not ok_all:
            reentry_ok, reentry_reason = False, f"{code}:all:{reason_all}"
            break
    return {
        "state_integrity_ok": (state_ok, state_reason),
        "cost_double_count_ok": (cost_ok, cost_reason),
        "reentry_gap_ok": (reentry_ok, reentry_reason),
    }


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run H-023 Stage 1 IS validation")
    parser.add_argument("--us-dir", type=Path, default=DEFAULT_US_DIR)
    parser.add_argument("--fx-file", type=Path, default=DEFAULT_FX_PATH)
    parser.add_argument("--core-etf", type=Path, default=DEFAULT_CORE_PATH)
    parser.add_argument("--bench-file", type=Path, default=DEFAULT_BENCH_PATH)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--allow-oos", action="store_true")
    return parser.parse_args(argv)


def _config_fingerprint(cfg: H017Config) -> str:
    payload = {
        "hypothesis": HYPOTHESIS_ID,
        "strategy_fp": strategy_fingerprint(cfg),
        "satellite_codes": list(H023_SATELLITE_CODES),
        "core_code": H023_CORE_CODE,
        "bench_code": H023_BENCH_CODE,
        "total_capital": H023_TOTAL_CAPITAL,
        "core_weight": H023_CORE_WEIGHT,
        "satellite_weight": H023_SATELLITE_WEIGHT,
        "core_capital": H023_CORE_CAPITAL,
        "satellite_capital": H023_SATELLITE_CAPITAL,
        "w_max": H023_W_MAX,
        "cci_level": H023_CCI_LEVEL,
        "cci_confirm": H023_CCI_CONFIRM_LEVEL,
        "ma_trend": H023_MA_TREND,
        "min_adtv": H023_MIN_ADTV,
        "sell_tax": H023_SELL_TAX,
        "us_commission": H023_US_COMMISSION,
        "us_slippage": H023_US_SLIPPAGE,
        "fx_half": H023_FX_HALF,
        "withhold": H023_WITHHOLD,
        "core_commission": H023_CORE_COMMISSION,
        "core_slippage": H023_CORE_SLIPPAGE,
        "us_cost_effective": {
            "commission": H023_US_COST.commission,
            "slippage": H023_US_COST.slippage,
            "sell_tax": H023_US_COST.sell_tax,
        },
        "core_cost": {
            "commission": H023_CORE_COST.commission,
            "slippage": H023_CORE_COST.slippage,
            "sell_tax": H023_CORE_COST.sell_tax,
        },
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _write_reports(
    args: argparse.Namespace,
    payload: dict[str, Any],
    meta: Mapping[str, Any],
) -> None:
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(
        json.dumps(_json_safe(payload), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    bd = payload["regime_breakdown"]
    attribution = meta["attribution"]
    lines = [
        f"# {HYPOTHESIS_ID} Stage 1 IS 검증 리포트 ({IS_START.isoformat()} ~ {IS_END.isoformat()})",
        "",
        "- Mode: `is_only` (`130730` 70% 코어 + US ETF `CCI9 A2` 30% 위성 + `CoreRegime v2` + "
        "`single_100` + 2단 ATR)",
        f"- Stage 1 Passed: `{meta['stage1_passed']}`",
        "- Stage 2 Passed: `False` (`oos_not_evaluated`)",
        f"- n_trials: `{meta['n_trials']}`",
        f"- DSR: `{meta['dsr']:.4f}`",
        f"- Git Commit: `{meta['git_commit']}`",
        f"- G0: `{payload['g0']}`",
        "",
        "## 1. 핵심 성과 (코어 70% + 위성 30%)",
        "| Metric | Value |",
        "|---|---|",
        f"| Net Return (%) | {payload['summary']['net_return_pct']:.2f} |",
        f"| CAGR (%) | {payload['summary']['cagr_pct']:.2f} |",
        f"| Sharpe (summary / raw) | {payload['summary']['sharpe_ratio']:.2f} / "
        f"{meta['raw_sharpe']:.4f} |",
        f"| Sortino / Profit Factor | {payload['summary']['sortino_ratio']} / "
        f"{payload['summary']['profit_factor']} |",
        f"| MDD (%) | {payload['summary']['max_drawdown_pct']:.2f} |",
        f"| Total Trades / Hit Ratio | {payload['summary']['total_trades']} / "
        f"{payload['summary']['hit_ratio_pct']:.1f}% |",
        f"| Avg Hold Days / Fees (KRW) | {payload['summary']['avg_hold_days']:.1f} / "
        f"{payload['summary']['total_fees_krw']} |",
        f"| Cost 2x Net (%) / Sharpe | {payload['cost_2x_net_pct']:.2f} / "
        f"{payload['cost_2x_sharpe']:.2f} |",
        f"| Trend Spread (20d) | {payload['spread_20d_pct']:+.4f}% (n={payload['n_sig']}) |",
        f"| Placebo (raw Sharpe) | strat {meta['raw_sharpe']:.4f} vs max "
        f"{payload['placebo_max_raw_sharpe']:.4f} |",
        f"| Alpha ann / t (`102110`) | {attribution.get('alpha_annualized')} / "
        f"{attribution.get('alpha_t_stat')} |",
        f"| Block WFO | {payload['wfo_ratio']:.4f} ({payload['wfo_pos']}/{payload['wfo_n']}) |",
        "",
        "## 2. 슬리브 분해",
        f"- 코어 `{H023_CORE_CODE}`: 자본 `{H023_CORE_CAPITAL:,}`원, "
        f"수량 `{payload['core_sleeve']['qty']}`, "
        f"잔여현금 `{payload['core_sleeve']['cash_krw']:.0f}`원, "
        f"매수비용 `{payload['core_sleeve']['fees_krw']}`원",
        f"- 위성: 자본 `{H023_SATELLITE_CAPITAL:,}`원, "
        f"거래 `{payload['satellite_summary']['total_trades']}`건, "
        f"비용 `{payload['satellite_summary']['total_fees_krw']}`원",
        f"- 합산 총비용: `{payload['summary']['total_fees_krw']}`원",
        "",
        "## 3. `CoreRegime v2` 장세별 위성 거래 분해",
        "| 장세 | 거래 수 | 승률 (%) | 평균 수익 (%) | 장세 구간 Sharpe |",
        "|---|---:|---:|---:|---:|",
        f"| `NORMAL_TREND` | {bd['NORMAL_TREND']['trades']} | "
        f"{bd['NORMAL_TREND']['win_rate_pct']} | {bd['NORMAL_TREND']['avg_return_pct']:+.2f} | "
        f"{bd['NORMAL_TREND']['regime_sharpe']} |",
        f"| `NORMAL_RANGE` | {bd['NORMAL_RANGE']['trades']} | "
        f"{bd['NORMAL_RANGE']['win_rate_pct']} | {bd['NORMAL_RANGE']['avg_return_pct']:+.2f} | "
        f"{bd['NORMAL_RANGE']['regime_sharpe']} |",
        "",
        "## 4. 게이트 · 종료 사유 · 진단",
        f"- Gates: `{payload['gates']}`",
        f"- Failures: `{payload['failures']}`",
        f"- Jitters (net / Sharpe): `{payload['jitter_rets']}` / `{payload['jitter_sharpes']}`",
        f"- Exit Reasons: `{payload['exit_reason_counts']}`",
        f"- Diagnostics: `{payload['diagnostics']}`",
    ]
    args.out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> None:
    args = _parse_args(argv)
    if args.allow_oos:
        raise SystemExit("H-023 OOS execution is sealed until Stage 1 PASS")
    if args.ledger.exists():
        for line in args.ledger.read_text(encoding="utf-8").splitlines():
            if line.strip() and json.loads(line).get("hypothesis_id") == HYPOTHESIS_ID:
                raise SystemExit("H-023 already evaluated in ledger")
    start_ts, end_ts = pd.Timestamp(IS_START), pd.Timestamp(IS_END)
    cfg = H023_DEFAULT_CONFIG
    us_paths = {code: args.us_dir / f"{code}.pkl" for code in H023_SATELLITE_CODES}
    universe = load_h023_universe_data(
        us_paths=us_paths,
        fx_path=args.fx_file,
        core_path=args.core_etf,
        bench_path=args.bench_file,
        cfg=cfg,
    )
    g0: dict[str, tuple[bool, str]] = {
        "prefix_invariance_ok": check_h023_prefix_invariance(
            universe.frames, universe.regime_on, cfg
        )
    }
    if not g0["prefix_invariance_ok"][0]:
        raise SystemExit(f"G0 prefix failed: {g0['prefix_invariance_ok']}")
    base_sat, base_core, base = _run_combined(
        universe,
        cfg=cfg,
        sat_cost=H023_US_COST,
        core_cost=H023_CORE_COST,
        start_ts=start_ts,
        end_ts=end_ts,
    )
    g0.update(_verify_execution_g0(base_sat, base_core, universe.core_frame, cfg))
    broken = {k: v for k, v in g0.items() if not v[0]}
    if broken:
        raise SystemExit(f"G0 execution invariant failed: {broken}")

    sat_cost_2x = _double_cost(H023_US_COST)
    core_cost_2x = _double_cost(H023_CORE_COST)
    _, _, stressed = _run_combined(
        universe,
        cfg=cfg,
        sat_cost=sat_cost_2x,
        core_cost=core_cost_2x,
        start_ts=start_ts,
        end_ts=end_ts,
    )
    jitter_rets: list[float] = []
    jitter_sharpes: list[float] = []
    for jcfg in JITTER_CONFIGS_H023:
        _, _, jit = _run_combined(
            universe,
            cfg=jcfg,
            sat_cost=H023_US_COST,
            core_cost=H023_CORE_COST,
            start_ts=start_ts,
            end_ts=end_ts,
        )
        jitter_rets.append(float(jit.summary.net_return_pct))
        jitter_sharpes.append(float(jit.summary.sharpe_ratio))

    def _placebo_raw_sharpe(seed: int) -> float:
        pm = placebo_masks(
            universe.inds, universe.signals, seed, (start_ts, end_ts)
        )
        psat = _run_satellite(
            universe,
            cfg=cfg,
            cost=H023_US_COST,
            start_ts=start_ts,
            end_ts=end_ts,
            signals=pm,
        )
        pcore = build_core_curve(
            universe.core_frame,
            psat.equity_curve.index,
            capital=H023_CORE_CAPITAL,
            cost=H023_CORE_COST,
        )
        return float(raw_sharpe(_combine_sleeves(psat, pcore).equity_curve))

    placebo_max = max(_placebo_raw_sharpe(seed) for seed in PLACEBO_SEEDS)
    raw_sr = float(raw_sharpe(base.equity_curve))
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
    cfg_fp = _config_fingerprint(cfg)
    strat_fp = strategy_fingerprint(cfg)
    manifests = {
        "US_SPY": _sha256_file(us_paths["SPY"]),
        "US_QQQ": _sha256_file(us_paths["QQQ"]),
        "US_TLT": _sha256_file(us_paths["TLT"]),
        "US_GLD": _sha256_file(us_paths["GLD"]),
        "KRW_FX": _sha256_file(args.fx_file),
        "CORE_130730": _sha256_file(args.core_etf),
        "BENCH_102110": _sha256_file(args.bench_file),
    }
    fake_base = cast(
        PortfolioRunResult,
        SimpleNamespace(trades=base.trades, equity_curve=base.equity_curve),
    )
    payload: dict[str, Any] = {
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
        "satellite_summary": {
            "net_return_pct": base_sat.summary.net_return_pct,
            "sharpe_ratio": base_sat.summary.sharpe_ratio,
            "max_drawdown_pct": base_sat.summary.max_drawdown_pct,
            "total_trades": base_sat.summary.total_trades,
            "total_fees_krw": base_sat.summary.total_fees_krw,
        },
        "core_sleeve": {
            "code": H023_CORE_CODE,
            "capital_krw": H023_CORE_CAPITAL,
            "weight": H023_CORE_WEIGHT,
            "qty": base.core_qty,
            "cash_krw": base.core_cash,
            "fees_krw": base.core_fees,
            "start_equity_krw": float(base_core.equity.iloc[0]),
            "end_equity_krw": float(base_core.equity.iloc[-1]),
        },
        "gates": gates,
        "failures": failures,
        "spread_20d_pct": _round_or_none(spread * 100.0, 4),
        "n_sig": n_sig,
        "n_inactive": n_inactive,
        "cost_2x_net_pct": stressed.summary.net_return_pct,
        "cost_2x_sharpe": stressed.summary.sharpe_ratio,
        "jitter_rets": jitter_rets,
        "jitter_sharpes": jitter_sharpes,
        "placebo_max_raw_sharpe": _round_or_none(placebo_max, 4),
        "attribution": attribution,
        "wfo_pos": int(wfo.positive_blocks),
        "wfo_n": int(wfo.blocks_evaluated),
        "wfo_ratio": round(float(wfo.positive_ratio), 4),
        "regime_breakdown": _regime_trade_breakdown(
            fake_base,
            [pd.Timestamp(ts).date() for ts in universe.bench.index],
            universe.regime_by_day,
        ),
        "exit_reason_counts": dict(Counter(tr.exit_reason.value for tr in base.trades)),
        "diagnostics": base_sat.diagnostics,
    }
    _write_reports(
        args,
        payload,
        {
            "stage1_passed": stage1_passed,
            "n_trials": n_trials,
            "dsr": dsr,
            "git_commit": git_commit,
            "raw_sharpe": raw_sr,
            "attribution": attribution,
        },
    )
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
        "h023_complete", stage1=stage1_passed, n_trials=n_trials, failures=failures
    )


if __name__ == "__main__":
    main(sys.argv[1:])
