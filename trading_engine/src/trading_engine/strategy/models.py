"""전략 도메인 모델.

05_STRATEGY_ENGINE.md §6~§23 근거.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class MarketState(Enum):
    """시장 국면 (05 §8). MarketState ≠ 매매 신호."""

    UNKNOWN = "UNKNOWN"
    TREND_UP = "TREND_UP"
    TREND_DOWN = "TREND_DOWN"
    RANGE = "RANGE"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"


class SignalAction(Enum):
    """매매 신호 액션 (05 §14)."""

    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"


class ExitUrgency(Enum):
    """청산 긴급도 (05 §12)."""

    NORMAL = "NORMAL"
    HIGH = "HIGH"
    EMERGENCY = "EMERGENCY"


@dataclass(frozen=True)
class Signal:
    """Strategy Engine 최종 출력 (05 §14)."""

    symbol: str
    timestamp: datetime
    action: SignalAction
    reason: str
    confidence: float = 0.0
    target_weight: float | None = None
    metadata: dict = field(default_factory=dict)
    sell_ratio: float = 1.0


@dataclass(frozen=True)
class SignalReason:
    """Signal 생성 이유 (05 §22)."""

    code: str
    message: str = ""
    features: dict = field(default_factory=dict)


@dataclass(frozen=True)
class EntryDecision:
    """진입 판정 (05 §11)."""

    approved: bool
    confidence: float = 0.0
    reason: str = ""


@dataclass(frozen=True)
class ExitDecision:
    """청산 판정 (05 §12)."""

    should_exit: bool
    reason: str = ""
    urgency: ExitUrgency = ExitUrgency.NORMAL
    sell_ratio: float = 1.0


@dataclass(frozen=True)
class Candidate:
    """매매 검토 대상 종목 (05 §10). Candidate ≠ BUY 신호."""

    symbol: str
    timestamp: datetime
    reason: str
    market_state: MarketState = MarketState.UNKNOWN


@dataclass(frozen=True)
class StrategyConfig:
    """전략 설정 (05 §20)."""

    min_history_bars: int = 60
    allow_short: bool = False
    allow_pyramiding: bool = False
    cooldown_bars: int = 1
    min_confidence: float = 0.5


@dataclass(frozen=True)
class StrategyEvent:
    """전략 판단 기록 (05 §23)."""

    timestamp: datetime
    symbol: str
    event_type: str
    action: str
    reason: str
    features: dict = field(default_factory=dict)
