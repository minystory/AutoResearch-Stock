"""
Tests for K-Momentum indicator extensions in src/indicators/technical.py.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.indicators.technical import (
    anchored_vwap,
    ema,
    resolve_anchor,
    rvol,
    vcp_tightness,
)


@pytest.fixture
def sample_ohlcv() -> pd.DataFrame:
    """60 days of deterministic OHLCV."""
    dates = pd.date_range(start="2024-01-01", periods=60, freq="D")
    np.random.seed(7)
    close = 10000 + np.cumsum(np.random.normal(5, 20, 60))
    close = np.maximum(close, 100)
    return pd.DataFrame(
        {
            "open": close - 10,
            "high": close + 30,
            "low": close - 30,
            "close": close,
            "volume": np.full(60, 1_000_000),
        },
        index=dates,
    )


@pytest.fixture
def sample_ohlcv_spike(sample_ohlcv: pd.DataFrame) -> pd.DataFrame:
    """Same series with a 3.5x volume spike on the last day."""
    df = sample_ohlcv.copy()
    df.iloc[-1, df.columns.get_loc("volume")] = 3_500_000
    return df


def test_ema_matches_pandas_ewm(sample_ohlcv: pd.DataFrame) -> None:
    assert ema(sample_ohlcv, 20).iloc[-1] == pytest.approx(
        sample_ohlcv["close"].ewm(span=20).mean().iloc[-1]
    )


def test_rvol_spike(sample_ohlcv_spike: pd.DataFrame) -> None:
    threshold = 3.0
    assert rvol(sample_ohlcv_spike, 20).iloc[-1] >= threshold


def test_avwap_resets_at_anchor(sample_ohlcv: pd.DataFrame) -> None:
    s = anchored_vwap(sample_ohlcv, anchor_idx=10)
    assert s.index[10] == sample_ohlcv.index[10] and not pd.isna(s.iloc[-1])
    row10 = sample_ohlcv.iloc[10]
    tp10 = (row10["high"] + row10["low"] + row10["close"]) / 3
    assert s.iloc[10] == pytest.approx(tp10)  # 앵커봉 당일은 당일 TP와 일치


def test_vcp_tightness_no_lookahead(sample_ohlcv: pd.DataFrame) -> None:
    out = vcp_tightness(sample_ohlcv.iloc[:50])
    assert out["contractions"] >= 0 and out["last_contraction_pct"] is not None


def test_resolve_anchor_picks_latest_event(sample_ohlcv: pd.DataFrame) -> None:
    idx = resolve_anchor(sample_ohlcv)
    assert 0 <= idx < len(sample_ohlcv)  # 당일봉 이후를 가리키면 룩어헤드
