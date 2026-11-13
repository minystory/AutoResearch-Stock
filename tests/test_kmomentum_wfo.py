"""
Tests for src/research/kmomentum_tools.py — K-momentum research tools.

Network is always mocked: load_validation_data is replaced with a
synthetic 2-stock fixture. Real pykrx fetching is integration scope.
"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

import src.research.kmomentum_tools as kmtools
from src.research.kmomentum_tools import KmomentumBacktestTool, KmomentumWfoTool


def _frame(close: np.ndarray, volume: np.ndarray, start: str) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "open": close - 10,
            "high": close + 30,
            "low": close - 30,
            "close": close,
            "volume": volume,
        },
        index=pd.date_range(start=start, periods=len(close), freq="D"),
    )


def _fake_prices() -> tuple[dict[str, pd.DataFrame], dict[date, list[str]]]:
    n = 70
    a_close = np.full(n, 10000.0)
    a_close[60] = 10150.0
    a_close[61:] = np.linspace(10150, 8500, n - 61)
    a_vol = np.full(n, 1_000_000.0)
    a_vol[60] = 5_000_000.0
    prices = {
        "A": _frame(a_close, a_vol, "2026-01-01"),
        "B": _frame(np.full(n, 5000.0), np.full(n, 500_000.0), "2026-01-01"),
    }
    universe = {d.date(): ["A", "B"] for d in prices["A"].index}
    return prices, universe


@pytest.fixture
def mock_validation_data(monkeypatch: pytest.MonkeyPatch) -> None:
    prices, universe = _fake_prices()

    def _fake_load(
        start: str, end: str, _universe: str = "KOSPI", _tickers: list[str] | None = None
    ) -> tuple[dict[str, pd.DataFrame], dict[date, list[str]]]:
        assert start <= end
        return prices, universe

    monkeypatch.setattr(kmtools, "load_validation_data", _fake_load)


@pytest.mark.usefixtures("mock_validation_data")
async def test_backtest_tool_returns_cited_numbers() -> None:
    tool = KmomentumBacktestTool()
    out = await tool.execute(query="strategy=volume_momentum&start=2026-01-01&end=2026-04-30")
    assert "Sharpe" in out and "MDD" in out


@pytest.mark.usefixtures("mock_validation_data")
async def test_backtest_tool_needs_strategy() -> None:
    tool = KmomentumBacktestTool()
    out = await tool.execute(query="start=2026-01-01&end=2026-04-30")
    assert "Error" in out


@pytest.mark.usefixtures("mock_validation_data")
async def test_wfo_tool_reports_folds_or_shortfall() -> None:
    tool = KmomentumWfoTool()
    out = await tool.execute(query="strategy=volume_momentum&start=2026-01-01&end=2026-04-30")
    assert "WFO" in out
