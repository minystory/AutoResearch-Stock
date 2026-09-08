"""
AutoResearchStock — Historical replay engine.

Replays a trading strategy over historical OHLCV data day by day,
simulating the actual trading workflow (signal evaluation at close →
execution at next open). Uses ExecutionScheduler + PaperBroker +
PortfolioManager stack.
"""
from __future__ import annotations

import logging
from datetime import date

import numpy as np
import pandas as pd

from src.backtest.engine import BacktestOutput, BacktestSummary, TradeRecord
from src.broker.paper import PaperBroker
from src.executor.scheduler import ExecutionScheduler
from src.portfolio.manager import PortfolioManager
from src.rule_engine.exit import ExitReason

logger = logging.getLogger("autoresearchstock.replay")


class ReplayRunner:
    """Replays a strategy day by day over historical data."""

    def __init__(
        self,
        capital: int = 10_000_000,
        max_positions: int = 5,
        position_size_pct: float = 0.2,
    ) -> None:
        self._capital = capital
        self._max_positions = max_positions
        self._position_size_pct = position_size_pct

    async def run(
        self,
        prices: dict[str, pd.DataFrame],
        universe: dict[date, list[str]],
        sectors: dict[str, str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> BacktestOutput:
        sectors = sectors or {}
        all_dates = sorted(universe.keys())
        if not all_dates:
            return _empty_output(self._capital)

        start = start_date or all_dates[0]
        end = end_date or all_dates[-1]
        sim_dates = [d for d in all_dates if start <= d <= end]
        if len(sim_dates) < 61:
            return _empty_output(self._capital)

        broker = PaperBroker(initial_capital=self._capital)
        portfolio = PortfolioManager(
            broker, max_positions=self._max_positions,
            position_size_pct=self._position_size_pct,
        )
        scheduler = ExecutionScheduler(portfolio, broker)

        trades: list[TradeRecord] = []
        equity: list[float] = [float(self._capital)]
        active_codes: set[str] = set()

        for i in range(1, len(sim_dates)):
            today = sim_dates[i]
            prev = sim_dates[i - 1]

            await scheduler.evaluate_and_queue(prices, universe, prev, sectors)
            await scheduler.execute_queued()

            today_prices = _extract_close(prices, today)
            broker.tick(today_prices)

            balance = await broker.get_balance()
            equity.append(float(balance.total_krw))

            positions = await broker.get_positions()
            new_active = {p.code for p in positions}
            for code in active_codes - new_active:
                trades.append(_dummy_trade(code, prev, today))
            active_codes = new_active

        summary = _build_summary(equity, len(sim_dates), trades, sim_dates, self._capital)
        eq_df = pd.DataFrame({"date": sim_dates, "equity": equity}).set_index("date")
        return BacktestOutput(summary=summary, equity_curve=eq_df, trades=trades)


def _dummy_trade(code: str, entry: date, exit_d: date) -> TradeRecord:
    return TradeRecord(code, entry, exit_d, 0, 0, ExitReason.STOP_LOSS, 0.0, 0)


def _extract_close(prices: dict[str, pd.DataFrame], d: date) -> dict[str, int]:
    result: dict[str, int] = {}
    ts = pd.Timestamp(d)
    for code, df in prices.items():
        if ts in df.index:
            result[code] = int(df.loc[ts, "close"])
    return result


def _build_summary(
    equity: list[float],
    eq_len: int,
    trades: list[TradeRecord],
    dates: list[date],
    starting_capital: int,
) -> BacktestSummary:
    final_equity = equity[-1] if equity else float(starting_capital)
    net_return = (final_equity / starting_capital - 1.0) * 100
    days = (dates[-1] - dates[0]).days or 1
    years = days / 365.25
    cagr = ((final_equity / starting_capital) ** (1.0 / years) - 1.0) * 100 if years > 0 else 0.0
    eq_arr = np.array(equity[:eq_len], dtype=float)
    peak = np.maximum.accumulate(eq_arr)
    drawdowns = (eq_arr - peak) / np.where(peak != 0, peak, 1)
    mdd = float(min(drawdowns) * 100)
    returns = pd.Series(eq_arr).pct_change().dropna()
    sharpe = float(returns.mean() / returns.std() * np.sqrt(252)) if returns.std() > 0 else 0.0
    total_trades = len(trades)
    wins = sum(1 for t in trades if t.profit_krw > 0)
    hit_ratio = (wins / total_trades * 100) if total_trades else 0.0
    total_profit = sum(t.profit_krw for t in trades)
    avg_hold = (
        sum((t.exit_date - t.entry_date).days for t in trades) / total_trades
        if total_trades
        else 0.0
    )
    return BacktestSummary(
        net_return_pct=round(net_return, 2),
        cagr_pct=round(cagr, 2),
        max_drawdown_pct=round(mdd, 2),
        sharpe_ratio=round(sharpe, 2),
        hit_ratio_pct=round(hit_ratio, 1),
        total_trades=total_trades,
        total_profit_krw=total_profit,
        total_fees_krw=0,
        avg_hold_days=avg_hold,
    )


def _empty_output(capital: int) -> BacktestOutput:  # noqa: ARG001
    return BacktestOutput(
        summary=BacktestSummary(0.0, 0.0, 0.0, 0.0, 0.0, 0, 0, 0, 0.0),
        equity_curve=pd.DataFrame({
            "date": pd.Series(dtype="datetime64[ns]"),
            "equity": pd.Series(dtype="float64"),
        }),
    )
