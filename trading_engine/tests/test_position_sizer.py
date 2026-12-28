"""SSOT 포지션 사이저 및 변동성 역가중 비중 산출 단위 테스트."""

from __future__ import annotations

import math
from decimal import Decimal

import pytest

from trading_engine.risk.position_sizer import (
    SizingInput,
    build_target_weights,
    compute_entry_quantity,
)
from trading_engine.strategy_def.loader import (
    build_risk_config_from_definition,
    strategy_definition_from_dict,
)
from trading_engine.strategy_def.schemas import SizingParameters


def test_legacy_double_scale_preserves_existing_formula() -> None:
    """legacy_double_scale 모드는 기존 min(...) * scale 및 min_cash_pct 수식을 보존한다."""
    sizing = SizingParameters(
        mode="atr_risk_budget",
        regime_scaling_mode="legacy_double_scale",
        risk_per_trade_pct=0.01,
        min_stop_pct=0.02,
        max_position_pct=0.20,
        min_cash_pct=0.05,
        fail_closed_on_missing_adtv=False,
    )
    qty = compute_entry_quantity(
        SizingInput(
            equity=Decimal("10000000"),
            cash=Decimal("10000000"),
            price=Decimal("10000"),
            sizing=sizing,
            cci_atr_stop_mult=2.0,
            participation_cap=0.005,
            atr_pct=0.05,  # stop_dist = 0.10 -> target_budget = 1,000,000
            adtv_20=1_000_000_000.0,
            exposure_scale=0.5,
        )
    )
    # 1,000,000 * 0.5 = 500,000 -> floor(500,000 / 10,030) = 49
    assert qty == Decimal("49")


def test_portfolio_cap_only_eliminates_double_scaling_and_cash_duplication() -> None:
    """portfolio_cap_only 모드는 개별 예산·현금 캡에 scale을 이중 곱셈하지 않는다."""
    sizing = SizingParameters(
        mode="atr_risk_budget",
        regime_scaling_mode="portfolio_cap_only",
        risk_per_trade_pct=0.01,
        min_stop_pct=0.02,
        max_position_pct=0.20,
        min_cash_pct=0.05,
    )
    # cash가 min_cash 아래더라도 min_cash_pct 검사는 RiskManager 단일 책임으로 위임하고
    # PositionSizer는 잔여 레짐 총노출(equity*0.5 - current_exposure = 3,000,000)을 상한으로 적용
    qty = compute_entry_quantity(
        SizingInput(
            equity=Decimal("10000000"),
            cash=Decimal("2000000"),
            price=Decimal("10000"),
            sizing=sizing,
            cci_atr_stop_mult=2.0,
            participation_cap=0.005,
            atr_pct=0.05,  # target_budget = 1,000,000 (scale 미곱셈!)
            adtv_20=1_000_000_000.0,
            exposure_scale=0.5,
            current_total_exposure=Decimal("2000000"),
        )
    )
    # target_budget = 1,000,000, regime_cap_remaining = 3,000,000 -> floor(1,000,000 / 10,030) = 99
    assert qty == Decimal("99")


def test_equal_slot_and_fixed_qty_modes() -> None:
    """equal_slot과 fixed_qty 모드가 SSOT 사이저에서 정확히 분기한다."""
    eq_sizing = SizingParameters(
        mode="equal_slot",
        slot_count=4,
        max_position_pct=0.30,
        regime_scaling_mode="portfolio_cap_only",
    )
    eq_qty = compute_entry_quantity(
        SizingInput(
            equity=Decimal("10000000"),
            cash=Decimal("10000000"),
            price=Decimal("10000"),
            sizing=eq_sizing,
            cci_atr_stop_mult=2.0,
            participation_cap=0.005,
            atr_pct=0.03,
            adtv_20=1_000_000_000.0,
            exposure_scale=1.0,
        )
    )
    # slot당 2,500,000 -> floor(2,500,000 / 10,030) = 249
    assert eq_qty == Decimal("249")

    fx_sizing = SizingParameters(
        mode="fixed_qty",
        fixed_qty=15,
        max_position_pct=0.50,
        regime_scaling_mode="portfolio_cap_only",
    )
    fx_qty = compute_entry_quantity(
        SizingInput(
            equity=Decimal("10000000"),
            cash=Decimal("10000000"),
            price=Decimal("10000"),
            sizing=fx_sizing,
            cci_atr_stop_mult=2.0,
            participation_cap=0.005,
            atr_pct=0.03,
            adtv_20=1_000_000_000.0,
            exposure_scale=1.0,
        )
    )
    assert fx_qty == Decimal("15")


def test_participation_cap_fail_closed_on_missing_or_zero_adtv() -> None:
    """옵션 B: adtv_20 결측 시 fail_closed=True면 0주, <=0 거래정지는 항상 0주를 반환한다."""
    strict_sizing = SizingParameters(
        mode="equal_slot",
        slot_count=5,
        regime_scaling_mode="portfolio_cap_only",
        fail_closed_on_missing_adtv=True,
    )
    for bad_adtv in (None, math.nan, 0.0, -100.0):
        qty = compute_entry_quantity(
            SizingInput(
                equity=Decimal("10000000"),
                cash=Decimal("10000000"),
                price=Decimal("10000"),
                sizing=strict_sizing,
                cci_atr_stop_mult=2.0,
                participation_cap=0.005,
                atr_pct=0.02,
                adtv_20=bad_adtv,
            )
        )
        assert qty == Decimal("0")

    fallback_sizing = SizingParameters(
        mode="equal_slot",
        slot_count=5,
        regime_scaling_mode="portfolio_cap_only",
        fail_closed_on_missing_adtv=False,
    )
    # 결측(None)만 폴백 허용, 0 이하(거래정지)는 항상 0주 차단
    assert compute_entry_quantity(
        SizingInput(
            equity=Decimal("10000000"),
            cash=Decimal("10000000"),
            price=Decimal("10000"),
            sizing=fallback_sizing,
            cci_atr_stop_mult=2.0,
            participation_cap=0.005,
            atr_pct=0.02,
            adtv_20=None,
        )
    ) == Decimal("199")
    assert compute_entry_quantity(
        SizingInput(
            equity=Decimal("10000000"),
            cash=Decimal("10000000"),
            price=Decimal("10000"),
            sizing=fallback_sizing,
            cci_atr_stop_mult=2.0,
            participation_cap=0.005,
            atr_pct=0.02,
            adtv_20=0.0,
        )
    ) == Decimal("0")


def test_build_target_weights_atr_inv_vol_and_loader_roundtrip() -> None:
    """atr_inv_vol 가중은 저변동 종목에 더 큰 비중을 주고 max_position_pct 및 합계<=1을 지킨다."""
    weights = build_target_weights(
        ["LOW_VOL", "HIGH_VOL"],
        weight_mode="atr_inv_vol",
        atr_map={"LOW_VOL": 0.02, "HIGH_VOL": 0.06},
        min_stop_pct=0.02,
        max_gross_exposure=1.0,
        min_cash_pct=0.10,
        max_position_pct=0.60,
    )
    # gross_cap = 0.90, inv_vol = (50, 16.6667) -> 3:1 비율 -> (0.675 -> cap 0.60, 0.225)
    assert weights["LOW_VOL"] == Decimal("0.600000")
    assert weights["HIGH_VOL"] == Decimal("0.225000")
    assert sum(weights.values(), Decimal("0")) <= Decimal("0.90")

    defn = strategy_definition_from_dict(
        {
            "strategy_id": "sizing_risk_v2_test",
            "version": "1.0.0",
            "strategy_kind": "quality_uptrend_rebalance",
            "sizing": {
                "mode": "atr_risk_budget",
                "regime_scaling_mode": "portfolio_cap_only",
                "cost_buffer_pct": 0.004,
                "max_order_pct": 0.15,
                "max_daily_loss_pct": 0.025,
                "gap_emergency_stop_pct": 0.08,
                "max_participation_pct": 0.005,
                "fail_closed_on_missing_adtv": True,
                "dd_throttle_pct": 0.08,
                "dd_throttle_scale": 0.5,
                "dd_halt_pct": 0.15,
                "max_sector_pct": 0.35,
                "max_sector_positions": 2,
            },
            "rebalance": {"weight_mode": "atr_inv_vol"},
        }
    )
    rc = build_risk_config_from_definition(defn)
    assert rc.max_order_pct == Decimal("0.15")
    assert rc.max_daily_loss_pct == Decimal("0.025")
    assert rc.max_participation_pct == Decimal("0.005")
    assert rc.fail_closed_on_missing_adtv is True
    assert rc.dd_throttle_pct == Decimal("0.08")
    assert rc.dd_throttle_scale == Decimal("0.5")
    assert rc.dd_halt_pct == Decimal("0.15")
    assert rc.max_sector_pct == Decimal("0.35")
    assert rc.max_sector_positions == 2

    with pytest.raises(ValueError, match="dd_throttle_pct"):
        strategy_definition_from_dict(
            {
                "strategy_id": "bad_dd",
                "sizing": {"dd_throttle_pct": 0.20, "dd_halt_pct": 0.10},
            }
        )
