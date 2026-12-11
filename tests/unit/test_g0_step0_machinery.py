"""G0 + Step0 공유 기계 단위 테스트 (합성 데이터만 사용, 원장 무접촉)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.research import causal_pivots as cp_mod
from src.research import g0_checks as g0
from src.research import mtf_align as mtf
from src.research import reentry_lockout as lock_mod
from src.research import step0_diagnostics as step0

SKIP_YEAR = 2017
EXPECTED_WEEKS = 3


def _frame(n: int = 60, seed: int = 3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-01", periods=n, freq="C")
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.001, 0.01, n)))
    return pd.DataFrame(
        {
            "open": close * 0.999,
            "high": close * 1.005,
            "low": close * 0.995,
            "close": close,
            "volume": np.full(n, 1_000_000.0),
        },
        index=idx,
    )


def test_prefix_invariance_clean_passes() -> None:
    frame = _frame()

    def compute(df: pd.DataFrame) -> pd.Series:
        return df["close"] > df["close"].rolling(5).mean()

    ok, _ = g0.prefix_invariance_ok(compute, frame, [10, 30, 55])
    assert ok


def test_prefix_invariance_catches_lookahead() -> None:
    frame = _frame()

    def compute(df: pd.DataFrame) -> pd.Series:
        return df["close"].shift(-1) > df["close"]

    ok, reason = g0.prefix_invariance_ok(compute, frame, [10, 30])
    assert not ok
    assert "mismatch" in reason or "compute" in reason


def test_state_integrity() -> None:
    assert g0.state_integrity_ok([100.0, 101.0], [100.0, 50.0], [0.0, 51.0])[0]
    assert not g0.state_integrity_ok([100.0], [-1.0], [50.0])[0]
    assert not g0.state_integrity_ok([100.0], [10.0], [200.0])[0]
    assert not g0.state_integrity_ok([1.0], [1.0], [1.0, 2.0])[0]


def test_mutual_exclusion() -> None:
    assert g0.mutual_exclusion_ok([1.0, 0.0], [0.0, 1.0])[0]
    assert not g0.mutual_exclusion_ok([1.0, 0.0], [1.0, 0.0])[0]


def test_cost_double_count() -> None:
    assert g0.cost_double_count_ok([(1, 1), (1, 1)])[0]
    assert not g0.cost_double_count_ok([(1, 1), (0, 1)])[0]
    assert not g0.cost_double_count_ok([(2, 1)])[0]


def test_reentry_gap() -> None:
    assert g0.reentry_gap_ok([10], [15], 3)[0]
    assert not g0.reentry_gap_ok([10], [11], 3)[0]
    assert not g0.reentry_gap_ok([10], [11], -1)[0]


def test_fee_totals() -> None:
    assert g0.fee_totals_ok({"a": 1.0})[0]
    assert not g0.fee_totals_ok({"a": float("nan")})[0]
    assert not g0.fee_totals_ok({"a": -1.0})[0]


def test_step0_yearly_and_zero_years() -> None:
    days = list(pd.bdate_range("2016-01-01", "2018-12-31", freq="C"))
    yearly = step0.yearly_distribution([d for d in days if d.year != SKIP_YEAR][:10])
    assert set(yearly) <= {2016, 2018}
    assert SKIP_YEAR in step0.zero_trade_years(yearly, 2016, 2018)


def test_effective_flat_entries_no_overlap() -> None:
    cal = pd.DatetimeIndex(pd.bdate_range("2020-01-01", periods=30, freq="C"))
    sigs = [cal[5], cal[6], cal[7], cal[20]]
    out = step0.effective_flat_entries(sigs, cal, max_hold_days=5)
    assert out == [cal[5], cal[20]]


def test_fixed_horizon_rising_market_positive() -> None:
    idx = pd.bdate_range("2020-01-01", periods=60, freq="C")
    px = pd.Series(100.0 * (1.005 ** np.arange(60)), index=idx)
    frame = pd.DataFrame({"open": px.values, "close": px.values}, index=idx)
    res = step0.fixed_horizon_returns(frame, [(idx[10], "A")], [1, 5])
    assert res.mean_by_horizon[1] > 0
    assert res.n_entries == 1
    assert not step0.exit_overfit_flag(res.mean_by_horizon, 0.05)
    assert step0.exit_overfit_flag({1: -0.01, 5: -0.02}, 0.05)
    assert step0.turnover_drag_estimate(100.0, 0.0043) == 100.0 * 0.0043


def test_mtf_uses_completed_weeks_only() -> None:
    idx = pd.bdate_range("2021-01-04", periods=15, freq="C")
    vals = np.arange(15, dtype=float)
    daily = pd.DataFrame(
        {
            "open": vals,
            "high": vals,
            "low": vals,
            "close": vals,
            "volume": np.ones(15),
        },
        index=idx,
    )
    weekly = mtf.to_completed_weeks(daily)
    assert len(weekly) == EXPECTED_WEEKS
    mapped = mtf.map_prev_completed_week(idx, weekly, "close")
    assert mapped.iloc[0] != mapped.iloc[0]
    first_monday_val = mapped.loc["2021-01-11"]
    assert first_monday_val == weekly["close"].iloc[0]
    assert mapped.loc["2021-01-04":].isna().iloc[0]


def test_causal_pivots_confirm_with_delay() -> None:
    vals = [1.0, 2.0, 3.0, 2.0, 1.0, 0.0, 1.0, 2.0]
    series = pd.Series(vals)
    swings = cp_mod.confirmed_swings(series, left=2, right_confirm=2)
    kinds = {(p, c, k) for p, c, k in swings}
    assert (2, 4, "high") in kinds
    short = cp_mod.confirmed_swings(series, left=2, right_confirm=2, end_pos=4)
    assert short == []


def test_causal_pivots_ignores_future() -> None:
    vals = [1.0, 3.0, 2.0, 2.0, 2.0, 9.0, 9.0, 9.0]
    base = cp_mod.confirmed_swings(pd.Series(vals), left=1, right_confirm=1)
    shocked = [*vals, 1000.0, 1000.0, 1000.0]
    after = cp_mod.confirmed_swings(pd.Series(shocked), left=1, right_confirm=1)
    early = [s for s in after if s[1] < len(vals)]
    assert early == base


def test_reentry_lockout() -> None:
    lock = lock_mod.ReentryLockout()
    assert lock.update(False) is False
    lock.on_stop()
    assert lock.update(False) is True
    assert lock.update(True) is False
    assert lock.update(False) is False
