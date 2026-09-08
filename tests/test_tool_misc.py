"""Tests for remaining research tools."""
from __future__ import annotations

import pytest
from unittest.mock import AsyncMock, MagicMock

from src.research.tools.backtest_call import BacktestCallTool
from src.research.tools.browser_dart import BrowserDartFetchTool


class TestBacktestCall:
    @pytest.mark.asyncio
    async def test_returns_metrics(self) -> None:
        t = BacktestCallTool()
        r = await t.execute(query="strategy=CCI(9) start=2024-01-01 end=2024-12-31")
        assert "CCI" in r

    @pytest.mark.asyncio
    async def test_empty_returns_error(self) -> None:
        t = BacktestCallTool()
        r = await t.execute(query="")
        assert "Error" in r

    @pytest.mark.asyncio
    async def test_protocol(self) -> None:
        t = BacktestCallTool()
        assert t.name == "backtest_engine_call"


class TestBrowserDart:
    @pytest.mark.asyncio
    async def test_no_api_key_returns_hint(self) -> None:
        t = BrowserDartFetchTool(api_key="")
        r = await t.execute(query="005930")
        assert "API key not configured" in r

    @pytest.mark.asyncio
    async def test_protocol(self) -> None:
        t = BrowserDartFetchTool()
        assert t.name == "browser_dart_fetch"
