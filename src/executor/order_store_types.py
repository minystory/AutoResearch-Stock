"""영속 주문 저장소 공용 타입 정의.

주문 상태, 저장 신호·주문·포지션 메타데이터와 V2 대기 결정 레코드를 정의한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum

from src.broker.base import OrderSide

__all__ = [
    "InvalidOrderTransitionError",
    "PositionMeta",
    "StoredOrder",
    "StoredOrderState",
    "StoredSignal",
    "StoredV2Decision",
]


class StoredOrderState(StrEnum):
    """영속 주문 상태 머신 단계."""

    PENDING = "PENDING"
    SUBMITTED = "SUBMITTED"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


class InvalidOrderTransitionError(ValueError):
    """허용되지 않은 주문 상태 전이 요청 시 발생한다."""


@dataclass(frozen=True)
class StoredSignal:
    """영속 신호 큐 항목."""

    code: str
    side: OrderSide
    price: int
    sector: str
    stop_loss: int
    created_at: date


@dataclass(frozen=True)
class StoredOrder:
    """영속 주문 레코드."""

    order_id: str
    code: str
    side: OrderSide
    quantity: int
    filled_quantity: int
    price: int | None
    state: StoredOrderState
    updated_at: datetime
    meta: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class PositionMeta:
    """보유 종목 진입일 및 메타데이터 (TP1/트레일링 영속 상태 포함)."""

    code: str
    entry_date: date
    sector: str
    avg_price: int
    quantity: int
    peak_close: float = 0.0
    tp1_taken: bool = False
    trail_level: float | None = None
    entry_atr_pct: float | None = None
    supertrend_level: float | None = None


@dataclass(frozen=True)
class StoredV2Decision:
    """장마감 평가 후 익일 시가 집행을 위해 영속 저장하는 V2 대기 결정."""

    intent_order_id: str
    symbol: str
    as_of: date
    side: OrderSide
    quantity: int
    reference_price: int
    reason: str
    market_state: str
    sell_ratio: float = 1.0
    is_tp1_partial: bool = False
    triggers_stop_lockout: bool = False
    sector: str = ""
    entry_atr_pct: float | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
