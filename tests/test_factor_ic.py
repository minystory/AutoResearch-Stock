"""Rank IC & 5분위 스프레드 Fast-Fail 하네스 테스트."""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.research.factor_ic import compute_forward_returns, evaluate_factor_ic

SCORE_DAYS = 80
PRICE_DAYS = 110
N_CODES = 15
PREDICTIVE_NOISE_SCALE = 0.2
RETURN_TOLERANCE = 1e-9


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


def test_forward_returns_start_at_next_open_and_skip_halted_or_limit_up() -> None:
    prices = {
        "A": _frame([100.0] * 5, [100.0, 100.0, 110.0, 110.0, 110.0]),
        "B": _frame([100.0, 0.0, 100.0, 100.0, 100.0], [100.0] * 5),
        "C": _frame([100.0] * 5, [100.0, 130.0, 130.0, 130.0, 130.0]),
    }
    out = compute_forward_returns(prices, horizon=1)
    day0 = out.index[0]
    assert abs(float(out.loc[day0, "A"]) - 0.10) < RETURN_TOLERANCE
    assert pd.isna(out.loc[day0, "B"])
    assert pd.isna(out.loc[day0, "C"])


def test_rank_ic_handles_constant_and_small_cross_section_gracefully() -> None:
    idx = pd.bdate_range("2024-01-01", periods=20)
    small_prices = {
        code: _frame([100.0] * 20, [100.0 + i for i in range(20)])
        for code in ("A", "B", "C")
    }
    small_panel = pd.DataFrame(1.0, index=idx, columns=["A", "B", "C"])
    report = evaluate_factor_ic("small", small_panel, small_prices)
    assert report.passed_fast_fail is False
    for metrics in report.horizons:
        assert metrics.days_evaluated == 0
        assert metrics.mean_ic == 0.0
        assert metrics.ic_t_stat == 0.0

    many_codes = [f"S{i:02d}" for i in range(12)]
    many_prices = {
        code: _frame([100.0] * 20, [100.0 + i for i in range(20)])
        for code in many_codes
    }
    const_panel = pd.DataFrame(1.0, index=idx, columns=many_codes)
    const_report = evaluate_factor_ic("const", const_panel, many_prices)
    assert const_report.passed_fast_fail is False
    for metrics in const_report.horizons:
        assert metrics.days_evaluated == 0


def test_evaluate_factor_ic_passes_predictive_signal_and_fails_noise() -> None:
    rng = np.random.default_rng(42)
    idx = pd.bdate_range("2024-01-01", periods=PRICE_DAYS)
    codes = [f"C{i:02d}" for i in range(N_CODES)]
    prices: dict[str, pd.DataFrame] = {}
    for code in codes:
        rets = rng.normal(0.0005, 0.01, PRICE_DAYS)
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
    score_idx = idx[:SCORE_DAYS]
    fwd5 = compute_forward_returns(prices, horizon=5).loc[score_idx]
    noise = pd.DataFrame(
        rng.normal(0.0, PREDICTIVE_NOISE_SCALE, (SCORE_DAYS, N_CODES)),
        index=score_idx,
        columns=codes,
    )
    good_panel = (fwd5 + noise).rank(axis=1)
    good = evaluate_factor_ic("predictive", good_panel, prices)
    assert good.passed_fast_fail is True

    zero_panel = pd.DataFrame(0.0, index=score_idx, columns=codes)
    bad = evaluate_factor_ic("zero", zero_panel, prices)
    assert bad.passed_fast_fail is False
