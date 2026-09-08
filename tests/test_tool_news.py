"""
Tests for src.research.tools.news_db — NewsDBSearchTool.
"""
from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.research.tools.news_db import NewsDBSearchTool, _parse_query


@pytest.fixture
def mock_session_maker():
    session = AsyncMock()
    session.execute = AsyncMock()
    result_mock = MagicMock()
    result_mock.scalars.return_value.all.return_value = []
    session.execute.return_value = result_mock
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)

    maker = MagicMock()
    maker.return_value = session
    maker.__aenter__ = AsyncMock(return_value=session)
    maker.__aexit__ = AsyncMock(return_value=None)
    return maker


class TestParseQuery:

    def test_space_separated(self) -> None:
        code, s, e = _parse_query("005930 2024-01-01 2024-06-30")
        assert code == "005930"
        assert s == "2024-01-01"
        assert e == "2024-06-30"

    def test_key_value_format(self) -> None:
        code, s, e = _parse_query("code=005930 start=2024-01-01 end=2024-06-30")
        assert code == "005930"

    def test_no_code(self) -> None:
        code, _, _ = _parse_query("hello world")
        assert code == ""


class TestNewsDBSearchTool:

    @pytest.mark.asyncio
    async def test_no_articles_returns_message(self, mock_session_maker) -> None:
        tool = NewsDBSearchTool(mock_session_maker)
        result = await tool.execute(query="005930 2024-01-01 2024-01-31")
        assert "No news articles found" in result

    @pytest.mark.asyncio
    async def test_missing_code_returns_error(self, mock_session_maker) -> None:
        tool = NewsDBSearchTool(mock_session_maker)
        result = await tool.execute(query="")
        assert "Error" in result

    @pytest.mark.asyncio
    async def test_tool_protocol_compliance(self, mock_session_maker) -> None:
        tool = NewsDBSearchTool(mock_session_maker)
        assert tool.name == "news_db_search"
        assert isinstance(tool.description, str)
        result = await tool.execute(query="005930 2024-01-01 2024-01-01")
        assert isinstance(result, str)
