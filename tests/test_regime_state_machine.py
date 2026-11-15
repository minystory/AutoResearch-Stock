from __future__ import annotations

import pandas as pd

from src.regime.state_machine import (
    RegimePhase,
    RegimeStateMachine,
    scan_regimes,
)


def _index(closes: list[float]) -> pd.DataFrame:
    idx = pd.date_range("2024-01-01", periods=len(closes), freq="D")
    return pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1000},
        index=idx,
    )


def _machine(
    ma_window: int = 5,
    buffer: float = 0.02,
    confirm: int = 2,
    min_stay: int = 1,
    strong_threshold: float = 0.0,
) -> RegimeStateMachine:
    return RegimeStateMachine(
        ma_window=ma_window,
        buffer=buffer,
        confirm=confirm,
        min_stay=min_stay,
        strong_threshold=strong_threshold,
    )


def test_single_above_band_day_is_transition() -> None:
    index = _index([100.0] * 70 + [105.0])
    states = scan_regimes(index, list(index.index.date), _machine())
    assert states[index.index[-1].date()].phase is RegimePhase.TRANSITION


def test_two_above_band_days_confirm_bullish() -> None:
    index = _index([100.0] * 70 + [105.0, 105.0])
    states = scan_regimes(index, list(index.index.date), _machine())
    assert states[index.index[-1].date()].phase is RegimePhase.BULLISH_STRONG


def test_single_inside_day_does_not_revert_confirmed_bullish() -> None:
    index = _index([100.0] * 70 + [105.0, 105.0, 100.0])
    states = scan_regimes(index, list(index.index.date), _machine())
    assert states[index.index[-1].date()].phase is RegimePhase.TRANSITION


def test_min_stay_blocks_fast_reversal() -> None:
    index = _index([100.0] * 70 + [105.0, 105.0, 100.0, 100.0])
    states = scan_regimes(index, list(index.index.date), _machine(min_stay=3))
    assert states[index.index[-1].date()].phase is RegimePhase.BULLISH_STRONG

    index = _index([100.0] * 70 + [105.0, 105.0, 100.0, 100.0, 100.0])
    states = scan_regimes(index, list(index.index.date), _machine(min_stay=3))
    assert states[index.index[-1].date()].phase is RegimePhase.RANGE


def test_bearish_confirms_below_band() -> None:
    index = _index([100.0] * 70 + [95.0, 95.0])
    states = scan_regimes(index, list(index.index.date), _machine())
    assert states[index.index[-1].date()].phase is RegimePhase.BEARISH
