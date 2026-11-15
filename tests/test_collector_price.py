"""
Tests for src.collector.price — PriceCollector.

Unit tests with mocked pykrx; integration tests require a real database.
"""
from __future__ import annotations

import importlib
import sys
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pandas as pd
import pytest

from src.collector.price import (
    PriceCollector,
    PriceRow,
    PykrxNotInstalledError,
    is_suspended_bar,
)

# ── Fixtures ──────────────────────────────────────────────────────────


@pytest.fixture
def mock_session_maker():
    """Return an async_sessionmaker mock that produces an async session."""
    session = AsyncMock(spec=["execute", "commit", "__aenter__", "__aexit__"])
    session.execute = AsyncMock()
    session.execute.return_value = MagicMock(
        scalar_one_or_none=MagicMock(return_value=None)
    )
    session.commit = AsyncMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)

    maker = MagicMock()
    maker.return_value = session
    maker.__aenter__ = AsyncMock(return_value=session)
    maker.__aexit__ = AsyncMock(return_value=None)
    return maker


@pytest.fixture
def collector(mock_session_maker) -> PriceCollector:
    return PriceCollector(session_maker=mock_session_maker)


# ── Tests ─────────────────────────────────────────────────────────────


class TestPykrxNotInstalled:
    """Tests for missing pykrx dependency."""

    @pytest.mark.skipif(
        importlib.util.find_spec("pykrx") is not None,
        reason="pykrx is installed in this environment",
    )
    def test_ensure_pykrx_raises_when_missing(self) -> None:
        """Given pykrx is not installed, ensure_pykrx raises PykrxNotInstalledError."""
        with patch.dict("sys.modules", {"pykrx": None}):
            for mod in list(sys.modules.keys()):
                if "pykrx" in mod:
                    del sys.modules[mod]

            with pytest.raises(PykrxNotInstalledError, match="pykrx is not installed"):
                PriceCollector._ensure_pykrx()


class TestBackfill:
    """Tests for backfill functionality."""

    @pytest.mark.asyncio
    async def test_backfill_empty_ticker_list(self, collector: PriceCollector) -> None:
        """Given no tickers in market, backfill returns zero counts."""
        mock_pykrx = MagicMock()
        mock_pykrx.stock.get_market_ticker_list.return_value = []

        with (
            patch.object(PriceCollector, "_ensure_pykrx", return_value=mock_pykrx),
            patch("anyio.to_thread.run_sync", return_value=[]),
        ):
            result = await collector.backfill(start=date(2024, 1, 1), end=date(2024, 1, 31))

        assert result.total_tickers == 0
        assert result.success_count == 0
        assert result.fail_count == 0
        assert result.total_rows == 0

    @pytest.mark.asyncio
    async def test_backfill_single_ticker_success(self, collector: PriceCollector) -> None:
        """Given one ticker with data, backfill stores rows and returns success."""
        mock_pykrx = MagicMock()
        mock_pykrx.stock.get_market_ticker_list.side_effect = [["005930"], []]

        rows = [
            PriceRow(
                code="005930",
                date=date(2024, 1, 2),
                open_price=50000,
                high_price=51000,
                low_price=49000,
                close_price=50500,
                volume=100000,
                trade_amount=5000000000,
            )
        ]

        with (
            patch.object(PriceCollector, "_ensure_pykrx", return_value=mock_pykrx),
            patch.object(collector, "_fetch_ticker_async", return_value=rows),
            patch.object(collector, "_upsert_rows", AsyncMock()),
        ):
            result = await collector.backfill(start=date(2024, 1, 1), end=date(2024, 1, 31))

        assert result.total_tickers == 1
        assert result.success_count == 1
        assert result.fail_count == 0
        assert result.total_rows == 1

    @pytest.mark.asyncio
    async def test_backfill_ticker_failure_does_not_stop(self, collector: PriceCollector) -> None:
        """Given a ticker that raises, backfill continues and records the error."""
        mock_pykrx = MagicMock()
        mock_pykrx.stock.get_market_ticker_list.side_effect = [["005930", "000660"], []]

        rows = [
            PriceRow(
                code="000660",
                date=date(2024, 1, 2),
                open_price=60000,
                high_price=61000,
                low_price=59000,
                close_price=60500,
                volume=200000,
                trade_amount=12000000000,
            )
        ]

        with (
            patch.object(PriceCollector, "_ensure_pykrx", return_value=mock_pykrx),
            patch.object(
                collector,
                "_fetch_ticker_async",
                # 005930: 3회 재시도 모두 실패 → 000660: 1회 성공
                side_effect=[
                    RuntimeError("API error"),
                    RuntimeError("API error"),
                    RuntimeError("API error"),
                    rows,
                ],
            ),
            patch.object(collector, "_upsert_rows", AsyncMock()),
        ):
            result = await collector.backfill(start=date(2024, 1, 1), end=date(2024, 1, 31))

        assert result.total_tickers == 2
        assert result.success_count == 1
        assert result.fail_count == 1
        assert len(result.errors) == 1
        assert "API error" in result.errors[0]


class TestCollectRecent:
    """Tests for daily incremental collection."""

    @pytest.mark.asyncio
    async def test_collect_recent_calls_backfill(self, collector: PriceCollector) -> None:
        """Given days=5, collect_recent delegates to backfill with correct dates."""
        with patch.object(collector, "backfill", AsyncMock()) as mock_backfill:
            mock_backfill.return_value = MagicMock()

            await collector.collect_recent(days=5)

            mock_backfill.assert_called_once()
            call_args = mock_backfill.call_args
            pos_args = call_args[0]  # positional arguments tuple
            today = datetime.now(UTC).date()
            assert pos_args[1] == today
            assert (today - pos_args[0]).days >= 4


class TestPriceRow:
    """Tests for PriceRow dataclass."""

    def test_price_row_fields(self) -> None:
        """Given valid values, PriceRow stores all fields correctly."""
        row = PriceRow(
            code="005930",
            date=date(2024, 1, 2),
            open_price=50000,
            high_price=51000,
            low_price=49000,
            close_price=50500,
            volume=100000,
            trade_amount=5000000000,
        )
        assert row.code == "005930"
        assert row.close_price == 50500
        assert row.trade_amount == 5000000000


class TestIsSuspendedBar:
    """정지 봉 판정 함수 테스트."""

    def test_is_suspended_bar_flags_zero_prices(self) -> None:
        """시가·고가·저가 중 하나라도 0 이하이면 정지 봉으로 판정한다."""
        assert is_suspended_bar(0, 0, 0) is True
        assert is_suspended_bar(1000, 0, 990) is True
        assert is_suspended_bar(1000, 1010, 0) is True
        assert is_suspended_bar(1000, 1010, 990) is False


class TestFetchTickerSync:
    """Tests for the synchronous pykrx fetch helper."""

    def test_fetch_ticker_sync_empty_df(self) -> None:
        """Given empty dataframe, fetch returns empty list."""
        mock_pykrx = MagicMock()
        mock_pykrx.stock.get_market_ohlcv_by_date.return_value = MagicMock(
            empty=True
        )

        result = PriceCollector._fetch_ticker_sync(
            mock_pykrx, "005930", date(2024, 1, 1), date(2024, 1, 31)
        )

        assert result == []

    def test_fetch_ticker_sync_skips_suspended_bars(self) -> None:
        """정지 봉(시·고·저가 0)은 PriceRow로 변환하지 않고 건너뛴다."""
        frame = pd.DataFrame(
            {
                "시가": [1000, 0],
                "고가": [1010, 0],
                "저가": [990, 0],
                "종가": [1000, 0],
                "거래량": [1000, 0],
            },
            index=pd.to_datetime(["2024-01-02", "2024-01-03"]),
        )
        mock_pykrx = MagicMock()
        mock_pykrx.stock.get_market_ohlcv_by_date.return_value = frame

        rows = PriceCollector._fetch_ticker_sync(
            mock_pykrx, "005930", date(2024, 1, 2), date(2024, 1, 3)
        )

        assert [row.date for row in rows] == [date(2024, 1, 2)]

    def test_fetch_ticker_sync_parses_columns(self) -> None:
        """Given a valid dataframe row, fetch parses Korean column names."""
        data = {
            "시가": [50000],
            "고가": [51000],
            "저가": [49000],
            "종가": [50500],
            "거래량": [100000],
            "거래대금": [5000000000],
        }
        df = pd.DataFrame(data, index=pd.DatetimeIndex([pd.Timestamp("2024-01-02")]))

        mock_pykrx = MagicMock()
        mock_pykrx.stock.get_market_ohlcv_by_date.return_value = df

        result = PriceCollector._fetch_ticker_sync(
            mock_pykrx, "005930", date(2024, 1, 1), date(2024, 1, 31)
        )

        assert len(result) == 1
        assert result[0].code == "005930"
        assert result[0].close_price == 50500
        assert result[0].trade_amount == 5000000000
