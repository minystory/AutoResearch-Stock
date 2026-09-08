"""
Tests for src.collector.fundamental — FundamentalCollector.

Unit tests with mocked DART API responses.
"""
from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.collector.fundamental import (
    DartApiError,
    FundamentalCollector,
)

# ── Fixtures ──────────────────────────────────────────────────────────


@pytest.fixture
def mock_session_maker():
    session = AsyncMock()
    session.execute = AsyncMock()
    session.execute.return_value = MagicMock(scalar_one_or_none=MagicMock(return_value=None))
    session.commit = AsyncMock()
    session.add = MagicMock()
    session.refresh = AsyncMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)

    maker = MagicMock()
    maker.return_value = session
    maker.__aenter__ = AsyncMock(return_value=session)
    maker.__aexit__ = AsyncMock(return_value=None)
    return maker


@pytest.fixture
def collector(mock_session_maker) -> FundamentalCollector:
    return FundamentalCollector(
        session_maker=mock_session_maker,
        api_key="test_key",
    )


# ── Tests ─────────────────────────────────────────────────────────────


class TestExtractValue:
    """Tests for static _extract_value method."""

    def test_roe_found(self) -> None:
        """Given list with ROE item, extracts the value correctly."""
        data = [{"nm": "ROE", "value": "15.2"}]
        result = FundamentalCollector._extract_value(data, "roe")
        assert result == 15.2

    def test_eps_found(self) -> None:
        """Given list with EPS item, extracts the value."""
        data = [{"nm": "EPS", "value": "5000"}]
        result = FundamentalCollector._extract_value(data, "eps")
        assert result == 5000.0

    def test_debt_ratio_found(self) -> None:
        """Given list with debt ratio item, extracts the value."""
        data = [{"nm": "부채비율", "value": "85.3"}]
        result = FundamentalCollector._extract_value(data, "debt_ratio")
        assert result == 85.3

    def test_value_not_found(self) -> None:
        """Given list without matching item, returns None."""
        data = [{"nm": "SOME_OTHER", "value": "100"}]
        result = FundamentalCollector._extract_value(data, "roe")
        assert result is None

    def test_empty_list_returns_none(self) -> None:
        """Given empty list, returns None."""
        assert FundamentalCollector._extract_value([], "roe") is None

    def test_value_is_na_returns_none(self) -> None:
        """Given value 'N/A', returns None."""
        data = [{"nm": "ROE", "value": "N/A"}]
        result = FundamentalCollector._extract_value(data, "roe")
        assert result is None


class TestParseFinanceJson:
    """Tests for static _parse_finance_json method."""

    def test_empty_raw_returns_none(self) -> None:
        """Given empty dict, returns None."""
        assert FundamentalCollector._parse_finance_json({}, "005930", 2024) is None

    def test_no_list_returns_none(self) -> None:
        """Given dict without 'list' key, returns None."""
        assert FundamentalCollector._parse_finance_json({"status": "000"}, "005930", 2024) is None

    def test_parses_all_fields(self) -> None:
        """Given full DART response, parses all 5 fields correctly."""
        raw = {
            "status": "000",
            "list": [
                {"nm": "ROE", "value": "10.5"},
                {"nm": "EPS", "value": "3200"},
                {"nm": "부채비율", "value": "45.2"},
                {"nm": "영업활동현금흐름", "value": "15000000000"},
                {"nm": "PER", "value": "8.5"},
            ],
        }
        result = FundamentalCollector._parse_finance_json(raw, "005930", 2024)
        assert result is not None
        assert result["code"] == "005930"
        assert result["date"] == date(2024, 12, 31)
        assert result["roe"] == pytest.approx(0.105)  # 10.5% → 0.105
        assert result["eps"] == 3200
        assert result["debt_ratio"] == 45.2
        assert result["fcf"] == 15000000000
        assert result["per"] == 8.5

    def test_missing_fields_become_none(self) -> None:
        """Given response with only ROE, other fields are None."""
        raw = {
            "status": "000",
            "list": [
                {"nm": "ROE", "value": "5.0"},
            ],
        }
        result = FundamentalCollector._parse_finance_json(raw, "005930", 2024)
        assert result is not None
        assert result["roe"] == pytest.approx(0.05)
        assert result["eps"] is None
        assert result["debt_ratio"] is None


class TestCollectForCode:
    """Tests for collect_for_code."""

    @pytest.mark.asyncio
    async def test_existing_record_returns_early(self, collector: FundamentalCollector) -> None:
        """Given existing record in DB, returns it without API call."""
        existing = MagicMock(spec=["code", "roe"])
        existing.code = "005930"

        with (
            patch.object(collector, "_find_existing", AsyncMock(return_value=existing)),
            patch.object(collector, "_fetch_finance_json", AsyncMock()) as mock_fetch,
        ):
            result = await collector.collect_for_code("005930", 2024)

        assert result is existing
        mock_fetch.assert_not_called()

    @pytest.mark.asyncio
    async def test_fetch_returns_none(self, collector: FundamentalCollector) -> None:
        """Given API error, returns None."""
        with patch.object(collector, "_find_existing", AsyncMock(return_value=None)):
            with patch.object(collector, "_fetch_finance_json", AsyncMock(side_effect=DartApiError("fail"))):
                result = await collector.collect_for_code("005930", 2024)

        assert result is None

    @pytest.mark.asyncio
    async def test_successful_collect(self, collector: FundamentalCollector) -> None:
        """Given valid API response, stores and returns Fundamental."""
        raw = {
            "status": "000",
            "list": [
                {"nm": "ROE", "value": "12.3"},
                {"nm": "EPS", "value": "4500"},
            ],
        }

        with (
            patch.object(collector, "_find_existing", AsyncMock(return_value=None)),
            patch.object(collector, "_fetch_finance_json", AsyncMock(return_value=raw)),
            patch.object(collector, "_store", AsyncMock(return_value=MagicMock(code="005930"))),
        ):
            result = await collector.collect_for_code("005930", 2024)

        assert result is not None
