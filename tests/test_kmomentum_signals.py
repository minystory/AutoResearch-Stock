"""
Tests for src/rule_engine/kmomentum.py — 4 K-momentum signal modules.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.rule_engine.kmomentum import (
    dispatch,
    exit_avwap_pullback,
    exit_growth,
    exit_vcp,
    exit_volume_momentum,
    signal_avwap_pullback,
    signal_growth,
    signal_vcp,
    signal_volume_momentum,
)


def _frame(close: np.ndarray, volume: np.ndarray, start: str = "2023-01-01") -> pd.DataFrame:
    close = np.asarray(close, dtype=float)
    return pd.DataFrame(
        {
            "open": close - 10,
            "high": close + 30,
            "low": close - 30,
            "close": close,
            "volume": np.asarray(volume, dtype=float),
        },
        index=pd.date_range(start=start, periods=len(close), freq="D"),
    )


@pytest.fixture
def growth_df() -> pd.DataFrame:
    """230-day mild uptrend with dip-then-breakout and volume spike."""
    np.random.seed(11)
    n = 230
    trend = np.linspace(10000, 12500, n) + np.cumsum(np.random.normal(0, 40, n))
    trend = np.maximum(trend, 100)
    trend[-12:-2] *= np.linspace(1.0, 0.94, 10)
    trend[-1] = trend[:-1].max() + 60
    volume = np.full(n, 1_000_000.0)
    volume[-1] = 2_000_000.0
    return _frame(trend, volume)


@pytest.fixture
def limit_up_df() -> pd.DataFrame:
    """Flat base with a +29.95% limit-up close on the last day."""
    np.random.seed(3)
    n = 60
    close = 10000 + np.cumsum(np.random.normal(0, 15, n))
    close[-1] = 10000 * 1.2995
    df = _frame(close, np.full(n, 1_000_000.0))
    df.iloc[-1, df.columns.get_loc("high")] = 10000 * 1.30
    return df


@pytest.fixture
def non_vcp_df() -> pd.DataFrame:
    """Constant-amplitude chop — no contraction sequence."""
    n = 90
    t = np.arange(n)
    close = 10000 + 300 * np.sin(2 * np.pi * t / 18)
    return _frame(close, np.full(n, 1_000_000.0))


@pytest.fixture
def vcp_buy_df() -> pd.DataFrame:
    """Three shrinking pullbacks (-20%/-12.5%/-5.5%) then a 60-day-base breakout."""
    seg1 = np.linspace(12000, 9600, 21)[:-1]
    seg2 = np.linspace(9600, 11200, 11)[:-1]
    seg3 = np.linspace(11200, 9800, 21)[:-1]
    seg4 = np.linspace(9800, 10800, 11)[:-1]
    seg5 = np.linspace(10800, 10200, 15)[:-1]
    seg6 = np.linspace(10200, 12150, 12)
    close = np.concatenate([seg1, seg2, seg3, seg4, seg5, seg6])
    n = len(close)
    volume = np.linspace(1_500_000, 800_000, n)
    volume[-1] = 3_000_000.0
    return _frame(close, volume)


@pytest.fixture
def vcp_early_spike_df() -> pd.DataFrame:
    """Early 12500 spike inside the 60-day window, then a 2-contraction base.

    The close breaks the contraction-run start (12000) but not the 60-day
    high (12500): only a run-start pivot signals BUY here.
    """
    seg0 = np.array([11500.0, 11800.0, 12500.0, 12200.0, 11800.0, 11500.0])
    seg1 = np.linspace(11500, 12000, 8)[:-1]
    seg2 = np.linspace(12000, 10800, 18)[:-1]
    seg3 = np.linspace(10800, 11600, 9)[:-1]
    seg4 = np.linspace(11600, 10788, 13)[:-1]
    seg5 = np.linspace(10788, 12100, 12)
    close = np.concatenate([seg0, seg1, seg2, seg3, seg4, seg5])
    n = len(close)
    volume = np.linspace(1_500_000, 800_000, n)
    volume[-1] = 3_000_000.0
    return _frame(close, volume)


@pytest.fixture
def vcp_two_contraction_df() -> pd.DataFrame:
    """Two shrinking pullbacks (-10%/-7%) over a 60-day base, then breakout."""
    lead = np.linspace(11500, 12000, 8)[:-1]
    seg1 = np.linspace(12000, 10800, 20)[:-1]
    seg2 = np.linspace(10800, 11600, 10)[:-1]
    seg3 = np.linspace(11600, 10788, 15)[:-1]
    seg4 = np.linspace(10788, 12100, 12)
    close = np.concatenate([lead, seg1, seg2, seg3, seg4])
    n = len(close)
    volume = np.linspace(1_500_000, 800_000, n)
    volume[-1] = 3_000_000.0
    return _frame(close, volume)


@pytest.fixture
def stop_hit_df() -> pd.DataFrame:
    """Steady decline through any reasonable stop."""
    close = np.linspace(11000, 8800, 30)
    return _frame(close, np.full(30, 1_000_000.0))


@pytest.fixture
def trend_df() -> pd.DataFrame:
    """Steady climb — no exit trigger."""
    close = np.linspace(9000, 12000, 40)
    return _frame(close, np.full(40, 1_000_000.0))


def test_growth_requires_ma_stack_and_20d_high(growth_df: pd.DataFrame) -> None:
    assert signal_growth(growth_df) == "BUY"


def test_volume_blocks_limit_up(limit_up_df: pd.DataFrame) -> None:
    assert signal_volume_momentum(limit_up_df) == "HOLD"


def test_vcp_needs_contraction_sequence(non_vcp_df: pd.DataFrame) -> None:
    assert signal_vcp(non_vcp_df) == "HOLD"


def test_vcp_detects_shrinking_contractions(vcp_buy_df: pd.DataFrame) -> None:
    assert signal_vcp(vcp_buy_df) == "BUY"


def test_vcp_accepts_two_contractions_over_sixty_day_base(
    vcp_two_contraction_df: pd.DataFrame,
) -> None:
    assert signal_vcp(vcp_two_contraction_df) == "BUY"


def test_vcp_breaks_run_start_pivot_below_sixty_day_high(
    vcp_early_spike_df: pd.DataFrame,
) -> None:
    assert signal_vcp(vcp_early_spike_df) == "BUY"


def test_stop_hit_exits(stop_hit_df: pd.DataFrame) -> None:
    assert exit_vcp(entry_price=10000, df=stop_hit_df) == "EXIT"
    assert exit_growth(entry_price=10000, df=stop_hit_df) == "EXIT"


def test_trend_intact_holds(trend_df: pd.DataFrame) -> None:
    anchor = trend_df.index[0].date()
    assert exit_avwap_pullback(entry_price=9000, df=trend_df, anchor_date=anchor) == "HOLD"
    assert exit_volume_momentum(entry_price=9000, df=trend_df) == "HOLD"


def test_avwap_exit_uses_fixed_anchor() -> None:
    """The exit must use the entry anchor, not today's drifted anchor."""
    decline = np.linspace(20000, 10000, 30)
    recovery = np.linspace(10000, 12000, 21)
    close = np.concatenate([decline, recovery])
    volume = np.full(len(close), 1_000_000.0)
    spike_index = 45
    volume[spike_index] = 5_000_000.0  # recent spike: daily resolve_anchor picks this
    df = _frame(close, volume, "2023-01-01")
    df["open"] = df["close"].shift(1).fillna(df["close"])  # no gap-up days
    early = df.index[0].date()
    recent = df.index[spike_index].date()
    assert exit_avwap_pullback(entry_price=10000, df=df, anchor_date=early) == "EXIT"
    assert exit_avwap_pullback(entry_price=10000, df=df, anchor_date=recent) == "HOLD"


@pytest.fixture
def avwap_buy_df() -> pd.DataFrame:
    """Climb with a mid dip to EMA20, then bull reversal to a new high."""
    np.random.seed(5)
    n = 70
    trend = np.linspace(10000, 13500, n) + np.cumsum(np.random.normal(0, 25, n))
    trend = np.maximum(trend, 100)
    trend[-8:-3] *= np.linspace(1.0, 0.955, 5)
    trend[-1] = trend[:-1].max() + 40
    volume = np.full(n, 1_000_000.0)
    volume[-1] = 2_500_000.0
    return _frame(trend, volume)


@pytest.fixture
def avwap_breakdown_df() -> pd.DataFrame:
    """Steady decline below its own AVWAP."""
    close = np.linspace(13000, 9500, 70)
    return _frame(close, np.full(70, 1_000_000.0))


def test_avwap_pullback_triggers_on_reversal(avwap_buy_df: pd.DataFrame) -> None:
    assert signal_avwap_pullback(avwap_buy_df, anchor_idx=0) == "BUY"


def test_avwap_breakdown_holds(avwap_breakdown_df: pd.DataFrame) -> None:
    assert signal_avwap_pullback(avwap_breakdown_df, anchor_idx=0) == "HOLD"


def test_dispatch_routes_strategies(growth_df: pd.DataFrame) -> None:
    assert dispatch(growth_df, strategy="growth") == signal_growth(growth_df)
    with pytest.raises(ValueError, match="unknown k-momentum strategy"):
        dispatch(growth_df, strategy="nope")
