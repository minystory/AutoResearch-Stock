"""Strategy Discovery v2 — DSR·블록 WFO·2단계 게이트·실험 원장 테스트."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.backtest.summary import (
    BacktestOutput,
    build_equity_curve,
    compute_summary,
)
from src.research.allocator_validation import ExecutorMode
from src.research.edge_stress import EdgeStressReport
from src.research.validation_v2 import (
    BlockWfoSummary,
    append_experiment_ledger,
    count_ledger_trials,
    deflated_sharpe_ratio,
    evaluate_block_wfo,
    evaluate_strategy_v2_gate,
)

DSR_PASS_MIN = 0.5
EXPECTED_BLOCKS = 4
DSR_GATE_MIN = 0.95
FINGERPRINT_LENGTH = 64
ONE = 1
TWO = 2


def _stress() -> EdgeStressReport:
    return EdgeStressReport(
        strategy="candidate",
        beats_placebo=True,
        cost_2x_positive=True,
        jitter_stable=True,
        residual_alpha_ok=True,
        passed=True,
        details={},
    )


def _output(equity: list[float], dates: pd.DatetimeIndex) -> BacktestOutput:
    summary = compute_summary(
        equity, [], [stamp.date() for stamp in dates], 10_000_000, total_fees=0
    )
    return BacktestOutput(
        summary=summary,
        equity_curve=build_equity_curve([stamp.date() for stamp in dates], equity),
    )


def _alpha_pair(
    n: int = 700, seed: int = 21, alpha: float = 0.0008
) -> tuple[BacktestOutput, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2021-01-04", periods=n)
    market_rets = rng.normal(0.0002, 0.01, n)
    strategy_rets = alpha + 0.2 * market_rets + rng.normal(0.0, 0.002, n)
    market = pd.DataFrame(
        {"close": 100.0 * np.cumprod(1.0 + market_rets)}, index=idx
    )
    equity = 10_000_000.0 * np.cumprod(1.0 + strategy_rets)
    return _output(list(equity), idx), market


def test_dsr_fail_closed_and_monotonic_in_trials() -> None:
    rng = np.random.default_rng(9)
    returns = list(rng.normal(0.001, 0.008, 300))
    assert deflated_sharpe_ratio(returns[:9], 1) == 0.0
    assert deflated_sharpe_ratio(returns, 0) == 0.0
    assert deflated_sharpe_ratio([0.001] * 300, 1) == 0.0

    dsr_single = deflated_sharpe_ratio(returns, 1)
    dsr_ten = deflated_sharpe_ratio(returns, 10)
    dsr_hundred = deflated_sharpe_ratio(returns, 100)
    assert 0.0 <= dsr_hundred < dsr_ten < dsr_single <= 1.0
    assert dsr_single > DSR_PASS_MIN

    losing = [-value for value in returns]
    assert deflated_sharpe_ratio(losing, 1) < DSR_PASS_MIN


def test_block_wfo_counts_full_blocks_with_purge() -> None:
    idx = pd.bdate_range("2021-01-04", periods=500)
    equity = list(10_000_000.0 * np.cumprod(np.full(500, 1.0008)))
    curve = build_equity_curve([stamp.date() for stamp in idx], equity)
    summary = evaluate_block_wfo(curve, block_days=100, purge_days=10)
    assert isinstance(summary, BlockWfoSummary)
    assert summary.blocks_evaluated == EXPECTED_BLOCKS
    assert summary.positive_blocks == EXPECTED_BLOCKS
    assert summary.positive_ratio == pytest.approx(1.0)
    assert len(summary.block_sharpes) == EXPECTED_BLOCKS
    assert summary.worst_block_mdd_pct <= 0.0

    short = evaluate_block_wfo(curve.iloc[:80], block_days=100, purge_days=10)
    assert short.blocks_evaluated == 0
    assert short.positive_ratio == 0.0
    assert short.block_sharpes == ()

    falling = list(10_000_000.0 * np.cumprod(np.full(500, 0.999)))
    falling_curve = build_equity_curve([stamp.date() for stamp in idx], falling)
    falling_summary = evaluate_block_wfo(falling_curve, block_days=100)
    assert falling_summary.positive_blocks == 0
    assert falling_summary.worst_block_mdd_pct < 0.0

    with pytest.raises(ValueError):
        evaluate_block_wfo(curve, block_days=1)
    with pytest.raises(ValueError):
        evaluate_block_wfo(curve, block_days=100, purge_days=-1)


def test_gate_passes_with_strong_alpha_and_all_evidence() -> None:
    output, market = _alpha_pair()
    report = evaluate_strategy_v2_gate(
        "candidate",
        output,
        market,
        _stress(),
        ic_passed=True,
        n_trials=1,
        years_covered=6.0,
        long_history_ok=True,
        fresh_holdout_ok=True,
    )
    assert report.stage1_passed is True
    assert report.stage2_passed is True
    assert report.measured_failures == ()
    assert report.not_tested == ()
    assert report.dsr >= DSR_GATE_MIN
    assert report.block_wfo.positive_ratio >= 5 / 8
    assert report.executor_mode is ExecutorMode.PAPER_ONLY
    assert report.details["alpha_annualized"] is not None


def test_gate_stage1_failures_are_named() -> None:
    idx = pd.bdate_range("2021-01-04", periods=300)
    flat = _output([10_000_000.0] * 300, idx)
    market = pd.DataFrame(
        {"close": list(np.linspace(100.0, 120.0, 300))}, index=idx
    )
    report = evaluate_strategy_v2_gate(
        "flat",
        flat,
        market,
        _stress(),
        ic_passed=False,
        n_trials=1,
        years_covered=6.0,
    )
    assert report.stage1_passed is False
    assert report.stage2_passed is False
    assert "ic_fast_fail" in report.measured_failures
    assert "sharpe<0.5" in report.measured_failures
    assert "block_wfo<0.5" in report.measured_failures
    assert "residual_alpha_t<2.0" in report.measured_failures
    assert "stage1_failed" in report.details["stage2_failures"]


def test_gate_stage2_marks_not_tested_and_dsr_failure() -> None:
    output, market = _alpha_pair(alpha=0.0002)
    report = evaluate_strategy_v2_gate(
        "candidate",
        output,
        market,
        _stress(),
        ic_passed=True,
        n_trials=1,
        years_covered=6.0,
        long_history_ok=False,
        fresh_holdout_ok=False,
        min_dsr=0.999,
    )
    assert report.stage1_passed is True
    assert report.stage2_passed is False
    assert report.not_tested == ("long_history_missing", "fresh_holdout_missing")
    assert "dsr<0.95" in report.details["stage2_failures"]


def test_gate_short_sample_adds_power_warning() -> None:
    output, market = _alpha_pair(n=320)
    report = evaluate_strategy_v2_gate(
        "candidate",
        output,
        market,
        _stress(),
        ic_passed=True,
        n_trials=1,
        years_covered=3.0,
    )
    assert "short_sample_power_warning" in report.power_warnings
    assert report.executor_mode is ExecutorMode.PAPER_ONLY


def test_ledger_appends_fingerprint_and_counts_valid_lines(tmp_path: Path) -> None:
    ledger = tmp_path / "nested" / "experiment_ledger.jsonl"
    assert count_ledger_trials(ledger) == 0
    first = append_experiment_ledger(
        ledger, {"strategy": "a", "params": {"top_k": 10}}
    )
    assert first == ONE
    payload = json.loads(ledger.read_text(encoding="utf-8").splitlines()[0])
    assert len(payload["config_fingerprint"]) == FINGERPRINT_LENGTH

    second = append_experiment_ledger(
        ledger,
        {"strategy": "b", "config_fingerprint": "fixed"},
    )
    assert second == TWO
    assert count_ledger_trials(ledger) == TWO

    with_invalid = tmp_path / "invalid.jsonl"
    with_invalid.write_text("not-json\n{\"ok\": 1}\n", encoding="utf-8")
    assert count_ledger_trials(with_invalid) == ONE
    assert append_experiment_ledger(with_invalid, {"strategy": "c"}) == TWO
