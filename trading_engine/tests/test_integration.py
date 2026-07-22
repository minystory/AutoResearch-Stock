"""통합 검증 테스트.

12_SYSTEM_INTEGRATION.md 근거.
Accounting/Look-ahead/Determinism 검증.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from trading_engine.common import Fill, Side
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.portfolio.portfolio_manager import PortfolioManager

NOW = datetime(2024, 1, 15, 9, 0)


def _bar(price: int = 70000) -> ExecutionBar:
    return ExecutionBar(
        symbol="005930",
        timestamp=NOW,
        open=Decimal(str(price)),
        high=Decimal(str(price + 1000)),
        low=Decimal(str(price - 1000)),
        close=Decimal(str(price)),
        volume=Decimal("100000"),
    )


# ---------------------------------------------------------------------------
# Accounting: equity = cash + market_value (12 §14)
# ---------------------------------------------------------------------------


def test_accounting_invariant() -> None:
    pm = PortfolioManager(Decimal("10000000"))
    sim = ExecutionSimulator()

    # Buy
    order = OrderIntent(order_id="o1", symbol="005930", side=Side.BUY, quantity=Decimal("10"))
    status, fill, _ = sim.execute(order, _bar(70000))
    assert status.name == "FILLED"
    pm.apply_buy(fill)

    prices = {"005930": Decimal("70035")}
    equity = pm.get_equity(prices)
    cash = pm.get_cash()
    market_value = pm.get_total_exposure(prices)

    # Core accounting invariant
    assert abs(equity - (cash + market_value)) < Decimal("1")


# ---------------------------------------------------------------------------
# Determinism: same input → same output (12 §18)
# ---------------------------------------------------------------------------


def test_determinism() -> None:
    bar = _bar(70000)
    order = OrderIntent(order_id="o1", symbol="005930", side=Side.BUY, quantity=Decimal("10"))

    _, f1, _ = ExecutionSimulator().execute(order, bar)
    _, f2, _ = ExecutionSimulator().execute(order, bar)

    assert f1 is not None and f2 is not None
    assert f1.price == f2.price
    assert f1.gross_value == f2.gross_value


# ---------------------------------------------------------------------------
# Cost Model: Gross P&L > Net P&L (12 §15)
# ---------------------------------------------------------------------------


def test_cost_reduces_profit() -> None:
    pm = PortfolioManager(Decimal("10000000"))
    sim = ExecutionSimulator()

    # Buy
    order = OrderIntent(order_id="o1", symbol="005930", side=Side.BUY, quantity=Decimal("10"))
    _, buy_fill, _ = sim.execute(order, _bar(50000))
    pm.apply_buy(buy_fill)

    # Sell
    order2 = OrderIntent(order_id="o2", symbol="005930", side=Side.SELL, quantity=Decimal("10"))
    _, sell_fill, _ = sim.execute(order2, _bar(60000))

    gross = sell_fill.gross_value - buy_fill.gross_value
    net = sell_fill.gross_value - sell_fill.fee - sell_fill.tax - buy_fill.gross_value - buy_fill.fee
    assert gross > net
