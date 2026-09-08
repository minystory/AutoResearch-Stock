"""
Tests for src.collector.news — NewsCollector.

Unit tests with mocked HTTP responses; integration tests require real network.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.collector.news import NewsCollector, _parse_naver_date

# ── Fixtures ──────────────────────────────────────────────────────────


@pytest.fixture
def mock_session_maker():
    """Return an async_sessionmaker mock that produces an async session."""
    session = AsyncMock(spec=["execute", "commit", "add", "refresh", "__aenter__", "__aexit__"])
    session.execute = AsyncMock()
    session.execute.return_value = MagicMock(
        scalar_one_or_none=MagicMock(return_value=None)
    )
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
def collector(mock_session_maker) -> NewsCollector:
    return NewsCollector(session_maker=mock_session_maker)


# ── Tests: _parse_naver_date ───────────────────────────────────────────


class TestParseNaverDate:
    """Tests for the Naver date string parser."""

    def test_absolute_date(self) -> None:
        """Given '2024.01.15', returns date(2024, 1, 15)."""
        assert _parse_naver_date("2024.01.15") == date(2024, 1, 15)

    def test_absolute_date_with_slash(self) -> None:
        """Given '2024/01/15', returns date(2024, 1, 15)."""
        assert _parse_naver_date("2024/01/15") == date(2024, 1, 15)

    def test_hours_ago(self) -> None:
        """Given '3시간 전', returns today."""
        assert _parse_naver_date("3시간 전") == datetime.now(UTC).date()

    def test_days_ago(self) -> None:
        """Given '5일 전', returns 5 days ago."""
        assert _parse_naver_date("5일 전") == datetime.now(UTC).date() - timedelta(days=5)

    def test_yesterday(self) -> None:
        """Given '어제', returns yesterday."""
        assert _parse_naver_date("어제") == datetime.now(UTC).date() - timedelta(days=1)

    def test_weeks_ago(self) -> None:
        """Given '2주 전', returns 2 weeks ago."""
        assert _parse_naver_date("2주 전") == datetime.now(UTC).date() - timedelta(weeks=2)

    def test_gibberish_returns_none(self) -> None:
        """Given unparseable text, returns None."""
        assert _parse_naver_date("some random text") is None

    def test_empty_string_returns_none(self) -> None:
        """Given empty string, returns None."""
        assert _parse_naver_date("") is None


class TestParseSearchResultsDirect:
    """Tests for static HTML parsing - direct method calls only."""

    def test_one_article_parsed(self) -> None:
        """Given HTML with one news article, _parse_search_results returns one item."""
        html = '<div class="news_wrap api_ani_send"><a class="news_tit" href="http://ex.com/1">Title</a><span class="info">2024.01.15</span><div class="news_dsc">Body</div><a class="info">Naver</a></div>'
        result = NewsCollector._parse_search_results(html, "005930", date(2020, 1, 1))
        assert len(result) == 1
        assert result[0]["title"] == "Title"
        assert result[0]["url"] == "http://ex.com/1"


class TestParseSearchResults:
    """Tests for static HTML parsing."""

    def test_empty_html_returns_empty(self) -> None:
        """Given HTML with no news items, returns empty list."""
        result = NewsCollector._parse_search_results(
            "<html><body></body></html>", "005930", date(2020, 1, 1)
        )
        assert result == []

    def test_parses_single_article(self) -> None:
        """Given HTML with one news item, extracts title, url, date."""
        html = """
        <div class="news_wrap api_ani_send">
            <a class="news_tit" href="http://example.com/a1" title="Title">Title Text</a>
            <span class="info">2024.06.15</span>
            <div class="news_dsc">Body content here</div>
            <a class="info">Naver</a>
        </div>
        """
        result = NewsCollector._parse_search_results(html, "005930", date(2020, 1, 1))

        assert len(result) == 1
        assert result[0]["title"] == "Title Text"
        assert result[0]["url"] == "http://example.com/a1"
