"""오프라인 단위 테스트: scripts/verify_vts_integration.py 가드 및 흐름 검증."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from scripts.verify_vts_integration import (
    _ensure_paper_env,
    main,
    run_stage1_read_only,
    run_stage2_round_trip,
)
from src.broker.base import Balance, Order, OrderResult, OrderSide, OrderStatusKind, Position


class _FakeVtsBroker:
    def __init__(self, *, is_paper: bool = True) -> None:
        self._is_paper = is_paper
        self._orders: list[Order] = []
        self.canceled: list[str] = []

    @property
    def is_paper(self) -> bool:
        return self._is_paper

    async def get_balance(self) -> Balance:
        return Balance(total_krw=10_000_000, available_krw=9_500_000, total_value_krw=10_000_000)

    async def get_positions(self) -> list[Position]:
        return []

    async def get_orderable_cash(self, _code: str, _price: int) -> int:
        return 9_500_000

    async def get_today_orders(self) -> list[Order]:
        return list(self._orders)

    async def place_buy_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        oid = "vts-001"
        self._orders.append(
            Order(
                order_id=oid,
                code=code,
                side=OrderSide.BUY,
                quantity=qty,
                price=price,
                filled_quantity=0,
                status=OrderStatusKind.PENDING,
                created_at=datetime.now(UTC),
            )
        )
        return OrderResult(oid, code, OrderSide.BUY, qty, price, OrderStatusKind.PENDING, "ok")

    async def place_sell_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        return OrderResult("vts-s", code, OrderSide.SELL, qty, price, OrderStatusKind.PENDING, "ok")

    async def cancel_order(self, order_id: str) -> bool:
        for i, order in enumerate(self._orders):
            if order.order_id == order_id:
                self._orders[i] = Order(
                    order_id=order.order_id,
                    code=order.code,
                    side=order.side,
                    quantity=order.quantity,
                    price=order.price,
                    filled_quantity=order.filled_quantity,
                    status=OrderStatusKind.CANCELLED,
                    created_at=order.created_at,
                )
                self.canceled.append(order_id)
                return True
        return False

    async def get_order_status(self, order_id: str) -> OrderStatusKind:
        for order in self._orders:
            if order.order_id == order_id:
                return order.status
        return OrderStatusKind.REJECTED

    async def close(self) -> None:
        return


def test_blocks_non_paper_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KIS_ACCOUNT_TYPE", "real")
    with pytest.raises(RuntimeError, match="paper"):
        _ensure_paper_env()


def test_round_trip_requires_confirm_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KIS_ACCOUNT_TYPE", "paper")
    assert main(["--stage", "round-trip"]) == 2  # noqa: PLR2004


@pytest.mark.asyncio
async def test_stage1_and_stage2_offline_flow(tmp_path: Path) -> None:
    store_path = tmp_path / "vts.sqlite"
    broker = _FakeVtsBroker(is_paper=True)

    s1 = await run_stage1_read_only(
        broker,
        symbol="005930",
        probe_price=50_000,
        store_path=store_path,
    )
    assert s1["is_paper"] is True
    assert s1["reconcile_allow_new_buy"] is True
    assert s1["position_count"] == 0

    s2 = await run_stage2_round_trip(
        broker,
        symbol="005930",
        limit_price=50_050,
        store_path=store_path,
    )
    assert s2["submit_status"] == "PENDING"
    assert s2["limit_price"] == 50_000  # noqa: PLR2004
    assert s2["cancel_ok"] is True
    assert s2["final_status"] == "CANCELLED"
    assert s2["local_open_order_count"] == 0
    assert broker.canceled == ["vts-001"]

    with pytest.raises(RuntimeError, match="is_paper"):
        await run_stage1_read_only(
            _FakeVtsBroker(is_paper=False),
            symbol="005930",
            probe_price=50_000,
            store_path=store_path,
        )
