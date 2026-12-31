"""
AutoResearchStock — Broker adapter protocol and shared types.

All broker implementations (paper, KIS) must satisfy the BrokerAdapter
protocol so they can be swapped via a single environment variable.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol


class OrderSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class OrderStatusKind(StrEnum):
    PENDING = "PENDING"
    FILLED = "FILLED"
    PARTIAL = "PARTIAL"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class Balance:
    """Account balance snapshot."""

    total_krw: int
    available_krw: int
    total_value_krw: int  # cash + positions
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True, slots=True)
class Position:
    """Open position (one stock holding)."""

    code: str
    name: str
    quantity: int
    avg_price: int
    current_price: int | None = None
    profit_krw: int = 0
    profit_pct: float = 0.0
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True, slots=True)
class OrderResult:
    """Result of placing an order."""

    order_id: str
    code: str
    side: OrderSide
    quantity: int
    price: int | None  # None for market order
    status: OrderStatusKind
    message: str = ""


@dataclass(frozen=True, slots=True)
class Order:
    """An order record (for order status queries)."""

    order_id: str
    code: str
    side: OrderSide
    quantity: int
    price: int | None
    filled_quantity: int
    status: OrderStatusKind
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    # KIS 한국거래소전송주문조직번호 from the order-cash response output.
    # Needed as KRX_FWDG_ORD_ORGNO when cancelling via order-rvsecncl.
    krx_fwdg_ord_orgno: str = ""
    # 실체결 평균단가 및 누적 체결금액(미제공 시 None / 0).
    avg_fill_price: int | None = None
    filled_amount: int = 0


@dataclass(frozen=True, slots=True)
class Quote:
    """단일 종목 실시간 시세/시가/상하한가 스냅샷."""

    code: str
    current_price: int
    open_price: int
    prev_close: int
    upper_limit: int = 0
    lower_limit: int = 0
    volume: int = 0


class BrokerAdapter(Protocol):
    """Protocol that all broker implementations must satisfy.

    Implementations:
      - src/broker/paper/   — in-memory paper trading
      - src/broker/kis/     — Korea Investment & Securities OpenAPI
    """

    @property
    def is_paper(self) -> bool: ...

    async def get_balance(self) -> Balance: ...

    async def get_positions(self) -> list[Position]: ...

    async def place_buy_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult: ...

    async def place_sell_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult: ...

    async def cancel_order(self, order_id: str) -> bool: ...

    async def get_order_status(self, order_id: str) -> OrderStatusKind: ...

    async def get_today_orders(self) -> list[Order]: ...
