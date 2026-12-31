"""선언형 전략 정의 JSON 로더 및 fail-closed 검증기 (ADR-040)."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from trading_engine.strategy_def.loader_parsing import (
    _BREAKOUT_KEYS,
    _CCI_TUNING_KEYS,
    _EXECUTION_KEYS,
    _EXIT_KEYS,
    _FACTOR_WEIGHTS_LEN,
    _RANKING_KEYS,
    _REBALANCE_KEYS,
    _RULE_KEYS,
    _SCORE_FACTOR_KEYS,
    _UNIVERSE_KEYS,
    _VALID_RANK_REFERENCES,
    _VALID_RANKING_FEATURES,
    _VALID_REBALANCE_WEIGHT_MODES,
    _VALID_TIMING_MODES,
    _VALID_UNIVERSE_MODES,
    _finite_float,
    _opt_float,
    _parse_breakout,
    _parse_cci_tuning,
    _parse_execution,
    _parse_exit,
    _parse_factor_weights,
    _parse_ranking,
    _parse_rebalance,
    _parse_score_factors,
    _parse_universe,
    _reject_unknown_keys,
    _require_bool,
    _require_int,
    _require_mapping,
)
from trading_engine.strategy_def.loader_validation import (
    _HIGH_252_WARMUP_BARS,
    _MA120_WARMUP_BARS,
    _MAX_REBALANCE_COST_BUFFER,
    _MAX_RISK_PER_TRADE,
    _MAX_TP1_COST_BUFFER,
    _MIN_HISTORY_BARS,
    _VALID_CCI_PERIODS,
    _VALID_EXIT_CHANNELS,
    LEGACY_FROZEN_STRATEGY_IDS,
    _validate_breakout_and_rebalance,
    _validate_cci_tuning,
    _validate_execution,
    _validate_exit,
    _validate_exit_profit,
    _validate_sizing,
    _validate_sizing_guards,
    _validate_tp1_and_trail,
    _validate_universe,
    _validate_universe_v2_guards,
    validate_live_execution_guards,
    validate_strategy_definition,
)
from trading_engine.strategy_def.schemas import (
    BreakoutDefinition,
    CciTuningParameters,
    ExecutionDefinition,
    RankingDefinition,
    RankingRule,
    RebalanceDefinition,
    SizingParameters,
    StrategyDefinition,
    StrategyParameters,
    TrendExitDefinition,
    UniverseDefinition,
    WeightedFactorRule,
)

if TYPE_CHECKING:
    from trading_engine.risk.risk_models import RiskConfig

__all__ = [
    "LEGACY_FROZEN_STRATEGY_IDS",
    "_BREAKOUT_KEYS",
    "_CCI_TUNING_KEYS",
    "_EXECUTION_KEYS",
    "_EXIT_KEYS",
    "_FACTOR_WEIGHTS_LEN",
    "_HIGH_252_WARMUP_BARS",
    "_MA120_WARMUP_BARS",
    "_MAX_REBALANCE_COST_BUFFER",
    "_MAX_RISK_PER_TRADE",
    "_MAX_TP1_COST_BUFFER",
    "_MIN_HISTORY_BARS",
    "_RANKING_KEYS",
    "_REBALANCE_KEYS",
    "_RULE_KEYS",
    "_SCORE_FACTOR_KEYS",
    "_UNIVERSE_KEYS",
    "_VALID_CCI_PERIODS",
    "_VALID_EXIT_CHANNELS",
    "_VALID_RANKING_FEATURES",
    "_VALID_RANK_REFERENCES",
    "_VALID_REBALANCE_WEIGHT_MODES",
    "_VALID_TIMING_MODES",
    "_VALID_UNIVERSE_MODES",
    "BreakoutDefinition",
    "CciTuningParameters",
    "ExecutionDefinition",
    "RankingDefinition",
    "RankingRule",
    "RebalanceDefinition",
    "SizingParameters",
    "StrategyDefinition",
    "StrategyParameters",
    "TrendExitDefinition",
    "UniverseDefinition",
    "WeightedFactorRule",
    "_finite_float",
    "_opt_float",
    "_parse_breakout",
    "_parse_cci_tuning",
    "_parse_execution",
    "_parse_exit",
    "_parse_factor_weights",
    "_parse_ranking",
    "_parse_rebalance",
    "_parse_score_factors",
    "_parse_universe",
    "_reject_unknown_keys",
    "_require_bool",
    "_require_int",
    "_require_mapping",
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
    "build_risk_config_from_definition",
    "is_stop_lockout_reason",
    "load_strategy_definition",
    "math",
    "resolve_effective_atr_stop_mult",
    "strategy_definition_fingerprint",
    "strategy_definition_from_dict",
    "strategy_definition_to_dict",
    "validate_live_execution_guards",
    "validate_strategy_definition",
]

_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.]+)?$")

_VALID_STRATEGY_KINDS = frozenset(
    {"baseline", "cci9_pullback", "cci_tuned", "breakout", "quality_uptrend_rebalance"}
)

_VALID_SIZING_MODES = frozenset({"fixed_qty", "equal_slot", "atr_risk_budget"})

_VALID_REGIME_SCALING_MODES = frozenset({"legacy_double_scale", "portfolio_cap_only"})

_TOP_KEYS = frozenset(
    {
        "strategy_id",
        "version",
        "strategy_kind",
        "universe",
        "ranking",
        "parameters",
        "cci_tuning",
        "sizing",
        "breakout",
        "rebalance",
        "execution",
        "exit",
    }
)

_PARAMS_KEYS = frozenset(
    {
        "entry_threshold",
        "exit_threshold",
        "stop_loss_pct",
        "take_profit_pct",
        "max_holding_days",
    }
)

_SIZING_KEYS = frozenset(
    {
        "mode",
        "regime_scaling_mode",
        "slot_count",
        "fixed_qty",
        "risk_per_trade_pct",
        "min_stop_pct",
        "cost_buffer_pct",
        "max_position_pct",
        "max_order_pct",
        "max_total_invested_pct",
        "min_cash_pct",
        "max_daily_new_positions",
        "max_open_gap_pct",
        "max_daily_loss_pct",
        "gap_emergency_stop_pct",
        "max_participation_pct",
        "fail_closed_on_missing_adtv",
        "dd_throttle_pct",
        "dd_throttle_scale",
        "dd_halt_pct",
        "max_sector_pct",
        "max_sector_positions",
    }
)


def strategy_definition_from_dict(payload: Mapping[str, Any]) -> StrategyDefinition:
    """딕셔너리에서 StrategyDefinition을 파싱하고 fail-closed 검증을 수행한다."""
    _reject_unknown_keys("root", payload, _TOP_KEYS)

    strategy_id = payload.get("strategy_id")
    if not isinstance(strategy_id, str) or not strategy_id.strip():
        raise ValueError("strategy_id는 비어 있지 않은 문자열이어야 합니다.")

    version = payload.get("version", "1.0.0")
    if not isinstance(version, str) or not _SEMVER_RE.match(version):
        raise ValueError(f"version은 semver 형식이어야 합니다: {version!r}")

    strategy_kind = payload.get("strategy_kind", "baseline")
    if strategy_kind not in _VALID_STRATEGY_KINDS:
        raise ValueError(f"지원하지 않는 strategy_kind입니다: {strategy_kind!r}")

    params_raw = _require_mapping("parameters", payload.get("parameters", {}))
    _reject_unknown_keys("parameters", params_raw, _PARAMS_KEYS)
    parameters = StrategyParameters(
        entry_threshold=_finite_float(
            "parameters.entry_threshold", params_raw.get("entry_threshold", 0.60)
        ),
        exit_threshold=_finite_float(
            "parameters.exit_threshold", params_raw.get("exit_threshold", 0.40)
        ),
        stop_loss_pct=_finite_float(
            "parameters.stop_loss_pct", params_raw.get("stop_loss_pct", 0.02)
        ),
        take_profit_pct=_finite_float(
            "parameters.take_profit_pct", params_raw.get("take_profit_pct", 0.05)
        ),
        max_holding_days=_require_int(
            "parameters.max_holding_days", params_raw.get("max_holding_days", 20)
        ),
    )

    sizing_raw = _require_mapping("sizing", payload.get("sizing", {}))
    _reject_unknown_keys("sizing", sizing_raw, _SIZING_KEYS)
    sizing_mode = sizing_raw.get("mode", "atr_risk_budget")
    if sizing_mode not in _VALID_SIZING_MODES:
        raise ValueError(f"지원하지 않는 sizing.mode입니다: {sizing_mode!r}")
    scaling_mode = sizing_raw.get("regime_scaling_mode", "legacy_double_scale")
    if scaling_mode not in _VALID_REGIME_SCALING_MODES:
        raise ValueError(f"지원하지 않는 sizing.regime_scaling_mode입니다: {scaling_mode!r}")
    max_sec_pos_raw = sizing_raw.get("max_sector_positions")
    max_sec_pos = (
        None
        if max_sec_pos_raw is None
        else _require_int("sizing.max_sector_positions", max_sec_pos_raw)
    )
    sizing = SizingParameters(
        mode=sizing_mode,
        regime_scaling_mode=scaling_mode,
        slot_count=_require_int("sizing.slot_count", sizing_raw.get("slot_count", 5)),
        fixed_qty=_require_int("sizing.fixed_qty", sizing_raw.get("fixed_qty", 1)),
        risk_per_trade_pct=_finite_float(
            "sizing.risk_per_trade_pct", sizing_raw.get("risk_per_trade_pct", 0.01)
        ),
        min_stop_pct=_finite_float("sizing.min_stop_pct", sizing_raw.get("min_stop_pct", 0.02)),
        cost_buffer_pct=_finite_float(
            "sizing.cost_buffer_pct", sizing_raw.get("cost_buffer_pct", 0.003)
        ),
        max_position_pct=_finite_float(
            "sizing.max_position_pct", sizing_raw.get("max_position_pct", 0.20)
        ),
        max_order_pct=_opt_float("sizing.max_order_pct", sizing_raw.get("max_order_pct")),
        max_total_invested_pct=_finite_float(
            "sizing.max_total_invested_pct", sizing_raw.get("max_total_invested_pct", 0.95)
        ),
        min_cash_pct=_finite_float("sizing.min_cash_pct", sizing_raw.get("min_cash_pct", 0.05)),
        max_daily_new_positions=_require_int(
            "sizing.max_daily_new_positions", sizing_raw.get("max_daily_new_positions", 2)
        ),
        max_open_gap_pct=_opt_float("sizing.max_open_gap_pct", sizing_raw.get("max_open_gap_pct")),
        max_daily_loss_pct=_opt_float(
            "sizing.max_daily_loss_pct", sizing_raw.get("max_daily_loss_pct")
        ),
        gap_emergency_stop_pct=_opt_float(
            "sizing.gap_emergency_stop_pct", sizing_raw.get("gap_emergency_stop_pct")
        ),
        max_participation_pct=_opt_float(
            "sizing.max_participation_pct", sizing_raw.get("max_participation_pct")
        ),
        fail_closed_on_missing_adtv=_require_bool(
            "sizing.fail_closed_on_missing_adtv",
            sizing_raw.get("fail_closed_on_missing_adtv", True),
        ),
        dd_throttle_pct=_opt_float("sizing.dd_throttle_pct", sizing_raw.get("dd_throttle_pct")),
        dd_throttle_scale=_finite_float(
            "sizing.dd_throttle_scale", sizing_raw.get("dd_throttle_scale", 0.5)
        ),
        dd_halt_pct=_opt_float("sizing.dd_halt_pct", sizing_raw.get("dd_halt_pct")),
        max_sector_pct=_opt_float("sizing.max_sector_pct", sizing_raw.get("max_sector_pct")),
        max_sector_positions=max_sec_pos,
    )

    defn = StrategyDefinition(
        strategy_id=strategy_id.strip(),
        version=version,
        strategy_kind=strategy_kind,
        universe=_parse_universe(payload),
        ranking=_parse_ranking(payload),
        parameters=parameters,
        cci_tuning=_parse_cci_tuning(payload),
        sizing=sizing,
        breakout=_parse_breakout(payload),
        rebalance=_parse_rebalance(payload),
        execution=_parse_execution(payload),
        exit=_parse_exit(payload),
    )
    validate_strategy_definition(defn)
    return defn


def build_risk_config_from_definition(defn: StrategyDefinition) -> RiskConfig:
    """선언형 StrategyDefinition에서 SSOT RiskConfig를 생성한다."""
    from trading_engine.risk.risk_models import RiskConfig  # noqa: PLC0415

    s = defn.sizing
    return RiskConfig(
        max_position_pct=Decimal(str(s.max_position_pct)),
        max_order_pct=Decimal(
            str(s.max_order_pct if s.max_order_pct is not None else s.max_position_pct)
        ),
        max_total_invested_pct=Decimal(str(s.max_total_invested_pct)),
        min_cash_pct=Decimal(str(s.min_cash_pct)),
        max_positions=s.slot_count,
        max_daily_loss_pct=Decimal(
            str(s.max_daily_loss_pct if s.max_daily_loss_pct is not None else 0.03)
        ),
        max_participation_pct=(
            Decimal(str(s.max_participation_pct))
            if s.max_participation_pct is not None
            else None
        ),
        fail_closed_on_missing_adtv=s.fail_closed_on_missing_adtv,
        dd_throttle_pct=(
            Decimal(str(s.dd_throttle_pct)) if s.dd_throttle_pct is not None else None
        ),
        dd_throttle_scale=Decimal(str(s.dd_throttle_scale)),
        dd_halt_pct=Decimal(str(s.dd_halt_pct)) if s.dd_halt_pct is not None else None,
        max_sector_pct=Decimal(str(s.max_sector_pct)) if s.max_sector_pct is not None else None,
        max_sector_positions=s.max_sector_positions,
    )


_LOCKOUT_EXIT_KEYWORDS = (
    "atr_stop",
    "hard_stop",
    "dist_day_stop",
    "stale_loss_time_stop",
    "trend_break",
    "crisis_liquidation",
    "gap_emergency_stop",
)


def resolve_effective_atr_stop_mult(defn: StrategyDefinition) -> float:
    """활성 청산 정책(기계적 2분리 vs 레거시)과 일치하는 ATR 손절 배수를 반환한다."""
    if (
        defn.strategy_kind in ("breakout", "quality_uptrend_rebalance")
        or defn.exit.use_trend_exit
    ):
        return defn.exit.atr_stop_mult
    return defn.cci_tuning.atr_stop_mult


def is_stop_lockout_reason(reason: str) -> bool:
    """재진입 락아웃 대상 손절·위기 청산 사유 여부를 판정한다."""
    return any(kw in reason for kw in _LOCKOUT_EXIT_KEYWORDS)


def load_strategy_definition(path: Path) -> StrategyDefinition:
    """JSON 파일에서 StrategyDefinition을 읽어 검증 후 반환한다."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ValueError(f"전략 정의 최상위 JSON은 객체여야 합니다: {path}")
    return strategy_definition_from_dict(raw)


def strategy_definition_to_dict(defn: StrategyDefinition) -> dict[str, Any]:
    """StrategyDefinition을 정규화된 딕셔너리로 직렬화한다."""
    return asdict(defn)


def strategy_definition_fingerprint(defn: StrategyDefinition) -> str:
    """정렬된 JSON의 SHA-256 16진수 해시를 반환한다."""
    encoded = json.dumps(
        strategy_definition_to_dict(defn),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
