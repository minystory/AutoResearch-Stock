"""Nested IS Ablation & 3종 유동성 프리셋 비교 연구 러너 (ADR-040).

사용:
  $env:PYTHONPATH="trading_engine/src;."
  .venv\\Scripts\\python.exe trading_engine/scripts/run_cci_tuned_study.py

OOS(2024-01-01+)는 --allow-oos 없이는 fail-closed로 차단한다.
"""

# ruff: noqa: T201, PLR0913, PLR0915, PLR2004, DTZ001

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Callable, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from trading_engine.backtest.engine import BacktestConfig, BacktestEngine, Trade  # noqa: E402
from trading_engine.backtest.rebalance import (  # noqa: E402
    rebalance_config_from_definition,
)
from trading_engine.evaluation.analyzer import (  # noqa: E402
    PerformanceAnalyzer,
    summarize_trades_health,
)
from trading_engine.execution.cost_model import build_research_cost_model  # noqa: E402
from trading_engine.execution.execution_models import ExecutionBar  # noqa: E402
from trading_engine.execution.execution_simulator import ExecutionSimulator  # noqa: E402
from trading_engine.features.engine import FeatureEngine  # noqa: E402
from trading_engine.portfolio.portfolio_manager import PortfolioManager  # noqa: E402
from trading_engine.portfolio.portfolio_snapshot import PortfolioSnapshot  # noqa: E402
from trading_engine.risk.position_sizer import (  # noqa: E402
    SizingInput,
    build_target_weights,
    compute_entry_quantity,
)
from trading_engine.risk.risk_manager import RiskManager  # noqa: E402
from trading_engine.strategy.baseline import create_baseline  # noqa: E402
from trading_engine.strategy.candidate_ranker import CandidateRanker  # noqa: E402
from trading_engine.strategy.cci9_pullback import create_cci9_pullback  # noqa: E402
from trading_engine.strategy.cci_tuned import create_strategy_for_definition  # noqa: E402
from trading_engine.strategy.context import StrategyContext  # noqa: E402
from trading_engine.strategy.market_state import RegimeGate  # noqa: E402
from trading_engine.strategy.models import MarketState  # noqa: E402
from trading_engine.strategy.universe_selector import (  # noqa: E402
    CciTunedUniverseSelector,
    FundamentalSnapshot,
    SelectorPanelCache,
    is_krx_common_stock_code,
)
from trading_engine.strategy_def.loader import (  # noqa: E402
    build_risk_config_from_definition,
    is_stop_lockout_reason,
    load_strategy_definition,
    resolve_effective_atr_stop_mult,
    strategy_definition_fingerprint,
    validate_strategy_definition,
)
from trading_engine.strategy_def.schemas import (  # noqa: E402
    StrategyDefinition,
)

IS_END = datetime(2023, 12, 31)
TRAIN_START = datetime(2016, 4, 1)
TRAIN_END = datetime(2020, 12, 31)
VAL_START = datetime(2021, 1, 1)
VAL_END = datetime(2023, 12, 31)
DEFAULT_CAPITAL = Decimal("50000000")


class CoreRegimeGate:
    """CoreRegimeEngine v2 스냅샷 어댑터."""

    def __init__(self, snapshot: Any | None) -> None:
        self._snap = snapshot

    @property
    def allow_new_entry(self) -> bool:
        return bool(self._snap is not None and self._snap.allow_new_entry)

    @property
    def max_gross_exposure(self) -> float:
        return float(self._snap.max_gross_exposure) if self._snap is not None else 0.0

    @property
    def forced_reduce_pct(self) -> float:
        return float(self._snap.forced_reduce_pct) if self._snap is not None else 0.0


def _market_state_from_regime(snapshot: Any | None) -> MarketState:
    if snapshot is None:
        return MarketState.UNKNOWN
    state = snapshot.state.value if hasattr(snapshot.state, "value") else str(snapshot.state)
    if state == "NORMAL_TREND":
        return MarketState.TREND_UP
    if state == "NORMAL_RANGE":
        return MarketState.RANGE
    if state == "STRESS":
        return MarketState.HIGH_VOLATILITY
    if state in {"BEAR", "CRISIS"}:
        return MarketState.TREND_DOWN
    return MarketState.UNKNOWN


class StockPanel:
    """사전 계산된 OHLCV·피처 고속 조회 컨테이너 (인과성 100% 보존)."""

    def __init__(
        self,
        raw_dfs: dict[str, pd.DataFrame],
        feats: dict[str, pd.DataFrame],
    ) -> None:
        self.raw_dfs = raw_dfs
        self.feats = feats
        self.ts_to_idx: dict[str, dict[datetime, int]] = {}
        self.arrays: dict[str, dict[str, np.ndarray]] = {}
        self.date_to_symbols: dict[datetime, list[str]] = {}

        for sym, df in raw_dfs.items():
            ts_list = [t.to_pydatetime() for t in df["timestamp"]]
            self.ts_to_idx[sym] = {ts: i for i, ts in enumerate(ts_list)}
            for ts in ts_list:
                self.date_to_symbols.setdefault(ts, []).append(sym)
            f = feats[sym]
            self.arrays[sym] = {
                "open": df["open"].to_numpy(dtype=float),
                "high": df["high"].to_numpy(dtype=float),
                "low": df["low"].to_numpy(dtype=float),
                "close": df["close"].to_numpy(dtype=float),
                "volume": df["volume"].to_numpy(dtype=float),
                "rsi_14": f["rsi_14"].to_numpy(dtype=float),
                "cci_9": f["cci_9"].to_numpy(dtype=float),
                "cci_14": f["cci_14"].to_numpy(dtype=float),
                "cci_20": f["cci_20"].to_numpy(dtype=float),
                "cci_40": f["cci_40"].to_numpy(dtype=float),
                "adtv_20": f["adtv_20"].to_numpy(dtype=float),
                "atr_14": f["atr_14"].to_numpy(dtype=float),
                "atr_pct": f["atr_pct"].to_numpy(dtype=float),
                "close_ma20": f["close_ma20"].to_numpy(dtype=float),
                "close_ma60": f["close_ma60"].to_numpy(dtype=float),
                "close_ma120": f["close_ma120"].to_numpy(dtype=float),
                "ma20_slope_5d": f["ma20_slope_5d"].to_numpy(dtype=float),
                "volume_ratio_20": f["volume_ratio_20"].to_numpy(dtype=float),
                "close_position": f["close_position"].to_numpy(dtype=float),
                "body_pct": f["body_pct"].to_numpy(dtype=float),
                "return_60d": f["return_60d"].to_numpy(dtype=float),
                "pullback_depth_atr": f["pullback_depth_atr"].to_numpy(dtype=float),
                "rvol_med_20": f["rvol_med_20"].to_numpy(dtype=float),
                "log_vol_z_20": f["log_vol_z_20"].to_numpy(dtype=float),
                "buy_pressure": f["buy_pressure"].to_numpy(dtype=float),
                "er_60": f["er_60"].to_numpy(dtype=float),
                "signed_er_60": f["signed_er_60"].to_numpy(dtype=float),
                "high_252_ratio": f["high_252_ratio"].to_numpy(dtype=float),
                "prev_high_20": f["prev_high_20"].to_numpy(dtype=float),
                "prev_high_55": f["prev_high_55"].to_numpy(dtype=float),
                "prev_low_10": f["prev_low_10"].to_numpy(dtype=float),
                "prev_low_15": f["prev_low_15"].to_numpy(dtype=float),
                "prev_low_20": f["prev_low_20"].to_numpy(dtype=float),
                "hl2": f["hl2"].to_numpy(dtype=float),
            }
        for syms in self.date_to_symbols.values():
            syms.sort()

        self.selector_cache = SelectorPanelCache(
            row_index=self.ts_to_idx,
            date_to_symbols=self.date_to_symbols,
            price_arrays={
                sym: {k: arr[k] for k in ("open", "high", "low", "close", "volume")}
                for sym, arr in self.arrays.items()
            },
            feature_arrays=self.arrays,
            feature_lengths={sym: len(df) for sym, df in raw_dfs.items()},
        )


def _load_stock_panel(
    stocks_dir: Path,
    *,
    max_date: datetime,
    allow_oos: bool,
) -> StockPanel:
    fe = FeatureEngine()
    raw_dfs: dict[str, pd.DataFrame] = {}
    feats: dict[str, pd.DataFrame] = {}

    for pkl in sorted(stocks_dir.glob("*.pkl")):
        sym = pkl.stem
        if not is_krx_common_stock_code(sym):
            continue
        df = pd.read_pickle(pkl)
        if not isinstance(df, pd.DataFrame) or len(df) < 120:
            continue
        idx = pd.to_datetime(df.index).tz_localize(None)
        if not allow_oos and idx.max() > pd.Timestamp(IS_END):
            raise SystemExit(f"OOS row detected in {pkl}: {idx.max().date()} > {IS_END.date()}")
        norm = df[["open", "high", "low", "close", "volume"]].copy()
        norm.insert(0, "symbol", sym)
        norm.insert(0, "timestamp", idx)
        norm = norm[norm["timestamp"] <= pd.Timestamp(max_date)]
        norm = norm[~norm["timestamp"].duplicated(keep="last")].sort_values("timestamp")
        norm = norm.reset_index(drop=True)
        if len(norm) < 120:
            continue
        raw_dfs[sym] = norm
        feats[sym] = fe.compute(norm)

    return StockPanel(raw_dfs=raw_dfs, feats=feats)


def _compute_metrics(
    equity_curve: list[float],
    trades: list[Trade],
    timeline: list[datetime],
    initial_capital: float,
) -> dict[str, Any]:
    if len(equity_curve) < 2 or initial_capital <= 0:
        return {
            "total_return_pct": 0.0,
            "cagr_pct": 0.0,
            "max_drawdown_pct": 0.0,
            "sharpe_ratio": 0.0,
        }

    analyzer = PerformanceAnalyzer()
    trade_rets: list[float] = []
    holding_bars: list[int] = []
    pnl_by_sym: dict[str, float] = {}
    bar_idx_map = {ts: i for i, ts in enumerate(timeline)}

    for tr in trades:
        cost_basis = float(tr.entry_price * tr.entry_quantity)
        if cost_basis > 0:
            trade_rets.append(float(tr.net_pnl) / cost_basis)
        pnl_by_sym[tr.symbol] = pnl_by_sym.get(tr.symbol, 0.0) + float(tr.net_pnl)
        if tr.exit_timestamp is not None:
            e_i = bar_idx_map.get(tr.entry_timestamp)
            x_i = bar_idx_map.get(tr.exit_timestamp)
            if e_i is not None and x_i is not None:
                holding_bars.append(max(1, x_i - e_i))

    rep = analyzer.analyze(equity_curve, trade_rets or [0.0])
    total_ret = rep.total_return_pct
    mdd = rep.max_drawdown_pct
    sharpe = rep.sharpe_ratio
    has_trades = bool(trade_rets)
    years = max(0.1, (timeline[-1] - timeline[0]).days / 365.25)
    cagr = ((equity_curve[-1] / equity_curve[0]) ** (1.0 / years) - 1.0) * 100.0

    # 라운드트립 기준 원화 PF·승률 및 플러스 종목 집중도 경고 (P1-B)
    health = summarize_trades_health(trades)
    krw_pf_raw = float(health["krw_profit_factor"])
    krw_pf = round(krw_pf_raw, 2) if math.isfinite(krw_pf_raw) else 0.0

    pf_val = (
        round(rep.profit_factor, 2)
        if (has_trades and math.isfinite(rep.profit_factor))
        else 0.0
    )
    return {
        "total_return_pct": round(total_ret, 2),
        "cagr_pct": round(cagr, 2),
        "max_drawdown_pct": round(mdd, 2),
        "sharpe_ratio": round(sharpe, 2),
        "trades": len(trades),
        "roundtrip_count": int(health["roundtrip_count"]),
        "win_rate_pct": round(rep.win_rate_pct, 1) if has_trades else 0.0,
        "roundtrip_win_rate_pct": float(health["roundtrip_win_rate_pct"]),
        "profit_factor": pf_val,
        "krw_profit_factor": krw_pf,
        "expectancy_pct": round(rep.expectancy * 100.0, 2) if has_trades else 0.0,
        "avg_hold_bars": round(sum(holding_bars) / len(holding_bars), 1) if holding_bars else 0.0,
        "top_symbol": str(health["top_symbol"]),
        "top_symbol_pnl_share_pct": float(health["top_symbol_pnl_share_pct"]),
        "top_symbol_concentration_warn": bool(health["top_symbol_concentration_warn"]),
    }


def _quantile_summary(vals: list[float]) -> dict[str, float]:
    if not vals:
        return {"p25": 0.0, "median": 0.0, "p75": 0.0, "max": 0.0}
    arr = np.asarray(vals, dtype=float)
    return {
        "p25": round(float(np.percentile(arr, 25)), 2),
        "median": round(float(np.percentile(arr, 50)), 2),
        "p75": round(float(np.percentile(arr, 75)), 2),
        "max": round(float(np.max(arr)), 2),
    }


def _should_lockout_on_close(trade: Trade, stop_lockout_bars: int) -> bool:
    """청산 시 락아웃 발동 여부 (roundtrip_net_pnl 우선, 없으면 leg net_pnl)."""
    if stop_lockout_bars <= 0:
        return False
    reason = trade.exit_reason or ""
    pnl_val = trade.roundtrip_net_pnl if trade.roundtrip_net_pnl is not None else trade.net_pnl
    return pnl_val < 0 or is_stop_lockout_reason(reason)


def _build_entry_diagnostics(
    panel: StockPanel,
    trades: list[Trade],
    timeline: list[datetime],
    fast_key: str,
    gap_skipped_count: int,
) -> dict[str, Any]:
    """매수 진입 시점 CCI 분포, D+1 시가 갭 추격 성과 및 청산 사유를 분해 집계한다."""
    bar_idx_map = {ts: i for i, ts in enumerate(timeline)}
    entry_cci_vals: list[float] = []
    entry_gap_pcts: list[float] = []
    gap_gt2_rets: list[float] = []
    gap_le2_rets: list[float] = []
    hold_bars_all: list[int] = []
    exit_groups: dict[str, dict[str, list[float]]] = {}
    tp1_keys: set[tuple[str, datetime]] = set()
    pnl_by_entry_key: dict[tuple[str, datetime], float] = {}

    for tr in trades:
        cost_basis = float(tr.entry_price * tr.entry_quantity)
        ret_pct = (float(tr.net_pnl) / cost_basis * 100.0) if cost_basis > 0 else 0.0
        hold = 0
        if tr.exit_timestamp is not None:
            e_i = bar_idx_map.get(tr.entry_timestamp)
            x_i = bar_idx_map.get(tr.exit_timestamp)
            if e_i is not None and x_i is not None:
                hold = max(1, x_i - e_i)
                hold_bars_all.append(hold)

        reason_key = (tr.exit_reason or "unknown").split(":")[0]
        grp = exit_groups.setdefault(reason_key, {"rets": [], "holds": [], "pnls": []})
        grp["rets"].append(ret_pct)
        grp["holds"].append(float(hold))
        grp["pnls"].append(float(tr.net_pnl))

        entry_key = (tr.symbol, tr.entry_timestamp)
        pnl_by_entry_key[entry_key] = pnl_by_entry_key.get(entry_key, 0.0) + float(tr.net_pnl)
        if reason_key == "tp1_partial":
            tp1_keys.add(entry_key)

        fill_idx = panel.ts_to_idx.get(tr.symbol, {}).get(tr.entry_timestamp)
        if fill_idx is None or fill_idx < 1:
            continue
        arr = panel.arrays[tr.symbol]
        sig_cci = float(arr[fast_key][fill_idx - 1])
        if math.isfinite(sig_cci):
            entry_cci_vals.append(sig_cci)
        prev_c = float(arr["close"][fill_idx - 1])
        open_px = float(arr["open"][fill_idx])
        if prev_c > 0.0 and open_px > 0.0:
            gap_pct = (open_px / prev_c - 1.0) * 100.0
            entry_gap_pcts.append(gap_pct)
            if gap_pct > 2.0:
                gap_gt2_rets.append(ret_pct)
            else:
                gap_le2_rets.append(ret_pct)

    def _bucket_stats(rets: list[float]) -> dict[str, float | int]:
        if not rets:
            return {"count": 0, "win_pct": 0.0, "avg_ret_pct": 0.0}
        wins = sum(1 for r in rets if r > 0)
        return {
            "count": len(rets),
            "win_pct": round(wins / len(rets) * 100.0, 1),
            "avg_ret_pct": round(sum(rets) / len(rets), 2),
        }

    exit_summary = {
        k: {
            "count": len(v["rets"]),
            "win_pct": round(sum(1 for r in v["rets"] if r > 0) / len(v["rets"]) * 100.0, 1),
            "avg_ret_pct": round(sum(v["rets"]) / len(v["rets"]), 2),
            "avg_hold_bars": round(sum(v["holds"]) / len(v["holds"]), 1),
            "net_pnl_sum": round(sum(v["pnls"]), 2),
        }
        for k, v in sorted(exit_groups.items())
    }
    tp1_cohort_net_pnl_sum = round(
        sum(pnl_by_entry_key[k] for k in tp1_keys), 2
    )
    cci_gt_0_pct = (
        round(sum(1 for v in entry_cci_vals if v > 0.0) / len(entry_cci_vals) * 100.0, 1)
        if entry_cci_vals
        else 0.0
    )
    hold_1d_pct = (
        round(sum(1 for h in hold_bars_all if h <= 1) / len(hold_bars_all) * 100.0, 1)
        if hold_bars_all
        else 0.0
    )
    return {
        "entry_cci_fast": _quantile_summary(entry_cci_vals),
        "entry_cci_gt_0_pct": cci_gt_0_pct,
        "entry_open_gap_pct": _quantile_summary(entry_gap_pcts),
        "gap_gt_2pct": _bucket_stats(gap_gt2_rets),
        "gap_le_2pct": _bucket_stats(gap_le2_rets),
        "hold_le_1bar_pct": hold_1d_pct,
        "gap_skipped_count": gap_skipped_count,
        "exit_reasons": exit_summary,
        "tp1_cohort_net_pnl_sum": tp1_cohort_net_pnl_sum,
    }


def run_strategy_backtest(
    name: str,
    panel: StockPanel,
    timeline: list[datetime],
    defn: StrategyDefinition,
    regime_snapshots: dict[Any, Any],
    *,
    capital: Decimal = DEFAULT_CAPITAL,
    cost_mult: Decimal = Decimal("1"),
    strategy_override: str | None = None,
    pre_filter_before_rank: bool = False,
    enable_daily_loss_guard: bool = False,
    max_missing_bars_for_delist: int | None = None,
    fundamentals: (
        Mapping[str, FundamentalSnapshot]
        | Callable[[str, datetime], FundamentalSnapshot | None]
        | None
    ) = None,
    pit_universe: (
        AbstractSet[str]
        | Mapping[datetime, AbstractSet[str]]
        | Callable[[datetime], AbstractSet[str]]
        | None
    ) = None,
    sector_map: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """단일 전략 구성을 BacktestEngine으로 실행하고 성과·검증 지표를 반환한다."""
    u = defn.universe
    c = defn.cci_tuning
    s = defn.sizing

    portfolio = PortfolioManager(capital)
    ex = defn.execution
    cost_model = build_research_cost_model(
        cost_mult,
        round_to_krx_tick=ex.round_to_krx_tick,
        etf_symbols=frozenset(ex.etf_symbols),
    )
    execution = ExecutionSimulator(cost_model=cost_model)

    if strategy_override == "baseline":
        strategy = create_baseline()
        fixed_symbols = ["000270", "000660", "005380", "005930", "035420"]
    elif strategy_override == "cci9_orig":
        strategy = create_cci9_pullback()
        fixed_symbols = []
    else:
        strategy = create_strategy_for_definition(defn)
        fixed_symbols = list(u.symbols)

    risk = RiskManager(config=build_risk_config_from_definition(defn))
    engine = BacktestEngine(
        config=BacktestConfig(
            initial_capital=capital,
            start_date=timeline[0],
            end_date=timeline[-1],
            symbols=fixed_symbols,
            slot_count=s.slot_count,
        ),
        portfolio=portfolio,
        execution=execution,
        risk=risk,
    )

    ranker = CandidateRanker(defn.ranking)
    uni_def = replace(u, mode="cci9_pullback") if strategy_override == "cci9_orig" else u
    selector = CciTunedUniverseSelector.from_cache(
        uni_def,
        panel.selector_cache,
        fundamentals=fundamentals,
        pit_universe=pit_universe,
    )
    bar_index_by_ts = {ts: i for i, ts in enumerate(timeline)}
    entry_bar_idx: dict[str, int] = {}
    lockout_until_idx: dict[str, int] = {}
    l1_counts: list[int] = []
    l2_counts: list[int] = []
    ranked_counts: list[int] = []
    fast_key = f"cci_{c.cci_fast_period}"
    slow_key = f"cci_{c.cci_slow_period}"

    def get_bar(symbol: str, ts: datetime) -> ExecutionBar:
        idx = panel.ts_to_idx.get(symbol, {}).get(ts)
        if idx is None:
            return ExecutionBar(
                symbol=symbol,
                timestamp=ts,
                open=Decimal("0"),
                high=Decimal("0"),
                low=Decimal("0"),
                close=Decimal("0"),
                volume=Decimal("0"),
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
        if strategy_override == "baseline":
            l1_counts.append(len(fixed_symbols))
            l2_counts.append(len(fixed_symbols))
            ranked_counts.append(len(fixed_symbols))
            return fixed_symbols
        today_i = bar_index_by_ts[ts]
        stage1_syms, stage2_syms = selector.select_staged(ts)
        l1_counts.append(len(stage1_syms))

        eligible = [
            sym
            for sym in stage2_syms
            if lockout_until_idx.get(sym, -1) <= today_i
            and (
                strategy_override == "cci9_orig"
                or not pre_filter_before_rank
                or (
                    portfolio.get_position(sym) is None
                    and (sig := get_signal(sym, ts)) is not None
                    and sig.action.value == "BUY"
                )
            )
        ]
        if defn.ranking.score_factors and strategy_override != "cci9_orig":
            ref_syms = stage2_syms if defn.ranking.rank_reference == "stage2" else stage1_syms
            ref_feats = selector.extract_factor_features(ts, ref_syms)
            scored = ranker.score_weighted_factors(
                ref_feats,
                eligible,
                defn.ranking.score_factors,
                max_candidates=defn.ranking.max_candidates,
            )
            ranked = [sym for sym, _ in scored]
            l2_counts.append(len(eligible))
            ranked_counts.append(len(ranked))
            return ranked

        stage1_factors, candidates = selector.extract_ranking_features(
            ts,
            stage1_syms,
            eligible,
            cci_fast_period=c.cci_fast_period,
            cci_slow_period=c.cci_slow_period,
        )
        l2_counts.append(len(candidates))
        if not candidates:
            ranked_counts.append(0)
            return []
        if strategy_override == "cci9_orig":
            out = sorted(candidates)
            ranked_counts.append(len(out))
            return out
        if defn.ranking.factor_weights is not None:
            ref_factors = (
                stage1_factors
                if defn.ranking.rank_reference == "stage1"
                else {k: stage1_factors[k] for k in stage2_syms if k in stage1_factors}
            )
            scored = ranker.score_quality_cross_sectional(ref_factors, list(candidates.keys()))
            ranked = [sym for sym, _ in scored]
        else:
            ranked = [str(s) for s in ranker.rank(candidates)]
        ranked_counts.append(len(ranked))
        return ranked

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

        entry_atr_val: float | None = None
        if pos is not None:
            entry_ts = getattr(pos, "entry_timestamp", None)
            entry_i = (
                panel.ts_to_idx.get(symbol, {}).get(entry_ts)
                if entry_ts is not None
                else None
            )
            if entry_i is not None:
                entry_atr_val = _f(arr["atr_pct"][entry_i])

        def _opt(col: str) -> float | None:
            col_arr = arr.get(col)
            return _f(col_arr[idx]) if col_arr is not None else None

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
        return strategy.on_bar(ctx)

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
        Decimal(str(s.gap_emergency_stop_pct))
        if s.gap_emergency_stop_pct is not None
        else None
    )
    sector_cb = (lambda sym: sector_map.get(sym, "")) if sector_map is not None else None

    if defn.strategy_kind == "quality_uptrend_rebalance" and strategy_override is None:
        reb_selection_cache: dict[datetime, Any] = {}

        def _select_at(ts: datetime) -> Any:
            cached = reb_selection_cache.get(ts)
            if cached is None:
                cached = selector.select_with_details(ts, ranker=ranker)
                reb_selection_cache[ts] = cached
                l1_counts.append(len(cached.stage1_symbols))
                l2_counts.append(len(cached.stage2_symbols))
                ranked_counts.append(len(cached.ranked_symbols))
            return cached

        def get_target_weights(
            ts: datetime, snap: PortfolioSnapshot, regime: RegimeGate | None
        ) -> dict[str, Decimal]:
            sel = _select_at(ts)
            today_i = bar_index_by_ts[ts]
            eligible_ranked = [
                sym for sym in sel.ranked_symbols if lockout_until_idx.get(sym, -1) <= today_i
            ]
            atr_map: dict[str, float | None] | None = None
            if defn.rebalance.weight_mode == "atr_inv_vol":
                atr_map = {}
                for sym in eligible_ranked:
                    idx_s = panel.ts_to_idx.get(sym, {}).get(ts)
                    if idx_s is not None:
                        v = float(panel.arrays[sym]["atr_pct"][idx_s])
                        atr_map[sym] = v if math.isfinite(v) else None
                    else:
                        atr_map[sym] = None
            return build_target_weights(
                eligible_ranked,
                weight_mode=defn.rebalance.weight_mode,
                atr_map=atr_map,
                min_stop_pct=s.min_stop_pct,
                max_gross_exposure=regime.max_gross_exposure if regime is not None else 1.0,
                allow_new_entry=regime.allow_new_entry if regime is not None else True,
                max_position_pct=s.max_position_pct,
                min_cash_pct=s.min_cash_pct,
                drawdown=snap.drawdown,
                dd_throttle_pct=s.dd_throttle_pct,
                dd_throttle_scale=s.dd_throttle_scale,
                dd_halt_pct=s.dd_halt_pct,
            )

        def get_uptrend_symbols(ts: datetime) -> set[str]:
            return set(_select_at(ts).stage2_symbols)

        result = engine.run(
            timeline=timeline,
            get_bar=get_bar,
            get_signal=get_signal,
            get_regime=get_regime,
            get_prev_close=get_prev_close,
            on_trade_closed=on_trade_closed,
            on_sell_filled=on_sell_filled,
            enable_daily_mtm=True,
            max_open_gap_pct=(
                Decimal(str(s.max_open_gap_pct)) if s.max_open_gap_pct is not None else None
            ),
            enable_daily_loss_guard=enable_daily_loss_guard,
            max_missing_bars_for_delist=max_missing_bars_for_delist,
            gap_emergency_stop_pct=gap_stop,
            get_target_weights=get_target_weights,
            rebalance_config=rebalance_config_from_definition(defn.rebalance),
            get_uptrend_symbols=get_uptrend_symbols,
            get_adtv_20=_adtv_decimal,
            get_sector=sector_cb,
            cost_buffer_pct=Decimal(str(s.cost_buffer_pct)),
            block_limit_down_sell=ex.block_limit_down_sell,
            block_zero_volume=ex.block_zero_volume,
        )
    else:
        result = engine.run(
            timeline=timeline,
            get_bar=get_bar,
            get_signal=get_signal,
            get_regime=get_regime,
            get_universe=get_universe if strategy_override != "baseline" else None,
            get_order_qty=(
                get_order_qty if strategy_override not in ("baseline", "cci9_orig") else None
            ),
            max_daily_new_positions=(
                s.max_daily_new_positions
                if strategy_override not in ("baseline", "cci9_orig")
                else None
            ),
            get_prev_close=get_prev_close,
            on_trade_closed=on_trade_closed,
            on_sell_filled=on_sell_filled,
            enable_daily_mtm=True,
            max_open_gap_pct=(
                Decimal(str(s.max_open_gap_pct)) if s.max_open_gap_pct is not None else None
            ),
            enable_daily_loss_guard=enable_daily_loss_guard,
            max_missing_bars_for_delist=max_missing_bars_for_delist,
            gap_emergency_stop_pct=gap_stop,
            get_adtv_20=_adtv_decimal,
            get_sector=sector_cb,
            cost_buffer_pct=Decimal(str(s.cost_buffer_pct)),
            block_limit_down_sell=ex.block_limit_down_sell,
            block_zero_volume=ex.block_zero_volume,
        )

    eq = [float(e.total_equity) for e in result.equity_curve]
    metrics = _compute_metrics(eq, result.trades, timeline, float(capital))
    entry_diag = _build_entry_diagnostics(
        panel=panel,
        trades=result.trades,
        timeline=timeline,
        fast_key=fast_key,
        gap_skipped_count=int(result.universe_stats.get("gap_skipped_count", 0)),
    )
    final_prices = {
        p.symbol: p.current_price for p in portfolio.get_positions() if p.current_price > 0
    }
    violations = portfolio.verify_invariants(final_prices)
    avg_l1 = (
        round(sum(l1_counts) / len(l1_counts), 1)
        if l1_counts
        else float(len(fixed_symbols))
    )
    avg_l2 = (
        round(sum(l2_counts) / len(l2_counts), 1)
        if l2_counts
        else float(len(fixed_symbols))
    )
    avg_ranked = (
        round(sum(ranked_counts) / len(ranked_counts), 1)
        if ranked_counts
        else float(result.universe_stats.get("avg_daily_universe", 0.0))
    )
    return {
        "name": name,
        "strategy_id": defn.strategy_id,
        "fingerprint": strategy_definition_fingerprint(defn)[:12],
        "capital": int(capital),
        "cost_mult": float(cost_mult),
        **metrics,
        "avg_l1_universe": avg_l1,
        "avg_l2_cci_universe": avg_l2,
        "avg_ranked_universe": avg_ranked,
        "avg_daily_buy_signals": float(result.universe_stats.get("avg_daily_buy_signals", 0.0)),
        "universe_stats": result.universe_stats,
        "entry_diagnostics": entry_diag,
        "invariants_ok": not violations,
    }


def _bench_metrics(bench: pd.DataFrame, start: datetime, end: datetime) -> dict[str, Any]:
    sub = bench[(bench.index >= pd.Timestamp(start)) & (bench.index <= pd.Timestamp(end))]
    eq = sub["close"].astype(float).tolist()
    ts = [t.to_pydatetime() for t in sub.index]
    return {"name": "Bench-102110", **_compute_metrics(eq, [], ts, eq[0]), "invariants_ok": True}


def _build_ablation_specs(
    base: StrategyDefinition,
) -> list[tuple[str, StrategyDefinition, str | None]]:
    """IS-Train 전용 유한 Ablation 매트릭스 (사전 고정 10종)."""
    # 1) Exit 정렬 + 5일 락아웃 (a2_cross, equal_slot)
    exit_aligned = replace(
        base,
        strategy_id="abl_exit_aligned",
        universe=replace(
            base.universe,
            cci_trend_min=None,
            require_above_ma60=False,
            oversold_lookback_bars=1,
        ),
        cci_tuning=replace(
            base.cci_tuning,
            timing_mode="a2_cross",
            close_position_min=0.0,
            require_above_ma60=False,
            min_hold_before_trend_exit=3,
            stop_lockout_bars=5,
        ),
        sizing=replace(base.sizing, mode="equal_slot", max_daily_new_positions=5),
    )
    # 2) Multi-Scale CCI(40) 선정 + MA60 + Ranker (a2_cross, equal_slot)
    multiscale_rank = replace(
        exit_aligned,
        strategy_id="abl_multiscale_rank",
        universe=base.universe,
        cci_tuning=replace(exit_aligned.cci_tuning, require_above_ma60=True),
    )
    # 3) Timing Mode: a2_confirm + close_position
    timing_confirm = replace(
        multiscale_rank,
        strategy_id="abl_timing_a2_confirm",
        cci_tuning=replace(
            multiscale_rank.cci_tuning, timing_mode="a2_confirm", close_position_min=0.45
        ),
    )
    # 4) Timing Mode: hook_rebound + close_position (단기 CCI 단독 vs sync 직교 분리)
    timing_hook = replace(
        multiscale_rank,
        strategy_id="abl_timing_hook_rebound",
        universe=replace(base.universe, cci_trend_min=None, oversold_lookback_bars=3),
        cci_tuning=replace(
            multiscale_rank.cci_tuning,
            timing_mode="hook_rebound",
            oversold_lookback_bars=3,
            close_position_min=0.45,
        ),
    )
    # 5) Timing Mode: multi_cci_sync (CCI9 + CCI40 >= -20)
    timing_sync9 = replace(
        timing_hook,
        strategy_id="abl_timing_multi_sync_9",
        universe=replace(base.universe, oversold_lookback_bars=3),
        cci_tuning=replace(timing_hook.cci_tuning, timing_mode="multi_cci_sync"),
    )
    # 6) Timing Mode: multi_cci_sync (CCI14 + CCI40)
    timing_sync14 = replace(
        timing_sync9,
        strategy_id="abl_timing_multi_sync_14",
        universe=replace(timing_sync9.universe, cci_pullback_period=14),
        cci_tuning=replace(timing_sync9.cci_tuning, cci_fast_period=14),
    )
    # 7) Investor ATR Sizing + daily_cap=2 (hook_rebound, sync9, sync14)
    inv_hook = replace(timing_hook, strategy_id="abl_investor_hook", sizing=base.sizing)
    inv_sync9 = replace(timing_sync9, strategy_id="abl_investor_sync9", sizing=base.sizing)
    inv_sync14 = replace(timing_sync14, strategy_id="abl_investor_sync14", sizing=base.sizing)

    return [
        ("Baseline-5", base, "baseline"),
        ("CCI9-Orig-Dyn", base, "cci9_orig"),
        ("Abl1-ExitAlign", exit_aligned, None),
        ("Abl2-MultiScaleRank", multiscale_rank, None),
        ("Abl3-a2_confirm", timing_confirm, None),
        ("Abl3-hook_rebound", timing_hook, None),
        ("Abl3-multi_sync_9", timing_sync9, None),
        ("Abl3-multi_sync_14", timing_sync14, None),
        ("Abl4-Inv-hook", inv_hook, None),
        ("Abl4-Inv-sync9", inv_sync9, None),
        ("Abl4-Inv-sync14", inv_sync14, None),
    ]


def _print_table(title: str, rows: list[dict[str, Any]]) -> None:
    print(f"\n=== {title} ===")
    print(
        f"{'Name':<22} {'Ret%':>7} {'MDD%':>6} {'SR':>6} {'Trades':>6} "
        f"{'Win%':>6} {'PF':>5} {'Hold':>5} {'AvgL1':>6} {'AvgL2':>6} "
        f"{'AvgRnk':>6} {'AvgBuy':>6}"
    )
    for r in rows:
        print(
            f"{r['name']:<22} {r['total_return_pct']:>7.2f} "
            f"{r['max_drawdown_pct']:>6.2f} {r['sharpe_ratio']:>6.2f} "
            f"{r.get('trades', 0):>6} {r.get('win_rate_pct', 0.0):>6.1f} "
            f"{r.get('profit_factor', 0.0):>5.2f} {r.get('avg_hold_bars', 0.0):>5.1f} "
            f"{r.get('avg_l1_universe', 0.0):>6.1f} {r.get('avg_l2_cci_universe', 0.0):>6.1f} "
            f"{r.get('avg_ranked_universe', 0.0):>6.1f} "
            f"{r.get('avg_daily_buy_signals', 0.0):>6.2f}"
        )


def _run_entry_timing_diagnosis(
    panel: StockPanel,
    train_timeline: list[datetime],
    bal_def: StrategyDefinition,
    regime_snapshots: dict[Any, Any],
    out_path: Path,
) -> None:
    """IS-Train (2016~2020) 전용 매수 진입 시점 결함별 분해 진단을 실행한다."""
    specs = {label: spec for label, spec, _ in _build_ablation_specs(bal_def)}
    base_exit = specs["Abl1-ExitAlign"]
    base_sync = specs["Abl4-Inv-sync9"]

    diag_sync_fresh_cap = replace(
        base_sync,
        strategy_id="diag_fresh_maxcap",
        cci_tuning=replace(
            base_sync.cci_tuning,
            cci_entry_max=0.0,
            require_fresh_confirm_cross=True,
            min_hold_bars_for_tp=1,
        ),
    )
    diag_v2_rank_gap = replace(
        diag_sync_fresh_cap,
        strategy_id="diag_v2_rank_gap",
        universe=replace(
            diag_sync_fresh_cap.universe,
            use_overheat_guard=True,
            pullback_atr_min=0.5,
            pullback_atr_max=2.0,
        ),
        ranking=replace(
            diag_sync_fresh_cap.ranking,
            factor_weights=(0.40, 0.0, 0.30, 0.30),
            max_candidates=10,
        ),
        sizing=replace(diag_sync_fresh_cap.sizing, max_open_gap_pct=0.03),
    )
    diag_phase_a_stop_cap = replace(
        diag_sync_fresh_cap,
        strategy_id="diag_phase_a_stopcap6",
        cci_tuning=replace(diag_sync_fresh_cap.cci_tuning, max_stop_loss_pct=0.06),
    )
    diag_cases = [
        ("Diag0-Abl1-ExitAlign", base_exit, False, False, None),
        ("Diag1-Abl4-Sync9-Cur", base_sync, False, False, None),
        ("Diag2-PreFilterRank", base_sync, True, False, None),
        ("Diag3-FreshMaxCap0", diag_sync_fresh_cap, True, False, None),
        ("Diag4-V2Rank-Gap3pct", diag_v2_rank_gap, True, False, None),
        ("Diag5-PhaseA-StopCap6", diag_phase_a_stop_cap, True, True, 20),
    ]
    rows: list[dict[str, Any]] = []
    for label, spec, pre_filter, daily_loss_on, delist_bars in diag_cases:
        rows.append(
            run_strategy_backtest(
                label,
                panel,
                train_timeline,
                spec,
                regime_snapshots,
                pre_filter_before_rank=pre_filter,
                enable_daily_loss_guard=daily_loss_on,
                max_missing_bars_for_delist=delist_bars,
            )
        )
    _print_table("IS-Train Entry Timing Diagnosis (2016-04-01 ~ 2020-12-31, 50M)", rows)
    print("\n=== Entry Timing Breakdown (CCI / Open Gap / Exit Reason) ===")
    for r in rows:
        d = r["entry_diagnostics"]
        print(
            f"[{r['name']}] CCI_med={d['entry_cci_fast']['median']} "
            f"(CCI>0: {d['entry_cci_gt_0_pct']}%) | "
            f"Gap_med={d['entry_open_gap_pct']['median']}% "
            f"(gap>2%: n={d['gap_gt_2pct']['count']}, ret={d['gap_gt_2pct']['avg_ret_pct']}%; "
            f"gap<=2%: n={d['gap_le_2pct']['count']}, ret={d['gap_le_2pct']['avg_ret_pct']}%) | "
            f"Hold<=1b={d['hold_le_1bar_pct']}% | gap_skip={d['gap_skipped_count']} | "
            f"Exits={d['exit_reasons']}"
        )
    payload = {
        "generated_at_kst": "2026-12-20",
        "oos_sealed": True,
        "is_val_untouched": True,
        "train_period": f"{TRAIN_START.date()} ~ {TRAIN_END.date()}",
        "diagnosis": rows,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved entry timing diagnosis -> {out_path}")


def _compute_causal_breadth60_ew_all(
    panel: StockPanel,
    calendar: pd.DatetimeIndex,
    ma_window: int = 60,
) -> pd.Series:
    """당일 확정 데이터만으로 전체 보통주(close>0, MA60 존재) 중 close>MA60 비율을 계산한다."""
    total_counts = np.zeros(len(calendar), dtype=np.int64)
    above_counts = np.zeros(len(calendar), dtype=np.int64)
    cal_pos = {ts: i for i, ts in enumerate(calendar)}

    for df in panel.raw_dfs.values():
        close = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=float)
        ts_vals = pd.to_datetime(df["timestamp"]).to_numpy()
        ma60 = pd.Series(close).rolling(ma_window, min_periods=ma_window).mean().to_numpy(float)
        valid = (close > 0.0) & np.isfinite(close) & np.isfinite(ma60)
        for i in np.flatnonzero(valid):
            pos = cal_pos.get(pd.Timestamp(ts_vals[i]))
            if pos is None:
                continue
            total_counts[pos] += 1
            if close[i] > ma60[i]:
                above_counts[pos] += 1

    ratios = np.where(total_counts > 0, above_counts / np.maximum(1, total_counts), np.nan)
    return pd.Series(ratios, index=calendar, dtype=float)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="CCI 튜닝 4계층 엔진 Nested IS 연구")
    parser.add_argument("--allow-oos", action="store_true")
    parser.add_argument("--diagnose-entry", action="store_true")
    parser.add_argument(
        "--enable-fast-reclaim",
        action="store_true",
        help="CoreRegimeConfig(enable_fast_reclaim=True) 조기 회복 옵션 활성화",
    )
    parser.add_argument(
        "--enable-breadth60",
        action="store_true",
        help="당일 확정 전체 보통주 close>MA60 비율(breadth_60)을 3축 레짐에 연결",
    )
    parser.add_argument(
        "--tp1-sell-ratio",
        type=float,
        default=None,
        help="IS-Val winner용 TP1 1차 부분 익절 비율 (0, 1] (기본 None=비활성)",
    )
    parser.add_argument(
        "--trail-atr-mult",
        type=float,
        default=None,
        help="IS-Val winner용 TP1 이후 잔량 트레일링 ATR 배수 (>0, 기본 None=비활성)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=_REPO_ROOT / "trading_engine" / "reports" / "cci_tuned_is_study_20261220.json",
    )
    args = parser.parse_args(argv)

    if not args.allow_oos and VAL_END > IS_END:
        raise SystemExit("OOS evaluation blocked without --allow-oos")

    from src.regime.core_regime import CoreRegimeConfig, evaluate_series  # noqa: PLC0415

    bench_path = _REPO_ROOT / "data" / "shared_cache" / "krx_etf" / "102110.pkl"
    bench = pd.read_pickle(bench_path)
    bench.index = pd.to_datetime(bench.index).tz_localize(None)
    if not args.allow_oos and bench.index.max() > pd.Timestamp(IS_END):
        raise SystemExit("OOS detected in benchmark")
    regime_cfg = CoreRegimeConfig(enable_fast_reclaim=bool(args.enable_fast_reclaim))
    snaps = evaluate_series(bench, cfg=regime_cfg)
    regime_snapshots = {s.asof: s for s in snaps}

    stocks_dir = _REPO_ROOT / "data" / "shared_cache" / "krx_stocks_v3"
    print("Loading krx_stocks_v3 IS panel & precomputing features...")
    panel = _load_stock_panel(stocks_dir, max_date=IS_END, allow_oos=args.allow_oos)
    print(f"Loaded common stocks: {len(panel.raw_dfs)}")

    if args.enable_breadth60:
        breadth_60 = _compute_causal_breadth60_ew_all(panel, bench.index, ma_window=60)
        snaps = evaluate_series(bench, cfg=regime_cfg, breadth_60=breadth_60)
        regime_snapshots = {s.asof: s for s in snaps}
        print(f"Enabled EW-All causal breadth_60 ({int(breadth_60.notna().sum())} valid days)")

    all_dates = sorted(
        d.to_pydatetime()
        for d in bench.index
        if pd.Timestamp(TRAIN_START) <= d <= pd.Timestamp(VAL_END)
    )
    train_timeline = [d for d in all_dates if TRAIN_START <= d <= TRAIN_END]
    val_timeline = [d for d in all_dates if VAL_START <= d <= VAL_END]

    presets_dir = _REPO_ROOT / "trading_engine" / "configs" / "strategies"
    inst_def = load_strategy_definition(presets_dir / "cci_tuned_inst_20b.json")
    bal_def = load_strategy_definition(presets_dir / "cci_tuned_balanced_10b.json")
    ret_def = load_strategy_definition(presets_dir / "cci_tuned_retail_5b.json")

    if args.diagnose_entry:
        diag_out = (
            _REPO_ROOT / "trading_engine" / "reports" / "entry_timing_diag_is_train_20261220.json"
        )
        _run_entry_timing_diagnosis(panel, train_timeline, bal_def, regime_snapshots, diag_out)
        return

    # 1. IS-Train Ablation (balanced_10b 기준)
    train_rows: list[dict[str, Any]] = [_bench_metrics(bench, TRAIN_START, TRAIN_END)]
    for label, spec, override in _build_ablation_specs(bal_def):
        res = run_strategy_backtest(
            label, panel, train_timeline, spec, regime_snapshots, strategy_override=override
        )
        train_rows.append(res)
    _print_table("IS-Train (2016-04-01 ~ 2020-12-31, 50M, balanced_10b)", train_rows)

    # IS-Train에서 Abl4(Investor Sizing) 3종 중 Sharpe 상위 2개 고정 선출 (파라미터 변경 없음)
    abl4_candidates = [r for r in train_rows if r["name"].startswith("Abl4-")]
    abl4_ranked = sorted(abl4_candidates, key=lambda r: r["sharpe_ratio"], reverse=True)
    top_names = [r["name"] for r in abl4_ranked[:2]]
    spec_map = {label: spec for label, spec, _ in _build_ablation_specs(bal_def)}

    # 2. IS-Val (2021~2023) 동결 검증: 3종 유동성 프리셋 비교 + cost_2x + 10M 자본 민감도
    val_rows: list[dict[str, Any]] = [
        _bench_metrics(bench, VAL_START, VAL_END),
        run_strategy_backtest(
            "Baseline-5",
            panel,
            val_timeline,
            bal_def,
            regime_snapshots,
            strategy_override="baseline",
        ),
        run_strategy_backtest(
            "CCI9-Orig-Dyn",
            panel,
            val_timeline,
            bal_def,
            regime_snapshots,
            strategy_override="cci9_orig",
        ),
    ]
    for top_name in top_names:
        winner = spec_map[top_name]
        if args.tp1_sell_ratio is not None or args.trail_atr_mult is not None:
            winner = replace(
                winner,
                cci_tuning=replace(
                    winner.cci_tuning,
                    tp1_sell_ratio=args.tp1_sell_ratio,
                    trail_atr_mult=args.trail_atr_mult,
                ),
            )
            validate_strategy_definition(winner)
        for p_label, p_def in (("inst20b", inst_def), ("bal10b", bal_def), ("ret5b", ret_def)):
            merged = replace(
                p_def,
                strategy_id=f"{winner.strategy_id}_{p_label}",
                universe=replace(
                    p_def.universe,
                    cci_pullback_period=winner.cci_tuning.cci_fast_period,
                    oversold_lookback_bars=winner.cci_tuning.oversold_lookback_bars,
                    cci_trend_min=winner.universe.cci_trend_min,
                ),
                cci_tuning=winner.cci_tuning,
                sizing=winner.sizing,
            )
            validate_strategy_definition(merged)
            val_rows.append(
                run_strategy_backtest(
                    f"{top_name}-{p_label}", panel, val_timeline, merged, regime_snapshots
                )
            )
        # cost_2x 및 10M 민감도 (balanced_10b 기준)
        val_rows.append(
            run_strategy_backtest(
                f"{top_name}-bal-2x",
                panel,
                val_timeline,
                winner,
                regime_snapshots,
                cost_mult=Decimal("2"),
            )
        )
        val_rows.append(
            run_strategy_backtest(
                f"{top_name}-bal-10M",
                panel,
                val_timeline,
                winner,
                regime_snapshots,
                capital=Decimal("10000000"),
            )
        )

    _print_table("IS-Val (2021-01-01 ~ 2023-12-31, Frozen Top-2 & 3 Presets)", val_rows)

    payload = {
        "generated_at_kst": "2026-12-20",
        "oos_sealed": True,
        "train_period": f"{TRAIN_START.date()} ~ {TRAIN_END.date()}",
        "val_period": f"{VAL_START.date()} ~ {VAL_END.date()}",
        "selected_from_train": top_names,
        "is_train": train_rows,
        "is_val": val_rows,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved report -> {args.out}")


if __name__ == "__main__":
    main()
