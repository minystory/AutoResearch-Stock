"""StrategyEngine — 전략 신호 생성 엔진.

05_STRATEGY_ENGINE.md §16~§27 근거.

핵심 흐름 (§16):
  Position 보유 → ExitPolicy → SELL
  No Position → CandidateDetector → EntryPolicy → BUY/HOLD

우선순위 (§17):
  Exit > Entry > HOLD
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from trading_engine.strategy.candidate import CandidateDetector
from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.entry_policy import EntryPolicy
from trading_engine.strategy.exit_policy import ExitPolicy
from trading_engine.strategy.models import (
    ExitDecision,
    ExitUrgency,
    Signal,
    SignalAction,
    StrategyConfig,
    StrategyEvent,
)


class Strategy(Protocol):
    """전략 인터페이스 (05 §27). Plugin으로 교체 가능."""

    def on_bar(self, context: StrategyContext) -> Signal: ...


class StrategyEngine:
    """전략 신호 생성 엔진 (05 §16)."""

    def __init__(
        self,
        candidate_detector: CandidateDetector,
        entry_policy: EntryPolicy,
        exit_policy: ExitPolicy,
        config: StrategyConfig | None = None,
    ) -> None:
        self._candidate = candidate_detector
        self._entry = entry_policy
        self._exit = exit_policy
        self._config = config or StrategyConfig()
        self._events: list[StrategyEvent] = []

    def on_bar(self, context: StrategyContext) -> Signal:
        now = context.timestamp

        # Exit 우선 (§17)
        if context.position_held:
            exit_decision = self._exit.evaluate(context)
            if exit_decision.should_exit:
                self._log(now, context.symbol, "EXIT", exit_decision.reason)
                return Signal(
                    symbol=context.symbol,
                    timestamp=now,
                    action=SignalAction.SELL,
                    reason=exit_decision.reason,
                    sell_ratio=exit_decision.sell_ratio,
                )
            self._log(now, context.symbol, "HOLD", "position_active")
            return Signal(
                symbol=context.symbol,
                timestamp=now,
                action=SignalAction.HOLD,
                reason="position_active",
            )

        # Entry
        candidate = self._candidate.detect(context)
        if candidate is None:
            self._log(now, context.symbol, "HOLD", "no_candidate")
            return Signal(
                symbol=context.symbol,
                timestamp=now,
                action=SignalAction.HOLD,
                reason="no_candidate",
            )

        entry_decision = self._entry.evaluate(context, candidate)
        if not entry_decision.approved:
            self._log(now, context.symbol, "HOLD", "entry_rejected")
            return Signal(
                symbol=context.symbol,
                timestamp=now,
                action=SignalAction.HOLD,
                reason="entry_rejected",
            )

        self._log(now, context.symbol, "BUY", candidate.reason)
        return Signal(
            symbol=context.symbol,
            timestamp=now,
            action=SignalAction.BUY,
            reason=candidate.reason,
            confidence=entry_decision.confidence,
        )

    @property
    def exit_policy(self) -> ExitPolicy:
        return self._exit

    @property
    def events(self) -> list[StrategyEvent]:
        return list(self._events)

    def _log(self, ts: datetime, symbol: str, action: str, reason: str) -> None:
        self._events.append(
            StrategyEvent(
                timestamp=ts,
                symbol=symbol,
                event_type=action,
                action=action,
                reason=reason,
            )
        )
