"""
Tests for src.broker.base — Broker adapter types and protocol.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from src.broker.base import (
    Balance,
    BrokerAdapter,
    Order,
    OrderResult,
    OrderSide,
    OrderStatusKind,
    Position,
)


class TestOrderSide:
    """Tests for OrderSide enum."""

    def test_buy_and_sell(self) -> None:
        assert OrderSide.BUY.value == "BUY"
        assert OrderSide.SELL.value == "SELL"


class TestOrderStatusKind:
    """Tests for OrderStatusKind enum."""

    def test_all_statuses_exist(self) -> None:
        kinds = list(OrderStatusKind)
        assert OrderStatusKind.PENDING in kinds
        assert OrderStatusKind.FILLED in kinds
        assert OrderStatusKind.CANCELLED in kinds
        assert OrderStatusKind.REJECTED in kinds


class TestBalance:
    """Tests for Balance dataclass."""

    def test_balance_fields(self) -> None:
        b = Balance(total_krw=10_000_000, available_krw=5_000_000, total_value_krw=12_000_000)
        assert b.total_krw == 10_000_000
        assert b.available_krw == 5_000_000
        assert b.total_value_krw == 12_000_000
        assert isinstance(b.timestamp, datetime)

    def test_balance_is_frozen(self) -> None:
        b = Balance(total_krw=100, available_krw=50, total_value_krw=100)
        with pytest.raises(Exception):
            b.total_krw = 200  # type: ignore[misc]


class TestPosition:
    """Tests for Position dataclass."""

    def test_position_defaults(self) -> None:
        p = Position(code="005930", name="Samsung", quantity=10, avg_price=50000)
        assert p.code == "005930"
        assert p.current_price is None
        assert p.profit_krw == 0
        assert p.profit_pct == 0.0

    def test_position_is_frozen(self) -> None:
        p = Position(code="005930", name="S", quantity=1, avg_price=100)
        with pytest.raises(Exception):
            p.quantity = 2  # type: ignore[misc]


class TestOrderResult:
    """Tests for OrderResult dataclass."""

    def test_order_result_fields(self) -> None:
        r = OrderResult(
            order_id="ord-001", code="005930", side=OrderSide.BUY,
            quantity=10, price=50000, status=OrderStatusKind.FILLED,
        )
        assert r.order_id == "ord-001"
        assert r.status == OrderStatusKind.FILLED
        assert r.side == OrderSide.BUY

    def test_market_order_price_none(self) -> None:
        r = OrderResult(
            order_id="ord-002", code="005930", side=OrderSide.BUY,
            quantity=10, price=None, status=OrderStatusKind.PENDING,
        )
        assert r.price is None


class TestOrder:
    """Tests for Order dataclass."""

    def test_order_fields(self) -> None:
        o = Order(
            order_id="ord-001", code="005930", side=OrderSide.SELL,
            quantity=10, price=50000, filled_quantity=5,
            status=OrderStatusKind.PARTIAL,
        )
        assert o.filled_quantity == 5
        assert o.status == OrderStatusKind.PARTIAL


class TestBrokerAdapterProtocol:
    """Verify that a minimal implementation satisfies the protocol."""

    def test_dummy_impl_satisfies_protocol(self) -> None:
        """A class implementing all BrokerAdapter methods type-checks correctly."""

        class DummyBroker:
            @property
            def is_paper(self) -> bool:
                return True

            async def get_balance(self) -> Balance:
                return Balance(0, 0, 0)

            async def get_positions(self) -> list[Position]:
                return []

            async def place_buy_order(self, code: str, qty: int, price: int | None = None) -> OrderResult:
                return OrderResult("", code, OrderSide.BUY, qty, price, OrderStatusKind.FILLED)

            async def place_sell_order(self, code: str, qty: int, price: int | None = None) -> OrderResult:
                return OrderResult("", code, OrderSide.SELL, qty, price, OrderStatusKind.FILLED)

            async def cancel_order(self, order_id: str) -> bool:
                return True

            async def get_order_status(self, order_id: str) -> OrderStatusKind:
                return OrderStatusKind.FILLED

            async def get_today_orders(self) -> list[Order]:
                return []

        broker = DummyBroker()
        assert broker.is_paper is True
