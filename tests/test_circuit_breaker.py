"""Tests for src.executor.circuit_breaker."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from src.executor.circuit_breaker import (
    AccountState,
    BrokerHealth,
    CircuitBreaker,
    HaltingReason,
)

_SMALL_LIMIT = -0.05
_MID_LIMIT = -0.02
_LARGE_LIMIT = -0.005
_TEST_DAY = date(2026, 12, 20)


class TestTierThreshold:

    def test_small_capital(self) -> None:
        cb = CircuitBreaker()
        assert cb.tier_threshold(1_000_000) == _SMALL_LIMIT

    def test_mid_capital(self) -> None:
        cb = CircuitBreaker()
        assert cb.tier_threshold(10_000_000) == _MID_LIMIT

    def test_large_capital(self) -> None:
        cb = CircuitBreaker()
        assert cb.tier_threshold(100_000_000) == _LARGE_LIMIT

    def test_exact_boundary_small(self) -> None:
        cb = CircuitBreaker()
        assert cb.tier_threshold(3_000_000) == _SMALL_LIMIT

    def test_custom_tiers_exceeding_top_uses_largest_tier_and_default_limit(self) -> None:
        expected_top = -0.01
        expected_custom_default = -0.008
        expected_empty_fallback = -0.005
        cb = CircuitBreaker(TIERS=[(5_000_000, -0.03), (20_000_000, expected_top)])
        assert cb.tier_threshold(50_000_000) == expected_top
        assert (
            cb.tier_threshold(50_000_000, default_limit=expected_custom_default)
            == expected_custom_default
        )
        assert CircuitBreaker(TIERS=[]).tier_threshold(1_000_000) == expected_empty_fallback


class TestDailyLossCheck:

    def test_triggers_on_loss_exceeding_limit(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(
            date=_TEST_DAY, capital=500_000, daily_pnl=-30_000, total_realized_loss=0
        )
        health = BrokerHealth()
        result = cb.check(acct, health)
        # -30_000 / 500_000 = -6% < -5% → DAILY_LOSS_LIMIT
        assert result == HaltingReason.DAILY_LOSS_LIMIT

    def test_no_trigger_on_small_loss(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(
            date=_TEST_DAY, capital=500_000, daily_pnl=-10_000, total_realized_loss=0
        )
        health = BrokerHealth()
        result = cb.check(acct, health)
        # -10_000 / 500_000 = -2% > -5% → NONE
        assert result == HaltingReason.NONE

    def test_mid_tier_trigger(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(
            date=_TEST_DAY, capital=10_000_000, daily_pnl=-300_000, total_realized_loss=0
        )
        health = BrokerHealth()
        # -300_000 / 10M = -3% < -2% → DAILY_LOSS_LIMIT
        assert cb.check(acct, health) == HaltingReason.DAILY_LOSS_LIMIT

    def test_unrealized_loss_triggers_daily_limit(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(
            date=_TEST_DAY,
            capital=10_000_000,
            daily_pnl=0,
            unrealized_pnl=-250_000,
            total_realized_loss=0,
        )
        assert cb.check(acct, BrokerHealth()) == HaltingReason.DAILY_LOSS_LIMIT


class TestSyncFailureCheck:

    def test_triggers_on_3_failures(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(_TEST_DAY, 1_000_000, 0, 0)
        health = BrokerHealth(balance_sync_failures=3)
        assert cb.check(acct, health) == HaltingReason.BALANCE_SYNC_FAILURE

    def test_no_trigger_on_2_failures(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(_TEST_DAY, 1_000_000, 0, 0)
        health = BrokerHealth(balance_sync_failures=2)
        assert cb.check(acct, health) == HaltingReason.NONE


class TestTotalLossCheck:

    def test_triggers_loss_exceeds_5pct(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(
            date=_TEST_DAY, capital=1_000_000, daily_pnl=0,
            total_realized_loss=-60_000,
        )
        health = BrokerHealth()
        # -60_000 / 1M = -6% < -5% → TOTAL_LOSS_LIMIT
        assert cb.check(acct, health) == HaltingReason.TOTAL_LOSS_LIMIT

    def test_no_trigger_within_limit(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(
            date=_TEST_DAY, capital=1_000_000, daily_pnl=0,
            total_realized_loss=-30_000,
        )
        health = BrokerHealth()
        assert cb.check(acct, health) == HaltingReason.NONE


class TestTripAndReset:

    def test_trip_sets_triggered(self) -> None:
        cb = CircuitBreaker()
        cb.trip(HaltingReason.DAILY_LOSS_LIMIT)
        assert cb.triggered is True
        assert cb.last_reason == HaltingReason.DAILY_LOSS_LIMIT

    def test_reset_clears_normal_reason(self) -> None:
        cb = CircuitBreaker()
        cb.trip(HaltingReason.DAILY_LOSS_LIMIT)
        cb.reset()
        assert cb.triggered is False

    def test_reset_blocked_on_total_loss(self) -> None:
        cb = CircuitBreaker()
        cb.trip(HaltingReason.TOTAL_LOSS_LIMIT)
        cb.reset()
        assert cb.triggered is True  # Should not reset

    def test_persist_rollover_and_operator_reset(self, tmp_path: Path) -> None:
        state_file = tmp_path / "cb.json"
        cb = CircuitBreaker(state_path=state_file)
        cb.trip(HaltingReason.DAILY_LOSS_LIMIT, on_date=date(2026, 12, 20))
        reloaded = CircuitBreaker(state_path=state_file)
        assert reloaded.triggered is True
        reloaded.rollover_day(date(2026, 12, 21))
        assert reloaded.triggered is False

        reloaded.trip(HaltingReason.TOTAL_LOSS_LIMIT, on_date=date(2026, 12, 21))
        reloaded2 = CircuitBreaker(state_path=state_file)
        reloaded2.rollover_day(date(2026, 12, 22))
        assert reloaded2.triggered is True  # Tier 3는 날짜 변경으로 자동 해제 금지
        assert reloaded2.operator_reset(approved=False) is False
        assert reloaded2.triggered is True
        assert reloaded2.operator_reset(approved=True) is True
        assert reloaded2.triggered is False

    def test_tier3_cannot_be_downgraded_and_priority_order(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(
            date=date(2026, 12, 21),
            capital=1_000_000,
            daily_pnl=-100_000,
            total_realized_loss=-60_000,
        )
        health = BrokerHealth(balance_sync_failures=3)
        assert cb.check(acct, health) == HaltingReason.TOTAL_LOSS_LIMIT
        cb.trip(HaltingReason.TOTAL_LOSS_LIMIT, on_date=date(2026, 12, 21))
        cb.trip(HaltingReason.DAILY_LOSS_LIMIT, on_date=date(2026, 12, 22))
        cb.trip(HaltingReason.BALANCE_SYNC_FAILURE, on_date=date(2026, 12, 22))
        assert cb.last_reason == HaltingReason.TOTAL_LOSS_LIMIT
        cb.rollover_day(date(2026, 12, 23))
        assert cb.triggered is True

    @pytest.mark.parametrize("payload", ["{not-json", "null", "[]", '{"state_date": 123}'])
    def test_corrupt_state_file_fails_closed(self, tmp_path: Path, payload: str) -> None:
        state_file = tmp_path / "corrupt_cb.json"
        state_file.write_text(payload, encoding="utf-8")
        cb = CircuitBreaker(state_path=state_file)
        assert cb.triggered is True
        assert cb.last_reason == HaltingReason.TOTAL_LOSS_LIMIT


class TestBrokerHealth:

    def test_record_sync_success_resets_count(self) -> None:
        h = BrokerHealth(balance_sync_failures=5)
        h.record_sync_success()
        assert h.balance_sync_failures == 0

    def test_record_sync_failure_increments(self) -> None:
        h = BrokerHealth()
        h.record_sync_failure()
        assert h.balance_sync_failures == 1
