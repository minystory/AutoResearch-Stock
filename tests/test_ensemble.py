"""
Tests for src.rule_engine.ensemble — regime switching overlay.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.backtest.engine import run_backtest
from src.rule_engine.ensemble import (
    active_strategies,
    build_market_index,
    regime_history,
)


def _stock(seed: int, n: int = 200) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 10000 + np.cumsum(rng.normal(5, 80, n))
    close = np.maximum(close, 1000)
    return pd.DataFrame(
        {
            "open": close - 20,
            "high": close + 60,
            "low": close - 60,
            "close": close,
            "volume": np.full(n, 1_000_000.0),
        },
        index=pd.date_range("2023-01-01", periods=n, freq="D"),
    )


def test_build_market_index_is_coherent() -> None:
    index = build_market_index({"A": _stock(1), "B": _stock(2)})
    min_bars = 100
    assert len(index) > min_bars
    assert (index["close"] > 0).all()
    assert (index["high"] >= index[["open", "close"]].max(axis=1)).all()
    assert (index["low"] <= index[["open", "close"]].min(axis=1)).all()


def test_regime_history_ignores_future_data() -> None:
    index = build_market_index({"A": _stock(3)})
    dates = [index.index[100].date(), index.index[150].date()]
    baseline = regime_history(index, dates)

    modified = index.copy()
    modified.iloc[170:] *= 5.0  # only future data changes
    assert regime_history(modified, dates) == baseline


def test_active_strategies_mapping() -> None:
    assert active_strategies("BULLISH_TREND", 0.6) == ("growth", "vcp")
    assert active_strategies("BULLISH_TREND", 0.4) == ()
    assert active_strategies("TRANSITION", 0.5) == ("volume_momentum",)
    assert active_strategies("RANGE", 0.5) == ("vcp",)
    assert active_strategies("BEARISH_TREND", 0.5) == ()


def test_avwap_is_not_active_until_revalidated() -> None:
    """AVWAP is a deferred enhancement target, not an active candidate."""
    for regime in ("BULLISH_TREND", "TRANSITION", "RANGE", "BEARISH_TREND"):
        for strength in (0.2, 0.4, 0.6, 0.9):
            assert "avwap_pullback" not in active_strategies(regime, strength)


def test_ensemble_backtest_runs() -> None:
    n = 200
    a = _stock(4, n)
    b = _stock(5, n)
    prices = {"A": a, "B": b}
    universe = {d.date(): ["A", "B"] for d in a.index}
    out = run_backtest(prices, universe, strategy="ensemble", use_kmomentum=True)
    assert out.summary.total_trades >= 0
    assert out.equity_curve is not None


def test_unknown_strategy_still_raises() -> None:
    prices = {"A": _stock(6)}
    universe = {d.date(): ["A"] for d in prices["A"].index}
    with pytest.raises(ValueError, match="unknown k-momentum strategy"):
        run_backtest(prices, universe, strategy="nope", use_kmomentum=True)
