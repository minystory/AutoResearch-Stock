"""Performance Analyzer — 백테스트 결과 분석.

07_PERFORMANCE_ANALYZER.md §2~§25 근거.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal

from trading_engine.common import Money


@dataclass
class PerformanceReport:
    total_return_pct: float = 0.0
    total_profit: float = 0.0
    sharpe_ratio: float = 0.0
    max_drawdown_pct: float = 0.0
    win_rate_pct: float = 0.0
    profit_factor: float = 0.0
    expectancy: float = 0.0
    total_trades: int = 0
    avg_win: float = 0.0
    avg_loss: float = 0.0


class PerformanceAnalyzer:
    """성과 분석기. 결과 측정만 수행 (전략 변경 금지)."""

    def analyze(
        self,
        equity_curve: list[float],
        trade_returns: list[float],
    ) -> PerformanceReport:
        n = len(trade_returns)
        if n == 0:
            return PerformanceReport()

        wins = [r for r in trade_returns if r > 0]
        losses = [r for r in trade_returns if r < 0]

        report = PerformanceReport()
        report.total_trades = n
        report.total_return_pct = self._total_return(equity_curve)
        report.max_drawdown_pct = self._max_drawdown(equity_curve)
        report.sharpe_ratio = self._sharpe(equity_curve)
        report.win_rate_pct = len(wins) / n * 100 if n > 0 else 0
        report.avg_win = sum(wins) / len(wins) if wins else 0.0
        report.avg_loss = abs(sum(losses) / len(losses)) if losses else 0.0
        report.profit_factor = self._profit_factor(trade_returns)
        report.expectancy = self._expectancy(report.win_rate_pct / 100, report.avg_win, report.avg_loss)
        return report

    @staticmethod
    def _total_return(equity: list[float]) -> float:
        if not equity or equity[0] == 0:
            return 0.0
        return (equity[-1] / equity[0] - 1) * 100

    @staticmethod
    def _max_drawdown(equity: list[float]) -> float:
        peak = equity[0] if equity else 0.0
        max_dd = 0.0
        for v in equity:
            peak = max(peak, v)
            dd = (v / peak - 1) * 100 if peak > 0 else 0.0
            max_dd = min(max_dd, dd)
        return abs(max_dd)

    @staticmethod
    def _sharpe(equity: list[float]) -> float:
        if len(equity) < 2:
            return 0.0
        returns = [equity[i] / equity[i - 1] - 1 for i in range(1, len(equity))]
        if not returns:
            return 0.0
        mean = sum(returns) / len(returns)
        var = sum((r - mean) ** 2 for r in returns) / len(returns)
        std = math.sqrt(var) if var > 0 else 0.0
        if std == 0:
            return 0.0
        return mean / std * math.sqrt(252)

    @staticmethod
    def _profit_factor(returns: list[float]) -> float:
        gross_profit = sum(r for r in returns if r > 0)
        gross_loss = abs(sum(r for r in returns if r < 0))
        return gross_profit / gross_loss if gross_loss > 0 else float("inf")

    @staticmethod
    def _expectancy(win_rate: float, avg_win: float, avg_loss: float) -> float:
        loss_rate = 1.0 - win_rate
        return win_rate * avg_win - loss_rate * avg_loss
