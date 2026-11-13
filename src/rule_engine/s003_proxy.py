"""
AutoResearchStock — S-003 paper strategy as backtest signals.

Mirrors trading_engine/scripts/paper_trade.py (S-003 Deep Pullback
Recovery v1.0, frozen) plus the merged -7% stop-loss:
  entry: not-bear AND r20 > 0 AND 5-day pullback <= -5%
  exit:  D20 time stop OR fixed -7% close stop (no ATR — S-003 has none)

Differences vs live S-003 (documented in the comparison report):
- Benchmark is the universe mean here, not the fixed 5-symbol mean.
- Position sizing is the engine default, not fixed 10 shares.
"""
from __future__ import annotations

from datetime import date

import pandas as pd

MIN_HISTORY_BARS = 60
BEAR_BENCHMARK_RET = -5.0
ENTRY_R20_MIN = 0.0
ENTRY_R5_MAX = -5.0
STOP_LOSS_PCT = 0.07
HOLD_TRADING_DAYS = 20


def _close(df: pd.DataFrame) -> float:
    return float(df["close"].iloc[-1])


def signal_s003(df: pd.DataFrame, bench_ret_20d: float) -> str:
    """S-003 entry on a single symbol's history plus universe benchmark return.

    Returns are in percent, matching trading_engine/scripts/paper_trade.py.
    """
    if len(df) < MIN_HISTORY_BARS or pd.isna(bench_ret_20d):
        return "HOLD"
    if bench_ret_20d <= BEAR_BENCHMARK_RET:
        return "HOLD"
    close = df["close"]
    r20 = (close.iloc[-1] / close.iloc[-21] - 1.0) * 100.0
    r5 = (close.iloc[-1] / close.iloc[-6] - 1.0) * 100.0
    if r20 > ENTRY_R20_MIN and r5 <= ENTRY_R5_MAX:
        return "BUY"
    return "HOLD"


def _trading_days_between(df: pd.DataFrame, entry_date: date, today: date) -> int | None:
    """Number of bar indices spanned by [entry_date, today]; None if absent."""
    try:
        start = int(df.index.get_loc(pd.Timestamp(entry_date)))
        end = int(df.index.get_loc(pd.Timestamp(today)))
    except KeyError:
        return None
    return end - start


def exit_s003(entry_price: float, df: pd.DataFrame, entry_date: date, today: date) -> str:
    """S-003 exit: D20 time stop or fixed -7% close stop."""
    bars_held = _trading_days_between(df, entry_date, today)
    if bars_held is None:
        return "HOLD"
    if bars_held >= HOLD_TRADING_DAYS:
        return "EXIT"
    if _close(df) <= entry_price * (1.0 - STOP_LOSS_PCT):
        return "EXIT"
    return "HOLD"
