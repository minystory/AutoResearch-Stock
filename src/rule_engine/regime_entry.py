"""
AutoResearchStock — Regime-aware entry strategy.

Regime-specific entry logic:
  BULLISH_TREND  → Pullback Continuation (EMA pullback + reversal)
  RANGE          → Mean Reversion (band touch + oversold)
  BEARISH_TREND  → No Trade
  TRANSITION     → Reversal confirmation (CCI cross-up + structure)
"""
from __future__ import annotations

import pandas as pd

from src.regime.state import MarketState
from src.indicators.technical import cci, ma, rsi


def classify_regime(state: MarketState) -> str:
    """Map continuous state to regime label."""
    if state.trend_direction > 0.55:
        return "BULLISH"
    if state.trend_direction < 0.45:
        return "BEARISH"
    if state.trend_strength < 0.3:
        return "RANGE"
    return "TRANSITION"


def evaluate_regime_entry(features: pd.DataFrame, state: MarketState) -> bool:
    """Evaluate entry based on current market regime.

    Returns True if entry conditions are met for the detected regime.
    """
    regime = classify_regime(state)

    if regime == "BEARISH":
        return False

    if regime == "BULLISH":
        return _entry_bullish_pullback(features)

    if regime == "RANGE":
        return _entry_range_mean_reversion(features)

    return _entry_transition_reversal(features)


# ── Regime-specific entry functions ──────────────────────────────────


def _entry_bullish_pullback(features: pd.DataFrame) -> bool:
    """Bullish pullback: price pulls back to EMA20, RSI recovers from 40-50.

    Entry when: price near EMA20, RSI recovering, volume confirming.
    """
    ema20 = ma(features, period=20)
    rsi_vals = rsi(features, period=14)

    latest_close = features["close"].iloc[-1]
    latest_ema = ema20.iloc[-1]
    latest_rsi = rsi_vals.iloc[-1]
    prev_rsi = rsi_vals.iloc[-2] if len(rsi_vals) >= 2 else latest_rsi

    if pd.isna(latest_ema) or pd.isna(latest_rsi):
        return False

    # Price near or just above EMA20 (within +3%)
    near_ema = 0.97 <= latest_close / latest_ema <= 1.03

    # RSI recovering from 35-50 zone
    rsi_recovering = 35 <= prev_rsi <= 50 and latest_rsi > prev_rsi

    # Volume above 20-day average
    vol_ma = features["volume"].rolling(20).mean()
    vol_ok = features["volume"].iloc[-1] > vol_ma.iloc[-1] * 0.8

    return bool(near_ema and rsi_recovering and vol_ok)


def _entry_range_mean_reversion(features: pd.DataFrame) -> bool:
    """Range mean reversion: CCI oversold at range bottom.

    Entry when: CCI < -100, price near recent lows.
    """
    cci_vals = cci(features, period=9)
    latest_cci = cci_vals.iloc[-1]

    if pd.isna(latest_cci):
        return False

    cci_oversold = latest_cci < -100

    # Price near 20-day low (range bottom)
    recent_low = features["low"].rolling(20).min()
    near_low = features["low"].iloc[-1] <= recent_low.iloc[-1] * 1.02

    return bool(cci_oversold and near_low)


def _entry_transition_reversal(features: pd.DataFrame) -> bool:
    """Transition reversal: CCI crossing up from oversold.

    Entry when: CCI crosses above -100, price above EMA20.
    """
    cci_vals = cci(features, period=14)
    ema20 = ma(features, period=20)

    if len(cci_vals) < 2:
        return False

    prev_cci = cci_vals.iloc[-2]
    curr_cci = cci_vals.iloc[-1]
    latest_ema = ema20.iloc[-1]
    latest_close = features["close"].iloc[-1]

    if pd.isna(prev_cci) or pd.isna(curr_cci) or pd.isna(latest_ema):
        return False

    cci_cross_up = prev_cci < -100 <= curr_cci
    above_ema = latest_close > latest_ema

    return bool(cci_cross_up and above_ema)
