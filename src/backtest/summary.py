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
    profit_factor: float = 0.0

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
            "profit_factor": round(self.profit_factor, 2),
        }


@dataclass(frozen=True, slots=True)
class BacktestOutput:
    """Complete backtest result."""

    summary: BacktestSummary
    equity_curve: pd.DataFrame
    trades: list[TradeRecord] = field(default_factory=list)
    invested: tuple[float, ...] = ()
    diagnostics: dict[str, int] = field(default_factory=dict)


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
    gross_profit = sum(t.profit_krw for t in trades if t.profit_krw > 0)
    gross_loss = sum(-t.profit_krw for t in trades if t.profit_krw < 0)
    # Undefined (no losing trades) collapses to 0.0 to stay JSON-safe.
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else 0.0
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
        profit_factor=profit_factor,
    )


def build_equity_curve(dates: list[date], equity: list[float]) -> pd.DataFrame:
    return pd.DataFrame({"date": dates, "equity": equity}).set_index("date")


def regime_split_summary(
    trades: list[TradeRecord], market: pd.Series
) -> dict[str, dict[str, float | int]]:
    """Split trade P&L by market regime at entry (above/below 200-day MA).

    `market` is a DatetimeIndex close series (e.g. universe mean or index).
    Trades whose entry date has no 200-day history fall into "unknown".
    """
    ma200 = market.rolling(window=200, min_periods=200).mean()
    buckets: dict[str, list[TradeRecord]] = {"above_200ma": [], "below_200ma": [], "unknown": []}
    for trade in trades:
        ts = pd.Timestamp(trade.entry_date)
        try:
            price = float(market.loc[ts])
            ma = float(ma200.loc[ts])
        except KeyError:
            buckets["unknown"].append(trade)
            continue
        if pd.isna(ma):
            buckets["unknown"].append(trade)
        elif price >= ma:
            buckets["above_200ma"].append(trade)
        else:
            buckets["below_200ma"].append(trade)
    out: dict[str, dict[str, float | int]] = {}
    for key, bucket in buckets.items():
        wins = sum(1 for t in bucket if t.profit_krw > 0)
        out[key] = {
            "trades": len(bucket),
            "net_krw": sum(t.profit_krw for t in bucket),
            "win_rate_pct": round(100 * wins / len(bucket), 1) if bucket else 0.0,
        }
    return out


def empty_output(capital: int) -> BacktestOutput:
    return BacktestOutput(
        summary=BacktestSummary(0.0, 0.0, 0.0, 0.0, 0.0, 0, 0, 0, 0.0),
        equity_curve=pd.DataFrame({
            "date": pd.Series(dtype="datetime64[ns]"),
            "equity": pd.Series(dtype="float64"),
        }),
    )
