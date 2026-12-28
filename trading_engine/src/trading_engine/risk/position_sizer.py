"""SSOT 포지션 사이저 및 목표 비중 계산기 (Stage 5).

백테스트(`run_cci_tuned_study.py`, `rebalance.py`)와 실전(`V2StrategyAdapter`)이
단일 수량·비중 계산 경로를 공유하도록 보장한다.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal

from trading_engine.risk.risk_calculations import resolve_drawdown_scale
from trading_engine.strategy_def.schemas import RebalanceWeightMode, SizingParameters

_WEIGHT_QUANT = Decimal("0.000001")


@dataclass(frozen=True)
class SizingInput:
    """단일 종목 진입 수량 산출 입력."""

    equity: Decimal
    cash: Decimal
    price: Decimal
    sizing: SizingParameters
    cci_atr_stop_mult: float
    participation_cap: float
    atr_pct: float | None = None
    adtv_20: float | None = None
    exposure_scale: float = 1.0
    current_total_exposure: Decimal = Decimal("0")
    fixed_qty: Decimal | None = None


def _compute_target_budget(inp: SizingInput) -> Decimal:
    s = inp.sizing
    if s.mode == "equal_slot":
        return inp.equity / Decimal(max(1, s.slot_count))
    if s.mode == "fixed_qty":
        qty_fixed = inp.fixed_qty if inp.fixed_qty is not None else Decimal(max(0, s.fixed_qty))
        unit_px = inp.price * (Decimal("1") + Decimal(str(s.cost_buffer_pct)))
        return qty_fixed * unit_px

    atr_eff = (
        float(inp.atr_pct)
        if inp.atr_pct is not None and math.isfinite(inp.atr_pct) and inp.atr_pct > 0
        else s.min_stop_pct
    )
    stop_dist = max(inp.cci_atr_stop_mult * atr_eff, s.min_stop_pct)
    return inp.equity * Decimal(str(s.risk_per_trade_pct / stop_dist))


def _resolve_participation_budget(
    inp: SizingInput,
    max_pos_budget: Decimal,
    *,
    strict_zero_block: bool,
) -> Decimal | None:
    """유동성 참여 한도 예산을 계산한다. 차단 시 None을 반환한다."""
    adtv = inp.adtv_20
    has_finite = adtv is not None and math.isfinite(adtv)
    if has_finite and adtv is not None and adtv > 0:
        return Decimal(str(adtv * inp.participation_cap))
    if strict_zero_block:
        if has_finite and adtv is not None and adtv <= 0:
            return None
        if inp.sizing.fail_closed_on_missing_adtv:
            return None
    return max_pos_budget


def compute_entry_quantity(inp: SizingInput) -> Decimal:
    """SSOT 진입 주문 수량(정수 주식)을 산출한다."""
    if inp.price <= 0 or inp.equity <= 0 or inp.exposure_scale <= 0:
        return Decimal("0")

    s = inp.sizing
    scale = Decimal(str(min(1.0, max(0.0, inp.exposure_scale))))
    max_pos_budget = inp.equity * Decimal(str(s.max_position_pct))
    target_budget = _compute_target_budget(inp)
    unit_px = inp.price * (Decimal("1") + Decimal(str(s.cost_buffer_pct)))
    if unit_px <= 0:
        return Decimal("0")

    if s.regime_scaling_mode == "legacy_double_scale":
        max_cash_budget = max(Decimal("0"), inp.cash - inp.equity * Decimal(str(s.min_cash_pct)))
        part_cap = _resolve_participation_budget(inp, max_pos_budget, strict_zero_block=False)
        assert part_cap is not None
        budget = min(target_budget, max_pos_budget, part_cap, max_cash_budget) * scale
    else:
        part_cap = _resolve_participation_budget(inp, max_pos_budget, strict_zero_block=True)
        if part_cap is None:
            return Decimal("0")
        regime_cap_remaining = max(Decimal("0"), inp.equity * scale - inp.current_total_exposure)
        budget = min(target_budget, max_pos_budget, part_cap, regime_cap_remaining)

    qty = (budget / unit_px).to_integral_value(rounding=ROUND_FLOOR)
    if s.mode == "fixed_qty":
        qty_fixed = inp.fixed_qty if inp.fixed_qty is not None else Decimal(max(0, s.fixed_qty))
        qty = min(qty, qty_fixed)
    return max(Decimal("0"), qty)


def _build_atr_inv_vol_weights(
    ranked_symbols: Sequence[str],
    *,
    gross_cap: Decimal,
    pos_cap: Decimal | None,
    atr_map: Mapping[str, float | None] | None,
    min_stop_pct: float,
) -> dict[str, Decimal]:
    inv_vols: dict[str, Decimal] = {}
    stop_floor = max(1e-6, min_stop_pct)
    for sym in ranked_symbols:
        raw_atr = atr_map.get(sym) if atr_map is not None else None
        atr_eff = (
            float(raw_atr)
            if raw_atr is not None and math.isfinite(raw_atr) and raw_atr > 0
            else stop_floor
        )
        inv_vols[sym] = Decimal("1") / Decimal(str(max(atr_eff, stop_floor)))
    total_inv = sum(inv_vols.values(), Decimal("0"))
    if total_inv <= Decimal("0"):
        return {}
    out: dict[str, Decimal] = {}
    for sym in ranked_symbols:
        w = gross_cap * (inv_vols[sym] / total_inv)
        if pos_cap is not None:
            w = min(w, pos_cap)
        w = w.quantize(_WEIGHT_QUANT, rounding=ROUND_FLOOR)
        if w > Decimal("0"):
            out[sym] = w
    return out


def build_target_weights(  # noqa: PLR0913
    ranked_symbols: Sequence[str],
    *,
    weight_mode: RebalanceWeightMode = "equal",
    atr_map: Mapping[str, float | None] | None = None,
    min_stop_pct: float = 0.02,
    max_gross_exposure: float = 1.0,
    allow_new_entry: bool = True,
    max_position_pct: float | None = None,
    min_cash_pct: float = 0.0,
    drawdown: Decimal = Decimal("0"),
    dd_throttle_pct: float | None = None,
    dd_throttle_scale: float = 0.5,
    dd_halt_pct: float | None = None,
) -> dict[str, Decimal]:
    """랭킹 후보에 대해 레짐·현금·낙폭·종목 상한을 반영한 목표 비중을 산출한다."""
    if not allow_new_entry or not ranked_symbols:
        return {}

    dd_scale = resolve_drawdown_scale(
        drawdown,
        dd_throttle_pct=Decimal(str(dd_throttle_pct)) if dd_throttle_pct is not None else None,
        dd_throttle_scale=Decimal(str(dd_throttle_scale)),
        dd_halt_pct=Decimal(str(dd_halt_pct)) if dd_halt_pct is not None else None,
    )
    exp = Decimal(str(min(1.0, max(0.0, max_gross_exposure))))
    cash_floor = Decimal(str(min(1.0, max(0.0, min_cash_pct))))
    gross_cap = max(Decimal("0"), min(exp, Decimal("1") - cash_floor)) * dd_scale
    if gross_cap <= Decimal("0"):
        return {}

    pos_cap = (
        Decimal(str(max(0.0, max_position_pct))) * dd_scale
        if max_position_pct is not None
        else None
    )

    if weight_mode == "atr_inv_vol":
        return _build_atr_inv_vol_weights(
            ranked_symbols,
            gross_cap=gross_cap,
            pos_cap=pos_cap,
            atr_map=atr_map,
            min_stop_pct=min_stop_pct,
        )

    per_slot = gross_cap / Decimal(len(ranked_symbols))
    if pos_cap is not None:
        per_slot = min(per_slot, pos_cap)
    per_slot = per_slot.quantize(_WEIGHT_QUANT, rounding=ROUND_FLOOR)
    return dict.fromkeys(ranked_symbols, per_slot) if per_slot > Decimal("0") else {}
