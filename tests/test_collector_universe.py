"""
Tests for src.collector.universe_history — UniverseHistoryCollector.

Unit tests with mocked pykrx; integration tests require a real database.
"""
from __future__ import annotations

import sys
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.collector.universe_history import (
    UniverseBuildError,
    UniverseHistoryCollector,
)
from src.database.models import HistoricalUniverse

# ── Fixtures ──────────────────────────────────────────────────────────


@pytest.fixture
def mock_session_maker():
    """Return an async_sessionmaker mock that produces an async session."""
    session = AsyncMock(spec=["execute", "commit", "add", "__aenter__", "__aexit__"])
    session.execute = AsyncMock()
    session.execute.return_value = MagicMock(scalar_one_or_none=MagicMock(return_value=None))
    session.commit = AsyncMock()
    session.add = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)

    maker = MagicMock()
    maker.return_value = session
    maker.__aenter__ = AsyncMock(return_value=session)
    maker.__aexit__ = AsyncMock(return_value=None)
    return maker


@pytest.fixture
def collector(mock_session_maker) -> UniverseHistoryCollector:
    return UniverseHistoryCollector(session_maker=mock_session_maker)


# ── Tests ─────────────────────────────────────────────────────────────


class TestPykrxNotInstalled:
    """Tests for missing pykrx dependency."""

    def test_ensure_pykrx_raises_when_missing(self) -> None:
        """Given pykrx not installed, ensure_pykrx raises UniverseBuildError."""
        with patch.dict("sys.modules", {"pykrx": None}):
            for mod in [m for m in sys.modules if m.startswith("pykrx.")]:
                del sys.modules[mod]

            with pytest.raises(UniverseBuildError, match="pykrx is not installed"):
                UniverseHistoryCollector._ensure_pykrx()


class TestBuildSnapshot:
    """Tests for building the universe snapshot."""

    @pytest.mark.asyncio
    async def test_build_empty_markets(self, collector: UniverseHistoryCollector) -> None:
        """Given empty markets, build_snapshot returns 0."""
        mock_pykrx = MagicMock()
        mock_pykrx.stock.get_market_ticker_list.return_value = []
        mock_pykrx.stock.get_market_delisting_list.return_value = []

        with (
            patch.object(UniverseHistoryCollector, "_ensure_pykrx", return_value=mock_pykrx),
            patch("anyio.to_thread.run_sync", side_effect=[[], [], [], []]),
        ):
            result = await collector.build_snapshot()

        assert result == 0

    @pytest.mark.asyncio
    async def test_build_with_listed_tickers(self, collector: UniverseHistoryCollector) -> None:
        """Given listed tickers exist, build_snapshot inserts them and returns count."""
        mock_pykrx = MagicMock()
        mock_pykrx.stock.get_market_ticker_list.side_effect = [
            ["005930", "000660"],  # KOSPI
            [],                     # KOSDAQ
        ]
        mock_pykrx.stock.get_market_delisting_list.side_effect = [[], []]
        mock_pykrx.stock.get_market_ticker_name.side_effect = ["Samsung", "SK Hynix"]

        with (
            patch.object(UniverseHistoryCollector, "_ensure_pykrx", return_value=mock_pykrx),
            patch.object(collector, "_existing_keys_for_today", AsyncMock(return_value=set())),
        ):
            result = await collector.build_snapshot()

        assert result == 2

    @pytest.mark.asyncio
    async def test_build_skips_duplicates(self, collector: UniverseHistoryCollector) -> None:
        """Given existing keys for today, build_snapshot skips them."""
        today = datetime.now(UTC).date()

        mock_pykrx = MagicMock()
        mock_pykrx.stock.get_market_ticker_list.side_effect = [
            ["005930"],  # KOSPI
            [],           # KOSDAQ
        ]
        mock_pykrx.stock.get_market_delisting_list.side_effect = [[], []]

        with (
            patch.object(UniverseHistoryCollector, "_ensure_pykrx", return_value=mock_pykrx),
            patch.object(
                collector,
                "_existing_keys_for_today",
                AsyncMock(return_value={("005930", today)}),
            ),
        ):
            result = await collector.build_snapshot()

        assert result == 0

    @pytest.mark.asyncio
    async def test_build_includes_delisted(self, collector: UniverseHistoryCollector) -> None:
        """Given delisted tickers, build_snapshot inserts them as delisted."""
        mock_pykrx = MagicMock()
        mock_pykrx.stock.get_market_ticker_list.side_effect = [[], []]
        mock_pykrx.stock.get_market_delisting_list.side_effect = [
            ["004170"],  # KOSPI delisted
            [],           # KOSDAQ delisted
        ]
        mock_pykrx.stock.get_market_ticker_name.side_effect = ["Delisted Corp"]

        with (
            patch.object(UniverseHistoryCollector, "_ensure_pykrx", return_value=mock_pykrx),
            patch.object(collector, "_existing_keys_for_today", AsyncMock(return_value=set())),
        ):
            result = await collector.build_snapshot()

        assert result == 1


class TestGetUniverseAtDate:
    """Tests for querying the universe at a specific date."""

    @pytest.mark.asyncio
    async def test_get_universe_returns_list(self) -> None:
        """Given tickers in DB, get_universe_at_date returns them."""
        mock_row = MagicMock(spec=HistoricalUniverse, code="005930")

        session = AsyncMock()
        result_mock = MagicMock()
        result_mock.scalars.return_value.all.return_value = [mock_row]

        session.execute = AsyncMock(return_value=result_mock)
        session.__aenter__ = AsyncMock(return_value=session)
        session.__aexit__ = AsyncMock(return_value=None)

        maker = MagicMock()
        maker.return_value = session
        maker.__aenter__ = AsyncMock(return_value=session)
        maker.__aexit__ = AsyncMock(return_value=None)

        c = UniverseHistoryCollector(session_maker=maker)
        universe = await c.get_universe_at_date(date(2024, 6, 1))

        assert len(universe) == 1
        assert universe[0].code == "005930"


class TestEnsurePykrx:
    """Tests for the pykrx import guard."""

    def test_missing_pykrx_raises_error(self) -> None:
        """Given pykrx not available, error is raised with helpful message."""
        with patch.dict("sys.modules", {"pykrx": None}):
            for mod in [m for m in sys.modules if m.startswith("pykrx.")]:
                del sys.modules[mod]

            with pytest.raises(UniverseBuildError, match="pykrx is not installed"):
                UniverseHistoryCollector._ensure_pykrx()
