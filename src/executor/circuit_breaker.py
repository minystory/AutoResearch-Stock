"""
AutoResearchStock — 3-Tier + step-based circuit breaker.

Halts trading automatically when any of these trigger:
  1. Daily loss exceeds tier-based limit (소액 -5% / 중액 -2% / 고액 -0.5%)
  2. Balance sync fails 3 consecutive times
  3. Total realized loss exceeds 5% of account capital

When triggered: new buy orders blocked, pending orders canceled,
Telegram alert sent. Human approval required to resume after Tier 3.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from enum import Enum, auto
from typing import NamedTuple

logger = logging.getLogger("autoresearchstock.executor.cb")


class HaltingReason(Enum):
    """Why the circuit breaker tripped (ordered by severity)."""
    NONE = auto()
    DAILY_LOSS_LIMIT = auto()
    BALANCE_SYNC_FAILURE = auto()
    TOTAL_LOSS_LIMIT = auto()


@dataclass
class AccountState:
    """Snapshot of account risk metrics for one day."""

    date: date
    capital: int              # total equity at start of day
    daily_pnl: int            # realized P&L today
    total_realized_loss: int  # cumulative realized loss since start

    @property
    def daily_loss_pct(self) -> float:
        if self.capital <= 0:
            return 0.0
        return self.daily_pnl / self.capital


@dataclass
class BrokerHealth:
    """Health metrics for the broker connection."""

    balance_sync_failures: int = 0
    last_sync_ok: bool = True
    total_orders_today: int = 0

    def record_sync_failure(self) -> None:
        self.balance_sync_failures += 1
        self.last_sync_ok = False

    def record_sync_success(self) -> None:
        self.balance_sync_failures = 0
        self.last_sync_ok = True


@dataclass
class CircuitBreaker:
    """3-tier circuit breaker with step-based loss thresholds.

    Capital tiers:
      - SMALL  (≤ 3,000,000원):  daily loss limit -5.0%
      - MID    (≤ 30,000,000원): daily loss limit -2.0%
      - LARGE  (> 30,000,000원): daily loss limit -0.5%

    When any halting condition triggers:
      - new buy orders are auto-blocked
      - pending orders should be canceled by the caller
      - a Telegram alert is sent (caller responsibility)
      - Tier 3 (TOTAL_LOSS_LIMIT) requires human approval to resume
    """

    # Tier thresholds (capital in KRW → daily loss %)
    TIERS: list[tuple[int, float]] = field(default_factory=lambda: [
        (3_000_000, -0.05),     # 소액: 300만 이하 → -5%
        (30_000_000, -0.02),    # 중액: 3,000만 이하 → -2%
        (1_000_000_000, -0.005), # 고액: 1억 이상 → -0.5%
    ])

    daily_start_capital: int = 0
    max_sync_failures: int = 3
    total_loss_limit_pct: float = 0.05

    triggered: bool = False
    last_reason: HaltingReason = HaltingReason.NONE

    def tier_threshold(self, capital: int) -> float:
        """Return the daily loss limit (negative %) for the given capital tier."""
        for cap, limit in self.TIERS:
            if capital <= cap:
                return limit
        return -0.005  # default: largest tier

    def check(
        self, account: AccountState, health: BrokerHealth
    ) -> HaltingReason:
        """Evaluate all 3 halting conditions.

        Returns:
            HaltingReason if any trigger fires, HaltingReason.NONE if safe.
        """
        # 1. Daily loss limit (tier-based)
        limit = self.tier_threshold(account.capital)
        if account.daily_loss_pct <= limit:
            return HaltingReason.DAILY_LOSS_LIMIT

        # 2. Balance sync failure streak
        if health.balance_sync_failures >= self.max_sync_failures:
            return HaltingReason.BALANCE_SYNC_FAILURE

        # 3. Total realized loss > 5% of capital
        max_loss = account.capital * self.total_loss_limit_pct
        if account.total_realized_loss <= -max_loss:
            return HaltingReason.TOTAL_LOSS_LIMIT

        return HaltingReason.NONE

    def trip(self, reason: HaltingReason) -> None:
        """Activate the circuit breaker."""
        if reason == HaltingReason.NONE:
            return
        self.triggered = True
        self.last_reason = reason
        logger.warning(
            "CIRCUIT BREAKER TRIPPED: %s", reason.name
        )

    def reset(self) -> None:
        """Reset the circuit breaker (requires human approval for Tier 3)."""
        if self.last_reason == HaltingReason.TOTAL_LOSS_LIMIT:
            logger.warning(
                "TOTAL_LOSS_LIMIT reset requires human approval — skipping auto-reset"
            )
            return
        self.triggered = False
        self.last_reason = HaltingReason.NONE
        self.daily_start_capital = 0
        logger.info("Circuit breaker reset")
