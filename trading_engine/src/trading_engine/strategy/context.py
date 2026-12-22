"""StrategyContext — 전략 판단에 필요한 읽기전용 상태.

05_STRATEGY_ENGINE.md §5 근거.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from trading_engine.strategy.models import MarketState


@dataclass(frozen=True)
class StrategyContext:
    """전략 판단용 읽기전용 컨텍스트 (05 §5).

    Strategy는 Context를 통해 상태를 읽기만 하고 변경할 수 없다.
    """

    timestamp: datetime
    symbol: str
    market_state: MarketState = MarketState.UNKNOWN
    position_held: bool = False
    bars_since_entry: int = 0
    has_sufficient_history: bool = True
    features: dict = field(default_factory=dict)
    entry_price: float = 0.0
    current_price: float = 0.0
    entry_timestamp: datetime | None = None
