"""주문 수명주기 믹스인 모듈."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from collections.abc import Set as AbstractSet
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import cast

from trading_engine.common import Side
from trading_engine.execution.execution_models import OrderIntent
from trading_engine.execution.live_bridge import (
    LiveExecutionBridge,
    LiveOrderOutcome,
    LiveOrderStatus,
    floor_share_quantity,
)
from trading_engine.krx_calendar import (
    add_krx_trading_days as _add_krx_trading_days,
)
from trading_engine.strategy.engine import StrategyEngine
from trading_engine.strategy.models import MarketState, SignalAction
from trading_engine.strategy_def.schemas import StrategyDefinition

from src.broker.base import BrokerAdapter
from src.broker.base import OrderSide as BrokerOrderSide
from src.executor.adapter_types import AdapterDecision
from src.executor.circuit_breaker import CircuitBreaker
from src.executor.idempotency import IdempotencyGuard, OrderKey
from src.executor.kill_switch import KillSwitch
from src.executor.order_store import OrderStore, StoredOrder, StoredOrderState
from src.executor.stop_retry import cancel_and_reprice_sell

logger = logging.getLogger("autoresearchstock.executor.v2_adapter")
_KST = timezone(timedelta(hours=9))

__all__ = [
    "OrderLifecycleMixin",
    "logger",
]


class OrderLifecycleMixin:
    """주문 제출 게이트·진행 반영·체결 동기화 믹스인."""

    _broker: object
    _store: OrderStore
    _bridge: LiveExecutionBridge
    _def: StrategyDefinition
    _strategy: StrategyEngine
    _kill_switch: KillSwitch | None
    _breaker: CircuitBreaker | None
    _idempotency: IdempotencyGuard | None

    def _check_pre_submit_gates(
        self,
        decision: AdapterDecision,
        intent: OrderIntent,
        b_side: BrokerOrderSide,
        int_qty: int,
    ) -> tuple[LiveOrderOutcome | None, OrderKey | None]:
        def _reject(msg: str) -> LiveOrderOutcome:
            return LiveOrderOutcome(
                intent_order_id=intent.order_id,
                broker_order_id="",
                symbol=decision.symbol,
                side=intent.side,
                requested_qty=intent.quantity,
                submitted_qty=int_qty,
                limit_price=None,
                residual_value=Decimal("0"),
                status=LiveOrderStatus.REJECTED,
                message=msg,
            )

        if intent.side == Side.BUY and self._kill_switch is not None:
            active, ks_reason = self._kill_switch.is_active()
            if active:
                return _reject(f"kill_switch_active: {ks_reason}"), None
        if intent.side == Side.BUY and self._breaker is not None and self._breaker.triggered:
            return _reject(f"circuit_breaker_tripped: {self._breaker.last_reason.name}"), None
        if self._store.get_order(intent.order_id) is not None:
            return _reject("order_id_already_exists"), None
        exempt_sell = intent.side == Side.SELL and (
            decision.is_tp1_partial
            or decision.reason.startswith(("gap_emergency_stop", "crisis_liquidation"))
        )
        idem_key: OrderKey | None = None
        if self._idempotency is not None and not exempt_sell:
            idem_key = self._idempotency.make_key(decision.as_of, decision.symbol, b_side)
            if self._idempotency.is_duplicate(idem_key):
                return _reject("duplicate_order_blocked"), None
        return None, idem_key

    @staticmethod
    def _resolve_next_order_state(
        status: LiveOrderStatus,
        stored_qty: int | None,
        target_filled: int,
    ) -> StoredOrderState | None:
        if status == LiveOrderStatus.FILLED:
            if stored_qty is not None and target_filled < stored_qty:
                return StoredOrderState.PARTIAL
            return StoredOrderState.FILLED
        mapping = {
            LiveOrderStatus.PARTIAL: StoredOrderState.PARTIAL,
            LiveOrderStatus.CANCELLED: StoredOrderState.CANCELLED,
            LiveOrderStatus.REJECTED: StoredOrderState.FAILED,
        }
        return mapping.get(status)

    def _apply_order_progress(  # noqa: PLR0913
        self,
        decision: AdapterDecision,
        *,
        order_id: str,
        side: Side,
        status: LiveOrderStatus,
        filled_qty: int,
        fill_price: int,
        fill_date: date | None = None,
        fee: int = 0,
        tax: int = 0,
    ) -> None:
        stored = self._store.get_order(order_id)
        prev_filled = stored.filled_quantity if stored is not None else 0
        cur_state = stored.state if stored is not None else StoredOrderState.SUBMITTED
        terminal_states = (
            StoredOrderState.FILLED,
            StoredOrderState.CANCELLED,
            StoredOrderState.FAILED,
        )
        if cur_state in terminal_states:
            return

        target_filled = max(prev_filled, filled_qty)
        next_state = self._resolve_next_order_state(
            status, stored.quantity if stored is not None else None, target_filled
        )
        if next_state is not None:
            self._store.transition_order(order_id, next_state, filled_quantity=target_filled)

        eff_date = fill_date if fill_date is not None else decision.as_of
        delta_qty = max(0, target_filled - prev_filled)
        if delta_qty > 0:
            if side == Side.BUY:
                self._store.record_buy_fill(
                    decision.symbol,
                    entry_date=eff_date,
                    fill_qty=delta_qty,
                    fill_price=fill_price,
                    sector=decision.sector,
                    entry_atr_pct=decision.entry_atr_pct,
                )
            else:
                self._store.record_sell_fill(
                    decision.symbol,
                    filled_qty=delta_qty,
                    fill_price=fill_price,
                    order_id=order_id,
                    fee=fee,
                    tax=tax,
                )

        if side == Side.SELL and target_filled > 0:
            if decision.is_tp1_partial:
                if self._store.commit_tp1_if_filled(decision.symbol, order_id):
                    exit_policy = self._strategy.exit_policy
                    if hasattr(exit_policy, "confirm_tp1_fill"):
                        exit_policy.confirm_tp1_fill(decision.symbol)
            elif decision.triggers_stop_lockout and self._def.cci_tuning.stop_lockout_bars > 0:
                lockout_until = _add_krx_trading_days(
                    eff_date, self._def.cci_tuning.stop_lockout_bars
                )
                self._store.set_stop_lockout(
                    decision.symbol, lockout_until, reason=decision.reason
                )

    @staticmethod
    def _decision_meta(decision: AdapterDecision) -> dict[str, object]:
        return {
            "reason": decision.reason,
            "is_tp1_partial": decision.is_tp1_partial,
            "triggers_stop_lockout": decision.triggers_stop_lockout,
            "sector": decision.sector,
            "entry_atr_pct": decision.entry_atr_pct,
            "as_of": decision.as_of.isoformat(),
        }

    @staticmethod
    def _decision_from_stored_order(stored: StoredOrder, fallback_date: date) -> AdapterDecision:
        meta = stored.meta
        raw_as_of = meta.get("as_of")
        as_of = (
            date.fromisoformat(raw_as_of)
            if isinstance(raw_as_of, str) and raw_as_of
            else fallback_date
        )
        raw_atr = meta.get("entry_atr_pct")
        atr_val = (
            float(raw_atr)
            if isinstance(raw_atr, (int, float)) and not isinstance(raw_atr, bool)
            else None
        )
        side = Side.BUY if stored.side == BrokerOrderSide.BUY else Side.SELL
        action = SignalAction.BUY if side == Side.BUY else SignalAction.SELL
        ref_px = Decimal(stored.price) if stored.price is not None else Decimal("0")
        return AdapterDecision(
            symbol=stored.code,
            as_of=as_of,
            action=action,
            reason=str(meta.get("reason", "")),
            market_state=MarketState.UNKNOWN,
            intent=OrderIntent(stored.order_id, stored.code, side, Decimal(stored.quantity)),
            is_tp1_partial=bool(meta.get("is_tp1_partial", False)),
            triggers_stop_lockout=bool(meta.get("triggers_stop_lockout", False)),
            reference_price=ref_px,
            sector=str(meta.get("sector", "")),
            entry_atr_pct=atr_val,
        )

    @staticmethod
    def _extract_broker_fill_price(b_ord: object, fallback_price: int) -> int:
        avg_px = getattr(b_ord, "avg_fill_price", None)
        if isinstance(avg_px, (int, float)) and not isinstance(avg_px, bool) and avg_px > 0:
            return int(avg_px)
        raw_px = getattr(b_ord, "price", None)
        if isinstance(raw_px, (int, float)) and not isinstance(raw_px, bool) and raw_px > 0:
            return int(raw_px)
        return fallback_price

    async def sync_open_orders(self, *, as_of: date) -> int:
        """미결 주문(PENDING/SUBMITTED/PARTIAL)을 브로커 체결 내역과 사후 동기화한다."""
        open_orders = self._store.list_open_orders()
        if not open_orders:
            return 0
        broker_orders: dict[str, object] = {}
        get_orders_fn = getattr(self._broker, "get_today_orders", None)
        if callable(get_orders_fn):
            try:
                for b_ord in await get_orders_fn():
                    oid = str(getattr(b_ord, "order_id", ""))
                    if oid:
                        broker_orders[oid] = b_ord
            except Exception:
                logger.exception("sync_open_orders failed to fetch broker today orders")
                return 0

        updated = 0
        status_map = {
            "PENDING": LiveOrderStatus.PENDING,
            "PARTIAL": LiveOrderStatus.PARTIAL,
            "FILLED": LiveOrderStatus.FILLED,
            "CANCELLED": LiveOrderStatus.CANCELLED,
            "CANCELED": LiveOrderStatus.CANCELLED,
            "REJECTED": LiveOrderStatus.REJECTED,
        }
        known_ids = {o.order_id for o in open_orders}
        for stored in open_orders:
            b_ord = broker_orders.get(stored.order_id)
            effective_order_id = stored.order_id
            # 타임아웃으로 odno 미바인딩(ambiguous) 주문은 유일 후보((code, side, qty))로만 복구
            if b_ord is None and stored.meta.get("ambiguous"):
                candidates = [
                    (oid, bo)
                    for oid, bo in broker_orders.items()
                    if oid not in known_ids
                    and str(getattr(bo, "code", "")) == stored.code
                    and str(getattr(getattr(bo, "side", None), "value", getattr(bo, "side", "")))
                    == stored.side.value
                    and int(getattr(bo, "quantity", 0) or 0) == stored.quantity
                    and self._store.get_order(oid) is None
                ]
                if len(candidates) == 1:
                    matched_oid, b_ord = candidates[0]
                    self._store.bind_broker_order(
                        stored.order_id,
                        broker_order_id=matched_oid,
                        price=stored.price,
                        state=StoredOrderState.SUBMITTED,
                    )
                    self._store.update_order_meta(matched_oid, {"ambiguous": False})
                    known_ids.add(matched_oid)
                    effective_order_id = matched_oid
                    updated += 1
                    logger.warning(
                        "Recovered ambiguous order %s -> broker %s",
                        stored.order_id,
                        matched_oid,
                    )
            if b_ord is not None:
                b_status_obj = getattr(b_ord, "status", None)
                raw_st = getattr(b_status_obj, "value", b_status_obj)
                live_st = status_map.get(str(raw_st).upper(), LiveOrderStatus.PENDING)
                filled_qty = int(getattr(b_ord, "filled_quantity", 0) or 0)
                fill_px = self._extract_broker_fill_price(b_ord, stored.price or 0)
                dec = self._decision_from_stored_order(stored, as_of)
                side = Side.BUY if stored.side == BrokerOrderSide.BUY else Side.SELL
                prev_state = stored.state
                prev_filled = stored.filled_quantity
                self._apply_order_progress(
                    dec,
                    order_id=effective_order_id,
                    side=side,
                    status=live_st,
                    filled_qty=filled_qty,
                    fill_price=fill_px,
                    fill_date=as_of,
                )
                after = self._store.get_order(effective_order_id)
                if after is not None and (
                    after.state != prev_state or after.filled_quantity != prev_filled
                ):
                    updated += 1
            else:
                updated_kst_date = (
                    stored.updated_at.astimezone(_KST).date()
                    if stored.updated_at.tzinfo is not None
                    else stored.updated_at.date()
                )
                if updated_kst_date < as_of:
                    term_state = (
                        StoredOrderState.FAILED
                        if stored.state == StoredOrderState.PENDING
                        else StoredOrderState.CANCELLED
                    )
                    self._store.transition_order(stored.order_id, term_state)
                    updated += 1
        return updated

    async def submit_decision(  # noqa: PLR0911, PLR0913
        self,
        decision: AdapterDecision,
        *,
        ts: datetime | None = None,
        sync_fill: bool = False,
        poll_attempts: int = 3,
        wait_fn: Callable[[], Awaitable[None]] | None = None,
        enable_stop_reprice: bool = False,
        stop_reprice_step_pct: float = 0.005,
        stop_reprice_max_attempts: int = 3,
    ) -> LiveOrderOutcome | None:
        """안전 게이트 + Write-Ahead PENDING + 브로커 제출 + (선택적) 체결 동기화."""
        if decision.intent is None or decision.reference_price <= 0:
            return None
        intent = decision.intent
        int_qty = floor_share_quantity(intent.quantity)
        if int_qty == 0:
            return await self._bridge.submit_intent(
                intent, decision.reference_price, timestamp=ts
            )

        b_side = BrokerOrderSide.BUY if intent.side == Side.BUY else BrokerOrderSide.SELL
        blocked, idem_key = self._check_pre_submit_gates(decision, intent, b_side, int_qty)
        if blocked is not None:
            return blocked

        # Write-Ahead PENDING: 브로커 전송 직전 기록하여 네트워크 예외 시 고아 주문 감지
        self._store.create_order(
            order_id=intent.order_id,
            code=decision.symbol,
            side=b_side,
            quantity=int_qty,
            price=int(decision.reference_price),
            state=StoredOrderState.PENDING,
            meta=self._decision_meta(decision),
        )
        outcome = await self._bridge.submit_intent(
            intent,
            decision.reference_price,
            timestamp=ts,
            min_price=decision.lower_limit if intent.side == Side.SELL else None,
            max_price=decision.upper_limit if intent.side == Side.BUY else None,
        )
        if outcome.status == LiveOrderStatus.SKIPPED_ZERO_QTY:
            self._store.transition_order(intent.order_id, StoredOrderState.CANCELLED)
            return outcome
        if outcome.status == LiveOrderStatus.UNKNOWN:
            # 전송 후 타임아웃/네트워크 오류: PENDING을 유지하고 중복 제출을 차단한다.
            self._store.update_order_meta(intent.order_id, {"ambiguous": True})
            if idem_key is not None and self._idempotency is not None:
                self._idempotency.record(idem_key, intent.order_id)
            return outcome
        if outcome.status == LiveOrderStatus.REJECTED:
            self._store.bind_broker_order(
                intent.order_id,
                broker_order_id=outcome.broker_order_id or intent.order_id,
                price=outcome.limit_price,
                state=StoredOrderState.FAILED,
            )
            return outcome

        order_id = outcome.broker_order_id or intent.order_id
        self._store.bind_broker_order(
            intent.order_id,
            broker_order_id=order_id,
            price=outcome.limit_price,
            state=StoredOrderState.SUBMITTED,
        )
        if idem_key is not None and self._idempotency is not None:
            self._idempotency.record(idem_key, order_id)

        fill_px = (
            int(outcome.fill.price)
            if outcome.fill is not None
            else (outcome.limit_price or int(decision.reference_price))
        )
        fill_date = ts.date() if ts is not None else decision.as_of
        if outcome.status in (
            LiveOrderStatus.FILLED,
            LiveOrderStatus.PARTIAL,
            LiveOrderStatus.CANCELLED,
        ):
            filled_qty = (
                int(outcome.fill.quantity)
                if outcome.fill is not None
                else (outcome.submitted_qty if outcome.status == LiveOrderStatus.FILLED else 0)
            )
            self._apply_order_progress(
                decision,
                order_id=order_id,
                side=intent.side,
                status=outcome.status,
                filled_qty=filled_qty,
                fill_price=fill_px,
                fill_date=fill_date,
                fee=int(outcome.fill.fee) if outcome.fill is not None else 0,
                tax=int(outcome.fill.tax) if outcome.fill is not None else 0,
            )

        if sync_fill and outcome.status in (LiveOrderStatus.PENDING, LiveOrderStatus.PARTIAL):
            outcome = await self.sync_and_finalize_order(
                decision,
                order_id=order_id,
                submitted_qty=outcome.submitted_qty,
                limit_price=outcome.limit_price,
                poll_attempts=poll_attempts,
                wait_fn=wait_fn,
                enable_stop_reprice=enable_stop_reprice,
                stop_reprice_step_pct=stop_reprice_step_pct,
                stop_reprice_max_attempts=stop_reprice_max_attempts,
                ts=ts,
            )
        return outcome

    async def _lookup_broker_orders(self, order_ids: AbstractSet[str]) -> dict[str, object]:
        out: dict[str, object] = {}
        get_orders_fn = getattr(self._broker, "get_today_orders", None)
        if not callable(get_orders_fn):
            return out
        try:
            for b_ord in await get_orders_fn():
                oid = str(getattr(b_ord, "order_id", ""))
                if oid in order_ids:
                    out[oid] = b_ord
        except Exception:
            logger.exception("Failed to refresh broker orders after reprice")
        return out

    async def _finalize_stop_reprice(  # noqa: PLR0913
        self,
        *,
        decision: AdapterDecision,
        side: Side,
        cur_order_id: str,
        submitted_qty: int,
        cur_filled: int,
        cur_price: int,
        stop_reprice_step_pct: float,
        stop_reprice_max_attempts: int,
        wait_fn: Callable[[], Awaitable[None]] | None,
        fill_date: date,
    ) -> tuple[str, LiveOrderStatus, int]:
        retry_res = await cancel_and_reprice_sell(
            cast(BrokerAdapter, self._broker),
            order_id=cur_order_id,
            code=decision.symbol,
            original_qty=submitted_qty,
            reference_price=cur_price,
            is_etf=self._bridge.is_etf_symbol(decision.symbol),
            step_discount_pct=stop_reprice_step_pct,
            max_reprices=stop_reprice_max_attempts,
            lower_limit=decision.lower_limit,
            wait_fn=wait_fn,
        )
        next_price = retry_res.last_price
        all_ids = set(retry_res.order_ids) | {cur_order_id, retry_res.final_order_id}
        broker_map = await self._lookup_broker_orders(all_ids)
        real_fills = {
            oid: int(getattr(bo, "filled_quantity", 0) or 0) for oid, bo in broker_map.items()
        }
        real_prices = {
            oid: self._extract_broker_fill_price(bo, next_price) for oid, bo in broker_map.items()
        }
        old_filled = max(cur_filled, real_fills.get(cur_order_id, cur_filled))

        cancelled_ids = list(retry_res.cancelled_order_ids)
        cumulative_cancelled_filled = 0
        for cid in cancelled_ids:
            cid_filled = (
                old_filled if cid == cur_order_id else real_fills.get(cid, 0)
            )
            cid_price = real_prices.get(cid, cur_price if cid == cur_order_id else next_price)
            cumulative_cancelled_filled += cid_filled
            if self._store.get_order(cid) is None:
                cid_qty = max(1, submitted_qty - (cumulative_cancelled_filled - cid_filled))
                self._store.create_order(
                    order_id=cid,
                    code=decision.symbol,
                    side=BrokerOrderSide.SELL,
                    quantity=cid_qty,
                    price=cid_price,
                    state=StoredOrderState.SUBMITTED,
                    meta=self._decision_meta(decision),
                )
            self._apply_order_progress(
                decision,
                order_id=cid,
                side=side,
                status=LiveOrderStatus.CANCELLED,
                filled_qty=cid_filled,
                fill_price=cid_price,
                fill_date=fill_date,
            )

        if retry_res.reason == "reprice_rejected":
            if cur_order_id not in cancelled_ids:
                self._apply_order_progress(
                    decision,
                    order_id=cur_order_id,
                    side=side,
                    status=LiveOrderStatus.CANCELLED,
                    filled_qty=old_filled,
                    fill_price=real_prices.get(cur_order_id, cur_price),
                    fill_date=fill_date,
                )
            return retry_res.final_order_id, LiveOrderStatus.CANCELLED, next_price

        term_map = {
            "terminal_cancelled": LiveOrderStatus.CANCELLED,
            "terminal_rejected": LiveOrderStatus.REJECTED,
        }
        term_st = term_map.get(retry_res.reason)
        if retry_res.final_order_id != cur_order_id:
            new_order_id = retry_res.final_order_id
            reprice_qty = max(1, submitted_qty - cumulative_cancelled_filled)
            new_price = real_prices.get(new_order_id, next_price)
            if self._store.get_order(new_order_id) is None:
                self._store.create_order(
                    order_id=new_order_id,
                    code=decision.symbol,
                    side=BrokerOrderSide.SELL,
                    quantity=reprice_qty,
                    price=new_price,
                    state=StoredOrderState.SUBMITTED,
                    meta=self._decision_meta(decision),
                )
            new_filled = real_fills.get(new_order_id, reprice_qty if retry_res.filled else 0)
            if term_st is not None:
                final_st, final_qty = term_st, new_filled
            elif retry_res.filled or new_filled >= reprice_qty:
                final_st, final_qty = LiveOrderStatus.FILLED, reprice_qty
            elif new_filled > 0:
                final_st, final_qty = LiveOrderStatus.PARTIAL, new_filled
            else:
                return new_order_id, LiveOrderStatus.PENDING, new_price
            self._apply_order_progress(
                decision,
                order_id=new_order_id,
                side=side,
                status=final_st,
                filled_qty=final_qty,
                fill_price=new_price,
                fill_date=fill_date,
            )
            return new_order_id, final_st, new_price

        if term_st is not None or retry_res.filled:
            final_st = term_st if term_st is not None else LiveOrderStatus.FILLED
            final_qty = old_filled if term_st is not None else submitted_qty
            self._apply_order_progress(
                decision,
                order_id=cur_order_id,
                side=side,
                status=final_st,
                filled_qty=final_qty,
                fill_price=real_prices.get(cur_order_id, cur_price),
                fill_date=fill_date,
            )
            return cur_order_id, final_st, next_price
        return cur_order_id, LiveOrderStatus.PENDING, next_price

    async def sync_and_finalize_order(  # noqa: PLR0913
        self,
        decision: AdapterDecision,
        *,
        order_id: str,
        submitted_qty: int,
        limit_price: int | None,
        poll_attempts: int = 3,
        wait_fn: Callable[[], Awaitable[None]] | None = None,
        enable_stop_reprice: bool = False,
        stop_reprice_step_pct: float = 0.005,
        stop_reprice_max_attempts: int = 3,
        ts: datetime | None = None,
    ) -> LiveOrderOutcome:
        """비동기 주문을 폴링 동기화하고 필요 시 손절 정정·재호가 후 장부를 확정한다."""
        intent = decision.intent
        side = intent.side if intent is not None else Side.SELL
        intent_order_id = intent.order_id if intent is not None else order_id
        requested_qty = intent.quantity if intent is not None else Decimal(submitted_qty)
        fallback_px = Decimal(limit_price) if limit_price else decision.reference_price
        fill_date = ts.date() if ts is not None else decision.as_of

        cur_order_id = order_id
        cur_status = LiveOrderStatus.PENDING
        cur_fill = None
        cur_price = limit_price or int(decision.reference_price)
        cur_filled = 0

        for _ in range(max(1, poll_attempts)):
            if wait_fn is not None:
                await wait_fn()
            st, fill = await self._bridge.sync_order_fill(
                intent_order_id=intent_order_id,
                broker_order_id=cur_order_id,
                side=side,
                fallback_price=fallback_px,
                timestamp=ts,
            )
            if st == LiveOrderStatus.NOT_FOUND:
                continue
            cur_status = st
            cur_fill = fill
            if fill is not None:
                cur_filled = int(fill.quantity)
                cur_price = int(fill.price)
            self._apply_order_progress(
                decision,
                order_id=cur_order_id,
                side=side,
                status=st,
                filled_qty=cur_filled,
                fill_price=cur_price,
                fill_date=fill_date,
                fee=int(fill.fee) if fill is not None else 0,
                tax=int(fill.tax) if fill is not None else 0,
            )
            if st in (
                LiveOrderStatus.FILLED,
                LiveOrderStatus.CANCELLED,
                LiveOrderStatus.REJECTED,
            ):
                break

        remaining = max(0, submitted_qty - cur_filled)
        if (
            enable_stop_reprice
            and side == Side.SELL
            and decision.triggers_stop_lockout
            and not decision.is_tp1_partial
            and remaining > 0
            and cur_status in (LiveOrderStatus.PENDING, LiveOrderStatus.PARTIAL)
            and hasattr(self._broker, "cancel_order")
            and hasattr(self._broker, "place_sell_order")
            and hasattr(self._broker, "get_today_orders")
        ):
            cur_order_id, cur_status, cur_price = await self._finalize_stop_reprice(
                decision=decision,
                side=side,
                cur_order_id=cur_order_id,
                submitted_qty=submitted_qty,
                cur_filled=cur_filled,
                cur_price=cur_price,
                stop_reprice_step_pct=stop_reprice_step_pct,
                stop_reprice_max_attempts=stop_reprice_max_attempts,
                wait_fn=wait_fn,
                fill_date=fill_date,
            )

        return LiveOrderOutcome(
            intent_order_id=intent_order_id,
            broker_order_id=cur_order_id,
            symbol=decision.symbol,
            side=side,
            requested_qty=requested_qty,
            submitted_qty=submitted_qty,
            limit_price=cur_price,
            residual_value=Decimal("0"),
            status=cur_status,
            fill=cur_fill,
        )
