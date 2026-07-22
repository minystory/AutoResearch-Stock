"""ExitPolicy — 보유 포지션 청산 여부 결정.

05_STRATEGY_ENGINE.md §12 근거.
"""

from __future__ import annotations

from typing import Protocol

from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.models import ExitDecision


class ExitPolicy(Protocol):
    """청산 정책 인터페이스 (05 §12).

    보유 포지션에 대해서만 평가한다.
    """

    def evaluate(self, context: StrategyContext) -> ExitDecision: ...
