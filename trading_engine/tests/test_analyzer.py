"""Performance Analyzer 테스트."""

import pytest

from trading_engine.evaluation.analyzer import PerformanceAnalyzer


def test_empty() -> None:
    r = PerformanceAnalyzer().analyze([], [])
    assert r.total_trades == 0


def test_all_wins() -> None:
    r = PerformanceAnalyzer().analyze(
        equity_curve=[100, 110, 120],
        trade_returns=[10, 10],
    )
    assert r.win_rate_pct == 100.0
    assert r.profit_factor > 1


def test_all_losses() -> None:
    r = PerformanceAnalyzer().analyze(
        equity_curve=[100, 90, 80],
        trade_returns=[-10, -10],
    )
    assert r.win_rate_pct == 0.0


def test_sharpe_positive() -> None:
    equity = [100.0 + i * 0.1 for i in range(252)]  # Steady uptrend
    r = PerformanceAnalyzer().analyze(equity, [0.1] * 251)
    assert r.sharpe_ratio > 0


def test_max_drawdown() -> None:
    equity = [100, 120, 90, 110]
    r = PerformanceAnalyzer().analyze(equity, [20, -30, 20])
    assert r.max_drawdown_pct == pytest.approx(25.0, abs=0.1)  # (90/120 - 1) * 100 = -25%
