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


class RegimeGate(Protocol):
    """공용 기본 엔진 레짐 게이트 인터페이스 (덕타이핑 호환)."""

    @property
    def allow_new_entry(self) -> bool: ...

    @property
    def max_gross_exposure(self) -> float: ...

    @property
    def forced_reduce_pct(self) -> float: ...
