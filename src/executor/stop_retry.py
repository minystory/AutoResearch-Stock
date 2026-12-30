"""AutoResearchStock — 실전 미체결 손절 주문 정정/재호가 루프.

지정가 전용 브로커(`KISBroker`)에서 손절 매도 주문이 급락장으로 미체결 방치되는
위험을 줄이기 위해, 기존 주문을 취소한 뒤 미체결 잔량만 단계적으로 낮은 지정가
(`round_krx_tick` 적용)로 재제출한다.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from src.broker.base import BrokerAdapter, OrderSide, OrderStatusKind
from src.broker.krx_tick import round_krx_tick

logger = logging.getLogger("autoresearchstock.executor.stop_retry")


@dataclass(frozen=True)
class StopRetryResult:
    """손절 미체결 정정/재호가 실행 결과."""

    filled: bool
    final_order_id: str
    attempts: int
    remaining_qty: int
    last_price: int
    reason: str
    order_ids: tuple[str, ...] = ()
    cancelled_order_ids: tuple[str, ...] = ()


def _inspect_order_state(
    orders: list[object],
    order_id: str,
    remaining_qty: int,
) -> tuple[bool, int, str | None]:
    """당일 주문 목록에서 대상 주문의 종결 여부·잔량·사유를 판별한다."""
    from src.broker.base import Order  # noqa: PLC0415

    cur = next((o for o in orders if isinstance(o, Order) and o.order_id == order_id), None)
    if cur is None:
        return False, remaining_qty, None
    if cur.status == OrderStatusKind.FILLED:
        return True, 0, "filled"
    next_rem = max(0, cur.quantity - cur.filled_quantity)
    if next_rem == 0:
        return True, 0, "filled_by_qty"
    if cur.status in (OrderStatusKind.CANCELLED, OrderStatusKind.REJECTED):
        return False, next_rem, f"terminal_{cur.status.value.lower()}"
    return False, next_rem, None


def _next_reprice_tick(
    cur_price: int,
    *,
    step_discount_pct: float,
    is_etf: bool,
    lower_limit: int | None,
) -> int:
    """하락 할인·호가단위 정렬·하한가 클램프를 적용한 다음 재호가를 계산한다."""
    next_raw = max(1, int(cur_price * (1.0 - step_discount_pct)))
    tick_price = round_krx_tick(next_raw, OrderSide.BUY, is_etf=is_etf)
    if tick_price >= cur_price:
        tick_price = max(1, round_krx_tick(cur_price - 1, OrderSide.BUY, is_etf=is_etf))
    if lower_limit is not None and lower_limit > 0:
        tick_price = max(lower_limit, tick_price)
    return tick_price


async def cancel_and_reprice_sell(  # noqa: PLR0913
    broker: BrokerAdapter,
    *,
    order_id: str,
    code: str,
    original_qty: int,
    reference_price: int,
    is_etf: bool = False,
    step_discount_pct: float = 0.005,
    max_reprices: int = 3,
    lower_limit: int | None = None,
    wait_fn: Callable[[], Awaitable[None]] | None = None,
) -> StopRetryResult:
    """미체결 손절 매도 주문을 취소 후 단계적 할인 지정가(하한가 클램프)로 재호가한다."""
    if original_qty <= 0 or reference_price <= 0:
        raise ValueError("original_qty and reference_price must be positive")
    if not (0.0 <= step_discount_pct < 0.1):  # noqa: PLR2004
        raise ValueError(f"step_discount_pct out of range: {step_discount_pct}")
    if max_reprices < 0:
        raise ValueError(f"max_reprices must be non-negative: {max_reprices}")

    cur_order_id = order_id
    cur_price = reference_price
    remaining_qty = original_qty
    seen_ids: list[str] = [cur_order_id]
    cancelled_ids: list[str] = []

    for attempt in range(max_reprices + 1):
        if wait_fn is not None:
            await wait_fn()

        orders = await broker.get_today_orders()
        filled, remaining_qty, terminal_reason = _inspect_order_state(
            list(orders), cur_order_id, remaining_qty
        )
        if filled or terminal_reason is not None:
            return StopRetryResult(
                filled=filled,
                final_order_id=cur_order_id,
                attempts=attempt,
                remaining_qty=remaining_qty,
                last_price=cur_price,
                reason=terminal_reason or "filled",
                order_ids=tuple(seen_ids),
                cancelled_order_ids=tuple(cancelled_ids),
            )
        if attempt >= max_reprices or (
            lower_limit is not None and lower_limit > 0 and cur_price <= lower_limit
        ):
            stop_reason = (
                "at_lower_limit"
                if (lower_limit is not None and lower_limit > 0 and cur_price <= lower_limit)
                else "max_reprices_exhausted"
            )
            return StopRetryResult(
                filled=False,
                final_order_id=cur_order_id,
                attempts=attempt,
                remaining_qty=remaining_qty,
                last_price=cur_price,
                reason=stop_reason,
                order_ids=tuple(seen_ids),
                cancelled_order_ids=tuple(cancelled_ids),
            )

        if not await broker.cancel_order(cur_order_id):
            logger.warning("Stop cancel failed for %s (%s); stopping reprice", code, cur_order_id)
            return StopRetryResult(
                filled=False,
                final_order_id=cur_order_id,
                attempts=attempt,
                remaining_qty=remaining_qty,
                last_price=cur_price,
                reason="cancel_failed",
                order_ids=tuple(seen_ids),
                cancelled_order_ids=tuple(cancelled_ids),
            )
        cancelled_ids.append(cur_order_id)

        cur_price = _next_reprice_tick(
            cur_price,
            step_discount_pct=step_discount_pct,
            is_etf=is_etf,
            lower_limit=lower_limit,
        )

        result = await broker.place_sell_order(code, remaining_qty, cur_price)
        if result.status in (OrderStatusKind.REJECTED, OrderStatusKind.CANCELLED) or not (
            result.order_id
        ):
            logger.warning(
                "Stop reprice order rejected for %s @ %d: %s", code, cur_price, result.message
            )
            return StopRetryResult(
                filled=False,
                final_order_id=cur_order_id,
                attempts=attempt + 1,
                remaining_qty=remaining_qty,
                last_price=cur_price,
                reason="reprice_rejected",
                order_ids=tuple(seen_ids),
                cancelled_order_ids=tuple(cancelled_ids),
            )

        cur_order_id = result.order_id
        if cur_order_id not in seen_ids:
            seen_ids.append(cur_order_id)
        if result.status == OrderStatusKind.FILLED:
            return StopRetryResult(
                filled=True,
                final_order_id=cur_order_id,
                attempts=attempt + 1,
                remaining_qty=0,
                last_price=cur_price,
                reason="filled_after_reprice",
                order_ids=tuple(seen_ids),
                cancelled_order_ids=tuple(cancelled_ids),
            )

    return StopRetryResult(
        filled=False,
        final_order_id=cur_order_id,
        attempts=max_reprices,
        remaining_qty=remaining_qty,
        last_price=cur_price,
        reason="max_reprices_exhausted",
        order_ids=tuple(seen_ids),
        cancelled_order_ids=tuple(cancelled_ids),
    )
