"""Feature Engine — OHLCV → 20개 Feature 계산.

09_FEATURE_ENGINE.md §6~§29 근거.
V1 Feature Set: Price(7) + Trend(5) + Momentum(2) + Volatility(3) + Volume(2)

핵심 원칙:
- Feature[t]는 t 시점까지의 데이터만 사용 (미래 데이터 금지)
- NaN → fillna(0) 금지 (NaN이면 거래하지 않음)
- Warmup: 120 bars
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import numpy as np
import pandas as pd


@dataclass
class FeatureSnapshot:
    """V1 FeatureSnapshot (09_FEATURE_ENGINE §12)."""

    timestamp: datetime
    symbol: str

    # Price Structure (7)
    return_1d: float | None = None
    return_3d: float | None = None
    return_5d: float | None = None
    return_20d: float | None = None
    body_pct: float | None = None
    range_pct: float | None = None
    close_position: float | None = None

    # Trend (5)
    ma20: float | None = None
    ma60: float | None = None
    close_ma20: float | None = None
    close_ma60: float | None = None
    ma20_slope_5d: float | None = None

    # Momentum (2 + CCI9 additive)
    rsi_14: float | None = None
    cci_20: float | None = None
    cci_9: float | None = None

    # Volatility (3)
    atr_14: float | None = None
    atr_pct: float | None = None
    volatility_20d: float | None = None

    # Volume (2)
    volume_ratio_20: float | None = None
    volume_change_1d: float | None = None


WARMUP_BARS = 120


class FeatureEngine:
    """Feature 계산 엔진 (09_FEATURE_ENGINE §15).

    Batch API: compute(df) → DataFrame
    Single API: compute_latest(df) → FeatureSnapshot
    """

    def compute(self, df: pd.DataFrame) -> pd.DataFrame:
        """전체 DataFrame에 대해 모든 Feature 벡터화 계산."""
        result = df[["timestamp", "symbol"]].copy()

        # Price
        close = df["close"].values
        result["return_1d"] = _returns(close, 1)
        result["return_3d"] = _returns(close, 3)
        result["return_5d"] = _returns(close, 5)
        result["return_20d"] = _returns(close, 20)
        result["body_pct"] = (df["close"] - df["open"]) / df["open"]
        result["range_pct"] = (df["high"] - df["low"]) / df["close"]
        result["close_position"] = _close_position(df)

        # Trend
        ma20 = _sma(close, 20)
        ma60 = _sma(close, 60)
        result["ma20"] = ma20
        result["ma60"] = ma60
        result["close_ma20"] = (close - ma20) / ma20
        result["close_ma60"] = (close - ma60) / ma60
        result["ma20_slope_5d"] = _slope(ma20, 5)

        # Momentum
        result["rsi_14"] = _rsi(close, 14)
        result["cci_20"] = _cci(df, 20)
        result["cci_9"] = _cci(df, 9)

        # Volatility
        atr = _atr(df, 14)
        result["atr_14"] = atr
        result["atr_pct"] = atr / close
        result["volatility_20d"] = _rolling_std(result["return_1d"].values, 20)

        # Volume
        vol = df["volume"].values
        vol_sma20 = _sma(vol, 20)
        result["volume_ratio_20"] = np.where(vol_sma20 > 0, vol / vol_sma20, np.nan)
        result["volume_change_1d"] = _returns(vol, 1)

        return result

    def compute_latest(self, df: pd.DataFrame, symbol: str = "") -> FeatureSnapshot:
        """최신 시점 Feature 단일 반환 (실시간 용)."""
        if len(df) == 0:
            return FeatureSnapshot(timestamp=datetime.now(), symbol=symbol)  # noqa: DTZ005
        computed = self.compute(df)
        last = computed.iloc[-1]
        ts = last.get("timestamp", datetime.now())  # noqa: DTZ005
        sym = last.get("symbol", symbol)
        fields = {
            f.name: last.get(f.name)
            for f in FeatureSnapshot.__dataclass_fields__.values()
            if f.name not in ("timestamp", "symbol")
        }
        return FeatureSnapshot(timestamp=ts, symbol=str(sym), **fields)


# ------------------------------------------------------------------ helpers

def _returns(arr: np.ndarray, period: int) -> np.ndarray:
    out = np.full(len(arr), np.nan)
    if len(arr) > period:
        out[period:] = arr[period:] / arr[:-period] - 1.0
    return out


def _sma(arr: np.ndarray, period: int) -> np.ndarray:
    out = np.full(len(arr), np.nan)
    if len(arr) >= period:
        out[period - 1:] = pd.Series(arr).rolling(period).mean().values[period - 1:]
    return out


def _slope(arr: np.ndarray, period: int) -> np.ndarray:
    out = np.full(len(arr), np.nan)
    if len(arr) > period:
        out[period:] = arr[period:] / arr[:-period] - 1.0
    return out


def _close_position(df: pd.DataFrame) -> np.ndarray:
    h, low, c = df["high"].values, df["low"].values, df["close"].values
    denom = h - low
    mask = denom > 0
    result = np.full(len(c), 0.5)
    result[mask] = (c[mask] - low[mask]) / denom[mask]
    return result


def _rsi(close: np.ndarray, period: int) -> np.ndarray:
    delta = np.diff(close, prepend=close[0])
    gain = np.where(delta > 0, delta, 0.0)
    loss = np.where(delta < 0, -delta, 0.0)
    avg_gain = _sma(gain, period)
    avg_loss = _sma(loss, period)
    mask = avg_loss > 0
    result = np.full(len(close), np.nan)
    result[mask] = 100.0 - 100.0 / (1.0 + avg_gain[mask] / avg_loss[mask])
    result[avg_loss == 0] = 100.0
    return result


def _cci(df: pd.DataFrame, period: int) -> np.ndarray:
    tp = (df["high"] + df["low"] + df["close"]) / 3.0
    sma_tp = _sma(tp.values, period)
    mad = np.full(len(tp), np.nan)
    if len(tp) >= period:
        roll = pd.Series(tp.values).rolling(period)
        mad[period - 1:] = roll.apply(lambda x: np.abs(x - x.mean()).mean()).values[period - 1:]
    mask = mad > 0
    result = np.full(len(tp), np.nan)
    result[mask] = (tp.values[mask] - sma_tp[mask]) / (0.015 * mad[mask])
    return result


def _atr(df: pd.DataFrame, period: int) -> np.ndarray:
    h, low, c = df["high"].values, df["low"].values, df["close"].values
    tr = np.maximum(h - low, np.maximum(np.abs(h - np.roll(c, 1)), np.abs(low - np.roll(c, 1))))
    tr[0] = h[0] - low[0]
    return _sma(tr, period)


def _rolling_std(arr: np.ndarray, period: int) -> np.ndarray:
    out = np.full(len(arr), np.nan)
    if len(arr) >= period:
        out[period - 1:] = pd.Series(arr).rolling(period).std().values[period - 1:]
    return out
