"""
AutoResearchStock — K-Momentum regime ensemble.

Operationalizes the proposal's regime activation table (§8-③) on top of
the four standalone strategy modules. The market regime is derived from an
equal-weight synthetic index built from the traded universe, and is always
evaluated with data up to the decision day (no look-ahead).

Regime mapping (ADR-033: AVWAP deferred as an enhancement target,
not active in the ensemble until revalidated):
  BULLISH_TREND, ADX-normalized strength >= 0.5 -> growth, vcp
  BULLISH_TREND, strength < 0.5                 -> cash
  TRANSITION                                    -> volume_momentum
  RANGE                                         -> vcp
  BEARISH_TREND                                 -> (no new entries)
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date

import numpy as np
import pandas as pd

from src.regime.detector import Regime, compute_metrics, detect_regime

REGIME_LOOKBACK = 160
MIN_REGIME_BARS = 60
STRONG_TREND_THRESHOLD = 0.5  # ADX ~20 under the detector's /40 normalization


def build_market_index(prices: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Equal-weight synthetic index OHLC from member daily returns.

    Each member's open/high/low/close is expressed relative to its own
    previous close, averaged cross-sectionally, then chained from 1,000.
    """
    parts: dict[str, dict[str, pd.Series]] = {
        "open": {},
        "high": {},
        "low": {},
        "close": {},
    }
    for code, df in prices.items():
        prev = df["close"].shift(1)
        valid = prev > 0
        for col, bucket in parts.items():
            bucket[code] = (df[col] / prev - 1.0).where(valid)
    frame = pd.DataFrame(
        {col: pd.DataFrame(series).mean(axis=1, skipna=True) for col, series in parts.items()}
    ).sort_index()
    frame = frame.dropna(subset=["close"])
    if frame.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    prev_close = (1.0 + frame["close"]).cumprod().shift(1).fillna(1.0) * 1000.0
    close = prev_close * (1.0 + frame["close"])
    open_ = prev_close * (1.0 + frame["open"])
    high = prev_close * (1.0 + frame["high"])
    low = prev_close * (1.0 + frame["low"])
    return pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum.reduce([open_, close, high]),
            "low": np.minimum.reduce([open_, close, low]),
            "close": close,
            "volume": 1.0,
        }
    )


def regime_history(
    index: pd.DataFrame, dates: Iterable[date]
) -> dict[date, tuple[str, float]]:
    """Regime and trend strength for each date using data up to that date."""
    out: dict[date, tuple[str, float]] = {}
    for day in dates:
        window = index.loc[: pd.Timestamp(day)].iloc[-REGIME_LOOKBACK:]
        if len(window) < MIN_REGIME_BARS:
            out[day] = (Regime.RANGE.value, 0.0)
            continue
        metrics = compute_metrics(window)
        out[day] = (
            detect_regime(window).value,
            float(metrics.get("trend_strength", 0.0)),
        )
    return out


def active_strategies(regime: str, trend_strength: float) -> tuple[str, ...]:
    """Strategies enabled under the regime table (AVWAP excluded, ADR-033)."""
    if regime == Regime.BULLISH_TREND.value:
        if trend_strength >= STRONG_TREND_THRESHOLD:
            return ("growth", "vcp")
        return ()
    if regime == Regime.TRANSITION.value:
        return ("volume_momentum",)
    if regime == Regime.RANGE.value:
        return ("vcp",)
    return ()
