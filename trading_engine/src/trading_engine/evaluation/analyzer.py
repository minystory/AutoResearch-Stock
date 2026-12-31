"""Performance Analyzer — 백테스트 결과 분석.

07_PERFORMANCE_ANALYZER.md §2~§25 근거.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

_MIN_EQUITY_FOR_SHARPE = 3
_MIN_RETURNS_FOR_SHARPE = 2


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
        report.expectancy = self._expectancy(
            report.win_rate_pct / 100, report.avg_win, report.avg_loss
        )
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
        if len(equity) < _MIN_EQUITY_FOR_SHARPE:
            return 0.0
        returns = [equity[i] / equity[i - 1] - 1 for i in range(1, len(equity))]
        if len(returns) < _MIN_RETURNS_FOR_SHARPE:
            return 0.0
        mean = sum(returns) / len(returns)
        var = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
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


def summarize_trades_health(
    trades: Sequence[Any],
    *,
    top_share_warn_pct: float = 25.0,
) -> dict[str, Any]:
    """라운드트립 기준 원화 PF·승률 및 플러스 종목 집중도 경고를 산출한다."""
    if not trades:
        return {
            "roundtrip_count": 0,
            "roundtrip_win_rate_pct": 0.0,
            "krw_profit_factor": 0.0,
            "top_symbol": "",
            "top_symbol_pnl_share_pct": 0.0,
            "top_symbol_concentration_warn": False,
        }
    has_rt = any(getattr(t, "roundtrip_net_pnl", None) is not None for t in trades)
    rt_pnls = (
        [
            float(t.roundtrip_net_pnl)
            for t in trades
            if getattr(t, "roundtrip_net_pnl", None) is not None
        ]
        if has_rt
        else [float(t.net_pnl) for t in trades]
    )
    gross_win = sum(p for p in rt_pnls if p > 0.0)
    gross_loss = abs(sum(p for p in rt_pnls if p < 0.0))
    if gross_loss > 0.0:
        krw_pf = gross_win / gross_loss
    else:
        krw_pf = float("inf") if gross_win > 0.0 else 0.0

    rt_cnt = len(rt_pnls)
    rt_wins = sum(1 for p in rt_pnls if p > 0.0)
    rt_win_rate = (rt_wins / rt_cnt * 100.0) if rt_cnt > 0 else 0.0

    pnl_by_sym: dict[str, float] = {}
    for t in trades:
        sym = str(t.symbol)
        pnl_by_sym[sym] = pnl_by_sym.get(sym, 0.0) + float(t.net_pnl)
    pos_sum = sum(v for v in pnl_by_sym.values() if v > 0.0)
    top_sym, top_pnl = (
        max(pnl_by_sym.items(), key=lambda kv: kv[1]) if pnl_by_sym else ("", 0.0)
    )
    top_share = (top_pnl / pos_sum * 100.0) if (pos_sum > 0.0 and top_pnl > 0.0) else 0.0
    return {
        "roundtrip_count": rt_cnt,
        "roundtrip_win_rate_pct": round(rt_win_rate, 1),
        "krw_profit_factor": krw_pf,
        "top_symbol": top_sym,
        "top_symbol_pnl_share_pct": round(top_share, 1),
        "top_symbol_concentration_warn": bool(top_share > top_share_warn_pct),
    }
