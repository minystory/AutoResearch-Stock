"""ExitSignalDetector — 청산 신호 탐지.

10_SIGNAL_ENGINE.md §9 근거.
Trend Failure / Time Exit 조건을 평가.
Stop은 Risk Manager 책임 — Signal Engine에서는 Strategy Exit만 담당.
"""

from __future__ import annotations

from datetime import datetime

from trading_engine.signal.models import Signal, SignalReason, SignalType


class ExitSignalDetector:
    def __init__(self, max_holding_days: int = 60) -> None:
        self._max_holding = max_holding_days

    def evaluate(
        self,
        features: dict,
        code: str,
        ts: datetime,
        holding_days: int = 0,
    ) -> Signal | None:
        if self._trend_failure(features):
            return Signal(
                signal_type=SignalType.EXIT,
                reason=SignalReason.EXIT_SIGNAL,
                code=code,
                timestamp=ts,
                metadata={"exit_type": "TREND_FAILURE"},
            )

        if holding_days >= self._max_holding:
            return Signal(
                signal_type=SignalType.EXIT,
                reason=SignalReason.TIME_EXIT,
                code=code,
                timestamp=ts,
                metadata={"exit_type": "TIME_EXIT", "holding_days": holding_days},
            )

        return None

    def _trend_failure(self, f: dict) -> bool:
        close = f.get("close", 0)
        ma200 = f.get("ma200", 0)
        return bool(close < ma200 and ma200 > 0)
