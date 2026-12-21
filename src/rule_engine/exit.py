"""
AutoResearchStock — Exit rule engine: 4 exit types with priority ordering.

Exit priority (highest to lowest):
  1. Stop-loss     — CCI(9) < -150 or price < MA20 * 0.93
  2. Take-profit   — CCI(9) > +150 or price > MA20 * 1.07
  3. Time stop     — held more than N days without reaching TP/SL
  4. Trend-exhaust — CCI(9) crosses below +100 after being above; ADX < 20

The highest-priority exit that triggers is returned. If none trigger, return None.
"""
from __future__ import annotations

from datetime import date
from enum import Enum
from typing import NamedTuple

import pandas as pd

from src.indicators.technical import adx, cci


class ExitReason(Enum):
    """Reason for exiting a position, ordered by priority (highest first)."""

    STOP_LOSS = "stop_loss"
    TAKE_PROFIT = "take_profit"
    TIME_STOP = "time_stop"
    TREND_EXHAUST = "trend_exhaust"
    EARLY_FAIL = "early_fail"
    PORTFOLIO_STOP = "portfolio_stop"


class Position(NamedTuple):
    """A currently held position."""

    code: str
    entry_date: date
    entry_price: int
    quantity: int
    current_price: int | None = None


class ExitSignal(NamedTuple):
    """An exit decision with reason and price."""

    reason: ExitReason
    exit_price: int


def evaluate_exit(
    position: Position,
    features: pd.DataFrame,
    hold_limit: int = 20,
    sl_pct: float = 0.03,
    tp_pct: float = 0.10,
    cci_period: int = 9,
    atr_mult_sl: float = 2.0,
    atr_mult_tp: float = 3.0,
    entry_type: str = "OVERSOLD",
    adx_at_entry: float = 0.0,
    days_held: int = 0,
    fixed_sl_only: bool = False,
    trading_bars_time_stop: bool = False,
) -> ExitSignal | None:
    """Evaluate all 4 exit types and return the highest-priority triggered exit.

    Args:
        position: The current held position.
        features: OHLCV DataFrame with at least 60 rows of history.
        hold_limit: Maximum holding days before time-stop exit.
        atr_mult_sl: ATR multiplier for stop-loss distance.
        atr_mult_tp: ATR multiplier for take-profit distance.

    Returns:
        ExitSignal if any exit triggers, None to hold.
    """
    if len(features) < 60:
        return None

    current_price = position.current_price or int(features["close"].iloc[-1])
    entry_price = position.entry_price
    atr_val = _get_atr(features)

    # Priority 1: Stop-loss
    sl = _check_stop_loss(current_price, entry_price, features, atr_val, atr_mult_sl, sl_pct, cci_period, fixed_sl_only)
    if sl is not None:
        return sl

    tp = _check_take_profit(current_price, entry_price, features, atr_val, atr_mult_tp, tp_pct, cci_period)
    if tp is not None:
        return tp

    # Priority 3: Time stop
    ts = _check_time_stop(
        position, features, hold_limit, trading_bars=trading_bars_time_stop
    )
    if ts is not None:
        return ts

    # Priority 4: Trend exhaustion
    te = _check_trend_exhaust(features, cci_period, entry_type, adx_at_entry, days_held)
    if te is not None:
        return te

    return None


# ── Individual exit checks ──────────────────────────────────────────


def _get_atr(features: pd.DataFrame, period: int = 14) -> float | None:
    """Compute ATR from the feature DataFrame."""
    prev_close = features["close"].shift(1)
    tr = pd.concat(
        [
            (features["high"] - features["low"]).abs(),
            (features["high"] - prev_close).abs(),
            (features["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr_series = tr.rolling(window=period, min_periods=period).mean()
    latest = atr_series.iloc[-1]
    return None if pd.isna(latest) else float(latest)


def _check_stop_loss(
    price: int, entry: int, features: pd.DataFrame, atr: float | None, mult: float,
    sl_pct: float = 0.03, cci_period: int = 9,
    fixed_sl_only: bool = False,
) -> ExitSignal | None:
    """Check stop-loss: fixed % primary, ATR + CCI as secondary (unless fixed_sl_only)."""
    pct_stop = int(entry * (1.0 - sl_pct))
    if price <= pct_stop:
        return ExitSignal(ExitReason.STOP_LOSS, price)

    if fixed_sl_only:
        return None

    if atr is not None and atr > 0:
        atr_stop = entry - atr * mult
        if price <= atr_stop:
            return ExitSignal(ExitReason.STOP_LOSS, price)

    cci_vals = cci(features, period=cci_period)
    latest_cci = cci_vals.iloc[-1]
    if not pd.isna(latest_cci) and latest_cci < -150.0:
        return ExitSignal(ExitReason.STOP_LOSS, price)

    return None


def _check_take_profit(
    price: int, entry: int, features: pd.DataFrame, atr: float | None, mult: float,
    tp_pct: float = 0.07, cci_period: int = 9,
) -> ExitSignal | None:
    """Check take-profit: fixed percentage + ATR-based."""
    pct_tp = int(entry * (1.0 + tp_pct))
    if price >= pct_tp:
        return ExitSignal(ExitReason.TAKE_PROFIT, price)

    # ATR-based TP
    if atr is not None and atr > 0:
        atr_tp = entry + atr * mult
        if price >= atr_tp:
            return ExitSignal(ExitReason.TAKE_PROFIT, price)

    # CCI extreme overbought
    cci_vals = cci(features, period=cci_period)
    latest_cci = cci_vals.iloc[-1]
    if not pd.isna(latest_cci) and latest_cci > 150.0:
        return ExitSignal(ExitReason.TAKE_PROFIT, price)

    return None


def _check_time_stop(
    position: Position,
    features: pd.DataFrame,
    hold_limit: int,
    *,
    trading_bars: bool = False,
) -> ExitSignal | None:
    """보유 기간 초과 청산을 판정한다 (기본: 기존 달력일 호환, trading_bars=True: 정규장 일봉 수)."""
    if not isinstance(features.index, pd.DatetimeIndex):
        return None
    if trading_bars:
        idx_norm = pd.to_datetime(features.index).tz_localize(None).normalize()
        bars_held = int((idx_norm > pd.Timestamp(position.entry_date)).sum())
        if bars_held >= hold_limit:
            price = position.current_price or int(features["close"].iloc[-1])
            return ExitSignal(ExitReason.TIME_STOP, price)
        return None

    last_date = features.index[-1]
    if hasattr(last_date, "to_pydatetime"):
        last_date = last_date.to_pydatetime().date()

    days_held = (last_date - position.entry_date).days
    if days_held >= hold_limit:
        price = position.current_price or int(features["close"].iloc[-1])
        return ExitSignal(ExitReason.TIME_STOP, price)

    return None


def _check_trend_exhaust(
    features: pd.DataFrame,
    cci_period: int = 9,
    entry_type: str = "OVERSOLD",
    adx_at_entry: float = 0.0,
    days_held: int = 0,
) -> ExitSignal | None:
    """Check trend exhaustion with entry-type-aware ADX logic.

    OVERSOLD (c1): ADX naturally low → only trigger on real decline (>3pt).
    REVERSAL (c2): stricter — ADX decline + must be below 18.
    3-day minimum hold for TREND_EXHAUST.
    """
    if days_held < 3:
        return None

    cci_vals = cci(features, period=cci_period)
    if len(cci_vals) < 2:
        return None
    prev_cci = cci_vals.iloc[-2]
    curr_cci = cci_vals.iloc[-1]
    if pd.isna(prev_cci) or pd.isna(curr_cci):
        return None

    price = int(features["close"].iloc[-1])

    if prev_cci >= 100.0 > curr_cci:
        return ExitSignal(ExitReason.TREND_EXHAUST, price)

    adx_vals = adx(features, period=14)
    latest_adx = adx_vals.iloc[-1]
    if pd.isna(latest_adx):
        return None

    if entry_type == "OVERSOLD":
        adx_exhausted = (latest_adx < adx_at_entry - 3.0)
    else:
        adx_exhausted = (latest_adx < adx_at_entry - 3.0 and latest_adx < 18.0)

    if adx_exhausted:
        return ExitSignal(ExitReason.TREND_EXHAUST, price)

    return None
