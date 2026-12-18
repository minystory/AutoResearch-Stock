"""CCI9 A2 눌림목 전략 및 cci_9 피처 테스트 (Trading Engine V2)."""

# ruff: noqa: DTZ001, ANN003

from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd

from trading_engine.features.engine import FeatureEngine
from trading_engine.strategy.baseline import create_baseline
from trading_engine.strategy.cci9_pullback import create_cci9_pullback
from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.models import MarketState, SignalAction

NOW = datetime(2024, 6, 15, 9, 0)


def _ctx(**kwargs) -> StrategyContext:
    defaults = {
        "timestamp": NOW,
        "symbol": "005930",
        "position_held": False,
        "has_sufficient_history": True,
        "market_state": MarketState.TREND_UP,
    }
    defaults.update(kwargs)
    return StrategyContext(**defaults)


def _ohlcv(n: int = 260) -> pd.DataFrame:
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


# ---------------------------------------------------------------------------
# FeatureEngine cci_9 additive
# ---------------------------------------------------------------------------


def test_feature_engine_has_cci9_and_no_lookahead() -> None:
    df = _ohlcv(260)
    fe = FeatureEngine()
    full = fe.compute(df)
    assert "cci_9" in full.columns
    assert "cci_20" in full.columns
    latest = fe.compute_latest(df, "005930")
    assert latest.cci_9 is not None
    assert latest.cci_9 == full["cci_9"].iloc[-1] or (
        pd.isna(latest.cci_9) and pd.isna(full["cci_9"].iloc[-1])
    )
    partial = fe.compute(df.iloc[:180])
    p = partial["cci_9"].dropna()
    f = full["cci_9"].iloc[:180].dropna()
    if len(p) > 0:
        assert p.iloc[-1] == f.iloc[-1]


# ---------------------------------------------------------------------------
# CCI9 A2 entry
# ---------------------------------------------------------------------------


def test_cci9_a2_buy_cross() -> None:
    engine = create_cci9_pullback()
    ctx = _ctx(features={"cci_9": -80.0, "cci_9_prev": -120.0, "volume_ratio_20": 1.5})
    signal = engine.on_bar(ctx)
    assert signal.action == SignalAction.BUY
    assert "cci9_a2" in signal.reason


def test_cci9_requires_volume_confirmation() -> None:
    engine = create_cci9_pullback()
    low_vol = _ctx(features={"cci_9": -80.0, "cci_9_prev": -120.0, "volume_ratio_20": 0.99})
    missing_vol = _ctx(features={"cci_9": -80.0, "cci_9_prev": -120.0})
    at_threshold = _ctx(features={"cci_9": -80.0, "cci_9_prev": -120.0, "volume_ratio_20": 1.0})
    assert engine.on_bar(low_vol).action == SignalAction.HOLD
    assert engine.on_bar(missing_vol).action == SignalAction.HOLD
    assert engine.on_bar(at_threshold).action == SignalAction.BUY


def test_cci9_no_entry_without_prior_below() -> None:
    engine = create_cci9_pullback()
    ctx = _ctx(features={"cci_9": -80.0, "cci_9_prev": -90.0, "volume_ratio_20": 1.5})
    assert engine.on_bar(ctx).action == SignalAction.HOLD


def test_cci9_no_entry_still_below() -> None:
    engine = create_cci9_pullback()
    ctx = _ctx(features={"cci_9": -110.0, "cci_9_prev": -120.0, "volume_ratio_20": 1.5})
    assert engine.on_bar(ctx).action == SignalAction.HOLD


def test_cci9_entry_blocked_by_bad_market_state() -> None:
    engine = create_cci9_pullback()
    for state in (MarketState.TREND_DOWN, MarketState.HIGH_VOLATILITY):
        ctx = _ctx(
            market_state=state,
            features={"cci_9": -80.0, "cci_9_prev": -120.0, "volume_ratio_20": 1.5},
        )
        assert engine.on_bar(ctx).action == SignalAction.HOLD


def test_cci9_no_reentry_while_holding() -> None:
    engine = create_cci9_pullback()
    ctx = _ctx(
        position_held=True,
        features={"cci_9": -120.0, "cci_9_prev": -110.0},
    )
    # 보유 중이고 청산 조건 미충족 → HOLD
    assert engine.on_bar(ctx).action == SignalAction.HOLD


# ---------------------------------------------------------------------------
# ExitPolicy: ATR 손절 / MA20 이탈 / CCI9 > 100 / 시간손절
# ---------------------------------------------------------------------------


def test_cci9_exit_atr_stop() -> None:
    engine = create_cci9_pullback()
    ctx = _ctx(
        position_held=True,
        entry_price=100.0,
        current_price=95.0,
        features={"cci_9": -20.0, "atr_pct": 0.025, "close_ma20": 0.01},
    )
    signal = engine.on_bar(ctx)
    assert signal.action == SignalAction.SELL
    assert "atr_stop" in signal.reason


def test_cci9_exit_trend_break() -> None:
    engine = create_cci9_pullback()
    ctx = _ctx(
        position_held=True,
        entry_price=100.0,
        current_price=100.0,
        features={"cci_9": 0.0, "atr_pct": 0.02, "close_ma20": -0.01},
    )
    signal = engine.on_bar(ctx)
    assert signal.action == SignalAction.SELL
    assert "trend_break" in signal.reason


def test_cci9_exit_cci_overbought() -> None:
    engine = create_cci9_pullback()
    ctx = _ctx(
        position_held=True,
        entry_price=100.0,
        current_price=105.0,
        features={"cci_9": 120.0, "atr_pct": 0.02, "close_ma20": 0.01},
    )
    signal = engine.on_bar(ctx)
    assert signal.action == SignalAction.SELL
    assert "cci_overbought" in signal.reason


def test_cci9_exit_time_stop() -> None:
    engine = create_cci9_pullback()
    ctx = _ctx(
        position_held=True,
        bars_since_entry=20,
        entry_price=100.0,
        current_price=101.0,
        features={"cci_9": 0.0, "atr_pct": 0.02, "close_ma20": 0.01},
    )
    signal = engine.on_bar(ctx)
    assert signal.action == SignalAction.SELL
    assert "time_stop" in signal.reason


def test_cci9_hold_when_no_exit_condition() -> None:
    engine = create_cci9_pullback()
    ctx = _ctx(
        position_held=True,
        bars_since_entry=5,
        entry_price=100.0,
        current_price=101.0,
        features={"cci_9": 20.0, "atr_pct": 0.02, "close_ma20": 0.01},
    )
    assert engine.on_bar(ctx).action == SignalAction.HOLD


# ---------------------------------------------------------------------------
# Baseline 불변 / Factory 분리
# ---------------------------------------------------------------------------


def test_baseline_still_independent() -> None:
    baseline = create_baseline()
    ctx = _ctx(features={"rsi_14": 28.0, "cci_20": -145.0})
    assert baseline.on_bar(ctx).action == SignalAction.BUY
    # CCI9 전략은 cci_20/rsi만으로는 진입하지 않는다
    assert create_cci9_pullback().on_bar(ctx).action == SignalAction.HOLD
