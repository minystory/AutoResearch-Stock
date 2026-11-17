"""
AutoResearchStock — Technical indicator pure functions.

All functions are deterministic, side-effect-free transformations from
pandas OHLCV DataFrames to Series or DataFrames. They depend only on
numpy and pandas — no external data sources.

Expected input columns: 'open', 'high', 'low', 'close', 'volume'
(or language-appropriate equivalents; all use .loc[] access).
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def ma(df: pd.DataFrame, period: int = 20) -> pd.Series:
    """Simple Moving Average.

    Args:
        df: Must contain a 'close' column.
        period: Look-back window (default 20).

    Returns:
        Series aligned to df.index, NaN for first (period-1) rows.
    """
    _validate_required_columns(df, {"close"})
    return df["close"].rolling(window=period, min_periods=period).mean()


def cci(df: pd.DataFrame, period: int = 9) -> pd.Series:
    """Commodity Channel Index.

    CCI = (TP - SMA(TP)) / (0.015 * MeanDev(TP))
    where TP = (high + low + close) / 3

    Args:
        df: Must contain 'high', 'low', 'close' columns.
        period: Look-back window (default 9).

    Returns:
        Series with CCI values, NaN for first (period-1) rows.
    """
    _validate_required_columns(df, {"high", "low", "close"})

    tp = (df["high"] + df["low"] + df["close"]) / 3.0
    sma_tp = tp.rolling(window=period, min_periods=period).mean()

    # Mean absolute deviation
    mad = tp.rolling(window=period, min_periods=period).apply(
        lambda x: np.abs(x - x.mean()).mean(), raw=True
    )

    # Division by zero guard: when MAD is 0, price is constant → CCI = 0
    denom = 0.015 * mad
    cci_values = np.where(denom != 0, (tp - sma_tp) / denom, 0.0)
    return pd.Series(cci_values, index=df.index)


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Average True Range.

    TR = max(high - low, |high - prev_close|, |low - prev_close|)
    ATR = SMA(TR, period)

    Args:
        df: Must contain 'high', 'low', 'close' columns.
        period: Look-back window (default 14).

    Returns:
        Series with ATR values, NaN for first (period-1) rows.
    """
    _validate_required_columns(df, {"high", "low", "close"})

    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [
            (df["high"] - df["low"]).abs(),
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)

    return tr.rolling(window=period, min_periods=period).mean()


def rsi(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Relative Strength Index.

    RSI = 100 - (100 / (1 + RS))
    RS = avg_gain / avg_loss (SMA-based)

    Args:
        df: Must contain a 'close' column.
        period: Look-back window (default 14).

    Returns:
        Series with RSI values (0-100), NaN for first (period) rows.
    """
    _validate_required_columns(df, {"close"})

    delta = df["close"].diff()

    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)

    avg_gain = gain.rolling(window=period, min_periods=period).mean()
    avg_loss = loss.rolling(window=period, min_periods=period).mean()

    # Avoid division by zero: where avg_loss == 0, RSI = 100
    rs = np.where(avg_loss != 0, avg_gain / avg_loss, 100.0)
    rsi_values = 100.0 - (100.0 / (1.0 + rs))

    # Cast back to Series with proper index
    result = pd.Series(rsi_values, index=df.index)
    # Fill first `period` values as NaN (insufficient data)
    result.iloc[:period] = np.nan
    return result


def adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Average Directional Index.

    ADX = SMA(100 * |DI+ - DI-| / (DI+ + DI-), period)

    Args:
        df: Must contain 'high', 'low', 'close' columns.
        period: Look-back window (default 14).

    Returns:
        Series with ADX values, NaN for initial rows.
    """
    _validate_required_columns(df, {"high", "low", "close"})

    # True range
    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [
            (df["high"] - df["low"]).abs(),
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)

    # Directional movement
    up_move = df["high"].diff()
    down_move = -df["low"].diff()

    plus_dm = np.where(
        (up_move > down_move) & (up_move > 0), up_move, 0.0
    )
    minus_dm = np.where(
        (down_move > up_move) & (down_move > 0), down_move, 0.0
    )

    # Smoothed ATR and DMs (Wilder's method: modified SMA)
    atr_smooth = _wilder_smooth(tr, period)
    plus_di = 100.0 * _wilder_smooth(pd.Series(plus_dm, index=df.index), period) / atr_smooth
    minus_di = 100.0 * _wilder_smooth(pd.Series(minus_dm, index=df.index), period) / atr_smooth

    # DX = 100 * |DI+ - DI-| / (DI+ + DI-)
    dx = 100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di)
    return dx.rolling(window=period, min_periods=period).mean()


def bb(df: pd.DataFrame, period: int = 20, std_dev: float = 2.0) -> pd.DataFrame:
    """Bollinger Bands.

    Middle = SMA(close, period)
    Upper = Middle + std_dev * Std(close, period)
    Lower = Middle - std_dev * Std(close, period)

    Args:
        df: Must contain a 'close' column.
        period: Look-back window (default 20).
        std_dev: Number of standard deviations (default 2.0).

    Returns:
        DataFrame with columns ['bb_upper', 'bb_middle', 'bb_lower']
        aligned to df.index.
    """
    _validate_required_columns(df, {"close"})

    middle = df["close"].rolling(window=period, min_periods=period).mean()
    std = df["close"].rolling(window=period, min_periods=period).std(ddof=0)

    upper = middle + std_dev * std
    lower = middle - std_dev * std

    return pd.DataFrame(
        {"bb_upper": upper, "bb_middle": middle, "bb_lower": lower},
        index=df.index,
    )


def macd(
    df: pd.DataFrame,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> pd.DataFrame:
    """Moving Average Convergence Divergence.

    MACD = EMA(close, fast) - EMA(close, slow)
    Signal = EMA(MACD, signal)
    Histogram = MACD - Signal

    Args:
        df: Must contain a 'close' column.
        fast: Fast EMA period (default 12).
        slow: Slow EMA period (default 26).
        signal: Signal EMA period (default 9).

    Returns:
        DataFrame with ['macd', 'macd_signal', 'macd_hist'] columns.
    """
    _validate_required_columns(df, {"close"})

    ema_fast = df["close"].ewm(span=fast, adjust=False).mean()
    ema_slow = df["close"].ewm(span=slow, adjust=False).mean()

    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    histogram = macd_line - signal_line

    return pd.DataFrame(
        {"macd": macd_line, "macd_signal": signal_line, "macd_hist": histogram},
        index=df.index,
    )


ANCHOR_HIGH_LOOKBACK = 60
ANCHOR_EXCLUDE_BARS = 3
VCP_CONTRACTION_RATIO = 0.8
MIN_VCP_BARS = 8


def ema(df: pd.DataFrame, period: int = 20) -> pd.Series:
    """Exponential Moving Average (pandas ewm, default adjust=True)."""
    _validate_required_columns(df, {"close"})
    return df["close"].ewm(span=period).mean()


def rvol(df: pd.DataFrame, period: int = 20) -> pd.Series:
    """Relative volume: volume / SMA(volume, period)."""
    _validate_required_columns(df, {"volume"})
    return df["volume"] / df["volume"].rolling(window=period, min_periods=period).mean()


def anchored_vwap(df: pd.DataFrame, anchor_idx: int) -> pd.Series:
    """Anchored VWAP reset at a positional anchor bar.

    TypicalPrice=(H+L+C)/3; AVWAP=cumsum(TP*V)/cumsum(V) restarted at
    anchor_idx. Bars before the anchor are NaN (undefined).
    """
    _validate_required_columns(df, {"high", "low", "close", "volume"})
    if not 0 <= anchor_idx < len(df):
        raise ValueError(f"anchor_idx {anchor_idx} out of range for len {len(df)}")
    typical = (df["high"] + df["low"] + df["close"]) / 3.0
    volume = df["volume"].astype(float)
    cum_pv = (typical * volume).cumsum()
    cum_v = volume.cumsum()
    base_pv = float(cum_pv.iloc[anchor_idx - 1]) if anchor_idx > 0 else 0.0
    base_v = float(cum_v.iloc[anchor_idx - 1]) if anchor_idx > 0 else 0.0
    denom = (cum_v - base_v).replace(0, np.nan)
    avwap = (cum_pv - base_pv) / denom
    avwap.iloc[:anchor_idx] = np.nan
    return avwap


def resolve_anchor(df: pd.DataFrame) -> int:
    """Positional index of the breakout bar that anchors the current advance.

    Uses the highest high in the last 60 bars, excluding the most recent
    ANCHOR_EXCLUDE_BARS so a fresh breakout does not anchor to itself.
    Gap-up and max-volume days were rejected as anchors: in Korean
    rotation they occur almost daily (84% within 2 bars), which collapses
    AVWAP onto the current price. Earnings/disclosure anchors are out of
    scope (require fundamentals) and intentionally excluded.
    """
    _validate_required_columns(df, {"high"})
    n = len(df)
    if n == 0:
        raise ValueError("empty DataFrame has no anchor")
    if n <= ANCHOR_EXCLUDE_BARS + 1:
        return 0
    end = n - ANCHOR_EXCLUDE_BARS
    start = max(0, end - ANCHOR_HIGH_LOOKBACK)
    window = df["high"].iloc[start:end]
    return start + int(window.values.argmax())


def vcp_tightness(df: pd.DataFrame) -> dict[str, float | int | None]:
    """Volatility-contraction summary without lookahead.

    Detects swing highs (7-bar local maxima) on all bars except the
    last one, pairs each with the subsequent swing-low minimum, and
    counts the trailing run where each contraction is at most
    VCP_CONTRACTION_RATIO of the previous one.

    Returns {"contractions": int, "last_contraction_pct": float | None,
    "pivot_high": float | None} where pivot_high is the high of the
    oldest peak in the trailing run (the base left rim).
    """
    _validate_required_columns(df, {"high", "low", "close"})
    if len(df) < MIN_VCP_BARS:
        return {"contractions": 0, "last_contraction_pct": None}
    work = df.iloc[:-1]
    highs = work["high"].to_numpy(dtype=float)
    lows = work["low"].to_numpy(dtype=float)
    is_peak = work["high"] == work["high"].rolling(window=7, center=True, min_periods=1).max()
    peak_positions = np.flatnonzero(is_peak.to_numpy())
    n_bars = len(work)

    def contraction_at(k: int) -> float | None:
        pos = int(peak_positions[k])
        end = int(peak_positions[k + 1]) if k + 1 < len(peak_positions) else n_bars - 1
        if end <= pos or highs[pos] <= 0:
            return None
        return float((highs[pos] - float(lows[pos : end + 1].min())) / highs[pos])

    # Walk contractions newest -> oldest; stop at the first break. Older
    # segments never affect the trailing run or the last value.
    run = 0
    last: float | None = None
    run_positions: list[int] = []
    newer: float | None = None
    for k in range(len(peak_positions) - 1, -1, -1):
        value = contraction_at(k)
        if value is None:
            continue
        if last is None:
            last = value * 100
            newer = value
            run = 1
            run_positions.append(int(peak_positions[k]))
        elif value > 0 and newer is not None and newer / value <= VCP_CONTRACTION_RATIO:
            run += 1
            newer = value
            run_positions.append(int(peak_positions[k]))
        else:
            break
    pivot_high = float(highs[run_positions[-1]]) if run_positions else None
    return {"contractions": run, "last_contraction_pct": last, "pivot_high": pivot_high}


# ── Internal helpers ──────────────────────────────────────────────────

_VALID_COLUMNS = frozenset({"open", "high", "low", "close", "volume"})


def _validate_required_columns(df: pd.DataFrame, required: set[str]) -> None:
    """Ensure the DataFrame contains all required OHLCV columns."""
    missing = required - set(df.columns)
    if missing:
        msg = f"DataFrame missing required columns: {missing}"
        raise ValueError(msg)


def _wilder_smooth(series: pd.Series, period: int) -> pd.Series:
    """Wilder's smoothing (modified SMA used in ADX/ATR).

    First value: SMA(period)
    Subsequent values: (prev * (period-1) + current) / period

    Implemented as an EWMA with alpha = 1/period, seeded at the first
    smoothed value — identical recursion, without a Python loop.
    """
    values = series.astype(float)
    first_val = values.iloc[:period].mean()
    if pd.isna(first_val):
        return values * np.nan

    seeded = values.copy()
    seeded.iloc[: period - 1] = np.nan
    seeded.iloc[period - 1] = first_val
    return seeded.ewm(alpha=1.0 / period, adjust=False).mean()
