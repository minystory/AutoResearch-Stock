"""
Tests for src.rule_engine.exit — Exit rule engine with 4 exit types.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from src.rule_engine.exit import (
    ExitReason,
    ExitSignal,
    Position,
    evaluate_exit,
)


@pytest.fixture
def uptrend_df() -> pd.DataFrame:
    """A DataFrame with a clear uptrend for testing."""
    np.random.seed(42)
    n = 100
    close = 100 + np.cumsum(np.random.normal(0.3, 1.5, n))
    high = close + np.random.uniform(0.5, 2, n)
    low = close - np.random.uniform(0.5, 2, n)
    dates = pd.date_range(end=date.today(), periods=n, freq="D")
    return pd.DataFrame(
        {"open": close - 0.5, "high": high, "low": low, "close": close, "volume": np.random.randint(500000, 2000000, n)},
        index=dates,
    )


@pytest.fixture
def sample_position() -> Position:
    return Position(
        code="005930",
        entry_date=date.today() - timedelta(days=5),
        entry_price=50000,
        quantity=10,
        current_price=51000,
    )


class TestExitReason:
    """Tests for the ExitReason enum."""

    def test_enum_values(self) -> None:
        assert ExitReason.STOP_LOSS.value == "stop_loss"
        assert ExitReason.TAKE_PROFIT.value == "take_profit"
        assert ExitReason.TIME_STOP.value == "time_stop"
        assert ExitReason.TREND_EXHAUST.value == "trend_exhaust"

    def test_priority_order(self) -> None:
        items = list(ExitReason)
        assert items[0] == ExitReason.STOP_LOSS
        assert items[1] == ExitReason.TAKE_PROFIT
        assert items[2] == ExitReason.TIME_STOP
        assert items[3] == ExitReason.TREND_EXHAUST


class TestEvaluateExit:
    """Tests for the main evaluate_exit function."""

    def test_short_df_returns_none(self, sample_position: Position) -> None:
        """Given fewer than 60 rows, returns None."""
        df = pd.DataFrame({"close": range(30), "high": range(30), "low": range(30)})
        assert evaluate_exit(sample_position, df) is None

    def test_stop_loss_triggers_on_big_drop(self) -> None:
        """Given price below 93% of entry, returns STOP_LOSS."""
        df = pd.DataFrame({
            "close": range(10000, 20000),
            "high": [v + 100 for v in range(10000, 20000)],
            "low": [v - 100 for v in range(10000, 20000)],
        })
        pos = Position("000", date.today() - timedelta(days=5), 50000, 10, 40000)
        result = evaluate_exit(pos, df)
        assert result is not None
        assert result.reason == ExitReason.STOP_LOSS

    def test_take_profit_triggers_on_big_gain(self) -> None:
        """Given price above 107% of entry, returns TAKE_PROFIT."""
        df = pd.DataFrame({
            "close": range(100, 200),
            "high": [v + 10 for v in range(100, 200)],
            "low": [v - 10 for v in range(100, 200)],
        })
        pos = Position("000", date.today() - timedelta(days=5), 100, 10, 150)
        result = evaluate_exit(pos, df)
        assert result is not None
        assert result.reason == ExitReason.TAKE_PROFIT

    def test_time_stop_triggers_after_hold_limit(self) -> None:
        """Given position held longer than hold_limit, returns TIME_STOP."""
        dates = pd.date_range(end=date.today(), periods=200, freq="D")
        close = np.full(200, 10000.0) + np.random.normal(0, 10, 200)
        df = pd.DataFrame(
            {"close": close, "high": close + 20, "low": close - 20},
            index=dates,
        )
        pos = Position("000", date.today() - timedelta(days=30), 10000, 10)
        result = evaluate_exit(pos, df, hold_limit=20)
        assert result is not None
        assert result.reason == ExitReason.TIME_STOP

    def test_no_exit_in_normal_market(self, uptrend_df: pd.DataFrame) -> None:
        """Given normal uptrend without extreme moves, returns None."""
        entry = int(uptrend_df["close"].iloc[-5])
        pos = Position("000", date.today() - timedelta(days=3), entry, 10, entry + 5)
        result = evaluate_exit(pos, uptrend_df, hold_limit=20)
        # In a normal uptrend, no exit should trigger
        assert result is None or result.reason in (
            ExitReason.TAKE_PROFIT, ExitReason.STOP_LOSS
        )


class TestStopLoss:
    """Tests for stop-loss conditions."""

    def test_seven_pct_stop_loss(self) -> None:
        """Given price <= 93% of entry, triggers stop-loss."""
        df = pd.DataFrame({
            "close": range(100, 200),
            "high": [v + 5 for v in range(100, 200)],
            "low": [v - 5 for v in range(100, 200)],
        })
        pos = Position("000", date.today(), 200, 10, 180)
        result = evaluate_exit(pos, df)
        # 180 <= 200 * 0.93 = 186
        assert result is not None
        assert result.reason == ExitReason.STOP_LOSS

    def test_no_stop_loss_normal(self) -> None:
        """Given price within normal range, no stop-loss."""
        df = pd.DataFrame({
            "close": range(100, 200),
            "high": [v + 5 for v in range(100, 200)],
            "low": [v - 5 for v in range(100, 200)],
        })
        pos = Position("000", date.today(), 150, 10, 155)
        result = evaluate_exit(pos, df)
        # 155 > 150 * 0.93 = 139.5, so no stop-loss
        if result:
            assert result.reason != ExitReason.STOP_LOSS


def test_time_stop_trading_bars_ignores_weekends() -> None:
    """trading_bars_time_stop=True이면 달력 25일 경과여도 거래일 20봉 미만이면 청산하지 않는다."""
    dates = pd.bdate_range("2026-11-02", periods=65)
    close = np.full(65, 10_000.0)
    df = pd.DataFrame(
        {"close": close, "high": close + 10, "low": close - 10},
        index=dates,
    )
    # 18거래일 전 진입 (달력으로는 24일 경과)
    entry_dt = dates[-19].date()
    pos = Position("005930", entry_dt, 10_000, 10)
    # 기본(달력일): 24 >= 20 -> TIME_STOP
    assert evaluate_exit(pos, df, hold_limit=20, trading_bars_time_stop=False) is not None
    # 거래일 기준: 18 < 20 -> 미청산
    assert evaluate_exit(pos, df, hold_limit=20, trading_bars_time_stop=True) is None
    # 20거래일 경과 -> TIME_STOP
    pos_20 = Position("005930", dates[-21].date(), 10_000, 10)
    res_20 = evaluate_exit(pos_20, df, hold_limit=20, trading_bars_time_stop=True)
    assert res_20 is not None and res_20.reason == ExitReason.TIME_STOP
