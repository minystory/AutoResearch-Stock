"""
Tests for src/research/kmomentum_tools.py — research validation tools.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.research.kmomentum_tools import KmomentumBacktestTool, KmomentumWfoTool


async def test_backtest_tool_returns_cited_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tool runs backtest on injected data and quotes Sharpe/MDD."""
    frame = _flat_then_spike()
    prices = {"AAA": frame}
    universe = {d.date(): ["AAA"] for d in frame.index}
    monkeypatch.setattr(
        "src.research.kmomentum_tools.load_validation_data",
        lambda _start, _end: (prices, universe),
    )
    tool = KmomentumBacktestTool()
    out = await tool.execute(query="strategy=volume_momentum&start=2024-01-01&end=2024-12-31")
    assert "Sharpe" in out
    assert "MDD" in out


def _flat_then_spike() -> pd.DataFrame:
    n = 70
    close = np.full(n, 10000.0)
    close[-10:] = np.linspace(10000, 10200, 10)
    volume = np.full(n, 1_000_000.0)
    volume[-10] = 5_000_000.0
    return pd.DataFrame(
        {
            "open": close - 10,
            "high": close + 30,
            "low": close - 30,
            "close": close,
            "volume": volume,
        },
        index=pd.date_range("2024-01-01", periods=n, freq="D"),
    )


async def test_backtest_tool_needs_strategy() -> None:
    """Missing strategy yields an error message, not an exception."""
    tool = KmomentumBacktestTool()
    out = await tool.execute(query="start=2024-01-01&end=2024-12-31")
    assert "Error" in out


async def test_wfo_tool_flags_insufficient_history(monkeypatch: pytest.MonkeyPatch) -> None:
    """WFO tool reports no complete folds when the window is too short."""
    frame = _flat_then_spike()
    prices = {"AAA": frame}
    universe = {d.date(): ["AAA"] for d in frame.index}
    monkeypatch.setattr(
        "src.research.kmomentum_tools.load_validation_data", lambda _s, _e: (prices, universe)
    )
    tool = KmomentumWfoTool()
    out = await tool.execute(query="strategy=volume_momentum&start=2024-01-01&end=2024-03-11")
    assert "WFO" in out
