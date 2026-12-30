"""실전 미체결 손절 주문 정정/재호가 루프 단위 테스트."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from src.broker.base import Balance, Order, OrderResult, OrderSide, OrderStatusKind, Position
from src.executor.scheduler import ExecutionScheduler, Signal
from src.executor.stop_retry import cancel_and_reprice_sell
from src.portfolio.manager import PortfolioManager


class _RetryBroker:
    def __init__(self, initial_orders: list[Order], *, cancel_ok: bool = True) -> None:
        self._orders = {o.order_id: o for o in initial_orders}
        self._cancel_ok = cancel_ok
        self.canceled: list[str] = []
        self.placed: list[tuple[str, int, int | None]] = []
        self._seq = 0
        self.fill_next_sell = False

    @property
    def is_paper(self) -> bool:
        return True

    async def get_balance(self) -> Balance:
        return Balance(10_000_000, 10_000_000, 10_000_000)

    async def get_positions(self) -> list[Position]:
        return []

    async def place_buy_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        return OrderResult("b-1", code, OrderSide.BUY, qty, price, OrderStatusKind.PENDING)

    async def place_sell_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        self._seq += 1
        oid = f"reprice-{self._seq}"
        status = OrderStatusKind.FILLED if self.fill_next_sell else OrderStatusKind.PENDING
        filled = qty if self.fill_next_sell else 0
        self.placed.append((code, qty, price))
        self._orders[oid] = Order(
            oid, code, OrderSide.SELL, qty, price, filled, status, datetime.now(UTC)
        )
        return OrderResult(oid, code, OrderSide.SELL, qty, price, status, "ok")

    async def cancel_order(self, order_id: str) -> bool:
        if not self._cancel_ok:
            return False
        self.canceled.append(order_id)
        old = self._orders[order_id]
        self._orders[order_id] = Order(
            old.order_id,
            old.code,
            old.side,
            old.quantity,
            old.price,
            old.filled_quantity,
            OrderStatusKind.CANCELLED,
            old.created_at,
        )
        return True

    async def get_order_status(self, order_id: str) -> OrderStatusKind:
        return self._orders[order_id].status

    async def get_today_orders(self) -> list[Order]:
        return list(self._orders.values())


@pytest.mark.asyncio
async def test_stop_retry_partial_cancel_and_reprice_to_fill() -> None:
    now = datetime.now(UTC)
    broker = _RetryBroker(
        [Order("s-0", "005930", OrderSide.SELL, 10, 70_000, 4, OrderStatusKind.PARTIAL, now)]
    )
    broker.fill_next_sell = True

    res = await cancel_and_reprice_sell(
        broker,
        order_id="s-0",
        code="005930",
        original_qty=10,
        reference_price=70_000,
        step_discount_pct=0.005,
        max_reprices=3,
    )
    assert res.filled is True
    assert res.remaining_qty == 0
    assert broker.canceled == ["s-0"]
    # 부분체결 4주 제외 잔량 6주만 70,000 * 0.995 = 69,650 → 호가 내림 69,600원으로 재제출
    assert broker.placed == [("005930", 6, 69_600)]


@pytest.mark.asyncio
async def test_stop_retry_cancel_failure_and_exhaustion() -> None:
    now = datetime.now(UTC)
    fail_broker = _RetryBroker(
        [Order("s-1", "005930", OrderSide.SELL, 5, 70_000, 0, OrderStatusKind.PENDING, now)],
        cancel_ok=False,
    )
    res_fail = await cancel_and_reprice_sell(
        fail_broker, order_id="s-1", code="005930", original_qty=5, reference_price=70_000
    )
    assert res_fail.filled is False
    assert res_fail.reason == "cancel_failed"
    assert fail_broker.placed == []

    exhaust_broker = _RetryBroker(
        [Order("s-2", "005930", OrderSide.SELL, 5, 70_000, 0, OrderStatusKind.PENDING, now)]
    )
    res_ex = await cancel_and_reprice_sell(
        exhaust_broker,
        order_id="s-2",
        code="005930",
        original_qty=5,
        reference_price=70_000,
        max_reprices=2,
    )
    assert res_ex.filled is False
    assert res_ex.reason == "max_reprices_exhausted"
    assert len(exhaust_broker.placed) == 2  # noqa: PLR2004
    # 재호가 가격이 단계적으로 하락해야 함
    prices = [p[2] for p in exhaust_broker.placed if p[2] is not None]
    assert prices[0] < 70_000 and prices[1] < prices[0]  # noqa: PLR2004


@pytest.mark.asyncio
async def test_scheduler_execute_queued_triggers_stop_reprice() -> None:
    class _HoldingRetryBroker(_RetryBroker):
        async def get_positions(self) -> list[Position]:
            return [Position("005930", "Samsung", 5, 72_000, 70_000)]

        async def place_sell_order(
            self, code: str, qty: int, price: int | None = None
        ) -> OrderResult:
            # 최초 매도는 PENDING, 재호가 매도는 FILLED
            is_first = self._seq == 0
            self._seq += 1
            oid = "sell-0" if is_first else f"reprice-{self._seq}"
            status = OrderStatusKind.PENDING if is_first else OrderStatusKind.FILLED
            filled = 0 if is_first else qty
            self.placed.append((code, qty, price))
            self._orders[oid] = Order(
                oid, code, OrderSide.SELL, qty, price, filled, status, datetime.now(UTC)
            )
            return OrderResult(oid, code, OrderSide.SELL, qty, price, status, "ok")

    broker = _HoldingRetryBroker([])
    pm = PortfolioManager(broker)
    sched = ExecutionScheduler(pm, broker)
    sched.queue.add(Signal("005930", OrderSide.SELL, 70_000))

    results = await sched.execute_queued(
        enable_stop_reprice=True,
        stop_reprice_step_pct=0.005,
        stop_reprice_max_attempts=2,
    )
    assert len(results) == 1
    assert results[0].status == OrderStatusKind.FILLED
    assert results[0].order_id == "reprice-2"
    assert broker.canceled == ["sell-0"]
    assert broker.placed == [("005930", 5, 70_000), ("005930", 5, 69_600)]


@pytest.mark.asyncio
async def test_stop_retry_clamps_to_lower_limit_and_tracks_intermediate_ids() -> None:
    """하한가 미만 재호가를 차단하고 다단계 취소·중간 주문 ID를 모두 반환한다."""
    now = datetime.now(UTC)

    class _MultiStepBroker(_RetryBroker):
        async def place_sell_order(
            self, code: str, qty: int, price: int | None = None
        ) -> OrderResult:
            self._seq += 1
            oid = f"reprice-{self._seq}"
            self.placed.append((code, qty, price))
            if self._seq == 1:
                # 1차 재호가(O1): 부분체결 3주 후 대기
                self._orders[oid] = Order(
                    oid, code, OrderSide.SELL, qty, price, 3, OrderStatusKind.PARTIAL, now
                )
                return OrderResult(oid, code, OrderSide.SELL, qty, price, OrderStatusKind.PARTIAL)
            # 2차 재호가(O2): 거절
            return OrderResult(oid, code, OrderSide.SELL, qty, price, OrderStatusKind.REJECTED)

    broker = _MultiStepBroker(
        [Order("s-0", "005930", OrderSide.SELL, 10, 7_080, 0, OrderStatusKind.PENDING, now)]
    )
    res = await cancel_and_reprice_sell(
        broker,
        order_id="s-0",
        code="005930",
        original_qty=10,
        reference_price=7_080,
        step_discount_pct=0.005,
        max_reprices=3,
        lower_limit=7_000,
    )
    assert res.filled is False
    assert res.reason == "reprice_rejected"
    assert all(px is not None and px >= 7_000 for _, _, px in broker.placed)  # noqa: PLR2004
    assert res.cancelled_order_ids == ("s-0", "reprice-1")
    assert res.order_ids == ("s-0", "reprice-1")


@pytest.mark.asyncio
async def test_stop_retry_does_not_cancel_when_already_at_lower_limit() -> None:
    """이미 하한가에 대기 중인 손절 매도는 취소·재배치하지 않고 호가 순번을 보존한다."""
    now = datetime.now(UTC)
    broker = _RetryBroker(
        [Order("s-ld", "005930", OrderSide.SELL, 10, 7_000, 0, OrderStatusKind.PENDING, now)]
    )
    res = await cancel_and_reprice_sell(
        broker,
        order_id="s-ld",
        code="005930",
        original_qty=10,
        reference_price=7_000,
        step_discount_pct=0.005,
        max_reprices=3,
        lower_limit=7_000,
    )
    assert res.filled is False
    assert res.reason == "at_lower_limit"
    assert res.cancelled_order_ids == ()
    assert broker.canceled == []
    assert broker.placed == []
