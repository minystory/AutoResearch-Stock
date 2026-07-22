"""SignalEngine — 진입/청산 신호 생성 통합.

10_SIGNAL_ENGINE.md §12 근거.

10_Signal → 05_strategy.Signal 변환:
  signal.SignalType.ENTRY → SignalAction.BUY
  signal.SignalType.EXIT  → SignalAction.SELL
  signal.SignalType.HOLD  → SignalAction.HOLD
"""

from __future__ import annotations

from datetime import datetime

from trading_engine.signal.entry_signal import EntrySignalDetector
from trading_engine.signal.exit_signal import ExitSignalDetector
from trading_engine.signal.models import Signal as RawSignal, SignalType
from trading_engine.signal.resolver import SignalResolver
from trading_engine.strategy.models import Signal, SignalAction


def to_strategy_signal(raw: RawSignal) -> Signal:
    """10_Signal → 05_strategy.Signal 변환."""
    action_map = {
        SignalType.ENTRY: SignalAction.BUY,
        SignalType.EXIT: SignalAction.SELL,
        SignalType.HOLD: SignalAction.HOLD,
    }
    return Signal(
        symbol=raw.code,
        timestamp=raw.timestamp,
        action=action_map.get(raw.signal_type, SignalAction.HOLD),
        reason=raw.reason.value,
        confidence=raw.confidence,
        metadata=raw.metadata,
    )


class SignalEngine:
    def __init__(
        self,
        entry_detector: EntrySignalDetector | None = None,
        exit_detector: ExitSignalDetector | None = None,
    ) -> None:
        self._entry = entry_detector or EntrySignalDetector()
        self._exit = exit_detector or ExitSignalDetector()
        self._resolver = SignalResolver()

    def evaluate(
        self,
        features: dict,
        code: str,
        ts: datetime,
        holding_days: int = 0,
    ) -> RawSignal:
        signals: list[RawSignal] = []

        entry_signal = self._entry.evaluate(features, code, ts)
        if entry_signal is not None:
            signals.append(entry_signal)

        exit_signal = self._exit.evaluate(features, code, ts, holding_days)
        if exit_signal is not None:
            signals.append(exit_signal)

        return self._resolver.resolve(signals, code, ts)

    def to_strategy_signal(self, raw: RawSignal) -> Signal:
        """10_Signal → 05_strategy.Signal 변환 (편의 메서드)."""
        return to_strategy_signal(raw)
