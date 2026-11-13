"""
Tests for src/rule_engine/s003_proxy.py — S-003 paper strategy as backtest signals.

Mirrors trading_engine/scripts/paper_trade.py rules (v1.0, frozen):
entry = not-bear AND r20 > 0 AND r5 <= -5; exit = D20 or -7% stop.
Benchmark here is the universe mean (broad-universe adaptation of the
original 5-symbol mean); documented in the comparison report.
"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.rule_engine.s003_proxy import exit_s003, signal_s003


def _frame(close: np.ndarray, volume: float = 1_000_000.0, start: str = "2024-01-01") -> pd.DataFrame:
    close = np.asarray(close, dtype=float)
    return pd.DataFrame(
        {
            "open": close - 10,
            "high": close + 30,
            "low": close - 30,
            "close": close,
            "volume": np.full(len(close), volume),
        },
        index=pd.date_range(start=start, periods=len(close), freq="D"),
    )


@pytest.fixture
def pullback_df() -> pd.DataFrame:
    """Steady climb then a -6% 5-day pullback; 20-day return stays positive."""
    np.random.seed(11)
    n = 70
    trend = np.linspace(10000, 16000, n) + np.cumsum(np.random.normal(0, 20, n))
    trend = np.maximum(trend, 100)
    trend[-5:] = np.linspace(trend[-6], trend[-6] * 0.94, 5)
    return _frame(trend)


def test_s003_entry_on_pullback(pullback_df: pd.DataFrame) -> None:
    assert signal_s003(pullback_df, bench_ret_20d=0.0) == "BUY"


def test_s003_bear_market_holds(pullback_df: pd.DataFrame) -> None:
    assert signal_s003(pullback_df, bench_ret_20d=-10.0) == "HOLD"


def test_s003_needs_history() -> None:
    short = _frame(np.full(30, 10000.0))
    assert signal_s003(short, bench_ret_20d=0.0) == "HOLD"


def test_s003_d20_exit(pullback_df: pd.DataFrame) -> None:
    entry = pullback_df.index[40].date()
    today = pullback_df.index[60].date()
    assert (today - entry).days >= 20
    assert exit_s003(10000.0, pullback_df, entry, today) == "EXIT"


def test_s003_stop_exit(pullback_df: pd.DataFrame) -> None:
    entry = pullback_df.index[60].date()
    today = pullback_df.index[65].date()
    assert exit_s003(20000.0, pullback_df, entry, today) == "EXIT"


def test_s003_trend_intact_holds() -> None:
    close = np.linspace(9000, 12000, 70)
    df = _frame(close)
    entry = df.index[60].date()
    today = df.index[65].date()
    assert exit_s003(entry_price=8500.0, df=df, entry_date=entry, today=today) == "HOLD"
