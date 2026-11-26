"""allocator 검증 게이트·매니페스트 테스트 (활성 폴드 기준, paper-only 고정)."""
from __future__ import annotations

from dataclasses import replace

import pandas as pd
import pytest

from src.portfolio.allocation import FixedAllocationPolicy
from src.regime.state_machine import RegimeStateMachine
from src.research.allocator_validation import (
    CAPACITY_DAYS,
    ExecutorMode,
    GateInput,
    build_gate_input,
    build_manifest,
    compute_residual_attribution,
    config_fingerprint,
    count_active_days,
    evaluate_gate,
    gate_input_from_fold_rows,
    required_trades,
    resolve_execution_mode,
)

SHA256_HEX_LENGTH = 64
EXPECTED_ELIGIBLE = 4
EXPECTED_ELIGIBLE_SMALL = 2
EXPECTED_ACTIVE = 2
EXPECTED_POSITIVE_ACTIVE = 2
MIN_ELIGIBLE_OOS_DAYS = 45
WINDOW_DAYS = 10
MIN_ACTIVE_DAYS = 5


def _passing() -> GateInput:
    return GateInput(
        active_oos_sharpe=0.6,
        all_oos_sharpe=0.5,
        eligible_folds=10,
        active_folds=8,
        positive_active_folds=5,
        trades_shortfall_folds=0,
        max_mdd=0.20,
        long_history_ok=True,
        new_oos_ok=True,
    )


def test_gate_passes_only_when_all_conditions_hold() -> None:
    assert evaluate_gate(_passing()).passed is True


def test_gate_reports_each_failed_condition() -> None:
    bad = replace(
        _passing(),
        active_oos_sharpe=0.4,
        eligible_folds=6,
        active_folds=3,
        positive_active_folds=1,
        trades_shortfall_folds=1,
        max_mdd=0.30,
        long_history_ok=False,
        new_oos_ok=False,
    )
    report = evaluate_gate(bad)
    assert report.passed is False
    assert report.measured_failures == (
        "eligible_folds<8",
        "active_folds<4",
        "active_oos_sharpe<0.5",
        "positive_active_folds<5/8",
        "active_fold_trades_short",
        "max_mdd>0.25",
    )
    assert report.not_tested == ("long_history_missing", "new_oos_missing")
    assert report.failures == report.measured_failures + report.not_tested


def test_inactive_folds_are_excluded_from_sharpe_and_positive_ratio() -> None:
    inp = build_gate_input(
        fold_sharpes=[0.0, 0.0, 0.6, 0.2],
        fold_trades=[0, 0, 12, 12],
        fold_mdd_pcts=[0.0, 0.0, 5.0, 4.0],
        fold_active_days=[0, 2, 60, 60],
        fold_oos_days=[60, 60, 60, 60],
        long_history_ok=True,
        new_oos_ok=True,
    )
    assert inp.eligible_folds == EXPECTED_ELIGIBLE
    assert inp.active_folds == EXPECTED_ACTIVE
    assert inp.active_oos_sharpe == pytest.approx(0.4)
    assert inp.all_oos_sharpe == pytest.approx(0.2)
    assert inp.positive_active_folds == EXPECTED_POSITIVE_ACTIVE
    assert inp.trades_shortfall_folds == 0


def test_short_active_fold_uses_proportional_trade_requirement() -> None:
    inp = build_gate_input(
        fold_sharpes=[0.1],
        fold_trades=[2],
        fold_mdd_pcts=[1.0],
        fold_active_days=[11],
        fold_oos_days=[60],
        long_history_ok=True,
        new_oos_ok=True,
    )
    assert inp.active_folds == 1
    assert inp.trades_shortfall_folds == 0  # max(2, ceil(11/6)) == 2


def test_short_active_fold_below_proportional_requirement_counts() -> None:
    inp = build_gate_input(
        fold_sharpes=[0.1],
        fold_trades=[1],
        fold_mdd_pcts=[1.0],
        fold_active_days=[60],
        fold_oos_days=[60],
        long_history_ok=True,
        new_oos_ok=True,
    )
    assert inp.trades_shortfall_folds == 1  # max(2, ceil(60/6)) == 10


def test_truncated_fold_is_ineligible() -> None:
    inp = build_gate_input(
        fold_sharpes=[0.1, 9.9],
        fold_trades=[12, 12],
        fold_mdd_pcts=[1.0, 1.0],
        fold_active_days=[60, 29],
        fold_oos_days=[60, 29],
        long_history_ok=True,
        new_oos_ok=True,
    )
    assert inp.eligible_folds == 1
    assert inp.all_oos_sharpe == pytest.approx(0.1)
    assert inp.max_mdd == pytest.approx(0.01)  # MDD는 절단 폴드도 포함


def test_gate_separates_not_tested_from_measured_failures() -> None:
    report = evaluate_gate(replace(_passing(), long_history_ok=False, new_oos_ok=False))
    assert report.passed is False
    assert report.measured_failures == ()
    assert report.not_tested == ("long_history_missing", "new_oos_missing")
    assert report.failures == ("long_history_missing", "new_oos_missing")


def test_execution_mode_is_paper_only_regardless_of_gate() -> None:
    assert resolve_execution_mode(False) is ExecutorMode.PAPER_ONLY
    assert resolve_execution_mode(True) is ExecutorMode.PAPER_ONLY


def test_gate_input_uses_absolute_drawdown() -> None:
    inp = build_gate_input(
        fold_sharpes=[0.1, 0.2],
        fold_trades=[30, 30],
        fold_mdd_pcts=[-12.0, -8.0],
        fold_active_days=[60, 60],
        fold_oos_days=[60, 60],
        long_history_ok=True,
        new_oos_ok=True,
    )
    assert inp.max_mdd == pytest.approx(0.12)


def test_gate_fails_closed_on_non_finite_metrics() -> None:
    nan_sharpe = replace(_passing(), active_oos_sharpe=float("nan"))
    assert evaluate_gate(nan_sharpe).passed is False
    assert "active_oos_sharpe<0.5" in evaluate_gate(nan_sharpe).failures

    nan_mdd = replace(_passing(), max_mdd=float("nan"))
    assert evaluate_gate(nan_mdd).passed is False
    assert "max_mdd>0.25" in evaluate_gate(nan_mdd).failures


def test_gate_input_rejects_bad_fold_shapes() -> None:
    with pytest.raises(ValueError):
        build_gate_input([], [], [], [], [], long_history_ok=True, new_oos_ok=True)
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [30, 31], [10.0], [60], [60], long_history_ok=True, new_oos_ok=True
        )
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [30], [120.0], [60], [60], long_history_ok=True, new_oos_ok=True
        )
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [30], [float("nan")], [60], [60], long_history_ok=True, new_oos_ok=True
        )
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [30], [10.0], [61], [60], long_history_ok=True, new_oos_ok=True
        )


def test_gate_fails_closed_on_invalid_fold_counts() -> None:
    bad = replace(
        _passing(),
        eligible_folds=float("nan"),
        active_folds=float("nan"),
        positive_active_folds=float("nan"),
        trades_shortfall_folds=float("nan"),
    )
    report = evaluate_gate(bad)
    assert report.passed is False
    assert "eligible_folds<8" in report.failures
    assert "active_folds<4" in report.failures
    assert "positive_active_folds<5/8" in report.failures
    assert "active_fold_trades_short" in report.failures


def test_gate_rejects_non_integer_or_negative_fold_inputs() -> None:
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [float("nan")], [10.0], [60], [60],
            long_history_ok=True, new_oos_ok=True,
        )
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [float("inf")], [10.0], [60], [60],
            long_history_ok=True, new_oos_ok=True,
        )
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [-1], [10.0], [60], [60], long_history_ok=True, new_oos_ok=True
        )
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [30], [10.0], [-1], [60], long_history_ok=True, new_oos_ok=True
        )
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [30], [10.0], [60], [float("nan")],
            long_history_ok=True, new_oos_ok=True,
        )


def test_gate_rejects_inconsistent_fold_counts() -> None:
    report = evaluate_gate(replace(_passing(), positive_active_folds=9))
    assert report.passed is False
    assert "positive_active_folds<5/8" in report.failures

    negative_mdd = evaluate_gate(replace(_passing(), max_mdd=-0.1))
    assert negative_mdd.passed is False
    assert "max_mdd>0.25" in negative_mdd.failures


def test_count_active_days_uses_warmup_and_policy() -> None:
    closes = [100.0] * 70 + [100.0 * (1.02**i) for i in range(1, 31)]
    idx = pd.date_range("2024-01-01", periods=len(closes), freq="D")
    market = pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1000},
        index=idx,
    )
    window = list(idx.date)[-10:]
    machine = RegimeStateMachine(
        ma_window=5, buffer=0.02, confirm=2, min_stay=1, strong_threshold=0.0
    )
    assert count_active_days(market, FixedAllocationPolicy(), window, machine) == WINDOW_DAYS


def test_count_active_days_is_zero_in_bearish_window() -> None:
    closes = [100.0] * 70 + [100.0 * (1.02 ** -i) for i in range(1, 31)]
    idx = pd.date_range("2024-01-01", periods=len(closes), freq="D")
    market = pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1000},
        index=idx,
    )
    window = list(idx.date)[-10:]
    machine = RegimeStateMachine(
        ma_window=5, buffer=0.02, confirm=2, min_stay=1, strong_threshold=0.0
    )
    assert count_active_days(market, FixedAllocationPolicy(), window, machine) == 0


def test_gate_input_from_fold_rows_reads_runner_fields() -> None:
    rows = [
        {
            "oos_sharpe": 0.6,
            "oos_trades": 12,
            "oos_mdd_pct": -5.0,
            "active_days": 60,
            "oos_days": 60,
        },
        {
            "oos_sharpe": 0.0,
            "oos_trades": 0,
            "oos_mdd_pct": 0.0,
            "active_days": 0,
            "oos_days": 60,
        },
    ]
    inp = gate_input_from_fold_rows(rows, long_history_ok=True, new_oos_ok=True)
    assert inp.active_folds == 1
    assert inp.eligible_folds == EXPECTED_ELIGIBLE_SMALL
    assert inp.trades_shortfall_folds == 0


def test_fingerprint_is_order_independent() -> None:
    assert config_fingerprint({"a": 1, "b": 2}) == config_fingerprint({"b": 2, "a": 1})
    assert config_fingerprint({"a": 1}) != config_fingerprint({"a": 2})


REQUIRED_TRADES_FULL_WINDOW = 9
REQUIRED_TRADES_SHORT_WINDOW = 2


def test_capacity_requirement_uses_preregistered_days() -> None:
    assert pytest.approx(7.3) == CAPACITY_DAYS
    assert required_trades(60) == REQUIRED_TRADES_FULL_WINDOW
    assert required_trades(11) == REQUIRED_TRADES_SHORT_WINDOW


OVERRIDE_CAPACITY_DAYS = 6.0
OVERRIDE_REQUIRED_TRADES = 10


def test_capacity_override_changes_requirement() -> None:
    assert required_trades(60, OVERRIDE_CAPACITY_DAYS) == OVERRIDE_REQUIRED_TRADES
    assert required_trades(60, 7.3) == REQUIRED_TRADES_FULL_WINDOW
    with pytest.raises(ValueError):
        required_trades(60, 0.0)
    with pytest.raises(ValueError):
        required_trades(60, float("nan"))


def test_capacity_days_non_positive_fails_closed() -> None:
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [5], [1.0], [60], [60],
            long_history_ok=True, new_oos_ok=True,
            avg_hold_days=0.0, slots_per_leg=2,
        )


def test_capacity_args_change_shortfall() -> None:
    tight = build_gate_input(
        [0.1], [9], [1.0], [60], [60],
        long_history_ok=True, new_oos_ok=True,
        avg_hold_days=12.0, slots_per_leg=2,
    )
    assert tight.trades_shortfall_folds == 1
    loose = build_gate_input(
        [0.1], [9], [1.0], [60], [60],
        long_history_ok=True, new_oos_ok=True,
        avg_hold_days=14.6, slots_per_leg=2,
    )
    assert loose.trades_shortfall_folds == 0


def test_active_days_exceeding_oos_days_rejected() -> None:
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [5], [1.0], [61], [60],
            long_history_ok=True, new_oos_ok=True,
            avg_hold_days=14.6, slots_per_leg=2,
        )


def test_manifest_is_paper_only_and_reports_split_failures() -> None:
    manifest = build_manifest(
        gate=evaluate_gate(_passing()),
        config={"policy": "fixed", "market": "102110"},
    )
    assert manifest["step"] == "D5"
    assert manifest["executor_mode"] == "paper_only"
    assert manifest["gate_passed"] is True
    assert manifest["measured_failures"] == []
    assert manifest["not_tested"] == []
    assert manifest["active_oos_sharpe"] == pytest.approx(0.6)
    assert manifest["all_oos_sharpe"] == pytest.approx(0.5)
    thresholds = manifest["thresholds"]
    assert isinstance(thresholds, dict)
    assert thresholds["min_eligible_oos_days"] == MIN_ELIGIBLE_OOS_DAYS
    assert thresholds["min_active_days"] == MIN_ACTIVE_DAYS
    assert thresholds["capacity_days"] == pytest.approx(7.3)
    assert "trades_per_active_day" not in thresholds
    assert len(str(manifest["config_fingerprint"])) == SHA256_HEX_LENGTH


def test_residual_attribution_from_equity_and_market() -> None:
    idx = pd.date_range("2024-01-01", periods=80, freq="B")
    # 시장 +0.1%/일 내외, 전략은 시장 0.5배 + 알파 +0.05%/일 + 교대 노이즈.
    market_rets = [0.001 + (0.00005 if i % 2 == 0 else -0.00005) for i in range(80)]
    strategy_rets = [
        0.5 * market_rets[i] + 0.0005 + (0.0001 if i % 2 == 0 else -0.0001)
        for i in range(80)
    ]
    market_close = pd.Series(market_rets).add(1.0).cumprod().mul(100.0)
    strategy_equity = pd.Series(strategy_rets).add(1.0).cumprod().mul(10_000_000.0)
    market_df = pd.DataFrame({"close": market_close.values}, index=idx)
    equity_df = pd.DataFrame({"equity": strategy_equity.values}, index=idx)
    result = compute_residual_attribution(
        equity_df, market_df, start=idx[0].date(), end=idx[-1].date()
    )
    assert "alpha_annualized" in result
    assert "alpha_t_stat" in result
    assert "residual_edge_ratio" in result
    assert "verdict" in result


FOLDS_FOR_CAPACITY_CHECK = 8
FULL_WINDOW_DAYS = 60
TRADES_BELOW_CAPACITY = 12
MDD_PCT_FOR_CAPACITY_CHECK = -5.0
OOS_SHARPE_FOR_CAPACITY_CHECK = 0.8


def test_gate_input_respects_slots_per_leg_capacity() -> None:
    # slots_per_leg=3, avg_hold_days=14.6 → capacity_days = 4.866... → 60일 요구 13.
    gate = build_gate_input(
        [OOS_SHARPE_FOR_CAPACITY_CHECK] * FOLDS_FOR_CAPACITY_CHECK,
        [TRADES_BELOW_CAPACITY] * FOLDS_FOR_CAPACITY_CHECK,
        [MDD_PCT_FOR_CAPACITY_CHECK] * FOLDS_FOR_CAPACITY_CHECK,
        [FULL_WINDOW_DAYS] * FOLDS_FOR_CAPACITY_CHECK,
        [FULL_WINDOW_DAYS] * FOLDS_FOR_CAPACITY_CHECK,
        long_history_ok=True, new_oos_ok=True,
        avg_hold_days=14.6, slots_per_leg=3,
    )
    assert gate.trades_shortfall_folds == FOLDS_FOR_CAPACITY_CHECK
