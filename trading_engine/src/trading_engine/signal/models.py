"""Signal Engine 도메인 모델.

10_SIGNAL_ENGINE.md §3~§4 근거.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class SignalType(Enum):
    ENTRY = "ENTRY"
    EXIT = "EXIT"
    HOLD = "HOLD"


class SignalReason(Enum):
    ENTRY_SETUP = "ENTRY_SETUP"
    EXIT_SIGNAL = "EXIT_SIGNAL"
    STOP_LOSS = "STOP_LOSS"
    TAKE_PROFIT = "TAKE_PROFIT"
    TIME_EXIT = "TIME_EXIT"
    NO_SIGNAL = "NO_SIGNAL"


@dataclass(frozen=True)
class Signal:
    signal_type: SignalType
    reason: SignalReason
    code: str
    timestamp: datetime
    strength: float = 1.0
    confidence: float = 1.0
    metadata: dict = field(default_factory=dict)
