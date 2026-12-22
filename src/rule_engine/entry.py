"""
AutoResearchStock — Entry rule engine (LEGACY_RULE_ENGINE — deprecated, ADR-040).

DEPRECATED: 백테스트 정본은 `trading_engine/`(V2)입니다. 실전 단일화(SSOT)
전환 완료 전까지 레거시 호환 목적으로만 유지합니다.

Every condition is a pure function returning bool. The final entry decision
uses logical AND across all enabled conditions.
"""
from __future__ import annotations

import warnings

import pandas as pd

from src.indicators.technical import adx, bb, cci, ma, macd, rsi


def evaluate_entry(features: pd.DataFrame, cci_period: int = 9) -> str:
    """Evaluate all 8 buy conditions on a feature DataFrame.

    Args:
        features: DataFrame with a single row (latest day) containing
            all required indicator columns. Must have at least 60 rows
            of history to compute all indicators.

    Returns:
        "BUY" if all 8 conditions are True, "HOLD" otherwise.
    """
    if len(features) < 60:
        return "HOLD"

    cci_oversold = _condition_cci_oversold(features, cci_period)
    cci_cross_up = _condition_cci_cross_up(features, cci_period)

    if cci_oversold:
        # Oversold entry: skip trend filter (buying the dip)
        conditions = [
            _condition_volume_confirmation(features),
            _condition_rsi_above_30(features),
            _condition_adx_trending(features),
            _condition_macd_momentum(features),
            _condition_bb_support(features),
        ]
    elif cci_cross_up:
        # Cross-up entry: require trend confirmation.
        # _condition_bb_support(close <= bb_middle == ma20)는
        # _condition_price_above_ma20(close > ma20)와 수학적 모순이므로 제거한다.
        warnings.warn(
            "LEGACY_RULE_ENGINE: src.rule_engine.entry.evaluate_entry is deprecated; "
            "migrate to trading_engine V2 (ADR-040).",
            DeprecationWarning,
            stacklevel=2,
        )
        conditions = [
            _condition_price_above_ma20(features),
            _condition_volume_confirmation(features),
            _condition_rsi_above_30(features),
            _condition_adx_trending(features),
            _condition_macd_momentum(features),
        ]
    else:
        return "HOLD"

    if all(conditions):
        return "BUY"
    return "HOLD"


# ── 8 individual conditions ─────────────────────────────────────────


def _condition_cci_oversold(features: pd.DataFrame, period: int = 9) -> bool:
    """Condition 1: CCI(9) < -100 (oversold territory).

    Signals that the stock may be oversold and due for a reversal.
    """
    cci_vals = cci(features, period=period)
    latest = cci_vals.iloc[-1]
    if pd.isna(latest):
        return False
    return bool(latest < -100.0)


def _condition_cci_cross_up(features: pd.DataFrame, period: int = 9) -> bool:
    """Condition 2: CCI(9) crosses above -100 (bullish turn).

    The current value is above -100 while the previous value was below -100,
    indicating a potential trend reversal from oversold.
    """
    cci_vals = cci(features, period=period)
    if len(cci_vals) < 2:
        return False
    prev = cci_vals.iloc[-2]
    curr = cci_vals.iloc[-1]
    if pd.isna(prev) or pd.isna(curr):
        return False
    return bool(prev < -100.0 <= curr)


def _condition_price_above_ma20(features: pd.DataFrame) -> bool:
    """Condition 3: Close price above MA20 (trend filter).

    Ensures the stock is not in a severe downtrend below its 20-day average.
    """
    ma20 = ma(features, period=20)
    latest_ma = ma20.iloc[-1]
    latest_close = features["close"].iloc[-1]
    if pd.isna(latest_ma):
        return False
    return bool(latest_close > latest_ma)


def _condition_volume_confirmation(features: pd.DataFrame) -> bool:
    """Condition 4: Volume > 80% of MA(volume, 20).

    Confirms that there is sufficient trading activity for a reliable signal.
    """
    if "volume" not in features.columns:
        return False
    vol_ma = features["volume"].rolling(window=20, min_periods=20).mean()
    latest_vol = features["volume"].iloc[-1]
    latest_vol_ma = vol_ma.iloc[-1]
    if pd.isna(latest_vol_ma) or latest_vol_ma == 0:
        return False
    return bool(latest_vol > latest_vol_ma * 0.8)


def _condition_rsi_above_30(features: pd.DataFrame) -> bool:
    """Condition 5: RSI(14) > 30 (not extreme oversold).

    Filters out stocks that are in free-fall with extremely low RSI.
    """
    rsi_vals = rsi(features, period=14)
    latest = rsi_vals.iloc[-1]
    if pd.isna(latest):
        return False
    return bool(latest > 30.0)


def _condition_adx_trending(features: pd.DataFrame) -> bool:
    """Condition 6: ADX(14) > 20 (trending market).

    Ensures the stock is in a trending (not sideways) market.
    """
    if "adx" in features.columns:
        latest = features["adx"].iloc[-1]
    else:
        adx_vals = adx(features, period=14)
        latest = adx_vals.iloc[-1]

    if pd.isna(latest):
        return False
    return bool(latest > 20.0)


def _condition_macd_momentum(features: pd.DataFrame) -> bool:
    """Condition 7: MACD histogram positive (momentum).

    Signals that short-term momentum is positive relative to long-term.
    """
    macd_df = macd(features)
    latest_hist = macd_df["macd_hist"].iloc[-1]
    if pd.isna(latest_hist):
        return False
    return bool(latest_hist > 0)


def _condition_bb_support(features: pd.DataFrame) -> bool:
    """Condition 8: Price near or below BB middle band (support level).

    Ensures we are not buying at an extreme overextended level.
    """
    bb_df = bb(features)
    latest_middle = bb_df["bb_middle"].iloc[-1]
    latest_close = features["close"].iloc[-1]
    if pd.isna(latest_middle):
        return False
    return bool(latest_close <= latest_middle)
