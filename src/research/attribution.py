"""Typed residual-attribution seam over the vendored MIT analyzer.

Public entry point: :func:`decompose_returns`. Fits an intercept OLS model,
reports Newey-West (HAC) alpha inference, the residual edge ratio, and
rolling-window stability. Pure function: no I/O.

Engine vendored unchanged from ``tradermonty/claude-trading-skills``
(see ``_vendor/NOTICE.md``).
"""

# ruff: noqa: PLR0913

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from src.research._vendor import residual_edge as _engine

DEFAULT_THRESHOLDS: dict[str, float] = {
    "baseline_explained_r2_min": 0.75,
    "weak_edge_ratio_max": 0.50,
    "residual_edge_ratio_min": 0.75,
    "alpha_t_stat_min": 2.0,
    "rolling_positive_fraction_min": 0.60,
}
EPSILON = 1e-12
MIN_ROLLING_WINDOWS = 2


class AttributionError(ValueError):
    """Raised when the attribution input cannot produce a valid fit."""


@dataclass(frozen=True, slots=True)
class AttributionResult:
    """Residual-edge diagnostics for one strategy vs declared baselines."""

    observation_count: int
    alpha_periodic: float
    alpha_annualized: float
    alpha_t_stat: float | None
    beta: dict[str, float]
    residual_volatility_periodic: float
    residual_volatility_annualized: float
    residual_edge_ratio: float | None
    r_squared: float
    adjusted_r_squared: float
    hac_lags: int
    rolling_windows: int
    rolling_positive_fraction: float | None
    rolling_reason: str | None
    verdict: str
    reasons: tuple[str, ...]


def decompose_returns(
    strategy_returns: Sequence[float],
    factor_returns: Mapping[str, Sequence[float]],
    *,
    periods_per_year: float = 252.0,
    rolling_window: int | None = None,
    minimum_rolling_windows: int = 12,
    hac_lags: int | None = None,
    thresholds: Mapping[str, float] | None = None,
) -> AttributionResult:
    """Separate baseline exposure from residual strategy edge.

    Args:
        strategy_returns: Strategy return series (decimal per period).
        factor_returns: Baseline columns keyed by factor name.
        periods_per_year: Annualization factor (252 daily, 52 weekly, 12 monthly).
        rolling_window: Window length for stability refits; ``None`` disables.
        minimum_rolling_windows: Minimum refits before stability is claimed.
        hac_lags: Newey-West lag count; ``None`` uses the engine default.
        thresholds: Threshold overrides for the verdict classification.

    Raises:
        AttributionError: On misaligned, constant, or rank-deficient inputs.
    """
    names = list(factor_returns)
    if not names:
        raise AttributionError("At least one baseline column is required.")
    columns = [list(factor_returns[name]) for name in names]
    strategy = list(strategy_returns)
    if any(len(column) != len(strategy) for column in columns):
        raise AttributionError("All return series must have the same number of observations.")
    if len(strategy) <= len(columns) + 1:
        raise AttributionError("Too few observations for the requested baseline model.")

    try:
        fit = _engine.fit_regression(strategy, columns, names, hac_lags=hac_lags)
    except _engine.AnalysisError as error:
        raise AttributionError(str(error)) from error

    intercept = float(fit["intercept"])
    alpha_annualized = intercept * periods_per_year
    residual_volatility_periodic = float(fit["residual_volatility_periodic"])
    residual_volatility_annualized = residual_volatility_periodic * math.sqrt(periods_per_year)
    edge_ratio = _safe_ratio(alpha_annualized, residual_volatility_annualized)
    alpha_t_stat = _intercept_t_stat(fit)

    rolling_windows, positive_fraction, rolling_reason = _rolling(
        strategy,
        columns,
        names,
        rolling_window=rolling_window,
        minimum_rolling_windows=minimum_rolling_windows,
        hac_lags=hac_lags,
    )
    verdict, reasons = _classify(
        r_squared=float(fit["r_squared"]),
        edge_ratio=edge_ratio,
        alpha_t_stat=alpha_t_stat,
        rolling_windows=rolling_windows,
        positive_fraction=positive_fraction,
        rolling_reason=rolling_reason,
        thresholds={**DEFAULT_THRESHOLDS, **(thresholds or {})},
    )

    return AttributionResult(
        observation_count=int(fit["observation_count"]),
        alpha_periodic=intercept,
        alpha_annualized=alpha_annualized,
        alpha_t_stat=alpha_t_stat,
        beta={name: float(value) for name, value in fit["loadings"].items()},
        residual_volatility_periodic=residual_volatility_periodic,
        residual_volatility_annualized=residual_volatility_annualized,
        residual_edge_ratio=edge_ratio,
        r_squared=float(fit["r_squared"]),
        adjusted_r_squared=float(fit["adjusted_r_squared"]),
        hac_lags=int(fit["hac_lags"]),
        rolling_windows=rolling_windows,
        rolling_positive_fraction=positive_fraction,
        rolling_reason=rolling_reason,
        verdict=verdict,
        reasons=tuple(reasons),
    )


def _intercept_t_stat(fit: Mapping[str, object]) -> float | None:
    coefficients = fit["coefficients"]
    if not isinstance(coefficients, list) or not coefficients:
        return None
    intercept = coefficients[0]
    value = intercept.get("t_stat") if isinstance(intercept, dict) else None
    return float(value) if value is not None else None


def _rolling(
    strategy: list[float],
    columns: list[list[float]],
    names: list[str],
    *,
    rolling_window: int | None,
    minimum_rolling_windows: int,
    hac_lags: int | None,
) -> tuple[int, float | None, str | None]:
    if rolling_window is None or rolling_window <= 0:
        return 0, None, "disabled"
    if minimum_rolling_windows < MIN_ROLLING_WINDOWS:
        raise ValueError("minimum_rolling_windows must be at least 2")

    minimum_window = max(20, 5 * (len(columns) + 1))
    if rolling_window < minimum_window:
        return 0, None, f"rolling_window must be at least {minimum_window} for this model"
    required = rolling_window + minimum_rolling_windows - 1
    if len(strategy) < required:
        return (
            0,
            None,
            f"need at least {required} observations for window {rolling_window}; "
            f"have {len(strategy)}",
        )

    windows = 0
    positive = 0
    failed = 0
    for end in range(rolling_window, len(strategy) + 1):
        start = end - rolling_window
        try:
            fit = _engine.fit_regression(
                strategy[start:end],
                [column[start:end] for column in columns],
                names,
                hac_lags=hac_lags,
                calculate_vif=False,
            )
        except _engine.AnalysisError:
            failed += 1
            continue
        windows += 1
        if float(fit["intercept"]) > 0:
            positive += 1

    if windows == 0:
        return 0, None, "all rolling models were rank deficient"
    if failed > 0:
        return windows, positive / windows, f"{failed} rolling windows could not be estimated"
    return windows, positive / windows, None


def _classify(
    *,
    r_squared: float,
    edge_ratio: float | None,
    alpha_t_stat: float | None,
    rolling_windows: int,
    positive_fraction: float | None,
    rolling_reason: str | None,
    thresholds: Mapping[str, float],
) -> tuple[str, list[str]]:
    if rolling_windows == 0 or positive_fraction is None:
        return "RESIDUAL_FRAGILE", [f"Rolling stability is unavailable: {rolling_reason}."]
    if rolling_reason is not None:
        return "RESIDUAL_FRAGILE", [rolling_reason]

    rolling_pass = positive_fraction >= thresholds["rolling_positive_fraction_min"]
    if (
        edge_ratio is not None
        and alpha_t_stat is not None
        and edge_ratio >= thresholds["residual_edge_ratio_min"]
        and alpha_t_stat >= thresholds["alpha_t_stat_min"]
        and rolling_pass
    ):
        return "RESIDUAL_EDGE", [
            "Alpha, residual edge ratio, and rolling stability clear the thresholds."
        ]

    if (
        r_squared >= thresholds["baseline_explained_r2_min"]
        and (edge_ratio is None or abs(edge_ratio) <= thresholds["weak_edge_ratio_max"])
        and (alpha_t_stat is None or abs(alpha_t_stat) < thresholds["alpha_t_stat_min"])
    ):
        return "BASELINE_EXPLAINED", [
            "Declared baselines explain most variation and residual edge is weak."
        ]

    reasons = ["Residual evidence does not clear all robustness thresholds."]
    if not rolling_pass:
        reasons.append("Rolling alpha is positive in too few windows.")
    return "RESIDUAL_FRAGILE", reasons


def _safe_ratio(numerator: float, denominator: float) -> float | None:
    if abs(denominator) <= EPSILON:
        return None
    return numerator / denominator
