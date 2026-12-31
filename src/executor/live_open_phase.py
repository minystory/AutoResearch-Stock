"""장개시(09:00) 집행 페이즈 믹스인 (갭 손절·매도 우선·현금 차감 매수)."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import TYPE_CHECKING

from trading_engine.execution.live_bridge import LiveOrderOutcome, LiveOrderStatus
from trading_engine.strategy.models import MarketState

from src.broker.base import Balance, BrokerAdapter, OrderSide, Position, Quote
from src.executor.adapter_types import AdapterDecision, is_krx_trading_day
from src.executor.circuit_breaker import CircuitBreaker
from src.executor.kill_switch import KillSwitch
from src.executor.live_runner_types import OpenPhaseReport
from src.executor.order_store import OrderStore
from src.executor.reconciler import Reconciler
from src.executor.v2_strategy_adapter import V2StrategyAdapter

if TYPE_CHECKING:
    from src.executor.live_runner import LiveRunnerConfig, WaitFn

logger = logging.getLogger("autoresearchstock.executor.live_runner")

__all__ = ["_OPEN_TIME", "OpenPhaseMixin"]

_OPEN_TIME = time(9, 0)
_KST = timezone(timedelta(hours=9))


class OpenPhaseMixin:
    """장개시 집행 로직 믹스인. 코어 속성·메서드는 LiveDailyRunner가 제공한다."""

    # 코어(LiveDailyRunner.__init__)가 주입하는 의존성 선언
    _adapter: V2StrategyAdapter
    _broker: BrokerAdapter
    _store: OrderStore
    _reconciler: Reconciler
    _kill_switch: KillSwitch
    _breaker: CircuitBreaker
    _cfg: LiveRunnerConfig
    _wait_fn: WaitFn | None

    def _notify(self, message: str) -> None:
        raise NotImplementedError

    async def _fetch_quote(self, symbol: str) -> Quote | None:
        raise NotImplementedError

    async def _fetch_orderable_cash(
        self,
        symbol: str,
        price: int,
        fallback_cash: int,
    ) -> int:
        raise NotImplementedError

    async def _fetch_broker_snapshot(
        self, day: date
    ) -> tuple[Balance, list[Position]] | None:
        raise NotImplementedError

    def _evaluate_circuit_breaker(self, *, day: date, total_value_krw: int) -> None:
        raise NotImplementedError

    def _load_fresh_queued_decisions(
        self, trade_date: date
    ) -> tuple[list[AdapterDecision], list[AdapterDecision]]:
        raise NotImplementedError

    async def _submit_open_sells(
        self,
        *,
        sells: list[AdapterDecision],
        quotes: Mapping[str, Quote],
        queued_sell_symbols: set[str],
        ts: datetime,
    ) -> tuple[int, bool]:
        submitted = 0
        had_ambiguous = False
        for dec in sells:
            target = dec
            quote = quotes.get(dec.symbol)
            if quote is not None:
                adj, warn = self._adapter.adjust_decision_for_open_quote(dec, quote)
                if warn:
                    logger.warning("Open SELL warning for %s: %s", dec.symbol, warn)
                if adj is not None:
                    target = adj
            try:
                out = await self._adapter.submit_decision(
                    target,
                    ts=ts,
                    sync_fill=True,
                    poll_attempts=self._cfg.poll_attempts,
                    wait_fn=self._wait_fn,
                    enable_stop_reprice=self._cfg.enable_stop_reprice,
                )
            except Exception as exc:
                had_ambiguous = True
                logger.exception(
                    "Open SELL exception for %s; continuing remaining sells", dec.symbol
                )
                self._notify(
                    f"[OPEN {ts.date()}] 매도 예외 {dec.symbol}({type(exc).__name__}) — "
                    "후속 매도 계속, 신규 매수 보류"
                )
                continue
            if out is not None and out.status == LiveOrderStatus.UNKNOWN:
                had_ambiguous = True
                self._notify(
                    f"[OPEN {ts.date()}] 매도 접수 미확인(UNKNOWN) {dec.symbol} — "
                    "대사 필요, 신규 매수 보류"
                )
                continue
            if out is not None and out.status == LiveOrderStatus.REJECTED:
                self._notify(
                    f"[OPEN {ts.date()}] 매도 거부 {dec.symbol}: {out.message} — 큐 유지"
                )
                continue
            if out is not None and out.status != LiveOrderStatus.SKIPPED_ZERO_QTY:
                submitted += 1
            if dec.symbol in queued_sell_symbols:
                self._store.remove_v2_decision(dec.symbol, OrderSide.SELL)
        return submitted, had_ambiguous

    async def _submit_open_buys(  # noqa: PLR0915
        self,
        *,
        buys: list[AdapterDecision],
        quotes: Mapping[str, Quote],
        fallback_cash: int,
        ts: datetime,
    ) -> tuple[int, int, dict[str, str]]:
        submitted = 0
        skipped = 0
        reasons: dict[str, str] = {}
        remaining_cash: int | None = None
        halt_remaining_buys = False
        for dec in buys:
            ks_active, _ks_r = self._kill_switch.is_active()
            if halt_remaining_buys or ks_active or self._breaker.triggered:
                reasons[dec.symbol] = (
                    "ambiguous_order_halt" if halt_remaining_buys else "safety_gate_blocked"
                )
                skipped += 1
                self._store.remove_v2_decision(dec.symbol, OrderSide.BUY)
                continue
            quote = quotes.get(dec.symbol)
            if quote is None:
                reasons[dec.symbol] = "missing_open_quote"
                skipped += 1
                self._notify(f"[OPEN] 매수 차단 {dec.symbol}: missing_open_quote")
                self._store.remove_v2_decision(dec.symbol, OrderSide.BUY)
                continue
            ref_px = quote.open_price if quote.open_price > 0 else int(dec.reference_price)
            if remaining_cash is None:
                remaining_cash = await self._fetch_orderable_cash(
                    dec.symbol, max(1, ref_px), fallback_cash
                )
            adj, blk = self._adapter.adjust_decision_for_open_quote(
                dec, quote, available_orderable_cash=remaining_cash
            )
            if adj is None:
                reasons[dec.symbol] = blk or "buy_blocked"
                skipped += 1
                self._notify(f"[OPEN] 매수 차단 {dec.symbol}: {reasons[dec.symbol]}")
                self._store.remove_v2_decision(dec.symbol, OrderSide.BUY)
                continue
            target = adj
            try:
                out: LiveOrderOutcome | None = await self._adapter.submit_decision(
                    target,
                    ts=ts,
                    sync_fill=True,
                    poll_attempts=self._cfg.poll_attempts,
                    wait_fn=self._wait_fn,
                )
            except Exception as exc:
                halt_remaining_buys = True
                reasons[dec.symbol] = f"buy_exception:{type(exc).__name__}"
                skipped += 1
                logger.exception("Open BUY exception for %s; halting remaining buys", dec.symbol)
                self._notify(
                    f"[OPEN {ts.date()}] 매수 예외 {dec.symbol}({type(exc).__name__}) — "
                    "잔여 신규 매수 중단"
                )
                self._store.remove_v2_decision(dec.symbol, OrderSide.BUY)
                continue
            if out is not None and out.status == LiveOrderStatus.UNKNOWN:
                halt_remaining_buys = True
                reasons[dec.symbol] = out.message or "buy_unknown"
                skipped += 1
                self._notify(
                    f"[OPEN {ts.date()}] 매수 접수 미확인(UNKNOWN) {dec.symbol} — "
                    "잔여 신규 매수 중단, 대사 필요"
                )
                self._store.remove_v2_decision(dec.symbol, OrderSide.BUY)
                continue
            if out is not None and out.status not in (
                LiveOrderStatus.REJECTED,
                LiveOrderStatus.SKIPPED_ZERO_QTY,
            ):
                submitted += 1
                remaining_cash = max(
                    0, remaining_cash - self._adapter.estimate_buy_cash_needed(target)
                )
            else:
                reasons[dec.symbol] = out.message if out is not None else "buy_skipped"
                skipped += 1
            self._store.remove_v2_decision(dec.symbol, OrderSide.BUY)
        return submitted, skipped, reasons

    async def sync_intraday_orders(self, trade_date: date) -> int:
        """장중 미결 주문을 브로커 체결과 동기화하고 변동 건수가 있으면 알린다."""
        if not self._cfg.force_non_trading_day and not is_krx_trading_day(trade_date):
            return 0
        updated = await self._adapter.sync_open_orders(as_of=trade_date)
        if updated > 0:
            self._notify(f"[INTRADAY {trade_date}] 지연 체결·주문 동기화 {updated}건 반영")
        return updated

    async def run_open_phase(self, trade_date: date) -> OpenPhaseReport:
        """장개시(09:00) 시가 조회, 갭 비상손절, 매도 우선 및 현금 차감 매수 집행."""
        if not self._cfg.force_non_trading_day and not is_krx_trading_day(trade_date):
            return OpenPhaseReport(trade_date=trade_date, status="SKIPPED_HOLIDAY")

        ks_active, ks_reason = self._kill_switch.is_active()
        if ks_active:
            await self._kill_switch.enforce(self._broker)
            self._notify(f"[OPEN {trade_date}] KillSwitch 활성 — 집행 중단: {ks_reason}")
            return OpenPhaseReport(
                trade_date=trade_date, status="HALTED_KILL_SWITCH", detail=ks_reason
            )

        await self._adapter.sync_open_orders(as_of=trade_date)
        snapshot = await self._fetch_broker_snapshot(trade_date)
        if snapshot is None:
            return OpenPhaseReport(
                trade_date=trade_date,
                status="HALTED_SYNC_ERROR",
                detail="balance_sync_failure",
            )
        balance, positions = snapshot
        self._adapter.set_start_of_day_equity(Decimal(balance.total_value_krw))
        self._evaluate_circuit_breaker(day=trade_date, total_value_krw=balance.total_value_krw)
        recon = await self._reconciler.reconcile(
            balance=balance,
            broker_positions=positions,
        )

        queued_sells, queued_buys = self._load_fresh_queued_decisions(trade_date)
        quote_symbols = sorted(
            {p.code for p in positions if p.quantity > 0}
            | {d.symbol for d in queued_sells}
            | {d.symbol for d in queued_buys}
        )
        quotes: dict[str, Quote] = {}
        for sym in quote_symbols:
            q = await self._fetch_quote(sym)
            if q is not None:
                quotes[sym] = q

        full_queued_sell_syms = {
            d.symbol for d in queued_sells if (not d.is_tp1_partial and d.sell_ratio >= 1.0)
        }
        em_sells = self._adapter.build_gap_emergency_sell_decisions(
            trade_date=trade_date,
            positions=positions,
            quotes=quotes,
            market_state=MarketState.UNKNOWN,
            skip_symbols=full_queued_sell_syms,
        )
        em_sell_syms = {d.symbol for d in em_sells}
        # 갭 비상 손절이 부분 익절(TP1) 대기 주문을 대체하도록 덮어쓴다.
        for sym in em_sell_syms:
            if sym in {d.symbol for d in queued_sells}:
                self._store.remove_v2_decision(sym, OrderSide.SELL)
        kept_queued_sells = [d for d in queued_sells if d.symbol not in em_sell_syms]
        queued_sell_syms = {d.symbol for d in kept_queued_sells}
        ts = datetime.combine(trade_date, _OPEN_TIME, tzinfo=_KST)
        submitted_sells, sell_had_ambiguous = await self._submit_open_sells(
            sells=em_sells + kept_queued_sells,
            quotes=quotes,
            queued_sell_symbols=queued_sell_syms,
            ts=ts,
        )

        ks_after, _ks_r = self._kill_switch.is_active()
        allow_buy = (
            recon.allow_new_buy
            and (not self._breaker.triggered)
            and (not ks_after)
            and (not sell_had_ambiguous)
        )
        if allow_buy:
            submitted_buys, skipped_buys, skipped_reasons = await self._submit_open_buys(
                buys=queued_buys,
                quotes=quotes,
                fallback_cash=balance.available_krw,
                ts=ts,
            )
        else:
            submitted_buys = 0
            skipped_buys = len(queued_buys)
            skipped_reasons = {d.symbol: "safety_gate_blocked" for d in queued_buys}
            for dec in queued_buys:
                self._store.remove_v2_decision(dec.symbol, OrderSide.BUY)

        post_recon = await self._reconciler.reconcile()
        self._notify(
            f"[OPEN {trade_date}] 집행 완료: GAP_STOP={len(em_sells)}, "
            f"SELL={submitted_sells}, BUY={submitted_buys}, SKIP={skipped_buys}, "
            f"recon_ok={post_recon.allow_new_buy}"
        )
        return OpenPhaseReport(
            trade_date=trade_date,
            status="OK",
            emergency_stop_count=len(em_sells),
            submitted_sells=submitted_sells,
            submitted_buys=submitted_buys,
            skipped_buys=skipped_buys,
            skipped_reasons=skipped_reasons,
            reconcile_allow_new_buy=post_recon.allow_new_buy,
        )
