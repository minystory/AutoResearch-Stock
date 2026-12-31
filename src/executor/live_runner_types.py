"""일일 러너 페이즈 결과 타입 (장마감/장개시 공용 리프 모듈)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

__all__ = [
    "ClosePhaseReport",
    "OpenPhaseReport",
]


@dataclass(frozen=True)
class ClosePhaseReport:
    """장마감(15:45) 평가 및 대기 큐 적재 결과 요약."""

    as_of: date
    status: str
    queued_sells: int = 0
    queued_buys: int = 0
    market_state: str = "UNKNOWN"
    reconcile_allow_new_buy: bool = False
    stale_symbols: tuple[str, ...] = ()
    detail: str = ""


@dataclass(frozen=True)
class OpenPhaseReport:
    """장개시(09:00) 시가 집행 결과 요약."""

    trade_date: date
    status: str
    emergency_stop_count: int = 0
    submitted_sells: int = 0
    submitted_buys: int = 0
    skipped_buys: int = 0
    skipped_reasons: dict[str, str] = field(default_factory=dict)
    reconcile_allow_new_buy: bool = False
    detail: str = ""
