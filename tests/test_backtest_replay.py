"""
Tests for src.backtest.replay — ReplayRunner.
"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.backtest.replay import ReplayRunner


@pytest.fixture
def flat_data() -> tuple:
    dates = pd.date_range(start="2024-01-01", periods=100, freq="D")
    df = pd.DataFrame(
        {"open": 50000, "high": 51000, "low": 49000, "close": 50000, "volume": 1000000},
        index=dates,
    )
    universe = {d.date(): ["005930"] for d in dates}
    return {"005930": df}, universe


class TestReplayRunner:

    @pytest.mark.asyncio
    async def test_empty_universe(self) -> None:
        runner = ReplayRunner()
        output = await runner.run({}, {})
        assert output.summary.total_trades == 0

    @pytest.mark.asyncio
    async def test_flat_market_completes(self, flat_data: tuple) -> None:
        prices, universe = flat_data
        runner = ReplayRunner(capital=10_000_000)
        output = await runner.run(prices, universe)
        assert output.summary.total_trades == 0

    @pytest.mark.asyncio
    async def test_returns_equity_curve(self, flat_data: tuple) -> None:
        prices, universe = flat_data
        runner = ReplayRunner()
        output = await runner.run(prices, universe)
        assert "equity" in output.equity_curve.columns
