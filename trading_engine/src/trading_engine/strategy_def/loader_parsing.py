"""전략 정의 페이로드 파싱 헬퍼 (loader facade에서 재노출)."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from trading_engine.strategy_def.schemas import (
    BreakoutDefinition,
    CciTuningParameters,
    ExecutionDefinition,
    RankingDefinition,
    RankingRule,
    RebalanceDefinition,
    TrendExitDefinition,
    UniverseDefinition,
    WeightedFactorRule,
)

__all__ = [
    "_BREAKOUT_KEYS",
    "_CCI_TUNING_KEYS",
    "_EXECUTION_KEYS",
    "_EXIT_KEYS",
    "_FACTOR_WEIGHTS_LEN",
    "_RANKING_KEYS",
    "_REBALANCE_KEYS",
    "_RULE_KEYS",
    "_SCORE_FACTOR_KEYS",
    "_UNIVERSE_KEYS",
    "_VALID_RANKING_FEATURES",
    "_VALID_RANK_REFERENCES",
    "_VALID_REBALANCE_WEIGHT_MODES",
    "_VALID_TIMING_MODES",
    "_VALID_UNIVERSE_MODES",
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
]

_FACTOR_WEIGHTS_LEN = 4


_VALID_UNIVERSE_MODES = frozenset({"fixed", "cci9_pullback", "cci_tuned", "quality_uptrend"})


_VALID_TIMING_MODES = frozenset({"a2_cross", "a2_confirm", "hook_rebound", "multi_cci_sync"})


_VALID_REBALANCE_WEIGHT_MODES = frozenset({"equal", "atr_inv_vol"})


_VALID_RANK_REFERENCES = frozenset({"stage1", "stage2"})


_VALID_RANKING_FEATURES = frozenset(
    {
        "cci_spread",
        "cci_momentum",
        "cci_fast",
        "cci_fast_prev",
        "cci_slow",
        "cci_9",
        "cci_9_prev",
        "volume_ratio_20",
        "atr_pct",
        "return_60d",
        "pullback_depth_atr",
        "rvol_med_20",
        "log_vol_z_20",
        "buy_pressure",
        "er_60",
        "signed_er_60",
        "ma120",
        "close_ma120",
        "high_252_ratio",
        "flow_score_5",
        "operating_income_ttm",
        "net_income_ttm",
        "equity",
        "debt_ratio",
        "roa_op",
        "d_roa_op",
        "roe",
        "symbol",
    }
)


_UNIVERSE_KEYS = frozenset(
    {
        "market",
        "mode",
        "symbols",
        "min_price",
        "max_price",
        "min_adtv20",
        "participation_cap",
        "min_history_bars",
        "exclude_etf",
        "exclude_preferred",
        "exclude_managed",
        "cci_trend_period",
        "cci_trend_min",
        "cci_pullback_period",
        "cci_oversold_level",
        "oversold_lookback_bars",
        "require_above_ma60",
        "require_ma20_slope",
        "min_ma20_slope_pct",
        "pullback_atr_min",
        "pullback_atr_max",
        "use_overheat_guard",
        "max_atr_pct",
        "max_rvol_med20",
        "use_vol_guard",
        "min_clv",
        "min_rvol_med20",
        "use_fundamental_guard",
        "max_credit_ratio",
        "require_above_ma120",
        "min_signed_er_60",
        "min_high_252_ratio",
        "require_positive_net_income",
        "max_debt_ratio",
        "max_fundamental_stale_days",
    }
)


_RANKING_KEYS = frozenset(
    {"rules", "max_candidates", "factor_weights", "score_factors", "rank_reference"}
)


_RULE_KEYS = frozenset({"feature", "ascending"})


_SCORE_FACTOR_KEYS = frozenset({"feature", "weight", "higher_is_better"})


_CCI_TUNING_KEYS = frozenset(
    {
        "timing_mode",
        "cci_fast_period",
        "cci_slow_period",
        "cci_entry",
        "cci_confirm",
        "cci_entry_max",
        "require_fresh_confirm_cross",
        "cci_slow_min",
        "oversold_lookback_bars",
        "volume_ratio_min",
        "close_position_min",
        "require_bullish_bar",
        "require_above_ma60",
        "atr_stop_mult",
        "max_stop_loss_pct",
        "cci_exit",
        "cci_trend_exit",
        "use_ma20_exit",
        "min_hold_before_trend_exit",
        "min_hold_bars_for_tp",
        "time_stop_bars",
        "stop_lockout_bars",
        "tp1_sell_ratio",
        "trail_atr_mult",
        "tp1_require_net_profit",
        "tp1_cost_buffer_pct",
        "trail_breakeven_floor",
        "time_stop_only_before_tp1",
        "defer_tp1_latch",
    }
)


_BREAKOUT_KEYS = frozenset(
    {
        "lookback_bars",
        "min_rvol_med20",
        "min_close_position",
        "require_bullish_bar",
        "max_extension_atr",
    }
)


_REBALANCE_KEYS = frozenset(
    {
        "cadence_bars",
        "no_trade_band",
        "cost_buffer_pct",
        "min_trade_value",
        "allow_non_rebalance_exits",
        "protect_profitable_uptrend",
        "trim_protected_above_max_pct",
        "max_position_pct",
        "weight_mode",
    }
)


_EXECUTION_KEYS = frozenset(
    {
        "block_limit_down_sell",
        "block_zero_volume",
        "round_to_krx_tick",
        "slippage_cap_pct",
        "etf_symbols",
    }
)


_EXIT_KEYS = frozenset(
    {
        "use_trend_exit",
        "atr_stop_mult",
        "min_stop_pct",
        "max_stop_loss_pct",
        "step_stop_trigger_atr",
        "step_stop_target_atr",
        "use_dist_day_stop",
        "dist_day_body_max",
        "dist_day_rvol_min",
        "dist_day_clv_max",
        "stale_time_stop_bars",
        "stale_profit_hold_bars",
        "stale_profit_min_pnl",
        "stale_profit_floor",
        "profit_activate_pct",
        "profit_lock_pct",
        "trail_atr_mult",
        "trail_use_current_atr",
        "supertrend_atr_mult",
        "exit_channel_bars",
        "require_both_trend_breaks",
        "tp1_sell_ratio",
        "tp1_trigger_pct",
        "defer_tp1_latch",
    }
)


def _reject_unknown_keys(
    section: str, payload: Mapping[str, Any], allowed: frozenset[str]
) -> None:
    unknown = sorted(set(payload.keys()) - allowed)
    if unknown:
        raise ValueError(f"{section}에 허용되지 않은 키가 있습니다: {unknown}")


def _require_mapping(section: str, raw: Any) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError(f"{section}는 JSON 객체여야 합니다.")
    return raw


def _finite_float(name: str, val: Any) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{name}는 숫자여야 합니다: {val!r}")
    out = float(val)
    if not math.isfinite(out):
        raise ValueError(f"{name}는 유한 숫자여야 합니다: {val!r}")
    return out


def _opt_float(name: str, val: Any) -> float | None:
    if val is None:
        return None
    return _finite_float(name, val)


def _require_int(name: str, val: Any) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{name}는 정수여야 합니다: {val!r}")
    return val


def _require_bool(name: str, val: Any) -> bool:
    if not isinstance(val, bool):
        raise ValueError(f"{name}는 bool이어야 합니다: {val!r}")
    return val


def _parse_universe(payload: Mapping[str, Any]) -> UniverseDefinition:
    uni_raw = _require_mapping("universe", payload.get("universe", {}))
    _reject_unknown_keys("universe", uni_raw, _UNIVERSE_KEYS)
    uni_mode = uni_raw.get("mode", "fixed")
    if uni_mode not in _VALID_UNIVERSE_MODES:
        raise ValueError(f"지원하지 않는 universe.mode입니다: {uni_mode!r}")

    symbols_raw = uni_raw.get("symbols", [])
    if not isinstance(symbols_raw, list) or not all(isinstance(s, str) for s in symbols_raw):
        raise ValueError("universe.symbols는 문자열 리스트여야 합니다.")

    min_ma20_slope_pct = _finite_float(
        "universe.min_ma20_slope_pct", uni_raw.get("min_ma20_slope_pct", 0.0)
    )
    if min_ma20_slope_pct < 0.0:
        raise ValueError("universe.min_ma20_slope_pct는 0 이상이어야 합니다.")
    return UniverseDefinition(
        market=str(uni_raw.get("market", "KRX")),
        mode=uni_mode,
        symbols=list(symbols_raw),
        min_price=_opt_float("universe.min_price", uni_raw.get("min_price")),
        max_price=_opt_float("universe.max_price", uni_raw.get("max_price")),
        min_adtv20=_opt_float("universe.min_adtv20", uni_raw.get("min_adtv20")),
        participation_cap=_finite_float(
            "universe.participation_cap", uni_raw.get("participation_cap", 0.005)
        ),
        min_history_bars=_require_int(
            "universe.min_history_bars", uni_raw.get("min_history_bars", 120)
        ),
        exclude_etf=_require_bool("universe.exclude_etf", uni_raw.get("exclude_etf", True)),
        exclude_preferred=_require_bool(
            "universe.exclude_preferred", uni_raw.get("exclude_preferred", True)
        ),
        exclude_managed=_require_bool(
            "universe.exclude_managed", uni_raw.get("exclude_managed", True)
        ),
        cci_trend_period=_require_int(
            "universe.cci_trend_period", uni_raw.get("cci_trend_period", 40)
        ),
        cci_trend_min=_opt_float("universe.cci_trend_min", uni_raw.get("cci_trend_min", -50.0)),
        cci_pullback_period=_require_int(
            "universe.cci_pullback_period", uni_raw.get("cci_pullback_period", 9)
        ),
        cci_oversold_level=_finite_float(
            "universe.cci_oversold_level", uni_raw.get("cci_oversold_level", -100.0)
        ),
        oversold_lookback_bars=_require_int(
            "universe.oversold_lookback_bars", uni_raw.get("oversold_lookback_bars", 3)
        ),
        require_above_ma60=_require_bool(
            "universe.require_above_ma60", uni_raw.get("require_above_ma60", False)
        ),
        require_ma20_slope=_require_bool(
            "universe.require_ma20_slope", uni_raw.get("require_ma20_slope", False)
        ),
        min_ma20_slope_pct=min_ma20_slope_pct,
        pullback_atr_min=_opt_float("universe.pullback_atr_min", uni_raw.get("pullback_atr_min")),
        pullback_atr_max=_opt_float("universe.pullback_atr_max", uni_raw.get("pullback_atr_max")),
        use_overheat_guard=_require_bool(
            "universe.use_overheat_guard", uni_raw.get("use_overheat_guard", False)
        ),
        max_atr_pct=_finite_float("universe.max_atr_pct", uni_raw.get("max_atr_pct", 0.07)),
        max_rvol_med20=_finite_float(
            "universe.max_rvol_med20", uni_raw.get("max_rvol_med20", 3.5)
        ),
        use_vol_guard=_require_bool(
            "universe.use_vol_guard", uni_raw.get("use_vol_guard", False)
        ),
        min_clv=_finite_float("universe.min_clv", uni_raw.get("min_clv", 0.50)),
        min_rvol_med20=_finite_float(
            "universe.min_rvol_med20", uni_raw.get("min_rvol_med20", 1.0)
        ),
        use_fundamental_guard=_require_bool(
            "universe.use_fundamental_guard", uni_raw.get("use_fundamental_guard", False)
        ),
        max_credit_ratio=_opt_float(
            "universe.max_credit_ratio", uni_raw.get("max_credit_ratio", 0.05)
        ),
        require_above_ma120=_require_bool(
            "universe.require_above_ma120", uni_raw.get("require_above_ma120", False)
        ),
        min_signed_er_60=_opt_float(
            "universe.min_signed_er_60", uni_raw.get("min_signed_er_60")
        ),
        min_high_252_ratio=_opt_float(
            "universe.min_high_252_ratio", uni_raw.get("min_high_252_ratio")
        ),
        require_positive_net_income=_require_bool(
            "universe.require_positive_net_income",
            uni_raw.get("require_positive_net_income", False),
        ),
        max_debt_ratio=_opt_float("universe.max_debt_ratio", uni_raw.get("max_debt_ratio")),
        max_fundamental_stale_days=(
            None
            if uni_raw.get("max_fundamental_stale_days") is None
            else _require_int(
                "universe.max_fundamental_stale_days",
                uni_raw.get("max_fundamental_stale_days"),
            )
        ),
    )


def _parse_score_factors(rank_raw: Mapping[str, Any]) -> list[WeightedFactorRule]:
    score_factors_raw = rank_raw.get("score_factors", [])
    if not isinstance(score_factors_raw, list):
        raise ValueError("ranking.score_factors는 리스트여야 합니다.")
    score_factors: list[WeightedFactorRule] = []
    for idx, item in enumerate(score_factors_raw):
        fm = _require_mapping(f"ranking.score_factors[{idx}]", item)
        _reject_unknown_keys(f"ranking.score_factors[{idx}]", fm, _SCORE_FACTOR_KEYS)
        feat = fm.get("feature")
        if feat not in _VALID_RANKING_FEATURES or feat == "symbol":
            raise ValueError(f"허용되지 않은 score_factors 피처입니다: {feat!r}")
        weight = _finite_float(f"ranking.score_factors[{idx}].weight", fm.get("weight"))
        if weight < 0.0:
            raise ValueError("ranking.score_factors weight는 0 이상이어야 합니다.")
        higher = _require_bool(
            f"ranking.score_factors[{idx}].higher_is_better",
            fm.get("higher_is_better", True),
        )
        score_factors.append(
            WeightedFactorRule(feature=str(feat), weight=weight, higher_is_better=higher)
        )
    if score_factors and sum(f.weight for f in score_factors) <= 0.0:
        raise ValueError("ranking.score_factors 중 최소 1개 이상 weight > 0이어야 합니다.")
    return score_factors


def _parse_factor_weights(
    rank_raw: Mapping[str, Any],
) -> tuple[float, float, float, float] | None:
    factor_weights_raw = rank_raw.get("factor_weights")
    if factor_weights_raw is None:
        return None
    if (
        not isinstance(factor_weights_raw, (list, tuple))
        or len(factor_weights_raw) != _FACTOR_WEIGHTS_LEN
    ):
        raise ValueError("ranking.factor_weights는 길이 4의 숫자 시퀀스여야 합니다.")
    parsed_w = [
        _finite_float(f"ranking.factor_weights[{i}]", val)
        for i, val in enumerate(factor_weights_raw)
    ]
    if any(w < 0.0 for w in parsed_w):
        raise ValueError("ranking.factor_weights 각 원소는 0 이상이어야 합니다.")
    if sum(parsed_w) <= 0.0:
        raise ValueError("ranking.factor_weights 중 최소 1개 이상은 양수여야 합니다.")
    return (parsed_w[0], parsed_w[1], parsed_w[2], parsed_w[3])


def _parse_ranking(payload: Mapping[str, Any]) -> RankingDefinition:
    rank_raw = _require_mapping("ranking", payload.get("ranking", {}))
    _reject_unknown_keys("ranking", rank_raw, _RANKING_KEYS)
    rules_raw = rank_raw.get("rules", [])
    if not isinstance(rules_raw, list):
        raise ValueError("ranking.rules는 리스트여야 합니다.")
    rules: list[RankingRule] = []
    for idx, rule_item in enumerate(rules_raw):
        rm = _require_mapping(f"ranking.rules[{idx}]", rule_item)
        _reject_unknown_keys(f"ranking.rules[{idx}]", rm, _RULE_KEYS)
        feat = rm.get("feature")
        if feat not in _VALID_RANKING_FEATURES:
            raise ValueError(f"허용되지 않은 랭킹 피처입니다: {feat!r}")
        rules.append(
            RankingRule(
                feature=feat,
                ascending=_require_bool(
                    f"ranking.rules[{idx}].ascending", rm.get("ascending", False)
                ),
            )
        )
    max_cand = rank_raw.get("max_candidates")
    if max_cand is not None:
        max_cand = _require_int("ranking.max_candidates", max_cand)
    rank_reference = rank_raw.get("rank_reference", "stage1")
    if rank_reference not in _VALID_RANK_REFERENCES:
        raise ValueError(f"지원하지 않는 ranking.rank_reference입니다: {rank_reference!r}")
    return RankingDefinition(
        rules=rules,
        max_candidates=max_cand,
        factor_weights=_parse_factor_weights(rank_raw),
        score_factors=_parse_score_factors(rank_raw),
        rank_reference=rank_reference,
    )


def _parse_cci_tuning(payload: Mapping[str, Any]) -> CciTuningParameters:
    cci_raw = _require_mapping("cci_tuning", payload.get("cci_tuning", {}))
    _reject_unknown_keys("cci_tuning", cci_raw, _CCI_TUNING_KEYS)
    timing_mode = cci_raw.get("timing_mode", "hook_rebound")
    if timing_mode not in _VALID_TIMING_MODES:
        raise ValueError(f"지원하지 않는 cci_tuning.timing_mode입니다: {timing_mode!r}")
    return CciTuningParameters(
        timing_mode=timing_mode,
        cci_fast_period=_require_int(
            "cci_tuning.cci_fast_period", cci_raw.get("cci_fast_period", 9)
        ),
        cci_slow_period=_require_int(
            "cci_tuning.cci_slow_period", cci_raw.get("cci_slow_period", 40)
        ),
        cci_entry=_finite_float("cci_tuning.cci_entry", cci_raw.get("cci_entry", -100.0)),
        cci_confirm=_finite_float("cci_tuning.cci_confirm", cci_raw.get("cci_confirm", -50.0)),
        cci_entry_max=_opt_float("cci_tuning.cci_entry_max", cci_raw.get("cci_entry_max")),
        require_fresh_confirm_cross=_require_bool(
            "cci_tuning.require_fresh_confirm_cross",
            cci_raw.get("require_fresh_confirm_cross", False),
        ),
        cci_slow_min=_finite_float("cci_tuning.cci_slow_min", cci_raw.get("cci_slow_min", -50.0)),
        oversold_lookback_bars=_require_int(
            "cci_tuning.oversold_lookback_bars", cci_raw.get("oversold_lookback_bars", 3)
        ),
        volume_ratio_min=_finite_float(
            "cci_tuning.volume_ratio_min", cci_raw.get("volume_ratio_min", 1.0)
        ),
        close_position_min=_finite_float(
            "cci_tuning.close_position_min", cci_raw.get("close_position_min", 0.4)
        ),
        require_bullish_bar=_require_bool(
            "cci_tuning.require_bullish_bar", cci_raw.get("require_bullish_bar", False)
        ),
        require_above_ma60=_require_bool(
            "cci_tuning.require_above_ma60", cci_raw.get("require_above_ma60", False)
        ),
        atr_stop_mult=_finite_float(
            "cci_tuning.atr_stop_mult", cci_raw.get("atr_stop_mult", 2.0)
        ),
        max_stop_loss_pct=_opt_float(
            "cci_tuning.max_stop_loss_pct", cci_raw.get("max_stop_loss_pct")
        ),
        cci_exit=_finite_float("cci_tuning.cci_exit", cci_raw.get("cci_exit", 100.0)),
        cci_trend_exit=_opt_float(
            "cci_tuning.cci_trend_exit", cci_raw.get("cci_trend_exit", -100.0)
        ),
        use_ma20_exit=_require_bool(
            "cci_tuning.use_ma20_exit", cci_raw.get("use_ma20_exit", False)
        ),
        min_hold_before_trend_exit=_require_int(
            "cci_tuning.min_hold_before_trend_exit",
            cci_raw.get("min_hold_before_trend_exit", 3),
        ),
        min_hold_bars_for_tp=_require_int(
            "cci_tuning.min_hold_bars_for_tp",
            cci_raw.get("min_hold_bars_for_tp", 0),
        ),
        time_stop_bars=_require_int("cci_tuning.time_stop_bars", cci_raw.get("time_stop_bars", 20)),
        stop_lockout_bars=_require_int(
            "cci_tuning.stop_lockout_bars", cci_raw.get("stop_lockout_bars", 5)
        ),
        tp1_sell_ratio=_opt_float("cci_tuning.tp1_sell_ratio", cci_raw.get("tp1_sell_ratio")),
        trail_atr_mult=_opt_float("cci_tuning.trail_atr_mult", cci_raw.get("trail_atr_mult")),
        tp1_require_net_profit=_require_bool(
            "cci_tuning.tp1_require_net_profit",
            cci_raw.get("tp1_require_net_profit", False),
        ),
        tp1_cost_buffer_pct=_finite_float(
            "cci_tuning.tp1_cost_buffer_pct",
            cci_raw.get("tp1_cost_buffer_pct", 0.008),
        ),
        trail_breakeven_floor=_require_bool(
            "cci_tuning.trail_breakeven_floor",
            cci_raw.get("trail_breakeven_floor", False),
        ),
        time_stop_only_before_tp1=_require_bool(
            "cci_tuning.time_stop_only_before_tp1",
            cci_raw.get("time_stop_only_before_tp1", False),
        ),
        defer_tp1_latch=_require_bool(
            "cci_tuning.defer_tp1_latch",
            cci_raw.get("defer_tp1_latch", False),
        ),
    )


def _parse_breakout(payload: Mapping[str, Any]) -> BreakoutDefinition:
    raw = _require_mapping("breakout", payload.get("breakout", {}))
    _reject_unknown_keys("breakout", raw, _BREAKOUT_KEYS)
    return BreakoutDefinition(
        lookback_bars=_require_int("breakout.lookback_bars", raw.get("lookback_bars", 20)),
        min_rvol_med20=_finite_float("breakout.min_rvol_med20", raw.get("min_rvol_med20", 1.2)),
        min_close_position=_finite_float(
            "breakout.min_close_position", raw.get("min_close_position", 0.6)
        ),
        require_bullish_bar=_require_bool(
            "breakout.require_bullish_bar", raw.get("require_bullish_bar", True)
        ),
        max_extension_atr=_opt_float("breakout.max_extension_atr", raw.get("max_extension_atr")),
    )


def _parse_rebalance(payload: Mapping[str, Any]) -> RebalanceDefinition:
    raw = _require_mapping("rebalance", payload.get("rebalance", {}))
    _reject_unknown_keys("rebalance", raw, _REBALANCE_KEYS)
    cad_raw = raw.get("cadence_bars", 20)
    cadence = None if cad_raw is None else _require_int("rebalance.cadence_bars", cad_raw)
    weight_mode = raw.get("weight_mode", "equal")
    if weight_mode not in _VALID_REBALANCE_WEIGHT_MODES:
        raise ValueError(f"지원하지 않는 rebalance.weight_mode입니다: {weight_mode!r}")
    return RebalanceDefinition(
        cadence_bars=cadence,
        no_trade_band=_finite_float("rebalance.no_trade_band", raw.get("no_trade_band", 0.05)),
        cost_buffer_pct=_finite_float(
            "rebalance.cost_buffer_pct", raw.get("cost_buffer_pct", 0.003)
        ),
        min_trade_value=_finite_float(
            "rebalance.min_trade_value", raw.get("min_trade_value", 0.0)
        ),
        allow_non_rebalance_exits=_require_bool(
            "rebalance.allow_non_rebalance_exits",
            raw.get("allow_non_rebalance_exits", True),
        ),
        protect_profitable_uptrend=_require_bool(
            "rebalance.protect_profitable_uptrend",
            raw.get("protect_profitable_uptrend", False),
        ),
        trim_protected_above_max_pct=_require_bool(
            "rebalance.trim_protected_above_max_pct",
            raw.get("trim_protected_above_max_pct", True),
        ),
        max_position_pct=_opt_float("rebalance.max_position_pct", raw.get("max_position_pct")),
        weight_mode=weight_mode,
    )


def _parse_execution(payload: Mapping[str, Any]) -> ExecutionDefinition:
    raw = _require_mapping("execution", payload.get("execution", {}))
    _reject_unknown_keys("execution", raw, _EXECUTION_KEYS)
    etf_raw = raw.get("etf_symbols", [])
    if not isinstance(etf_raw, list) or not all(isinstance(s, str) and s.strip() for s in etf_raw):
        raise ValueError("execution.etf_symbols는 비어 있지 않은 문자열 리스트여야 합니다.")
    return ExecutionDefinition(
        block_limit_down_sell=_require_bool(
            "execution.block_limit_down_sell",
            raw.get("block_limit_down_sell", False),
        ),
        block_zero_volume=_require_bool(
            "execution.block_zero_volume",
            raw.get("block_zero_volume", False),
        ),
        round_to_krx_tick=_require_bool(
            "execution.round_to_krx_tick",
            raw.get("round_to_krx_tick", False),
        ),
        slippage_cap_pct=_finite_float(
            "execution.slippage_cap_pct",
            raw.get("slippage_cap_pct", 0.005),
        ),
        etf_symbols=[s.strip() for s in etf_raw],
    )


def _parse_exit(payload: Mapping[str, Any]) -> TrendExitDefinition:
    has_exit_section = "exit" in payload
    raw = _require_mapping("exit", payload.get("exit", {}))
    _reject_unknown_keys("exit", raw, _EXIT_KEYS)
    stale_raw = raw.get("stale_time_stop_bars", 15)
    stale = None if stale_raw is None else _require_int("exit.stale_time_stop_bars", stale_raw)
    prof_hold_raw = raw.get("stale_profit_hold_bars", 25)
    prof_hold = (
        None
        if prof_hold_raw is None
        else _require_int("exit.stale_profit_hold_bars", prof_hold_raw)
    )
    ch_raw = raw.get("exit_channel_bars", 10)
    ch = None if ch_raw is None else _require_int("exit.exit_channel_bars", ch_raw)
    return TrendExitDefinition(
        use_trend_exit=_require_bool(
            "exit.use_trend_exit", raw.get("use_trend_exit", has_exit_section)
        ),
        atr_stop_mult=_finite_float("exit.atr_stop_mult", raw.get("atr_stop_mult", 2.5)),
        min_stop_pct=_finite_float("exit.min_stop_pct", raw.get("min_stop_pct", 0.02)),
        max_stop_loss_pct=_opt_float("exit.max_stop_loss_pct", raw.get("max_stop_loss_pct", 0.15)),
        step_stop_trigger_atr=_opt_float(
            "exit.step_stop_trigger_atr", raw.get("step_stop_trigger_atr", 1.2)
        ),
        step_stop_target_atr=_finite_float(
            "exit.step_stop_target_atr", raw.get("step_stop_target_atr", 1.0)
        ),
        use_dist_day_stop=_require_bool(
            "exit.use_dist_day_stop", raw.get("use_dist_day_stop", True)
        ),
        dist_day_body_max=_finite_float(
            "exit.dist_day_body_max", raw.get("dist_day_body_max", -0.025)
        ),
        dist_day_rvol_min=_finite_float(
            "exit.dist_day_rvol_min", raw.get("dist_day_rvol_min", 2.0)
        ),
        dist_day_clv_max=_finite_float(
            "exit.dist_day_clv_max", raw.get("dist_day_clv_max", 0.25)
        ),
        stale_time_stop_bars=stale,
        stale_profit_hold_bars=prof_hold,
        stale_profit_min_pnl=_finite_float(
            "exit.stale_profit_min_pnl", raw.get("stale_profit_min_pnl", 0.008)
        ),
        stale_profit_floor=_finite_float(
            "exit.stale_profit_floor", raw.get("stale_profit_floor", 0.003)
        ),
        profit_activate_pct=_finite_float(
            "exit.profit_activate_pct", raw.get("profit_activate_pct", 0.05)
        ),
        profit_lock_pct=_finite_float(
            "exit.profit_lock_pct", raw.get("profit_lock_pct", 0.020)
        ),
        trail_atr_mult=_opt_float("exit.trail_atr_mult", raw.get("trail_atr_mult")),
        trail_use_current_atr=_require_bool(
            "exit.trail_use_current_atr", raw.get("trail_use_current_atr", True)
        ),
        supertrend_atr_mult=_opt_float(
            "exit.supertrend_atr_mult", raw.get("supertrend_atr_mult", 2.5)
        ),
        exit_channel_bars=ch,
        require_both_trend_breaks=_require_bool(
            "exit.require_both_trend_breaks",
            raw.get("require_both_trend_breaks", True),
        ),
        tp1_sell_ratio=_opt_float("exit.tp1_sell_ratio", raw.get("tp1_sell_ratio")),
        tp1_trigger_pct=_opt_float("exit.tp1_trigger_pct", raw.get("tp1_trigger_pct")),
        defer_tp1_latch=_require_bool(
            "exit.defer_tp1_latch", raw.get("defer_tp1_latch", False)
        ),
    )
