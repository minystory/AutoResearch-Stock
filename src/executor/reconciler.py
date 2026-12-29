"""AutoResearchStock — 브로커↔내부 장부 대사기 (Phase 2).

D+2 결제 예수금(`total_krw` vs `available_krw` vs 선택적 `orderable_cash`),
보유 종목 수량, 미체결/부분체결 주문을 대조한다.
불일치 또는 조회 실패 시 신규 매수를 차단(`allow_new_buy=False`)하고
선택적으로 서킷브레이커 발동 및 주입된 `Notifier` 콜백으로 경보한다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx

from src.broker.base import Balance, BrokerAdapter, Order, OrderStatusKind, Position
from src.broker.kis.client import KISApiError
from src.executor.circuit_breaker import CircuitBreaker, HaltingReason
from src.executor.order_store import OrderStore

logger = logging.getLogger("autoresearchstock.executor.reconciler")

Notifier = Callable[[str], bool]


@dataclass(frozen=True)
class ReconciliationIssue:
    """대사 과정에서 발견된 단일 불일치 항목."""

    category: str  # "POSITION" | "ORDER" | "CASH" | "SYNC_ERROR"
    detail: str
    code: str = ""


@dataclass
class ReconciliationReport:
    """대사 실행 결과 스냅샷."""

    checked_at: datetime
    allow_new_buy: bool
    issues: list[ReconciliationIssue] = field(default_factory=list)
    broker_total_krw: int = 0
    broker_available_krw: int = 0
    orderable_cash_krw: int | None = None
    open_order_count: int = 0


class Reconciler:
    """브로커 실제 잔고·주문과 내부 SQLite 장부(`OrderStore`)를 대사한다."""

    def __init__(
        self,
        broker: BrokerAdapter,
        order_store: OrderStore,
        *,
        breaker: CircuitBreaker | None = None,
        notifier: Notifier | None = None,
        cash_tolerance_krw: int = 1_000,
    ) -> None:
        self._broker = broker
        self._store = order_store
        self._breaker = breaker
        self._notifier = notifier
        self._cash_tolerance_krw = max(0, cash_tolerance_krw)

    def _notify(self, message: str) -> None:
        if self._notifier is None:
            return
        try:
            self._notifier(message)
        except Exception:
            logger.exception("Reconciler notifier callback failed")

    async def reconcile(
        self,
        *,
        expected_cash_krw: int | None = None,
        orderable_cash_krw: int | None = None,
        balance: Balance | None = None,
        broker_positions: Sequence[Position] | None = None,
    ) -> ReconciliationReport:
        """브로커 상태와 내부 저장소를 대사하고 불일치 시 매수 차단 및 경보를 발생시킨다."""
        now = datetime.now(UTC)
        issues: list[ReconciliationIssue] = []

        try:
            bal = balance if balance is not None else await self._broker.get_balance()
            b_positions = (
                list(broker_positions)
                if broker_positions is not None
                else await self._broker.get_positions()
            )
            broker_orders = await self._broker.get_today_orders()
        except (KISApiError, httpx.HTTPError, OSError):
            logger.exception("Reconciliation failed during broker sync")
            issues.append(
                ReconciliationIssue(
                    category="SYNC_ERROR",
                    detail="broker lookup failed during reconciliation",
                )
            )
            if self._breaker is not None:
                self._breaker.trip(HaltingReason.BALANCE_SYNC_FAILURE, on_date=now.date())
            self._notify("[RECONCILER] 브로커 동기화 실패 — 신규 매수 차단")
            return ReconciliationReport(
                checked_at=now,
                allow_new_buy=False,
                issues=issues,
                orderable_cash_krw=orderable_cash_krw,
            )

        # 1. D+2 결제 예수금 및 주문가능현금 정합성 점검
        issues.extend(
            self._check_cash(
                balance_total_krw=bal.total_krw,
                balance_available_krw=bal.available_krw,
                expected_cash_krw=expected_cash_krw,
                orderable_cash_krw=orderable_cash_krw,
            )
        )

        # 2. 보유 포지션 수량 대조
        broker_qty = {p.code: p.quantity for p in b_positions if p.quantity > 0}
        local_metas = {m.code: m.quantity for m in self._store.list_position_metas()}
        for code in sorted(set(broker_qty) | set(local_metas)):
            b_q = broker_qty.get(code, 0)
            l_q = local_metas.get(code, 0)
            if b_q != l_q:
                issues.append(
                    ReconciliationIssue(
                        category="POSITION",
                        code=code,
                        detail=f"qty mismatch for {code}: broker={b_q} vs local={l_q}",
                    )
                )

        # 3. 미체결/부분체결 주문 대조
        open_order_issues, open_order_count = self._check_orders(broker_orders)
        issues.extend(open_order_issues)

        allow_new_buy = len(issues) == 0
        if not allow_new_buy:
            summary = "; ".join(i.detail for i in issues[:5])
            logger.warning("Reconciliation mismatch (%d issues): %s", len(issues), summary)
            self._notify(f"[RECONCILER] 불일치 {len(issues)}건 — 신규 매수 차단: {summary}")

        return ReconciliationReport(
            checked_at=now,
            allow_new_buy=allow_new_buy,
            issues=issues,
            broker_total_krw=bal.total_krw,
            broker_available_krw=bal.available_krw,
            orderable_cash_krw=orderable_cash_krw,
            open_order_count=open_order_count,
        )

    def _check_cash(
        self,
        *,
        balance_total_krw: int,
        balance_available_krw: int,
        expected_cash_krw: int | None,
        orderable_cash_krw: int | None,
    ) -> list[ReconciliationIssue]:
        issues: list[ReconciliationIssue] = []
        if orderable_cash_krw is not None and orderable_cash_krw < 0:
            issues.append(
                ReconciliationIssue(
                    category="CASH",
                    detail=f"negative orderable_cash_krw={orderable_cash_krw}",
                )
            )
        if balance_available_krw < 0:
            issues.append(
                ReconciliationIssue(
                    category="CASH",
                    detail=f"negative available_krw={balance_available_krw}",
                )
            )
        if (
            orderable_cash_krw is not None
            and balance_available_krw >= 0
            and orderable_cash_krw > balance_total_krw + self._cash_tolerance_krw
            and orderable_cash_krw > balance_available_krw + self._cash_tolerance_krw
        ):
            issues.append(
                ReconciliationIssue(
                    category="CASH",
                    detail=(
                        f"orderable_cash ({orderable_cash_krw}) exceeds "
                        f"deposit ({balance_total_krw}) and settled ({balance_available_krw})"
                    ),
                )
            )
        if expected_cash_krw is not None:
            diff = abs(balance_available_krw - expected_cash_krw)
            if diff > self._cash_tolerance_krw:
                issues.append(
                    ReconciliationIssue(
                        category="CASH",
                        detail=(
                            f"cash mismatch: broker={balance_available_krw} "
                            f"vs expected={expected_cash_krw} (diff={diff})"
                        ),
                    )
                )
        return issues

    def _check_orders(
        self, broker_orders: list[Order]
    ) -> tuple[list[ReconciliationIssue], int]:
        issues: list[ReconciliationIssue] = []
        active_statuses = {OrderStatusKind.PENDING, OrderStatusKind.PARTIAL}
        broker_open = {o.order_id: o for o in broker_orders if o.status in active_statuses}
        local_open = {o.order_id: o for o in self._store.list_open_orders()}
        for order_id in sorted(set(broker_open) | set(local_open)):
            b_ord = broker_open.get(order_id)
            l_ord = local_open.get(order_id)
            if b_ord is None and l_ord is not None:
                issues.append(
                    ReconciliationIssue(
                        category="ORDER",
                        code=l_ord.code,
                        detail=f"local open order {order_id} missing from broker open orders",
                    )
                )
            elif b_ord is not None and l_ord is None:
                issues.append(
                    ReconciliationIssue(
                        category="ORDER",
                        code=b_ord.code,
                        detail=f"broker open order {order_id} missing from local store",
                    )
                )
            elif (
                b_ord is not None
                and l_ord is not None
                and b_ord.filled_quantity != l_ord.filled_quantity
            ):
                issues.append(
                    ReconciliationIssue(
                        category="ORDER",
                        code=b_ord.code,
                        detail=(
                            f"filled qty mismatch for {order_id}: "
                            f"broker={b_ord.filled_quantity} vs local={l_ord.filled_quantity}"
                        ),
                    )
                )
        return issues, len(broker_open)
