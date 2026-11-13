"""
Tests for src.indicators.technical — 8 technical indicator functions.

Validates against known datasets and expected values.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.indicators.technical import _wilder_smooth, adx, atr, bb, cci, ma, macd, rsi


@pytest.fixture
def sample_df() -> pd.DataFrame:
    """A small OHLCV dataset with known values for indicator testing."""
    return pd.DataFrame(
        {
            "open": [100, 102, 101, 103, 104, 105, 103, 106, 108, 107, 109, 110, 108, 107, 109],
            "high": [102, 104, 103, 105, 106, 107, 105, 108, 110, 109, 111, 112, 110, 109, 111],
            "low":  [99,  101, 100, 102, 103, 104, 102, 105, 107, 106, 108, 109, 107, 106, 108],
            "close":[101, 103, 102, 104, 105, 106, 104, 107, 109, 108, 110, 111, 109, 108, 110],
            "volume":[1000]*15,
        }
    )


# ── MA ────────────────────────────────────────────────────────────────


class TestMA:
    """Tests for simple moving average."""

    def test_ma20_returns_series(self, sample_df: pd.DataFrame) -> None:
        """Given DataFrame with 15 rows and period=20, all values are NaN."""
        result = ma(sample_df, period=20)
        assert isinstance(result, pd.Series)
        assert result.isna().all()

    def test_ma5_returns_correct_values(self) -> None:
        """Given known data, MA(5) computes correctly."""
        df = pd.DataFrame({"close": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]})
        result = ma(df, period=5)
        # First 4 are NaN
        assert result.iloc[:4].isna().all()
        # Row 4 (index 4): (1+2+3+4+5)/5 = 3
        assert result.iloc[4] == 3.0
        # Row 5: (2+3+4+5+6)/5 = 4
        assert result.iloc[5] == 4.0

    def test_ma_missing_close_raises(self) -> None:
        """Given DataFrame without close column, raises ValueError."""
        df = pd.DataFrame({"open": [1, 2, 3]})
        with pytest.raises(ValueError, match="close"):
            ma(df)


# ── CCI ───────────────────────────────────────────────────────────────


class TestCCI:
    """Tests for Commodity Channel Index."""

    def test_cci_returns_series(self, sample_df: pd.DataFrame) -> None:
        """Given DataFrame, cci returns a Series."""
        result = cci(sample_df, period=9)
        assert isinstance(result, pd.Series)

    def test_cci_known_values(self) -> None:
        """Given constant data, CCI is zero (no deviation from mean)."""
        df = pd.DataFrame({
            "high": [100.0] * 20,
            "low":  [90.0] * 20,
            "close":[95.0] * 20,
        })
        result = cci(df, period=5)
        # With constant data, TP - SMA(TP) = 0, so CCI = 0
        assert result.iloc[10] == pytest.approx(0.0, abs=1e-10)

    def test_cci_period_larger_than_data(self, sample_df: pd.DataFrame) -> None:
        """Given period larger than DataFrame, all NaN."""
        result = cci(sample_df, period=100)
        assert result.isna().all()


# ── ATR ───────────────────────────────────────────────────────────────


class TestATR:
    """Tests for Average True Range."""

    def test_atr_returns_series(self, sample_df: pd.DataFrame) -> None:
        """Given DataFrame, atr returns a Series."""
        result = atr(sample_df, period=14)
        assert isinstance(result, pd.Series)

    def test_atr_known_values(self) -> None:
        """Given constant-range data, ATR equals that range."""
        df = pd.DataFrame({
            "high": [110.0] * 20,
            "low":  [90.0] * 20,
            "close":[100.0] * 20,
        })
        result = atr(df, period=5)
        # TR = 20 (high - low), ATR = SMA of TR = 20
        assert result.iloc[10] == pytest.approx(20.0, abs=1e-10)


# ── RSI ───────────────────────────────────────────────────────────────


class TestRSI:
    """Tests for Relative Strength Index."""

    def test_rsi_returns_series(self, sample_df: pd.DataFrame) -> None:
        """Given DataFrame, rsi returns a Series."""
        result = rsi(sample_df, period=14)
        assert isinstance(result, pd.Series)

    def test_rsi_bounds(self) -> None:
        """RSI values are always between 0 and 100."""
        df = pd.DataFrame({"close": [100, 101, 102, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112, 113, 114]})
        result = rsi(df, period=5)
        valid = result.dropna()
        assert (valid >= 0).all()
        assert (valid <= 100).all()

    def test_rsi_all_gains(self) -> None:
        """Given consistently rising prices, RSI approaches 100."""
        df = pd.DataFrame({"close": range(100, 200)})
        result = rsi(df, period=14)
        last_val = result.iloc[-1]
        assert last_val > 90

    def test_rsi_all_losses(self) -> None:
        """Given consistently falling prices, RSI approaches 0."""
        df = pd.DataFrame({"close": list(range(200, 100, -1))})
        result = rsi(df, period=14)
        last_val = result.iloc[-1]
        assert last_val < 10


# ── ADX ───────────────────────────────────────────────────────────────


class TestADX:
    """Tests for Average Directional Index."""

    def test_adx_returns_series(self, sample_df: pd.DataFrame) -> None:
        """Given DataFrame, adx returns a Series."""
        result = adx(sample_df, period=14)
        assert isinstance(result, pd.Series)

    def test_adx_bounds(self) -> None:
        """ADX values are non-negative."""
        df = pd.DataFrame({
            "high": [100, 102, 101, 103, 104, 105, 103, 106],
            "low":  [98,  99,  99,  100, 101, 102, 100, 103],
            "close":[99,  101, 100, 102, 103, 104, 102, 105],
        })
        result = adx(df, period=5)
        valid = result.dropna()
        assert (valid >= 0).all()


# ── BB ────────────────────────────────────────────────────────────────


class TestBB:
    """Tests for Bollinger Bands."""

    def test_bb_returns_dataframe(self, sample_df: pd.DataFrame) -> None:
        """Given DataFrame, bb returns DataFrame with 3 columns."""
        result = bb(sample_df, period=5)
        assert isinstance(result, pd.DataFrame)
        assert list(result.columns) == ["bb_upper", "bb_middle", "bb_lower"]

    def test_bb_upper_greater_than_lower(self, sample_df: pd.DataFrame) -> None:
        """BB upper band is always >= lower band."""
        result = bb(sample_df, period=5)
        valid = result.dropna()
        assert (valid["bb_upper"] >= valid["bb_lower"]).all()

    def test_bb_constant_data(self) -> None:
        """Given constant close prices, BB middle = price, bands = price ± 0."""
        df = pd.DataFrame({"close": [50.0] * 30})
        result = bb(df, period=5)
        valid = result.iloc[10:]
        assert valid["bb_middle"].iloc[0] == 50.0
        assert valid["bb_upper"].iloc[0] == 50.0
        assert valid["bb_lower"].iloc[0] == 50.0


# ── MACD ──────────────────────────────────────────────────────────────


class TestMACD:
    """Tests for MACD."""

    def test_macd_returns_dataframe(self, sample_df: pd.DataFrame) -> None:
        """Given DataFrame, macd returns DataFrame with 3 columns."""
        result = macd(sample_df)
        assert isinstance(result, pd.DataFrame)
        assert list(result.columns) == ["macd", "macd_signal", "macd_hist"]

    def test_macd_constant_data(self) -> None:
        """Given constant close prices, MACD = signal = hist = 0."""
        df = pd.DataFrame({"close": [100.0] * 50})
        result = macd(df)
        last = result.iloc[-1]
        assert last["macd"] == pytest.approx(0.0, abs=1e-10)
        assert last["macd_signal"] == pytest.approx(0.0, abs=1e-10)
        assert last["macd_hist"] == pytest.approx(0.0, abs=1e-10)

    def test_macd_uptrend_positive(self) -> None:
        """Given rising prices, MACD is positive."""
        df = pd.DataFrame({"close": np.linspace(100, 200, 100)})
        result = macd(df)
        assert result["macd"].iloc[-1] > 0


# ── Wilder smoothing ─────────────────────────────────────────────────


def test_wilder_smooth_matches_recursive_reference() -> None:
    """Vectorized smoothing must equal the explicit Wilder recursion."""
    rng = np.random.default_rng(7)
    values = pd.Series(rng.uniform(1.0, 100.0, 300))
    period = 14
    expected = values.copy()
    first = values.iloc[:period].mean()
    expected.iloc[:period] = np.nan
    expected.iloc[period - 1] = first
    for i in range(period, len(expected)):
        expected.iloc[i] = (expected.iloc[i - 1] * (period - 1) + values.iloc[i]) / period
    got = _wilder_smooth(values, period)
    assert np.allclose(got.to_numpy(), expected.to_numpy(), equal_nan=True)


def test_wilder_smooth_constant_series() -> None:
    values = pd.Series([5.0] * 40)
    got = _wilder_smooth(values, 14)
    assert np.allclose(got.iloc[13:].to_numpy(), 5.0)
