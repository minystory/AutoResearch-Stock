"""
Tests for src.broker.paper — PaperBroker in-memory broker.
"""
from __future__ import annotations

import pytest

from src.broker.base import OrderSide, OrderStatusKind
from src.broker.paper import PaperBroker


@pytest.fixture
def broker() -> PaperBroker:
    return PaperBroker(initial_capital=10_000_000)


class TestIsPaper:
    """Verify is_paper flag."""

    def test_is_paper_true(self, broker: PaperBroker) -> None:
        assert broker.is_paper is True


class TestGetBalance:
    """Test balance tracking."""

    @pytest.mark.asyncio
    async def test_initial_balance(self, broker: PaperBroker) -> None:
        b = await broker.get_balance()
        assert b.total_krw == 10_000_000
        assert b.available_krw == 10_000_000


class TestOrderFlow:
    """Test order placement and position tracking."""

    @pytest.mark.asyncio
    async def test_buy_creates_position(self, broker: PaperBroker) -> None:
        r = await broker.place_buy_order("005930", 10, 50000)
        assert r.status == OrderStatusKind.FILLED
        positions = await broker.get_positions()
        assert len(positions) == 1
        assert positions[0].code == "005930"
        assert positions[0].quantity == 10

    @pytest.mark.asyncio
    async def test_sell_reduces_position(self, broker: PaperBroker) -> None:
        await broker.place_buy_order("005930", 10, 50000)
        r = await broker.place_sell_order("005930", 10)
        assert r.status == OrderStatusKind.FILLED
        positions = await broker.get_positions()
        assert len(positions) == 0

    @pytest.mark.asyncio
    async def test_sell_partial_position(self, broker: PaperBroker) -> None:
        await broker.place_buy_order("005930", 10, 50000)
        await broker.place_sell_order("005930", 5)
        positions = await broker.get_positions()
        assert len(positions) == 1
        assert positions[0].quantity == 5

    @pytest.mark.asyncio
    async def test_sell_insufficient_rejected(self, broker: PaperBroker) -> None:
        r = await broker.place_sell_order("005930", 10, 50000)
        assert r.status == OrderStatusKind.REJECTED

    @pytest.mark.asyncio
    async def test_buy_insufficient_cash_rejected(self, broker: PaperBroker) -> None:
        r = await broker.place_buy_order("005930", 10_000, 50000)
        assert r.status == OrderStatusKind.REJECTED

    @pytest.mark.asyncio
    async def test_multiple_buys_average_price(self, broker: PaperBroker) -> None:
        await broker.place_buy_order("005930", 10, 50000)
        await broker.place_buy_order("005930", 10, 60000)
        positions = await broker.get_positions()
        assert len(positions) == 1
        assert positions[0].quantity == 20
        assert positions[0].avg_price == 55000

    @pytest.mark.asyncio
    async def test_balance_updates_after_trade(self, broker: PaperBroker) -> None:
        await broker.place_buy_order("005930", 10, 50000)
        b = await broker.get_balance()
        assert b.available_krw < 10_000_000  # cash decreased
        assert b.total_krw > 0


class TestOrders:
    """Test order tracking."""

    @pytest.mark.asyncio
    async def test_order_appears_in_today(self, broker: PaperBroker) -> None:
        await broker.place_buy_order("005930", 10, 50000)
        orders = await broker.get_today_orders()
        assert len(orders) >= 1

    @pytest.mark.asyncio
    async def test_order_status_tracking(self, broker: PaperBroker) -> None:
        r = await broker.place_buy_order("005930", 10, 50000)
        status = await broker.get_order_status(r.order_id)
        assert status == OrderStatusKind.FILLED

    @pytest.mark.asyncio
    async def test_cancel_order(self, broker: PaperBroker) -> None:
        # All paper orders fill immediately, so cancel returns False
        r = await broker.place_buy_order("005930", 10, 50000)
        cancelled = await broker.cancel_order(r.order_id)
        # Already FILLED, cannot cancel
        assert cancelled is False


class TestTick:
    """Test position valuation updates."""

    @pytest.mark.asyncio
    async def test_tick_updates_current_price(self, broker: PaperBroker) -> None:
        await broker.place_buy_order("005930", 10, 50000)
        broker.tick({"005930": 55000})
        positions = await broker.get_positions()
        assert positions[0].current_price == 55000
        assert positions[0].profit_krw == 50000  # 10 * (55000 - 50000)

    @pytest.mark.asyncio
    async def test_tick_shows_loss(self, broker: PaperBroker) -> None:
        await broker.place_buy_order("005930", 10, 50000)
        broker.tick({"005930": 48000})
        positions = await broker.get_positions()
        assert positions[0].profit_krw == -20000


class TestReset:
    """Test reset functionality."""

    @pytest.mark.asyncio
    async def test_reset_clears_everything(self, broker: PaperBroker) -> None:
        await broker.place_buy_order("005930", 10, 50000)
        broker.reset()
        positions = await broker.get_positions()
        assert len(positions) == 0
        b = await broker.get_balance()
        assert b.total_krw == 10_000_000
