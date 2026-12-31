"""V2 trading_engine ↔ 외부 브로커 어댑터 덕 타이핑 브리지 (Phase 3).

독립 패키지 경계(`trading_engine` → `src/` 직접 import 금지)를 유지하기 위해
로컬 `Protocol`과 호가 라운딩 콜백(`TickRounder`) 주입으로 동작한다.
`OrderIntent`(MARKET, Decimal 수량)를 지정가·정수 주수로 변환하고,
브로커 응답 상태(`PENDING`/`PARTIAL`/`FILLED`/`CANCELLED`/`REJECTED`)를
`LiveOrderOutcome` 및 `Fill`로 역매핑한다.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, Decimal
from enum import Enum
from typing import TYPE_CHECKING, Protocol

from trading_engine.common import Fill, Side
from trading_engine.execution.cost_model import krx_tick_size
from trading_engine.execution.execution_models import OrderIntent

if TYPE_CHECKING:
    from trading_engine.strategy_def.schemas import StrategyDefinition

TickRounder = Callable[[int, Side], int]


def krx_tick_rounder(price: int, side: Side, *, is_etf: bool = False) -> int:
    """현행 KRX(2023+) 호가단위 기준으로 지정가를 보수적 방향으로 라운딩한다."""
    if price <= 0:
        raise ValueError(f"price must be positive: {price}")
    step = krx_tick_size(price, year=2023, is_etf=is_etf)
    if side == Side.BUY:
        floored = (price // step) * step
        return max(step, floored)
    ceiled = ((price + step - 1) // step) * step
    return max(step, ceiled)


class LiveOrderStatus(Enum):
    """브로커 주문 상태를 trading_engine 표준으로 역매핑한 상태."""

    PENDING = "PENDING"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"
    NOT_FOUND = "NOT_FOUND"
    SKIPPED_ZERO_QTY = "SKIPPED_ZERO_QTY"


class BrokerOrderResultProtocol(Protocol):
    """외부 브로커 `OrderResult` 덕 타이핑 계약."""

    @property
    def order_id(self) -> str: ...

    @property
    def code(self) -> str: ...

    @property
    def quantity(self) -> int: ...

    @property
    def price(self) -> int | None: ...

    @property
    def status(self) -> object: ...

    @property
    def message(self) -> str: ...


class BrokerOrderProtocol(Protocol):
    """외부 브로커 `Order` 덕 타이핑 계약."""

    @property
    def order_id(self) -> str: ...

    @property
    def code(self) -> str: ...

    @property
    def quantity(self) -> int: ...

    @property
    def filled_quantity(self) -> int: ...

    @property
    def price(self) -> int | None: ...

    @property
    def status(self) -> object: ...


class LiveBrokerProtocol(Protocol):
    """외부 `BrokerAdapter` 덕 타이핑 계약 (`src/` 직접 import 회피)."""

    async def place_buy_order(
        self, code: str, qty: int, price: int | None = None
    ) -> BrokerOrderResultProtocol: ...

    async def place_sell_order(
        self, code: str, qty: int, price: int | None = None
    ) -> BrokerOrderResultProtocol: ...

    async def cancel_order(self, order_id: str) -> bool: ...

    async def get_order_status(self, order_id: str) -> object: ...

    async def get_today_orders(self) -> Sequence[BrokerOrderProtocol]: ...


@dataclass(frozen=True)
class LiveOrderOutcome:
    """브리지 주문 제출/역매핑 결과."""

    intent_order_id: str
    broker_order_id: str
    symbol: str
    side: Side
    requested_qty: Decimal
    submitted_qty: int
    limit_price: int | None
    residual_value: Decimal
    status: LiveOrderStatus
    message: str = ""
    fill: Fill | None = None


def _normalize_status(raw_status: object) -> LiveOrderStatus:
    value = getattr(raw_status, "value", raw_status)
    text = str(value).upper()
    mapping = {
        "PENDING": LiveOrderStatus.PENDING,
        "PARTIAL": LiveOrderStatus.PARTIAL,
        "FILLED": LiveOrderStatus.FILLED,
        "CANCELLED": LiveOrderStatus.CANCELLED,
        "CANCELED": LiveOrderStatus.CANCELLED,
        "REJECTED": LiveOrderStatus.REJECTED,
        "UNKNOWN": LiveOrderStatus.UNKNOWN,
    }
    return mapping.get(text, LiveOrderStatus.REJECTED)


def floor_share_quantity(quantity: Decimal) -> int:
    """Decimal 주문 수량을 정수 주수로 내림 절사한다 (초과 매수 방지)."""
    if quantity < Decimal("0"):
        raise ValueError(f"order quantity must be non-negative: {quantity}")
    return int(quantity.to_integral_value(rounding=ROUND_DOWN))


def compute_limit_price(  # noqa: PLR0913
    reference_price: Decimal,
    side: Side,
    *,
    slippage_cap_pct: Decimal = Decimal("0.005"),
    tick_rounder: TickRounder | None = None,
    min_price: int | None = None,
    max_price: int | None = None,
) -> int:
    """기준가와 슬리피지 캡으로 지정가를 산출하고 선택적 호가 라운딩·상하한가를 적용한다."""
    if reference_price <= Decimal("0"):
        raise ValueError(f"reference_price must be positive: {reference_price}")
    if slippage_cap_pct < Decimal("0"):
        raise ValueError(f"slippage_cap_pct must be non-negative: {slippage_cap_pct}")

    if side == Side.BUY:
        raw_cap = reference_price * (Decimal("1") + slippage_cap_pct)
        int_price = int(raw_cap.to_integral_value(rounding=ROUND_FLOOR))
    else:
        raw_cap = reference_price * (Decimal("1") - slippage_cap_pct)
        int_price = int(raw_cap.to_integral_value(rounding=ROUND_CEILING))

    if int_price <= 0:
        raise ValueError(f"computed limit price is non-positive: {int_price}")
    result = int_price
    if tick_rounder is not None:
        rounded = int(tick_rounder(int_price, side))
        if rounded <= 0:
            raise ValueError(f"tick_rounder returned non-positive price: {rounded}")
        result = rounded
    if min_price is not None and min_price > 0:
        result = max(min_price, result)
    if max_price is not None and max_price > 0:
        result = min(max_price, result)
    return result


def build_fill(  # noqa: PLR0913
    *,
    fill_id: str,
    order_id: str,
    symbol: str,
    side: Side,
    filled_qty: int,
    fill_price: Decimal,
    timestamp: datetime,
    fee: Decimal = Decimal("0"),
    tax: Decimal = Decimal("0"),
    slippage: Decimal = Decimal("0"),
) -> Fill | None:
    """체결 수량이 양수일 때만 trading_engine 표준 `Fill`을 생성한다."""
    if filled_qty <= 0:
        return None
    qty = Decimal(filled_qty)
    return Fill(
        fill_id=fill_id,
        order_id=order_id,
        symbol=symbol,
        side=side,
        quantity=qty,
        price=fill_price,
        gross_value=fill_price * qty,
        fee=fee,
        tax=tax,
        slippage=slippage,
        timestamp=timestamp,
    )


class LiveExecutionBridge:
    """`OrderIntent`를 지정가 브로커 주문으로 변환·전송·역매핑하는 브리지."""

    def __init__(  # noqa: PLR0913
        self,
        broker: LiveBrokerProtocol,
        *,
        slippage_cap_pct: Decimal = Decimal("0.005"),
        tick_rounder: TickRounder | None = None,
        etf_symbols: AbstractSet[str] | Sequence[str] = frozenset(),
        etf_tick_rounder: TickRounder | None = None,
        commission_rate: Decimal = Decimal("0"),
        sell_tax_rate: Decimal = Decimal("0"),
    ) -> None:
        if slippage_cap_pct < Decimal("0"):
            raise ValueError(f"slippage_cap_pct must be non-negative: {slippage_cap_pct}")
        self._broker = broker
        self._slippage_cap_pct = slippage_cap_pct
        self._tick_rounder = tick_rounder
        self._etf_symbols: frozenset[str] = frozenset(etf_symbols)
        self._etf_tick_rounder = etf_tick_rounder
        self._commission_rate = commission_rate
        self._sell_tax_rate = sell_tax_rate

    def _estimate_costs(self, side: Side, qty: int, price: Decimal) -> tuple[Decimal, Decimal]:
        gross = price * Decimal(qty)
        fee = (gross * self._commission_rate).quantize(Decimal("1"), rounding=ROUND_DOWN)
        tax = (
            (gross * self._sell_tax_rate).quantize(Decimal("1"), rounding=ROUND_DOWN)
            if side == Side.SELL
            else Decimal("0")
        )
        return fee, tax

    def is_etf_symbol(self, symbol: str) -> bool:
        """종목이 ETF 5원 호가 적용 대상인지 반환한다."""
        return symbol in self._etf_symbols

    def compute_limit_price_for_symbol(
        self,
        symbol: str,
        reference_price: Decimal,
        side: Side,
        *,
        min_price: int | None = None,
        max_price: int | None = None,
    ) -> int:
        """종목 유형(ETF 5원 호가 포함)에 맞는 지정가를 산출한다."""
        rounder = (
            self._etf_tick_rounder
            if (symbol in self._etf_symbols and self._etf_tick_rounder is not None)
            else self._tick_rounder
        )
        return compute_limit_price(
            reference_price,
            side,
            slippage_cap_pct=self._slippage_cap_pct,
            tick_rounder=rounder,
            min_price=min_price,
            max_price=max_price,
        )

    @classmethod
    def from_definition(
        cls,
        broker: LiveBrokerProtocol,
        definition: StrategyDefinition,
    ) -> LiveExecutionBridge:
        """StrategyDefinition.execution 설정으로 브리지를 생성한다."""
        e = definition.execution
        etf_rounder = (
            (lambda price, side: krx_tick_rounder(price, side, is_etf=True))
            if e.round_to_krx_tick
            else None
        )
        return cls(
            broker,
            slippage_cap_pct=Decimal(str(e.slippage_cap_pct)),
            tick_rounder=krx_tick_rounder if e.round_to_krx_tick else None,
            etf_symbols=e.etf_symbols,
            etf_tick_rounder=etf_rounder,
        )

    async def submit_intent(
        self,
        intent: OrderIntent,
        reference_price: Decimal,
        *,
        timestamp: datetime | None = None,
        min_price: int | None = None,
        max_price: int | None = None,
    ) -> LiveOrderOutcome:
        """단일 `OrderIntent`를 정수 주수·지정가로 변환해 브로커로 전송한다."""
        if reference_price <= Decimal("0"):
            raise ValueError(f"reference_price must be positive: {reference_price}")
        ts = timestamp if timestamp is not None else datetime.now(UTC)
        int_qty = floor_share_quantity(intent.quantity)
        residual_qty = intent.quantity - Decimal(int_qty)
        residual_value = residual_qty * reference_price

        if int_qty == 0:
            return LiveOrderOutcome(
                intent_order_id=intent.order_id,
                broker_order_id="",
                symbol=intent.symbol,
                side=intent.side,
                requested_qty=intent.quantity,
                submitted_qty=0,
                limit_price=None,
                residual_value=residual_value,
                status=LiveOrderStatus.SKIPPED_ZERO_QTY,
                message="floored integer quantity is 0",
            )

        limit_price = self.compute_limit_price_for_symbol(
            intent.symbol,
            reference_price,
            intent.side,
            min_price=min_price,
            max_price=max_price,
        )

        if intent.side == Side.BUY:
            result = await self._broker.place_buy_order(intent.symbol, int_qty, limit_price)
        else:
            result = await self._broker.place_sell_order(intent.symbol, int_qty, limit_price)

        status = _normalize_status(result.status)
        fill: Fill | None = None
        if status == LiveOrderStatus.FILLED:
            fill_px = Decimal(result.price if result.price is not None else limit_price)
            fee, tax = self._estimate_costs(intent.side, result.quantity, fill_px)
            fill = build_fill(
                fill_id=f"{result.order_id}-fill",
                order_id=intent.order_id,
                symbol=intent.symbol,
                side=intent.side,
                filled_qty=result.quantity,
                fill_price=fill_px,
                timestamp=ts,
                fee=fee,
                tax=tax,
            )
        elif status == LiveOrderStatus.PARTIAL:
            immediate_filled = int(getattr(result, "filled_quantity", 0) or 0)
            fill_px = Decimal(result.price if result.price is not None else limit_price)
            fee, tax = self._estimate_costs(intent.side, immediate_filled, fill_px)
            fill = build_fill(
                fill_id=f"{result.order_id}-{immediate_filled}",
                order_id=intent.order_id,
                symbol=intent.symbol,
                side=intent.side,
                filled_qty=immediate_filled,
                fill_price=fill_px,
                timestamp=ts,
                fee=fee,
                tax=tax,
            )

        return LiveOrderOutcome(
            intent_order_id=intent.order_id,
            broker_order_id=result.order_id,
            symbol=intent.symbol,
            side=intent.side,
            requested_qty=intent.quantity,
            submitted_qty=int_qty,
            limit_price=limit_price,
            residual_value=residual_value,
            status=status,
            message=result.message,
            fill=fill,
        )

    async def sync_order_fill(
        self,
        *,
        intent_order_id: str,
        broker_order_id: str,
        side: Side,
        fallback_price: Decimal,
        timestamp: datetime | None = None,
    ) -> tuple[LiveOrderStatus, Fill | None]:
        """당일 체결 조회 결과에서 부분/전량 체결을 `Fill`로 역매핑한다."""
        ts = timestamp if timestamp is not None else datetime.now(UTC)
        orders = await self._broker.get_today_orders()
        for order in orders:
            if order.order_id != broker_order_id:
                continue
            status = _normalize_status(order.status)
            avg_px = getattr(order, "avg_fill_price", None)
            if isinstance(avg_px, (int, float)) and avg_px > 0:
                price = Decimal(int(avg_px))
            else:
                price = Decimal(order.price) if order.price is not None else fallback_price
            fee, tax = self._estimate_costs(side, order.filled_quantity, price)
            fill = build_fill(
                fill_id=f"{broker_order_id}-{order.filled_quantity}",
                order_id=intent_order_id,
                symbol=order.code,
                side=side,
                filled_qty=order.filled_quantity,
                fill_price=price,
                timestamp=ts,
                fee=fee,
                tax=tax,
            )
            return status, fill
        return LiveOrderStatus.NOT_FOUND, None
