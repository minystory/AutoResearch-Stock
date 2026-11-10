"""
Tests for src.portfolio.manager — PortfolioManager with PaperBroker.
"""
from __future__ import annotations

import logging
from datetime import date
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from src.broker.base import (
    Balance,
    Order,
    OrderResult,
    OrderSide,
    OrderStatusKind,
    Position,
)
from src.broker.kis.client import KISApiError
from src.broker.paper import PaperBroker
from src.executor.idempotency import IdempotencyGuard
from src.portfolio import PortfolioManager


@pytest.fixture
def broker() -> PaperBroker:
    return PaperBroker(initial_capital=10_000_000)


@pytest.fixture
def pm(broker: PaperBroker) -> PortfolioManager:
    return PortfolioManager(broker, max_positions=5, max_sector_pct=0.3, position_size_pct=0.2)


# ── can_enter ─────────────────────────────────────────────────────────


class TestCanEnter:
    """Tests for entry constraint checks."""

    @pytest.mark.asyncio
    async def test_allows_first_entry(self, pm: PortfolioManager) -> None:
        allowed, reason = await pm.can_enter("005930", "IT")
        assert allowed is True
        assert reason == ""

    @pytest.mark.asyncio
    async def test_blocks_duplicate_code(self, broker: PaperBroker) -> None:
        await broker.place_buy_order("005930", 10, 50000)
        pm2 = PortfolioManager(broker)
        pm2._sectors["005930"] = "IT"
        allowed, reason = await pm2.can_enter("005930", "IT")
        assert allowed is False
        assert "Already holding" in reason

    @pytest.mark.asyncio
    async def test_blocks_max_positions(self, broker: PaperBroker) -> None:
        for i in range(5):
            await broker.place_buy_order(f"0000{i}", 10, 50000)
        pm2 = PortfolioManager(broker, max_positions=5)
        allowed, reason = await pm2.can_enter("005930", "IT")
        assert allowed is False
        assert "Max positions" in reason


# ── calculate_size ────────────────────────────────────────────────────


class TestCalculateSize:
    """Tests for position sizing."""

    @pytest.mark.asyncio
    async def test_returns_positive_integer(self, pm: PortfolioManager) -> None:
        qty = await pm.calculate_size(50000, 47000)
        assert qty >= 1
        assert isinstance(qty, int)

    @pytest.mark.asyncio
    async def test_size_does_not_exceed_budget(self, pm: PortfolioManager) -> None:
        qty = await pm.calculate_size(50000, 47000)
        balance = await pm._broker.get_balance()
        budget = int(balance.total_krw * 0.2)
        assert qty * 50000 <= budget


# ── enter / exit ──────────────────────────────────────────────────────


class TestEnterExit:
    """Integration tests for enter/exit flow."""

    @pytest.mark.asyncio
    async def test_enter_creates_position(self, pm: PortfolioManager) -> None:
        result = await pm.enter("005930", "IT", 50000, 47000)
        assert result is not None
        positions = await pm._broker.get_positions()
        assert len(positions) == 1

    @pytest.mark.asyncio
    async def test_exit_closes_position(self, pm: PortfolioManager) -> None:
        await pm.enter("005930", "IT", 50000, 47000)
        result = await pm.exit("005930")
        assert result is not None
        positions = await pm._broker.get_positions()
        assert len(positions) == 0

    @pytest.mark.asyncio
    async def test_exit_nonexistent_returns_none(self, pm: PortfolioManager) -> None:
        result = await pm.exit("999999")
        assert result is None

    @pytest.mark.asyncio
    async def test_enter_blocked_by_constraint(self, broker: PaperBroker) -> None:
        for i in range(5):
            await broker.place_buy_order(f"0000{i}", 10, 50000)
        pm2 = PortfolioManager(broker, max_positions=5)
        result = await pm2.enter("005930", "IT", 50000, 47000)
        assert result is None


# ── sector exposure ───────────────────────────────────────────────────


class TestSectorExposure:
    """Tests for sector concentration tracking."""

    @pytest.mark.asyncio
    async def test_initial_exposure_zero(self, pm: PortfolioManager) -> None:
        exposure = await pm._sector_exposure("IT")
        assert exposure == 0.0

    @pytest.mark.asyncio
    async def test_exposure_after_entry(self, pm: PortfolioManager) -> None:
        await pm.enter("005930", "IT", 50000, 47000)
        exposure = await pm._sector_exposure("IT")
        assert exposure > 0.0

    @pytest.mark.asyncio
    async def test_exposure_zero_after_exit(self, pm: PortfolioManager) -> None:
        await pm.enter("005930", "IT", 50000, 47000)
        await pm.exit("005930")
        exposure = await pm._sector_exposure("IT")
        assert exposure == 0.0


class _FailingBroker:
    """Minimal BrokerAdapter stub with configurable KISApiError failures."""

    def __init__(
        self,
        *,
        fail_balance: bool = False,
        fail_positions: bool = False,
        balance: Balance | None = None,
    ) -> None:
        self._fail_balance = fail_balance
        self._fail_positions = fail_positions
        self._balance = balance or Balance(10_000_000, 10_000_000, 10_000_000)
        self.buy_called = False

    @property
    def is_paper(self) -> bool:
        return True

    async def get_balance(self) -> Balance:
        if self._fail_balance:
            raise KISApiError("balance unavailable")
        return self._balance

    async def get_positions(self) -> list[Position]:
        if self._fail_positions:
            raise KISApiError("positions unavailable")
        return []

    async def place_buy_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        self.buy_called = True
        raise AssertionError(f"must not place order when lookups fail ({code} x{qty} @ {price})")

    async def place_sell_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        raise AssertionError(f"must not place order when lookups fail ({code} x{qty} @ {price})")

    async def cancel_order(self, order_id: str) -> bool:  # noqa: ARG002
        return False

    async def get_order_status(self, order_id: str) -> OrderStatusKind:  # noqa: ARG002
        return OrderStatusKind.REJECTED

    async def get_today_orders(self) -> list[Order]:
        return []


class TestFailClosedOnBrokerErrors:
    """Task 9 (RT-04): lookup failure blocks entry/exit (fail closed)."""

    @pytest.mark.asyncio
    async def test_enter_returns_none_when_balance_unavailable(self) -> None:
        broker = _FailingBroker(fail_balance=True)
        pm = PortfolioManager(broker)
        result = await pm.enter("005930", "", 50000, 47000)
        assert result is None
        assert broker.buy_called is False

    @pytest.mark.asyncio
    async def test_can_enter_blocked_when_positions_unavailable(self) -> None:
        broker = _FailingBroker(fail_positions=True)
        pm = PortfolioManager(broker)
        allowed, reason = await pm.can_enter("005930", "")
        assert allowed is False
        assert reason == "positions unavailable"

    @pytest.mark.asyncio
    async def test_calculate_size_raises_on_balance_error(self) -> None:
        broker = _FailingBroker(fail_balance=True)
        pm = PortfolioManager(broker)
        with pytest.raises(KISApiError):
            await pm.calculate_size(50000, 47000)

    @pytest.mark.asyncio
    async def test_exit_returns_none_when_positions_unavailable(self) -> None:
        broker = _FailingBroker(fail_positions=True)
        pm = PortfolioManager(broker)
        result = await pm.exit("005930")
        assert result is None

    @pytest.mark.asyncio
    async def test_can_enter_blocked_when_exposure_unknown(self) -> None:
        broker = _FailingBroker(fail_balance=True)
        pm = PortfolioManager(broker)
        allowed, reason = await pm.can_enter("005930", "IT")
        assert allowed is False
        assert reason == "exposure unknown"


class TestGuardBlocksBrokerCall:
    """Task 11 (RT-07): guard duplicate blocks enter before broker call."""

    @pytest.mark.asyncio
    async def test_enter_guard_duplicate_does_not_call_broker(
        self, broker: PaperBroker
    ) -> None:
        guard = IdempotencyGuard()
        guard.record(guard.make_key(date.today(), "005930", OrderSide.BUY), "ord-prev")
        pm = PortfolioManager(broker, guard=guard)
        with patch.object(
            broker, "place_buy_order", wraps=broker.place_buy_order
        ) as spy:
            result = await pm.enter("005930", "IT", 50000, 47000)
        assert result is None
        spy.assert_not_called()
        assert await broker.get_positions() == []

    @pytest.mark.asyncio
    async def test_exit_guard_duplicate_does_not_call_broker(
        self, broker: PaperBroker
    ) -> None:
        await broker.place_buy_order("005930", 10, 50000)
        guard = IdempotencyGuard()
        guard.record(guard.make_key(date.today(), "005930", OrderSide.SELL), "ord-prev")
        pm = PortfolioManager(broker, guard=guard)
        with patch.object(
            broker, "place_sell_order", wraps=broker.place_sell_order
        ) as spy:
            result = await pm.exit("005930")
        assert result is None
        spy.assert_not_called()
        assert len(await broker.get_positions()) == 1


class TestExitLogLines:
    """Task 11 carry-over: lookup-failure vs verified-absent log lines differ."""

    @pytest.mark.asyncio
    async def test_exit_lookup_failure_log_differs_from_absent(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO, logger="autoresearchstock.portfolio"):
            pm_fail = PortfolioManager(_FailingBroker(fail_positions=True))
            assert await pm_fail.exit("005930") is None
        failure_text = caplog.text
        caplog.clear()
        with caplog.at_level(logging.INFO, logger="autoresearchstock.portfolio"):
            pm_ok = PortfolioManager(PaperBroker(initial_capital=10_000_000))
            assert await pm_ok.exit("005930") is None
        absent_text = caplog.text
        assert "position state unknown" in failure_text
        assert "position state unknown" not in absent_text
        assert absent_text != ""
        assert failure_text != absent_text


class TestExitLimitPrice:
    """Item 1 (C1): exit() passes an explicit limit price (KIS is limit-only)."""

    @staticmethod
    def _kis_broker_mock(position: Position) -> AsyncMock:
        broker = AsyncMock()
        broker.get_positions.return_value = [position]
        broker.place_sell_order.return_value = OrderResult(
            "ord-1",
            position.code,
            OrderSide.SELL,
            position.quantity,
            position.current_price or position.avg_price,
            OrderStatusKind.PENDING,
        )
        return broker

    @pytest.mark.asyncio
    async def test_exit_passes_current_price(self) -> None:
        pos = Position(
            code="005930", name="Samsung", quantity=10, avg_price=50000,
            current_price=55000,
        )
        broker = self._kis_broker_mock(pos)
        pm = PortfolioManager(broker)
        result = await pm.exit("005930")
        assert result is not None
        broker.place_sell_order.assert_called_once_with("005930", 10, 55000)

    @pytest.mark.asyncio
    async def test_exit_falls_back_to_avg_price(self) -> None:
        pos = Position(
            code="005930", name="Samsung", quantity=10, avg_price=50000,
            current_price=None,
        )
        broker = self._kis_broker_mock(pos)
        pm = PortfolioManager(broker)
        result = await pm.exit("005930")
        assert result is not None
        broker.place_sell_order.assert_called_once_with("005930", 10, 50000)


class _TransportFailingBroker:
    """Broker stub whose lookups raise httpx.ConnectError (transport failure)."""

    def __init__(self, *, fail_balance: bool = False, fail_positions: bool = False) -> None:
        self._fail_balance = fail_balance
        self._fail_positions = fail_positions

    @property
    def is_paper(self) -> bool:
        return True

    async def get_balance(self) -> Balance:
        if self._fail_balance:
            raise httpx.ConnectError("boom")
        return Balance(10_000_000, 10_000_000, 10_000_000)

    async def get_positions(self) -> list[Position]:
        if self._fail_positions:
            raise httpx.ConnectError("boom")
        return []

    async def place_buy_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        raise AssertionError(f"must not place order when lookups fail ({code} x{qty} @ {price})")

    async def place_sell_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        raise AssertionError(f"must not place order when lookups fail ({code} x{qty} @ {price})")

    async def cancel_order(self, order_id: str) -> bool:  # noqa: ARG002
        return False

    async def get_order_status(self, order_id: str) -> OrderStatusKind:  # noqa: ARG002
        return OrderStatusKind.REJECTED

    async def get_today_orders(self) -> list[Order]:
        return []


class TestFailClosedOnTransportErrors:
    """Item 3 (I2b): transport errors in lookup phases fail closed like KISApiError."""

    @pytest.mark.asyncio
    async def test_can_enter_blocked_when_positions_transport_fails(self) -> None:
        pm = PortfolioManager(_TransportFailingBroker(fail_positions=True))
        allowed, reason = await pm.can_enter("005930", "")
        assert allowed is False
        assert reason == "positions unavailable"

    @pytest.mark.asyncio
    async def test_enter_returns_none_when_balance_transport_fails(self) -> None:
        pm = PortfolioManager(_TransportFailingBroker(fail_balance=True))
        assert await pm.enter("005930", "", 50000, 47000) is None

    @pytest.mark.asyncio
    async def test_exit_returns_none_when_positions_transport_fails(self) -> None:
        pm = PortfolioManager(_TransportFailingBroker(fail_positions=True))
        assert await pm.exit("005930") is None
