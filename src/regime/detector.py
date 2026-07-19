"""
AutoResearchStock — Regime Detection System.

Phase 1: Metrics Engine + Current Regime (no ML/HMM)
Phase 2: Risk Engine with volatility/liquidity penalties
Phase 3: HMM Transition Monitor (future)

Architecture:
    Metrics Engine → Current Regime → Strategy Selection
                                    → Risk Engine → Rule Engine

Principles (from §17):
  1. Metrics Engine determines current regime
  2. Risk Engine computes final risk score
  3. Rule Engine makes final decision
  4. No ML model directly controls orders
"""
from __future__ import annotations

from datetime import date
from enum import StrEnum

import numpy as np
import pandas as pd

from src.indicators.technical import adx, atr, cci, ma, rsi


class Regime(StrEnum):
    BULLISH_TREND = "BULLISH_TREND"
    RANGE = "RANGE"
    BEARISH_TREND = "BEARISH_TREND"
    TRANSITION = "TRANSITION"


# ── Metrics Engine (§3.1) ────────────────────────────────────────────


def compute_metrics(features: pd.DataFrame) -> dict[str, float]:
    """Compute 7-axis market metrics from OHLCV data.

    Returns normalized scores 0.0–1.0 for each axis.
    """
    if len(features) < 60:
        return {}

    close = features["close"]
    ma20 = ma(features, period=20).iloc[-1]
    ma60 = ma(features, period=60).iloc[-1]

    # 1. Trend Direction: price vs MA60 (1.0 = strong uptrend)
    trend_dir = 0.5
    if not pd.isna(ma20) and not pd.isna(ma60):
        trend_dir = 0.5 + 0.5 * np.tanh((close.iloc[-1] / ma60 - 1.0) * 3)

    # 2. Trend Strength: ADX normalized (1.0 = very strong trend)
    adx_vals = adx(features, period=14)
    trend_str = min(float(adx_vals.iloc[-1]) / 40.0, 1.0) if not pd.isna(adx_vals.iloc[-1]) else 0.0

    # 3. Momentum: CCI(14) normalized to 0-1 (0.5 = neutral)
    cci_vals = cci(features, period=14)
    cci_val = float(cci_vals.iloc[-1]) if not pd.isna(cci_vals.iloc[-1]) else 0.0
    momentum = 1.0 / (1.0 + np.exp(-cci_val / 100.0))

    # 4. Volatility: ATR/close ratio normalized
    atr_vals = atr(features, period=14)
    vol = 0.3
    if not pd.isna(atr_vals.iloc[-1]) and close.iloc[-1] > 0:
        vol_ratio = float(atr_vals.iloc[-1]) / float(close.iloc[-1])
        vol = min(vol_ratio * 50.0, 1.0)

    # 5. Market Participation: volume trend (1.0 = increasing)
    vol_ma20 = features["volume"].rolling(20).mean()
    vol_ma60 = features["volume"].rolling(60).mean()
    participation = 0.5
    if not pd.isna(vol_ma20.iloc[-1]) and not pd.isna(vol_ma60.iloc[-1]) and vol_ma60.iloc[-1] > 0:
        participation = 0.5 + 0.5 * np.tanh((vol_ma20.iloc[-1] / vol_ma60.iloc[-1] - 1.0) * 2)

    # 6. RSI normalized to 0-1
    rsi_vals = rsi(features, period=14)
    rsi_val = float(rsi_vals.iloc[-1]) / 100.0 if not pd.isna(rsi_vals.iloc[-1]) else 0.5

    return {
        "trend_direction": round(trend_dir, 3),
        "trend_strength": round(trend_str, 3),
        "momentum": round(momentum, 3),
        "volatility": round(vol, 3),
        "participation": round(participation, 3),
        "rsi": round(rsi_val, 3),
    }


# ── Regime Detector (§3.1, §4) ───────────────────────────────────────


def detect_regime(features: pd.DataFrame) -> Regime:
    """Classify current market regime from OHLCV data.

    Uses trend direction + ADX + momentum for classification.
    4 regimes: BULLISH_TREND, BEARISH_TREND, RANGE, TRANSITION
    """
    m = compute_metrics(features)
    if not m:
        return Regime.RANGE

    trend_dir = m["trend_direction"]
    strength = m["trend_strength"]
    momentum = m["momentum"]

    if strength < 0.3:
        return Regime.RANGE

    if trend_dir > 0.55 and momentum > 0.45:
        if 0.45 <= trend_dir <= 0.55:
            return Regime.TRANSITION
        return Regime.BULLISH_TREND

    if trend_dir < 0.45 and momentum < 0.55:
        if 0.45 <= trend_dir <= 0.55:
            return Regime.TRANSITION
        return Regime.BEARISH_TREND

    return Regime.TRANSITION


# ── Risk Engine (§3.3, §9, §10) ──────────────────────────────────────


def compute_risk_score(features: pd.DataFrame) -> dict:
    """Compute final risk score from volatility and liquidity.

    Returns dict with base_risk, volatility_penalty, liquidity_penalty,
    final_risk_score, and risk_level.
    """
    m = compute_metrics(features)
    if not m:
        return {"final_risk_score": 0.5, "risk_level": "CAUTION"}

    base_risk = 0.2
    vol_penalty = max(0.0, (m["volatility"] - 0.3) * 0.4)
    liq_penalty = max(0.0, (0.5 - m["participation"]) * 0.3)

    score = base_risk + vol_penalty + liq_penalty
    score = round(min(score, 1.0), 2)

    if score < 0.30:
        level = "NORMAL"
    elif score < 0.50:
        level = "CAUTION"
    elif score < 0.70:
        level = "WARNING"
    else:
        level = "BLOCK"

    return {
        "base_risk": base_risk,
        "volatility_penalty": round(vol_penalty, 2),
        "liquidity_penalty": round(liq_penalty, 2),
        "final_risk_score": score,
        "risk_level": level,
    }


def regime_strategy_params(regime: Regime) -> dict:
    """Return optimal strategy parameters for the given regime.

    Based on backtest optimization across multiple market regimes.
    See §4 for regime-strategy mapping.
    """
    configs = {
        Regime.BULLISH_TREND: {
            "cci_period": 20, "sl_pct": 0.01, "tp_pct": 0.10,
            "hold_limit": 15, "trailing_atr_mult": 1.5, "allow_entry": True,
        },
        Regime.BEARISH_TREND: {
            "cci_period": 9, "sl_pct": 0.03, "tp_pct": 0.07,
            "hold_limit": 10, "trailing_atr_mult": 3.0, "allow_entry": True,
        },
        Regime.RANGE: {
            "cci_period": 9, "sl_pct": 0.05, "tp_pct": 0.05,
            "hold_limit": 10, "trailing_atr_mult": 1.5, "allow_entry": False,
        },
        Regime.TRANSITION: {
            "cci_period": 9, "sl_pct": 0.05, "tp_pct": 0.05,
            "hold_limit": 5, "trailing_atr_mult": 2.0, "allow_entry": False,
        },
    }
    return configs.get(regime, configs[Regime.RANGE])
