"""Tests for src.research.tools.fundamental_db."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.research.tools.fundamental_db import FundamentalDBQueryTool


@pytest.fixture
def mock_session_maker():
    s = AsyncMock()
    r = MagicMock()
    r.scalars.return_value.all.return_value = []
    s.execute = AsyncMock(return_value=r)
    s.__aenter__ = AsyncMock(return_value=s)
    s.__aexit__ = AsyncMock(return_value=None)
    m = MagicMock()
    m.return_value = s
    m.__aenter__ = AsyncMock(return_value=s)
    m.__aexit__ = AsyncMock(return_value=None)
    return m


class TestFundamentalDBQuery:

    @pytest.mark.asyncio
    async def test_no_data_returns_message(self, mock_session_maker) -> None:
        tool = FundamentalDBQueryTool(mock_session_maker)
        r = await tool.execute(query="005930")
        assert "No fundamental data" in r

    @pytest.mark.asyncio
    async def test_missing_code_returns_error(self, mock_session_maker) -> None:
        tool = FundamentalDBQueryTool(mock_session_maker)
        r = await tool.execute(query="")
        assert "Error" in r

    @pytest.mark.asyncio
    async def test_tool_protocol(self, mock_session_maker) -> None:
        tool = FundamentalDBQueryTool(mock_session_maker)
        assert tool.name == "fundamental_db_query"
        r = await tool.execute(query="005930 2024")
        assert isinstance(r, str)
