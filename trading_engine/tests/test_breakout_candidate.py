"""돌파(BreakoutCandidate) 및 직전 N일 고점 피처 단위 테스트."""

# ruff: noqa: DTZ001

from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from trading_engine.features.engine import FeatureEngine
from trading_engine.strategy.breakout import BreakoutCandidate, BreakoutParameters
from trading_engine.strategy.context import StrategyContext


def _ohlcv(n: int = 80) -> pd.DataFrame:
    dates = pd.bdate_range("2023-01-02", periods=n)
    close = np.full(n, 50_000.0)
    high = np.full(n, 51_000.0)
    low = np.full(n, 49_000.0)
    open_px = np.full(n, 49_500.0)
    volume = np.full(n, 100_000.0)
    return pd.DataFrame(
        {
            "timestamp": dates,
            "symbol": ["005930"] * n,
            "open": open_px,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        }
    )


def test_feature_engine_prev_high_20_and_55_are_causal() -> None:
    """prev_high_20/55는 당일 고점을 제외한 직전 N봉 최고가여야 한다."""
    df = _ohlcv(80)
    df.loc[79, "high"] = 99_999.0  # 당일 급등 고점이 prev_high에 섞이면 안 됨
    df.loc[78, "high"] = 55_000.0
    df.loc[30, "high"] = 60_000.0  # 55일 창 내, 20일 창 외

    fe = FeatureEngine()
    full = fe.compute(df)
    assert full["prev_high_20"].iloc[79] == pytest.approx(55_000.0)
    assert full["prev_high_55"].iloc[79] == pytest.approx(60_000.0)

    # prefix 불변성 검증
    partial = fe.compute(df.iloc[:75])
    pd.testing.assert_series_equal(full["prev_high_20"].iloc[:75], partial["prev_high_20"])

    latest = fe.compute_latest(df, "005930")
    assert latest.prev_high_20 == pytest.approx(55_000.0)
    assert latest.prev_high_55 == pytest.approx(60_000.0)


def test_breakout_candidate_detects_clean_breakout_and_rejects_noise() -> None:
    """BreakoutCandidate는 거래량·마감강도·과열상한을 모두 통과한 돌파만 허용한다."""
    detector = BreakoutCandidate(
        BreakoutParameters(
            lookback_bars=20,
            min_rvol_med20=1.2,
            min_close_position=0.6,
            require_bullish_bar=True,
            max_extension_atr=2.0,
        )
    )
    ts = datetime(2023, 6, 15)
    base_feats = {
        "close": 52_000.0,
        "prev_high_20": 51_000.0,
        "rvol_med_20": 1.5,
        "close_position": 0.8,
        "body_pct": 0.02,
        "atr_14": 1_000.0,
    }

    cand = detector.detect(StrategyContext(timestamp=ts, symbol="005930", features=base_feats))
    assert cand is not None
    assert "breakout_20" in cand.reason

    # 고점 미돌파 -> None
    no_break = dict(base_feats, close=51_000.0)
    assert (
        detector.detect(StrategyContext(timestamp=ts, symbol="005930", features=no_break))
        is None
    )

    # 거래량 부족 -> None
    low_vol = dict(base_feats, rvol_med_20=0.9)
    assert detector.detect(StrategyContext(timestamp=ts, symbol="005930", features=low_vol)) is None

    # 윗꼬리(마감강도 부족) -> None
    weak_close = dict(base_feats, close_position=0.35)
    assert (
        detector.detect(StrategyContext(timestamp=ts, symbol="005930", features=weak_close)) is None
    )

    # 과도 이격 돌파 (> 2.0 ATR) -> None
    over_ext = dict(base_feats, close=55_000.0)
    assert (
        detector.detect(StrategyContext(timestamp=ts, symbol="005930", features=over_ext)) is None
    )
