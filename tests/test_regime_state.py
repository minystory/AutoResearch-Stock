"""
Tests for src.regime.state — ATR-ratio helpers used by the sizing fast path.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.regime.state import (
    ATR_RATIO_BARS,
    MarketState,
    adapt_parameters,
    atr_ratio_of,
    position_scale_of,
)


@pytest.fixture
def frame() -> pd.DataFrame:
    rng = np.random.default_rng(3)
    n = 120
    close = 10000 + np.cumsum(rng.normal(0, 120, n))
    close = np.maximum(close, 1000)
    return pd.DataFrame(
        {
            "open": close - 20,
            "high": close + 60,
            "low": close - 60,
            "close": close,
            "volume": rng.integers(100_000, 1_000_000, n).astype(float),
        },
        index=pd.date_range("2024-01-01", periods=n, freq="D"),
    )


def test_atr_ratio_of_is_suffix_invariant(frame: pd.DataFrame) -> None:
    """The trailing 34-bar suffix must yield the same ATR ratio."""
    assert atr_ratio_of(frame.iloc[-ATR_RATIO_BARS:]) == pytest.approx(atr_ratio_of(frame))


def test_position_scale_matches_adapt_parameters(frame: pd.DataFrame) -> None:
    """K-momentum fast path must size identically to adapt_parameters."""
    state = MarketState(frame)
    assert position_scale_of(state.atr_ratio) == pytest.approx(
        adapt_parameters(state)["position_scale"]
    )


def test_position_scale_clips_bounds() -> None:
    assert position_scale_of(10.0) == pytest.approx(0.2)
    assert position_scale_of(0.1) == pytest.approx(2.0)
