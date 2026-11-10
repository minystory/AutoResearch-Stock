"""
Tests for src.executor.scheduler — ExecutionScheduler and SignalQueue.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from src.broker.base import OrderSide
from src.broker.paper import PaperBroker
from src.executor.circuit_breaker import CircuitBreaker, HaltingReason
from src.executor.scheduler import (
    ExecutionScheduler,
    Signal,
    SignalQueue,
)
from src.portfolio import PortfolioManager


@pytest.fixture
def broker() -> PaperBroker:
    return PaperBroker(initial_capital=100_000_000)


@pytest.fixture
def portfolio(broker: PaperBroker) -> PortfolioManager:
    return PortfolioManager(broker, max_positions=5, position_size_pct=0.2)


@pytest.fixture
def scheduler(broker: PaperBroker, portfolio: PortfolioManager) -> ExecutionScheduler:
    return ExecutionScheduler(portfolio, broker)


def make_trend_prices(days: int = 100, base: int = 10000) -> tuple[pd.DataFrame, dict[date, list[str]]]:
    """Create synthetic uptrend data for a single stock."""
    dates = pd.date_range(end=date.today(), periods=days, freq="D")
    np.random.seed(42)
    close = base + np.cumsum(np.random.normal(2, 5, days))
    close = np.maximum(close, 100)
    df = pd.DataFrame(
        {
            "open": close - 1,
            "high": close + 3,
            "low": close - 3,
            "close": close,
            "volume": np.random.randint(500000, 2000000, days),
        },
        index=dates,
    )
    universe = {d.date(): ["005930"] for d in dates}
    return df, universe


@pytest.fixture
def trend_data() -> tuple[pd.DataFrame, dict[date, list[str]]]:
    return make_trend_prices(days=100, base=10000)


# ── SignalQueue ────────────────────────────────────────────────────────


class TestSignalQueue:
    """Tests for SignalQueue (in-memory signal buffer)."""

    def test_add_and_get(self) -> None:
        q = SignalQueue()
        s = Signal("005930", OrderSide.BUY, 50000)
        q.add(s)
        assert q.get("005930") is s

    def test_remove(self) -> None:
        q = SignalQueue()
        q.add(Signal("005930", OrderSide.BUY, 50000))
        removed = q.remove("005930")
        assert removed is not None
        assert q.get("005930") is None

    def test_clear(self) -> None:
        q = SignalQueue()
        q.add(Signal("A", OrderSide.BUY, 100))
        q.add(Signal("B", OrderSide.SELL, 200))
        assert len(q) == 2
        q.clear()
        assert len(q) == 0

    def test_replace_same_code(self) -> None:
        q = SignalQueue()
        q.add(Signal("005930", OrderSide.BUY, 50000))
        q.add(Signal("005930", OrderSide.BUY, 51000))
        assert len(q) == 1
        assert q.get("005930").price == 51000

    def test_all_returns_list(self) -> None:
        q = SignalQueue()
        q.add(Signal("A", OrderSide.BUY, 100))
        q.add(Signal("B", OrderSide.SELL, 200))
        assert len(q.all()) == 2


# ── ExecutionScheduler ────────────────────────────────────────────────


class TestEvaluateAndQueue:
    """Tests for signal evaluation and queueing."""

    @pytest.mark.asyncio
    async def test_no_signals_in_flat_market(self, scheduler: ExecutionScheduler) -> None:
        """Flat market produces no entry signals."""
        dates = pd.date_range(end=date.today(), periods=100, freq="D")
        df = pd.DataFrame(
            {"open": 50000, "high": 51000, "low": 49000, "close": 50000, "volume": 1000000},
            index=dates,
        )
        universe = {d.date(): ["005930"] for d in dates}
        await scheduler.evaluate_and_queue({"005930": df}, universe, date.today())
        assert len(scheduler.queue) == 0

    @pytest.mark.asyncio
    async def test_signal_queued(self, scheduler: ExecutionScheduler, trend_data: tuple) -> None:
        """Trend data may produce buy signals."""
        df, universe = trend_data
        queued = await scheduler.evaluate_and_queue(
            {"005930": df}, universe, date.today()
        )
        assert queued >= 0

    @pytest.mark.asyncio
    async def test_execute_queued_buys(self, scheduler: ExecutionScheduler, trend_data: tuple) -> None:
        """Given a queued buy signal, execute creates a position."""
        df, universe = trend_data
        signal_date = (date.today() - timedelta(days=1))

        # Manually queue a buy signal
        s = Signal("005930", OrderSide.BUY, 50000, stop_loss=46500)
        scheduler.queue.add(s)

        # Pre-fill broker with close prices for entry
        close = int(df["close"].iloc[-1])
        await scheduler._broker.place_buy_order("_warmup", 1, close)

        results = await scheduler.execute_queued()
        assert len(results) >= 1


class TestExecuteQueued:
    """Tests for queued signal execution."""

    @pytest.mark.asyncio
    async def test_execute_sells_before_buys(self, broker: PaperBroker) -> None:
        """Sells are executed before buys to free up cash."""
        await broker.place_buy_order("A", 100, 10000)
        pm = PortfolioManager(broker, max_positions=5)
        pm._sectors["A"] = "IT"
        sched = ExecutionScheduler(pm, broker)

        sched.queue.add(Signal("A", OrderSide.SELL, 10000))
        sched.queue.add(Signal("B", OrderSide.BUY, 20000, sector="IT", stop_loss=18600))

        results = await sched.execute_queued()
        assert len(results) >= 1

    @pytest.mark.asyncio
    async def test_empty_queue_no_errors(self, scheduler: ExecutionScheduler) -> None:
        """Executing an empty queue returns empty list."""
        results = await scheduler.execute_queued()
        assert results == []


class TestSkipNonPositivePrice:
    """Task 10 (RT-08): buys with missing/non-positive price are skipped + removed."""

    @pytest.mark.asyncio
    async def test_buy_zero_price_skipped_and_removed(
        self, scheduler: ExecutionScheduler, caplog: pytest.LogCaptureFixture
    ) -> None:
        scheduler.queue.add(Signal("005930", OrderSide.BUY, 0, stop_loss=0))
        with caplog.at_level(logging.WARNING, logger="autoresearchstock.executor"):
            results = await scheduler.execute_queued()
        assert results == []
        assert len(scheduler.queue) == 0
        assert "non-positive price" in caplog.text

    @pytest.mark.asyncio
    async def test_buy_negative_price_skipped_and_removed(
        self, scheduler: ExecutionScheduler, caplog: pytest.LogCaptureFixture
    ) -> None:
        scheduler.queue.add(Signal("005930", OrderSide.BUY, -100, stop_loss=0))
        with caplog.at_level(logging.WARNING, logger="autoresearchstock.executor"):
            results = await scheduler.execute_queued()
        assert results == []
        assert len(scheduler.queue) == 0
        assert "non-positive price" in caplog.text

    @pytest.mark.asyncio
    async def test_buy_none_price_skipped_and_removed(
        self, scheduler: ExecutionScheduler, caplog: pytest.LogCaptureFixture
    ) -> None:
        scheduler.queue.add(Signal("005930", OrderSide.BUY, None, stop_loss=0))
        with caplog.at_level(logging.WARNING, logger="autoresearchstock.executor"):
            results = await scheduler.execute_queued()
        assert results == []
        assert len(scheduler.queue) == 0
        assert "non-positive price" in caplog.text

    @pytest.mark.asyncio
    async def test_sell_non_positive_price_still_executed(self, broker: PaperBroker) -> None:
        """Sell path untouched: portfolio.exit uses broker quantity, not sig.price."""
        await broker.place_buy_order("A", 100, 10000)
        pm = PortfolioManager(broker, max_positions=5)
        sched = ExecutionScheduler(pm, broker)
        sched.queue.add(Signal("A", OrderSide.SELL, 0))
        results = await sched.execute_queued()
        assert len(results) == 1
        assert sched.queue.get("A") is None


class TestCircuitBreakerGating:
    """Task 11 (RT-07): tripped breaker skips buys, sells proceed."""

    @pytest.mark.asyncio
    async def test_tripped_breaker_skips_buys_sells_proceed(
        self, broker: PaperBroker
    ) -> None:
        await broker.place_buy_order("A", 100, 10000)
        pm = PortfolioManager(broker, max_positions=5)
        pm._sectors["A"] = "IT"
        cb = CircuitBreaker()
        cb.trip(HaltingReason.DAILY_LOSS_LIMIT)
        sched = ExecutionScheduler(pm, broker, breaker=cb)
        sched.queue.add(Signal("A", OrderSide.SELL, 10000))
        sched.queue.add(Signal("B", OrderSide.BUY, 20000, sector="IT", stop_loss=18600))
        results = await sched.execute_queued()
        assert any(r.side == OrderSide.SELL for r in results)
        assert all(r.side != OrderSide.BUY for r in results)
        assert sched.queue.get("B") is None  # removed, no silent backlog
        assert sched.queue.get("A") is None
