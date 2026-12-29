"""V2 SSOT 실전/페이퍼 일일 운용 오케스트레이터 (Phase L3)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import cast

import pandas as pd
from trading_engine.common import Side
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.live_bridge import LiveOrderOutcome, LiveOrderStatus
from trading_engine.features.engine import FeatureEngine
from trading_engine.portfolio.position import Position as EnginePosition
from trading_engine.strategy.models import MarketState, SignalAction
from trading_engine.strategy.universe_selector import (
    FundamentalSnapshot,
    InstrumentMetadata,
    SelectorPanelCache,
)
from trading_engine.strategy_def.schemas import StrategyDefinition

from src.broker.base import BrokerAdapter, OrderSide, Position, Quote
from src.executor.circuit_breaker import CircuitBreaker
from src.executor.kill_switch import KillSwitch
from src.executor.market_data_feed import LocalCacheMarketDataFeed
from src.executor.order_store import OrderStore, StoredV2Decision
from src.executor.reconciler import Reconciler
from src.executor.v2_strategy_adapter import (
    AdapterDecision,
    BatchEvalRequest,
    SymbolEvalInput,
    V2StrategyAdapter,
    canonical_entry_timestamp,
    is_krx_trading_day,
)

logger = logging.getLogger("autoresearchstock.executor.live_runner")

Notifier = Callable[[str], bool]
QuoteFetcher = Callable[[str], Awaitable[Quote]]
OrderableCashFetcher = Callable[[str, int], Awaitable[int]]
WaitFn = Callable[[], Awaitable[None]]

_CLOSE_TIME = time(15, 45)
_OPEN_TIME = time(9, 0)


@dataclass(frozen=True)
class LiveRunnerConfig:
    """일일 실행 러너 설정값."""

    benchmark_symbol: str = "102110"
    enable_fast_reclaim: bool = True
    max_stale_decision_days: int = 7
    poll_attempts: int = 3
    enable_stop_reprice: bool = True
    force_non_trading_day: bool = False


@dataclass(frozen=True)
class ClosePhaseReport:
    """장마감(15:45) 평가 및 대기 큐 적재 결과 요약."""

    as_of: date
    status: str
    queued_sells: int = 0
    queued_buys: int = 0
    market_state: str = "UNKNOWN"
    reconcile_allow_new_buy: bool = False
    stale_symbols: tuple[str, ...] = ()
    detail: str = ""


@dataclass(frozen=True)
class OpenPhaseReport:
    """장개시(09:00) 시가 집행 결과 요약."""

    trade_date: date
    status: str
    emergency_stop_count: int = 0
    submitted_sells: int = 0
    submitted_buys: int = 0
    skipped_buys: int = 0
    skipped_reasons: dict[str, str] = field(default_factory=dict)
    reconcile_allow_new_buy: bool = False
    detail: str = ""


def _row_to_feature_dict(row: pd.Series) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, val in row.items():
        if key in ("timestamp", "symbol"):
            continue
        if pd.isna(val):
            out[str(key)] = None
        else:
            out[str(key)] = float(val) if isinstance(val, (int, float)) else val
    return out


def _opt_float_val(features: Mapping[str, object], key: str) -> float | None:
    raw = features.get(key)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    return None


def _decision_to_stored(decision: AdapterDecision, created_at: datetime) -> StoredV2Decision:
    assert decision.intent is not None
    side = OrderSide.SELL if decision.intent.side == Side.SELL else OrderSide.BUY
    return StoredV2Decision(
        intent_order_id=decision.intent.order_id,
        symbol=decision.symbol,
        as_of=decision.as_of,
        side=side,
        quantity=int(decision.intent.quantity),
        reference_price=int(decision.reference_price),
        reason=decision.reason,
        market_state=decision.market_state.name,
        sell_ratio=decision.sell_ratio,
        is_tp1_partial=decision.is_tp1_partial,
        triggers_stop_lockout=decision.triggers_stop_lockout,
        sector=decision.sector,
        entry_atr_pct=decision.entry_atr_pct,
        created_at=created_at,
    )


def _stored_to_decision(stored: StoredV2Decision) -> AdapterDecision:
    side = Side.SELL if stored.side == OrderSide.SELL else Side.BUY
    action = SignalAction.SELL if side == Side.SELL else SignalAction.BUY
    state = (
        MarketState[stored.market_state]
        if stored.market_state in MarketState.__members__
        else MarketState.UNKNOWN
    )
    intent = OrderIntent(
        order_id=stored.intent_order_id,
        symbol=stored.symbol,
        side=side,
        quantity=Decimal(stored.quantity),
        created_at=stored.created_at,
    )
    return AdapterDecision(
        symbol=stored.symbol,
        as_of=stored.as_of,
        action=action,
        reason=stored.reason,
        market_state=state,
        intent=intent,
        sell_ratio=stored.sell_ratio,
        is_tp1_partial=stored.is_tp1_partial,
        triggers_stop_lockout=stored.triggers_stop_lockout,
        reference_price=Decimal(stored.reference_price),
        sector=stored.sector,
        entry_atr_pct=stored.entry_atr_pct,
    )


class LiveDailyRunner:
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

    def _build_close_decisions(  # noqa: PLR0913
        self,
        *,
        ts: datetime,
        bars: dict[str, pd.DataFrame],
        features: dict[str, pd.DataFrame],
        market_state: MarketState,
        forced_reduce_pct: float,
        exposure_scale: float,
        positions: list[Position],
        equity: Decimal,
        cash: Decimal,
        allow_new_buy: bool,
    ) -> list[AdapterDecision]:
        cache = SelectorPanelCache.from_frames(bars, features)
        selection = self._adapter.select_universe(
            ts,
            cache=cache,
            metadata=self._metadata,
            fundamentals=self._fundamentals,
        )
        pos_map = {p.code: p for p in positions if p.quantity > 0}
        if self._def.strategy_kind == "quality_uptrend_rebalance":
            eng_positions: list[EnginePosition] = []
            atr_map: dict[str, float | None] = {}
            adtv_map: dict[str, Decimal | None] = {}
            for sym, fdf in features.items():
                row = fdf.iloc[-1]
                feat = _row_to_feature_dict(row)
                atr_map[sym] = _opt_float_val(feat, "atr_pct")
                adtv_val = _opt_float_val(feat, "adtv_20")
                adtv_map[sym] = Decimal(str(adtv_val)) if adtv_val is not None else None
            for p in positions:
                if p.quantity <= 0:
                    continue
                cur_px = p.current_price if p.current_price else p.avg_price
                meta = self._store.get_position_meta(p.code)
                entry_ts = canonical_entry_timestamp(meta.entry_date) if meta is not None else None
                eng_positions.append(
                    EnginePosition(
                        symbol=p.code,
                        quantity=Decimal(p.quantity),
                        average_entry_price=Decimal(p.avg_price),
                        current_price=Decimal(cur_px),
                        entry_timestamp=entry_ts,
                    )
                )

            def _get_bar(sym: str, bar_ts: datetime) -> ExecutionBar:
                bdf = bars.get(sym)
                if bdf is None or bdf.empty:
                    return ExecutionBar(
                        symbol=sym,
                        timestamp=bar_ts,
                        open=Decimal("0"),
                        high=Decimal("0"),
                        low=Decimal("0"),
                        close=Decimal("0"),
                        volume=Decimal("0"),
                    )
                r = bdf.iloc[-1]
                return ExecutionBar(
                    timestamp=bar_ts,
                    symbol=sym,
                    open=Decimal(str(r["open"])),
                    high=Decimal(str(r["high"])),
                    low=Decimal(str(r["low"])),
                    close=Decimal(str(r["close"])),
                    volume=Decimal(str(r["volume"])),
                )

            return self._adapter.evaluate_rebalance(
                ts=ts,
                selection=selection,
                market_state=market_state,
                forced_reduce_pct=forced_reduce_pct,
                exposure_scale=exposure_scale,
                allow_new_entry=allow_new_buy and forced_reduce_pct < 1.0,
                equity=equity,
                cash=cash,
                positions=eng_positions,
                get_bar=_get_bar,
                allow_new_buy=allow_new_buy,
                adtv_map=adtv_map,
                sector_map=self._sector_map,
                atr_map=atr_map,
            )

        items: dict[str, SymbolEvalInput] = {}
        sec_exp: dict[str, Decimal] = {}
        sec_cnt: dict[str, int] = {}
        total_exp = Decimal("0")
        for sym, fdf in features.items():
            bdf = bars.get(sym)
            if bdf is None or bdf.empty or fdf.empty:
                continue
            last_b = bdf.iloc[-1]
            feat = _row_to_feature_dict(fdf.iloc[-1])
            cur_px_f = float(last_b["close"])
            feat["close"] = cur_px_f
            pos = pos_map.get(sym)
            meta = self._store.get_position_meta(sym) if pos is not None else None
            sector = (
                meta.sector
                if (meta is not None and meta.sector)
                else self._sector_map.get(sym, "")
            )
            if pos is not None:
                val = Decimal(pos.quantity) * Decimal(str(round(cur_px_f)))
                total_exp += val
                sec_key = sector.strip() or "UNKNOWN"
                sec_exp[sec_key] = sec_exp.get(sec_key, Decimal("0")) + val
                sec_cnt[sec_key] = sec_cnt.get(sec_key, 0) + 1
            bars_held = (
                int((bdf["timestamp"].dt.date > meta.entry_date).sum())
                if meta is not None
                else 0
            )
            items[sym] = SymbolEvalInput(
                symbol=sym,
                features=feat,
                current_price=cur_px_f,
                position_qty=Decimal(pos.quantity) if pos is not None else Decimal("0"),
                entry_price=float(pos.avg_price) if pos is not None else 0.0,
                entry_timestamp=(
                    canonical_entry_timestamp(meta.entry_date) if meta is not None else None
                ),
                bars_since_entry=bars_held,
                adtv_20=_opt_float_val(feat, "adtv_20"),
                atr_pct=_opt_float_val(feat, "atr_pct"),
                sector=sector,
            )

        ranked = (
            list(selection.ranked_symbols)
            if selection.ranked_symbols
            else sorted(sym for sym, it in items.items() if it.position_qty <= 0)
        )
        return self._adapter.evaluate_batch(
            BatchEvalRequest(
                ts=ts,
                market_state=market_state,
                forced_reduce_pct=forced_reduce_pct,
                exposure_scale=exposure_scale,
                equity=equity,
                cash=cash,
                current_total_exposure=total_exp,
                ranked_symbols=ranked,
                items=items,
                allow_new_buy=allow_new_buy,
                position_count=len(pos_map),
                sector_exposures=sec_exp,
                sector_counts=sec_cnt,
            )
        )

    async def run_close_phase(self, as_of: date) -> ClosePhaseReport:
        """장마감(15:45) 확정 일봉 기반 평가 후 영속 대기 큐에 적재한다."""
        if not self._cfg.force_non_trading_day and not is_krx_trading_day(as_of):
            return ClosePhaseReport(as_of=as_of, status="SKIPPED_HOLIDAY")

        ks_active, ks_reason = self._kill_switch.is_active()
        if ks_active:
            await self._kill_switch.enforce(self._broker)
            self._notify(f"[CLOSE {as_of}] KillSwitch 활성 — 평가 중단: {ks_reason}")
            return ClosePhaseReport(
                as_of=as_of, status="HALTED_KILL_SWITCH", detail=ks_reason
            )

        recon = await self._reconciler.reconcile()
        balance = await self._broker.get_balance()
        positions = await self._broker.get_positions()
        warmup = max(120, self._def.universe.min_history_bars)
        bars = self._feed.load_daily_bars(as_of=as_of, warmup_bars=warmup)
        bench = self._feed.load_benchmark_bars(as_of=as_of, symbol=self._cfg.benchmark_symbol)
        req_syms = [p.code for p in positions if p.quantity > 0]
        is_fresh, stale = self._feed.verify_freshness(
            bars,
            bench,
            as_of=as_of,
            required_symbols=req_syms,
            benchmark_symbol=self._cfg.benchmark_symbol,
        )
        if not is_fresh:
            msg = f"[CLOSE {as_of}] 일봉 stale 감지 — 큐 미갱신(fail-closed): {','.join(stale)}"
            logger.warning(msg)
            self._notify(msg)
            return ClosePhaseReport(
                as_of=as_of,
                status="HALTED_STALE_DATA",
                reconcile_allow_new_buy=recon.allow_new_buy,
                stale_symbols=tuple(stale),
                detail="stale_data",
            )

        fe = FeatureEngine()
        features = {sym: fe.compute(df) for sym, df in bars.items()}
        bench_idx = bench.set_index("timestamp")
        _eng_reg, mkt_state, exp_scale, forced_reduce = self._adapter.evaluate_regime(
            bench_idx,
            as_of,
            enable_fast_reclaim=self._cfg.enable_fast_reclaim,
        )
        allow_new_buy = recon.allow_new_buy and (not self._breaker.triggered)
        ts = datetime.combine(as_of, _CLOSE_TIME, tzinfo=UTC)
        decisions = self._build_close_decisions(
            ts=ts,
            bars=bars,
            features=features,
            market_state=mkt_state,
            forced_reduce_pct=forced_reduce,
            exposure_scale=exp_scale,
            positions=positions,
            equity=Decimal(balance.total_value_krw),
            cash=Decimal(balance.available_krw),
            allow_new_buy=allow_new_buy,
        )

        self._store.clear_v2_decisions()
        queued_sells = 0
        queued_buys = 0
        for dec in decisions:
            if dec.intent is None:
                continue
            self._store.upsert_v2_decision(_decision_to_stored(dec, ts))
            if dec.action == SignalAction.SELL:
                queued_sells += 1
            elif dec.action == SignalAction.BUY:
                queued_buys += 1

        self._notify(
            f"[CLOSE {as_of}] 평가 완료: regime={mkt_state.name}, "
            f"SELL={queued_sells}, BUY={queued_buys}, allow_buy={allow_new_buy}"
        )
        return ClosePhaseReport(
            as_of=as_of,
            status="OK",
            queued_sells=queued_sells,
            queued_buys=queued_buys,
            market_state=mkt_state.name,
            reconcile_allow_new_buy=recon.allow_new_buy,
        )

    def _load_fresh_queued_decisions(
        self, trade_date: date
    ) -> tuple[list[AdapterDecision], list[AdapterDecision]]:
        sells: list[AdapterDecision] = []
        buys: list[AdapterDecision] = []
        for stored in self._store.list_v2_decisions():
            age_days = (trade_date - stored.as_of).days
            if age_days < 0 or age_days > self._cfg.max_stale_decision_days:
                logger.warning(
                    "Dropping stale/future queued decision: %s %s (as_of=%s)",
                    stored.symbol,
                    stored.side.value,
                    stored.as_of,
                )
                self._store.remove_v2_decision(stored.symbol, stored.side)
                continue
            dec = _stored_to_decision(stored)
            if dec.action == SignalAction.SELL:
                sells.append(dec)
            elif dec.action == SignalAction.BUY:
                buys.append(dec)
        return sells, buys

    async def _submit_open_sells(
        self,
        *,
        sells: list[AdapterDecision],
        quotes: Mapping[str, Quote],
        queued_sell_symbols: set[str],
        ts: datetime,
    ) -> int:
        submitted = 0
        for dec in sells:
            target = dec
            quote = quotes.get(dec.symbol)
            if quote is not None:
                adj, warn = self._adapter.adjust_decision_for_open_quote(dec, quote)
                if warn:
                    logger.warning("Open SELL warning for %s: %s", dec.symbol, warn)
                if adj is not None:
                    target = adj
            out = await self._adapter.submit_decision(
                target,
                ts=ts,
                sync_fill=True,
                poll_attempts=self._cfg.poll_attempts,
                wait_fn=self._wait_fn,
                enable_stop_reprice=self._cfg.enable_stop_reprice,
            )
            if out is not None and out.status != LiveOrderStatus.SKIPPED_ZERO_QTY:
                submitted += 1
            if dec.symbol in queued_sell_symbols:
                self._store.remove_v2_decision(dec.symbol, OrderSide.SELL)
        return submitted

    async def _submit_open_buys(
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
        for dec in buys:
            ks_active, _ks_r = self._kill_switch.is_active()
            if ks_active or self._breaker.triggered:
                reasons[dec.symbol] = "safety_gate_blocked"
                skipped += 1
                self._store.remove_v2_decision(dec.symbol, OrderSide.BUY)
                continue
            quote = quotes.get(dec.symbol)
            ref_px = (
                quote.open_price
                if (quote is not None and quote.open_price > 0)
                else int(dec.reference_price)
            )
            if remaining_cash is None:
                remaining_cash = await self._fetch_orderable_cash(
                    dec.symbol, max(1, ref_px), fallback_cash
                )
            target = dec
            if quote is not None:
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
            out: LiveOrderOutcome | None = await self._adapter.submit_decision(
                target,
                ts=ts,
                sync_fill=True,
                poll_attempts=self._cfg.poll_attempts,
                wait_fn=self._wait_fn,
            )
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

        balance = await self._broker.get_balance()
        positions = await self._broker.get_positions()
        self._adapter.set_start_of_day_equity(Decimal(balance.total_value_krw))
        recon = await self._reconciler.reconcile()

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
        ts = datetime.combine(trade_date, _OPEN_TIME, tzinfo=UTC)
        submitted_sells = await self._submit_open_sells(
            sells=em_sells + kept_queued_sells,
            quotes=quotes,
            queued_sell_symbols=queued_sell_syms,
            ts=ts,
        )

        ks_after, _ks_r = self._kill_switch.is_active()
        allow_buy = recon.allow_new_buy and (not self._breaker.triggered) and (not ks_after)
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
