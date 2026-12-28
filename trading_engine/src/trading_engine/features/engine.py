"""Feature Engine — OHLCV → V1 20개 Feature + CCI 패밀리/유동성 Feature 계산.

09_FEATURE_ENGINE.md §6~§29 및 ADR-040 근거.
V1 Feature Set: Price(7) + Trend(5) + Momentum(2 + CCI9/14/40) + Volatility(3) + Volume(2 + ADTV20)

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
    """V1 FeatureSnapshot + CCI 튜닝/유동성 확장 (09_FEATURE_ENGINE §12)."""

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

    # Trend (5 + 장기 추세선 MA120 additive)
    ma20: float | None = None
    ma60: float | None = None
    ma120: float | None = None
    close_ma20: float | None = None
    close_ma60: float | None = None
    close_ma120: float | None = None
    ma20_slope_5d: float | None = None

    # Momentum (2 + CCI9/14/40 additive)
    rsi_14: float | None = None
    cci_20: float | None = None
    cci_9: float | None = None
    cci_14: float | None = None
    cci_40: float | None = None

    # Volatility (3)
    atr_14: float | None = None
    atr_pct: float | None = None
    volatility_20d: float | None = None

    # Volume (2 + ADTV20 additive)
    volume_ratio_20: float | None = None
    volume_change_1d: float | None = None
    adtv_20: float | None = None

    # v2.0 Engine Condition Features (6 additive + 우상향/돌파 4 additive)
    return_60d: float | None = None
    pullback_depth_atr: float | None = None
    rvol_med_20: float | None = None
    log_vol_z_20: float | None = None
    buy_pressure: float | None = None
    er_60: float | None = None
    signed_er_60: float | None = None
    high_252_ratio: float | None = None
    prev_high_20: float | None = None
    prev_high_55: float | None = None
    prev_low_10: float | None = None
    prev_low_15: float | None = None
    prev_low_20: float | None = None
    hl2: float | None = None


WARMUP_BARS = 120


class FeatureEngine:
    """Feature 계산 엔진 (09_FEATURE_ENGINE §15).

    Batch API: compute(df) → DataFrame
    Single API: compute_latest(df) → FeatureSnapshot
    """

    def compute(self, df: pd.DataFrame) -> pd.DataFrame:
        """전체 DataFrame에 대해 모든 Feature를 인과적으로 벡터화 계산한다."""
        result = df[["timestamp", "symbol"]].copy()

        # Price
        close = df["close"].to_numpy(dtype=float)
        open_px = df["open"].to_numpy(dtype=float)
        high = df["high"].to_numpy(dtype=float)
        low = df["low"].to_numpy(dtype=float)
        result["return_1d"] = _returns(close, 1)
        result["return_3d"] = _returns(close, 3)
        result["return_5d"] = _returns(close, 5)
        result["return_20d"] = _returns(close, 20)
        result["body_pct"] = np.divide(
            close - open_px, open_px, out=np.full_like(close, np.nan), where=open_px != 0.0
        )
        result["range_pct"] = np.divide(
            high - low, close, out=np.full_like(close, np.nan), where=close != 0.0
        )
        result["close_position"] = _close_position(df)

        # Trend
        ma20 = _sma(close, 20)
        ma60 = _sma(close, 60)
        ma120 = _sma(close, 120)
        result["ma20"] = ma20
        result["ma60"] = ma60
        result["ma120"] = ma120
        result["close_ma20"] = np.divide(
            close - ma20, ma20, out=np.full_like(close, np.nan), where=ma20 != 0.0
        )
        result["close_ma60"] = np.divide(
            close - ma60, ma60, out=np.full_like(close, np.nan), where=ma60 != 0.0
        )
        result["close_ma120"] = np.divide(
            close - ma120, ma120, out=np.full_like(close, np.nan), where=ma120 != 0.0
        )
        result["ma20_slope_5d"] = _slope(ma20, 5)

        # Momentum
        result["rsi_14"] = _rsi(close, 14)
        result["cci_20"] = _cci(df, 20)
        result["cci_9"] = _cci(df, 9)
        result["cci_14"] = _cci(df, 14)
        result["cci_40"] = _cci(df, 40)

        # Volatility
        atr = _atr(df, 14)
        result["atr_14"] = atr
        result["atr_pct"] = np.divide(
            atr, close, out=np.full_like(close, np.nan), where=close != 0.0
        )
        result["volatility_20d"] = _rolling_std(result["return_1d"].to_numpy(dtype=float), 20)

        # Volume
        vol = df["volume"].to_numpy(dtype=float)
        vol_sma20 = _sma(vol, 20)
        valid_vol = np.isfinite(vol_sma20) & (vol_sma20 > 0.0)
        result["volume_ratio_20"] = np.divide(
            vol, vol_sma20, out=np.full_like(vol, np.nan), where=valid_vol
        )
        result["volume_change_1d"] = _returns(vol, 1)
        dollar_vol = np.where((close > 0.0) & (vol >= 0.0), close * vol, np.nan)
        result["adtv_20"] = _sma(dollar_vol, 20)

        # v2.0 조건 빌딩블록 피처 (인과성 유지, 0 대체 금지)
        _populate_v2_features(result, (close, high, low, vol, atr))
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


def _populate_v2_features(
    result: pd.DataFrame,
    arrays: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray],
) -> None:
    """v2.0 조건 및 2-Zone 트레일링 청산용 인과적 피처를 DataFrame에 채운다."""
    close, high, low, vol, atr = arrays
    result["return_60d"] = _returns(close, 60)
    result["pullback_depth_atr"] = _pullback_depth_atr(high, close, atr, 20)
    result["rvol_med_20"] = _rvol_median(vol, 20)
    log_vol_z = _log_volume_zscore(vol, 20)
    result["log_vol_z_20"] = log_vol_z
    result["buy_pressure"] = _buy_pressure(high, low, close, log_vol_z)
    result["er_60"] = _efficiency_ratio(close, 60, signed=False)
    result["signed_er_60"] = _efficiency_ratio(close, 60, signed=True)
    result["high_252_ratio"] = _high_ratio(high, close, 252)
    result["prev_high_20"] = _prev_rolling_high(high, 20)
    result["prev_high_55"] = _prev_rolling_high(high, 55)
    result["prev_low_10"] = _prev_rolling_low(low, 10)
    result["prev_low_15"] = _prev_rolling_low(low, 15)
    result["prev_low_20"] = _prev_rolling_low(low, 20)
    result["hl2"] = np.where(
        np.isfinite(high) & np.isfinite(low), 0.5 * (high + low), np.nan
    )


# ------------------------------------------------------------------ helpers


def _returns(arr: np.ndarray, period: int) -> np.ndarray:
    out = np.full(len(arr), np.nan)
    if len(arr) > period:
        prev = arr[:-period]
        valid = np.isfinite(prev) & (prev != 0.0) & np.isfinite(arr[period:])
        res = np.full(len(prev), np.nan)
        res[valid] = arr[period:][valid] / prev[valid] - 1.0
        out[period:] = res
    return out


def _sma(arr: np.ndarray, period: int) -> np.ndarray:
    out = np.full(len(arr), np.nan)
    if len(arr) >= period:
        out[period - 1 :] = pd.Series(arr).rolling(period).mean().to_numpy()[period - 1 :]
    return out


def _slope(arr: np.ndarray, period: int) -> np.ndarray:
    return _returns(arr, period)


def _close_position(df: pd.DataFrame) -> np.ndarray:
    h = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    c = df["close"].to_numpy(dtype=float)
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
    """표준 Lambert CCI를 벡터화된 슬라이딩 윈도우로 인과 계산한다."""
    tp = ((df["high"] + df["low"] + df["close"]) / 3.0).to_numpy(dtype=float)
    n = len(tp)
    result = np.full(n, np.nan)
    if n < period:
        return result
    windows = np.lib.stride_tricks.sliding_window_view(tp, period)
    means = windows.mean(axis=1)
    mad = np.abs(windows - means[:, None]).mean(axis=1)
    valid = np.isfinite(mad) & (mad > 0.0) & np.isfinite(means)
    vals = np.full(len(means), np.nan)
    vals[valid] = (tp[period - 1 :][valid] - means[valid]) / (0.015 * mad[valid])
    result[period - 1 :] = vals
    return result


def _atr(df: pd.DataFrame, period: int) -> np.ndarray:
    h = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    c = df["close"].to_numpy(dtype=float)
    tr = np.maximum(
        h - low,
        np.maximum(np.abs(h - np.roll(c, 1)), np.abs(low - np.roll(c, 1))),
    )
    tr[0] = h[0] - low[0]
    return _sma(tr, period)


def _rolling_std(arr: np.ndarray, period: int) -> np.ndarray:
    out = np.full(len(arr), np.nan)
    if len(arr) >= period:
        out[period - 1 :] = pd.Series(arr).rolling(period).std().to_numpy()[period - 1 :]
    return out


def _pullback_depth_atr(
    high: np.ndarray,
    close: np.ndarray,
    atr: np.ndarray,
    window: int,
) -> np.ndarray:
    """최근 window일 최고가 대비 종가 눌림 깊이를 ATR로 정규화한다."""
    out = np.full(len(close), np.nan)
    if len(close) < window:
        return out
    roll_high = pd.Series(high).rolling(window).max().to_numpy(dtype=float)
    valid = np.isfinite(roll_high) & np.isfinite(close) & np.isfinite(atr) & (atr > 0.0)
    np.divide(roll_high - close, atr, out=out, where=valid)
    return out


def _rvol_median(vol: np.ndarray, window: int) -> np.ndarray:
    """전일(t-1)까지의 window일 거래량 중앙값 대비 당일 상대거래량을 계산한다."""
    out = np.full(len(vol), np.nan)
    if len(vol) <= window:
        return out
    clean_vol = np.where(np.isfinite(vol) & (vol >= 0.0), vol, np.nan)
    prev_med = pd.Series(clean_vol).shift(1).rolling(window).median().to_numpy(dtype=float)
    valid = np.isfinite(clean_vol) & np.isfinite(prev_med) & (prev_med > 0.0)
    np.divide(clean_vol, prev_med, out=out, where=valid)
    return out


def _log_volume_zscore(vol: np.ndarray, window: int) -> np.ndarray:
    """전일(t-1)까지의 window일 log(1+volume) 분포 기준 Z-점수를 계산한다."""
    out = np.full(len(vol), np.nan)
    if len(vol) <= window:
        return out
    log_v = np.full(len(vol), np.nan)
    pos_mask = np.isfinite(vol) & (vol >= 0.0)
    log_v[pos_mask] = np.log1p(vol[pos_mask])
    prev_series = pd.Series(log_v).shift(1)
    mean_prev = prev_series.rolling(window).mean().to_numpy(dtype=float)
    std_prev = prev_series.rolling(window).std().to_numpy(dtype=float)
    valid = np.isfinite(log_v) & np.isfinite(mean_prev) & np.isfinite(std_prev) & (std_prev > 0.0)
    np.divide(log_v - mean_prev, std_prev, out=out, where=valid)
    return out


def _buy_pressure(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    log_vol_z: np.ndarray,
) -> np.ndarray:
    """매수압력 지표를 계산한다 (고가==저가 시 0.5 대체 없이 NaN 유지)."""
    out = np.full(len(close), np.nan)
    hl_range = high - low
    valid = (
        np.isfinite(hl_range)
        & (hl_range > 0.0)
        & np.isfinite(close)
        & np.isfinite(low)
        & np.isfinite(log_vol_z)
    )
    clv = np.divide(close - low, hl_range, out=np.full_like(close, np.nan), where=valid)
    out[valid] = log_vol_z[valid] * (2.0 * clv[valid] - 1.0)
    return out


def _efficiency_ratio(
    close: np.ndarray, period: int, *, signed: bool = False
) -> np.ndarray:
    """Kaufman 효율성 비율을 인과 계산한다(signed=True면 상승/하락 방향 부호 보존)."""
    out = np.full(len(close), np.nan)
    if len(close) <= period:
        return out
    net_move = np.full(len(close), np.nan)
    valid_ends = np.isfinite(close[period:]) & np.isfinite(close[:-period])
    net_slice = np.full(len(close) - period, np.nan)
    raw_diff = close[period:][valid_ends] - close[:-period][valid_ends]
    net_slice[valid_ends] = raw_diff if signed else np.abs(raw_diff)
    net_move[period:] = net_slice

    path_sum = pd.Series(close).diff().abs().rolling(period).sum().to_numpy(dtype=float)
    valid = np.isfinite(net_move) & np.isfinite(path_sum) & (path_sum > 0.0)
    np.divide(net_move, path_sum, out=out, where=valid)
    return out


def _high_ratio(high: np.ndarray, close: np.ndarray, window: int) -> np.ndarray:
    """최근 window봉 최고가 대비 현재 종가 비율(Close / High_N)을 인과 계산한다."""
    out = np.full(len(close), np.nan)
    if len(close) < window:
        return out
    roll_high = pd.Series(high).rolling(window).max().to_numpy(dtype=float)
    valid = np.isfinite(roll_high) & (roll_high > 0.0) & np.isfinite(close)
    np.divide(close, roll_high, out=out, where=valid)
    return out


def _prev_rolling_high(high: np.ndarray, window: int) -> np.ndarray:
    """당일(t)을 제외한 직전 window봉(t-window..t-1) 최고가를 인과 계산한다."""
    out = np.full(len(high), np.nan)
    if len(high) <= window:
        return out
    out[window:] = pd.Series(high).shift(1).rolling(window).max().to_numpy(dtype=float)[window:]
    return out


def _prev_rolling_low(low: np.ndarray, window: int) -> np.ndarray:
    """당일(t)을 제외한 직전 window봉(t-window..t-1) 최저가를 인과 계산한다."""
    out = np.full(len(low), np.nan)
    if len(low) <= window:
        return out
    out[window:] = pd.Series(low).shift(1).rolling(window).min().to_numpy(dtype=float)[window:]
    return out
