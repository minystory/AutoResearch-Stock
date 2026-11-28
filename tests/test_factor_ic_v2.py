"""Strategy Discovery v2 — HAC t-stat·단조성·시가 상한가 가드 테스트."""
from __future__ import annotations

import math
from typing import cast

import numpy as np
import pandas as pd
import pytest

from src.backtest.kr_guard import is_open_limit_up
from src.research.factor_ic import (
    LimitUpMode,
    _hac_max_lag,
    _newey_west_t_stat,
    _quintile_monotonicity,
    _summarize,
    compute_forward_returns,
    evaluate_factor_ic,
)

HAC_T_MIN = 2.0
HAC_RATIO_MIN = 0.85
HAC_RATIO_MAX = 1.15


def _frame(
    opens: list[float], closes: list[float], start: str = "2024-01-01"
) -> pd.DataFrame:
    idx = pd.bdate_range(start, periods=len(opens))
    return pd.DataFrame(
        {
            "open": opens,
            "high": [max(o, c) for o, c in zip(opens, closes, strict=True)],
            "low": [min(o, c) for o, c in zip(opens, closes, strict=True)],
            "close": closes,
            "volume": [1_000_000] * len(opens),
        },
        index=idx,
    )


def test_open_limit_up_uses_open_price_not_close() -> None:
    row = pd.Series({"open": 13_000.0, "high": 13_000.0, "low": 10_000.0, "close": 10_000.0})
    assert is_open_limit_up(row, 10_000.0) is True
    assert is_open_limit_up(row, 0.0) is False
    calm = pd.Series({"open": 10_500.0, "close": 13_000.0})
    assert is_open_limit_up(calm, 10_000.0) is False
    assert is_open_limit_up(calm, 10_500.0) is False


def test_forward_returns_limit_up_mode_switches_open_and_close() -> None:
    prices = {
        "CLOSE_LIMIT": _frame([100.0] * 5, [100.0, 130.0, 130.0, 130.0, 130.0]),
        "OPEN_LIMIT": _frame(
            [100.0, 130.0, 130.0, 130.0, 130.0],
            [100.0, 130.0, 130.0, 130.0, 130.0],
        ),
    }
    close_mode = compute_forward_returns(prices, horizon=1)
    open_mode = compute_forward_returns(prices, horizon=1, limit_up_mode="open")
    day0 = close_mode.index[0]
    assert pd.isna(close_mode.loc[day0, "CLOSE_LIMIT"])
    assert not pd.isna(open_mode.loc[day0, "CLOSE_LIMIT"])
    assert pd.isna(open_mode.loc[day0, "OPEN_LIMIT"])
    with pytest.raises(ValueError):
        compute_forward_returns(
            prices, horizon=1, limit_up_mode=cast("LimitUpMode", "bad")
        )


def test_newey_west_t_stat_reduces_positive_autocorrelation_inflation() -> None:
    values = [0.10 + 0.02 * math.sin(i / 5.0) for i in range(80)]
    n = len(values)
    mean = sum(values) / n
    std = math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1))
    naive_t = mean / (std / math.sqrt(n))
    hac_t = _newey_west_t_stat(values, max_lag=4)
    assert 0.0 < hac_t < naive_t
    assert _newey_west_t_stat([0.1], 3) == 0.0
    assert _newey_west_t_stat([0.1] * 20, 3) == 0.0


def test_newey_west_lag_is_consistent_for_overlapping_ma_returns() -> None:
    rng = np.random.default_rng(20)
    n = 2000
    overlap = 20
    shock_std = 0.01
    shocks = rng.normal(0.0005, shock_std, n + overlap - 1)
    overlapping = np.convolve(shocks, np.ones(overlap), mode="valid")
    sample_mean = float(overlapping.mean())
    # H개 일수익률의 합은 계수 합이 H인 MA(H-1)이므로 장기분산은 H^2*sigma^2.
    true_long_run_variance = (overlap**2) * shock_std**2
    theoretical_t = sample_mean / math.sqrt(true_long_run_variance / n)
    hac_t = _newey_west_t_stat(
        list(overlapping), max_lag=_hac_max_lag(overlap, len(overlapping))
    )
    ratio = hac_t / theoretical_t
    assert HAC_RATIO_MIN <= ratio <= HAC_RATIO_MAX


def test_summarize_uses_overlap_aware_hac_lag() -> None:
    rng = np.random.default_rng(99)
    ics = list(rng.normal(0.03, 0.02, 2000))
    metrics = _summarize(20, ics, [], [])
    expected = _newey_west_t_stat(ics, max_lag=_hac_max_lag(20, len(ics)))
    assert metrics.hac_t_stat == pytest.approx(expected)
    assert metrics.hac_t_stat != pytest.approx(
        _newey_west_t_stat(ics, max_lag=19)
    )


def test_quintile_monotonicity_detects_perfect_and_degenerate_ordering() -> None:
    scores = pd.Series([float(i) for i in range(15)])
    assert _quintile_monotonicity(scores, scores) == pytest.approx(1.0)
    assert _quintile_monotonicity(scores, -scores) == pytest.approx(-1.0)
    constant = pd.Series([1.0] * 15)
    assert _quintile_monotonicity(constant, scores) is None


def _predictive_panel() -> tuple[dict[str, pd.DataFrame], pd.DataFrame, pd.DatetimeIndex]:
    rng = np.random.default_rng(7)
    idx = pd.bdate_range("2024-01-01", periods=110)
    codes = [f"C{i:02d}" for i in range(15)]
    prices: dict[str, pd.DataFrame] = {}
    for code in codes:
        rets = rng.normal(0.0005, 0.01, len(idx))
        close = 100.0 * np.cumprod(1.0 + rets)
        prices[code] = pd.DataFrame(
            {
                "open": close,
                "high": close * 1.005,
                "low": close * 0.995,
                "close": close,
                "volume": 1_000_000,
            },
            index=idx,
        )
    score_idx = idx[:80]
    fwd5 = compute_forward_returns(prices, horizon=5).loc[score_idx]
    noise = pd.DataFrame(
        rng.normal(0.0, 0.2, (80, 15)), index=score_idx, columns=codes
    )
    return prices, (fwd5 + noise).rank(axis=1), score_idx


def test_fast_fail_is_sign_aware_and_metrics_carry_hac_and_monotonicity() -> None:
    prices, panel, _ = _predictive_panel()
    positive = evaluate_factor_ic(
        "predictive", panel, prices, horizons=(5,), expected_sign=1, use_hac=True
    )
    assert positive.passed_fast_fail is True
    metrics = positive.horizons[0]
    assert metrics.hac_t_stat >= HAC_T_MIN
    assert metrics.monotonicity > 0.0

    negative = evaluate_factor_ic(
        "predictive",
        panel,
        prices,
        horizons=(5,),
        expected_sign=-1,
        use_hac=True,
    )
    assert negative.passed_fast_fail is False

    absolute = evaluate_factor_ic(
        "predictive",
        panel,
        prices,
        horizons=(5,),
        expected_sign=0,
        use_hac=True,
    )
    assert absolute.passed_fast_fail is True

    with pytest.raises(ValueError):
        evaluate_factor_ic("bad", panel, prices, expected_sign=2)


def test_legacy_defaults_keep_absolute_iid_fast_fail_contract() -> None:
    prices, panel, _ = _predictive_panel()
    reverse_panel = -panel
    legacy = evaluate_factor_ic(
        "reverse", reverse_panel, prices, horizons=(5,)
    )
    assert legacy.passed_fast_fail is True
    assert legacy.horizons[0].mean_ic < 0.0

    v2_mode = evaluate_factor_ic(
        "reverse",
        reverse_panel,
        prices,
        horizons=(5,),
        expected_sign=1,
        use_hac=True,
    )
    assert v2_mode.passed_fast_fail is False


def test_evaluate_factor_ic_passes_limit_up_mode_through() -> None:
    prices, panel, _ = _predictive_panel()
    report = evaluate_factor_ic(
        "predictive",
        panel,
        prices,
        horizons=(5,),
        limit_up_mode="open",
        use_hac=True,
    )
    assert len(report.horizons) == 1
    with pytest.raises(ValueError):
        evaluate_factor_ic(
            "predictive",
            panel,
            prices,
            limit_up_mode=cast("LimitUpMode", "bad"),
        )
