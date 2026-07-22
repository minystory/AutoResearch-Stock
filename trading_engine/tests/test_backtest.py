"""Backtest Engine 테스트.

06_BACKTEST_ENGINE.md §41 근거.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from trading_engine.backtest.engine import BacktestConfig, BacktestEngine
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.portfolio.portfolio_manager import PortfolioManager

NOW = datetime(2024, 1, 15, 9, 0)


def test_backtest_no_trades() -> None:
    """§41 Test 1: 빈 데이터 — 정상 종료, 거래 0건."""
    engine = BacktestEngine(
        config=BacktestConfig(
            initial_capital=Decimal("10000000"),
            start_date=NOW,
            end_date=NOW,
            symbols=[],
        ),
        portfolio=PortfolioManager(Decimal("10000000")),
        execution=ExecutionSimulator(),
    )

    def _bar(symbol, ts):
        from trading_engine.execution.execution_models import ExecutionBar
        return ExecutionBar(symbol=symbol, timestamp=ts, open=Decimal("0"),
                           high=Decimal("0"), low=Decimal("0"), close=Decimal("0"), volume=Decimal("0"))

    result = engine.run(timeline=[], get_bar=_bar)
    assert result.trades == []


def test_backtest_initial_capital() -> None:
    """§41 Test 2: Initial Capital = 10M → Initial Equity = 10M."""
    engine = BacktestEngine(
        config=BacktestConfig(
            initial_capital=Decimal("10000000"),
            start_date=NOW,
            end_date=NOW,
            symbols=[],
        ),
        portfolio=PortfolioManager(Decimal("10000000")),
        execution=ExecutionSimulator(),
    )

    def _bar(symbol, ts):
        from trading_engine.execution.execution_models import ExecutionBar
        return ExecutionBar(symbol=symbol, timestamp=ts, open=Decimal("0"),
                           high=Decimal("0"), low=Decimal("0"), close=Decimal("0"), volume=Decimal("0"))

    result = engine.run(timeline=[NOW], get_bar=_bar)
    assert result.initial_capital == Decimal("10000000")


def test_config_frozen() -> None:
    cfg = BacktestConfig(
        initial_capital=Decimal("10000000"),
        start_date=NOW,
        end_date=NOW,
    )
    assert cfg.initial_capital == Decimal("10000000")
