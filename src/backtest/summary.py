"""
AutoResearchStock — Summary types and computation helpers for backtest engine.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from src.rule_engine.exit import ExitReason


@dataclass(frozen=True, slots=True)
class TradeRecord:
    """A completed round-trip trade."""

    code: str
    entry_date: date
    exit_date: date
    entry_price: int
    exit_price: int
    exit_reason: ExitReason
    return_pct: float
    profit_krw: int
    mfe_pct: float = 0.0
    mae_pct: float = 0.0


@dataclass(frozen=True, slots=True)
class BacktestSummary:
    """Aggregate backtest metrics."""

    net_return_pct: float
    cagr_pct: float
    max_drawdown_pct: float
    sharpe_ratio: float
    hit_ratio_pct: float
    total_trades: int
    total_profit_krw: int
    total_fees_krw: int
    avg_hold_days: float

    def to_dict(self) -> dict[str, float | int]:
        return {
            "net_return_pct": round(self.net_return_pct, 2),
            "cagr_pct": round(self.cagr_pct, 2),
            "max_drawdown_pct": round(self.max_drawdown_pct, 2),
            "sharpe_ratio": round(self.sharpe_ratio, 2),
            "hit_ratio_pct": round(self.hit_ratio_pct, 1),
            "total_trades": self.total_trades,
            "total_profit_krw": self.total_profit_krw,
            "total_fees_krw": self.total_fees_krw,
            "avg_hold_days": round(self.avg_hold_days, 1),
        }


@dataclass(frozen=True, slots=True)
class BacktestOutput:
    """Complete backtest result."""

    summary: BacktestSummary
    equity_curve: pd.DataFrame
    trades: list[TradeRecord] = field(default_factory=list)


def compute_summary(
    equity: list[float],
    trades: list[TradeRecord],
    dates: list[date],
    starting_capital: int,
    total_fees: int,
) -> BacktestSummary:
    final_equity = equity[-1]
    net_return = (final_equity / starting_capital - 1.0) * 100
    days = (dates[-1] - dates[0]).days or 1
    years = days / 365.25
    cagr = ((final_equity / starting_capital) ** (1.0 / years) - 1.0) * 100

    peak = np.maximum.accumulate(np.array(equity, dtype=float))
    drawdowns = (np.array(equity, dtype=float) - peak) / np.where(peak != 0, peak, 1)
    mdd = float(min(drawdowns) * 100)

    eq_series = pd.Series(equity)
    returns = eq_series.pct_change().dropna()
    sharpe = float(returns.mean() / returns.std() * np.sqrt(252)) if returns.std() > 0 else 0.0

    wins = sum(1 for t in trades if t.profit_krw > 0)
    hit_ratio = (wins / len(trades) * 100) if trades else 0.0
    total_profit = sum(t.profit_krw for t in trades)
    avg_hold = (
        sum((t.exit_date - t.entry_date).days for t in trades) / len(trades)
        if trades else 0.0
    )

    return BacktestSummary(
        net_return_pct=round(net_return, 2),
        cagr_pct=round(cagr, 2),
        max_drawdown_pct=round(mdd, 2),
        sharpe_ratio=round(sharpe, 2),
        hit_ratio_pct=round(hit_ratio, 1),
        total_trades=len(trades),
        total_profit_krw=total_profit,
        total_fees_krw=total_fees,
        avg_hold_days=avg_hold,
    )


def build_equity_curve(dates: list[date], equity: list[float]) -> pd.DataFrame:
    return pd.DataFrame({"date": dates, "equity": equity}).set_index("date")


def empty_output(capital: int) -> BacktestOutput:
    return BacktestOutput(
        summary=BacktestSummary(0.0, 0.0, 0.0, 0.0, 0.0, 0, 0, 0, 0.0),
        equity_curve=pd.DataFrame({
            "date": pd.Series(dtype="datetime64[ns]"),
            "equity": pd.Series(dtype="float64"),
        }),
    )
