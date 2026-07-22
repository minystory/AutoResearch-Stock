"""EntryPolicy — 신규 진입 여부 결정.

05_STRATEGY_ENGINE.md §11 근거.
"""

from __future__ import annotations

from typing import Protocol

from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.models import Candidate, EntryDecision


class EntryPolicy(Protocol):
    """진입 정책 인터페이스 (05 §11).

    Candidate가 진입 조건을 충족하는지 평가한다.
    """

    def evaluate(self, context: StrategyContext, candidate: Candidate) -> EntryDecision: ...
