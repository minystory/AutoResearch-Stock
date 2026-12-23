"""0-Trial 정본 FR+B60 병목 정량 진단 스크립트 (IS 전용, 엔진 소스 무변경).

사용:
  $env:PYTHONPATH="trading_engine/src;."
  .venv\\Scripts\\python.exe -u trading_engine/scripts/diagnose_fr_b60_bottlenecks.py

보장 사항:
- OOS(2024-01-01+) 하드 차단 (미로드).
- experiment_ledger.jsonl 절대 미접근 (0-trial).
- trading_engine/src/ 및 실전 경계(src/executor/, src/broker/, src/rule_engine/) 무변경.
- 정본 E0_Base 재현 assert (IS-Train +3.64% / IS-Val +0.34%, invariants_ok=True).
"""

# ruff: noqa: T201, E501, PLR0913, PLR0915, PLR2004

from __future__ import annotations

import json
import math
import re
import sys
from collections import Counter
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPTS_DIR = Path(__file__).resolve().parent
for _p in (str(_REPO_ROOT), str(_SCRIPTS_DIR)):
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

from trading_engine.backtest.engine import BacktestConfig, BacktestEngine, Trade  # noqa: E402
from trading_engine.execution.cost_model import build_research_cost_model  # noqa: E402
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent  # noqa: E402
from trading_engine.execution.execution_simulator import (  # noqa: E402
    LIMIT_UP_REJECTION_PREFIX,
    ExecutionSimulator,
)
from trading_engine.portfolio.portfolio_manager import PortfolioManager  # noqa: E402
from trading_engine.portfolio.portfolio_snapshot import PortfolioSnapshot  # noqa: E402
from trading_engine.risk.risk_manager import RiskManager  # noqa: E402
from trading_engine.risk.risk_models import RiskConfig  # noqa: E402
from trading_engine.strategy.candidate_ranker import CandidateRanker  # noqa: E402
from trading_engine.strategy.cci_tuned import create_cci_tuned  # noqa: E402
from trading_engine.strategy.context import StrategyContext  # noqa: E402
from trading_engine.strategy.market_state import RegimeGate  # noqa: E402
from trading_engine.strategy.universe_selector import CciTunedUniverseSelector  # noqa: E402
from trading_engine.strategy_def.loader import load_strategy_definition  # noqa: E402
from trading_engine.strategy_def.schemas import StrategyDefinition  # noqa: E402

_PRESET_PATH = (
    _REPO_ROOT / "trading_engine" / "configs" / "strategies" / "cci_tuned_fr_b60_defensive.json"
)
_OUT_JSON = (
    _REPO_ROOT / "trading_engine" / "reports" / "fr_b60_bottleneck_diagnosis_20261223.json"
)
_OUT_MD = _REPO_ROOT / "docs" / "research" / "fr-b60-bottleneck-diagnosis-20261223.md"


def _f(v: float) -> float | None:
    return float(v) if math.isfinite(v) else None


def _pct(vals: list[float], q: float) -> float:
    return round(float(np.percentile(vals, q)), 2) if vals else 0.0


def _mean(vals: list[float]) -> float:
    return round(float(np.mean(vals)), 2) if vals else 0.0


def _audit_cost_model_callers() -> list[dict[str, Any]]:
    """저장소 내 CostModel 생성 지점을 감사해 기본값(0.0005) vs 연구(0.002) 사용을 분류한다."""
    rows: list[dict[str, Any]] = []
    targets = [
        _REPO_ROOT / "trading_engine" / "src",
        _REPO_ROOT / "trading_engine" / "scripts",
        _REPO_ROOT / "src",
        _REPO_ROOT / "scripts",
    ]
    pat_call = re.compile(r"\b(CostModel|build_research_cost_model)\s*\(")
    for base in targets:
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.py")):
            text = path.read_text(encoding="utf-8", errors="replace")
            lines = text.splitlines()
            for idx, line in enumerate(lines):
                m = pat_call.search(line)
                if not m:
                    continue
                if line.lstrip().startswith(("class ", "def ", "#")):
                    continue
                snippet = " ".join(lines[idx : idx + 6])
                fn_name = m.group(1)
                if fn_name == "build_research_cost_model":
                    mode = "research_factory_0.002"
                elif "CostModel()" in line:
                    mode = "default_call"
                elif "slippage_rate" in snippet:
                    slip_m = re.search(r'slippage_rate\s*=\s*(?:Decimal\("([^"]+)"\)|([0-9.]+))', snippet)
                    mode = f"explicit_slippage({slip_m.group(1) or slip_m.group(2)})" if slip_m else "explicit_slippage(expr)"
                else:
                    mode = "custom_no_slippage_arg"
                rows.append(
                    {
                        "file": str(path.relative_to(_REPO_ROOT)).replace("\\", "/"),
                        "line": idx + 1,
                        "call": fn_name,
                        "mode": mode,
                    }
                )
    return rows


class _RecordingExecutionSimulator(ExecutionSimulator):
    """체결 비용(수수료/세금/슬리피지) 및 매수 거부 사유를 계측하는 래퍼."""

    def __init__(self, cost_model: Any) -> None:
        super().__init__(cost_model=cost_model)
        self.fill_counts: dict[str, int] = {"buy": 0, "sell": 0}
        self.cost_totals: dict[str, Decimal] = {
            "buy_fee": Decimal("0"),
            "sell_fee": Decimal("0"),
            "sell_tax": Decimal("0"),
            "buy_slippage": Decimal("0"),
            "sell_slippage": Decimal("0"),
        }
        self.buy_reject_reasons: Counter[str] = Counter()

    def execute(
        self,
        order: OrderIntent,
        bar: ExecutionBar,
        *,
        prev_close: Decimal | None = None,
        max_open_gap_pct: Decimal | None = None,
    ) -> Any:
        status, fill, reason = super().execute(
            order, bar, prev_close=prev_close, max_open_gap_pct=max_open_gap_pct
        )
        if fill is not None:
            if order.side.value == "BUY":
                self.fill_counts["buy"] += 1
                self.cost_totals["buy_fee"] += fill.fee
                self.cost_totals["buy_slippage"] += fill.slippage
            else:
                self.fill_counts["sell"] += 1
                self.cost_totals["sell_fee"] += fill.fee
                self.cost_totals["sell_tax"] += fill.tax
                self.cost_totals["sell_slippage"] += fill.slippage
        elif order.side.value == "BUY" and reason:
            if LIMIT_UP_REJECTION_PREFIX in reason:
                self.buy_reject_reasons["limit_up"] += 1
            elif "유효하지 않은 시장가" in reason:
                self.buy_reject_reasons["halted_or_invalid_open"] += 1
            else:
                self.buy_reject_reasons["other_reject"] += 1
        return status, fill, reason


def _diagnose_split(
    split_name: str,
    panel: StockPanel,
    timeline: list[datetime],
    defn: StrategyDefinition,
    regime_snapshots: dict[Any, Any],
    *,
    cost_mult: Decimal,
) -> dict[str, Any]:
    """단일 IS 구간을 E0_Base 동일 조건으로 실행하며 병목 카운터를 수집한다."""
    u = defn.universe
    c = defn.cci_tuning
    s = defn.sizing
    capital = DEFAULT_CAPITAL

    portfolio = PortfolioManager(capital)
    cost_model = build_research_cost_model(cost_mult)
    execution = _RecordingExecutionSimulator(cost_model=cost_model)
    strategy = create_cci_tuned(c)
    risk = RiskManager(
        config=RiskConfig(
            max_position_pct=Decimal(str(s.max_position_pct)),
            max_order_pct=Decimal(str(s.max_position_pct)),
            max_total_invested_pct=Decimal(str(s.max_total_invested_pct)),
            min_cash_pct=Decimal(str(s.min_cash_pct)),
            max_positions=s.slot_count,
        )
    )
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
    selector = CciTunedUniverseSelector.from_cache(u, panel.selector_cache)
    bar_index_by_ts = {ts: i for i, ts in enumerate(timeline)}
    entry_bar_idx: dict[str, int] = {}
    lockout_until_idx: dict[str, int] = {}
    fast_key = f"cci_{c.cci_fast_period}"
    slow_key = f"cci_{c.cci_slow_period}"

    # ── 관측 카운터 ──
    regime_state_counts: Counter[str] = Counter()
    vol_scalars_open: list[float] = []
    daily_l1: list[int] = []
    daily_l2_pre_lockout: list[int] = []
    daily_l2_post_lockout: list[int] = []
    daily_ranked: list[int] = []
    l2_drop_reasons: Counter[str] = Counter()
    entry_check_total = 0
    entry_check_pass = 0
    entry_fail_reasons: Counter[str] = Counter()
    sizing_calls = 0
    sizing_blocked_regime = 0
    sizing_zero_qty = 0
    sizing_binding: Counter[str] = Counter()
    sizing_pre_scale_pct: list[float] = []
    sizing_post_scale_pct: list[float] = []
    sizing_scale_ratios: list[float] = []
    sizing_stop_dists_pct: list[float] = []
    daily_gross_exposure_pct: list[float] = []
    daily_open_exposure_pct: list[float] = []
    daily_positions_count: list[int] = []
    daily_slot_full = 0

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

    def get_regime(ts: datetime) -> CoreRegimeGate | None:
        snap = regime_snapshots.get(ts.date())
        state_str = snap.state.value if snap is not None else "NONE"
        regime_state_counts[state_str] += 1
        if snap is not None and snap.allow_new_entry:
            vol_scalars_open.append(float(snap.vol_scalar))
        # 일일 MTM 직후 시점 노출률 계측
        ps = portfolio.snapshot(ts)
        if ps.equity > 0:
            exp_pct = float(ps.total_exposure / ps.equity * Decimal("100"))
            daily_gross_exposure_pct.append(exp_pct)
            if snap is not None and snap.allow_new_entry:
                daily_open_exposure_pct.append(exp_pct)
        daily_positions_count.append(ps.position_count)
        if ps.position_count >= s.slot_count:
            nonlocal daily_slot_full
            daily_slot_full += 1
        return CoreRegimeGate(snap)

    def on_trade_closed(trade: Trade) -> None:
        if _should_lockout_on_close(trade, c.stop_lockout_bars):
            exit_i = bar_index_by_ts.get(trade.exit_timestamp) if trade.exit_timestamp else None
            if exit_i is not None:
                lockout_until_idx[trade.symbol] = exit_i + c.stop_lockout_bars

    def _audit_entry_conditions(symbol: str, ts: datetime) -> None:
        nonlocal entry_check_total, entry_check_pass
        if portfolio.get_position(symbol) is not None:
            return
        idx = panel.ts_to_idx.get(symbol, {}).get(ts)
        if idx is None or idx < 120:
            return
        arr = panel.arrays[symbol]
        fast_arr = arr[fast_key]
        cur_fast = _f(float(fast_arr[idx]))
        prev_fast = _f(float(fast_arr[idx - 1]))
        lookback = max(1, c.oversold_lookback_bars)
        prev_slice = fast_arr[max(0, idx - lookback) : idx]
        valid_prev = prev_slice[np.isfinite(prev_slice)]
        recent_min = float(np.min(valid_prev)) if len(valid_prev) > 0 else None
        slow_val = _f(float(arr[slow_key][idx]))
        vol_ratio = _f(float(arr["volume_ratio_20"][idx]))
        close_pos = _f(float(arr["close_position"][idx]))
        entry_check_total += 1
        failed = False
        if cur_fast is None or prev_fast is None:
            entry_fail_reasons["cci_fast_missing"] += 1
            return
        if recent_min is None or recent_min > c.cci_entry:
            entry_fail_reasons["recent_min_gt_entry"] += 1
            failed = True
        if c.require_fresh_confirm_cross and prev_fast > c.cci_confirm:
            entry_fail_reasons["prev_fast_gt_confirm"] += 1
            failed = True
        if not (prev_fast < cur_fast and cur_fast > c.cci_confirm):
            entry_fail_reasons["rebound_or_confirm_fail"] += 1
            failed = True
        if c.cci_entry_max is not None and cur_fast > c.cci_entry_max:
            entry_fail_reasons["cur_fast_gt_entry_max"] += 1
            failed = True
        if slow_val is None or slow_val < c.cci_slow_min:
            entry_fail_reasons["cci_slow_lt_min"] += 1
            failed = True
        if vol_ratio is None or vol_ratio < c.volume_ratio_min:
            entry_fail_reasons["volume_ratio_lt_min"] += 1
            failed = True
        if c.close_position_min > 0.0 and (close_pos is None or close_pos < c.close_position_min):
            entry_fail_reasons["close_position_lt_min"] += 1
            failed = True
        if not failed:
            entry_check_pass += 1

    def get_universe(ts: datetime) -> list[str]:
        today_i = bar_index_by_ts[ts]
        stage1_syms, stage2_syms = selector.select_staged(ts)
        daily_l1.append(len(stage1_syms))
        daily_l2_pre_lockout.append(len(stage2_syms))

        # L1→L2 개별 탈락 사유 분해 (stage1 통과했으나 stage2 탈락한 종목 기준)
        s2_set = set(stage2_syms)
        cache = panel.selector_cache
        fast_col = f"cci_{u.cci_pullback_period}"
        for sym in stage1_syms:
            if sym in s2_set:
                continue
            s_idx = cache.row_index.get(sym, {}).get(ts)
            if s_idx is None:
                continue
            f_arr = cache.feature_arrays[sym]
            slope_arr = f_arr.get("ma20_slope_5d")
            slope_val = float(slope_arr[s_idx]) if slope_arr is not None else float("nan")
            slope_ok = math.isfinite(slope_val) and slope_val >= u.min_ma20_slope_pct
            f_series = f_arr.get(fast_col)
            oversold_ok = False
            if f_series is not None:
                lb = max(1, u.oversold_lookback_bars)
                sl = f_series[max(0, s_idx - lb) : s_idx]
                valid = sl[np.isfinite(sl)]
                oversold_ok = len(valid) > 0 and float(np.min(valid)) <= u.cci_oversold_level
            if not slope_ok:
                l2_drop_reasons["ma20_slope_fail"] += 1
            if not oversold_ok:
                l2_drop_reasons["cci_oversold_3d_fail"] += 1

        eligible: list[str] = []
        for sym in stage2_syms:
            if lockout_until_idx.get(sym, -1) <= today_i:
                eligible.append(sym)
            else:
                l2_drop_reasons["stop_lockout"] += 1
        daily_l2_post_lockout.append(len(eligible))

        _, candidates = selector.extract_ranking_features(
            ts,
            stage1_syms,
            eligible,
            cci_fast_period=c.cci_fast_period,
            cci_slow_period=c.cci_slow_period,
        )
        if not candidates:
            daily_ranked.append(0)
            return []
        ranked = [str(sym) for sym in ranker.rank(candidates)]
        daily_ranked.append(len(ranked))

        snap = regime_snapshots.get(ts.date())
        if snap is not None and snap.allow_new_entry:
            for sym in ranked:
                _audit_entry_conditions(sym, ts)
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

        entry_atr_val: float | None = None
        if pos is not None:
            entry_ts = getattr(pos, "entry_timestamp", None)
            entry_i = (
                panel.ts_to_idx.get(symbol, {}).get(entry_ts)
                if entry_ts is not None
                else None
            )
            if entry_i is not None:
                entry_atr_val = _f(float(arr["atr_pct"][entry_i]))

        features = {
            "rsi_14": _f(float(arr["rsi_14"][idx])),
            "cci_20": _f(float(arr["cci_20"][idx])),
            "cci_9": _f(float(arr["cci_9"][idx])),
            "cci_9_prev": _f(float(arr["cci_9"][idx - 1])),
            "cci_fast": _f(float(fast_arr[idx])),
            "cci_fast_prev": _f(float(fast_arr[idx - 1])),
            "cci_fast_recent_min": recent_min,
            "cci_slow": _f(float(arr[slow_key][idx])),
            "atr_pct": _f(float(arr["atr_pct"][idx])),
            "entry_atr_pct": entry_atr_val,
            "close_ma20": _f(float(arr["close_ma20"][idx])),
            "close_ma60": _f(float(arr["close_ma60"][idx])),
            "volume_ratio_20": _f(float(arr["volume_ratio_20"][idx])),
            "close_position": _f(float(arr["close_position"][idx])),
            "body_pct": _f(float(arr["body_pct"][idx])),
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

    def get_order_qty(
        symbol: str,
        ts: datetime,
        bar: ExecutionBar,
        snap: PortfolioSnapshot,
        regime: RegimeGate | None,
    ) -> Decimal:
        nonlocal sizing_calls, sizing_blocked_regime, sizing_zero_qty
        sizing_calls += 1
        px = bar.close if bar.close > 0 else bar.open
        if px <= 0:
            sizing_zero_qty += 1
            return Decimal("0")
        if regime is not None and (not regime.allow_new_entry or regime.max_gross_exposure <= 0):
            sizing_blocked_regime += 1
            return Decimal("0")
        scale = (
            Decimal(str(min(1.0, max(0.0, regime.max_gross_exposure))))
            if regime is not None
            else Decimal("1")
        )
        idx = panel.ts_to_idx[symbol][ts]
        arr = panel.arrays[symbol]
        adtv_val = arr["adtv_20"][idx]
        atr_pct_val = arr["atr_pct"][idx]
        max_cash_budget = max(
            Decimal("0"), snap.cash - snap.equity * Decimal(str(s.min_cash_pct))
        )
        max_pos_budget = snap.equity * Decimal(str(s.max_position_pct))
        atr_eff = (
            float(atr_pct_val)
            if math.isfinite(atr_pct_val) and atr_pct_val > 0
            else s.min_stop_pct
        )
        stop_dist = max(c.atr_stop_mult * atr_eff, s.min_stop_pct)
        target_budget = snap.equity * Decimal(str(s.risk_per_trade_pct / stop_dist))
        part_cap = (
            Decimal(str(adtv_val * u.participation_cap))
            if math.isfinite(adtv_val) and adtv_val > 0
            else max_pos_budget
        )
        budgets = {
            "target_atr_risk": target_budget,
            "max_position_20pct": max_pos_budget,
            "adtv_part_cap": part_cap,
            "max_cash_budget": max_cash_budget,
        }
        binding_key = min(budgets, key=lambda k: budgets[k])
        sizing_binding[binding_key] += 1
        pre_scale = budgets[binding_key]
        post_scale = pre_scale * scale
        if snap.equity > 0:
            sizing_pre_scale_pct.append(float(pre_scale / snap.equity * Decimal("100")))
            sizing_post_scale_pct.append(float(post_scale / snap.equity * Decimal("100")))
        sizing_scale_ratios.append(float(scale))
        sizing_stop_dists_pct.append(stop_dist * 100.0)
        qty = int(post_scale / (px * Decimal("1.003")))
        if qty <= 0:
            sizing_zero_qty += 1
        return Decimal(max(0, qty))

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
        enable_daily_mtm=True,
    )

    eq = [float(e.total_equity) for e in result.equity_curve]
    metrics = _compute_metrics(eq, result.trades, timeline, float(capital))
    final_prices = {
        p.symbol: p.current_price for p in portfolio.get_positions() if p.current_price > 0
    }
    invariants_ok = not portfolio.verify_invariants(final_prices)

    # ── 청산 사유 및 갭 초과 손실 분해 ──
    exit_groups: dict[str, list[dict[str, float]]] = {}
    pnl_by_symbol: dict[str, float] = {}
    for tr in result.trades:
        key = (tr.exit_reason or "unknown").split(":")[0].strip()
        basis = float(tr.entry_price * tr.entry_quantity)
        pnl_pct = float(tr.net_pnl) / basis * 100.0 if basis > 0 else 0.0
        pnl_by_symbol[tr.symbol] = pnl_by_symbol.get(tr.symbol, 0.0) + float(tr.net_pnl)

        # 진입 시점 명목 ATR 손절폭(2.5 x entry_atr_pct, 하한 2%) 대비 초과 손실 계산
        nominal_stop_pct = s.min_stop_pct * 100.0
        entry_i = panel.ts_to_idx.get(tr.symbol, {}).get(tr.entry_timestamp)
        if entry_i is not None:
            e_atr = float(panel.arrays[tr.symbol]["atr_pct"][entry_i])
            if math.isfinite(e_atr) and e_atr > 0:
                nominal_stop_pct = max(c.atr_stop_mult * e_atr, s.min_stop_pct) * 100.0
        overshoot_pct = pnl_pct - (-nominal_stop_pct)
        exit_groups.setdefault(key, []).append(
            {
                "pnl_pct": pnl_pct,
                "net_pnl": float(tr.net_pnl),
                "nominal_stop_pct": nominal_stop_pct,
                "overshoot_pct": overshoot_pct,
            }
        )

    exit_summary: dict[str, Any] = {}
    for k, rows in sorted(exit_groups.items()):
        pnls = [r["pnl_pct"] for r in rows]
        overs = [r["overshoot_pct"] for r in rows]
        noms = [r["nominal_stop_pct"] for r in rows]
        exit_summary[k] = {
            "count": len(rows),
            "net_pnl_krw": round(sum(r["net_pnl"] for r in rows), 0),
            "avg_pnl_pct": _mean(pnls),
            "min_pnl_pct": round(min(pnls), 2),
            "avg_nominal_stop_pct": _mean(noms),
            "avg_overshoot_vs_nominal_pp": _mean(overs),
            "p10_overshoot_pp": _pct(overs, 10),
            "worst_overshoot_pp": round(min(overs), 2),
        }

    # ── 수익 편중도 ──
    sorted_syms = sorted(pnl_by_symbol.items(), key=lambda kv: kv[1], reverse=True)
    total_realized = sum(pnl_by_symbol.values())
    concentration = {
        "total_realized_krw": round(total_realized, 0),
        "top1_symbol": sorted_syms[0][0] if sorted_syms else None,
        "top1_krw": round(sorted_syms[0][1], 0) if sorted_syms else 0.0,
        "top3_krw": round(sum(v for _, v in sorted_syms[:3]), 0),
        "top5_krw": round(sum(v for _, v in sorted_syms[:5]), 0),
        "ex_top1_krw": round(total_realized - (sorted_syms[0][1] if sorted_syms else 0.0), 0),
        "ex_top3_krw": round(total_realized - sum(v for _, v in sorted_syms[:3]), 0),
        "ex_top5_krw": round(total_realized - sum(v for _, v in sorted_syms[:5]), 0),
    }

    cost_totals = execution.cost_totals
    fill_counts = execution.fill_counts
    buy_reject_reasons = execution.buy_reject_reasons
    cap_f = float(capital)
    total_cost_krw = sum(float(v) for v in cost_totals.values())
    cost_breakdown = {
        "fills": fill_counts,
        **{k: round(float(v), 0) for k, v in cost_totals.items()},
        "total_cost_krw": round(total_cost_krw, 0),
        "total_cost_pct_of_capital": round(total_cost_krw / cap_f * 100.0, 2),
        "fee_pct_of_capital": round(float(cost_totals["buy_fee"] + cost_totals["sell_fee"]) / cap_f * 100.0, 2),
        "tax_pct_of_capital": round(float(cost_totals["sell_tax"]) / cap_f * 100.0, 2),
        "slippage_pct_of_capital": round(float(cost_totals["buy_slippage"] + cost_totals["sell_slippage"]) / cap_f * 100.0, 2),
    }

    return {
        "split": split_name,
        "cost_mult": float(cost_mult),
        "trading_days": len(timeline),
        "metrics": metrics,
        "invariants_ok": invariants_ok,
        "regime_state_days": dict(regime_state_counts),
        "vol_scalar_open": {
            "mean": _mean(vol_scalars_open),
            "p10": _pct(vol_scalars_open, 10),
            "median": _pct(vol_scalars_open, 50),
            "p90": _pct(vol_scalars_open, 90),
        },
        "funnel": {
            "avg_l1": _mean([float(x) for x in daily_l1]),
            "avg_l2_pre_lockout": _mean([float(x) for x in daily_l2_pre_lockout]),
            "avg_l2_post_lockout": _mean([float(x) for x in daily_l2_post_lockout]),
            "avg_ranked_top10": _mean([float(x) for x in daily_ranked]),
            "avg_daily_buy_signals": float(result.universe_stats.get("avg_daily_buy_signals", 0.0)),
            "zero_universe_days": int(result.universe_stats.get("zero_universe_days", 0)),
            "l2_drop_reasons": dict(l2_drop_reasons),
            "entry_checks_open_days": entry_check_total,
            "entry_pass_open_days": entry_check_pass,
            "entry_pass_rate_pct": round(entry_check_pass / entry_check_total * 100.0, 2)
            if entry_check_total
            else 0.0,
            "entry_fail_reasons": dict(entry_fail_reasons),
            "buy_reject_reasons": dict(buy_reject_reasons),
        },
        "exposure_and_sizing": {
            "gross_exposure_all_days_pct": {
                "mean": _mean(daily_gross_exposure_pct),
                "median": _pct(daily_gross_exposure_pct, 50),
                "p90": _pct(daily_gross_exposure_pct, 90),
                "max": round(max(daily_gross_exposure_pct), 2) if daily_gross_exposure_pct else 0.0,
            },
            "gross_exposure_open_regime_pct": {
                "mean": _mean(daily_open_exposure_pct),
                "median": _pct(daily_open_exposure_pct, 50),
                "p90": _pct(daily_open_exposure_pct, 90),
                "max": round(max(daily_open_exposure_pct), 2) if daily_open_exposure_pct else 0.0,
            },
            "avg_positions_held": _mean([float(x) for x in daily_positions_count]),
            "slot_full_days": daily_slot_full,
            "sizing_calls": sizing_calls,
            "sizing_blocked_regime": sizing_blocked_regime,
            "sizing_zero_qty": sizing_zero_qty,
            "sizing_binding_counts": dict(sizing_binding),
            "avg_pre_scale_budget_pct": _mean(sizing_pre_scale_pct),
            "avg_post_scale_budget_pct": _mean(sizing_post_scale_pct),
            "avg_regime_scale": _mean(sizing_scale_ratios),
            "avg_stop_dist_pct": _mean(sizing_stop_dists_pct),
        },
        "exit_and_gap_overshoot": exit_summary,
        "cost_breakdown": cost_breakdown,
        "concentration": concentration,
    }


def _render_markdown(payload: dict[str, Any]) -> str:
    tr1 = payload["splits"]["is_train_1x"]
    tr2 = payload["splits"]["is_train_2x"]
    vl1 = payload["splits"]["is_val_1x"]
    vl2 = payload["splits"]["is_val_2x"]
    audit = payload["cost_model_audit"]
    mode_counts = Counter(r["mode"] for r in audit)

    lines = [
        "# 0-Trial 정본 `FR+B60` 병목 정량 진단 보고서",
        "",
        f"- **작성일**: `{payload['generated_at_kst']} KST` | **0-Trial** | `OOS(2024+)` 봉인 | 보호 파일·실전 경계 **0줄 변경**",
        f"- **정본 재현 검증**: `IS-Train {tr1['metrics']['total_return_pct']:+.2f}%` (기대 `+3.64%`), `IS-Val {vl1['metrics']['total_return_pct']:+.2f}%` (기대 `+0.34%`), `invariants_ok={tr1['invariants_ok'] and vl1['invariants_ok']}`",
        "",
        "## 1. 레짐 일수 및 실질 노출률·이중 축소(`target_budget x regime.scale`)",
        "",
        "| 구간 | 거래일 | `NORMAL_TREND` | `NORMAL_RANGE` | `STRESS/BEAR/CRISIS` | 평균 노출(전체/오픈) | 중앙/P90(오픈) | 평균 보유슬롯 | `slot_full`일 |",
        "|:--|---:|---:|---:|---:|:--|:--|:--:|---:|",
    ]
    for name, d in (("IS-Train", tr1), ("IS-Val", vl1)):
        rs = d["regime_state_days"]
        blocked = rs.get("STRESS", 0) + rs.get("BEAR", 0) + rs.get("CRISIS", 0) + rs.get("UNKNOWN", 0)
        ex_all = d["exposure_and_sizing"]["gross_exposure_all_days_pct"]
        ex_op = d["exposure_and_sizing"]["gross_exposure_open_regime_pct"]
        lines.append(
            f"| `{name}` | `{d['trading_days']}` | `{rs.get('NORMAL_TREND', 0)}` | `{rs.get('NORMAL_RANGE', 0)}` | `{blocked}` "
            f"| `{ex_all['mean']:.2f}% / {ex_op['mean']:.2f}%` | `{ex_op['median']:.2f}% / {ex_op['p90']:.2f}%` "
            f"| `{d['exposure_and_sizing']['avg_positions_held']:.2f}` | `{d['exposure_and_sizing']['slot_full_days']}` |"
        )

    lines += [
        "",
        "| 구간 | 평균 `stop_dist%` | `scale` 적용 전 예산% | `scale` 평균 | `scale` 적용 후 예산% | `vol_scalar`(오픈) 평균/중앙 | 바인딩 제약 (`sizing_binding_counts`) |",
        "|:--|---:|---:|---:|---:|:--|:--|",
    ]
    for name, d in (("IS-Train", tr1), ("IS-Val", vl1)):
        es = d["exposure_and_sizing"]
        vs = d["vol_scalar_open"]
        lines.append(
            f"| `{name}` | `{es['avg_stop_dist_pct']:.2f}%` | `{es['avg_pre_scale_budget_pct']:.2f}%` "
            f"| `{es['avg_regime_scale']:.2f}` | `{es['avg_post_scale_budget_pct']:.2f}%` "
            f"| `{vs['mean']:.2f} / {vs['median']:.2f}` | `{es['sizing_binding_counts']}` |"
        )

    lines += [
        "",
        "## 2. 진입 깔때기(Funnel) 통과율",
        "",
        "| 구간 | 일평균 `L1` | `L2` (락아웃 전/후) | `Rank Top10` | 일평균 `BUY` 신호 | `Entry` 검사/통과(통과율) | `BUY` 거부 |",
        "|:--|---:|:--|---:|---:|:--|:--|",
    ]
    for name, d in (("IS-Train", tr1), ("IS-Val", vl1)):
        fn = d["funnel"]
        lines.append(
            f"| `{name}` | `{fn['avg_l1']:.1f}` | `{fn['avg_l2_pre_lockout']:.1f} / {fn['avg_l2_post_lockout']:.1f}` "
            f"| `{fn['avg_ranked_top10']:.1f}` | `{fn['avg_daily_buy_signals']:.2f}` "
            f"| `{fn['entry_checks_open_days']} / {fn['entry_pass_open_days']} ({fn['entry_pass_rate_pct']:.2f}%)` "
            f"| `{fn['buy_reject_reasons']}` |"
        )

    lines += [
        "",
        "### 진입 탈락 사유(중복 카운트 — 오픈 레짐일 `Rank Top10` 기준)",
        "",
        f"- **IS-Train `L2` 탈락**: `{tr1['funnel']['l2_drop_reasons']}`",
        f"- **IS-Train `Entry` 탈락**: `{tr1['funnel']['entry_fail_reasons']}`",
        f"- **IS-Val `L2` 탈락**: `{vl1['funnel']['l2_drop_reasons']}`",
        f"- **IS-Val `Entry` 탈락**: `{vl1['funnel']['entry_fail_reasons']}`",
        "",
        "## 3. 청산 사유 및 `D→D+1` 갭 초과 손실 분포",
        "",
        "| 구간 | 청산 사유 | 건수 | 실현손익(KRW) | 평균% | 최악% | 명목손절% | 초과분 평균/P10/최악(`pp`) |",
        "|:--|:--|---:|---:|---:|---:|---:|:--|",
    ]
    for name, d in (("IS-Train", tr1), ("IS-Val", vl1)):
        for reason, rv in d["exit_and_gap_overshoot"].items():
            lines.append(
                f"| `{name}` | `{reason}` | `{rv['count']}` | `{rv['net_pnl_krw']:+,.0f}` "
                f"| `{rv['avg_pnl_pct']:+.2f}%` | `{rv['min_pnl_pct']:+.2f}%` | `-{rv['avg_nominal_stop_pct']:.2f}%` "
                f"| `{rv['avg_overshoot_vs_nominal_pp']:+.2f} / {rv['p10_overshoot_pp']:+.2f} / {rv['worst_overshoot_pp']:+.2f}` |"
            )

    lines += [
        "",
        "## 4. 거래비용 분해 (초기자본 `50M` 대비)",
        "",
        "| 구간 | 배수 | 순수익% | 체결(매수/매도) | 수수료(KRW / %p) | 거래세(KRW / %p) | 슬리피지(KRW / %p) | 합계(KRW / %p) |",
        "|:--|:--|---:|:--|:--|:--|:--|:--|",
    ]
    for name, d in (("IS-Train 1x", tr1), ("IS-Train 2x", tr2), ("IS-Val 1x", vl1), ("IS-Val 2x", vl2)):
        cb = d["cost_breakdown"]
        fee_k = cb["buy_fee"] + cb["sell_fee"]
        slp_k = cb["buy_slippage"] + cb["sell_slippage"]
        lines.append(
            f"| `{name}` | `{d['cost_mult']:.0f}x` | `{d['metrics']['total_return_pct']:+.2f}%` "
            f"| `{cb['fills']['buy']}/{cb['fills']['sell']}` "
            f"| `{fee_k:,.0f} ({cb['fee_pct_of_capital']:.2f}%p)` "
            f"| `{cb['sell_tax']:,.0f} ({cb['tax_pct_of_capital']:.2f}%p)` "
            f"| `{slp_k:,.0f} ({cb['slippage_pct_of_capital']:.2f}%p)` "
            f"| `{cb['total_cost_krw']:,.0f} ({cb['total_cost_pct_of_capital']:.2f}%p)` |"
        )

    lines += [
        "",
        "## 5. 수익 편중도 (실현손익 기준)",
        "",
        "| 구간 | 총 실현손익(KRW) | Top1 (`종목`) | Top3(KRW) | Top5(KRW) | Top1 제외 | Top3 제외 | Top5 제외 |",
        "|:--|---:|:--|---:|---:|---:|---:|---:|",
    ]
    for name, d in (("IS-Train", tr1), ("IS-Val", vl1)):
        cc = d["concentration"]
        lines.append(
            f"| `{name}` | `{cc['total_realized_krw']:+,.0f}` | `{cc['top1_krw']:+,.0f}` (`{cc['top1_symbol']}`) "
            f"| `{cc['top3_krw']:+,.0f}` | `{cc['top5_krw']:+,.0f}` "
            f"| `{cc['ex_top1_krw']:+,.0f}` | `{cc['ex_top3_krw']:+,.0f}` | `{cc['ex_top5_krw']:+,.0f}` |"
        )

    lines += [
        "",
        "## 6. 부록 — `CostModel` 호출처 감사",
        "",
        f"- 집계: `{dict(mode_counts)}` (총 `{len(audit)}`곳)",
        "",
        "| 파일 | 라인 | 호출 | 모드 |",
        "|:--|---:|:--|:--|",
    ]
    for r in audit:
        lines.append(f"| `{r['file']}` | `{r['line']}` | `{r['call']}` | `{r['mode']}` |")

    return "\n".join(lines) + "\n"


def main() -> None:
    from src.regime.core_regime import CoreRegimeConfig, evaluate_series  # noqa: PLC0415

    bench_path = _REPO_ROOT / "data" / "shared_cache" / "krx_etf" / "102110.pkl"
    bench = pd.read_pickle(bench_path)
    bench.index = pd.to_datetime(bench.index).tz_localize(None)
    if bench.index.max() > pd.Timestamp(IS_END):
        raise SystemExit("OOS detected in benchmark — blocked")

    panel = _load_stock_panel(
        _REPO_ROOT / "data" / "shared_cache" / "krx_stocks_v3",
        max_date=IS_END,
        allow_oos=False,
    )
    print(f"Loaded common stocks (IS only): {len(panel.raw_dfs)}")
    breadth_60 = _compute_causal_breadth60_ew_all(panel, bench.index, ma_window=60)
    snaps = evaluate_series(
        bench, cfg=CoreRegimeConfig(enable_fast_reclaim=True), breadth_60=breadth_60
    )
    regime_snapshots = {s.asof: s for s in snaps}

    all_dates = sorted(
        d.to_pydatetime()
        for d in bench.index
        if pd.Timestamp(TRAIN_START) <= d <= pd.Timestamp(VAL_END)
    )
    train_tl = [d for d in all_dates if TRAIN_START <= d <= TRAIN_END]
    val_tl = [d for d in all_dates if VAL_START <= d <= VAL_END]
    defn = load_strategy_definition(_PRESET_PATH)

    tr1 = _diagnose_split("is_train", panel, train_tl, defn, regime_snapshots, cost_mult=Decimal("1"))
    tr2 = _diagnose_split("is_train", panel, train_tl, defn, regime_snapshots, cost_mult=Decimal("2"))
    vl1 = _diagnose_split("is_val", panel, val_tl, defn, regime_snapshots, cost_mult=Decimal("1"))
    vl2 = _diagnose_split("is_val", panel, val_tl, defn, regime_snapshots, cost_mult=Decimal("2"))

    # 정본 E0_Base 재현 assert
    assert tr1["invariants_ok"] and vl1["invariants_ok"], "Portfolio invariant violation"
    assert abs(tr1["metrics"]["total_return_pct"] - 3.64) <= 0.01, (
        f"IS-Train mismatch: {tr1['metrics']['total_return_pct']}"
    )
    assert abs(vl1["metrics"]["total_return_pct"] - 0.34) <= 0.01, (
        f"IS-Val mismatch: {vl1['metrics']['total_return_pct']}"
    )

    payload = {
        "generated_at_kst": "2026-12-23",
        "oos_sealed": True,
        "zero_trial": True,
        "preset": str(_PRESET_PATH.name),
        "splits": {
            "is_train_1x": tr1,
            "is_train_2x": tr2,
            "is_val_1x": vl1,
            "is_val_2x": vl2,
        },
        "cost_model_audit": _audit_cost_model_callers(),
    }
    _OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    _OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _OUT_MD.write_text(_render_markdown(payload), encoding="utf-8")
    print(
        f"Repro OK: TR={tr1['metrics']['total_return_pct']:+.2f}% (2x {tr2['metrics']['total_return_pct']:+.2f}%) | "
        f"VL={vl1['metrics']['total_return_pct']:+.2f}% (2x {vl2['metrics']['total_return_pct']:+.2f}%)"
    )
    print(f"Saved JSON -> {_OUT_JSON}")
    print(f"Saved MD   -> {_OUT_MD}")


if __name__ == "__main__":
    main()
