"""
AutoResearchStock — Walk-Forward Optimization module.

Aligned with project WFO skill (agent_knowledge/shared/skills/walk-forward-optimization)
and Orchestra-FI-Crypto ADR-014 patterns:

  1. Purge Bars — skip N bars between IS and OOS (CPCV concept)
  2. Sliding IS/OOS windows (Anchored WFO)
  3. WFO Efficiency Ratio — OOS Sharpe / IS Sharpe (>0.7 = good)
  4. Dominance Analysis — CV < 0.5 + all OOS CAGR > 0
  5. Extended Metrics — Sortino, Calmar, Profit Factor
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from src.backtest.summary import BacktestOutput, BacktestSummary, TradeRecord, compute_summary


@dataclass(frozen=True, slots=True)
class WfWindow:
    """A single IS/OOS window for Walk-Forward validation."""

    fold: int
    is_start: date
    is_end: date
    oos_start: date
    oos_end: date


@dataclass(frozen=True, slots=True)
class WfFoldResult:
    """Result for one WFO fold."""

    fold: int
    is_sharpe: float
    oos_sharpe: float
    oos_mdd: float
    oos_cagr: float
    oos_net_return: float
    best_params: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ExtendedMetrics:
    """Extended backtest metrics beyond basic summary."""

    sortino_ratio: float
    calmar_ratio: float
    profit_factor: float
    wfo_efficiency: float | None = None
    oos_cv: float | None = None


# ── Walk-Forward Window Generation ──────────────────────────────────


def build_wf_windows(
    all_dates: list[date],
    is_days: int = 365,
    oos_days: int = 90,
    step_days: int = 90,
    purge_days: int = 5,
    min_oos_folds: int = 2,
) -> list[WfWindow]:
    """Build Anchored Walk-Forward windows with purge bars.

    Anchored: IS start fixed at earliest date, IS grows, OOS slides forward.
    Purge: skip `purge_days` between IS end and OOS start (CPCV concept).

    Args:
        all_dates: All available trading dates in ascending order.
        is_days: Minimum IS period in calendar days.
        oos_days: OOS period in calendar days.
        step_days: How far to shift OOS window each fold.
        purge_days: Days to skip between IS and OOS (purge bars).
        min_oos_folds: Minimum number of complete OOS folds required.

    Returns:
        List of WfWindow defining each fold.
    """
    if len(all_dates) < 2:
        return []

    first_date = all_dates[0]
    last_date = all_dates[-1]

    windows: list[WfWindow] = []
    fold = 1
    oos_start = first_date  # will be set in loop

    while True:
        is_end = first_date + pd.Timedelta(days=is_days)
        if oos_start == first_date:
            oos_start = is_end + pd.Timedelta(days=purge_days + 1)

        oos_end = oos_start + pd.Timedelta(days=oos_days - 1)
        oos_end = min(oos_end, last_date)

        # Find closest actual trading dates
        is_start_d = _closest_date(all_dates, first_date)
        is_end_d = _closest_date(all_dates, is_end)
        oos_start_d = _closest_date(all_dates, oos_start)
        oos_end_d = _closest_date(all_dates, oos_end)

        if is_start_d is None or is_end_d is None:
            break
        if oos_start_d is None or oos_end_d is None:
            break
        if oos_start_d >= oos_end_d:
            break

        windows.append(WfWindow(
            fold=fold,
            is_start=is_start_d,
            is_end=is_end_d,
            oos_start=oos_start_d,
            oos_end=oos_end_d,
        ))

        is_days += step_days
        oos_start = oos_end + pd.Timedelta(days=purge_days + 1)
        fold += 1

    if len(windows) < min_oos_folds:
        return []

    return windows


def _closest_date(dates: list[date], target: date) -> date | None:
    """Find closest date in sorted list ≤ target."""
    for d in reversed(dates):
        if d <= target:
            return d
    return dates[0] if dates else None


# ── Extended Metrics ────────────────────────────────────────────────


def compute_extended_metrics(
    equity: list[float],
    trades: list[TradeRecord],
    trading_days: int = 252,
) -> ExtendedMetrics:
    """Compute Sortino, Calmar, and Profit Factor from equity/trades.

    Args:
        equity: Daily equity values.
        trades: List of completed trades.
        trading_days: Trading days per year for annualization.

    Returns:
        ExtendedMetrics with Sortino, Calmar, Profit Factor.
    """
    eq_series = pd.Series(equity)
    returns = eq_series.pct_change().dropna()

    # Sortino: uses downside deviation only (returns < 0)
    downside = returns[returns < 0]
    if len(downside) > 0 and downside.std() > 0:
        sortino = float(returns.mean() / downside.std() * np.sqrt(trading_days))
    else:
        sortino = 99.0 if returns.mean() > 0 else 0.0  # no downside = perfect

    # Calmar: CAGR / |MDD|
    peak = np.maximum.accumulate(np.array(equity, dtype=float))
    drawdowns = (np.array(equity, dtype=float) - peak) / np.where(peak != 0, peak, 1)
    mdd = abs(float(min(drawdowns)))
    final_equity = equity[-1] if equity else 0
    starting = equity[0] if equity else 1
    days = len(equity)
    years = days / trading_days if trading_days > 0 else 1
    cagr = (final_equity / starting) ** (1.0 / years) - 1.0 if starting > 0 else 0.0
    calmar = cagr / mdd if mdd > 0 else 0.0

    # Profit Factor: gross_profit / |gross_loss|
    gross_profit = sum(t.profit_krw for t in trades if t.profit_krw > 0)
    gross_loss = abs(sum(t.profit_krw for t in trades if t.profit_krw < 0))
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float("inf") if gross_profit > 0 else 1.0

    return ExtendedMetrics(
        sortino_ratio=round(sortino, 2),
        calmar_ratio=round(calmar, 2),
        profit_factor=round(profit_factor, 2),
    )


# ── WFO Efficiency ────────────────────────────────────────────────────


def wfo_efficiency_ratio(is_sharpes: list[float], oos_sharpes: list[float]) -> float:
    """Compute WFO Efficiency Ratio = mean(OOS Sharpe) / mean(IS Sharpe).

    From project WFO skill: >0.7 = good, 0.4-0.7 = caution, <0.4 = overfit.
    """
    if not is_sharpes or not oos_sharpes:
        return 0.0
    avg_is = np.mean(is_sharpes)
    avg_oos = np.mean(oos_sharpes)
    if avg_is == 0:
        return 0.0
    return float(avg_oos / avg_is)


def dominance_check(oos_cagrs: list[float], cv_threshold: float = 0.5) -> tuple[bool, float]:
    """Check OOS dominance: all CAGR > 0 AND CV < threshold.

    Args:
        oos_cagrs: OOS CAGR for each fold.
        cv_threshold: Max coefficient of variation for convergence.

    Returns:
        (passed, cv_value)
    """
    if not oos_cagrs:
        return False, 0.0

    all_positive = all(bool(c > 0) for c in oos_cagrs)
    mean_cagr = np.mean(oos_cagrs)
    std_cagr = np.std(oos_cagrs)
    cv = std_cagr / abs(mean_cagr) if mean_cagr != 0 else float("inf")

    return bool(all_positive and cv < cv_threshold), float(cv)
