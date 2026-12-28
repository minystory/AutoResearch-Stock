"""V2 SSOT 실전/페이퍼 전략 어댑터 (Stage 2-B, ADR-040).

역할 경계:
- `V2StrategyAdapter`: `FeatureEngine` -> `CoreRegimeEngine` -> `StrategyEngine`
  -> `trading_engine.RiskManager` (유일한 주문 수량 결정권자) -> `OrderIntent` 산출.
- `trading_engine.execution.live_bridge.LiveExecutionBridge`: 기존 재사용(지정가/체결 역매핑).
- `OrderStore`: `signal_queue`, `orders`, `position_meta`, `stop_lockout` 영속 정본.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Protocol

import pandas as pd
from trading_engine.backtest.rebalance import (
    RebalanceConfig,
    RebalanceRequest,
    plan_rebalance_orders,
    rebalance_config_from_definition,
)
from trading_engine.common import Side
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.live_bridge import (
    LiveExecutionBridge,
    LiveOrderOutcome,
    LiveOrderStatus,
)
from trading_engine.portfolio.portfolio_snapshot import PortfolioSnapshot
from trading_engine.portfolio.position import Position
from trading_engine.risk.position_sizer import (
    SizingInput,
    build_target_weights,
    compute_entry_quantity,
)
from trading_engine.risk.risk_manager import RiskManager
from trading_engine.risk.risk_models import (
    MarketSnapshot,
    ProposedOrder,
    RiskCheckRequest,
)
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

from src.core.settings import get_settings
from src.executor.order_store import OrderStore, StoredOrderState
from src.regime.core_regime import CoreRegimeConfig, EngineRegime, evaluate_series

logger = logging.getLogger("autoresearchstock.executor.v2_adapter")


def canonical_entry_timestamp(entry_date: date) -> datetime:
    """재시작 간 `entry_key` 일치를 위한 UTC 자정 정규화 진입 시각 (R-2C-02)."""
    return datetime.combine(entry_date, time.min, tzinfo=UTC)

# Stage 2 PASS 검증을 통과한 전략 config_fingerprint 화이트리스트 (기본 비어 있음 -> fail-closed)
STAGE2_PASSED_WHITELIST: frozenset[str] = frozenset()


class MarketDataFeed(Protocol):
    """매일 15:45 시점 2,800+종목 <= D 확정 일봉을 로컬 배치 저장소에서 공급."""

    def load_daily_bars(
        self,
        *,
        as_of: date,
        warmup_bars: int = 120,
    ) -> dict[str, pd.DataFrame]: ...

    def load_benchmark_bars(self, *, as_of: date, symbol: str = "102110") -> pd.DataFrame: ...


def enforce_real_account_safety(  # noqa: PLR0913
    broker: object,
    *,
    using_v2_ssot_bridge: bool,
    strategy_fingerprint: str = "",
    allow_real_trading: bool = False,
    tp1_enabled: bool = False,
    order_store: OrderStore | None = None,
    account_type_override: str | None = None,
) -> None:
    """이중 실계좌 차단 + PAPER_ONLY / Stage 2 PASS 화이트리스트 fail-closed 가드."""
    acct = (
        account_type_override
        if account_type_override is not None
        else get_settings().kis_account_type
    )
    is_real = acct.strip().lower() == "real" or not getattr(broker, "is_paper", False)
    if not is_real:
        return
    if not using_v2_ssot_bridge:
        raise RuntimeError(
            "SAFETY BLOCK: Legacy src/rule_engine/ is forbidden on real account."
        )
    if tp1_enabled and order_store is None:
        raise RuntimeError(
            "SAFETY BLOCK: TP1/trailing requires persistent OrderStore on real account."
        )
    if not (allow_real_trading and strategy_fingerprint in STAGE2_PASSED_WHITELIST):
        raise RuntimeError(
            f"SAFETY BLOCK: Strategy {strategy_fingerprint[:12]} is PAPER_ONLY "
            "(Stage 2 PASS whitelist + allow_real_trading=True required)."
        )


def map_engine_regime_to_market_state(state: EngineRegime) -> MarketState:
    """`CoreRegimeEngine` 국면을 V2 `MarketState`로 매핑한다."""
    if state in (EngineRegime.CRISIS, EngineRegime.BEAR):
        return MarketState.TREND_DOWN
    if state == EngineRegime.STRESS:
        return MarketState.HIGH_VOLATILITY
    if state == EngineRegime.NORMAL_TREND:
        return MarketState.TREND_UP
    if state == EngineRegime.NORMAL_RANGE:
        return MarketState.RANGE
    return MarketState.UNKNOWN


def _add_weekdays(start: date, trading_days: int) -> date:
    """주말을 제외한 거래일(월~금) 기준 재진입 락아웃 만료일을 계산한다."""
    cur = start
    remaining = max(0, trading_days)
    while remaining > 0:
        cur = cur + timedelta(days=1)
        if cur.weekday() < 5:  # noqa: PLR2004
            remaining -= 1
    return cur


@dataclass(frozen=True)
class AdapterDecision:
    """단일 종목·일자의 V2 어댑터 산출 결과."""

    symbol: str
    as_of: date
    action: SignalAction
    reason: str
    market_state: MarketState
    intent: OrderIntent | None = None
    sell_ratio: float = 1.0
    is_tp1_partial: bool = False
    triggers_stop_lockout: bool = False
    reference_price: Decimal = Decimal("0")


class V2StrategyAdapter:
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
    ) -> None:
        self._def = definition
        self._fingerprint: str = str(strategy_definition_fingerprint(definition))
        tp1_on = definition.cci_tuning.tp1_sell_ratio is not None
        enforce_real_account_safety(
            broker,
            using_v2_ssot_bridge=True,
            strategy_fingerprint=self._fingerprint,
            allow_real_trading=allow_real_trading,
            tp1_enabled=tp1_on,
            order_store=order_store,
            account_type_override=account_type_override,
        )
        self._store = order_store
        self._bridge = bridge
        self._strategy = create_strategy_for_definition(definition)
        self._risk = RiskManager(config=build_risk_config_from_definition(definition))

    @property
    def fingerprint(self) -> str:
        return self._fingerprint

    def set_start_of_day_equity(self, equity: Decimal | None) -> None:
        """일일 손실 한도 검사용 장 시작 기준 자산을 설정한다."""
        self._risk.set_start_of_day_equity(equity)

    def evaluate_regime(
        self,
        bench_df: pd.DataFrame,
        as_of: date,
        *,
        enable_fast_reclaim: bool = True,
        breadth_60: pd.Series | None = None,
    ) -> tuple[EngineRegime, MarketState, float, float]:
        """기준 지수(<= as_of)로 레짐·MarketState·max_gross_exposure·forced_reduce_pct 반환."""
        sub = bench_df.copy()
        sub.index = pd.to_datetime(sub.index).tz_localize(None).normalize()
        sub = sub.loc[sub.index <= pd.Timestamp(as_of)].sort_index()
        snaps = evaluate_series(
            sub,
            cfg=CoreRegimeConfig(enable_fast_reclaim=enable_fast_reclaim),
            breadth_60=breadth_60,
        )
        if not snaps:
            return EngineRegime.UNKNOWN, MarketState.UNKNOWN, 0.0, 0.0
        latest = snaps[-1]
        return (
            latest.state,
            map_engine_regime_to_market_state(latest.state),
            float(latest.max_gross_exposure),
            float(latest.forced_reduce_pct),
        )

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
            )

        return AdapterDecision(symbol, as_of, SignalAction.HOLD, sig.reason, market_state)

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
        return selector.select_with_details(ts, ranker=ranker)

    def evaluate_rebalance(  # noqa: PLR0913
        self,
        *,
        ts: datetime,
        selection: SelectionResult,
        market_state: MarketState,
        forced_reduce_pct: float,
        exposure_scale: float,
        allow_new_entry: bool,
        equity: Decimal,
        cash: Decimal,
        positions: Sequence[Position],
        get_bar: Callable[[str, datetime], ExecutionBar],
        rebalance_config: RebalanceConfig | None = None,
        allow_new_buy: bool = True,
        drawdown: Decimal = Decimal("0"),
        peak_equity: Decimal | None = None,
        adtv_map: Mapping[str, Decimal | None] | None = None,
        sector_map: Mapping[str, str] | None = None,
        atr_map: Mapping[str, float | None] | None = None,
    ) -> list[AdapterDecision]:
        """SSOT 2-Pass 정기 리밸런싱 주문을 실전 AdapterDecision 목록(SELL 먼저)으로 산출."""
        as_of = ts.date()
        pos_by_sym = {p.symbol: p for p in positions if p.quantity > 0}
        if forced_reduce_pct >= 1.0:
            decisions: list[AdapterDecision] = []
            for sym in sorted(pos_by_sym):
                pos = pos_by_sym[sym]
                bar = get_bar(sym, ts)
                ref_px = bar.close if bar.close > 0 else pos.current_price
                decisions.append(
                    AdapterDecision(
                        symbol=sym,
                        as_of=as_of,
                        action=SignalAction.SELL,
                        reason="crisis_liquidation",
                        market_state=market_state,
                        intent=OrderIntent(
                            order_id=f"{sym}-CRISIS-{ts.isoformat()}",
                            symbol=sym,
                            side=Side.SELL,
                            quantity=pos.quantity,
                        ),
                        sell_ratio=1.0,
                        reference_price=ref_px,
                    )
                )
            return decisions

        active_lockouts = self._store.list_active_lockouts(as_of)
        eligible_ranked = [
            sym for sym in selection.ranked_symbols if sym not in active_lockouts
        ]
        s = self._def.sizing
        target_weights = build_target_weights(
            eligible_ranked,
            weight_mode=self._def.rebalance.weight_mode,
            atr_map=atr_map,
            min_stop_pct=s.min_stop_pct,
            max_gross_exposure=exposure_scale,
            allow_new_entry=allow_new_entry,
            max_position_pct=s.max_position_pct,
            min_cash_pct=s.min_cash_pct,
            drawdown=drawdown,
            dd_throttle_pct=s.dd_throttle_pct,
            dd_throttle_scale=s.dd_throttle_scale,
            dd_halt_pct=s.dd_halt_pct,
        )
        total_exposure = Decimal("0")
        sec_exp: dict[str, Decimal] = {}
        sec_cnt: dict[str, int] = {}
        for sym, pos in pos_by_sym.items():
            bar = get_bar(sym, ts)
            px = bar.close if bar.close > 0 else pos.current_price
            pos_val = pos.quantity * px
            total_exposure += pos_val
            if sector_map is not None:
                sec_key = sector_map.get(sym, "").strip() or "UNKNOWN"
                sec_exp[sec_key] = sec_exp.get(sec_key, Decimal("0")) + pos_val
                sec_cnt[sec_key] = sec_cnt.get(sec_key, 0) + 1
        snap = PortfolioSnapshot(
            timestamp=ts,
            cash=cash,
            equity=equity,
            realized_pnl=Decimal("0"),
            unrealized_pnl=Decimal("0"),
            total_exposure=total_exposure,
            position_count=len(pos_by_sym),
            peak_equity=peak_equity if peak_equity is not None else equity,
            drawdown=drawdown,
            sector_exposures=sec_exp,
            sector_counts=sec_cnt,
        )
        reb_cfg = rebalance_config or rebalance_config_from_definition(self._def.rebalance)
        adtv_cb = (lambda sym, _ts: adtv_map.get(sym)) if adtv_map is not None else None
        plan = plan_rebalance_orders(
            RebalanceRequest(
                ts=ts,
                snapshot=snap,
                positions=positions,
                target_weights=target_weights,
                get_bar=get_bar,
                risk_manager=self._risk,
                config=reb_cfg,
                uptrend_symbols=set(selection.stage2_symbols),
                sector_map=sector_map,
                get_adtv_20=adtv_cb,
            )
        )
        out: list[AdapterDecision] = []
        for sell_order, reason in plan.sell_orders:
            bar = get_bar(sell_order.symbol, ts)
            pos_opt = pos_by_sym.get(sell_order.symbol)
            ref_px = (
                bar.close
                if bar.close > 0
                else (pos_opt.current_price if pos_opt is not None else Decimal("0"))
            )
            sell_ratio = (
                float(sell_order.quantity / pos_opt.quantity)
                if pos_opt is not None and pos_opt.quantity > 0
                else 1.0
            )
            out.append(
                AdapterDecision(
                    symbol=sell_order.symbol,
                    as_of=as_of,
                    action=SignalAction.SELL,
                    reason=reason,
                    market_state=market_state,
                    intent=sell_order,
                    sell_ratio=sell_ratio,
                    reference_price=ref_px,
                )
            )
        if allow_new_buy:
            for buy_order in plan.buy_orders:
                bar = get_bar(buy_order.symbol, ts)
                out.append(
                    AdapterDecision(
                        symbol=buy_order.symbol,
                        as_of=as_of,
                        action=SignalAction.BUY,
                        reason="rebalance_buy",
                        market_state=market_state,
                        intent=buy_order,
                        reference_price=bar.close,
                    )
                )
        return out

    async def submit_decision(
        self, decision: AdapterDecision, *, ts: datetime | None = None
    ) -> LiveOrderOutcome | None:
        """`LiveExecutionBridge` 재사용으로 주문 제출·상태 기록·TP1 체결 커밋을 수행한다."""
        if decision.intent is None or decision.reference_price <= 0:
            return None
        from src.broker.base import OrderSide as BrokerOrderSide  # noqa: PLC0415

        outcome = await self._bridge.submit_intent(
            decision.intent,
            decision.reference_price,
            timestamp=ts,
        )
        if outcome.status == LiveOrderStatus.SKIPPED_ZERO_QTY:
            return outcome

        b_side = BrokerOrderSide.BUY if decision.intent.side == Side.BUY else BrokerOrderSide.SELL
        order_id = outcome.broker_order_id or decision.intent.order_id
        self._store.create_order(
            order_id=order_id,
            code=decision.symbol,
            side=b_side,
            quantity=outcome.submitted_qty,
            price=outcome.limit_price,
            state=StoredOrderState.SUBMITTED,
        )
        if outcome.status == LiveOrderStatus.FILLED:
            self._store.transition_order(
                order_id, StoredOrderState.FILLED, filled_quantity=outcome.submitted_qty
            )
        elif outcome.status == LiveOrderStatus.PARTIAL and outcome.fill is not None:
            self._store.transition_order(
                order_id, StoredOrderState.PARTIAL, filled_quantity=int(outcome.fill.quantity)
            )
        elif outcome.status == LiveOrderStatus.CANCELLED:
            self._store.transition_order(order_id, StoredOrderState.CANCELLED)
        elif outcome.status == LiveOrderStatus.REJECTED:
            self._store.transition_order(order_id, StoredOrderState.FAILED)

        if decision.is_tp1_partial and self._store.commit_tp1_if_filled(decision.symbol, order_id):
            exit_policy = self._strategy.exit_policy
            if hasattr(exit_policy, "confirm_tp1_fill"):
                exit_policy.confirm_tp1_fill(decision.symbol)

        sell_filled = outcome.status == LiveOrderStatus.FILLED or (
            outcome.status == LiveOrderStatus.PARTIAL
            and outcome.fill is not None
            and int(outcome.fill.quantity) > 0
        )
        if (
            decision.intent.side == Side.SELL
            and not decision.is_tp1_partial
            and sell_filled
            and decision.triggers_stop_lockout
            and self._def.cci_tuning.stop_lockout_bars > 0
        ):
            lockout_until = _add_weekdays(
                decision.as_of, self._def.cci_tuning.stop_lockout_bars
            )
            self._store.set_stop_lockout(
                decision.symbol, lockout_until, reason=decision.reason
            )
        return outcome
