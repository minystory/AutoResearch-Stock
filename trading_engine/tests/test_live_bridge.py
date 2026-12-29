"""Phase 3 LiveExecutionBridge 단위 테스트 (덕 타이핑 Protocol, 지정가/정수 절사, 역매핑)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum

import pytest

from trading_engine.common import Side
from trading_engine.execution.execution_models import OrderIntent
from trading_engine.execution.live_bridge import (
    LiveExecutionBridge,
    LiveOrderStatus,
    compute_limit_price,
    floor_share_quantity,
    krx_tick_rounder,
)
from trading_engine.strategy_def.loader import strategy_definition_from_dict


class _FakeStatus(Enum):
    PENDING = "PENDING"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


@dataclass(frozen=True)
class _FakeResult:
    order_id: str
    code: str
    quantity: int
    price: int | None
    status: _FakeStatus
    message: str = ""
    filled_quantity: int = 0


@dataclass(frozen=True)
class _FakeOrder:
    order_id: str
    code: str
    quantity: int
    filled_quantity: int
    price: int | None
    status: _FakeStatus


class _FakeLiveBroker:
    def __init__(
        self,
        *,
        result_status: _FakeStatus = _FakeStatus.PENDING,
        orders: list[_FakeOrder] | None = None,
        result_filled_qty: int = 0,
    ) -> None:
        self._result_status = result_status
        self._orders = orders or []
        self._result_filled_qty = result_filled_qty
        self.calls: list[tuple[str, str, int, int | None]] = []

    async def place_buy_order(
        self, code: str, qty: int, price: int | None = None
    ) -> _FakeResult:
        self.calls.append(("BUY", code, qty, price))
        return _FakeResult(
            "brk-1", code, qty, price, self._result_status, "ok", self._result_filled_qty
        )

    async def place_sell_order(
        self, code: str, qty: int, price: int | None = None
    ) -> _FakeResult:
        self.calls.append(("SELL", code, qty, price))
        return _FakeResult(
            "brk-2", code, qty, price, self._result_status, "ok", self._result_filled_qty
        )

    async def cancel_order(self, _order_id: str) -> bool:
        return True

    async def get_order_status(self, _order_id: str) -> _FakeStatus:
        return self._result_status

    async def get_today_orders(self) -> list[_FakeOrder]:
        return list(self._orders)


def _dummy_tick_rounder(price: int, side: Side) -> int:
    step = 100
    if side == Side.BUY:
        return (price // step) * step
    return ((price + step - 1) // step) * step


def test_floor_share_quantity_and_limit_price() -> None:
    assert floor_share_quantity(Decimal("12.99")) == 12
    assert floor_share_quantity(Decimal("0.9")) == 0
    with pytest.raises(ValueError, match="non-negative"):
        floor_share_quantity(Decimal("-1"))

    # BUY: 70,000 * 1.005 = 70,350 → 100원 호가 내림 = 70,300
    assert (
        compute_limit_price(
            Decimal("70000"),
            Side.BUY,
            slippage_cap_pct=Decimal("0.005"),
            tick_rounder=_dummy_tick_rounder,
        )
        == 70_300
    )
    # SELL: 70,000 * 0.995 = 69,650 → 100원 호가 올림 = 69,700
    assert (
        compute_limit_price(
            Decimal("70000"),
            Side.SELL,
            slippage_cap_pct=Decimal("0.005"),
            tick_rounder=_dummy_tick_rounder,
        )
        == 69_700
    )
    with pytest.raises(ValueError, match="positive"):
        compute_limit_price(Decimal("0"), Side.BUY)


@pytest.mark.asyncio
async def test_bridge_submit_intent_rounding_residual_and_zero_qty() -> None:
    broker = _FakeLiveBroker(result_status=_FakeStatus.FILLED)
    bridge = LiveExecutionBridge(
        broker,
        slippage_cap_pct=Decimal("0.005"),
        tick_rounder=_dummy_tick_rounder,
    )
    ts = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)

    # 12.4주 → 12주 제출, 잔여 0.4주 * 70,000 = 28,000원
    intent = OrderIntent(order_id="int-1", symbol="005930", side=Side.BUY, quantity=Decimal("12.4"))
    outcome = await bridge.submit_intent(intent, Decimal("70000"), timestamp=ts)
    assert outcome.status == LiveOrderStatus.FILLED
    assert outcome.submitted_qty == 12
    assert outcome.limit_price == 70_300
    assert outcome.residual_value == Decimal("28000.0")
    assert outcome.fill is not None
    assert outcome.fill.quantity == Decimal("12")
    assert outcome.fill.price == Decimal("70300")
    assert outcome.fill.gross_value == Decimal("843600")
    assert broker.calls == [("BUY", "005930", 12, 70_300)]

    # 0.7주 → 0주 절사로 브로커 호출 스킵
    zero_intent = OrderIntent(
        order_id="int-0", symbol="005930", side=Side.BUY, quantity=Decimal("0.7")
    )
    zero_outcome = await bridge.submit_intent(zero_intent, Decimal("70000"), timestamp=ts)
    assert zero_outcome.status == LiveOrderStatus.SKIPPED_ZERO_QTY
    assert zero_outcome.fill is None
    assert len(broker.calls) == 1

    # 비양수 기준가는 int_qty == 0 이어도 ValueError로 거부
    with pytest.raises(ValueError, match="positive"):
        await bridge.submit_intent(zero_intent, Decimal("0"), timestamp=ts)

    # 즉시 PARTIAL 응답에 filled_quantity가 있으면 Fill 생성
    partial_broker = _FakeLiveBroker(result_status=_FakeStatus.PARTIAL, result_filled_qty=3)
    partial_bridge = LiveExecutionBridge(partial_broker)
    partial_outcome = await partial_bridge.submit_intent(
        OrderIntent(order_id="int-p0", symbol="005930", side=Side.BUY, quantity=Decimal("5")),
        Decimal("70000"),
        timestamp=ts,
    )
    assert partial_outcome.status == LiveOrderStatus.PARTIAL
    assert partial_outcome.fill is not None
    assert partial_outcome.fill.quantity == Decimal("3")


@pytest.mark.asyncio
async def test_bridge_sync_partial_cancelled_and_rejected() -> None:
    ts = datetime(2026, 12, 21, 9, 5, tzinfo=UTC)
    broker = _FakeLiveBroker(
        orders=[
            _FakeOrder("brk-p", "000660", 10, 4, 180_000, _FakeStatus.PARTIAL),
            _FakeOrder("brk-c", "005380", 5, 0, 200_000, _FakeStatus.CANCELLED),
        ]
    )
    bridge = LiveExecutionBridge(broker)

    partial_status, partial_fill = await bridge.sync_order_fill(
        intent_order_id="int-p",
        broker_order_id="brk-p",
        side=Side.BUY,
        fallback_price=Decimal("180000"),
        timestamp=ts,
    )
    assert partial_status == LiveOrderStatus.PARTIAL
    assert partial_fill is not None
    assert partial_fill.quantity == Decimal("4")
    assert partial_fill.gross_value == Decimal("720000")

    cancel_status, cancel_fill = await bridge.sync_order_fill(
        intent_order_id="int-c",
        broker_order_id="brk-c",
        side=Side.SELL,
        fallback_price=Decimal("200000"),
        timestamp=ts,
    )
    assert cancel_status == LiveOrderStatus.CANCELLED
    assert cancel_fill is None

    missing_status, missing_fill = await bridge.sync_order_fill(
        intent_order_id="int-m",
        broker_order_id="brk-missing",
        side=Side.BUY,
        fallback_price=Decimal("10000"),
        timestamp=ts,
    )
    assert missing_status == LiveOrderStatus.NOT_FOUND
    assert missing_fill is None


@pytest.mark.asyncio
async def test_krx_tick_rounder_and_from_definition_factory() -> None:
    """현행 KRX(2023+) 호가 라운더와 LiveExecutionBridge.from_definition 팩토리를 검증한다."""
    # 5,000~20,000 구간은 10원 호가 (BUY 내림, SELL 올림)
    assert krx_tick_rounder(15_035, Side.BUY) == 15_030
    assert krx_tick_rounder(15_035, Side.SELL) == 15_040
    # 50,000~200,000 구간은 100원 호가
    assert krx_tick_rounder(70_350, Side.BUY) == 70_300
    assert krx_tick_rounder(69_650, Side.SELL) == 69_700

    defn = strategy_definition_from_dict(
        {
            "strategy_id": "exec_def_bridge",
            "execution": {
                "block_limit_down_sell": True,
                "block_zero_volume": True,
                "round_to_krx_tick": True,
                "slippage_cap_pct": 0.005,
                "etf_symbols": ["102110"],
            },
        }
    )
    broker = _FakeLiveBroker(result_status=_FakeStatus.FILLED)
    bridge = LiveExecutionBridge.from_definition(broker, defn)
    out = await bridge.submit_intent(
        OrderIntent(order_id="fd-1", symbol="005930", side=Side.BUY, quantity=Decimal("10")),
        Decimal("15000"),
        timestamp=datetime(2026, 12, 21, 9, 0, tzinfo=UTC),
    )
    # 15,000 * 1.005 = 15,075 -> 10원 호가 내림 = 15,070
    assert out.limit_price == 15_070


@pytest.mark.asyncio
async def test_from_definition_applies_etf_5krw_tick_rounding_only_for_etf_symbols() -> None:
    """etf_symbols 종목만 2,000원 이상 5원 호가를 쓰고 일반주식은 주식 호가를 쓴다."""
    defn = strategy_definition_from_dict(
        {
            "strategy_id": "exec_def_etf_bridge",
            "execution": {
                "round_to_krx_tick": True,
                "slippage_cap_pct": 0.005,
                "etf_symbols": ["102110"],
            },
        }
    )
    broker = _FakeLiveBroker(result_status=_FakeStatus.FILLED)
    bridge = LiveExecutionBridge.from_definition(broker, defn)
    assert bridge.is_etf_symbol("102110") is True
    assert bridge.is_etf_symbol("005930") is False

    ts = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
    # 35,000 * 1.005 = 35,175 -> ETF 5원 호가 유지(35,175), 주식 50원 호가 내림(35,150)
    etf_out = await bridge.submit_intent(
        OrderIntent(order_id="etf-1", symbol="102110", side=Side.BUY, quantity=Decimal("10")),
        Decimal("35000"),
        timestamp=ts,
    )
    stock_out = await bridge.submit_intent(
        OrderIntent(order_id="stk-1", symbol="005930", side=Side.BUY, quantity=Decimal("10")),
        Decimal("35000"),
        timestamp=ts,
    )
    assert etf_out.limit_price == 35_175
    assert stock_out.limit_price == 35_150
