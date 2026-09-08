"""Tests for src.research.tools.web_search."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.research.tools.web_search import WebSearchTool


@pytest.fixture
def tool() -> WebSearchTool:
    return WebSearchTool()


class TestWebSearch:

    @pytest.mark.asyncio
    async def test_empty_query_returns_error(self, tool: WebSearchTool) -> None:
        r = await tool.execute(query="")
        assert "Error" in r

    @pytest.mark.asyncio
    async def test_search_returns_results(self, tool: WebSearchTool) -> None:
        html = """<html><body>
        <div class="result__body">
            <span class="result__title">Title 1</span>
            <span class="result__snippet">Snippet 1</span>
        </div>
        </body></html>"""
        mock_resp = MagicMock()
        mock_resp.text = html
        mock_resp.raise_for_status = MagicMock()
        tool._http.get = AsyncMock(return_value=mock_resp)

        r = await tool.execute(query="삼성전자")
        assert "Title 1" in r

    @pytest.mark.asyncio
    async def test_http_error_returns_message(self, tool: WebSearchTool) -> None:
        import httpx
        tool._http.get = AsyncMock(side_effect=httpx.ConnectError("timeout"))
        r = await tool.execute(query="test")
        assert "Search failed" in r or "Error" in r

    @pytest.mark.asyncio
    async def test_tool_protocol(self, tool: WebSearchTool) -> None:
        assert tool.name == "web_search"
        assert isinstance(tool.description, str)
