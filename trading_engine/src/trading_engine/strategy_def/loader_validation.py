"""전략 정의 fail-closed 검증 (loader facade에서 재노출)."""

from __future__ import annotations

from trading_engine.strategy_def.schemas import (
    CciTuningParameters,
    SizingParameters,
    StrategyDefinition,
    TrendExitDefinition,
)

__all__ = [
    "LEGACY_FROZEN_STRATEGY_IDS",
    "_HIGH_252_WARMUP_BARS",
    "_MA120_WARMUP_BARS",
    "_MAX_REBALANCE_COST_BUFFER",
    "_MAX_RISK_PER_TRADE",
    "_MAX_TP1_COST_BUFFER",
    "_MIN_HISTORY_BARS",
    "_VALID_CCI_PERIODS",
    "_VALID_EXIT_CHANNELS",
    "_validate_breakout_and_rebalance",
    "_validate_cci_tuning",
    "_validate_execution",
    "_validate_exit",
    "_validate_exit_profit",
    "_validate_sizing",
    "_validate_sizing_guards",
    "_validate_tp1_and_trail",
    "_validate_universe",
    "_validate_universe_v2_guards",
    "validate_live_execution_guards",
    "validate_strategy_definition",
]

# P0-10 동결 레거시 예외 전략 ID(실전 기동 차단 대상, 연구 비교 보존용).
LEGACY_FROZEN_STRATEGY_IDS: frozenset[str] = frozenset(
    {
        "cci_tuned_fr_b60_defensive",
        "cci_tuned_fr_b60_tp1_trail",
    }
)

_MIN_HISTORY_BARS = 20


_MA120_WARMUP_BARS = 120


_HIGH_252_WARMUP_BARS = 252


_MAX_RISK_PER_TRADE = 0.20


_MAX_TP1_COST_BUFFER = 0.20


_MAX_REBALANCE_COST_BUFFER = 0.20


_VALID_CCI_PERIODS = frozenset({9, 14, 20, 40})


_VALID_EXIT_CHANNELS = frozenset({10, 15, 20})


def _validate_universe(defn: StrategyDefinition) -> None:
    u = defn.universe
    if not (0.0 < u.participation_cap <= 1.0):
        raise ValueError(f"participation_cap은 (0, 1] 범위여야 합니다: {u.participation_cap}")
    if u.min_history_bars < _MIN_HISTORY_BARS:
        raise ValueError(f"min_history_bars는 20 이상이어야 합니다: {u.min_history_bars}")
    if u.min_price is not None and u.min_price <= 0:
        raise ValueError(f"min_price는 양수여야 합니다: {u.min_price}")
    if u.min_price is not None and u.max_price is not None and u.min_price > u.max_price:
        raise ValueError("min_price는 max_price보다 클 수 없습니다.")
    if u.min_adtv20 is not None and u.min_adtv20 <= 0:
        raise ValueError(f"min_adtv20은 양수여야 합니다: {u.min_adtv20}")
    if u.cci_trend_period not in _VALID_CCI_PERIODS:
        raise ValueError(f"지원하지 않는 cci_trend_period입니다: {u.cci_trend_period}")
    if u.cci_pullback_period not in _VALID_CCI_PERIODS:
        raise ValueError(f"지원하지 않는 cci_pullback_period입니다: {u.cci_pullback_period}")
    if u.oversold_lookback_bars < 1:
        raise ValueError("universe.oversold_lookback_bars는 1 이상이어야 합니다.")
    _validate_universe_v2_guards(defn)


def _validate_universe_v2_guards(defn: StrategyDefinition) -> None:
    u = defn.universe
    if u.pullback_atr_min is not None and u.pullback_atr_min < 0.0:
        raise ValueError(f"pullback_atr_min은 0 이상이어야 합니다: {u.pullback_atr_min}")
    if (
        u.pullback_atr_min is not None
        and u.pullback_atr_max is not None
        and u.pullback_atr_min > u.pullback_atr_max
    ):
        raise ValueError("pullback_atr_min은 pullback_atr_max보다 클 수 없습니다.")
    if u.max_atr_pct <= 0.0 or u.max_rvol_med20 <= 0.0 or u.min_rvol_med20 <= 0.0:
        raise ValueError("max_atr_pct, max_rvol_med20, min_rvol_med20은 양수여야 합니다.")
    if not (0.0 <= u.min_clv <= 1.0):
        raise ValueError(f"min_clv는 [0, 1] 범위여야 합니다: {u.min_clv}")
    if u.max_credit_ratio is not None and not (0.0 <= u.max_credit_ratio <= 1.0):
        raise ValueError(f"max_credit_ratio는 [0, 1] 범위여야 합니다: {u.max_credit_ratio}")
    if u.min_signed_er_60 is not None and not (-1.0 <= u.min_signed_er_60 <= 1.0):
        raise ValueError(f"min_signed_er_60은 [-1, 1] 범위여야 합니다: {u.min_signed_er_60}")
    if u.min_high_252_ratio is not None and not (0.0 < u.min_high_252_ratio <= 1.0):
        raise ValueError(
            f"min_high_252_ratio는 (0, 1] 범위여야 합니다: {u.min_high_252_ratio}"
        )
    if u.max_debt_ratio is not None and u.max_debt_ratio < 0.0:
        raise ValueError(f"max_debt_ratio는 0 이상이어야 합니다: {u.max_debt_ratio}")
    if u.max_fundamental_stale_days is not None and u.max_fundamental_stale_days < 1:
        raise ValueError(
            "max_fundamental_stale_days는 1 이상이어야 합니다: "
            f"{u.max_fundamental_stale_days}"
        )
    if u.require_above_ma120 and u.min_history_bars < _MA120_WARMUP_BARS:
        raise ValueError(
            "require_above_ma120 사용 시 min_history_bars는 120 이상이어야 합니다: "
            f"{u.min_history_bars}"
        )
    if u.min_high_252_ratio is not None and u.min_history_bars < _HIGH_252_WARMUP_BARS:
        raise ValueError(
            "min_high_252_ratio 사용 시 min_history_bars는 252 이상이어야 합니다: "
            f"{u.min_history_bars}"
        )


def _validate_breakout_and_rebalance(defn: StrategyDefinition) -> None:
    b = defn.breakout
    if b.lookback_bars not in {20, 55}:
        raise ValueError(f"breakout.lookback_bars는 20 또는 55만 허용됩니다: {b.lookback_bars}")
    if b.min_rvol_med20 < 0.0:
        raise ValueError(f"breakout.min_rvol_med20은 0 이상이어야 합니다: {b.min_rvol_med20}")
    if not (0.0 <= b.min_close_position <= 1.0):
        raise ValueError(
            f"breakout.min_close_position은 [0, 1] 범위여야 합니다: {b.min_close_position}"
        )
    if b.max_extension_atr is not None and b.max_extension_atr <= 0.0:
        raise ValueError(
            f"breakout.max_extension_atr는 양수여야 합니다: {b.max_extension_atr}"
        )
    r = defn.rebalance
    if r.cadence_bars is not None and r.cadence_bars < 1:
        raise ValueError(f"rebalance.cadence_bars는 1 이상이어야 합니다: {r.cadence_bars}")
    if not (0.0 <= r.no_trade_band < 1.0):
        raise ValueError(f"rebalance.no_trade_band는 [0, 1) 범위여야 합니다: {r.no_trade_band}")
    if not (0.0 <= r.cost_buffer_pct < _MAX_REBALANCE_COST_BUFFER):
        raise ValueError(
            f"rebalance.cost_buffer_pct는 [0, 0.2) 범위여야 합니다: {r.cost_buffer_pct}"
        )
    if r.min_trade_value < 0.0:
        raise ValueError(f"rebalance.min_trade_value는 0 이상이어야 합니다: {r.min_trade_value}")
    if r.max_position_pct is not None and not (0.0 < r.max_position_pct <= 1.0):
        raise ValueError(
            f"rebalance.max_position_pct는 (0, 1] 범위여야 합니다: {r.max_position_pct}"
        )


def _validate_execution(defn: StrategyDefinition) -> None:
    e = defn.execution
    if not (0.0 <= e.slippage_cap_pct < _MAX_REBALANCE_COST_BUFFER):
        raise ValueError(
            f"execution.slippage_cap_pct는 [0, 0.2) 범위여야 합니다: {e.slippage_cap_pct}"
        )


def _validate_exit(defn: StrategyDefinition) -> None:
    ex = defn.exit
    if ex.atr_stop_mult <= 0.0 or not (0.0 < ex.min_stop_pct < 1.0):
        raise ValueError("exit.atr_stop_mult > 0, exit.min_stop_pct in (0, 1) 필수.")
    if ex.max_stop_loss_pct is not None and not (0.0 < ex.max_stop_loss_pct < 1.0):
        raise ValueError("exit.max_stop_loss_pct는 (0, 1) 범위여야 합니다.")
    if ex.step_stop_trigger_atr is not None and ex.step_stop_trigger_atr <= 0.0:
        raise ValueError("exit.step_stop_trigger_atr는 양수여야 합니다.")
    if ex.step_stop_target_atr < 0.0:
        raise ValueError("exit.step_stop_target_atr는 0 이상이어야 합니다.")
    if ex.dist_day_body_max > 0.0 or ex.dist_day_rvol_min < 0.0:
        raise ValueError("exit.dist_day_body_max <= 0, dist_day_rvol_min >= 0 필수.")
    if not (0.0 <= ex.dist_day_clv_max <= 1.0):
        raise ValueError("exit.dist_day_clv_max는 [0, 1] 범위여야 합니다.")
    if ex.stale_time_stop_bars is not None and ex.stale_time_stop_bars < 1:
        raise ValueError("exit.stale_time_stop_bars는 1 이상이어야 합니다.")
    if ex.stale_profit_hold_bars is not None and ex.stale_profit_hold_bars < 1:
        raise ValueError("exit.stale_profit_hold_bars는 1 이상이어야 합니다.")
    _validate_exit_profit(ex)


def _validate_exit_profit(ex: TrendExitDefinition) -> None:
    if not (0.0 <= ex.stale_profit_floor <= ex.stale_profit_min_pnl <= ex.profit_activate_pct):
        raise ValueError(
            "0 <= stale_profit_floor <= stale_profit_min_pnl <= profit_activate_pct 필수."
        )
    if not (0.0 <= ex.profit_lock_pct <= ex.profit_activate_pct < 1.0):
        raise ValueError("0 <= exit.profit_lock_pct <= exit.profit_activate_pct < 1 필수.")
    if ex.trail_atr_mult is not None and ex.trail_atr_mult <= 0.0:
        raise ValueError("exit.trail_atr_mult는 양수여야 합니다.")
    if ex.supertrend_atr_mult is not None and ex.supertrend_atr_mult <= 0.0:
        raise ValueError("exit.supertrend_atr_mult는 양수여야 합니다.")
    if ex.exit_channel_bars is not None and ex.exit_channel_bars not in _VALID_EXIT_CHANNELS:
        raise ValueError(f"지원하지 않는 exit.exit_channel_bars입니다: {ex.exit_channel_bars}")
    if ex.tp1_sell_ratio is not None and not (0.0 < ex.tp1_sell_ratio < 1.0):
        raise ValueError("exit.tp1_sell_ratio는 (0, 1) 범위여야 합니다.")
    if ex.tp1_trigger_pct is not None and not (0.0 < ex.tp1_trigger_pct < 1.0):
        raise ValueError("exit.tp1_trigger_pct는 (0, 1) 범위여야 합니다.")


def validate_live_execution_guards(defn: StrategyDefinition) -> None:
    """실전/페이퍼 기동 시 실행 가드 및 비-CCI 기계적 청산(P0-10) 활성화를 강제한다."""
    if defn.strategy_id in LEGACY_FROZEN_STRATEGY_IDS:
        raise ValueError(
            f"동결 레거시 전략({defn.strategy_id})은 실전/페이퍼 라이브 기동이 금지됩니다."
        )
    e = defn.execution
    missing: list[str] = []
    if not e.block_limit_down_sell:
        missing.append("execution.block_limit_down_sell=true")
    if not e.block_zero_volume:
        missing.append("execution.block_zero_volume=true")
    if not e.round_to_krx_tick:
        missing.append("execution.round_to_krx_tick=true")
    if defn.strategy_kind not in ("breakout", "quality_uptrend_rebalance") and (
        not defn.exit.use_trend_exit
    ):
        missing.append("exit.use_trend_exit=true")
    if missing:
        raise ValueError(
            f"전략({defn.strategy_id})의 실전 안전 가드가 비활성 상태입니다: {', '.join(missing)}"
        )


def validate_strategy_definition(
    defn: StrategyDefinition,
    *,
    strict_live_guards: bool = False,
) -> None:
    """교차 제약 조건을 검증하고 위반 시 ValueError를 발생시킨다."""
    _validate_universe(defn)
    if defn.ranking.max_candidates is not None and defn.ranking.max_candidates < 1:
        raise ValueError("ranking.max_candidates는 1 이상이어야 합니다.")
    _validate_cci_tuning(defn)
    _validate_sizing(defn)
    _validate_breakout_and_rebalance(defn)
    _validate_execution(defn)
    _validate_exit(defn)
    if strict_live_guards:
        validate_live_execution_guards(defn)


def _validate_cci_tuning(defn: StrategyDefinition) -> None:
    c = defn.cci_tuning
    if c.cci_fast_period not in {9, 14}:
        raise ValueError(f"cci_fast_period는 9 또는 14만 허용됩니다: {c.cci_fast_period}")
    if c.cci_slow_period not in {20, 40}:
        raise ValueError(f"cci_slow_period는 20 또는 40만 허용됩니다: {c.cci_slow_period}")
    if c.cci_fast_period >= c.cci_slow_period:
        raise ValueError("cci_fast_period는 cci_slow_period보다 작아야 합니다.")
    if not (c.cci_entry <= c.cci_confirm < c.cci_exit):
        raise ValueError("cci_entry <= cci_confirm < cci_exit를 만족해야 합니다.")
    if c.oversold_lookback_bars < 1:
        raise ValueError("cci_tuning.oversold_lookback_bars는 1 이상이어야 합니다.")
    if not (0.0 <= c.close_position_min <= 1.0):
        raise ValueError("close_position_min은 [0, 1] 범위여야 합니다.")
    if c.atr_stop_mult <= 0 or c.time_stop_bars < 1 or c.stop_lockout_bars < 0:
        raise ValueError("atr_stop_mult > 0, time_stop_bars >= 1, stop_lockout_bars >= 0 필수.")
    if c.max_stop_loss_pct is not None and not (0.0 < c.max_stop_loss_pct < 1.0):
        raise ValueError(f"max_stop_loss_pct는 (0, 1) 범위여야 합니다: {c.max_stop_loss_pct}")
    if c.min_hold_before_trend_exit < 0 or c.min_hold_bars_for_tp < 0:
        raise ValueError(
            "min_hold_before_trend_exit 및 min_hold_bars_for_tp는 0 이상이어야 합니다."
        )
    if c.cci_entry_max is not None:
        if not (c.cci_entry < c.cci_entry_max < c.cci_exit):
            raise ValueError("cci_entry < cci_entry_max < cci_exit를 만족해야 합니다.")
        if (
            c.timing_mode in ("a2_confirm", "hook_rebound", "multi_cci_sync")
            and c.cci_entry_max <= c.cci_confirm
        ):
            raise ValueError("cci_entry_max는 cci_confirm보다 커야 합니다.")
    _validate_tp1_and_trail(c)


def _validate_tp1_and_trail(c: CciTuningParameters) -> None:
    if c.tp1_sell_ratio is not None and not (0.0 < c.tp1_sell_ratio <= 1.0):
        raise ValueError(f"tp1_sell_ratio는 (0, 1] 범위여야 합니다: {c.tp1_sell_ratio}")
    if c.trail_atr_mult is not None and c.trail_atr_mult <= 0.0:
        raise ValueError(f"trail_atr_mult는 양수여야 합니다: {c.trail_atr_mult}")
    if c.trail_atr_mult is not None and (c.tp1_sell_ratio is None or c.tp1_sell_ratio == 1.0):
        raise ValueError(
            "trail_atr_mult 사용 시 tp1_sell_ratio는 (0, 1) 범위로 설정되어야 합니다."
        )
    if not (0.0 <= c.tp1_cost_buffer_pct < _MAX_TP1_COST_BUFFER):
        raise ValueError(
            f"tp1_cost_buffer_pct는 [0, 0.20) 범위여야 합니다: {c.tp1_cost_buffer_pct}"
        )


def _validate_sizing(defn: StrategyDefinition) -> None:
    s = defn.sizing
    if s.slot_count < 1 or s.max_daily_new_positions < 1 or s.fixed_qty < 1:
        raise ValueError("slot_count, max_daily_new_positions, fixed_qty는 1 이상이어야 합니다.")
    if not (0.0 < s.risk_per_trade_pct <= _MAX_RISK_PER_TRADE):
        raise ValueError("risk_per_trade_pct는 (0, 0.20] 범위여야 합니다.")
    if s.min_stop_pct <= 0.0:
        raise ValueError("min_stop_pct는 양수여야 합니다.")
    if not (0.0 <= s.cost_buffer_pct < _MAX_REBALANCE_COST_BUFFER):
        raise ValueError("cost_buffer_pct는 [0, 0.20) 범위여야 합니다.")
    if not (0.0 < s.max_position_pct <= 1.0):
        raise ValueError("max_position_pct는 (0, 1] 범위여야 합니다.")
    if not (0.0 < s.max_total_invested_pct <= 1.0):
        raise ValueError("max_total_invested_pct는 (0, 1] 범위여야 합니다.")
    if not (0.0 <= s.min_cash_pct < 1.0):
        raise ValueError("min_cash_pct는 [0, 1) 범위여야 합니다.")
    _validate_sizing_guards(s)


def _validate_sizing_guards(s: SizingParameters) -> None:
    for name, val in (
        ("max_order_pct", s.max_order_pct),
        ("max_participation_pct", s.max_participation_pct),
        ("max_sector_pct", s.max_sector_pct),
    ):
        if val is not None and not (0.0 < val <= 1.0):
            raise ValueError(f"{name}는 (0, 1] 범위여야 합니다.")
    for name, val in (
        ("max_daily_loss_pct", s.max_daily_loss_pct),
        ("gap_emergency_stop_pct", s.gap_emergency_stop_pct),
        ("dd_throttle_pct", s.dd_throttle_pct),
        ("dd_halt_pct", s.dd_halt_pct),
    ):
        if val is not None and not (0.0 < val < 1.0):
            raise ValueError(f"{name}는 (0, 1) 범위여야 합니다.")
    if s.max_open_gap_pct is not None and s.max_open_gap_pct < 0.0:
        raise ValueError(f"max_open_gap_pct는 0 이상이어야 합니다: {s.max_open_gap_pct}")
    if not (0.0 < s.dd_throttle_scale <= 1.0):
        raise ValueError("dd_throttle_scale은 (0, 1] 범위여야 합니다.")
    if (
        s.dd_throttle_pct is not None
        and s.dd_halt_pct is not None
        and s.dd_throttle_pct >= s.dd_halt_pct
    ):
        raise ValueError("dd_throttle_pct는 dd_halt_pct보다 작아야 합니다.")
    if s.max_sector_positions is not None and s.max_sector_positions < 1:
        raise ValueError("max_sector_positions는 1 이상이어야 합니다.")
