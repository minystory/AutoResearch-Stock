"""CoreRegimeState JSON 영속화 및 stale/future snapshot fail-closed 가드 테스트."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from src.regime.core_regime import (
    CoreRegimeState,
    EngineRegime,
    RegimeSnapshot,
    guard_stale_snapshot,
    load_regime_state,
    save_regime_state,
)


def _sample_snapshot(asof: date) -> RegimeSnapshot:
    return RegimeSnapshot(
        asof=asof,
        state=EngineRegime.NORMAL_RANGE,
        vol_scalar=0.9,
        max_gross_exposure=0.72,
        allow_new_entry=True,
        allow_scale_in=True,
        forced_reduce_pct=0.0,
        hv20_ann=0.16,
        hv_ratio=1.02,
        kaufman_er=0.22,
        breadth_60=0.48,
    )


def test_regime_state_round_trip_and_missing(tmp_path: Path) -> None:
    path = tmp_path / "core_regime_state.json"
    empty_state, empty_asof = load_regime_state(path)
    assert empty_state == CoreRegimeState()
    assert empty_asof is None

    state = CoreRegimeState(
        trend_is_bull=True,
        confirmed_zone="reclaimed",
        pending_zone="above",
        pending_days=1,
        trend_stay_bars=7,
        reclaim_days=0,
        stress_active=True,
        stress_stay_bars=3,
    )
    asof = date(2026, 12, 21)
    save_regime_state(state, path, asof=asof)
    loaded, loaded_asof = load_regime_state(path)
    assert loaded == state
    assert loaded_asof == asof


@pytest.mark.parametrize(
    "payload",
    [
        "{not-json",
        "null",
        "[]",
        '{"confirmed_zone": "invalid"}',
        '{"confirmed_zone": "above", "trend_is_bull": "yes", "stress_active": false, '
        '"pending_days": 0, "trend_stay_bars": 0, "reclaim_days": 0, "stress_stay_bars": 0}',
        '{"confirmed_zone": "above", "trend_is_bull": true, "stress_active": false, '
        '"pending_days": -1, "trend_stay_bars": 0, "reclaim_days": 0, "stress_stay_bars": 0}',
        '{"confirmed_zone": "above", "trend_is_bull": true, "stress_active": false, '
        '"pending_days": 0, "trend_stay_bars": 0, "reclaim_days": 0, "stress_stay_bars": 0, '
        '"asof": 12345}',
    ],
)
def test_load_regime_state_rejects_corrupt_schema(tmp_path: Path, payload: str) -> None:
    path = tmp_path / "bad_state.json"
    path.write_text(payload, encoding="utf-8")
    with pytest.raises(ValueError):
        load_regime_state(path)


def test_guard_stale_snapshot_fail_closed() -> None:
    expected = date(2026, 12, 21)
    fresh = _sample_snapshot(date(2026, 12, 18))  # lag = 3 (허용 경계)
    assert guard_stale_snapshot(fresh, expected_date=expected, max_lag_days=3) == fresh

    stale = _sample_snapshot(date(2026, 12, 17))  # lag = 4 (차단)
    blocked_stale = guard_stale_snapshot(stale, expected_date=expected, max_lag_days=3)
    assert blocked_stale.state == EngineRegime.UNKNOWN
    assert blocked_stale.allow_new_entry is False
    assert blocked_stale.max_gross_exposure == 0.0

    future = _sample_snapshot(date(2026, 12, 22))  # 미래일(lookahead 차단)
    blocked_future = guard_stale_snapshot(future, expected_date=expected, max_lag_days=3)
    assert blocked_future.state == EngineRegime.UNKNOWN
    assert blocked_future.allow_new_entry is False

    blocked_none = guard_stale_snapshot(None, expected_date=expected)
    assert blocked_none.state == EngineRegime.UNKNOWN
    assert blocked_none.allow_new_entry is False

    with pytest.raises(ValueError, match="non-negative"):
        guard_stale_snapshot(fresh, expected_date=expected, max_lag_days=-1)
