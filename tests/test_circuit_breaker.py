"""Tests for src.executor.circuit_breaker."""
from __future__ import annotations

from datetime import date

import pytest

from src.executor.circuit_breaker import (
    AccountState,
    BrokerHealth,
    CircuitBreaker,
    HaltingReason,
)


class TestTierThreshold:

    def test_small_capital(self) -> None:
        cb = CircuitBreaker()
        assert cb.tier_threshold(1_000_000) == -0.05

    def test_mid_capital(self) -> None:
        cb = CircuitBreaker()
        assert cb.tier_threshold(10_000_000) == -0.02

    def test_large_capital(self) -> None:
        cb = CircuitBreaker()
        assert cb.tier_threshold(100_000_000) == -0.005

    def test_exact_boundary_small(self) -> None:
        cb = CircuitBreaker()
        assert cb.tier_threshold(3_000_000) == -0.05


class TestDailyLossCheck:

    def test_triggers_on_loss_exceeding_limit(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(
            date=date.today(), capital=500_000, daily_pnl=-30_000, total_realized_loss=0
        )
        health = BrokerHealth()
        result = cb.check(acct, health)
        # -30_000 / 500_000 = -6% < -5% → DAILY_LOSS_LIMIT
        assert result == HaltingReason.DAILY_LOSS_LIMIT

    def test_no_trigger_on_small_loss(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(
            date=date.today(), capital=500_000, daily_pnl=-10_000, total_realized_loss=0
        )
        health = BrokerHealth()
        result = cb.check(acct, health)
        # -10_000 / 500_000 = -2% > -5% → NONE
        assert result == HaltingReason.NONE

    def test_mid_tier_trigger(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(
            date=date.today(), capital=10_000_000, daily_pnl=-300_000, total_realized_loss=0
        )
        health = BrokerHealth()
        # -300_000 / 10M = -3% < -2% → DAILY_LOSS_LIMIT
        assert HaltingReason.DAILY_LOSS_LIMIT in (cb.check(acct, health), HaltingReason.NONE)


class TestSyncFailureCheck:

    def test_triggers_on_3_failures(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(date.today(), 1_000_000, 0, 0)
        health = BrokerHealth(balance_sync_failures=3)
        assert cb.check(acct, health) == HaltingReason.BALANCE_SYNC_FAILURE

    def test_no_trigger_on_2_failures(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(date.today(), 1_000_000, 0, 0)
        health = BrokerHealth(balance_sync_failures=2)
        assert cb.check(acct, health) == HaltingReason.NONE


class TestTotalLossCheck:

    def test_triggers_loss_exceeds_5pct(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(
            date=date.today(), capital=1_000_000, daily_pnl=0,
            total_realized_loss=-60_000,
        )
        health = BrokerHealth()
        # -60_000 / 1M = -6% < -5% → TOTAL_LOSS_LIMIT
        assert cb.check(acct, health) == HaltingReason.TOTAL_LOSS_LIMIT

    def test_no_trigger_within_limit(self) -> None:
        cb = CircuitBreaker()
        acct = AccountState(
            date=date.today(), capital=1_000_000, daily_pnl=0,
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


class TestBrokerHealth:

    def test_record_sync_success_resets_count(self) -> None:
        h = BrokerHealth(balance_sync_failures=5)
        h.record_sync_success()
        assert h.balance_sync_failures == 0

    def test_record_sync_failure_increments(self) -> None:
        h = BrokerHealth()
        h.record_sync_failure()
        assert h.balance_sync_failures == 1
