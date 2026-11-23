"""Residual attribution seam tests: OLS alpha/beta, HAC t-stat, edge ratio, rolling stability."""

# ruff: noqa: PLR2004

from __future__ import annotations

import pytest

from src.research.attribution import AttributionError, decompose_returns


def _market_and_strategy(
    count: int = 120, alpha: float = 0.001, beta: float = 1.5
) -> tuple[list[float], list[float]]:
    market = [((index % 13) - 6) * 0.002 for index in range(count)]
    noise = [(-1 if index % 2 else 1) * 0.0002 for index in range(count)]
    strategy = [alpha + beta * factor + error for factor, error in zip(market, noise, strict=True)]
    return market, strategy


def test_recovers_alpha_beta_and_explained_variance() -> None:
    market, strategy = _market_and_strategy()

    result = decompose_returns(strategy, {"market": market})

    assert result.observation_count == 120
    assert result.alpha_periodic == pytest.approx(0.001, abs=3e-6)
    assert result.alpha_annualized == pytest.approx(0.252, abs=1e-3)
    assert result.beta["market"] == pytest.approx(1.5, abs=0.01)
    assert result.r_squared > 0.99
    assert result.residual_volatility_annualized > 0
    assert result.residual_edge_ratio is not None
    assert result.residual_edge_ratio > 10
    assert result.alpha_t_stat is not None
    assert result.alpha_t_stat > 2


def test_rolling_stability_counts_positive_alpha_windows() -> None:
    market, strategy = _market_and_strategy()

    result = decompose_returns(strategy, {"market": market}, rolling_window=40)

    assert result.rolling_windows > 0
    assert result.rolling_positive_fraction == 1.0
    assert result.verdict == "RESIDUAL_EDGE"


def test_missing_rolling_history_fails_closed() -> None:
    market, strategy = _market_and_strategy()

    result = decompose_returns(strategy, {"market": market})

    assert result.rolling_windows == 0
    assert result.rolling_positive_fraction is None
    assert result.verdict == "RESIDUAL_FRAGILE"
    assert result.rolling_reason is not None


def test_zero_alpha_strategy_is_baseline_explained() -> None:
    market, strategy = _market_and_strategy(alpha=0.0)

    result = decompose_returns(strategy, {"market": market}, rolling_window=40)

    assert result.verdict == "BASELINE_EXPLAINED"
    assert result.residual_edge_ratio is not None
    assert abs(result.residual_edge_ratio) < 1


def test_rejects_misaligned_series() -> None:
    market, strategy = _market_and_strategy()

    with pytest.raises(AttributionError, match="same number of observations"):
        decompose_returns(strategy, {"market": market[:-1]})


def test_rejects_constant_factor() -> None:
    strategy = [0.001 * index for index in range(60)]

    with pytest.raises(AttributionError, match="zero variance"):
        decompose_returns(strategy, {"flat": [0.01] * 60})
