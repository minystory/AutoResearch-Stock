"""Feature Engine 테스트.

09_FEATURE_ENGINE.md §24 근거.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from trading_engine.features.engine import FeatureEngine


def _ohlcv(n: int = 200) -> pd.DataFrame:
    """랜덤워크 OHLCV 데이터 생성."""
    rng = np.random.default_rng(42)
    close = 100.0 + np.cumsum(rng.normal(0, 2, n))
    return pd.DataFrame(
        {
            "timestamp": pd.date_range("2023-01-02", periods=n, freq="B"),
            "symbol": ["005930"] * n,
            "open": close + rng.normal(0, 0.5, n),
            "high": close + np.abs(rng.normal(2, 1, n)),
            "low": close - np.abs(rng.normal(2, 1, n)),
            "close": close,
            "volume": np.abs(rng.normal(10000, 2000, n)),
        }
    )


def test_compute_returns_dataframe() -> None:
    df = _ohlcv(200)
    engine = FeatureEngine()
    result = engine.compute(df)
    assert len(result) == 200
    assert "rsi_14" in result.columns
    assert "cci_20" in result.columns


def test_warmup_nan() -> None:
    """Warmup 이전 구간은 NaN (09 §13)."""
    df = _ohlcv(200)
    engine = FeatureEngine()
    result = engine.compute(df)
    # 처음 60개는 MA60 warmup 필요 → NaN
    assert pd.isna(result["ma60"].iloc[30])
    # 120 이후는 모든 값이 계산됨
    assert not pd.isna(result["rsi_14"].iloc[150])


def test_rsi_range() -> None:
    """RSI는 0~100 범위 (09 §19.1)."""
    df = _ohlcv(300)
    engine = FeatureEngine()
    result = engine.compute(df)
    valid = result["rsi_14"].dropna()
    assert (valid >= 0).all()
    assert (valid <= 100).all()


def test_close_position_range() -> None:
    """close_position은 0~1 범위."""
    df = _ohlcv(200)
    engine = FeatureEngine()
    result = engine.compute(df)
    valid = result["close_position"].dropna()
    assert (valid >= 0).all()
    assert (valid <= 1).all()


def test_compute_latest() -> None:
    """Batch와 Live 일관성 (09 §16)."""
    df = _ohlcv(200)
    engine = FeatureEngine()
    batch = engine.compute(df)
    latest = engine.compute_latest(df, "005930")

    last_batch = batch.iloc[-1]
    assert latest.rsi_14 == pytest.approx(last_batch["rsi_14"], nan_ok=True) or (
        pd.isna(latest.rsi_14) and pd.isna(last_batch["rsi_14"])
    )


def test_no_lookahead() -> None:
    """미래 데이터 추가되어도 과거 Feature 불변 (09 §24.1)."""
    df = _ohlcv(200)
    engine = FeatureEngine()
    partial = engine.compute(df.iloc[:150])
    full = engine.compute(df)
    # 과거 구간 Feature 일치
    for col in ["rsi_14", "ma20"]:
        p = partial[col].dropna()
        f = full[col].iloc[:150].dropna()
        if len(p) > 0:
            assert p.iloc[-1] == f.iloc[-1]


def test_empty_data() -> None:
    engine = FeatureEngine()
    result = engine.compute_latest(pd.DataFrame())
    assert result.symbol == ""
