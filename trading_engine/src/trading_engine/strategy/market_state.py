"""MarketStateDetector — 시장 국면 판정.

05_STRATEGY_ENGINE.md §9 근거.
"""

from __future__ import annotations

from typing import Protocol

from trading_engine.strategy.models import MarketState


class MarketStateDetector(Protocol):
    """시장 국면 감지기 인터페이스 (05 §9).

    MarketState를 직접 매매 신호로 변환하지 않는다.
    """

    def detect(self, bar_data: dict) -> MarketState: ...
