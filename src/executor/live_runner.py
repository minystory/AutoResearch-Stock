"""V2 SSOT 실전/페이퍼 일일 운용 오케스트레이터 (Phase L3)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import cast

import httpx
import pandas as pd
from trading_engine.strategy.models import SignalAction
from trading_engine.strategy.universe_selector import (
    FundamentalSnapshot,
    InstrumentMetadata,
)
from trading_engine.strategy_def.schemas import StrategyDefinition

from src.broker.base import Balance, BrokerAdapter, Position, Quote
from src.broker.kis.broker import KISBroker
from src.broker.kis.client import KISApiError
from src.executor.adapter_types import AdapterDecision
from src.executor.circuit_breaker import (
    AccountState,
    BrokerHealth,
    CircuitBreaker,
    HaltingReason,
)
from src.executor.kill_switch import KillSwitch
from src.executor.live_close_phase import _CLOSE_TIME, ClosePhaseMixin
from src.executor.live_open_phase import _OPEN_TIME, OpenPhaseMixin
from src.executor.live_runner_helpers import (
    _compute_causal_breadth60,
    _count_krx_trading_days_between,
    _decision_to_stored,
    _opt_float_val,
    _row_to_feature_dict,
    _stored_to_decision,
)
from src.executor.live_runner_types import ClosePhaseReport, OpenPhaseReport
from src.executor.market_data_feed import LocalCacheMarketDataFeed
from src.executor.order_store import OrderStore
from src.executor.reconciler import Reconciler
from src.executor.v2_strategy_adapter import V2StrategyAdapter

logger = logging.getLogger("autoresearchstock.executor.live_runner")

__all__ = [
    "_CLOSE_TIME",
    "_OPEN_TIME",
    "Breadth60Provider",
    "ClosePhaseMixin",
    "ClosePhaseReport",
    "LiveDailyRunner",
    "LiveRunnerConfig",
    "Notifier",
    "OpenPhaseMixin",
    "OpenPhaseReport",
    "OrderableCashFetcher",
    "QuoteFetcher",
    "WaitFn",
    "_compute_causal_breadth60",
    "_count_krx_trading_days_between",
    "_decision_to_stored",
    "_opt_float_val",
    "_row_to_feature_dict",
    "_stored_to_decision",
]

Notifier = Callable[[str], bool]
QuoteFetcher = Callable[[str], Awaitable[Quote]]
OrderableCashFetcher = Callable[[str, int], Awaitable[int]]
WaitFn = Callable[[], Awaitable[None]]
Breadth60Provider = Callable[[date, pd.DatetimeIndex], pd.Series | None]


@dataclass(frozen=True)
class LiveRunnerConfig:
    """일일 실행 러너 설정값."""

    benchmark_symbol: str = "102110"
    enable_fast_reclaim: bool = True
    enable_breadth60: bool = True
    # 직전 KRX 거래일 기준 허용 큐 경과일(주말·연휴=1거래일 허용, 마감 실패 반복=폐기).
    max_stale_decision_days: int = 1
    poll_attempts: int = 3
    enable_stop_reprice: bool = True
    force_non_trading_day: bool = False
    # Tier 3 TOTAL_LOSS_LIMIT 판정 시 미실현 평가손익 포함 여부(기본 False=실현손익만).
    total_loss_includes_unrealized: bool = False


class LiveDailyRunner(ClosePhaseMixin, OpenPhaseMixin):
    """15:45 장마감 평가·영속 큐 적재 및 09:00 시가 집행 오케스트레이터."""

    def __init__(  # noqa: PLR0913
        self,
        *,
        definition: StrategyDefinition,
        adapter: V2StrategyAdapter,
        broker: BrokerAdapter,
        order_store: OrderStore,
        data_feed: LocalCacheMarketDataFeed,
        reconciler: Reconciler,
        kill_switch: KillSwitch,
        breaker: CircuitBreaker,
        notifier: Notifier | None = None,
        config: LiveRunnerConfig | None = None,
        quote_fetcher: QuoteFetcher | None = None,
        orderable_cash_fetcher: OrderableCashFetcher | None = None,
        sector_map: Mapping[str, str] | None = None,
        metadata: Mapping[str, InstrumentMetadata] | None = None,
        fundamentals: Mapping[str, FundamentalSnapshot] | None = None,
        wait_fn: WaitFn | None = None,
        breadth_60_provider: Breadth60Provider | None = None,
    ) -> None:
        self._def = definition
        self._adapter = adapter
        self._broker = broker
        self._store = order_store
        self._feed = data_feed
        self._reconciler = reconciler
        self._kill_switch = kill_switch
        self._breaker = breaker
        self._notifier = notifier
        self._cfg = config if config is not None else LiveRunnerConfig()
        self._quote_fetcher = quote_fetcher
        self._orderable_cash_fetcher = orderable_cash_fetcher
        self._sector_map = sector_map if sector_map is not None else {}
        self._metadata = metadata
        self._fundamentals = fundamentals
        self._wait_fn = wait_fn
        self._breadth_60_provider = breadth_60_provider

    def _notify(self, message: str) -> None:
        if self._notifier is None:
            return
        try:
            self._notifier(message)
        except Exception:
            logger.exception("LiveDailyRunner notifier failed")

    async def _fetch_quote(self, symbol: str) -> Quote | None:
        try:
            if self._quote_fetcher is not None:
                return await self._quote_fetcher(symbol)
            quote_fn = getattr(self._broker, "get_quote", None)
            if callable(quote_fn):
                return cast(Quote, await quote_fn(symbol))
        except Exception:
            logger.exception("Failed to fetch open quote for %s", symbol)
        return None

    async def _fetch_orderable_cash(
        self,
        symbol: str,
        price: int,
        fallback_cash: int,
    ) -> int:
        try:
            if self._orderable_cash_fetcher is not None:
                return int(await self._orderable_cash_fetcher(symbol, price))
            cash_fn = getattr(self._broker, "get_orderable_cash", None)
            if callable(cash_fn):
                return int(await cash_fn(symbol, price))
        except Exception:
            logger.exception("Failed to fetch orderable cash for %s; using fallback", symbol)
        return max(0, fallback_cash)

    async def _fetch_broker_snapshot(self, day: date) -> tuple[Balance, list[Position]] | None:
        """잔고·포지션을 조회하고 통신 예외 시 서킷브레이커 발동 후 None을 반환한다."""
        try:
            if isinstance(self._broker, KISBroker):
                return await self._broker.get_balance_and_positions()
            balance = await self._broker.get_balance()
            positions = await self._broker.get_positions()
            return balance, positions
        except (KISApiError, httpx.HTTPError, OSError) as exc:
            logger.exception("Broker balance/position sync failed on %s", day)
            self._breaker.trip(HaltingReason.BALANCE_SYNC_FAILURE, on_date=day)
            self._notify(
                f"[RUNNER {day}] 브로커 잔고 동기화 실패 — 신규 매수 차단: {type(exc).__name__}"
            )
            return None

    def _evaluate_circuit_breaker(self, *, day: date, total_value_krw: int) -> None:
        self._breaker.rollover_day(day)
        if total_value_krw <= 0:
            return
        init_raw = self._store.get_runtime_state("initial_capital")
        initial_capital = int(init_raw) if (init_raw and init_raw.isdigit()) else 0
        if initial_capital <= 0:
            initial_capital = total_value_krw
            self._store.set_runtime_state("initial_capital", str(initial_capital))

        start_date_raw = self._store.get_runtime_state("daily_start_date")
        start_cap_raw = self._store.get_runtime_state("daily_start_capital")
        daily_start_cap = int(start_cap_raw) if (start_cap_raw and start_cap_raw.isdigit()) else 0
        if start_date_raw != day.isoformat() or daily_start_cap <= 0:
            daily_start_cap = total_value_krw
            self._store.set_runtime_state("daily_start_date", day.isoformat())
            self._store.set_runtime_state("daily_start_capital", str(daily_start_cap))

        if self._cfg.total_loss_includes_unrealized:
            total_realized_loss = min(0, total_value_krw - initial_capital)
        else:
            total_realized_loss = min(0, self._store.get_total_realized_pnl())

        account = AccountState(
            date=day,
            capital=daily_start_cap,
            daily_pnl=total_value_krw - daily_start_cap,
            total_realized_loss=total_realized_loss,
            total_capital=initial_capital,
        )
        reason = self._breaker.check(account, BrokerHealth())
        if reason != HaltingReason.NONE:
            self._breaker.trip(reason, on_date=day)
            self._notify(f"[CIRCUIT BREAKER {day}] {reason.name} 발동 — 신규 매수 차단")

    def _update_peak_and_drawdown(self, equity: Decimal) -> tuple[Decimal, Decimal]:
        raw = self._store.get_runtime_state("peak_equity")
        try:
            prev_peak = Decimal(raw) if raw is not None else Decimal("0")
        except ArithmeticError:
            prev_peak = Decimal("0")
        peak = max(prev_peak, equity)
        if peak > prev_peak and peak > 0:
            self._store.set_runtime_state("peak_equity", str(peak))
        dd = (peak - equity) / peak if peak > 0 else Decimal("0")
        return peak, dd

    def _load_fresh_queued_decisions(
        self, trade_date: date
    ) -> tuple[list[AdapterDecision], list[AdapterDecision]]:
        sells: list[AdapterDecision] = []
        buys: list[AdapterDecision] = []
        dropped = 0
        for stored in self._store.list_v2_decisions():
            if stored.as_of >= trade_date:
                is_stale = True
                trading_days = -1
            else:
                trading_days = _count_krx_trading_days_between(stored.as_of, trade_date)
                is_stale = trading_days > self._cfg.max_stale_decision_days
            if is_stale:
                logger.warning(
                    "Dropping stale/future queued decision: %s %s (as_of=%s, trading_days=%d)",
                    stored.symbol,
                    stored.side.value,
                    stored.as_of,
                    trading_days,
                )
                self._store.remove_v2_decision(stored.symbol, stored.side)
                dropped += 1
                continue
            dec = _stored_to_decision(stored)
            if dec.action == SignalAction.SELL:
                sells.append(dec)
            elif dec.action == SignalAction.BUY:
                buys.append(dec)
        if dropped > 0:
            self._notify(
                f"[OPEN {trade_date}] 만료/미래 대기 결정 {dropped}건 폐기 "
                f"(허용={self._cfg.max_stale_decision_days}거래일)"
            )
        return sells, buys
