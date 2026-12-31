"""V2 SSOT 실전/페이퍼 일일 운용 오케스트레이터 (Phase L3)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import cast

import httpx
import numpy as np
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

from src.broker.base import Balance, BrokerAdapter, OrderSide, Position, Quote
from src.broker.kis.broker import KISBroker
from src.broker.kis.client import KISApiError
from src.executor.circuit_breaker import (
    AccountState,
    BrokerHealth,
    CircuitBreaker,
    HaltingReason,
)
from src.executor.kill_switch import KillSwitch
from src.executor.market_data_feed import LocalCacheMarketDataFeed, is_halted_latest_bar
from src.executor.order_store import OrderStore, StoredV2Decision
from src.executor.reconciler import Reconciler
from src.executor.v2_strategy_adapter import (
    AdapterDecision,
    BatchEvalRequest,
    SymbolEvalInput,
    V2StrategyAdapter,
    canonical_entry_timestamp,
    is_krx_trading_day,
    map_engine_regime_to_market_state,
)

logger = logging.getLogger("autoresearchstock.executor.live_runner")

Notifier = Callable[[str], bool]
QuoteFetcher = Callable[[str], Awaitable[Quote]]
OrderableCashFetcher = Callable[[str, int], Awaitable[int]]
WaitFn = Callable[[], Awaitable[None]]
Breadth60Provider = Callable[[date, pd.DatetimeIndex], pd.Series | None]

_CLOSE_TIME = time(15, 45)
_OPEN_TIME = time(9, 0)


@dataclass(frozen=True)
class LiveRunnerConfig:
    """일일 실행 러너 설정값."""

    benchmark_symbol: str = "102110"
    enable_fast_reclaim: bool = True
    enable_breadth60: bool = True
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


def _compute_causal_breadth60(
    bars: Mapping[str, pd.DataFrame],
    calendar: pd.DatetimeIndex,
    ma_window: int = 60,
    *,
    exclude_symbols: AbstractSet[str] = frozenset(),
) -> pd.Series:
    """당일 확정 일봉만으로 close>MA60 비율(breadth_60)을 인과적으로 계산한다."""
    if len(calendar) == 0:
        return pd.Series(dtype=float)
    total_counts = np.zeros(len(calendar), dtype=np.int64)
    above_counts = np.zeros(len(calendar), dtype=np.int64)
    cal_pos = {pd.Timestamp(ts).tz_localize(None).normalize(): i for i, ts in enumerate(calendar)}

    for sym, df in bars.items():
        if sym in exclude_symbols:
            continue
        if df.empty or "close" not in df.columns or "timestamp" not in df.columns:
            continue
        close = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=float)
        ts_norm = pd.to_datetime(df["timestamp"]).dt.tz_localize(None).dt.normalize().to_numpy()
        ma60 = pd.Series(close).rolling(ma_window, min_periods=ma_window).mean().to_numpy(float)
        valid = (close > 0.0) & np.isfinite(close) & np.isfinite(ma60)
        for i in np.flatnonzero(valid):
            pos = cal_pos.get(pd.Timestamp(ts_norm[i]))
            if pos is None:
                continue
            total_counts[pos] += 1
            if close[i] > ma60[i]:
                above_counts[pos] += 1

    ratios = np.where(total_counts > 0, above_counts / np.maximum(1, total_counts), np.nan)
    return pd.Series(ratios, index=calendar, dtype=float)


def _count_krx_trading_days_between(start: date, end: date) -> int:
    """start < d <= end 구간 내 KRX 거래일 수를 반환한다."""
    if end <= start:
        return 0
    count = 0
    cur = start + timedelta(days=1)
    while cur <= end:
        if is_krx_trading_day(cur):
            count += 1
        cur += timedelta(days=1)
    return count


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

        account = AccountState(
            date=day,
            capital=daily_start_cap,
            daily_pnl=total_value_krw - daily_start_cap,
            total_realized_loss=min(0, total_value_krw - initial_capital),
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

    def _build_symbol_eval_items(
        self,
        *,
        bars: dict[str, pd.DataFrame],
        features: dict[str, pd.DataFrame],
        pos_map: Mapping[str, Position],
        halted_held: set[str],
    ) -> tuple[dict[str, SymbolEvalInput], dict[str, Decimal], dict[str, int], Decimal]:
        items: dict[str, SymbolEvalInput] = {}
        sec_exp: dict[str, Decimal] = {}
        sec_cnt: dict[str, int] = {}
        total_exp = Decimal("0")
        counted_positions: set[str] = set()
        for sym, fdf in features.items():
            bdf = bars.get(sym)
            if bdf is None or bdf.empty or fdf.empty:
                continue
            last_b = bdf.iloc[-1]
            cur_px_f = float(last_b["close"])
            pos = pos_map.get(sym)
            meta = self._store.get_position_meta(sym) if pos is not None else None
            sector = (
                meta.sector
                if (meta is not None and meta.sector)
                else self._sector_map.get(sym, "")
            )
            if pos is not None:
                eval_px = (
                    cur_px_f
                    if cur_px_f > 0.0
                    else float(pos.current_price or pos.avg_price or 0)
                )
                val = Decimal(pos.quantity) * Decimal(str(round(eval_px)))
                total_exp += val
                sec_key = sector.strip() or "UNKNOWN"
                sec_exp[sec_key] = sec_exp.get(sec_key, Decimal("0")) + val
                sec_cnt[sec_key] = sec_cnt.get(sec_key, 0) + 1
                counted_positions.add(sym)
            if sym in halted_held:
                continue
            feat = self._adapter.build_symbol_feature_dict(
                fdf,
                close_price=cur_px_f,
                entry_atr_pct=meta.entry_atr_pct if meta is not None else None,
            )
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
        for sym, pos in pos_map.items():
            if sym in counted_positions or pos.quantity <= 0:
                continue
            meta = self._store.get_position_meta(sym)
            sector = (
                meta.sector
                if (meta is not None and meta.sector)
                else self._sector_map.get(sym, "")
            )
            eval_px = float(pos.current_price or pos.avg_price or 0)
            val = Decimal(pos.quantity) * Decimal(str(round(eval_px)))
            total_exp += val
            sec_key = sector.strip() or "UNKNOWN"
            sec_exp[sec_key] = sec_exp.get(sec_key, Decimal("0")) + val
            sec_cnt[sec_key] = sec_cnt.get(sec_key, 0) + 1
        return items, sec_exp, sec_cnt, total_exp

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
        halted_held: set[str] | None = None,
    ) -> list[AdapterDecision]:
        halted = halted_held if halted_held is not None else set()
        peak_equity, drawdown = self._update_peak_and_drawdown(equity)
        cache = SelectorPanelCache.from_frames(bars, features)
        selection = self._adapter.select_universe(
            ts,
            cache=cache,
            metadata=self._metadata,
            fundamentals=self._fundamentals,
        )
        pos_map = {p.code: p for p in positions if p.quantity > 0}
        items, sec_exp, sec_cnt, total_exp = self._build_symbol_eval_items(
            bars=bars, features=features, pos_map=pos_map, halted_held=halted
        )

        if self._def.strategy_kind == "quality_uptrend_rebalance":
            cadence = self._def.rebalance.cadence_bars
            last_reb_raw = self._store.get_runtime_state("last_rebalance_date")
            reb_due = True
            if last_reb_raw is not None and cadence is not None and cadence > 1:
                elapsed = _count_krx_trading_days_between(
                    date.fromisoformat(last_reb_raw), ts.date()
                )
                reb_due = elapsed >= cadence

            reb_decisions: list[AdapterDecision] = []
            if reb_due:
                eng_positions: list[EnginePosition] = []
                atr_map: dict[str, float | None] = {}
                adtv_map: dict[str, Decimal | None] = {}
                for sym, fdf in features.items():
                    if fdf.empty or sym in halted:
                        continue
                    bdf = bars.get(sym)
                    px_f = (
                        float(bdf["close"].iloc[-1])
                        if (bdf is not None and not bdf.empty)
                        else 0.0
                    )
                    feat = self._adapter.build_symbol_feature_dict(fdf, close_price=px_f)
                    atr_map[sym] = _opt_float_val(feat, "atr_pct")
                    adtv_val = _opt_float_val(feat, "adtv_20")
                    adtv_map[sym] = Decimal(str(adtv_val)) if adtv_val is not None else None
                for p in positions:
                    if p.quantity <= 0 or p.code in halted:
                        continue
                    cur_px = p.current_price if p.current_price else p.avg_price
                    meta = self._store.get_position_meta(p.code)
                    entry_ts = (
                        canonical_entry_timestamp(meta.entry_date) if meta is not None else None
                    )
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

                reb_decisions = self._adapter.evaluate_rebalance(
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
                    drawdown=drawdown,
                    peak_equity=peak_equity,
                    adtv_map=adtv_map,
                    sector_map=self._sector_map,
                    atr_map=atr_map,
                )
                self._store.set_runtime_state("last_rebalance_date", ts.date().isoformat())

            extra_exits: list[AdapterDecision] = []
            if self._def.rebalance.allow_non_rebalance_exits:
                already_sold = {d.symbol for d in reb_decisions if d.action == SignalAction.SELL}
                for sym in sorted(pos_map):
                    if sym in already_sold or sym in halted:
                        continue
                    item = items.get(sym)
                    if item is None:
                        continue
                    dec = self._adapter.evaluate_symbol(
                        symbol=sym,
                        ts=ts,
                        market_state=market_state,
                        forced_reduce_pct=forced_reduce_pct,
                        exposure_scale=exposure_scale,
                        features=item.features,
                        current_price=item.current_price,
                        equity=equity,
                        cash=cash,
                        position_qty=item.position_qty,
                        entry_price=item.entry_price,
                        entry_timestamp=item.entry_timestamp,
                        bars_since_entry=item.bars_since_entry,
                        adtv_20=item.adtv_20,
                        atr_pct=item.atr_pct,
                        allow_new_buy=False,
                        position_count=len(pos_map),
                        sector=item.sector,
                        drawdown=drawdown,
                        peak_equity=peak_equity,
                        sector_exposures=sec_exp,
                        sector_counts=sec_cnt,
                        current_total_exposure=total_exp,
                    )
                    if dec.action == SignalAction.SELL:
                        extra_exits.append(dec)
            return extra_exits + reb_decisions

        # 동적 유니버스 빈 결과(ranked_symbols=[]) 시 미필터 fallback 금지 (백테스트 1:1 정합)
        ranked = list(selection.ranked_symbols)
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
                drawdown=drawdown,
                peak_equity=peak_equity,
                sector_exposures=sec_exp,
                sector_counts=sec_cnt,
            )
        )

    def _resolve_breadth60(
        self,
        bars: dict[str, pd.DataFrame],
        bench_index: pd.DatetimeIndex,
        as_of: date,
    ) -> pd.Series | None:
        if not self._cfg.enable_breadth60:
            return None
        if self._breadth_60_provider is not None:
            try:
                provided = self._breadth_60_provider(as_of, bench_index)
            except Exception as exc:
                logger.warning(
                    "Full-market breadth_60 provider failed (%s); falling back to local cache",
                    type(exc).__name__,
                )
                provided = None
            target_ts = pd.Timestamp(as_of).normalize()
            if (
                provided is not None
                and not provided.dropna().empty
                and target_ts in provided.index
                and pd.notna(provided.loc[target_ts])
            ):
                return provided
            if provided is not None:
                logger.warning(
                    "Full-market breadth_60 missing %s; falling back to local cache",
                    as_of,
                )
        return _compute_causal_breadth60(
            bars,
            bench_index,
            exclude_symbols={self._cfg.benchmark_symbol},
        )

    def _resolve_close_regime(
        self,
        bars: dict[str, pd.DataFrame],
        bench: pd.DataFrame,
        as_of: date,
    ) -> tuple[MarketState, float, float, bool]:
        bench_idx = bench.set_index("timestamp")
        breadth_60 = self._resolve_breadth60(
            bars,
            pd.DatetimeIndex(bench_idx.index),
            as_of,
        )
        reg_snap = self._adapter.evaluate_regime_snapshot(
            bench_idx,
            as_of,
            enable_fast_reclaim=self._cfg.enable_fast_reclaim,
            breadth_60=breadth_60,
        )
        if reg_snap is None:
            return MarketState.UNKNOWN, 0.0, 0.0, False
        return (
            map_engine_regime_to_market_state(reg_snap.state),
            float(reg_snap.max_gross_exposure),
            float(reg_snap.forced_reduce_pct),
            bool(reg_snap.allow_new_entry),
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

        # 브로커·대사 호출 전 벤치마크(102110) 1차 신선도 선검사 (stale 시 KIS 호출 0회)
        bench = self._feed.load_benchmark_bars(as_of=as_of, symbol=self._cfg.benchmark_symbol)
        bench_fresh, bench_stale = self._feed.verify_freshness(
            {},
            bench,
            as_of=as_of,
            benchmark_symbol=self._cfg.benchmark_symbol,
        )
        if not bench_fresh:
            msg = (
                f"[CLOSE {as_of}] 일봉 stale 감지 — 큐 미갱신(fail-closed): "
                f"{','.join(bench_stale)}"
            )
            logger.warning(msg)
            self._notify(msg)
            return ClosePhaseReport(
                as_of=as_of,
                status="HALTED_STALE_DATA",
                reconcile_allow_new_buy=False,
                stale_symbols=tuple(bench_stale),
                detail="stale_data",
            )

        # 장중 지연 체결분을 대사 직전에 catch-up 동기화
        await self._adapter.sync_open_orders(as_of=as_of)
        snapshot = await self._fetch_broker_snapshot(as_of)
        if snapshot is None:
            return ClosePhaseReport(
                as_of=as_of,
                status="HALTED_SYNC_ERROR",
                detail="balance_sync_failure",
            )
        balance, positions = snapshot
        self._evaluate_circuit_breaker(day=as_of, total_value_krw=balance.total_value_krw)
        recon = await self._reconciler.reconcile(
            balance=balance,
            broker_positions=positions,
        )

        warmup = max(120, self._def.universe.min_history_bars)
        held_syms = {p.code for p in positions if p.quantity > 0}
        bars = self._feed.load_daily_bars(
            as_of=as_of, warmup_bars=warmup, include_halted_symbols=held_syms
        )
        halted_held = {
            sym for sym in held_syms if sym in bars and is_halted_latest_bar(bars[sym])
        }
        if halted_held:
            logger.warning(
                "Halted held symbols excluded from freshness gate: %s",
                ",".join(sorted(halted_held)),
            )
        is_fresh, stale = self._feed.verify_freshness(
            bars,
            bench,
            as_of=as_of,
            required_symbols=sorted(held_syms - halted_held),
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
        mkt_state, exp_scale, forced_reduce, reg_allow_entry = self._resolve_close_regime(
            bars, bench, as_of
        )
        allow_new_buy = recon.allow_new_buy and (not self._breaker.triggered) and reg_allow_entry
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
            halted_held=halted_held,
        )

        stored_list: list[StoredV2Decision] = []
        queued_sells = 0
        queued_buys = 0
        for dec in decisions:
            if dec.intent is None:
                continue
            stored_list.append(_decision_to_stored(dec, ts))
            if dec.action == SignalAction.SELL:
                queued_sells += 1
            elif dec.action == SignalAction.BUY:
                queued_buys += 1
        self._store.replace_v2_decisions(stored_list)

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
