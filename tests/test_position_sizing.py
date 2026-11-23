"""Position sizing seam tests: risk-based share count, constraints, Kelly budget."""

# ruff: noqa: PLR2004

from __future__ import annotations

import pytest

from src.portfolio.sizing import size_position


def test_fixed_fractional_risks_one_percent_of_account() -> None:
    result = size_position(
        account_size=100_000,
        entry_price=155.0,
        stop_price=148.5,
        risk_pct=1.0,
    )

    assert result.method == "fixed_fractional"
    assert result.shares == 153  # floor(1000 / 6.5)
    assert result.stop_price == 148.5
    assert result.position_value == 23_715.0
    assert result.risk_dollars == 994.5
    assert result.risk_pct == 0.99
    assert result.binding_constraint is None


def test_max_position_pct_binds_before_risk_budget() -> None:
    result = size_position(
        account_size=100_000,
        entry_price=155.0,
        stop_price=148.5,
        risk_pct=1.0,
        max_position_pct=20.0,
    )

    assert result.shares == 129  # floor(20000 / 155)
    assert result.binding_constraint == "max_position_pct"


def test_sector_limit_uses_remaining_exposure_room() -> None:
    result = size_position(
        account_size=100_000,
        entry_price=155.0,
        stop_price=148.5,
        risk_pct=1.0,
        max_sector_pct=30.0,
        current_sector_exposure=25.0,
    )

    assert result.shares == 32  # floor(5000 / 155)
    assert result.binding_constraint == "max_sector_pct"


def test_atr_derives_stop_and_sizes_against_it() -> None:
    result = size_position(
        account_size=100_000,
        entry_price=100.0,
        atr=2.0,
        atr_multiplier=2.0,
        risk_pct=1.0,
    )

    assert result.method == "atr_based"
    assert result.stop_price == 96.0
    assert result.shares == 250  # floor(1000 / 4)
    assert result.risk_dollars == 1000.0


def test_kelly_without_entry_returns_half_kelly_budget() -> None:
    result = size_position(
        account_size=100_000,
        win_rate=0.55,
        avg_win=2.0,
        avg_loss=1.0,
    )

    assert result.method == "kelly"
    assert result.shares == 0
    assert result.risk_budget == 16_250.0  # (((0.55 - 0.45/2) * 100) / 2)% of 100k


def test_kelly_with_entry_uses_half_kelly_budget_and_stop() -> None:
    result = size_position(
        account_size=100_000,
        entry_price=50.0,
        stop_price=45.0,
        win_rate=0.55,
        avg_win=2.0,
        avg_loss=1.0,
    )

    assert result.method == "kelly"
    assert result.shares == 3_250  # floor(16250 / 5)
    assert result.risk_dollars == 16_250.0
    assert result.risk_pct == 16.25


@pytest.mark.parametrize(
    ("entry_price", "stop_price"),
    [(100.0, 100.0), (100.0, 101.0)],
)
def test_rejects_stop_at_or_above_entry(entry_price: float, stop_price: float) -> None:
    with pytest.raises(ValueError, match="stop_price must be below entry_price"):
        size_position(
            account_size=10_000,
            entry_price=entry_price,
            stop_price=stop_price,
            risk_pct=1.0,
        )


def test_rejects_missing_risk_inputs() -> None:
    with pytest.raises(ValueError, match="stop_price or atr"):
        size_position(account_size=10_000, entry_price=100.0, risk_pct=1.0)
