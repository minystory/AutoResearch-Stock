"""
AutoResearchStock — Continuous Market State + ATR Adaptive Parameters.

Replaces binary regime classification with continuous state estimation.
Architecture per user design:

  7 Metrics → Continuous State Vector → Signal Scoring
                                      → ATR Adaptive Parameters
                                      → HMM Transition Risk (Phase 3)
                                      → Rule Engine

Key principles:
  - No regime label blocks entry — continuous scores adjust parameters
  - ATR Ratio drives risk/parameter adaptation
  - Position size = Risk Budget / Stop Distance
  - Hard thresholds replaced with smooth interpolation
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.indicators.technical import adx, atr, cci, ma, rsi

# ATR(14) plus a 20-value ATR average: the ratio is fully determined by
# the trailing 33 bars, so callers may pass a short suffix.
ATR_RATIO_BARS = 34
ATR_AVG_WINDOW = 20


def atr_ratio_of(df: pd.DataFrame) -> float:
    """Current ATR(14) divided by its trailing 20-value mean (>= 0.3)."""
    atr_vals = atr(df, period=14)
    if pd.isna(atr_vals.iloc[-1]) or len(atr_vals) < ATR_AVG_WINDOW:
        return 1.0
    atr_now = float(atr_vals.iloc[-1])
    atr_avg = float(atr_vals.iloc[-ATR_AVG_WINDOW:].mean())
    return max(atr_now / atr_avg, 0.3) if atr_avg > 0 else 1.0


def position_scale_of(atr_ratio: float) -> float:
    """Risk-parity position scale: 1 / ATR ratio, clipped to [0.2, 2.0]."""
    return float(round(np.clip(1.0 / atr_ratio, 0.2, 2.0), 2))


# ── Continuous Market State (§Layer 1) ───────────────────────────────


class MarketState:
    """7-axis continuous market state vector (no classification)."""

    __slots__ = (
        "trend_direction", "trend_strength", "momentum",
        "atr_ratio", "participation", "rsi_val", "volatility",
    )

    def __init__(self, features: pd.DataFrame):
        self._compute(features)

    def _compute(self, df: pd.DataFrame) -> None:
        if len(df) < 60:
            self._defaults()
            return

        close = df["close"]
        ma20 = ma(df, period=20).iloc[-1]
        ma60 = ma(df, period=60).iloc[-1]

        # Trend Direction: price vs MA60 (0=strong bear, 0.5=neutral, 1=strong bull)
        self.trend_direction = 0.5
        if not pd.isna(ma20) and not pd.isna(ma60) and close.iloc[-1] > 0:
            self.trend_direction = float(np.clip(
                0.5 + 0.5 * np.tanh((float(close.iloc[-1]) / float(ma60) - 1.0) * 3),
                0.0, 1.0
            ))

        # Trend Strength: ADX normalized (0=no trend, 1=very strong)
        adx_vals = adx(df, period=14)
        self.trend_strength = float(np.clip(
            float(adx_vals.iloc[-1]) / 40.0, 0.0, 1.0
        )) if not pd.isna(adx_vals.iloc[-1]) else 0.3

        # Momentum: CCI(14) → sigmoid (0=extreme bear, 0.5=neutral, 1=extreme bull)
        cci_vals = cci(df, period=14)
        cci_val = float(cci_vals.iloc[-1]) if not pd.isna(cci_vals.iloc[-1]) else 0.0
        self.momentum = float(1.0 / (1.0 + np.exp(-cci_val / 100.0)))

        # ATR Ratio: current ATR(14) / 20-day avg ATR (core adaptation variable)
        atr_vals = atr(df, period=14)
        self.atr_ratio = atr_ratio_of(df)

        # Volatility: ATR/close ratio
        self.volatility = 0.3
        if not pd.isna(atr_vals.iloc[-1]) and close.iloc[-1] > 0:
            self.volatility = float(np.clip(
                float(atr_vals.iloc[-1]) / float(close.iloc[-1]) * 50, 0.0, 1.0
            ))

        # Participation: volume trend (0=declining, 0.5=flat, 1=surging)
        vol_ma20 = df["volume"].rolling(20).mean()
        vol_ma60 = df["volume"].rolling(60).mean()
        self.participation = 0.5
        if not pd.isna(vol_ma20.iloc[-1]) and not pd.isna(vol_ma60.iloc[-1]) and vol_ma60.iloc[-1] > 0:
            self.participation = float(np.clip(
                0.5 + 0.5 * np.tanh((float(vol_ma20.iloc[-1]) / float(vol_ma60.iloc[-1]) - 1.0) * 2),
                0.0, 1.0
            ))

        # RSI normalized
        rsi_vals = rsi(df, period=14)
        self.rsi_val = float(rsi_vals.iloc[-1]) / 100.0 if not pd.isna(rsi_vals.iloc[-1]) else 0.5

    def _defaults(self) -> None:
        self.trend_direction = 0.5
        self.trend_strength = 0.3
        self.momentum = 0.5
        self.atr_ratio = 1.0
        self.volatility = 0.3
        self.participation = 0.5
        self.rsi_val = 0.5

    def to_dict(self) -> dict[str, float]:
        return {
            "trend_direction": round(self.trend_direction, 3),
            "trend_strength": round(self.trend_strength, 3),
            "momentum": round(self.momentum, 3),
            "atr_ratio": round(self.atr_ratio, 3),
            "volatility": round(self.volatility, 3),
            "participation": round(self.participation, 3),
            "rsi": round(self.rsi_val, 3),
        }


# ── ATR Adaptive Parameters (§Layer 2) ──────────────────────────────


def adapt_parameters(state: MarketState) -> dict[str, object]:
    """Compute strategy parameters from continuous market state.

    Uses smooth interpolation — no hard thresholds, no jumps.

    Core: CCI period varies inversely with ATR ratio (higher vol → shorter period)
          Position sizing via Risk Budget / Stop Distance
    """
    atr_r = state.atr_ratio

    # CCI period: shorter in high vol, longer in low vol
    # clip(round(9 / atr_ratio), 5, 20)
    cci_period = int(np.clip(round(9.0 / atr_r), 5, 20))

    # Stop distance: wider base to survive KOSPI daily noise (1.5-3% daily ATR)
    # min 5% in low vol, up to 12% in high vol
    sl_pct = round(np.clip(0.05 * atr_r, 0.03, 0.12), 3)

    # Take profit: wider in high vol
    tp_pct = round(np.clip(0.10 * atr_r, 0.07, 0.25), 3)

    # Hold limit: shorter in high vol (faster exits)
    hold_limit = int(np.clip(round(20.0 / atr_r), 5, 30))

    # Trailing ATR multiplier: wider in high vol
    trailing_mult = round(np.clip(3.0 * atr_r, 1.5, 5.0), 1)

    # Position scale: 1 / atr_ratio (constant risk budget)
    position_scale = position_scale_of(atr_r)

    # Entry always allowed — no regime blocking
    return {
        "cci_period": cci_period,
        "sl_pct": sl_pct,
        "tp_pct": tp_pct,
        "hold_limit": hold_limit,
        "trailing_atr_mult": trailing_mult,
        "position_scale": position_scale,
        "allow_entry": True,  # Never block — scale instead
    }


def compute_atr_stop_distance(df: pd.DataFrame, atr_mult: float = 2.0) -> int | None:
    """Compute stop distance as ATR * multiplier (for risk-based sizing)."""
    atr_vals = atr(df, period=14)
    if pd.isna(atr_vals.iloc[-1]):
        return None
    return max(int(float(atr_vals.iloc[-1]) * atr_mult), 1)
