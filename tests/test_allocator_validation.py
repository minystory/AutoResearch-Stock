"""allocator 검증 게이트·매니페스트 테스트 (paper-only 고정)."""
from __future__ import annotations

from dataclasses import replace

import pytest

from src.research.allocator_validation import (
    ExecutorMode,
    GateInput,
    build_gate_input,
    build_manifest,
    config_fingerprint,
    evaluate_gate,
    resolve_execution_mode,
)

SHA256_HEX_LENGTH = 64
EXPECTED_FOLDS = 4
EXPECTED_POSITIVE_FOLDS = 3
EXPECTED_MIN_TRADES = 19


def _passing() -> GateInput:
    return GateInput(
        oos_sharpe=0.6,
        folds=8,
        positive_folds=5,
        min_trades_per_fold=20,
        max_mdd=0.20,
        long_history_ok=True,
        new_oos_ok=True,
    )


def test_gate_passes_only_when_all_conditions_hold() -> None:
    assert evaluate_gate(_passing()).passed is True


def test_gate_reports_each_failed_condition() -> None:
    bad = replace(
        _passing(),
        oos_sharpe=0.4,
        folds=6,
        positive_folds=3,
        min_trades_per_fold=19,
        max_mdd=0.30,
        long_history_ok=False,
        new_oos_ok=False,
    )
    report = evaluate_gate(bad)
    assert report.passed is False
    assert report.failures == (
        "oos_sharpe<0.5",
        "folds<8",
        "positive_folds<5/8",
        "min_trades_per_fold<20",
        "max_mdd>0.25",
        "long_history_missing",
        "new_oos_missing",
    )


def test_execution_mode_is_paper_only_regardless_of_gate() -> None:
    assert resolve_execution_mode(False) is ExecutorMode.PAPER_ONLY
    assert resolve_execution_mode(True) is ExecutorMode.PAPER_ONLY


def test_gate_input_uses_min_trades_and_mean_sharpe() -> None:
    inp = build_gate_input(
        fold_sharpes=[0.2, -0.1, 0.6, 0.1],
        fold_trades=[30, 21, 19, 40],
        fold_mdd_pcts=[10.0, 12.0, 15.0, 11.0],
        long_history_ok=True,
        new_oos_ok=False,
    )
    assert inp.oos_sharpe == pytest.approx(0.2)
    assert inp.folds == EXPECTED_FOLDS
    assert inp.positive_folds == EXPECTED_POSITIVE_FOLDS
    assert inp.min_trades_per_fold == EXPECTED_MIN_TRADES
    assert inp.max_mdd == pytest.approx(0.15)


def test_gate_input_uses_absolute_drawdown() -> None:
    inp = build_gate_input(
        fold_sharpes=[0.1, 0.2],
        fold_trades=[30, 30],
        fold_mdd_pcts=[-12.0, -8.0],
        long_history_ok=True,
        new_oos_ok=True,
    )
    assert inp.max_mdd == pytest.approx(0.12)


def test_gate_fails_closed_on_non_finite_metrics() -> None:
    nan_sharpe = replace(_passing(), oos_sharpe=float("nan"))
    assert evaluate_gate(nan_sharpe).passed is False
    assert "oos_sharpe<0.5" in evaluate_gate(nan_sharpe).failures

    nan_mdd = replace(_passing(), max_mdd=float("nan"))
    assert evaluate_gate(nan_mdd).passed is False
    assert "max_mdd>0.25" in evaluate_gate(nan_mdd).failures


def test_gate_input_rejects_bad_fold_shapes() -> None:
    with pytest.raises(ValueError):
        build_gate_input([], [], [], long_history_ok=True, new_oos_ok=True)
    with pytest.raises(ValueError):
        build_gate_input([0.1], [30, 31], [10.0], long_history_ok=True, new_oos_ok=True)
    with pytest.raises(ValueError):
        build_gate_input([0.1], [30], [120.0], long_history_ok=True, new_oos_ok=True)
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [30], [float("nan")], long_history_ok=True, new_oos_ok=True
        )


def test_gate_fails_closed_on_invalid_fold_counts() -> None:
    bad = replace(
        _passing(),
        folds=float("nan"),
        positive_folds=float("nan"),
        min_trades_per_fold=float("nan"),
    )
    report = evaluate_gate(bad)
    assert report.passed is False
    assert "folds<8" in report.failures
    assert "positive_folds<5/8" in report.failures
    assert "min_trades_per_fold<20" in report.failures


def test_gate_rejects_non_integer_or_negative_trades() -> None:
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [float("nan")], [10.0], long_history_ok=True, new_oos_ok=True
        )
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [float("inf")], [10.0], long_history_ok=True, new_oos_ok=True
        )
    with pytest.raises(ValueError):
        build_gate_input([0.1], [-1], [10.0], long_history_ok=True, new_oos_ok=True)


def test_gate_rejects_inconsistent_fold_counts() -> None:
    report = evaluate_gate(replace(_passing(), positive_folds=9))
    assert report.passed is False
    assert "positive_folds<5/8" in report.failures

    negative_mdd = evaluate_gate(replace(_passing(), max_mdd=-0.1))
    assert negative_mdd.passed is False
    assert "max_mdd>0.25" in negative_mdd.failures


def test_fingerprint_is_order_independent() -> None:
    assert config_fingerprint({"a": 1, "b": 2}) == config_fingerprint({"b": 2, "a": 1})
    assert config_fingerprint({"a": 1}) != config_fingerprint({"a": 2})


def test_manifest_is_paper_only() -> None:
    manifest = build_manifest(
        gate=evaluate_gate(_passing()),
        config={"policy": "fixed", "market": "102110"},
    )
    assert manifest["step"] == "D5"
    assert manifest["executor_mode"] == "paper_only"
    assert manifest["gate_passed"] is True
    assert len(str(manifest["config_fingerprint"])) == SHA256_HEX_LENGTH
