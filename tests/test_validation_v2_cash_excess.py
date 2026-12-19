"""현금성 코어 희석 착시 차단(`evaluate_cash_core_excess`) 단위 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

import numpy as np
import pandas as pd

from src.research.validation_v2 import (
    deflated_sharpe_ratio,
    evaluate_cash_core_excess,
)


def _equity_curve(returns: np.ndarray, dates: pd.DatetimeIndex, capital: float) -> pd.DataFrame:
    equity = capital * np.cumprod(1.0 + returns)
    return pd.DataFrame({"equity": equity}, index=dates)


def test_detects_core_dilution_when_combined_dsr_passes_only_via_cash_core() -> None:
    rng = np.random.default_rng(101)
    n = 2500
    dates = pd.bdate_range("2016-04-01", periods=n)
    # 130730형 저변동 무위험 코어(연 ~2.8%, 변동성 극소)
    core_rets = rng.normal(0.00011, 0.00005, n)
    # 위성 단독은 초과수익이 미약해 DSR 미달이지만, 70% 코어 결합 시 Rf=0 DSR이 부풀려지는 경우
    sat_rets = rng.normal(0.00016, 0.0040, n)
    comb_rets = 0.70 * core_rets + 0.30 * sat_rets

    core_curve = _equity_curve(core_rets, dates, 50_000_000.0)
    sat_curve = _equity_curve(sat_rets, dates, 15_000_000.0)
    comb_curve = _equity_curve(comb_rets, dates, 50_000_000.0)

    combined_dsr = deflated_sharpe_ratio(comb_rets.tolist(), n_trials=45)
    assert combined_dsr >= 0.95

    report = evaluate_cash_core_excess(comb_curve, core_curve, sat_curve, n_trials=45)
    assert report.passed is False
    assert "core_dilution_detected" in report.failures
    assert "excess_dsr<min" in report.failures
    assert "satellite_dsr<min" in report.failures


def test_passes_when_excess_and_satellite_both_have_genuine_alpha() -> None:
    rng = np.random.default_rng(202)
    n = 2500
    dates = pd.bdate_range("2016-04-01", periods=n)
    core_rets = rng.normal(0.00008, 0.00005, n)
    sat_rets = rng.normal(0.00085, 0.0040, n)
    comb_rets = 0.70 * core_rets + 0.30 * sat_rets

    core_curve = _equity_curve(core_rets, dates, 50_000_000.0)
    sat_curve = _equity_curve(sat_rets, dates, 15_000_000.0)
    comb_curve = _equity_curve(comb_rets, dates, 50_000_000.0)

    report = evaluate_cash_core_excess(comb_curve, core_curve, sat_curve, n_trials=45)
    assert report.passed is True
    assert report.failures == ()
    assert report.excess_dsr >= 0.95
    assert report.satellite_dsr >= 0.95
    assert report.satellite_wfo_ratio >= 5.0 / 8.0


def test_handles_date_index_mismatch_and_fails_closed_on_empty() -> None:
    dates = pd.bdate_range("2020-01-01", periods=500)
    rng = np.random.default_rng(7)
    core_rets = rng.normal(0.0001, 0.0001, len(dates))
    sat_rets = rng.normal(0.0008, 0.003, len(dates))
    comb_rets = 0.7 * core_rets + 0.3 * sat_rets

    # date 인덱스 vs Timestamp 인덱스 혼용 허용 확인
    core_curve = _equity_curve(core_rets, dates, 50_000_000.0)
    core_curve.index = [d.date() for d in dates]
    sat_curve = _equity_curve(sat_rets, dates, 15_000_000.0)
    comb_curve = _equity_curve(comb_rets, dates, 50_000_000.0)

    report = evaluate_cash_core_excess(comb_curve, core_curve, sat_curve, n_trials=1)
    assert report.excess_raw_sharpe > 0.0

    empty_report = evaluate_cash_core_excess(
        pd.DataFrame(), core_curve, pd.DataFrame(), n_trials=1
    )
    assert empty_report.passed is False
    assert "excess_returns_insufficient" in empty_report.failures
    assert "core_dilution_detected" in empty_report.failures
