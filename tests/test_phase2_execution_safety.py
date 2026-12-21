"""Phase 2 실행 안전장치 단위 테스트 (OrderStore, Reconciler, KillSwitch, entry_date 연동)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from src.broker.base import Balance, Order, OrderResult, OrderSide, OrderStatusKind, Position
from src.broker.kis.client import KISApiError
from src.executor.circuit_breaker import CircuitBreaker, HaltingReason
from src.executor.kill_switch import KillSwitch
from src.executor.order_store import (
    InvalidOrderTransitionError,
    OrderStore,
    PositionMeta,
    StoredOrderState,
    StoredSignal,
)
from src.executor.reconciler import Reconciler
from src.executor.scheduler import ExecutionScheduler
from src.portfolio.manager import PortfolioManager
from src.rule_engine.exit import Position as RulePosition

_PARTIAL_FILLED_QTY = 4
_EXPECTED_ALERT_COUNT = 2


class _FakeBroker:
    def __init__(
        self,
        *,
        balance: Balance | None = None,
        positions: list[Position] | None = None,
        orders: list[Order] | None = None,
        fail_sync: bool = False,
        fail_cancel_ids: set[str] | None = None,
    ) -> None:
        self._balance = balance or Balance(10_000_000, 10_000_000, 10_000_000)
        self._positions = positions or []
        self._orders = orders or []
        self._fail_sync = fail_sync
        self._fail_cancel_ids = fail_cancel_ids or set()
        self.canceled: list[str] = []

    @property
    def is_paper(self) -> bool:
        return True

    async def get_balance(self) -> Balance:
        if self._fail_sync:
            raise KISApiError("sync boom")
        return self._balance

    async def get_positions(self) -> list[Position]:
        if self._fail_sync:
            raise KISApiError("sync boom")
        return list(self._positions)

    async def place_buy_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        return OrderResult("ord-b", code, OrderSide.BUY, qty, price, OrderStatusKind.PENDING)

    async def place_sell_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        return OrderResult("ord-s", code, OrderSide.SELL, qty, price, OrderStatusKind.PENDING)

    async def cancel_order(self, order_id: str) -> bool:
        if order_id in self._fail_cancel_ids:
            return False
        self.canceled.append(order_id)
        return True

    async def get_order_status(self, order_id: str) -> OrderStatusKind:
        for order in self._orders:
            if order.order_id == order_id:
                return order.status
        return OrderStatusKind.REJECTED

    async def get_today_orders(self) -> list[Order]:
        if self._fail_sync:
            raise KISApiError("sync boom")
        return list(self._orders)


def test_order_store_persistence_and_state_machine(tmp_path: Path) -> None:
    db_path = tmp_path / "orders.sqlite"
    store = OrderStore(db_path)

    # 대기 신호·주문·진입일 저장
    sig = StoredSignal(
        code="005930",
        side=OrderSide.BUY,
        price=70_000,
        sector="IT",
        stop_loss=65_000,
        created_at=date(2026, 12, 20),
    )
    store.upsert_signal(sig)
    store.create_order(
        order_id="ord-1",
        code="005930",
        side=OrderSide.BUY,
        quantity=10,
        price=70_000,
    )
    store.transition_order("ord-1", StoredOrderState.SUBMITTED)
    store.transition_order("ord-1", StoredOrderState.PARTIAL, filled_quantity=4)
    store.set_position_meta(
        PositionMeta(
            code="005930",
            entry_date=date(2026, 12, 10),
            sector="IT",
            avg_price=68_000,
            quantity=4,
        )
    )

    # 재시작 시뮬레이션 (새 인스턴스 로드)
    reloaded = OrderStore(db_path)
    assert reloaded.list_signals() == [sig]
    open_orders = reloaded.list_open_orders()
    assert len(open_orders) == 1
    assert open_orders[0].state == StoredOrderState.PARTIAL
    assert open_orders[0].filled_quantity == _PARTIAL_FILLED_QTY
    meta = reloaded.get_position_meta("005930")
    assert meta is not None and meta.entry_date == date(2026, 12, 10)

    # 허용되지 않은 체결수량 감소 거부
    with pytest.raises(InvalidOrderTransitionError):
        reloaded.transition_order("ord-1", StoredOrderState.PARTIAL, filled_quantity=2)

    # 비양수 수량 생성 거부
    with pytest.raises(ValueError, match="positive"):
        reloaded.create_order(
            order_id="ord-zero", code="005930", side=OrderSide.BUY, quantity=0, price=70_000
        )

    # FILLED 전이 시 부분 체결 수량 불일치 거부
    with pytest.raises(InvalidOrderTransitionError):
        reloaded.transition_order("ord-1", StoredOrderState.FILLED, filled_quantity=8)

    # 종결 상태 전이 후 역전이 및 동일 종결 상태 재전이 거부
    reloaded.transition_order("ord-1", StoredOrderState.FILLED, filled_quantity=10)
    assert reloaded.list_open_orders() == []
    with pytest.raises(InvalidOrderTransitionError):
        reloaded.transition_order("ord-1", StoredOrderState.CANCELLED)
    with pytest.raises(InvalidOrderTransitionError):
        reloaded.transition_order("ord-1", StoredOrderState.FILLED, filled_quantity=10)

    # fail_closed=True 시 init 오류 전파
    with (
        patch.object(OrderStore, "_init_db", side_effect=sqlite3.OperationalError("locked")),
        pytest.raises(sqlite3.OperationalError),
    ):
        OrderStore(tmp_path / "bad.sqlite", fail_closed=True)


@pytest.mark.asyncio
async def test_reconciler_match_mismatch_and_sync_failure(tmp_path: Path) -> None:
    store = OrderStore(tmp_path / "recon.sqlite")
    store.set_position_meta(
        PositionMeta("005930", date(2026, 12, 10), "IT", 70_000, 10)
    )
    store.create_order(
        order_id="ord-1", code="000660", side=OrderSide.BUY, quantity=5, price=180_000
    )
    store.transition_order("ord-1", StoredOrderState.SUBMITTED)

    now = datetime.now(UTC)
    alerts: list[str] = []

    def _notify(msg: str) -> bool:
        alerts.append(msg)
        return True

    # 정상 일치
    ok_broker = _FakeBroker(
        balance=Balance(total_krw=5_000_000, available_krw=4_000_000, total_value_krw=5_700_000),
        positions=[Position("005930", "Samsung", 10, 70_000, 70_000)],
        orders=[
            Order("ord-1", "000660", OrderSide.BUY, 5, 180_000, 0, OrderStatusKind.PENDING, now)
        ],
    )
    recon = Reconciler(ok_broker, store, notifier=_notify, cash_tolerance_krw=1_000)
    ok_report = await recon.reconcile(expected_cash_krw=4_000_500, orderable_cash_krw=4_000_000)
    assert ok_report.allow_new_buy is True
    assert ok_report.issues == []
    assert alerts == []

    # 포지션 수량·현금·미체결 주문 불일치 감지 + 경보
    bad_broker = _FakeBroker(
        balance=Balance(total_krw=5_000_000, available_krw=3_000_000, total_value_krw=5_000_000),
        positions=[Position("005930", "Samsung", 7, 70_000, 70_000)],
        orders=[
            Order("ord-1", "000660", OrderSide.BUY, 5, 180_000, 2, OrderStatusKind.PARTIAL, now)
        ],
    )
    bad_report = await Reconciler(bad_broker, store, notifier=_notify).reconcile(
        expected_cash_krw=4_000_000,
        orderable_cash_krw=6_000_000,
    )
    assert bad_report.allow_new_buy is False
    categories = {issue.category for issue in bad_report.issues}
    assert {"CASH", "POSITION", "ORDER"} <= categories
    assert len(alerts) == 1

    # 브로커 조회 실패 → fail-closed + 서킷브레이커 발동
    cb = CircuitBreaker()
    fail_report = await Reconciler(
        _FakeBroker(fail_sync=True), store, breaker=cb, notifier=_notify
    ).reconcile()
    assert fail_report.allow_new_buy is False
    assert cb.triggered is True
    assert cb.last_reason == HaltingReason.BALANCE_SYNC_FAILURE
    assert len(alerts) == _EXPECTED_ALERT_COUNT


@pytest.mark.asyncio
async def test_kill_switch_env_file_and_enforce(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    flag = tmp_path / ".halt_trading"
    alerts: list[str] = []

    def _notify(msg: str) -> bool:
        alerts.append(msg)
        return True

    ks = KillSwitch(flag_path=flag, env_var="TEST_KILL_SWITCH", notifier=_notify)

    monkeypatch.delenv("TEST_KILL_SWITCH", raising=False)
    assert ks.is_active() == (False, "")

    # 파일 플래그 트리거 및 승인 기반 해제
    ks.trigger("manual emergency")
    active, reason = ks.is_active()
    assert active is True
    assert "manual emergency" in reason
    assert ks.reset(approved=False) is False
    assert ks.is_active()[0] is True
    assert ks.reset(approved=True) is True
    assert ks.is_active()[0] is False

    # 환경변수 활성 시 미체결/부분체결 주문 취소 및 체결/취소 주문 건너뜀
    monkeypatch.setenv("TEST_KILL_SWITCH", "true")
    now = datetime.now(UTC)
    broker = _FakeBroker(
        orders=[
            Order(
                "o-pending", "005930", OrderSide.BUY, 10, 70_000, 0, OrderStatusKind.PENDING, now
            ),
            Order(
                "o-partial", "000660", OrderSide.BUY, 5, 180_000, 2, OrderStatusKind.PARTIAL, now
            ),
            Order("o-filled", "005380", OrderSide.BUY, 3, 200_000, 3, OrderStatusKind.FILLED, now),
            Order("o-fail", "035420", OrderSide.BUY, 2, 190_000, 0, OrderStatusKind.PENDING, now),
        ],
        fail_cancel_ids={"o-fail"},
    )
    res = await ks.enforce(broker)
    assert res.active is True
    assert res.canceled_order_ids == ["o-pending", "o-partial"]
    assert res.failed_order_ids == ["o-fail"]
    assert broker.canceled == ["o-pending", "o-partial"]
    assert ks.reset(approved=True) is False  # env가 아직 켜져 있음


@pytest.mark.asyncio
async def test_scheduler_uses_persisted_entry_date_from_order_store(tmp_path: Path) -> None:
    store = OrderStore(tmp_path / "sched.sqlite")
    persisted_entry = date(2026, 11, 15)
    store.set_position_meta(PositionMeta("005930", persisted_entry, "IT", 70_000, 10))
    broker = _FakeBroker(positions=[Position("005930", "Samsung", 10, 70_000, 72_000)])
    pm = PortfolioManager(broker)
    sched = ExecutionScheduler(pm, broker, order_store=store)

    dates = pd.date_range("2026-09-01", periods=80, freq="B")
    df = pd.DataFrame(
        {"open": 70_000, "high": 72_000, "low": 69_000, "close": 71_000, "volume": 100_000},
        index=dates,
    )
    seen_entry_dates: list[date] = []

    def _capture_exit(rule_pos: RulePosition, _df: pd.DataFrame, **_kwargs: object) -> None:
        seen_entry_dates.append(rule_pos.entry_date)

    with (
        patch("src.executor.scheduler.evaluate_exit", side_effect=_capture_exit),
        patch("src.executor.scheduler.evaluate_entry", return_value="HOLD"),
    ):
        await sched.evaluate_and_queue(
            {"005930": df}, {dates[-1].date(): ["005930"]}, dates[-1].date()
        )

    assert seen_entry_dates == [persisted_entry]


@pytest.mark.asyncio
async def test_scheduler_aligns_stop_loss_and_passes_days_held(tmp_path: Path) -> None:
    store = OrderStore(tmp_path / "sched_sl.sqlite")
    dates = pd.date_range("2026-09-01", periods=80, freq="B")
    entry_dt = dates[-10].date()  # 9거래일 전 진입
    store.set_position_meta(PositionMeta("005930", entry_dt, "IT", 70_000, 10))
    broker = _FakeBroker(positions=[Position("005930", "Samsung", 10, 70_000, 70_000)])
    pm = PortfolioManager(broker)
    sched = ExecutionScheduler(pm, broker, order_store=store, stop_loss_pct=0.05)

    df = pd.DataFrame(
        {"open": 70_000, "high": 71_000, "low": 69_000, "close": 70_000, "volume": 100_000},
        index=dates,
    )
    captured_kwargs: dict[str, object] = {}

    def _capture_exit(_rule_pos: RulePosition, _df: pd.DataFrame, **kwargs: object) -> None:
        captured_kwargs.update(kwargs)

    with (
        patch("src.executor.scheduler.evaluate_exit", side_effect=_capture_exit),
        patch("src.executor.scheduler.evaluate_entry", return_value="BUY"),
    ):
        await sched.evaluate_and_queue(
            {"005930": df, "000660": df},
            {dates[-1].date(): ["005930", "000660"]},
            dates[-1].date(),
        )

    assert captured_kwargs["sl_pct"] == pytest.approx(0.05)
    assert captured_kwargs["days_held"] == 9  # noqa: PLR2004
    assert captured_kwargs["trading_bars_time_stop"] is True
    buy_sig = sched.queue.get("000660")
    assert buy_sig is not None and buy_sig.stop_loss == int(70_000 * 0.95)
