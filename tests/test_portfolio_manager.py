"""
Tests for src.portfolio.manager — PortfolioManager with PaperBroker.
"""
from __future__ import annotations

import pytest

from src.broker.paper import PaperBroker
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
