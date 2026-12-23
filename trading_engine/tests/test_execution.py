"""Execution Simulator 테스트.

03_EXECUTION_SIMULATOR.md §30 근거 (10개 테스트).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest

from trading_engine.common import ExecutionStatus, Side
from trading_engine.execution.cost_model import (
    KRX_RESEARCH_FEE_RATE,
    KRX_RESEARCH_SLIPPAGE_RATE,
    KRX_SELL_TAX_BY_YEAR,
    CostModel,
    build_research_cost_model,
    calculate_fee,
    calculate_slippage_price,
    calculate_tax,
)
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.execution_simulator import ExecutionSimulator

NOW = datetime(2024, 1, 15, 9, 0)


def _bar(open_price: int = 70000) -> ExecutionBar:
    return ExecutionBar(
        symbol="005930",
        timestamp=NOW,
        open=Decimal(str(open_price)),
        high=Decimal("71000"),
        low=Decimal("69000"),
        close=Decimal("70500"),
        volume=Decimal("100000"),
    )


# ---------------------------------------------------------------------------
# §30 Test 1: Market Buy — 체결가 = 시가 × (1 + slippage)
# ---------------------------------------------------------------------------


def test_market_buy_price() -> None:
    sim = ExecutionSimulator()
    order = OrderIntent(
        order_id="o1", symbol="005930", side=Side.BUY, quantity=Decimal("10")
    )
    bar = _bar(70000)

    status, fill, _ = sim.execute(order, bar)
    assert status == ExecutionStatus.FILLED
    assert fill is not None
    # 70000 × 1.0005 = 70035
    assert fill.price == Decimal("70035.000")


# ---------------------------------------------------------------------------
# §30 Test 2: Market Sell — 체결가 = 시가 × (1 - slippage)
# ---------------------------------------------------------------------------


def test_market_sell_price() -> None:
    sim = ExecutionSimulator()
    order = OrderIntent(
        order_id="o1", symbol="005930", side=Side.SELL, quantity=Decimal("10")
    )
    bar = _bar(70000)

    status, fill, _ = sim.execute(order, bar)
    assert status == ExecutionStatus.FILLED
    # 70000 × 0.9995 = 69965
    assert fill is not None
    assert fill.price == Decimal("69965.000")


# ---------------------------------------------------------------------------
# §30 Test 3: Buy Fee
# ---------------------------------------------------------------------------


def test_buy_fee() -> None:
    fee = calculate_fee(Decimal("1000000"), Decimal("0.00015"))
    assert fee == Decimal("150")


# ---------------------------------------------------------------------------
# §30 Test 4: Sell Tax
# ---------------------------------------------------------------------------


def test_sell_tax() -> None:
    tax = calculate_tax(Decimal("1000000"), Decimal("0.0018"), is_sell=True)
    assert tax == Decimal("1800")


def test_buy_tax_zero() -> None:
    tax = calculate_tax(Decimal("1000000"), Decimal("0.0018"), is_sell=False)
    assert tax == Decimal("0")


# ---------------------------------------------------------------------------
# §30 Test 5: Buy Total Cost = gross_value + fee
# ---------------------------------------------------------------------------


def test_buy_total_cost() -> None:
    sim = ExecutionSimulator()
    order = OrderIntent(
        order_id="o1", symbol="005930", side=Side.BUY, quantity=Decimal("100")
    )
    bar = _bar(10000)  # price=10005, gross=1,000,500

    _, fill, _ = sim.execute(order, bar)
    assert fill is not None
    # gross=1,000,500, fee=1,000,500×0.00015≈150.075
    total = fill.gross_value + fill.fee
    assert total == Decimal("1000650.075")


# ---------------------------------------------------------------------------
# §30 Test 6: Sell Net Proceeds = gross - fee - tax
# ---------------------------------------------------------------------------


def test_sell_net_proceeds() -> None:
    sim = ExecutionSimulator()
    order = OrderIntent(
        order_id="o1", symbol="005930", side=Side.SELL, quantity=Decimal("100")
    )
    bar = _bar(10000)

    _, fill, _ = sim.execute(order, bar)
    assert fill is not None
    net = fill.gross_value - fill.fee - fill.tax
    # price=9995, gross=999,500
    # fee=999500×0.00015=149.925, tax=999500×0.0018=1799.1
    # net=999500-149.925-1799.1=997550.975
    assert net == Decimal("997550.975")


# ---------------------------------------------------------------------------
# §30 Test 7: Invalid Quantity → REJECTED
# ---------------------------------------------------------------------------


def test_reject_zero_quantity() -> None:
    sim = ExecutionSimulator()
    order = OrderIntent(
        order_id="o1", symbol="005930", side=Side.BUY, quantity=Decimal("0")
    )
    bar = _bar()

    status, fill, reason = sim.execute(order, bar)
    assert status == ExecutionStatus.REJECTED
    assert fill is None
    assert "수량" in (reason or "")


# ---------------------------------------------------------------------------
# §30 Test 8: Duplicate Order → REJECTED
# ---------------------------------------------------------------------------


def test_reject_duplicate_order() -> None:
    sim = ExecutionSimulator()
    order = OrderIntent(
        order_id="o1", symbol="005930", side=Side.BUY, quantity=Decimal("10")
    )
    bar = _bar()

    status1, _, _ = sim.execute(order, bar)
    assert status1 == ExecutionStatus.FILLED

    status2, _, reason = sim.execute(order, bar)
    assert status2 == ExecutionStatus.REJECTED
    assert "중복" in (reason or "")


# ---------------------------------------------------------------------------
# §30 Test 9: 결정론 — 같은 입력 → 같은 출력
# ---------------------------------------------------------------------------


def test_deterministic_execution() -> None:
    order = OrderIntent(
        order_id="o1", symbol="005930", side=Side.BUY, quantity=Decimal("10")
    )
    bar = _bar(70000)

    sim1 = ExecutionSimulator()
    sim2 = ExecutionSimulator()

    _, fill1, _ = sim1.execute(order, bar)
    _, fill2, _ = sim2.execute(order, bar)

    assert fill1 is not None
    assert fill2 is not None
    assert fill1.price == fill2.price
    assert fill1.gross_value == fill2.gross_value
    assert fill1.fee == fill2.fee


# ---------------------------------------------------------------------------
# CostModel 기본값
# ---------------------------------------------------------------------------


def test_cost_model_defaults() -> None:
    cm = CostModel()
    assert cm.fee_rate == Decimal("0.00015")
    assert cm.tax_rate == Decimal("0.0018")
    assert cm.slippage_rate == Decimal("0.0005")


def test_build_research_cost_model_defaults_and_mult() -> None:
    cm1 = build_research_cost_model()
    assert cm1.fee_rate == KRX_RESEARCH_FEE_RATE == Decimal("0.00015")
    assert cm1.slippage_rate == KRX_RESEARCH_SLIPPAGE_RATE == Decimal("0.002")
    assert cm1.sell_tax_by_year == KRX_SELL_TAX_BY_YEAR

    cm2 = build_research_cost_model(Decimal("2"))
    assert cm2.fee_rate == Decimal("0.00030")
    assert cm2.slippage_rate == Decimal("0.004")
    assert cm2.resolve_tax_rate(2023) == Decimal("0.0040")


@pytest.mark.parametrize("bad_mult", [Decimal("0"), Decimal("-1")])
def test_build_research_cost_model_rejects_non_positive_mult(bad_mult: Decimal) -> None:
    with pytest.raises(ValueError, match="cost_mult"):
        build_research_cost_model(bad_mult)


# ---------------------------------------------------------------------------
# 슬리피지 순수 함수
# ---------------------------------------------------------------------------


def test_slippage_buy() -> None:
    price = calculate_slippage_price(
        Decimal("70000"), side_is_buy=True, slippage_rate=Decimal("0.0005")
    )
    assert price == Decimal("70035")


def test_slippage_sell() -> None:
    price = calculate_slippage_price(
        Decimal("70000"), side_is_buy=False, slippage_rate=Decimal("0.0005")
    )
    assert price == Decimal("69965")
