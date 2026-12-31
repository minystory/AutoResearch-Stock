"""장마감(15:45) 평가 페이즈 믹스인 (결정 생성·대기 큐 적재)."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import TYPE_CHECKING

import pandas as pd
from trading_engine.execution.execution_models import ExecutionBar
from trading_engine.features.engine import FeatureEngine
from trading_engine.portfolio.position import Position as EnginePosition
from trading_engine.strategy.models import MarketState, SignalAction
from trading_engine.strategy.universe_selector import (
    FundamentalSnapshot,
    InstrumentMetadata,
    SelectorPanelCache,
)
from trading_engine.strategy_def.schemas import StrategyDefinition

from src.broker.base import Balance, BrokerAdapter, Position
from src.executor.adapter_types import (
    AdapterDecision,
    BatchEvalRequest,
    SymbolEvalInput,
    canonical_entry_timestamp,
    is_krx_trading_day,
    map_engine_regime_to_market_state,
)
from src.executor.circuit_breaker import CircuitBreaker
from src.executor.kill_switch import KillSwitch
from src.executor.live_runner_helpers import (
    _compute_causal_breadth60,
    _count_krx_trading_days_between,
    _decision_to_stored,
    _opt_float_val,
)
from src.executor.live_runner_types import ClosePhaseReport
from src.executor.market_data_feed import LocalCacheMarketDataFeed, is_halted_latest_bar
from src.executor.order_store import OrderStore, StoredV2Decision
from src.executor.reconciler import Reconciler
from src.executor.v2_strategy_adapter import V2StrategyAdapter

if TYPE_CHECKING:
    from src.executor.live_runner import Breadth60Provider, LiveRunnerConfig

logger = logging.getLogger("autoresearchstock.executor.live_runner")

__all__ = ["_CLOSE_TIME", "ClosePhaseMixin"]

_CLOSE_TIME = time(15, 45)
_KST = timezone(timedelta(hours=9))


class ClosePhaseMixin:
    """장마감 평가 로직 믹스인. 코어 속성·메서드는 LiveDailyRunner가 제공한다."""

    # 코어(LiveDailyRunner.__init__)가 주입하는 의존성 선언
    _def: StrategyDefinition
    _adapter: V2StrategyAdapter
    _broker: BrokerAdapter
    _store: OrderStore
    _feed: LocalCacheMarketDataFeed
    _reconciler: Reconciler
    _kill_switch: KillSwitch
    _breaker: CircuitBreaker
    _cfg: LiveRunnerConfig
    _sector_map: Mapping[str, str]
    _metadata: Mapping[str, InstrumentMetadata] | None
    _fundamentals: Mapping[str, FundamentalSnapshot] | None
    _breadth_60_provider: Breadth60Provider | None

    def _notify(self, message: str) -> None:
        raise NotImplementedError

    async def _fetch_broker_snapshot(
        self, day: date
    ) -> tuple[Balance, list[Position]] | None:
        raise NotImplementedError

    def _evaluate_circuit_breaker(self, *, day: date, total_value_krw: int) -> None:
        raise NotImplementedError

    def _update_peak_and_drawdown(self, equity: Decimal) -> tuple[Decimal, Decimal]:
        raise NotImplementedError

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
            self._store.clear_v2_decisions()
            msg = (
                f"[CLOSE {as_of}] 일봉 stale 감지 — 기존 큐 폐기(fail-closed): "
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
            self._store.clear_v2_decisions()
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
            self._store.clear_v2_decisions()
            msg = f"[CLOSE {as_of}] 일봉 stale 감지 — 기존 큐 폐기(fail-closed): {','.join(stale)}"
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
        ts = datetime.combine(as_of, _CLOSE_TIME, tzinfo=_KST)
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


