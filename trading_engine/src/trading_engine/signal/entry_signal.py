"""EntrySignalDetector — 신규 진입 신호 탐지.

10_SIGNAL_ENGINE.md §6~§8 근거.
Trend → Pullback → Trigger 순서로 평가.
"""

from __future__ import annotations

from datetime import datetime

from trading_engine.signal.models import Signal, SignalReason, SignalType


class EntrySignalDetector:
    def __init__(
        self,
        long_ma_period: int = 200,
        medium_ma_period: int = 50,
        min_pullback_pct: float = -0.15,
        max_pullback_pct: float = -0.03,
    ) -> None:
        self._long_ma = long_ma_period
        self._medium_ma = medium_ma_period
        self._min_pullback = min_pullback_pct
        self._max_pullback = max_pullback_pct

    def evaluate(self, features: dict, code: str, ts: datetime) -> Signal | None:
        if not self._trend_ok(features):
            return None
        if not self._pullback_ok(features):
            return None
        if not self._trigger_ok(features):
            return None

        return Signal(
            signal_type=SignalType.ENTRY,
            reason=SignalReason.ENTRY_SETUP,
            code=code,
            timestamp=ts,
            metadata={"setup": "TREND_PULLBACK"},
        )

    def _trend_ok(self, f: dict) -> bool:
        close = f.get("close", 0)
        ma200 = f.get("ma200", 0)
        ma50 = f.get("ma50", 0)
        return bool(close > ma200 and ma50 > ma200)

    def _pullback_ok(self, f: dict) -> bool:
        pct = f.get("pullback_pct", 0)
        return bool(self._min_pullback <= pct <= self._max_pullback)

    def _trigger_ok(self, f: dict) -> bool:
        return bool(f.get("trigger", False))
