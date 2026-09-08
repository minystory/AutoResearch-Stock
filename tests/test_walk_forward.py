"""Tests for Walk-Forward Optimization and extended metrics."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from src.backtest.engine import TradeRecord
from src.backtest.summary import BacktestSummary
from src.backtest.walk_forward import (
    ExtendedMetrics,
    build_wf_windows,
    compute_extended_metrics,
    dominance_check,
    wfo_efficiency_ratio,
)
from src.rule_engine.exit import ExitReason


def _make_trade(code: str, profit: int) -> TradeRecord:
    return TradeRecord(code, date(2024, 1, 1), date(2024, 1, 5), 50000, 50000 + profit,
                       ExitReason.STOP_LOSS, 0.0, profit)


class TestBuildWfWindows:

    def test_empty_dates(self) -> None:
        assert build_wf_windows([]) == []

    def test_too_short_dates(self) -> None:
        dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(30)]
        windows = build_wf_windows(dates, is_days=365, min_oos_folds=2)
        assert windows == []

    def test_produces_windows(self) -> None:
        dates = [date(2020, 1, 1) + timedelta(days=i) for i in range(2000)]
        windows = build_wf_windows(dates, is_days=365, oos_days=90, step_days=90, purge_days=5)
        assert len(windows) >= 2
        # IS start is fixed (anchored), IS grows
        for i in range(1, len(windows)):
            assert windows[i].is_start == windows[0].is_start

    def test_purge_bars_present(self) -> None:
        dates = [date(2020, 1, 1) + timedelta(days=i) for i in range(2000)]
        windows = build_wf_windows(dates, is_days=365, oos_days=90, step_days=90, purge_days=10)
        for w in windows:
            gap = (w.oos_start - w.is_end).days
            assert gap > 0


class TestExtendedMetrics:

    def test_sortino_positive_on_gains(self) -> None:
        equity = list(range(1000000, 1100000, 1000))
        trades = [_make_trade("A", 50000), _make_trade("B", 30000)]
        m = compute_extended_metrics(equity, trades)
        assert m.sortino_ratio > 0

    def test_profit_factor_greater_than_one_on_profit(self) -> None:
        equity = list(range(1000000, 1100000, 1000))
        trades = [_make_trade("A", 50000), _make_trade("B", -10000)]
        m = compute_extended_metrics(equity, trades)
        assert m.profit_factor > 1.0

    def test_profit_factor_one_on_no_trades(self) -> None:
        m = compute_extended_metrics([1000000], [])
        assert m.profit_factor == 1.0

    def test_calmar_computed(self) -> None:
        equity = [1000000, 1005000, 1002000, 1010000, 1015000]
        trades = [_make_trade("A", 10000)]
        m = compute_extended_metrics(equity, trades)
        assert isinstance(m.calmar_ratio, float)


class TestWfoEfficiency:

    def test_perfect_efficiency(self) -> None:
        ratio = wfo_efficiency_ratio([1.0, 1.0], [1.0, 1.0])
        assert ratio == 1.0

    def test_zero_is_sharpe(self) -> None:
        ratio = wfo_efficiency_ratio([0.0], [1.0])
        assert ratio == 0.0

    def test_empty_returns_zero(self) -> None:
        assert wfo_efficiency_ratio([], []) == 0.0


class TestDominanceCheck:

    def test_all_positive_passes(self) -> None:
        ok, cv = dominance_check([0.05, 0.03, 0.04])
        assert ok is True
        assert cv < 0.5

    def test_negative_cagr_fails(self) -> None:
        ok, cv = dominance_check([-0.01, 0.03])
        assert ok is False

    def test_high_cv_fails(self) -> None:
        ok, cv = dominance_check([0.50, -0.40, 0.30])
        assert ok is False

    def test_empty_returns_false(self) -> None:
        ok, _ = dominance_check([])
        assert ok is False
