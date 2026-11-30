"""하이브리드 전략 v3 3-way 비교·스트레스·블록 WFO·2단계 게이트 테스트."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.backtest.engine import CostModel
from src.backtest.hybrid_portfolio import HybridBacktestConfig
from src.portfolio.hybrid_core import CORE_RISK_ETFS, SAFE_HAVEN_ETFS
from src.research.allocator_validation import ExecutorMode
from src.research.hybrid_validation import (
    HybridArmReport,
    HybridSuiteReport,
    evaluate_hybrid_suite,
)
from src.research.validation_v2 import append_experiment_ledger, count_ledger_trials

_WARMUP_DAYS = 220
_THREE_YEAR_BARS = 780
_SIX_YEAR_BARS = 1520
_FAIL_SAMPLE_BARS = 400
_FINGERPRINT_LEN = 64
_THREE_ARMS = 3
_EXPECTED_JITTER_COUNT = 4
_PRIOR_TRIAL_COUNT = 2
_TOTAL_TRIALS_AFTER_TWO_PRIOR = 5


def _make_ohlcv(closes: np.ndarray, idx: pd.DatetimeIndex) -> pd.DataFrame:
    """영업일 인덱스 기반 합성 OHLCV DataFrame을 생성한다."""
    return pd.DataFrame(
        {
            "open": closes,
            "high": closes * 1.005,
            "low": closes * 0.995,
            "close": closes,
            "volume": np.full(len(closes), 1_000_000.0),
        },
        index=idx,
    )


def _build_synthetic_suite_inputs(
    bt_bars: int,
    *,
    drift: float = 0.0008,
    stock_drift: float = 0.0012,
    start: str = "2017-01-02",
) -> tuple[
    dict[str, pd.DataFrame],
    dict[str, pd.DataFrame],
    dict[date, list[str]],
    pd.DataFrame,
    pd.DataFrame,
    list[date],
    dict[date, float],
]:
    """3-way 비교 테스트에 사용할 코어 ETF·위성 주식·시장 지수 데이터를 생성한다."""
    total_bars = _WARMUP_DAYS + bt_bars
    idx = pd.bdate_range(start, periods=total_bars)
    t = np.arange(total_bars, dtype=float)
    rng = np.random.default_rng(42)

    etf_prices: dict[str, pd.DataFrame] = {}
    for offset, code in enumerate((*CORE_RISK_ETFS, *SAFE_HAVEN_ETFS)):
        noise = rng.normal(0.0, 0.002, total_bars)
        asset_drift = drift if code in CORE_RISK_ETFS else drift * 0.4
        closes = np.round(10_000.0 * np.exp(asset_drift * t + 0.001 * offset + np.cumsum(noise)))
        etf_prices[code] = _make_ohlcv(np.maximum(closes, 100.0), idx)

    stock_codes = ["STK01", "STK02", "STK03", "STK04"]
    stock_prices: dict[str, pd.DataFrame] = {}
    for rank, code in enumerate(stock_codes):
        noise = rng.normal(0.0, 0.003, total_bars)
        closes = np.round(15_000.0 * np.exp((stock_drift + 0.0001 * rank) * t + np.cumsum(noise)))
        stock_prices[code] = _make_ohlcv(np.maximum(closes, 100.0), idx)

    bt_idx = idx[_WARMUP_DAYS:]
    days = [ts.date() for ts in bt_idx]
    universe = {day: list(stock_codes) for day in days}
    panel_data = {
        code: np.full(len(bt_idx), float(len(stock_codes) - rank))
        for rank, code in enumerate(stock_codes)
    }
    satellite_panel = pd.DataFrame(panel_data, index=bt_idx)

    mkt_noise = rng.normal(0.0, 0.006, total_bars)
    mkt_closes = 1_000.0 * np.exp(0.0002 * t + np.cumsum(mkt_noise))
    market = pd.DataFrame({"close": mkt_closes}, index=idx)
    regime_exposure = dict.fromkeys(days, 1.0)
    return etf_prices, stock_prices, universe, satellite_panel, market, days, regime_exposure


def test_evaluate_hybrid_suite_computes_three_way_deltas_and_gate(tmp_path: Path) -> None:
    """6년 합성 시계열에서 3-way 비교 델타와 Stage 1/2 게이트·PAPER_ONLY 계약을 검증한다."""
    (
        etf_prices,
        stock_prices,
        universe,
        satellite_panel,
        market,
        days,
        regime_exposure,
    ) = _build_synthetic_suite_inputs(_SIX_YEAR_BARS)

    cfg = HybridBacktestConfig(
        capital=50_000_000,
        rebalance_days=20,
        satellite_max_weight=0.30,
        satellite_top_k=4,
        satellite_buffer_rank=4,
        satellite_weight_scheme="equal",
        cost=CostModel(),
    )
    ledger_path = tmp_path / "hybrid_ledger.jsonl"

    report = evaluate_hybrid_suite(
        etf_prices,
        stock_prices,
        universe,
        satellite_panel,
        market,
        days,
        config=cfg,
        regime_exposure=regime_exposure,
        ledger_path=ledger_path,
        years_covered=6.0,
        long_history_ok=True,
        fresh_holdout_ok=True,
    )

    assert isinstance(report, HybridSuiteReport)
    assert isinstance(report.static_core, HybridArmReport)
    assert isinstance(report.defended_core, HybridArmReport)
    assert isinstance(report.hybrid_unified, HybridArmReport)
    assert report.static_core.name == "static_core"
    assert report.defended_core.name == "defended_core"
    assert report.hybrid_unified.name == "hybrid_unified"
    assert report.n_trials == _THREE_ARMS

    assert report.defense_sharpe_delta == pytest.approx(
        report.defended_core.output.summary.sharpe_ratio
        - report.static_core.output.summary.sharpe_ratio
    )
    assert report.defense_mdd_delta == pytest.approx(
        report.defended_core.output.summary.max_drawdown_pct
        - report.static_core.output.summary.max_drawdown_pct
    )
    assert report.satellite_sharpe_delta == pytest.approx(
        report.hybrid_unified.output.summary.sharpe_ratio
        - report.defended_core.output.summary.sharpe_ratio
    )
    assert report.satellite_mdd_delta == pytest.approx(
        report.hybrid_unified.output.summary.max_drawdown_pct
        - report.defended_core.output.summary.max_drawdown_pct
    )

    for arm in (report.static_core, report.defended_core, report.hybrid_unified):
        assert arm.executor_mode is ExecutorMode.PAPER_ONLY
        assert len(arm.jitter_outputs) == _EXPECTED_JITTER_COUNT
        assert arm.block_wfo.blocks_evaluated > 0
        assert "verdict" in arm.attribution
        assert arm.stage1_passed is True
        assert arm.stage2_passed is True
        assert arm.measured_failures == ()
        assert arm.not_tested == ()


def test_evaluate_hybrid_suite_separates_not_tested_and_appends_ledger(tmp_path: Path) -> None:
    """3년 시계열에서 미검증(not_tested)과 측정 실패를 분리하고 원장에 3개 레코드를 추가한다."""
    (
        etf_prices,
        stock_prices,
        universe,
        satellite_panel,
        market,
        days,
        regime_exposure,
    ) = _build_synthetic_suite_inputs(_THREE_YEAR_BARS)

    cfg = HybridBacktestConfig(
        capital=50_000_000,
        rebalance_days=20,
        satellite_max_weight=0.30,
        satellite_top_k=4,
        satellite_buffer_rank=4,
        satellite_weight_scheme="equal",
        cost=CostModel(),
    )
    ledger_path = tmp_path / "experiment_ledger.jsonl"
    append_experiment_ledger(ledger_path, {"arm": "prior_1"})
    append_experiment_ledger(ledger_path, {"arm": "prior_2"})
    assert count_ledger_trials(ledger_path) == _PRIOR_TRIAL_COUNT

    report = evaluate_hybrid_suite(
        etf_prices,
        stock_prices,
        universe,
        satellite_panel,
        market,
        days,
        config=cfg,
        regime_exposure=regime_exposure,
        ledger_path=ledger_path,
        years_covered=3.0,
        long_history_ok=True,
        fresh_holdout_ok=False,
        conditional_not_tested=("flow_persistence_20:skipped_no_data",),
    )

    assert report.n_trials == _TOTAL_TRIALS_AFTER_TWO_PRIOR
    for arm in (report.static_core, report.defended_core, report.hybrid_unified):
        assert arm.stage1_passed is True
        assert arm.stage2_passed is False
        assert arm.measured_failures == ()
        assert arm.not_tested == (
            "fresh_holdout_missing",
            "flow_persistence_20:skipped_no_data",
        )
        assert arm.executor_mode is ExecutorMode.PAPER_ONLY

    lines = [
        json.loads(line)
        for line in ledger_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(lines) == _TOTAL_TRIALS_AFTER_TWO_PRIOR
    new_records = lines[_PRIOR_TRIAL_COUNT:]
    assert [rec["arm"] for rec in new_records] == [
        "static_core",
        "defended_core",
        "hybrid_unified",
    ]
    for rec in new_records:
        fingerprint = rec["config_fingerprint"]
        assert isinstance(fingerprint, str)
        assert len(fingerprint) == _FINGERPRINT_LEN
        assert rec["n_trials"] == _TOTAL_TRIALS_AFTER_TWO_PRIOR
        assert rec["executor_mode"] == ExecutorMode.PAPER_ONLY.value


def test_evaluate_hybrid_suite_records_stage1_measured_failures(tmp_path: Path) -> None:
    """하락 추세 데이터에서는 Stage 1 측정 실패가 기록되고 Stage 2도 차단된다."""
    (
        etf_prices,
        stock_prices,
        universe,
        satellite_panel,
        market,
        days,
        regime_exposure,
    ) = _build_synthetic_suite_inputs(_FAIL_SAMPLE_BARS, drift=-0.0012, stock_drift=-0.0015)

    cfg = HybridBacktestConfig(
        capital=50_000_000,
        rebalance_days=20,
        satellite_max_weight=0.30,
        satellite_top_k=4,
        satellite_buffer_rank=4,
        satellite_weight_scheme="equal",
        cost=CostModel(),
    )
    report = evaluate_hybrid_suite(
        etf_prices,
        stock_prices,
        universe,
        satellite_panel,
        market,
        days,
        config=cfg,
        regime_exposure=regime_exposure,
        ledger_path=tmp_path / "failing_ledger.jsonl",
        years_covered=1.5,
        long_history_ok=True,
        fresh_holdout_ok=True,
    )

    static_arm = report.static_core
    assert static_arm.stage1_passed is False
    assert static_arm.stage2_passed is False
    assert static_arm.executor_mode is ExecutorMode.PAPER_ONLY
    assert "cost_2x_fail" in static_arm.measured_failures
    assert "jitter_fail" in static_arm.measured_failures
    assert "sharpe<0.5" in static_arm.measured_failures
    assert "block_wfo<0.5" in static_arm.measured_failures
    assert static_arm.not_tested == ()
