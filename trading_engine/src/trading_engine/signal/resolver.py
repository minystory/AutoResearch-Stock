"""SignalResolver — 우선순위 기반 신호 충돌 해결.

10_SIGNAL_ENGINE.md §11 근거.
STOP_LOSS(100) > RISK_EXIT(90) > STRATEGY_EXIT(80) > ENTRY(50) > HOLD(0)
"""

from __future__ import annotations

from datetime import datetime

from trading_engine.signal.models import Signal, SignalReason, SignalType

_PRIORITY: dict[SignalReason, int] = {
    SignalReason.STOP_LOSS: 100,
    SignalReason.TAKE_PROFIT: 90,
    SignalReason.EXIT_SIGNAL: 80,
    SignalReason.TIME_EXIT: 80,
    SignalReason.ENTRY_SETUP: 50,
    SignalReason.NO_SIGNAL: 0,
}


class SignalResolver:
    """우선순위 기반 신호 선택."""

    def resolve(self, signals: list[Signal], code: str, ts: datetime) -> Signal:
        if not signals:
            return Signal(
                signal_type=SignalType.HOLD,
                reason=SignalReason.NO_SIGNAL,
                code=code,
                timestamp=ts,
            )

        return max(signals, key=lambda s: _PRIORITY.get(s.reason, 0))
