"""0-Trial Step0 진단: Track 1(H-029 진입 품질·회전 제어) & Track 2(Zone 2 이익 잠금 보강).

읽기 전용 / IS 전용 (2016-04-01 ~ 2023-12-31) / OOS(2024+) 봉인 / 외부 API 0건.
src/ · trading_engine/src/ · paper_vts_v2.json · experiment_ledger.jsonl 절대 무변경(0-trial).

사용:
  $env:PYTHONPATH="trading_engine/src;trading_engine/scripts;."
  .venv\\Scripts\\python.exe trading_engine/scripts/diagnose_h029_and_zone2_step0.py
"""

# ruff: noqa: T201, PLR0912, PLR0913, PLR0915, PLR2004

from __future__ import annotations

import bisect
import json
import math
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPTS_DIR = Path(__file__).resolve().parent
_ENGINE_SRC = _REPO_ROOT / "trading_engine" / "src"
for _p in (str(_REPO_ROOT), str(_ENGINE_SRC), str(_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from run_cci_tuned_study import (  # noqa: E402
    DEFAULT_CAPITAL,
    IS_END,
    TRAIN_END,
    TRAIN_START,
    VAL_END,
    VAL_START,
    CoreRegimeGate,
    StockPanel,
    _compute_causal_breadth60_ew_all,
    _compute_metrics,
    _load_stock_panel,
    _market_state_from_regime,
    _should_lockout_on_close,
)
from src.collector.dart_qmj_pit import (  # noqa: E402
    compute_pit_mcap_universe,
    load_share_count_records,
)
from src.regime.core_regime import CoreRegimeConfig, evaluate_series  # noqa: E402
from src.research.flow_tier_signals import (  # noqa: E402
    IS_START as IS_START_DATE,
)
from src.research.flow_tier_signals import (  # noqa: E402
    sanitize_share_records_causal,
)
from src.research.validation_v2 import count_ledger_trials  # noqa: E402

from trading_engine.backtest.engine import BacktestConfig, BacktestEngine, Trade  # noqa: E402
from trading_engine.execution.cost_model import build_research_cost_model  # noqa: E402
from trading_engine.execution.execution_models import ExecutionBar  # noqa: E402
from trading_engine.execution.execution_simulator import ExecutionSimulator  # noqa: E402
from trading_engine.features.engine import FeatureEngine  # noqa: E402
from trading_engine.portfolio.portfolio_manager import PortfolioManager  # noqa: E402
from trading_engine.portfolio.portfolio_snapshot import PortfolioSnapshot  # noqa: E402
from trading_engine.risk.position_sizer import SizingInput, compute_entry_quantity  # noqa: E402
from trading_engine.risk.risk_manager import RiskManager  # noqa: E402
from trading_engine.strategy.candidate_ranker import CandidateRanker  # noqa: E402
from trading_engine.strategy.cci_tuned import create_strategy_for_definition  # noqa: E402
from trading_engine.strategy.context import StrategyContext  # noqa: E402
from trading_engine.strategy.market_state import RegimeGate  # noqa: E402
from trading_engine.strategy.models import SignalAction  # noqa: E402
from trading_engine.strategy.universe_selector import CciTunedUniverseSelector  # noqa: E402
from trading_engine.strategy_def.loader import (  # noqa: E402
    _VALID_RANKING_FEATURES,
    build_risk_config_from_definition,
    load_strategy_definition,
    resolve_effective_atr_stop_mult,
    validate_strategy_definition,
)
from trading_engine.strategy_def.schemas import (  # noqa: E402
    RankingDefinition,
    StrategyDefinition,
    WeightedFactorRule,
)

_PRESET_PATH = _REPO_ROOT / "trading_engine" / "configs" / "strategies" / "paper_vts_v2.json"
_PIT_MCAP_PATH = _REPO_ROOT / "data" / "exports" / "pit_mcap_h005_is.json"
_BENCH_PATH = _REPO_ROOT / "data" / "shared_cache" / "krx_etf" / "102110.pkl"
_STOCKS_DIR = _REPO_ROOT / "data" / "shared_cache" / "krx_stocks_v3"
_LEDGER_PATH = _REPO_ROOT / "docs" / "research" / "experiment_ledger.jsonl"
_OUT_JSON = _REPO_ROOT / "docs" / "research" / "h029-and-zone2-step0-20261230.json"
_OUT_MD = _REPO_ROOT / "docs" / "research" / "h029-and-zone2-step0-20261230.md"

_IS_END_DATE = date(2023, 12, 31)
_PIT_TOP_N = 150
_NO_RVOL_CAP = 1_000_000.0
_PREFIX_CUTOFF = date(2021, 6, 30)


def _exit_bucket(reason: str | None) -> str:
    if not reason:
        return "other"
    for prefix in (
        "profit_trailing_stop",
        "dual_trend_exit_10",
        "step_atr_stop",
        "atr_stop",
        "gap_emergency_stop",
        "dist_day_stop",
        "stale_time_stop",
        "stale_profit_time_stop",
        "regime_forced_reduce",
        "end_of_backtest",
    ):
        if reason.startswith(prefix):
            return prefix
    return reason.split(":", 1)[0]


def _make_causal_pit_fn(
    top_n_universe: dict[date, list[str]],
) -> Callable[[datetime], frozenset[str]]:
    snap_dates = sorted(top_n_universe)
    snap_sets = {d: frozenset(top_n_universe[d]) for d in snap_dates}

    def _lookup(ts: datetime) -> frozenset[str]:
        pos = bisect.bisect_right(snap_dates, ts.date()) - 1
        if pos < 0:
            return frozenset()
        return snap_sets[snap_dates[pos]]

    return _lookup


def _check_prefix_invariance(
    panel: StockPanel,
    bench: pd.DataFrame,
    regime_cfg: CoreRegimeConfig,
    cleaned_shares: list[Any],
    unadj_closes: dict[str, dict[date, float]],
    snap_dates: list[date],
) -> dict[str, Any]:
    """2021-06-30 절단 시 피처·레짐·PIT 유니버스 인과 불변성 검증."""
    fe = FeatureEngine()
    cutoff_ts = pd.Timestamp(_PREFIX_CUTOFF)

    # 1) FeatureEngine 인과성 (대표 대형주 5종목)
    sample_syms = [
        s for s in ("005930", "000660", "035420", "005380", "051910") if s in panel.raw_dfs
    ]
    feat_ok = True
    feat_max_diff = 0.0
    check_cols = ("cci_9", "cci_40", "atr_pct", "adtv_20", "rvol_med_20", "close_ma60", "hl2")
    for sym in sample_syms:
        full_df = panel.raw_dfs[sym]
        trunc_df = full_df[full_df["timestamp"] <= cutoff_ts].copy().reset_index(drop=True)
        if len(trunc_df) < 120:
            continue
        f_full = panel.feats[sym].iloc[: len(trunc_df)]
        f_trunc = fe.compute(trunc_df)
        for col in check_cols:
            a = f_full[col].to_numpy(dtype=float)
            b = f_trunc[col].to_numpy(dtype=float)
            mask = np.isfinite(a) | np.isfinite(b)
            if not np.allclose(a[mask], b[mask], rtol=1e-12, atol=1e-12, equal_nan=True):
                feat_ok = False
            diffs = np.abs(a[np.isfinite(a) & np.isfinite(b)] - b[np.isfinite(a) & np.isfinite(b)])
            if len(diffs):
                feat_max_diff = max(feat_max_diff, float(np.max(diffs)))

    # 2) CoreRegime + Breadth60 인과성
    b60_full = _compute_causal_breadth60_ew_all(panel, bench.index, ma_window=60)
    snaps_full = {
        s.asof: s.state.value for s in evaluate_series(bench, cfg=regime_cfg, breadth_60=b60_full)
    }
    bench_trunc = bench[bench.index <= cutoff_ts]
    b60_trunc = _compute_causal_breadth60_ew_all(panel, bench_trunc.index, ma_window=60)
    snaps_trunc = {
        s.asof: s.state.value
        for s in evaluate_series(bench_trunc, cfg=regime_cfg, breadth_60=b60_trunc)
    }
    regime_ok = all(snaps_full.get(d) == st for d, st in snaps_trunc.items() if d <= _PREFIX_CUTOFF)

    # 3) PIT 시가총액 유니버스 인과성
    trunc_snap_dates = [d for d in snap_dates if d <= _PREFIX_CUTOFF]
    pit_full = compute_pit_mcap_universe(
        cleaned_shares,
        unadj_closes,
        snap_dates,
        top_n=_PIT_TOP_N,
        valid_codes=frozenset(panel.raw_dfs),
    )
    trunc_closes = {
        c: {d: v for d, v in m.items() if d <= _PREFIX_CUTOFF} for c, m in unadj_closes.items()
    }
    trunc_shares = [r for r in cleaned_shares if r.available_date <= _PREFIX_CUTOFF]
    pit_trunc = compute_pit_mcap_universe(
        trunc_shares,
        trunc_closes,
        trunc_snap_dates,
        top_n=_PIT_TOP_N,
        valid_codes=frozenset(panel.raw_dfs),
    )
    pit_ok = all(
        pit_full.top_n_universe.get(d) == pit_trunc.top_n_universe.get(d) for d in trunc_snap_dates
    )

    return {
        "prefix_invariance": bool(feat_ok and regime_ok and pit_ok),
        "feature_ok": feat_ok,
        "feature_max_diff": feat_max_diff,
        "regime_ok": regime_ok,
        "pit_ok": pit_ok,
        "cutoff": _PREFIX_CUTOFF.isoformat(),
    }


def _check_score_factors_readiness(
    panel: StockPanel,
    timeline: list[datetime],
    defn: StrategyDefinition,
    pit_fn: Callable[[datetime], frozenset[str]],
) -> dict[str, Any]:
    """_VALID_RANKING_FEATURES 및 feature_arrays 존재성·결측 제외 비율 확인."""
    target_feats = ("atr_pct", "cci_9")
    whitelist_ok = all(f in _VALID_RANKING_FEATURES for f in target_feats)
    selector = CciTunedUniverseSelector.from_cache(
        defn.universe, panel.selector_cache, pit_universe=pit_fn
    )

    yearly_total: Counter[int] = Counter()
    yearly_dropped: Counter[int] = Counter()
    yearly_missing_atr: Counter[int] = Counter()
    yearly_missing_cci9: Counter[int] = Counter()
    sampled_dates = timeline[::5]
    for ts in sampled_dates:
        s1, _ = selector.select_staged(ts)
        fmap = selector.extract_factor_features(ts, s1)
        yr = ts.year
        for sym in s1:
            yearly_total[yr] += 1
            fm = fmap.get(sym, {})
            atr_v = fm.get("atr_pct")
            cci_v = fm.get("cci_9")
            m_atr = atr_v is None or not math.isfinite(float(atr_v))
            m_cci = cci_v is None or not math.isfinite(float(cci_v))
            if m_atr:
                yearly_missing_atr[yr] += 1
            if m_cci:
                yearly_missing_cci9[yr] += 1
            if m_atr or m_cci:
                yearly_dropped[yr] += 1

    by_year = {
        str(yr): {
            "stage1_obs": yearly_total[yr],
            "dropped_any": yearly_dropped[yr],
            "drop_pct": round(yearly_dropped[yr] / yearly_total[yr] * 100.0, 3)
            if yearly_total[yr]
            else 0.0,
            "missing_atr_pct": yearly_missing_atr[yr],
            "missing_cci9": yearly_missing_cci9[yr],
        }
        for yr in sorted(yearly_total)
    }
    return {
        "whitelist_ok": whitelist_ok,
        "features_checked": list(target_feats),
        "rank_reference": "stage1",
        "sample_step_days": 5,
        "by_year": by_year,
    }


def _compute_yearly_rejection_counts(
    panel: StockPanel,
    timeline: list[datetime],
    defn: StrategyDefinition,
    pit_fn: Callable[[datetime], frozenset[str]] | None,
) -> dict[str, dict[str, Any]]:
    """SelectionResult.rejection_counts 기반 연도별 탈락 사유 및 생존 후보 수 집계."""
    selector = CciTunedUniverseSelector.from_cache(
        defn.universe, panel.selector_cache, pit_universe=pit_fn
    )
    rej_by_yr: dict[int, Counter[str]] = defaultdict(Counter)
    s1_by_yr: dict[int, list[int]] = defaultdict(list)
    s2_by_yr: dict[int, list[int]] = defaultdict(list)
    zero_s2_days: Counter[int] = Counter()

    for ts in timeline[::2]:
        res = selector.select_with_details(ts, ranking_def=defn.ranking)
        yr = ts.year
        s1_by_yr[yr].append(len(res.stage1_symbols))
        s2_by_yr[yr].append(len(res.stage2_symbols))
        if not res.stage2_symbols:
            zero_s2_days[yr] += 1
        for k, v in res.rejection_counts.items():
            rej_by_yr[yr][k] += v

    out: dict[str, dict[str, Any]] = {}
    for yr in sorted(s1_by_yr):
        out[str(yr)] = {
            "sampled_days": len(s1_by_yr[yr]),
            "s1_avg": round(sum(s1_by_yr[yr]) / len(s1_by_yr[yr]), 1),
            "s2_avg": round(sum(s2_by_yr[yr]) / len(s2_by_yr[yr]), 1),
            "s2_zero_sampled_days": zero_s2_days[yr],
            "rejection_counts": dict(rej_by_yr[yr].most_common()),
        }
    return out


def _trade_mfe_and_stats(
    panel: StockPanel,
    trades: list[Trade],
    timeline: list[datetime],
    regime_snapshots: dict[Any, Any],
) -> dict[str, Any]:
    bar_idx = {ts: i for i, ts in enumerate(timeline)}
    mfe5_rev_cnt = 0
    mfe5_rev_krw = 0.0
    total_slip = 0.0
    total_fee_tax = 0.0
    total_gross = 0.0
    total_net = 0.0
    by_exit: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_regime: dict[str, list[dict[str, Any]]] = defaultdict(list)
    total_cost_basis = 0.0
    year_trades: Counter[int] = Counter()
    all_years = sorted({ts.year for ts in timeline})

    for tr in trades:
        sym = tr.symbol
        e_ts = tr.entry_timestamp
        x_ts = tr.exit_timestamp
        e_px = float(tr.entry_price)
        x_px = float(tr.exit_price) if tr.exit_price is not None else e_px
        qty = float(tr.entry_quantity)
        cost_basis = e_px * qty
        net = float(tr.net_pnl)
        sym_map = panel.ts_to_idx.get(sym, {})
        ei = sym_map.get(e_ts) if e_ts is not None else None
        xi = sym_map.get(x_ts) if x_ts is not None else None
        raw_e = float(panel.arrays[sym]["open"][ei]) if ei is not None else e_px
        if xi is not None:
            raw_x_col = "close" if tr.exit_reason == "end_of_backtest" else "open"
            raw_x = float(panel.arrays[sym][raw_x_col][xi])
        else:
            raw_x = x_px
        gross = (raw_x - raw_e) * qty
        slip = max(0.0, ((e_px - raw_e) + (raw_x - x_px)) * qty)
        fee = max(0.0, gross - net - slip)
        ret_pct = (net / cost_basis * 100.0) if cost_basis > 0 else 0.0
        total_cost_basis += cost_basis
        total_slip += slip
        total_fee_tax += fee
        total_gross += gross
        total_net += net
        if e_ts is not None:
            year_trades[e_ts.year] += 1

        mfe_high = 0.0
        mfe_close = 0.0
        if ei is not None and xi is not None and xi >= ei and e_px > 0:
            h_slice = panel.arrays[sym]["high"][ei : xi + 1]
            c_slice = panel.arrays[sym]["close"][ei : xi + 1]
            if len(h_slice):
                mfe_high = (float(np.nanmax(h_slice)) / e_px - 1.0) * 100.0
            if len(c_slice):
                    mfe_close = (float(np.nanmax(c_slice)) / e_px - 1.0) * 100.0

        if mfe_high >= 5.0 and net < 0.0:
            mfe5_rev_cnt += 1
            mfe5_rev_krw += net

        e_cci9 = np.nan
        e_atr = np.nan
        if e_ts is not None:
            si = panel.ts_to_idx.get(sym, {}).get(e_ts)
            if si is not None and si > 0:
                # 진입 신호는 전일(D) 종가 확정치 기준
                e_cci9 = float(panel.arrays[sym]["cci_9"][si - 1])
                e_atr = float(panel.arrays[sym]["atr_pct"][si - 1])
            snap = regime_snapshots.get(e_ts.date())
            reg_name = snap.state.value if snap is not None else "UNKNOWN"
        else:
            reg_name = "UNKNOWN"

        b_key = _exit_bucket(tr.exit_reason)
        rec = {
            "ret_pct": ret_pct,
            "net_pnl": net,
            "mfe_high": mfe_high,
            "mfe_close": mfe_close,
            "cci9_sig": e_cci9,
            "atr_sig": e_atr,
            "hold": (bar_idx.get(x_ts, 0) - bar_idx.get(e_ts, 0)) if (e_ts and x_ts) else 0,
        }
        by_exit[b_key].append(rec)
        by_regime[reg_name].append(rec)

    zero_years = [yr for yr in all_years if year_trades[yr] == 0]
    n_trades = len(trades)
    friction_total = total_slip + total_fee_tax
    exit_summary: dict[str, Any] = {}
    for k, rows in sorted(by_exit.items(), key=lambda kv: -len(kv[1])):
        rets = [r["ret_pct"] for r in rows]
        mh = [r["mfe_high"] for r in rows]
        mc = [r["mfe_close"] for r in rows]
        losers = sum(1 for v in rets if v < 0)
        wick_only = sum(1 for r in rows if r["mfe_high"] >= 5.0 and r["mfe_close"] < 5.0)
        exit_summary[k] = {
            "count": len(rows),
            "share_pct": round(len(rows) / n_trades * 100.0, 2) if n_trades else 0.0,
            "mean_ret_pct": round(float(np.mean(rets)), 2),
            "med_ret_pct": round(float(np.median(rets)), 2),
            "min_ret_pct": round(float(np.min(rets)), 2),
            "losing_pct": round(losers / len(rows) * 100.0, 1),
            "sum_net_m": round(sum(r["net_pnl"] for r in rows) / 1e6, 2),
            "mfe_high_med": round(float(np.median(mh)), 2),
            "mfe_close_med": round(float(np.median(mc)), 2),
            "mfe_gap_med": round(float(np.median(np.array(mh) - np.array(mc))), 2),
            "wick_only_ge5_cnt": wick_only,
        }

    regime_summary: dict[str, Any] = {}
    for k, rows in sorted(by_regime.items()):
        rets = [r["ret_pct"] for r in rows]
        cci_vals = [r["cci9_sig"] for r in rows if math.isfinite(r["cci9_sig"])]
        atr_vals = [r["atr_sig"] for r in rows if math.isfinite(r["atr_sig"])]
        regime_summary[k] = {
            "count": len(rows),
            "win_pct": round(sum(1 for v in rets if v > 0) / len(rows) * 100.0, 1),
            "sum_net_m": round(sum(r["net_pnl"] for r in rows) / 1e6, 2),
            "cci9_gt100_pct": round(
                sum(1 for v in cci_vals if v > 100.0) / len(cci_vals) * 100.0, 1
            )
            if cci_vals
            else 0.0,
            "atr_gt045_pct": round(sum(1 for v in atr_vals if v > 0.045) / len(atr_vals) * 100.0, 1)
            if atr_vals
            else 0.0,
        }

    return {
        "zero_years": zero_years,
        "year_trades": {str(yr): year_trades[yr] for yr in all_years},
        "gross_m": round(total_gross / 1e6, 2),
        "net_m": round(total_net / 1e6, 2),
        "friction_m": round(friction_total / 1e6, 2),
        "slip_m": round(total_slip / 1e6, 2),
        "fee_tax_m": round(total_fee_tax / 1e6, 2),
        "friction_per_trade_pct": round(
            (friction_total / total_cost_basis * 100.0), 3
        )
        if total_cost_basis > 0
        else 0.0,
        "mfe5_rev_cnt": mfe5_rev_cnt,
        "mfe5_rev_m": round(mfe5_rev_krw / 1e6, 2),
        "by_exit": exit_summary,
        "by_regime": regime_summary,
    }


def _run_variant(
    label: str,
    panel: StockPanel,
    timeline: list[datetime],
    defn: StrategyDefinition,
    regime_snapshots: dict[Any, Any],
    *,
    cost_mult: Decimal = Decimal("1"),
    pit_fn: Callable[[datetime], frozenset[str]] | None = None,
    cci9_entry_max: float | None = None,
) -> dict[str, Any]:
    """run_cci_tuned_study.run_strategy_backtest와 완전 동일 정합 실행 + 스크립트 내 cci9 상한 필터."""
    u = defn.universe
    c = defn.cci_tuning
    s = defn.sizing
    ex = defn.execution
    capital = DEFAULT_CAPITAL

    portfolio = PortfolioManager(capital)
    cost_model = build_research_cost_model(
        cost_mult,
        round_to_krx_tick=ex.round_to_krx_tick,
        etf_symbols=frozenset(ex.etf_symbols),
    )
    execution = ExecutionSimulator(cost_model=cost_model)
    strategy = create_strategy_for_definition(defn)
    risk = RiskManager(config=build_risk_config_from_definition(defn))
    engine = BacktestEngine(
        config=BacktestConfig(
            initial_capital=capital,
            start_date=timeline[0],
            end_date=timeline[-1],
            symbols=list(u.symbols),
            slot_count=s.slot_count,
        ),
        portfolio=portfolio,
        execution=execution,
        risk=risk,
    )
    ranker = CandidateRanker(defn.ranking)
    selector = CciTunedUniverseSelector.from_cache(u, panel.selector_cache, pit_universe=pit_fn)
    bar_index_by_ts = {ts: i for i, ts in enumerate(timeline)}
    entry_bar_idx: dict[str, int] = {}
    lockout_until_idx: dict[str, int] = {}
    fast_key = f"cci_{c.cci_fast_period}"
    slow_key = f"cci_{c.cci_slow_period}"

    def get_bar(symbol: str, ts: datetime) -> ExecutionBar:
        idx = panel.ts_to_idx.get(symbol, {}).get(ts)
        if idx is None:
            return ExecutionBar(
                symbol, ts, Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0")
            )
        arr = panel.arrays[symbol]
        return ExecutionBar(
            symbol=symbol,
            timestamp=ts,
            open=Decimal(str(round(float(arr["open"][idx])))),
            high=Decimal(str(round(float(arr["high"][idx])))),
            low=Decimal(str(round(float(arr["low"][idx])))),
            close=Decimal(str(round(float(arr["close"][idx])))),
            volume=Decimal(str(round(float(arr["volume"][idx])))),
        )

    def get_prev_close(symbol: str, ts: datetime) -> Decimal | None:
        idx = panel.ts_to_idx.get(symbol, {}).get(ts)
        if idx is None or idx < 1:
            return None
        px = float(panel.arrays[symbol]["close"][idx - 1])
        return Decimal(str(round(px))) if px > 0 else None

    def on_sell_filled(trade: Trade) -> None:
        if trade.exit_reason and trade.exit_reason.startswith(
            ("tp1_partial:", "profit_tp1_partial:")
        ):
            ep = getattr(strategy, "exit_policy", None)
            if ep is not None and hasattr(ep, "confirm_tp1_fill"):
                ep.confirm_tp1_fill(trade.symbol)

    def get_regime(ts: datetime) -> CoreRegimeGate | None:
        return CoreRegimeGate(regime_snapshots.get(ts.date()))

    def on_trade_closed(trade: Trade) -> None:
        if _should_lockout_on_close(trade, c.stop_lockout_bars):
            exit_i = bar_index_by_ts.get(trade.exit_timestamp) if trade.exit_timestamp else None
            if exit_i is not None:
                lockout_until_idx[trade.symbol] = exit_i + c.stop_lockout_bars

    def get_universe(ts: datetime) -> list[str]:
        today_i = bar_index_by_ts[ts]
        stage1_syms, stage2_syms = selector.select_staged(ts)
        eligible = [sym for sym in stage2_syms if lockout_until_idx.get(sym, -1) <= today_i]
        if defn.ranking.score_factors:
            ref_syms = stage2_syms if defn.ranking.rank_reference == "stage2" else stage1_syms
            ref_feats = selector.extract_factor_features(ts, ref_syms)
            scored = ranker.score_weighted_factors(
                ref_feats,
                eligible,
                defn.ranking.score_factors,
                max_candidates=defn.ranking.max_candidates,
            )
            return [sym for sym, _ in scored]
        _, candidates = selector.extract_ranking_features(
            ts,
            stage1_syms,
            eligible,
            cci_fast_period=c.cci_fast_period,
            cci_slow_period=c.cci_slow_period,
        )
        return [str(sym) for sym in ranker.rank(candidates)] if candidates else []

    def get_signal(symbol: str, ts: datetime) -> Any:
        idx = panel.ts_to_idx.get(symbol, {}).get(ts)
        if idx is None or idx < 120:
            return None
        arr = panel.arrays[symbol]
        pos = portfolio.get_position(symbol)
        today_i = bar_index_by_ts[ts]
        if pos is not None:
            entry_bar_idx.setdefault(symbol, today_i)
            bars_held = today_i - entry_bar_idx[symbol]
        else:
            entry_bar_idx.pop(symbol, None)
            bars_held = 0

        fast_arr = arr[fast_key]
        lookback = max(1, c.oversold_lookback_bars)
        prev_slice = fast_arr[max(0, idx - lookback) : idx]
        valid_prev = prev_slice[np.isfinite(prev_slice)]
        recent_min = float(np.min(valid_prev)) if len(valid_prev) > 0 else None

        def _f(v: float) -> float | None:
            return float(v) if math.isfinite(v) else None

        def _opt(col: str) -> float | None:
            col_arr = arr.get(col)
            return _f(col_arr[idx]) if col_arr is not None else None

        entry_atr_val: float | None = None
        if pos is not None:
            entry_ts = getattr(pos, "entry_timestamp", None)
            entry_i = (
                panel.ts_to_idx.get(symbol, {}).get(entry_ts) if entry_ts is not None else None
            )
            if entry_i is not None:
                entry_atr_val = _f(arr["atr_pct"][entry_i])

        features = {
            "rsi_14": _f(arr["rsi_14"][idx]),
            "cci_20": _f(arr["cci_20"][idx]),
            "cci_9": _f(arr["cci_9"][idx]),
            "cci_9_prev": _f(arr["cci_9"][idx - 1]),
            "cci_fast": _f(fast_arr[idx]),
            "cci_fast_prev": _f(fast_arr[idx - 1]),
            "cci_fast_recent_min": recent_min,
            "cci_slow": _f(arr[slow_key][idx]),
            "atr_pct": _f(arr["atr_pct"][idx]),
            "entry_atr_pct": entry_atr_val,
            "close_ma20": _f(arr["close_ma20"][idx]),
            "close_ma60": _f(arr["close_ma60"][idx]),
            "close_ma120": _opt("close_ma120"),
            "high_252_ratio": _opt("high_252_ratio"),
            "volume_ratio_20": _f(arr["volume_ratio_20"][idx]),
            "close_position": _f(arr["close_position"][idx]),
            "body_pct": _f(arr["body_pct"][idx]),
            "close": _opt("close"),
            "prev_high_20": _opt("prev_high_20"),
            "prev_high_55": _opt("prev_high_55"),
            "prev_low_10": _opt("prev_low_10"),
            "prev_low_15": _opt("prev_low_15"),
            "prev_low_20": _opt("prev_low_20"),
            "hl2": _opt("hl2"),
            "rvol_med_20": _opt("rvol_med_20"),
            "atr_14": _opt("atr_14"),
        }
        snap = regime_snapshots.get(ts.date())
        ctx = StrategyContext(
            timestamp=ts,
            symbol=symbol,
            market_state=_market_state_from_regime(snap),
            position_held=pos is not None,
            bars_since_entry=bars_held,
            has_sufficient_history=True,
            features=features,
            entry_price=float(pos.average_entry_price) if pos is not None else 0.0,
            current_price=float(arr["close"][idx]),
            entry_timestamp=pos.entry_timestamp if pos is not None else None,
        )
        sig = strategy.on_bar(ctx)
        # P0-10: 진입 게이트(cci9_entry_max)는 BUY 전용 — 청산 경로 절대 무접촉
        if (
            cci9_entry_max is not None
            and pos is None
            and sig is not None
            and sig.action == SignalAction.BUY
        ):
            cur_cci9 = features["cci_9"]
            if cur_cci9 is None or cur_cci9 > cci9_entry_max:
                return None
        return sig

    def _adtv_decimal(symbol: str, ts: datetime) -> Decimal | None:
        idx = panel.ts_to_idx.get(symbol, {}).get(ts)
        if idx is None:
            return None
        val = float(panel.arrays[symbol]["adtv_20"][idx])
        if not math.isfinite(val):
            return None
        return Decimal(str(val)) if val > 0 else Decimal("0")

    def get_order_qty(
        symbol: str,
        ts: datetime,
        bar: ExecutionBar,
        snap: PortfolioSnapshot,
        regime: RegimeGate | None,
    ) -> Decimal:
        px = bar.close if bar.close > 0 else bar.open
        if px <= 0:
            return Decimal("0")
        if regime is not None and (not regime.allow_new_entry or regime.max_gross_exposure <= 0):
            return Decimal("0")
        scale = float(regime.max_gross_exposure) if regime is not None else 1.0
        idx = panel.ts_to_idx[symbol][ts]
        arr = panel.arrays[symbol]
        adtv_val = float(arr["adtv_20"][idx])
        atr_pct_val = float(arr["atr_pct"][idx])
        return compute_entry_quantity(
            SizingInput(
                equity=snap.equity,
                cash=snap.cash,
                price=px,
                sizing=s,
                cci_atr_stop_mult=resolve_effective_atr_stop_mult(defn),
                participation_cap=u.participation_cap,
                atr_pct=atr_pct_val if math.isfinite(atr_pct_val) else None,
                adtv_20=adtv_val if math.isfinite(adtv_val) else None,
                exposure_scale=scale,
                current_total_exposure=snap.total_exposure,
            )
        )

    gap_stop = (
        Decimal(str(s.gap_emergency_stop_pct)) if s.gap_emergency_stop_pct is not None else None
    )
    result = engine.run(
        timeline=timeline,
        get_bar=get_bar,
        get_signal=get_signal,
        get_regime=get_regime,
        get_universe=get_universe,
        get_order_qty=get_order_qty,
        max_daily_new_positions=s.max_daily_new_positions,
        get_prev_close=get_prev_close,
        on_trade_closed=on_trade_closed,
        on_sell_filled=on_sell_filled,
        enable_daily_mtm=True,
        max_open_gap_pct=Decimal(str(s.max_open_gap_pct))
        if s.max_open_gap_pct is not None
        else None,
        gap_emergency_stop_pct=gap_stop,
        get_adtv_20=_adtv_decimal,
        cost_buffer_pct=Decimal(str(s.cost_buffer_pct)),
        block_limit_down_sell=ex.block_limit_down_sell,
        block_zero_volume=ex.block_zero_volume,
    )
    eq = [float(e.total_equity) for e in result.equity_curve]
    metrics = _compute_metrics(eq, result.trades, timeline, float(capital))
    diag = _trade_mfe_and_stats(panel, result.trades, timeline, regime_snapshots)
    final_prices = {
        p.symbol: p.current_price for p in portfolio.get_positions() if p.current_price > 0
    }
    invariants_ok = not portfolio.verify_invariants(final_prices)
    return {
        "label": label,
        "cost_mult": float(cost_mult),
        "invariants_ok": invariants_ok,
        **metrics,
        **diag,
    }


def _compact_row(r1: dict[str, Any], r2: dict[str, Any]) -> dict[str, Any]:
    by_ex = r1["by_exit"]
    pts = by_ex.get("profit_trailing_stop", {})
    dual = by_ex.get("dual_trend_exit_10", {})
    step = by_ex.get("step_atr_stop", {})
    return {
        "label": r1["label"],
        "ret_1x": round(r1["total_return_pct"], 2),
        "cagr_1x": round(r1["cagr_pct"], 2),
        "mdd_1x": round(r1["max_drawdown_pct"], 2),
        "sr_1x": round(r1["sharpe_ratio"], 2),
        "n": int(r1["trades"]),
        "win": round(r1["win_rate_pct"], 1),
        "pf": round(r1["profit_factor"], 2),
        "hold": round(r1["avg_hold_bars"], 1),
        "ret_2x": round(r2["total_return_pct"], 2),
        "sr_2x": round(r2["sharpe_ratio"], 2),
        "pf_2x": round(r2["profit_factor"], 2),
        "zero_years": r1["zero_years"],
        "friction_m": r1["friction_m"],
        "fric_per_tr_pct": r1["friction_per_trade_pct"],
        "mfe5_rev_cnt": r1["mfe5_rev_cnt"],
        "mfe5_rev_m": r1["mfe5_rev_m"],
        "pts_cnt": pts.get("count", 0),
        "pts_share": pts.get("share_pct", 0.0),
        "pts_mean": pts.get("mean_ret_pct", 0.0),
        "pts_lose_pct": pts.get("losing_pct", 0.0),
        "dual_cnt": dual.get("count", 0),
        "dual_share": dual.get("share_pct", 0.0),
        "dual_mean": dual.get("mean_ret_pct", 0.0),
        "step_cnt": step.get("count", 0),
        "step_mean": step.get("mean_ret_pct", 0.0),
        "invariants_ok": bool(r1["invariants_ok"] and r2["invariants_ok"]),
    }


def _fmt_md_table(rows: list[dict[str, Any]], *, show_exit_share: bool = False) -> list[str]:
    if show_exit_share:
        lines = [
            "| 설정 | 1x 수익 | MDD | SR | N | 승률 | PF | 2x 수익 | 2x SR | MFE5역전(건/백만) | PTS(비중/평균/손실%) | Dual(비중/평균%) | 0거래연 |",
            "|:--|---:|---:|---:|---:|---:|---:|---:|---:|--:|:--|:--|:--|",
        ]
        for r in rows:
            lines.append(
                f"| `{r['label']}` | {r['ret_1x']:+.2f}% | {r['mdd_1x']:.2f}% | {r['sr_1x']:+.2f} | "
                f"{r['n']} | {r['win']:.1f}% | {r['pf']:.2f} | {r['ret_2x']:+.2f}% | {r['sr_2x']:+.2f} | "
                f"{r['mfe5_rev_cnt']}/{r['mfe5_rev_m']:+.2f} | "
                f"{r['pts_share']:.1f}%/{r['pts_mean']:+.2f}%/{r['pts_lose_pct']:.1f}% | "
                f"{r['dual_share']:.1f}%/{r['dual_mean']:+.2f}% | {r['zero_years']} |"
            )
        return lines

    lines = [
        "| 설정 | 1x 수익 | MDD | SR | N | 승률 | PF | 보유일 | 2x 수익 | 2x SR | 마찰(백만/건%) | MFE5역전(건/백만) | 0거래연 |",
        "|:--|---:|---:|---:|---:|---:|---:|---:|---:|---:|:--|--:|:--|",
    ]
    for r in rows:
        lines.append(
            f"| `{r['label']}` | {r['ret_1x']:+.2f}% | {r['mdd_1x']:.2f}% | {r['sr_1x']:+.2f} | "
            f"{r['n']} | {r['win']:.1f}% | {r['pf']:.2f} | {r['hold']:.1f} | "
            f"{r['ret_2x']:+.2f}% | {r['sr_2x']:+.2f} | "
            f"{r['friction_m']:.2f}/{r['fric_per_tr_pct']:.2f}% | "
            f"{r['mfe5_rev_cnt']}/{r['mfe5_rev_m']:+.2f} | {r['zero_years']} |"
        )
    return lines


def main() -> None:
    t0 = time.perf_counter()
    n_trials_before = count_ledger_trials(_LEDGER_PATH)
    base_def = load_strategy_definition(_PRESET_PATH)
    validate_strategy_definition(base_def)

    print(f"[1/6] 벤치마크·패널·CoreRegime(FR+B60) 로드 (n_trials={n_trials_before})...")
    bench = pd.read_pickle(_BENCH_PATH)
    bench.index = pd.to_datetime(bench.index).tz_localize(None)
    if bench.index.max() > pd.Timestamp(IS_END):
        raise SystemExit(f"OOS detected in benchmark: {bench.index.max().date()}")

    panel = _load_stock_panel(_STOCKS_DIR, max_date=IS_END, allow_oos=False)
    regime_cfg = CoreRegimeConfig(enable_fast_reclaim=True)
    breadth_60 = _compute_causal_breadth60_ew_all(panel, bench.index, ma_window=60)
    snaps = evaluate_series(bench, cfg=regime_cfg, breadth_60=breadth_60)
    regime_snapshots = {s.asof: s for s in snaps}

    print("[2/6] PIT 시가총액 Top-150 스냅샷 구축 (외부 API 0회)...")
    pit_payload = json.loads(_PIT_MCAP_PATH.read_text(encoding="utf-8"))
    unadj_closes = {
        str(c): {date.fromisoformat(k): float(v) for k, v in m.items()}
        for c, m in pit_payload["unadjusted_closes"].items()
    }
    share_records = load_share_count_records(_PIT_MCAP_PATH, end=_IS_END_DATE)
    cleaned_shares, dropped_shares = sanitize_share_records_causal(share_records, unadj_closes)
    snap_dates = sorted(
        {dt for m in unadj_closes.values() for dt in m if IS_START_DATE <= dt <= _IS_END_DATE}
    )
    pit_snap = compute_pit_mcap_universe(
        cleaned_shares,
        unadj_closes,
        snap_dates,
        top_n=_PIT_TOP_N,
        valid_codes=frozenset(panel.raw_dfs),
    )
    pit_fn = _make_causal_pit_fn(pit_snap.top_n_universe)
    print(f"  - 스냅샷 {len(snap_dates)}회, 이상치 주식수 제외 {dropped_shares}건")

    all_dates = sorted(
        d.to_pydatetime()
        for d in bench.index
        if pd.Timestamp(TRAIN_START) <= d <= pd.Timestamp(VAL_END)
    )
    train_tl = [d for d in all_dates if TRAIN_START <= d <= TRAIN_END]
    val_tl = [d for d in all_dates if VAL_START <= d <= VAL_END]

    print("[3/6] 인과성(prefix_invariance) & score_factors 결측률 선검증...")
    prefix_chk = _check_prefix_invariance(
        panel, bench, regime_cfg, cleaned_shares, unadj_closes, snap_dates
    )
    print(f"  - prefix_invariance={prefix_chk['prefix_invariance']} {prefix_chk}")
    if not prefix_chk["prefix_invariance"]:
        raise SystemExit(f"Causality check failed: {prefix_chk}")

    readiness = _check_score_factors_readiness(panel, all_dates, base_def, pit_fn)
    print(f"  - score_factors whitelist_ok={readiness['whitelist_ok']}")
    if not readiness["whitelist_ok"]:
        raise SystemExit("score_factors feature not in _VALID_RANKING_FEATURES")

    # Track 1 정의 목록
    def _rank_def(*rules: tuple[str, float, bool]) -> RankingDefinition:
        return RankingDefinition(
            rules=[],
            max_candidates=base_def.ranking.max_candidates,
            score_factors=[
                WeightedFactorRule(feature=f, weight=w, higher_is_better=h) for f, w, h in rules
            ],
            rank_reference="stage1",
        )

    def _u(adtv: float, *, oh: bool = False, atr: float = 0.07, rvol: float = _NO_RVOL_CAP) -> Any:
        return replace(
            base_def.universe,
            min_adtv20=adtv,
            use_overheat_guard=oh,
            max_atr_pct=atr,
            max_rvol_med20=rvol,
        )

    w0_def = base_def
    w1_def = replace(base_def, strategy_id="h029_w1_pit150", universe=_u(1e9))
    w2_def = replace(base_def, strategy_id="h029_w2_pit150_adtv30", universe=_u(3e9))
    w3a_def = replace(base_def, strategy_id="h029_w3a_atr045", universe=_u(3e9, oh=True, atr=0.045))
    w3b_def = replace(base_def, strategy_id="h029_w3b_atr055", universe=_u(3e9, oh=True, atr=0.055))
    w3c_def = replace(base_def, strategy_id="h029_w3c_atr070", universe=_u(3e9, oh=True, atr=0.070))
    w4b_def = replace(
        base_def, strategy_id="h029_w4b_rvol35", universe=_u(3e9, oh=True, atr=0.055, rvol=3.5)
    )
    w4c_def = replace(
        base_def, strategy_id="h029_w4c_rvol35", universe=_u(3e9, oh=True, atr=0.070, rvol=3.5)
    )

    for d_chk in (w0_def, w1_def, w2_def, w3a_def, w3b_def, w3c_def, w4b_def, w4c_def):
        validate_strategy_definition(d_chk)

    track1_specs: list[
        tuple[str, StrategyDefinition, Callable[[datetime], frozenset[str]] | None, float | None]
    ] = [
        ("W0_Base", w0_def, None, None),
        ("W1_PIT150", w1_def, pit_fn, None),
        ("W2_PIT150_ADTV30", w2_def, pit_fn, None),
        ("W3a_W2_ATR045", w3a_def, pit_fn, None),
        ("W3b_W2_ATR055", w3b_def, pit_fn, None),
        ("W3c_W2_ATR070", w3c_def, pit_fn, None),
        ("W4b_W3b_RVOL35", w4b_def, pit_fn, None),
        ("W4c_W3c_RVOL35", w4c_def, pit_fn, None),
        # 1B: score_factors (stage1 기준, 기각된 상향 팩터 배제)
        ("W0_R1_atr_inv", replace(w0_def, ranking=_rank_def(("atr_pct", 1.0, False))), None, None),
        ("W0_R2_cci9_inv", replace(w0_def, ranking=_rank_def(("cci_9", 1.0, False))), None, None),
        (
            "W0_R3_eq_atr_cci9",
            replace(w0_def, ranking=_rank_def(("atr_pct", 0.5, False), ("cci_9", 0.5, False))),
            None,
            None,
        ),
        (
            "W2_R1_atr_inv",
            replace(w2_def, ranking=_rank_def(("atr_pct", 1.0, False))),
            pit_fn,
            None,
        ),
        ("W2_R2_cci9_inv", replace(w2_def, ranking=_rank_def(("cci_9", 1.0, False))), pit_fn, None),
        (
            "W2_R3_eq_atr_cci9",
            replace(w2_def, ranking=_rank_def(("atr_pct", 0.5, False), ("cci_9", 0.5, False))),
            pit_fn,
            None,
        ),
        # 1C: 스크립트 내 cci_9 상한 꼬리 필터 (loader.py 검증 무변경)
        ("W0_C_cci9_le90", w0_def, None, 90.0),
        ("W0_C_cci9_le100", w0_def, None, 100.0),
        ("W0_C_cci9_le120", w0_def, None, 120.0),
        ("W2_C_cci9_le90", w2_def, pit_fn, 90.0),
        ("W2_C_cci9_le100", w2_def, pit_fn, 100.0),
        ("W2_C_cci9_le120", w2_def, pit_fn, 120.0),
    ]

    print(f"[4/6] Track 1 실행 ({len(track1_specs)}종 × Train/Val × 1x/2x)...")
    t1_train: list[dict[str, Any]] = []
    t1_val: list[dict[str, Any]] = []
    w0_train_full: dict[str, Any] = {}
    w0_val_full: dict[str, Any] = {}
    w2_train_full: dict[str, Any] = {}
    w2_val_full: dict[str, Any] = {}

    for label, spec, pfn, ccap in track1_specs:
        tr1 = _run_variant(
            label,
            panel,
            train_tl,
            spec,
            regime_snapshots,
            cost_mult=Decimal("1"),
            pit_fn=pfn,
            cci9_entry_max=ccap,
        )
        tr2 = _run_variant(
            label,
            panel,
            train_tl,
            spec,
            regime_snapshots,
            cost_mult=Decimal("2"),
            pit_fn=pfn,
            cci9_entry_max=ccap,
        )
        vl1 = _run_variant(
            label,
            panel,
            val_tl,
            spec,
            regime_snapshots,
            cost_mult=Decimal("1"),
            pit_fn=pfn,
            cci9_entry_max=ccap,
        )
        vl2 = _run_variant(
            label,
            panel,
            val_tl,
            spec,
            regime_snapshots,
            cost_mult=Decimal("2"),
            pit_fn=pfn,
            cci9_entry_max=ccap,
        )
        t1_train.append(_compact_row(tr1, tr2))
        t1_val.append(_compact_row(vl1, vl2))
        if label == "W0_Base":
            w0_train_full, w0_val_full = tr1, vl1
        elif label == "W2_PIT150_ADTV30":
            w2_train_full, w2_val_full = tr1, vl1
        print(
            f"  {label:20s} | TR {tr1['total_return_pct']:+6.2f}% "
            f"(SR {tr1['sharpe_ratio']:+.2f}, N={tr1['trades']:3d}, 2x {tr2['total_return_pct']:+6.2f}%)"
            f" | VL {vl1['total_return_pct']:+6.2f}% "
            f"(SR {vl1['sharpe_ratio']:+.2f}, N={vl1['trades']:3d}, 2x {vl2['total_return_pct']:+6.2f}%)"
        )

    # 정합성 Assertion (paper_vts_v2 기존 결과와 0-diff 검증)
    assert (
        abs(w0_train_full["total_return_pct"] - (-9.09)) < 0.05
        and w0_train_full["trades"] == 241
    ), f"W0 IS-Train parity mismatch: {w0_train_full['total_return_pct']}, N={w0_train_full['trades']}"
    assert (
        abs(w0_val_full["total_return_pct"] - 9.61) < 0.05 and w0_val_full["trades"] == 104
    ), f"W0 IS-Val parity mismatch: {w0_val_full['total_return_pct']}, N={w0_val_full['trades']}"
    print("  [PASS] W0_Base exact parity verified (IS-Train -9.09%/N=241, IS-Val +9.61%/N=104)")

    # 연도별 탈락 사유 집계 (고변동 연도 모수 고갈 감시)
    print("  - 연도별 탈락 사유(rejection_counts) 집계 (W3a_ATR045 / W4b_RVOL35)...")
    rej_w3a = _compute_yearly_rejection_counts(panel, all_dates, w3a_def, pit_fn)
    rej_w4b = _compute_yearly_rejection_counts(panel, all_dates, w4b_def, pit_fn)

    # Track 2: Zone 2 이익 잠금 2축 분리 + E-2 Chandelier + E-3 High vs Close MFE
    def _ex(act: float, lock: float, trail: float | None = None) -> Any:
        return replace(
            base_def.exit,
            profit_activate_pct=act,
            profit_lock_pct=lock,
            trail_atr_mult=trail,
            trail_use_current_atr=True,
        )

    exit_specs: list[tuple[str, Any]] = [
        ("E0_a05_l020", _ex(0.05, 0.020, None)),
        # E-1a: activate=0.06 고정축
        ("E1a_a06_l020", _ex(0.06, 0.020, None)),
        ("E1a_a06_l025", _ex(0.06, 0.025, None)),
        ("E1a_a06_l030", _ex(0.06, 0.030, None)),
        ("E1a_a06_l035", _ex(0.06, 0.035, None)),
        # E-1b: lock=0.025 고정축 (a06_l025는 위와 중복 제외)
        ("E1b_a05_l025", _ex(0.05, 0.025, None)),
        ("E1b_a07_l025", _ex(0.07, 0.025, None)),
        # E-2: Chandelier 래칫 병행 (이중 이탈 우회 및 우측 꼬리 계측)
        ("E2a_a05_l020_tr25", _ex(0.05, 0.020, 2.5)),
        ("E2b_a05_l020_tr30", _ex(0.05, 0.020, 3.0)),
    ]

    print(f"[5/6] Track 2 실행 ({len(exit_specs)}종 × {{W0, W2}} × Train/Val × 1x/2x)...")
    t2_results: dict[str, dict[str, list[dict[str, Any]]]] = {
        "W0_Base": {"train": [], "val": []},
        "W2_PIT150_ADTV30": {"train": [], "val": []},
    }
    for pool_name, pool_def, pfn in (
        ("W0_Base", w0_def, None),
        ("W2_PIT150_ADTV30", w2_def, pit_fn),
    ):
        print(f"  -- Entry Pool: {pool_name} --")
        for elabel, ex_def in exit_specs:
            spec = replace(pool_def, exit=ex_def)
            validate_strategy_definition(spec)
            tr1 = _run_variant(
                elabel, panel, train_tl, spec, regime_snapshots, cost_mult=Decimal("1"), pit_fn=pfn
            )
            tr2 = _run_variant(
                elabel, panel, train_tl, spec, regime_snapshots, cost_mult=Decimal("2"), pit_fn=pfn
            )
            vl1 = _run_variant(
                elabel, panel, val_tl, spec, regime_snapshots, cost_mult=Decimal("1"), pit_fn=pfn
            )
            vl2 = _run_variant(
                elabel, panel, val_tl, spec, regime_snapshots, cost_mult=Decimal("2"), pit_fn=pfn
            )
            t2_results[pool_name]["train"].append(_compact_row(tr1, tr2))
            t2_results[pool_name]["val"].append(_compact_row(vl1, vl2))
            print(
                f"    {elabel:18s} | TR {tr1['total_return_pct']:+6.2f}% (2x {tr2['total_return_pct']:+6.2f}%) "
                f"| VL {vl1['total_return_pct']:+6.2f}% (2x {vl2['total_return_pct']:+6.2f}%)"
            )

    n_trials_after = count_ledger_trials(_LEDGER_PATH)
    assert n_trials_before == n_trials_after, (
        f"Ledger mutated! {n_trials_before} -> {n_trials_after}"
    )
    elapsed = round(time.perf_counter() - t0, 1)

    print("[6/6] JSON 및 Markdown 리포트 저장...")
    payload: dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "elapsed_sec": elapsed,
        "n_trials_before": n_trials_before,
        "n_trials_after": n_trials_after,
        "oos_sealed": True,
        "is_window": {
            "train": [TRAIN_START.date().isoformat(), TRAIN_END.date().isoformat()],
            "val": [VAL_START.date().isoformat(), VAL_END.date().isoformat()],
        },
        "prefix_invariance": prefix_chk,
        "score_factors_readiness": readiness,
        "track1_train": t1_train,
        "track1_val": t1_val,
        "track1_d_regime_w0": {
            "train": w0_train_full["by_regime"],
            "val": w0_val_full["by_regime"],
        },
        "track1_d_regime_w2": {
            "train": w2_train_full["by_regime"],
            "val": w2_val_full["by_regime"],
        },
        "rejection_counts_yearly": {"W3a_W2_ATR045": rej_w3a, "W4b_W3b_RVOL35": rej_w4b},
        "track2": t2_results,
        "e3_high_vs_close_mfe": {
            "W0_Base": {"train": w0_train_full["by_exit"], "val": w0_val_full["by_exit"]},
            "W2_PIT150_ADTV30": {"train": w2_train_full["by_exit"], "val": w2_val_full["by_exit"]},
        },
        "dsr_hurdle_note": {
            "n_next": n_trials_after + 1,
            "is_7_56y_min_ann_sharpe": 1.4384,
            "full_10_5y_min_ann_sharpe": 1.2192,
        },
    }
    _OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    md: list[str] = [
        "# 0-Trial Step0 진단 보고서 — Track 1 (`H-029`) & Track 2 (`Zone 2` 이익 잠금)",
        "",
        f"- **실행일**: `{payload['generated_at']}` | **소요**: `{elapsed}s` | **0-Trial** (`n_trials={n_trials_before} → {n_trials_after}` 불변)",
        f"- **인과성**: `prefix_invariance={prefix_chk['prefix_invariance']}` (cutoff `{prefix_chk['cutoff']}`, feature_max_diff `{prefix_chk['feature_max_diff']:.2e}`, regime_ok `{prefix_chk['regime_ok']}`, pit_ok `{prefix_chk['pit_ok']}`)",
        "- **정합성**: `W0_Base` `IS-Train -9.09% (N=241)` / `IS-Val +9.61% (N=104)` exact parity 통과 | **`OOS(2024+)` 봉인** | **외부 API 0회**",
        "- **DSR 허들 (`n_next=54`)**: `IS_7.56y >= 1.4384` / `Full_10.5y >= 1.2192`",
        "",
        "## 1. Track 1 — `IS-Train (2016-04~2020-12)` (`1A` 워터폴 · `1B` `score_factors` · `1C` `cci_9` 상한)",
        "",
        *_fmt_md_table(t1_train),
        "",
        "## 2. Track 1 — `IS-Val (2021-01~2023-12)`",
        "",
        *_fmt_md_table(t1_val),
        "",
        "## 3. Track 1 `1D` — 레짐별 진입 귀속 (`W0_Base` vs `W2_PIT150_ADTV30`)",
        "",
        "| 풀 | 구간 | 레짐 | 건수 | 승률 | 순손익(백만) | `CCI9>100` 비중 | `ATR>4.5%` 비중 |",
        "|:--|:--|:--|---:|---:|---:|---:|---:|",
    ]
    for pname, reg_map in (
        ("W0_Base", payload["track1_d_regime_w0"]),
        ("W2_PIT150_ADTV30", payload["track1_d_regime_w2"]),
    ):
        for sp_name in ("train", "val"):
            for rname, rv in reg_map[sp_name].items():
                md.append(
                    f"| `{pname}` | `{sp_name}` | `{rname}` | {rv['count']} | {rv['win_pct']:.1f}% | "
                    f"{rv['sum_net_m']:+.2f} | {rv['cci9_gt100_pct']:.1f}% | {rv['atr_gt045_pct']:.1f}% |"
                )

    md += [
        "",
        "## 4. `score_factors` 결측 제외율 및 연도별 탈락 사유 (`W3a_ATR045` / `W4b_RVOL35`)",
        "",
        '### 4-1. `rank_reference="stage1"` 결측 무음 제외율 (5일 샘플링)',
        "| 연도 | Stage1 관측 | 제외 건수 | 제외율 | `atr_pct` 결측 | `cci_9` 결측 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for yr, rv in readiness["by_year"].items():
        md.append(
            f"| {yr} | {rv['stage1_obs']} | {rv['dropped_any']} | {rv['drop_pct']:.3f}% | "
            f"{rv['missing_atr_pct']} | {rv['missing_cci9']} |"
        )

    for wname, rmap in (("W3a_W2_ATR045", rej_w3a), ("W4b_W3b_RVOL35", rej_w4b)):
        md += [
            "",
            f"### 4-2. 연도별 `SelectionResult.rejection_counts` (`{wname}`, 2일 샘플링)",
            "| 연도 | S1 평균 | S2 평균 | S2=0일 | 주요 탈락 사유 |",
            "|---|---:|---:|---:|:--|",
        ]
        for yr, rv in rmap.items():
            top_rej = ", ".join(f"{k}:{v}" for k, v in list(rv["rejection_counts"].items())[:5])
            md.append(
                f"| {yr} | {rv['s1_avg']:.1f} | {rv['s2_avg']:.1f} | {rv['s2_zero_sampled_days']} | {top_rej} |"
            )

    md += [
        "",
        "## 5. Track 2 — `Zone 2` 이익 잠금 2축 분리 & `E-2` `Chandelier` (청산 비중 전이 포함)",
    ]
    for pool_name in ("W0_Base", "W2_PIT150_ADTV30"):
        md += [
            "",
            f"### 5-{1 if pool_name == 'W0_Base' else 2}. Entry Pool: `{pool_name}` — `IS-Train`",
            "",
            *_fmt_md_table(t2_results[pool_name]["train"], show_exit_share=True),
            "",
            f"### 5-{1 if pool_name == 'W0_Base' else 2}b. Entry Pool: `{pool_name}` — `IS-Val`",
            "",
            *_fmt_md_table(t2_results[pool_name]["val"], show_exit_share=True),
        ]

    md += [
        "",
        "## 6. Track 2 `E-3` — `High` vs `Close` `MFE` 괴리 분해 (`L4` 실시간 폴링 판단 근거)",
        "",
        "| 풀 | 구간 | 청산 사유 | 건수 | 비중 | 평균수익 | 손실% | `MFE_high` 중앙 | `MFE_close` 중앙 | 괴리 중앙 | 윗꼬리전용(>=5%) |",
        "|:--|:--|:--|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for pname in ("W0_Base", "W2_PIT150_ADTV30"):
        for sp_name in ("train", "val"):
            for ek, ev in payload["e3_high_vs_close_mfe"][pname][sp_name].items():
                if ek not in (
                    "profit_trailing_stop",
                    "step_atr_stop",
                    "dual_trend_exit_10",
                    "atr_stop",
                    "gap_emergency_stop",
                ):
                    continue
                md.append(
                    f"| `{pname}` | `{sp_name}` | `{ek}` | {ev['count']} | {ev['share_pct']:.1f}% | "
                    f"{ev['mean_ret_pct']:+.2f}% | {ev['losing_pct']:.1f}% | "
                    f"{ev['mfe_high_med']:+.2f}% | {ev['mfe_close_med']:+.2f}% | "
                    f"{ev['mfe_gap_med']:+.2f}%p | {ev['wick_only_ge5_cnt']} |"
                )

    _OUT_MD.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"[DONE] elapsed={elapsed}s -> {_OUT_MD.name}, {_OUT_JSON.name}")


if __name__ == "__main__":
    main()
