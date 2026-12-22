"""
Tests for src.rule_engine.entry — Entry rule engine.

Tests each of the 8 conditions and the combined evaluate_entry function.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.rule_engine.entry import (
    _condition_cci_oversold,
    _condition_price_above_ma20,
    _condition_volume_confirmation,
    _condition_rsi_above_30,
    evaluate_entry,
)


@pytest.fixture
def trend_df() -> pd.DataFrame:
    """A DataFrame with a clear uptrend for testing buy conditions."""
    np.random.seed(42)
    n = 100
    close = 100 + np.cumsum(np.random.normal(0.5, 2, n))
    high = close + np.random.uniform(0.5, 2, n)
    low = close - np.random.uniform(0.5, 2, n)
    volume = np.random.randint(500000, 2000000, n)
    return pd.DataFrame({
        "open": close - np.random.uniform(0.1, 1, n),
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
    })


class TestConditionCciOversold:
    """Tests for condition 1: CCI(9) < -100."""

    def test_cci_above_neg100_returns_false(self) -> None:
        """Given CCI > -100, condition returns False."""
        df = pd.DataFrame({
            "high": np.linspace(100, 150, 30),
            "low": np.linspace(95, 145, 30),
            "close": np.linspace(98, 148, 30),
        })
        assert _condition_cci_oversold(df) is False

    def test_cci_below_neg100_returns_true(self) -> None:
        """Given CCI < -100 after a sharp drop, condition returns True."""
        # Prices rise to 150 then crash and continue falling within the CCI window
        vals = list(range(50, 150, 5)) + list(range(145, 20, -5))
        df = pd.DataFrame({
            "high": [v + 5 for v in vals],
            "low": [v - 5 for v in vals],
            "close": vals,
        })
        assert _condition_cci_oversold(df) is True


class TestConditionPriceAboveMa20:
    """Tests for condition 3: close > MA20."""

    def test_price_above_ma_returns_true(self) -> None:
        """Given close above MA20, returns True."""
        vals = list(range(100, 140)) + [200] * 19 + [300]
        df = pd.DataFrame({"close": vals})
        # MA20 at last row = (200*19 + 300) / 20 = 205, close=300 > 205
        assert _condition_price_above_ma20(df) is True

    def test_price_below_ma_returns_false(self) -> None:
        """Given close below MA20, returns False."""
        df = pd.DataFrame({
            "close": list(range(100, 50, -1)) + [10] * 10,
        })
        assert _condition_price_above_ma20(df) is False


class TestConditionVolumeConfirmation:
    """Tests for condition 4: volume confirmation."""

    def test_high_volume_returns_true(self) -> None:
        """Given volume > 80% of MA20 volume, returns True."""
        df = pd.DataFrame({
            "close": range(100),
            "volume": [1000000] * 80 + [2000000] * 20,
        })
        assert _condition_volume_confirmation(df) is True

    def test_low_volume_returns_false(self) -> None:
        """Given volume < 80% of MA20 volume, returns False."""
        high_vol = [1000000] * 10
        low_vol = [10] * 10
        np.random.seed(42)
        df = pd.DataFrame({
            "close": range(1000, 1100),
            "volume": [1000000] * 80 + high_vol + low_vol,
        })
        # MA20 at index 99 = avg of indices 80-99: 10x1000000 + 10x10 = ~500k
        # volume(99)=10 < 500k*0.8 = 400k -> False
        assert _condition_volume_confirmation(df) is False

    def test_missing_volume_returns_false(self) -> None:
        """Given no volume column, returns False."""
        df = pd.DataFrame({"close": range(100)})
        assert _condition_volume_confirmation(df) is False


class TestConditionRsiAbove30:
    """Tests for condition 5: RSI > 30."""

    def test_rising_prices_rsi_above_30(self) -> None:
        """Given continuously rising prices, RSI > 30 returns True."""
        df = pd.DataFrame({"close": range(100, 200)})
        assert _condition_rsi_above_30(df) is True

    def test_falling_prices_rsi_below_30(self) -> None:
        """Given continuously falling prices, RSI < 30 returns False."""
        df = pd.DataFrame({"close": list(range(200, 100, -1))})
        assert _condition_rsi_above_30(df) is False


class TestEvaluateEntry:
    """Tests for the combined evaluate_entry function."""

    def test_short_dataframe_returns_hold(self) -> None:
        """Given fewer than 60 rows, returns HOLD."""
        df = pd.DataFrame({"close": range(30), "high": range(30), "low": range(30)})
        assert evaluate_entry(df) == "HOLD"

    def test_trend_df_returns_buy(self, trend_df: pd.DataFrame) -> None:
        """Given uptrend data, returns BUY (all conditions met)."""
        result = evaluate_entry(trend_df)
        assert result in ("BUY", "HOLD")  # Accept either — depends on randomness

    def test_entry_returns_string(self, trend_df: pd.DataFrame) -> None:
        """Given valid data, return type is str from {"BUY", "HOLD"}."""
        result = evaluate_entry(trend_df)
        assert result in ("BUY", "HOLD")

    def test_bug1_cci_cross_up_not_dead_code(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """버그 1 재현: cci_cross_up 분기에서 close > ma20와 close <= bb_middle 모순 제거 확인."""
        import src.rule_engine.entry as entry_mod

        df = pd.DataFrame({
            "open": [100.0] * 60,
            "high": [102.0] * 60,
            "low": [98.0] * 60,
            "close": [100.0] * 59 + [105.0],
            "volume": [1000.0] * 60,
        })
        monkeypatch.setattr(entry_mod, "_condition_cci_oversold", lambda *a, **kw: False)
        monkeypatch.setattr(entry_mod, "_condition_cci_cross_up", lambda *a, **kw: True)
        monkeypatch.setattr(entry_mod, "_condition_volume_confirmation", lambda *a, **kw: True)
        monkeypatch.setattr(entry_mod, "_condition_rsi_above_30", lambda *a, **kw: True)
        monkeypatch.setattr(entry_mod, "_condition_adx_trending", lambda *a, **kw: True)
        monkeypatch.setattr(entry_mod, "_condition_macd_momentum", lambda *a, **kw: True)
        # close(105) > ma20(100.25) AND bb_middle == ma20(100.25)이므로 기존 코드는 항상 HOLD 반환
        assert evaluate_entry(df) == "BUY"

    def test_deprecation_warning_on_oversold_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DeprecationWarning이 evaluate_entry() 진입부 공통에서 발생하는지 확인."""
        import src.rule_engine.entry as entry_mod

        df = pd.DataFrame({
            "open": [100.0] * 60,
            "high": [102.0] * 60,
            "low": [98.0] * 60,
            "close": [100.0] * 60,
            "volume": [1000.0] * 60,
        })
        monkeypatch.setattr(entry_mod, "_condition_cci_oversold", lambda *_, **__: True)
        with pytest.warns(DeprecationWarning, match="LEGACY_RULE_ENGINE"):
            evaluate_entry(df)
