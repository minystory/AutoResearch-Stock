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

import json
import logging
from dataclasses import dataclass, field
from datetime import date
from enum import Enum, auto
from pathlib import Path

logger = logging.getLogger("autoresearchstock.executor.cb")


class HaltingReason(Enum):
    """Why the circuit breaker tripped (ordered by severity)."""
    NONE = auto()
    DAILY_LOSS_LIMIT = auto()
    BALANCE_SYNC_FAILURE = auto()
    TOTAL_LOSS_LIMIT = auto()


@dataclass
class AccountState:
    """일일 계좌 위험 지표 스냅샷.

    부호 규약:
    - daily_pnl: 당일 실현손익 (음수=손실)
    - unrealized_pnl: 당일 미실현손익 (음수=손실, 선택 입력)
    - total_realized_loss: 누적 실현손익 (음수=손실)
    """

    date: date
    capital: int              # total equity at start of day
    daily_pnl: int            # realized P&L today (negative = loss)
    total_realized_loss: int  # cumulative realized P&L (negative = loss)
    unrealized_pnl: int = 0   # intraday unrealized P&L (negative = loss)
    total_capital: int | None = None  # 누적 손실 한도 분모(미지정 시 capital 사용)

    @property
    def total_daily_pnl(self) -> int:
        return self.daily_pnl + self.unrealized_pnl

    @property
    def daily_loss_pct(self) -> float:
        if self.capital <= 0:
            return 0.0
        return self.total_daily_pnl / self.capital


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

    # 자본 구간별 일일 손실 상한 (소액 ≤300만: -5%, 중액 ≤3천만: -2%, 고액 ≤1억+: -0.5%)
    TIERS: list[tuple[int, float]] = field(default_factory=lambda: [
        (3_000_000, -0.05),
        (30_000_000, -0.02),
        (100_000_000, -0.005),
    ])

    daily_start_capital: int = 0
    max_sync_failures: int = 3
    total_loss_limit_pct: float = 0.05
    state_path: Path | None = None

    triggered: bool = False
    last_reason: HaltingReason = HaltingReason.NONE
    state_date: date | None = None

    def __post_init__(self) -> None:
        if self.state_path is not None:
            self._load_state()

    def _load_state(self) -> None:
        if self.state_path is None or not self.state_path.exists():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("CircuitBreaker state JSON must be an object")
            self.triggered = bool(raw.get("triggered", False))
            reason_name = str(raw.get("last_reason", "NONE"))
            self.last_reason = HaltingReason[reason_name]
            self.daily_start_capital = int(raw.get("daily_start_capital", 0))
            sd = raw.get("state_date")
            self.state_date = date.fromisoformat(sd) if sd else None
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # 상태 파일 손상/비정상 스키마 시 fail-closed(Tier 3 잠금)로 전환한다.
            self.triggered = True
            self.last_reason = HaltingReason.TOTAL_LOSS_LIMIT
            logger.exception("CircuitBreaker state load failed; failing closed")

    def _save_state(self) -> None:
        if self.state_path is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            payload = {
                "triggered": self.triggered,
                "last_reason": self.last_reason.name,
                "daily_start_capital": self.daily_start_capital,
                "state_date": self.state_date.isoformat() if self.state_date else None,
            }
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            tmp.replace(self.state_path)
        except OSError:
            logger.exception("CircuitBreaker state save failed")

    def tier_threshold(
        self, capital: int, *, default_limit: float | None = None
    ) -> float:
        """Return the daily loss limit (negative %) for the given capital tier."""
        for cap, limit in self.TIERS:
            if capital <= cap:
                return limit
        if default_limit is not None:
            return default_limit
        return self.TIERS[-1][1] if self.TIERS else -0.005

    def check(
        self, account: AccountState, health: BrokerHealth
    ) -> HaltingReason:
        """Evaluate all 3 halting conditions.

        Returns:
            HaltingReason if any trigger fires, HaltingReason.NONE if safe.
        """
        # 심각도 순서(Tier 3 → 동기화 실패 → 일일 손실)로 판정해 강등을 방지한다.
        # 1. 누적 실현손실 > 5% of total_capital (Tier 3)
        total_base = account.total_capital if account.total_capital is not None else account.capital
        max_loss = total_base * self.total_loss_limit_pct
        if total_base > 0 and account.total_realized_loss <= -max_loss:
            return HaltingReason.TOTAL_LOSS_LIMIT

        # 2. Balance sync failure streak
        if health.balance_sync_failures >= self.max_sync_failures:
            return HaltingReason.BALANCE_SYNC_FAILURE

        # 3. Daily loss limit (tier-based)
        limit = self.tier_threshold(account.capital)
        if account.daily_loss_pct <= limit:
            return HaltingReason.DAILY_LOSS_LIMIT

        return HaltingReason.NONE

    def trip(self, reason: HaltingReason, *, on_date: date | None = None) -> None:
        """서킷브레이커를 발동하고 상태 파일이 있으면 원자적으로 저장한다.

        이미 발동된 경우 더 높은 심각도 사유로만 승격해 Tier 3 잠금이 강등되지 않도록 한다.
        """
        if reason == HaltingReason.NONE:
            return
        if not self.triggered or reason.value > self.last_reason.value:
            self.last_reason = reason
            if on_date is not None:
                self.state_date = on_date
        elif self.state_date is None and on_date is not None:
            self.state_date = on_date
        self.triggered = True
        self._save_state()
        logger.warning(
            "CIRCUIT BREAKER TRIPPED: %s", self.last_reason.name
        )

    def rollover_day(self, today: date) -> None:
        """거래일 변경 시 Tier 1/2만 자동 해제한다 (TOTAL_LOSS_LIMIT은 유지)."""
        if self.state_date is not None and today <= self.state_date:
            return
        self.state_date = today
        if self.triggered and self.last_reason != HaltingReason.TOTAL_LOSS_LIMIT:
            self.triggered = False
            self.last_reason = HaltingReason.NONE
            self.daily_start_capital = 0
        self._save_state()

    def operator_reset(self, *, approved: bool = False) -> bool:
        """운영자 명시 승인 시 Tier 3(TOTAL_LOSS_LIMIT) 포함 상태를 해제한다."""
        if not approved:
            logger.warning("operator_reset rejected: approved=True required")
            return False
        self.triggered = False
        self.last_reason = HaltingReason.NONE
        self.daily_start_capital = 0
        self._save_state()
        logger.info("Circuit breaker reset by operator approval")
        return True

    def reset(self) -> None:
        """일반 사유만 해제한다 (TOTAL_LOSS_LIMIT은 operator_reset 필수)."""
        if self.last_reason == HaltingReason.TOTAL_LOSS_LIMIT:
            logger.warning(
                "TOTAL_LOSS_LIMIT reset requires human approval — skipping auto-reset"
            )
            return
        self.triggered = False
        self.last_reason = HaltingReason.NONE
        self.daily_start_capital = 0
        self._save_state()
        logger.info("Circuit breaker reset")
