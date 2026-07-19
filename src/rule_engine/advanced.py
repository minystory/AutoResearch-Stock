"""
AutoResearchStock — Advanced entry/exit conditions.

Multi-Timeframe, Cooldown, and Trailing Stop extensions.
"""
from __future__ import annotations

import pandas as pd
from datetime import date

from src.indicators.technical import ma


# ── Multi-Timeframe Filter ───────────────────────────────────────────

def is_weekly_uptrend(features: pd.DataFrame, ma_period: int = 20) -> bool:
    """Check if weekly trend is up (weekly close > weekly MA).

    Resamples daily OHLCV to weekly and checks the last bar.
    Only allows entries when the higher timeframe is bullish.

    Args:
        features: Daily OHLCV DataFrame with DatetimeIndex.
        ma_period: MA period on weekly bars.

    Returns:
        True if weekly close > weekly MA20 (uptrend).
    """
    if len(features) < ma_period * 5 + 5:
        return True  # Not enough data — allow entry

    weekly = features["close"].resample("W").last()
    if len(weekly) < ma_period + 1:
        return True

    weekly_ma = weekly.rolling(window=ma_period, min_periods=ma_period).mean()
    latest_close = weekly.iloc[-1]
    latest_ma = weekly_ma.iloc[-1]

    if pd.isna(latest_ma):
        return True
    return bool(latest_close > latest_ma)


# ── Re-entry Cooldown ────────────────────────────────────────────────

class CooldownTracker:
    """Track last exit date per stock to enforce re-entry cooldown."""

    def __init__(self, cooldown_days: int = 7) -> None:
        self._cooldown_days = cooldown_days
        self._last_exit: dict[str, date] = {}

    def can_enter(self, code: str, today: date) -> bool:
        """Check if enough time passed since last exit."""
        last = self._last_exit.get(code)
        if last is None:
            return True
        return (today - last).days >= self._cooldown_days

    def record_exit(self, code: str, exit_date: date) -> None:
        self._last_exit[code] = exit_date


# ── Trailing Stop ─────────────────────────────────────────────────────

def compute_trailing_stop(
    features: pd.DataFrame,
    entry_price: int,
    entry_date: pd.Timestamp | None = None,
    atr_mult: float = 3.0,
    atr_period: int = 14,
) -> int | None:
    """Compute the current trailing stop price (ratcheting upward only).

    Trails at `highest_high_since_entry - ATR * mult`.
    Uses entry_price as floor, only tracks post-entry highs.

    Args:
        features: Daily OHLCV with DatetimeIndex.
        entry_price: Entry price for initial ceiling.
        entry_date: Entry bar timestamp for post-entry high tracking.
        atr_mult: ATR multiplier for stop distance.
        atr_period: ATR lookback period.

    Returns:
        Current trailing stop price, or None if insufficient data.
    """
    if len(features) < atr_period + 1:
        return None

    prev_close = features["close"].shift(1)
    tr = pd.concat([
        (features["high"] - features["low"]).abs(),
        (features["high"] - prev_close).abs(),
        (features["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)

    atr = tr.rolling(window=atr_period, min_periods=atr_period).mean()
    latest_atr = atr.iloc[-1]
    if pd.isna(latest_atr) or latest_atr <= 0:
        return None

    # Highest high: start at entry_price, then track post-entry highs
    highest = entry_price
    if entry_date is not None and entry_date in features.index:
        post_entry = features.loc[entry_date:]
        if len(post_entry) > 0:
            post_max = int(post_entry["high"].max())
            highest = max(entry_price, post_max)

    return int(highest - latest_atr * atr_mult)


# ── Weekly ADX Filter (relaxed MTF) ─────────────────────────────────

def is_weekly_trending(
    features: pd.DataFrame,
    adx_period: int = 14,
    adx_threshold: float = 20.0,
) -> bool:
    """Check weekly ADX for trend strength (relaxed MTF).

    Less restrictive than weekly MA filter — allows entries when
    weekly timeframe is trending in any direction, not just bullish.
    """
    from src.indicators.technical import adx

    if len(features) < adx_period * 5 + 10:
        return True

    weekly = features.resample("W").agg({
        "open": "first", "high": "max", "low": "min", "close": "last",
    }).dropna()

    if len(weekly) < adx_period + 2:
        return True

    weekly_adx = adx(weekly, period=adx_period)
    latest = weekly_adx.iloc[-1]
    if pd.isna(latest):
        return True
    return bool(latest > adx_threshold)
