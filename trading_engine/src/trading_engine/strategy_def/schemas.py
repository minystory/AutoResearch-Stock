"""Strategy Definition — 선언형 전략 구성 스키마.

11_STRATEGY_DEFINITION.md §7~§20 및 ADR-040 근거.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

UniverseMode = Literal["fixed", "cci9_pullback", "cci_tuned", "quality_uptrend"]
StrategyKind = Literal[
    "baseline",
    "cci9_pullback",
    "cci_tuned",
    "breakout",
    "quality_uptrend_rebalance",
]
TimingMode = Literal["a2_cross", "a2_confirm", "hook_rebound", "multi_cci_sync"]
SizingMode = Literal["fixed_qty", "equal_slot", "atr_risk_budget"]
RegimeScalingMode = Literal["legacy_double_scale", "portfolio_cap_only"]
RebalanceWeightMode = Literal["equal", "atr_inv_vol"]
RankReference = Literal["stage1", "stage2"]


@dataclass
class UniverseDefinition:
    """유니버스 선정 및 실행 가능성(hygiene) 설정."""

    market: str = "KRX"
    mode: UniverseMode = "fixed"
    symbols: list[str] = field(default_factory=list)
    min_price: float | None = None
    max_price: float | None = None
    min_adtv20: float | None = None
    participation_cap: float = 0.005
    min_history_bars: int = 120
    exclude_etf: bool = True
    exclude_preferred: bool = True
    exclude_managed: bool = True
    cci_trend_period: int = 40
    cci_trend_min: float | None = -50.0
    cci_pullback_period: int = 9
    cci_oversold_level: float = -100.0
    oversold_lookback_bars: int = 3
    require_above_ma60: bool = False
    # v2.0 선택적 스크리닝/가드 조건 (기본값 비활성)
    require_ma20_slope: bool = False
    min_ma20_slope_pct: float = 0.0
    pullback_atr_min: float | None = None
    pullback_atr_max: float | None = None
    use_overheat_guard: bool = False
    max_atr_pct: float = 0.07
    max_rvol_med20: float = 3.5
    use_vol_guard: bool = False
    min_clv: float = 0.50
    min_rvol_med20: float = 1.0
    use_fundamental_guard: bool = False
    max_credit_ratio: float | None = 0.05
    # 순수 우상향·우량주 유니버스 필터 확장 (기본값 비활성, 0-diff 유지)
    require_above_ma120: bool = False
    min_signed_er_60: float | None = None
    min_high_252_ratio: float | None = None
    require_positive_net_income: bool = False
    max_debt_ratio: float | None = None
    max_fundamental_stale_days: int | None = None


@dataclass
class RankingRule:
    """단일 횡단면 랭킹 정렬 규칙."""

    feature: str
    ascending: bool = False


@dataclass(frozen=True)
class WeightedFactorRule:
    """가중 횡단면 RankPct 팩터 규칙."""

    feature: str
    weight: float
    higher_is_better: bool = True


@dataclass
class RankingDefinition:
    """후보 종목 횡단면 랭킹 정의."""

    rules: list[RankingRule] = field(default_factory=list)
    max_candidates: int | None = None
    # v2.0 4-팩터 횡단면 가중치: (w_rs60, w_flow5, w_buy_pressure, w_er60)
    factor_weights: tuple[float, float, float, float] | None = None
    # 범용 가중 팩터 목록 및 RankPct 정규화 기준 모수
    score_factors: list[WeightedFactorRule] = field(default_factory=list)
    rank_reference: RankReference = "stage1"


@dataclass
class StrategyParameters:
    """기존 Baseline 호환 파라미터 스키마."""

    entry_threshold: float = 0.60
    exit_threshold: float = 0.40
    stop_loss_pct: float = 0.02
    take_profit_pct: float = 0.05
    max_holding_days: int = 20


@dataclass
class CciTuningParameters:
    """CCI 다중 기간 튜닝 및 실전 확인/청산 파라미터."""

    timing_mode: TimingMode = "hook_rebound"
    cci_fast_period: int = 9
    cci_slow_period: int = 40
    cci_entry: float = -100.0
    cci_confirm: float = -50.0
    cci_entry_max: float | None = None
    require_fresh_confirm_cross: bool = False
    cci_slow_min: float = -50.0
    oversold_lookback_bars: int = 3
    volume_ratio_min: float = 1.0
    close_position_min: float = 0.4
    require_bullish_bar: bool = False
    require_above_ma60: bool = False
    atr_stop_mult: float = 2.0
    max_stop_loss_pct: float | None = None
    cci_exit: float = 100.0
    cci_trend_exit: float | None = -100.0
    use_ma20_exit: bool = False
    min_hold_before_trend_exit: int = 3
    min_hold_bars_for_tp: int = 0
    time_stop_bars: int = 20
    stop_lockout_bars: int = 5
    tp1_sell_ratio: float | None = None
    trail_atr_mult: float | None = None
    tp1_require_net_profit: bool = False
    tp1_cost_buffer_pct: float = 0.008
    trail_breakeven_floor: bool = False
    time_stop_only_before_tp1: bool = False
    defer_tp1_latch: bool = False


@dataclass
class SizingParameters:
    """실제 투자자 관점 포지션 사이징 및 집중·리스크 한도 설정."""

    mode: SizingMode = "atr_risk_budget"
    regime_scaling_mode: RegimeScalingMode = "legacy_double_scale"
    slot_count: int = 5
    fixed_qty: int = 1
    risk_per_trade_pct: float = 0.01
    min_stop_pct: float = 0.02
    cost_buffer_pct: float = 0.003
    max_position_pct: float = 0.20
    max_order_pct: float | None = None
    max_total_invested_pct: float = 0.95
    min_cash_pct: float = 0.05
    max_daily_new_positions: int = 2
    max_open_gap_pct: float | None = None
    max_daily_loss_pct: float | None = None
    gap_emergency_stop_pct: float | None = None
    max_participation_pct: float | None = None
    fail_closed_on_missing_adtv: bool = True
    dd_throttle_pct: float | None = None
    dd_throttle_scale: float = 0.5
    dd_halt_pct: float | None = None
    max_sector_pct: float | None = None
    max_sector_positions: int | None = None


@dataclass
class BreakoutDefinition:
    """가격 돌파(BreakoutCandidate) 선언형 설정."""

    lookback_bars: int = 20
    min_rvol_med20: float = 1.2
    min_close_position: float = 0.6
    require_bullish_bar: bool = True
    max_extension_atr: float | None = None


@dataclass
class RebalanceDefinition:
    """정기 리밸런싱(RebalanceConfig) 선언형 설정."""

    cadence_bars: int | None = 20
    no_trade_band: float = 0.05
    cost_buffer_pct: float = 0.003
    min_trade_value: float = 0.0
    allow_non_rebalance_exits: bool = True
    protect_profitable_uptrend: bool = False
    trim_protected_above_max_pct: bool = True
    max_position_pct: float | None = None
    weight_mode: RebalanceWeightMode = "equal"


@dataclass
class ExecutionDefinition:
    """체결·비용(ExecutionSimulator/CostModel/LiveExecutionBridge) 선언형 설정."""

    block_limit_down_sell: bool = False
    block_zero_volume: bool = False
    round_to_krx_tick: bool = False
    slippage_cap_pct: float = 0.005
    etf_symbols: list[str] = field(default_factory=list)


@dataclass
class TrendExitDefinition:
    """P0-10/P0-11 기계적 청산(손실 청산 vs 수익 청산 2분리, 진입 지표 비의존) 설정."""

    use_trend_exit: bool = False
    atr_stop_mult: float = 2.5
    min_stop_pct: float = 0.02
    max_stop_loss_pct: float | None = 0.15
    step_stop_trigger_atr: float | None = 1.2
    step_stop_target_atr: float = 1.0
    use_dist_day_stop: bool = True
    dist_day_body_max: float = -0.025
    dist_day_rvol_min: float = 2.0
    dist_day_clv_max: float = 0.25
    stale_time_stop_bars: int | None = 15
    stale_profit_hold_bars: int | None = 25
    stale_profit_min_pnl: float = 0.008
    stale_profit_floor: float = 0.003
    profit_activate_pct: float = 0.05
    profit_lock_pct: float = 0.020
    trail_atr_mult: float | None = None
    trail_use_current_atr: bool = True
    supertrend_atr_mult: float | None = 2.5
    exit_channel_bars: int | None = 10
    require_both_trend_breaks: bool = True
    tp1_sell_ratio: float | None = None
    tp1_trigger_pct: float | None = None
    defer_tp1_latch: bool = False


@dataclass
class StrategyDefinition:
    """통합 선언형 전략 정의."""

    strategy_id: str
    version: str = "1.0.0"
    strategy_kind: StrategyKind = "baseline"
    universe: UniverseDefinition = field(default_factory=UniverseDefinition)
    ranking: RankingDefinition = field(default_factory=RankingDefinition)
    parameters: StrategyParameters = field(default_factory=StrategyParameters)
    cci_tuning: CciTuningParameters = field(default_factory=CciTuningParameters)
    sizing: SizingParameters = field(default_factory=SizingParameters)
    breakout: BreakoutDefinition = field(default_factory=BreakoutDefinition)
    rebalance: RebalanceDefinition = field(default_factory=RebalanceDefinition)
    execution: ExecutionDefinition = field(default_factory=ExecutionDefinition)
    exit: TrendExitDefinition = field(default_factory=TrendExitDefinition)


@dataclass
class StrategyExperiment:
    """전략 실험 메타데이터."""

    experiment_id: str
    strategy_id: str
    base_version: str
    change_description: str
    hypothesis: str
    parameters: dict[str, Any] = field(default_factory=dict)
    data_period: str = ""
    result: dict[str, Any] = field(default_factory=dict)
