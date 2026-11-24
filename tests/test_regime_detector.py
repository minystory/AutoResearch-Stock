"""detect_regime 경계 동작 고정 테스트 (죽은 분기 제거 후에도 동일)."""
from __future__ import annotations

import pandas as pd
import pytest

from src.regime import detector
from src.regime.detector import Regime, detect_regime


def _frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "open": [100.0] * 70,
            "high": [101.0] * 70,
            "low": [99.0] * 70,
            "close": [100.0] * 70,
            "volume": [1000.0] * 70,
        },
        index=pd.date_range("2024-01-01", periods=70, freq="D"),
    )


def _metrics(trend_direction: float, strength: float = 0.6, momentum: float = 0.6) -> dict:
    return {
        "trend_direction": trend_direction,
        "trend_strength": strength,
        "momentum": momentum,
    }


def test_above_upper_band_is_bullish_trend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        detector, "compute_metrics", lambda features: _metrics(0.56, 0.6, 0.5)
    )
    assert detect_regime(_frame()) is Regime.BULLISH_TREND


def test_below_lower_band_is_bearish_trend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        detector, "compute_metrics", lambda features: _metrics(0.44, 0.6, 0.4)
    )
    assert detect_regime(_frame()) is Regime.BEARISH_TREND


def test_middle_band_is_transition(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        detector, "compute_metrics", lambda features: _metrics(0.50, 0.6, 0.5)
    )
    assert detect_regime(_frame()) is Regime.TRANSITION
