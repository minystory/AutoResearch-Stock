"""
AutoResearchStock — Execution scheduler.

Separates signal generation (after market close 15:30 KST) from order
execution (next day market open 09:00 KST). This prevents look-ahead bias
by ensuring decisions are made on known closing data.

Architecture:
  evaluate_signals() → SignalQueue → execute_signals()
      15:30 KST           (hold)        09:00 KST next day
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

import pandas as pd

from src.broker.base import BrokerAdapter, OrderResult, OrderSide, OrderStatusKind
from src.executor.circuit_breaker import (
    AccountState,
    BrokerHealth,
    CircuitBreaker,
    HaltingReason,
)
from src.executor.order_store import OrderStore
from src.executor.stop_retry import cancel_and_reprice_sell
from src.portfolio.manager import PortfolioManager
from src.rule_engine.entry import evaluate_entry
from src.rule_engine.exit import (
    ExitReason,
    Position as RulePosition,
    PositionTrailState,
    evaluate_exit,
    evaluate_exit_with_trail,
)

if TYPE_CHECKING:
    from src.executor.v2_strategy_adapter import AdapterDecision, V2StrategyAdapter

logger = logging.getLogger("autoresearchstock.executor")


@dataclass
class Signal:
    """A pending buy or sell signal waiting for execution."""

    code: str
    side: OrderSide
    price: int  # reference price from signal evaluation
    sector: str = ""
    stop_loss: int = 0
    created_at: date = field(default_factory=lambda: datetime.now(UTC).date())
    sell_ratio: float = 1.0
    is_tp1_partial: bool = False


class SignalQueue:
    """Holds pending signals between signal generation and execution."""

    def __init__(self) -> None:
        self._pending: dict[str, Signal] = {}  # code → signal

    def add(self, signal: Signal) -> None:
        """Add or replace a signal for a code."""
        self._pending[signal.code] = signal

    def get(self, code: str) -> Signal | None:
        return self._pending.get(code)

    def remove(self, code: str) -> Signal | None:
        return self._pending.pop(code, None)

    def all(self) -> list[Signal]:
        return list(self._pending.values())

    def clear(self) -> None:
        self._pending.clear()

    def __len__(self) -> int:
        return len(self._pending)


class ExecutionScheduler:
    """Orchestrates signal evaluation → queue → execution cycle.

    Usage:
        scheduler = ExecutionScheduler(portfolio_manager, broker)
        await scheduler.evaluate_and_queue(prices, universe)
        await scheduler.execute_queued(prices)
    """

    def __init__(
        self,
        portfolio: PortfolioManager,
        broker: BrokerAdapter,
        *,
        breaker: CircuitBreaker | None = None,
        order_store: OrderStore | None = None,
        stop_loss_pct: float = 0.03,
        tp1_sell_ratio: float | None = None,
        trail_atr_mult: float | None = None,
        tp1_require_net_profit: bool = False,
        tp1_cost_buffer_pct: float = 0.008,
        v2_adapter: V2StrategyAdapter | None = None,
        allow_real_trading: bool = False,
        account_type_override: str | None = None,
    ) -> None:
        if not (0.0 < stop_loss_pct < 1.0):
            raise ValueError(f"stop_loss_pct must be in (0, 1): {stop_loss_pct}")
        if tp1_sell_ratio is not None and not (0.0 < tp1_sell_ratio <= 1.0):
            raise ValueError(f"tp1_sell_ratio must be in (0, 1]: {tp1_sell_ratio}")
        if trail_atr_mult is not None and trail_atr_mult <= 0.0:
            raise ValueError(f"trail_atr_mult must be positive: {trail_atr_mult}")
        if trail_atr_mult is not None and (tp1_sell_ratio is None or tp1_sell_ratio == 1.0):
            raise ValueError(
                "trail_atr_mult requires tp1_sell_ratio in (0, 1)"
            )
        # P2C-02: 지연 import로 trading_engine 미설정 환경에서도 레거시 테스트 격리
        from src.core.settings import get_settings  # noqa: PLC0415

        eff_acct = (
            account_type_override
            if account_type_override is not None
            else get_settings().kis_account_type
        )
        if v2_adapter is not None or eff_acct.strip().lower() == "real":
            from src.executor.v2_strategy_adapter import (  # noqa: PLC0415
                enforce_real_account_safety,
            )

            enforce_real_account_safety(
                broker,
                using_v2_ssot_bridge=(v2_adapter is not None),
                strategy_fingerprint=(v2_adapter.fingerprint if v2_adapter is not None else ""),
                allow_real_trading=allow_real_trading,
                tp1_enabled=(tp1_sell_ratio is not None and tp1_sell_ratio < 1.0),
                order_store=order_store,
                account_type_override=eff_acct,
            )
        if tp1_sell_ratio is not None and tp1_sell_ratio < 1.0 and order_store is None:
            logger.warning(
                "tp1_sell_ratio=%.2f enabled without order_store; TP1/trail state will not persist across restarts",
                tp1_sell_ratio,
            )
        self._portfolio = portfolio
        self._broker = broker
        self._breaker = breaker
        self._order_store = order_store
        self._stop_loss_pct = stop_loss_pct
        self._tp1_sell_ratio = tp1_sell_ratio
        self._trail_atr_mult = trail_atr_mult
        self._tp1_require_net_profit = tp1_require_net_profit
        self._tp1_cost_buffer_pct = tp1_cost_buffer_pct
        self._v2_adapter = v2_adapter
        self._queue = SignalQueue()
        self._execution_log: list[OrderResult] = []
        self._rejected_log: list[OrderResult] = []
        self._attempts: dict[tuple[str, OrderSide], int] = {}

    # ── Signal evaluation (15:30 KST) ──────────────────────────────────

    async def evaluate_and_queue(
        self,
        prices: dict[str, pd.DataFrame],
        universe: dict[date, list[str]],
        target_date: date,
        sectors: dict[str, str] | None = None,
    ) -> int:
        """Evaluate entry/exit rules and queue signals.

        Uses the latest market close data to generate signals.
        Buy signals are queued for next-day open execution.

        Args:
            prices: {code: DataFrame} with DatetimeIndex OHLCV.
            universe: {date: [codes]} available stocks per date.
            target_date: The evaluation date (e.g., today after close).
            sectors: {code: sector_name} mapping.

        Returns:
            Number of signals queued.
        """
        self._queue.clear()
        self._attempts.clear()
        sectors = sectors or {}
        today_codes = universe.get(target_date, [])
        queued = 0

        # ── Generate exit signals from open positions ──
        positions = await self._broker.get_positions()
        for pos in positions:
            df = _get_price_df(prices, pos.code, target_date)
            if df is None or len(df) < 60:
                continue
            # OrderStore가 연결된 경우 영속 저장된 실제 진입일(entry_date)과 정규장 보유 봉 수를 사용한다.
            meta = (
                self._order_store.get_position_meta(pos.code)
                if self._order_store is not None
                else None
            )
            if self._order_store is not None and meta is None:
                logger.warning(
                    "Position meta missing for %s; defaulting entry_date to today (TIME_STOP reset)",
                    pos.code,
                )
            entry_dt = meta.entry_date if meta is not None else datetime.now(UTC).date()
            if isinstance(df.index, pd.DatetimeIndex):
                idx_norm = pd.to_datetime(df.index).tz_localize(None).normalize()
                bars_held = int((idx_norm > pd.Timestamp(entry_dt)).sum())
            else:
                bars_held = 0
            rule_pos = RulePosition(pos.code, entry_dt, pos.avg_price, pos.quantity)
            if self._tp1_sell_ratio is not None and self._tp1_sell_ratio < 1.0:
                init_state = (
                    PositionTrailState(
                        peak_close=meta.peak_close,
                        tp1_taken=meta.tp1_taken,
                        trail_level=meta.trail_level,
                        entry_atr_pct=meta.entry_atr_pct,
                    )
                    if meta is not None
                    else PositionTrailState()
                )
                exit_signal, next_state = evaluate_exit_with_trail(
                    rule_pos,
                    df,
                    init_state,
                    tp1_sell_ratio=self._tp1_sell_ratio,
                    trail_atr_mult=self._trail_atr_mult,
                    tp1_require_net_profit=self._tp1_require_net_profit,
                    tp1_cost_buffer_pct=self._tp1_cost_buffer_pct,
                    sl_pct=self._stop_loss_pct,
                    days_held=bars_held,
                    trading_bars_time_stop=True,
                )
                if self._order_store is not None:
                    # tp1_taken=True 영속 커밋은 execute_queued() 체결 확인 이후에 수행 (버그 3)
                    updated = self._order_store.update_position_trail_state(
                        pos.code,
                        peak_close=next_state.peak_close,
                        tp1_taken=init_state.tp1_taken,
                        trail_level=next_state.trail_level,
                        entry_atr_pct=next_state.entry_atr_pct,
                    )
                    if not updated:
                        logger.warning(
                            "Skipped trail state UPDATE for %s: position_meta row not found",
                            pos.code,
                        )
            else:
                exit_signal = evaluate_exit(
                    rule_pos,
                    df,
                    sl_pct=self._stop_loss_pct,
                    days_held=bars_held,
                    trading_bars_time_stop=True,
                )
            if exit_signal is not None:
                signal = Signal(
                    code=pos.code,
                    side=OrderSide.SELL,
                    price=exit_signal.exit_price,
                    sector=sectors.get(pos.code, ""),
                    sell_ratio=exit_signal.sell_ratio,
                    is_tp1_partial=(exit_signal.reason == ExitReason.TP1_PARTIAL),
                )
                self._queue.add(signal)
                queued += 1
                logger.info(
                    "Exit signal: %s @ %d (ratio=%.2f)",
                    pos.code,
                    exit_signal.exit_price,
                    exit_signal.sell_ratio,
                )

        # ── Generate entry signals from universe ──
        for code in today_codes:
            if code in {p.code for p in positions}:
                continue
            if self._queue.get(code) is not None:
                continue
            df = _get_price_df(prices, code, target_date)
            if df is None or len(df) < 60:
                continue

            result = evaluate_entry(df)
            if result == "BUY":
                close_price = int(df["close"].iloc[-1])
                stop_loss = int(close_price * (1.0 - self._stop_loss_pct))
                signal = Signal(
                    code=code,
                    side=OrderSide.BUY,
                    price=close_price,
                    sector=sectors.get(code, ""),
                    stop_loss=stop_loss,
                )
                self._queue.add(signal)
                queued += 1
                logger.info("Buy signal: %s @ %d", code, close_price)

        return queued

    # ── Signal execution (09:00 KST next day) ──────────────────────────

    async def execute_queued(
        self,
        *,
        account_state: AccountState | None = None,
        broker_health: BrokerHealth | None = None,
        max_attempts: int = 3,
        enable_stop_reprice: bool = False,
        stop_reprice_step_pct: float = 0.005,
        stop_reprice_max_attempts: int = 3,
    ) -> list[OrderResult]:
        """대기 신호를 매도 우선으로 실행한다 (서킷브레이커 check/trip 및 거부/재시도 분리)."""
        if (
            self._breaker is not None
            and account_state is not None
            and broker_health is not None
        ):
            halt = self._breaker.check(account_state, broker_health)
            if halt != HaltingReason.NONE:
                self._breaker.trip(halt, on_date=account_state.date)

        results: list[OrderResult] = []
        failed_statuses = (OrderStatusKind.REJECTED, OrderStatusKind.CANCELLED)

        def _handle_result(sig_code: str, sig_side: OrderSide, result: OrderResult | None) -> None:
            attempt_key = (sig_code, sig_side)
            if result is None:
                tries = self._attempts.get(attempt_key, 0) + 1
                self._attempts[attempt_key] = tries
                if tries >= max_attempts:
                    logger.warning(
                        "Dropping signal %s (%s) after %d unsuccessful attempts",
                        sig_code,
                        sig_side.value,
                        tries,
                    )
                    self._queue.remove(sig_code)
                    self._attempts.pop(attempt_key, None)
                return
            self._queue.remove(sig_code)
            self._attempts.pop(attempt_key, None)
            if result.status in failed_statuses:
                logger.warning(
                    "Order rejected/cancelled for %s: %s (%s)",
                    sig_code,
                    result.status.value,
                    result.message,
                )
                self._rejected_log.append(result)
                return
            results.append(result)

        # 매도 먼저 실행 (현금 확보)
        for sig in self._queue.all():
            if sig.side != OrderSide.SELL:
                continue
            result = await self._portfolio.exit(sig.code, sell_ratio=sig.sell_ratio)
            if (
                enable_stop_reprice
                and result is not None
                and result.status in (OrderStatusKind.PENDING, OrderStatusKind.PARTIAL)
                and result.order_id
            ):
                ref_price = result.price or sig.price
                if ref_price > 0 and result.quantity > 0:
                    retry_res = await cancel_and_reprice_sell(
                        self._broker,
                        order_id=result.order_id,
                        code=sig.code,
                        original_qty=result.quantity,
                        reference_price=ref_price,
                        step_discount_pct=stop_reprice_step_pct,
                        max_reprices=stop_reprice_max_attempts,
                    )
                    result = OrderResult(
                        order_id=retry_res.final_order_id,
                        code=sig.code,
                        side=OrderSide.SELL,
                        quantity=result.quantity,
                        price=retry_res.last_price,
                        status=OrderStatusKind.FILLED if retry_res.filled else result.status,
                        message=retry_res.reason,
                    )
            if (
                sig.is_tp1_partial
                and self._order_store is not None
                and result is not None
                and result.status in (OrderStatusKind.FILLED, OrderStatusKind.PARTIAL)
            ):
                meta = self._order_store.get_position_meta(sig.code)
                if meta is not None:
                    self._order_store.update_position_trail_state(
                        sig.code,
                        peak_close=meta.peak_close,
                        tp1_taken=True,
                        trail_level=meta.trail_level,
                        entry_atr_pct=meta.entry_atr_pct,
                    )
            _handle_result(sig.code, sig.side, result)

        # 매수 실행
        for sig in self._queue.all():
            if sig.side != OrderSide.BUY:
                continue
            if self._breaker is not None and self._breaker.triggered:
                logger.warning(
                    "buy skipped for %s: circuit breaker tripped (%s)",
                    sig.code,
                    self._breaker.last_reason.name,
                )
                self._queue.remove(sig.code)
                self._attempts.pop((sig.code, sig.side), None)
                continue
            if sig.price is None or sig.price <= 0:
                logger.warning("skip %s: non-positive price", sig.code)
                self._queue.remove(sig.code)
                self._attempts.pop((sig.code, sig.side), None)
                continue
            sector = sig.sector or "Unknown"
            result = await self._portfolio.enter(
                code=sig.code,
                sector=sector,
                entry_price=sig.price,
                stop_loss=sig.stop_loss,
            )
            _handle_result(sig.code, sig.side, result)

        self._execution_log.extend(results)
        if results:
            logger.info(
                "Executed %d signals: %d buys, %d sells",
                len(results),
                sum(1 for r in results if r.side == OrderSide.BUY),
                sum(1 for r in results if r.side == OrderSide.SELL),
            )
        return results

    async def submit_v2_decisions(  # noqa: PLR0913
        self,
        decisions: list[AdapterDecision],
        *,
        ts: datetime | None = None,
        sync_fill: bool = False,
        enable_stop_reprice: bool = False,
        poll_attempts: int = 3,
        wait_fn: Callable[[], Awaitable[None]] | None = None,
    ) -> list[object]:
        """V2 SSOT 어댑터 결정을 매도 우선·서킷브레이커 가드 하에 집행한다 (R-2C-04)."""
        if self._v2_adapter is None:
            raise RuntimeError("v2_adapter is not configured on ExecutionScheduler")
        sells = [d for d in decisions if d.action.value == "SELL"]
        buys = [d for d in decisions if d.action.value == "BUY"]
        outcomes: list[object] = []
        for dec in sells:
            out = await self._v2_adapter.submit_decision(
                dec,
                ts=ts,
                sync_fill=sync_fill,
                poll_attempts=poll_attempts,
                wait_fn=wait_fn,
                enable_stop_reprice=enable_stop_reprice,
            )
            if out is not None:
                outcomes.append(out)
        for dec in buys:
            if self._breaker is not None and self._breaker.triggered:
                logger.warning(
                    "V2 buy skipped for %s: circuit breaker tripped (%s)",
                    dec.symbol,
                    self._breaker.last_reason.name,
                )
                continue
            out = await self._v2_adapter.submit_decision(
                dec,
                ts=ts,
                sync_fill=sync_fill,
                poll_attempts=poll_attempts,
                wait_fn=wait_fn,
                enable_stop_reprice=enable_stop_reprice,
            )
            if out is not None:
                outcomes.append(out)
        return outcomes

    @property
    def queue(self) -> SignalQueue:
        return self._queue

    @property
    def execution_log(self) -> list[OrderResult]:
        return self._execution_log

    @property
    def rejected_log(self) -> list[OrderResult]:
        return self._rejected_log


def _get_price_df(
    prices: dict[str, pd.DataFrame], code: str, cutoff: date
) -> pd.DataFrame | None:
    """Get price data up to (and including) cutoff date."""
    df = prices.get(code)
    if df is None:
        return None
    cutoff_ts = pd.Timestamp(cutoff)
    return df.loc[df.index <= cutoff_ts]
