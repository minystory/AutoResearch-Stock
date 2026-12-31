"""V2 SSOT 실전/페이퍼 전략 어댑터 (Stage 2-B, ADR-040).

역할 경계:
- `V2StrategyAdapter`: `FeatureEngine` -> `CoreRegimeEngine` -> `StrategyEngine`
  -> `trading_engine.RiskManager` (유일한 주문 수량 결정권자) -> `OrderIntent` 산출.
- `trading_engine.execution.live_bridge.LiveExecutionBridge`: 기존 재사용(지정가/체결 역매핑).
- `OrderStore`: `signal_queue`, `orders`, `position_meta`, `stop_lockout` 영속 정본.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from collections.abc import Set as AbstractSet
from datetime import date, datetime, time
from decimal import Decimal

import pandas as pd
from trading_engine.common import Side
from trading_engine.execution.execution_models import OrderIntent
from trading_engine.execution.live_bridge import LiveExecutionBridge
from trading_engine.krx_calendar import (
    add_krx_trading_days as _add_krx_trading_days,
)
from trading_engine.portfolio.portfolio_snapshot import PortfolioSnapshot
from trading_engine.risk.position_sizer import SizingInput, compute_entry_quantity
from trading_engine.risk.risk_manager import RiskManager
from trading_engine.risk.risk_models import MarketSnapshot, ProposedOrder, RiskCheckRequest
from trading_engine.strategy.candidate_ranker import CandidateRanker
from trading_engine.strategy.cci_tuned import create_strategy_for_definition
from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.models import MarketState, SignalAction
from trading_engine.strategy.universe_selector import (
    CciTunedUniverseSelector,
    FundamentalSnapshot,
    InstrumentMetadata,
    SelectionResult,
    SelectorPanelCache,
)
from trading_engine.strategy_def.loader import (
    build_risk_config_from_definition,
    is_stop_lockout_reason,
    resolve_effective_atr_stop_mult,
    strategy_definition_fingerprint,
)
from trading_engine.strategy_def.schemas import StrategyDefinition

from src.executor.adapter_types import (
    _OPEN_LIMIT_UP_THRESHOLD,
    STAGE2_PASSED_WHITELIST,
    AdapterDecision,
    BatchEvalRequest,
    MarketDataFeed,
    SymbolEvalInput,
    canonical_entry_timestamp,
    enforce_real_account_safety,
    is_krx_trading_day,
    map_engine_regime_to_market_state,
)
from src.executor.circuit_breaker import CircuitBreaker
from src.executor.idempotency import IdempotencyGuard
from src.executor.kill_switch import KillSwitch
from src.executor.open_quote_guard import OpenQuoteGuardMixin
from src.executor.order_lifecycle import OrderLifecycleMixin, logger
from src.executor.order_store import OrderStore
from src.executor.rebalance_adapter import RebalanceAdapterMixin
from src.regime.core_regime import CoreRegimeConfig, EngineRegime, RegimeSnapshot, evaluate_series

__all__ = [
    "STAGE2_PASSED_WHITELIST",
    "_OPEN_LIMIT_UP_THRESHOLD",
    "AdapterDecision",
    "BatchEvalRequest",
    "MarketDataFeed",
    "SymbolEvalInput",
    "V2StrategyAdapter",
    "_add_krx_trading_days",
    "canonical_entry_timestamp",
    "enforce_real_account_safety",
    "is_krx_trading_day",
    "logger",
    "map_engine_regime_to_market_state",
]


class V2StrategyAdapter(OpenQuoteGuardMixin, RebalanceAdapterMixin, OrderLifecycleMixin):
    """trading_engine V2 결정 계층과 기존 `LiveExecutionBridge`/`OrderStore`를 연결."""

    def __init__(  # noqa: PLR0913
        self,
        definition: StrategyDefinition,
        *,
        order_store: OrderStore,
        bridge: LiveExecutionBridge,
        broker: object,
        allow_real_trading: bool = False,
        account_type_override: str | None = None,
        kill_switch: KillSwitch | None = None,
        breaker: CircuitBreaker | None = None,
        idempotency: IdempotencyGuard | None = None,
    ) -> None:
        self._def = definition
        self._fingerprint: str = str(strategy_definition_fingerprint(definition))
        tp1_on = (
            definition.cci_tuning.tp1_sell_ratio is not None
            or definition.exit.tp1_sell_ratio is not None
            or definition.exit.use_trend_exit
            or definition.strategy_kind in ("breakout", "quality_uptrend_rebalance")
        )
        enforce_real_account_safety(
            broker,
            using_v2_ssot_bridge=True,
            strategy_fingerprint=self._fingerprint,
            allow_real_trading=allow_real_trading,
            tp1_enabled=tp1_on,
            order_store=order_store,
            account_type_override=account_type_override,
        )
        self._broker = broker
        self._store = order_store
        self._bridge = bridge
        self._kill_switch = kill_switch
        self._breaker = breaker
        self._idempotency = idempotency
        self._strategy = create_strategy_for_definition(definition)
        self._risk = RiskManager(config=build_risk_config_from_definition(definition))

    @property
    def fingerprint(self) -> str:
        return self._fingerprint

    def set_start_of_day_equity(self, equity: Decimal | None) -> None:
        """일일 손실 한도 검사용 장 시작 기준 자산을 설정한다."""
        self._risk.set_start_of_day_equity(equity)

    def evaluate_regime_snapshot(
        self,
        bench_df: pd.DataFrame,
        as_of: date,
        *,
        enable_fast_reclaim: bool = True,
        breadth_60: pd.Series | None = None,
    ) -> RegimeSnapshot | None:
        """기준 지수(<= as_of)로 전체 CoreRegimeEngine 스냅샷을 반환한다."""
        sub = bench_df.copy()
        sub.index = pd.to_datetime(sub.index).tz_localize(None).normalize()
        sub = sub.loc[sub.index <= pd.Timestamp(as_of)].sort_index()
        snaps = evaluate_series(
            sub,
            cfg=CoreRegimeConfig(enable_fast_reclaim=enable_fast_reclaim),
            breadth_60=breadth_60,
        )
        return snaps[-1] if snaps else None

    def evaluate_regime(
        self,
        bench_df: pd.DataFrame,
        as_of: date,
        *,
        enable_fast_reclaim: bool = True,
        breadth_60: pd.Series | None = None,
    ) -> tuple[EngineRegime, MarketState, float, float]:
        """기준 지수(<= as_of)로 레짐·MarketState·max_gross_exposure·forced_reduce_pct 반환."""
        latest = self.evaluate_regime_snapshot(
            bench_df,
            as_of,
            enable_fast_reclaim=enable_fast_reclaim,
            breadth_60=breadth_60,
        )
        if latest is None:
            return EngineRegime.UNKNOWN, MarketState.UNKNOWN, 0.0, 0.0
        return (
            latest.state,
            map_engine_regime_to_market_state(latest.state),
            float(latest.max_gross_exposure),
            float(latest.forced_reduce_pct),
        )

    def build_symbol_feature_dict(
        self,
        fdf: pd.DataFrame,
        *,
        close_price: float,
        entry_atr_pct: float | None = None,
    ) -> dict[str, object]:
        """FeatureEngine 결과에서 백테스트(run_cci_tuned_study)와 동일한 피처 dict를 생성."""
        if fdf.empty:
            return {"close": close_price, "entry_atr_pct": entry_atr_pct}

        last_row = fdf.iloc[-1]
        features: dict[str, object] = {}
        for key, val in last_row.items():
            if key in ("timestamp", "symbol"):
                continue
            if pd.isna(val):
                features[str(key)] = None
            elif isinstance(val, bool):
                features[str(key)] = val
            elif isinstance(val, (int, float)):
                fv = float(val)
                features[str(key)] = fv if math.isfinite(fv) else None
            else:
                features[str(key)] = val

        def _col_val(col: str, pos: int) -> float | None:
            if col not in fdf.columns or pos < 0 or pos >= len(fdf):
                return None
            raw = fdf[col].iloc[pos]
            if pd.isna(raw):
                return None
            val_f = float(raw)
            return val_f if math.isfinite(val_f) else None

        last_idx = len(fdf) - 1
        fast_key = f"cci_{self._def.cci_tuning.cci_fast_period}"
        slow_key = f"cci_{self._def.cci_tuning.cci_slow_period}"
        lookback = max(1, self._def.cci_tuning.oversold_lookback_bars)
        recent_min: float | None = None
        if fast_key in fdf.columns and last_idx > 0:
            prev_vals = pd.to_numeric(
                fdf[fast_key].iloc[max(0, last_idx - lookback) : last_idx],
                errors="coerce",
            ).dropna()
            if not prev_vals.empty:
                min_v = float(prev_vals.min())
                recent_min = min_v if math.isfinite(min_v) else None

        features["cci_9_prev"] = _col_val("cci_9", last_idx - 1)
        features["cci_fast"] = _col_val(fast_key, last_idx)
        features["cci_fast_prev"] = _col_val(fast_key, last_idx - 1)
        features["cci_fast_recent_min"] = recent_min
        features["cci_slow"] = _col_val(slow_key, last_idx)
        features["entry_atr_pct"] = entry_atr_pct
        features["close"] = close_price
        return features

    def _compute_atr_risk_qty(  # noqa: PLR0913
        self,
        *,
        equity: Decimal,
        cash: Decimal,
        price: Decimal,
        atr_pct: float | None,
        adtv_20: float | None,
        exposure_scale: float,
        current_total_exposure: Decimal = Decimal("0"),
    ) -> Decimal:
        """유일한 주문 수량 결정권자: SSOT PositionSizer -> trading_engine.RiskManager 검증."""
        return compute_entry_quantity(
            SizingInput(
                equity=equity,
                cash=cash,
                price=price,
                sizing=self._def.sizing,
                cci_atr_stop_mult=resolve_effective_atr_stop_mult(self._def),
                participation_cap=self._def.universe.participation_cap,
                atr_pct=atr_pct,
                adtv_20=adtv_20,
                exposure_scale=exposure_scale,
                current_total_exposure=current_total_exposure,
            )
        )

    def _has_trail_state_enabled(self) -> bool:
        if (
            self._def.strategy_kind in ("breakout", "quality_uptrend_rebalance")
            or self._def.exit.use_trend_exit
        ):
            return True
        return (
            self._def.cci_tuning.tp1_sell_ratio is not None
            or self._def.cci_tuning.trail_atr_mult is not None
        )

    def evaluate_symbol(  # noqa: PLR0911, PLR0912, PLR0913
        self,
        *,
        symbol: str,
        ts: datetime,
        market_state: MarketState,
        forced_reduce_pct: float,
        exposure_scale: float,
        features: dict[str, object],
        current_price: float,
        equity: Decimal,
        cash: Decimal,
        position_qty: Decimal = Decimal("0"),
        entry_price: float = 0.0,
        entry_timestamp: datetime | None = None,
        bars_since_entry: int = 0,
        adtv_20: float | None = None,
        atr_pct: float | None = None,
        allow_new_buy: bool = True,
        position_count: int = 0,
        sector: str = "",
        drawdown: Decimal = Decimal("0"),
        peak_equity: Decimal | None = None,
        sector_exposures: Mapping[str, Decimal] | None = None,
        sector_counts: Mapping[str, int] | None = None,
        current_total_exposure: Decimal | None = None,
    ) -> AdapterDecision:
        """단일 종목에 대해 V2 SSOT 전략 + RiskManager 기반 결정을 산출."""
        as_of = ts.date()
        # CRISIS 강제청산 최우선
        if forced_reduce_pct >= 1.0 and position_qty > 0:
            intent = OrderIntent(
                order_id=f"{symbol}-CRISIS-{ts.isoformat()}",
                symbol=symbol,
                side=Side.SELL,
                quantity=position_qty,
            )
            return AdapterDecision(
                symbol=symbol,
                as_of=as_of,
                action=SignalAction.SELL,
                reason="crisis_liquidation",
                market_state=market_state,
                intent=intent,
                sell_ratio=1.0,
                triggers_stop_lockout=True,
                reference_price=Decimal(str(round(current_price))),
            )

        # 보유 포지션 없는 상태에서 락아웃 / Reconciler 차단 확인
        if position_qty <= 0:
            if not allow_new_buy:
                return AdapterDecision(
                    symbol, as_of, SignalAction.HOLD, "reconciler_blocked", market_state
                )
            if symbol in self._store.list_active_lockouts(as_of):
                return AdapterDecision(
                    symbol, as_of, SignalAction.HOLD, "stop_lockout", market_state
                )

        # 보유 포지션 평가 전 OrderStore.position_meta 트레일 상태 복원 (S2B-02, R-2C-01 공개 API)
        meta_before = None
        exit_policy = self._strategy.exit_policy
        if position_qty > 0:
            meta_before = self._store.get_position_meta(symbol)
            if (
                meta_before is not None
                and hasattr(exit_policy, "get_trail_state")
                and hasattr(exit_policy, "restore_trail_state")
                and self._has_trail_state_enabled()
                and exit_policy.get_trail_state(symbol) is None
            ):
                entry_key: datetime | float = (
                    entry_timestamp
                    if entry_timestamp is not None
                    else canonical_entry_timestamp(meta_before.entry_date)
                )
                init_peak = (
                    meta_before.peak_close
                    if meta_before.peak_close > 0.0
                    else max(entry_price, current_price)
                )
                exit_policy.restore_trail_state(
                    symbol,
                    entry_key=entry_key,
                    peak_close=init_peak,
                    tp1_taken=meta_before.tp1_taken,
                    trail_level=meta_before.trail_level,
                )
                if (
                    hasattr(exit_policy, "restore_trend_band_state")
                    and meta_before.supertrend_level is not None
                ):
                    exit_policy.restore_trend_band_state(symbol, meta_before.supertrend_level)

        effective_entry_ts = (
            entry_timestamp
            if entry_timestamp is not None
            else (
                canonical_entry_timestamp(meta_before.entry_date)
                if meta_before is not None
                else None
            )
        )
        ctx = StrategyContext(
            timestamp=ts,
            symbol=symbol,
            market_state=market_state,
            position_held=position_qty > 0,
            bars_since_entry=bars_since_entry,
            has_sufficient_history=True,
            features=features,
            entry_price=entry_price,
            current_price=current_price,
            entry_timestamp=effective_entry_ts,
        )
        sig = self._strategy.on_bar(ctx)
        # 갱신된 peak_close/trail_level/entry_atr_pct만 영속 저장
        # (tp1_taken은 commit_tp1_if_filled 전용)
        if meta_before is not None and hasattr(exit_policy, "get_trail_state"):
            st = exit_policy.get_trail_state(symbol)
            if st is not None:
                _, st_peak, _, st_level = st
                raw_entry_atr = features.get("entry_atr_pct")
                fallback_atr = (
                    float(raw_entry_atr)
                    if isinstance(raw_entry_atr, (int, float))
                    and not isinstance(raw_entry_atr, bool)
                    else None
                )
                st_band = (
                    exit_policy.get_trend_band_state(symbol)
                    if hasattr(exit_policy, "get_trend_band_state")
                    else None
                )
                self._store.update_position_trail_state(
                    symbol,
                    peak_close=st_peak,
                    tp1_taken=meta_before.tp1_taken,
                    trail_level=st_level,
                    entry_atr_pct=(
                        meta_before.entry_atr_pct
                        if meta_before.entry_atr_pct is not None
                        else fallback_atr
                    ),
                    supertrend_level=st_band,
                )
        ref_px = Decimal(str(round(current_price))) if current_price > 0 else Decimal("0")

        if sig.action == SignalAction.SELL and position_qty > 0:
            raw_ratio = float(getattr(sig, "sell_ratio", 1.0))
            sell_qty = position_qty
            if math.isfinite(raw_ratio) and 0.0 < raw_ratio < 1.0:
                floored = int(position_qty * Decimal(str(raw_ratio)))
                if 1 <= floored < position_qty:
                    sell_qty = Decimal(floored)
            is_tp1 = sig.reason.startswith(("tp1_partial:", "profit_tp1_partial:"))
            triggers_lockout = (not is_tp1) and (
                is_stop_lockout_reason(sig.reason)
                or (entry_price > 0.0 and 0.0 < current_price < entry_price)
            )
            intent = OrderIntent(
                order_id=f"{symbol}-S-{ts.isoformat()}",
                symbol=symbol,
                side=Side.SELL,
                quantity=sell_qty,
            )
            return AdapterDecision(
                symbol=symbol,
                as_of=as_of,
                action=SignalAction.SELL,
                reason=sig.reason,
                market_state=market_state,
                intent=intent,
                sell_ratio=raw_ratio,
                is_tp1_partial=is_tp1,
                triggers_stop_lockout=triggers_lockout,
                reference_price=ref_px,
            )

        if sig.action == SignalAction.BUY and position_qty <= 0 and ref_px > 0:
            total_exp = (
                current_total_exposure
                if current_total_exposure is not None
                else max(Decimal("0"), equity - cash)
            )
            base_qty = self._compute_atr_risk_qty(
                equity=equity,
                cash=cash,
                price=ref_px,
                atr_pct=atr_pct,
                adtv_20=adtv_20,
                exposure_scale=exposure_scale,
                current_total_exposure=total_exp,
            )
            if base_qty <= 0:
                return AdapterDecision(
                    symbol, as_of, SignalAction.HOLD, "zero_sized_qty", market_state
                )
            adtv_dec = (
                Decimal(str(adtv_20))
                if adtv_20 is not None and math.isfinite(adtv_20)
                else None
            )
            snap = PortfolioSnapshot(
                timestamp=ts,
                cash=cash,
                equity=equity,
                realized_pnl=Decimal("0"),
                unrealized_pnl=Decimal("0"),
                total_exposure=total_exp,
                position_count=position_count,
                peak_equity=peak_equity if peak_equity is not None else equity,
                drawdown=drawdown,
                sector_exposures=dict(sector_exposures) if sector_exposures is not None else {},
                sector_counts=dict(sector_counts) if sector_counts is not None else {},
            )
            chk = self._risk.evaluate(
                RiskCheckRequest(
                    order=ProposedOrder(
                        symbol=symbol,
                        side=Side.BUY,
                        quantity=base_qty,
                        estimated_price=ref_px,
                        current_symbol_exposure=Decimal("0"),
                        sector=sector,
                    ),
                    portfolio=snap,
                    market=MarketSnapshot(symbol=symbol, last_price=ref_px, adtv_20=adtv_dec),
                    risk_config=self._risk.config,
                )
            )
            if not chk.approved or chk.approved_quantity <= 0:
                return AdapterDecision(
                    symbol, as_of, SignalAction.HOLD, "risk_rejected", market_state
                )
            intent = OrderIntent(
                order_id=f"{symbol}-B-{ts.isoformat()}",
                symbol=symbol,
                side=Side.BUY,
                quantity=chk.approved_quantity,
            )
            return AdapterDecision(
                symbol=symbol,
                as_of=as_of,
                action=SignalAction.BUY,
                reason=sig.reason,
                market_state=market_state,
                intent=intent,
                reference_price=ref_px,
                sector=sector,
                entry_atr_pct=atr_pct,
            )

        return AdapterDecision(symbol, as_of, SignalAction.HOLD, sig.reason, market_state)

    def evaluate_batch(self, req: BatchEvalRequest) -> list[AdapterDecision]:
        """보유 청산 우선 평가 후 랭킹 순 후보에 현금·노출·섹터·일일한도를 누적 예약한다."""
        sell_decisions: list[AdapterDecision] = []
        buy_decisions: list[AdapterDecision] = []
        sold_symbols: set[str] = set()
        held_symbols = sorted(
            sym for sym, item in req.items.items() if item.position_qty > 0
        )
        base_exposure = (
            req.current_total_exposure
            if req.current_total_exposure is not None
            else max(Decimal("0"), req.equity - req.cash)
        )
        base_pos_count = (
            req.position_count if req.position_count is not None else len(held_symbols)
        )

        # 1패스: 보유 종목 청산 평가 (유니버스 이탈 여부와 무관)
        for sym in held_symbols:
            item = req.items[sym]
            dec = self.evaluate_symbol(
                symbol=sym,
                ts=req.ts,
                market_state=req.market_state,
                forced_reduce_pct=req.forced_reduce_pct,
                exposure_scale=req.exposure_scale,
                features=item.features,
                current_price=item.current_price,
                equity=req.equity,
                cash=req.cash,
                position_qty=item.position_qty,
                entry_price=item.entry_price,
                entry_timestamp=item.entry_timestamp,
                bars_since_entry=item.bars_since_entry,
                adtv_20=item.adtv_20,
                atr_pct=item.atr_pct,
                allow_new_buy=False,
                position_count=base_pos_count,
                sector=item.sector,
                drawdown=req.drawdown,
                peak_equity=req.peak_equity,
                sector_exposures=req.sector_exposures,
                sector_counts=req.sector_counts,
                current_total_exposure=base_exposure,
            )
            if dec.action == SignalAction.SELL:
                sell_decisions.append(dec)
                sold_symbols.add(sym)

        if not req.allow_new_buy or req.forced_reduce_pct >= 1.0:
            return sell_decisions

        # 2패스: 랭킹 순 후보 종목에 현금/노출/섹터/일일신규한도 누적 예약
        reserved_cash = Decimal("0")
        reserved_exposure = Decimal("0")
        reserved_positions = 0
        reserved_sec_exp = dict(req.sector_exposures) if req.sector_exposures is not None else {}
        reserved_sec_cnt = dict(req.sector_counts) if req.sector_counts is not None else {}
        daily_new_entries = 0
        max_daily = self._def.sizing.max_daily_new_positions
        unit_buf = Decimal("1") + Decimal(str(self._def.sizing.cost_buffer_pct))
        seen_candidates: set[str] = set()

        for sym in req.ranked_symbols:
            if max_daily > 0 and daily_new_entries >= max_daily:
                break
            if sym in seen_candidates or sym in held_symbols or sym in sold_symbols:
                continue
            cand = req.items.get(sym)
            if cand is None or cand.position_qty > 0:
                continue
            seen_candidates.add(sym)
            eff_cash = max(Decimal("0"), req.cash - reserved_cash)
            eff_exposure = base_exposure + reserved_exposure
            dec = self.evaluate_symbol(
                symbol=sym,
                ts=req.ts,
                market_state=req.market_state,
                forced_reduce_pct=req.forced_reduce_pct,
                exposure_scale=req.exposure_scale,
                features=cand.features,
                current_price=cand.current_price,
                equity=req.equity,
                cash=eff_cash,
                position_qty=Decimal("0"),
                adtv_20=cand.adtv_20,
                atr_pct=cand.atr_pct,
                allow_new_buy=True,
                position_count=base_pos_count + reserved_positions,
                sector=cand.sector,
                drawdown=req.drawdown,
                peak_equity=req.peak_equity,
                sector_exposures=reserved_sec_exp,
                sector_counts=reserved_sec_cnt,
                current_total_exposure=eff_exposure,
            )
            if dec.action != SignalAction.BUY or dec.intent is None:
                continue
            buy_decisions.append(dec)
            est_val = dec.intent.quantity * dec.reference_price
            reserved_cash += est_val * unit_buf
            reserved_exposure += est_val
            reserved_positions += 1
            sec_key = cand.sector.strip() or "UNKNOWN"
            reserved_sec_exp[sec_key] = reserved_sec_exp.get(sec_key, Decimal("0")) + est_val
            reserved_sec_cnt[sec_key] = reserved_sec_cnt.get(sec_key, 0) + 1
            daily_new_entries += 1

        return sell_decisions + buy_decisions

    def select_universe(
        self,
        ts: datetime,
        *,
        cache: SelectorPanelCache,
        metadata: Mapping[str, InstrumentMetadata] | None = None,
        fundamentals: (
            Mapping[str, FundamentalSnapshot]
            | Callable[[str, datetime], FundamentalSnapshot | None]
            | None
        ) = None,
        pit_universe: (
            AbstractSet[str]
            | Mapping[datetime, AbstractSet[str]]
            | Callable[[datetime], AbstractSet[str]]
            | None
        ) = None,
    ) -> SelectionResult:
        """SSOT 유니버스·우상향우량 필터·횡단면 랭킹 선정 결과를 반환한다."""
        selector = CciTunedUniverseSelector.from_cache(
            self._def.universe,
            cache,
            metadata=metadata,
            fundamentals=fundamentals,
            pit_universe=pit_universe,
        )
        ranker = CandidateRanker(self._def.ranking)
        lookup_ts = datetime.combine(ts.date(), time.min)
        return selector.select_with_details(lookup_ts, ranker=ranker)
