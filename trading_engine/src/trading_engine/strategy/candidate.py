"""CandidateDetector — 매매 후보 종목 탐지.

05_STRATEGY_ENGINE.md §10 근거.
"""

from __future__ import annotations

from typing import Protocol

from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.models import Candidate


class CandidateDetector(Protocol):
    """후보 종목 탐지기 인터페이스 (05 §10).

    Candidate는 BUY 신호가 아니다 — 검토할 가치가 있는 상태일 뿐이다.
    """

    def detect(self, context: StrategyContext) -> Candidate | None: ...
