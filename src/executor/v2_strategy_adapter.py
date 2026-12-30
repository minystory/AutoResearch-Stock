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
from collections.abc import Awaitable, Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Protocol, cast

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
    floor_share_quantity,
)
from trading_engine.krx_calendar import (
    add_krx_trading_days as _add_krx_trading_days,
)
from trading_engine.krx_calendar import (
    is_krx_trading_day as _is_krx_trading_day,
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

from src.broker.base import BrokerAdapter, Quote
from src.broker.base import OrderSide as BrokerOrderSide
from src.broker.base import Position as BrokerPosition
from src.core.settings import get_settings
from src.executor.circuit_breaker import CircuitBreaker
from src.executor.idempotency import IdempotencyGuard, OrderKey
from src.executor.kill_switch import KillSwitch
from src.executor.order_store import OrderStore, StoredOrder, StoredOrderState
from src.executor.stop_retry import cancel_and_reprice_sell
from src.regime.core_regime import (
    CoreRegimeConfig,
    EngineRegime,
    RegimeSnapshot,
    evaluate_series,
)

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


def is_krx_trading_day(day: date) -> bool:
    """KRX 거래일 여부를 반환한다(`trading_engine.krx_calendar` SSOT 위임)."""
    return _is_krx_trading_day(day)


@dataclass(frozen=True)
class SymbolEvalInput:
    """다종목 배치 평가 시 개별 종목 입력 스냅샷."""

    symbol: str
    features: dict[str, object]
    current_price: float
    position_qty: Decimal = Decimal("0")
    entry_price: float = 0.0
    entry_timestamp: datetime | None = None
    bars_since_entry: int = 0
    adtv_20: float | None = None
    atr_pct: float | None = None
    sector: str = ""


@dataclass(frozen=True)
class BatchEvalRequest:
    """다종목 배치 예약 평가 요청 파라미터 객체."""

    ts: datetime
    market_state: MarketState
    forced_reduce_pct: float
    exposure_scale: float
    equity: Decimal
    cash: Decimal
    current_total_exposure: Decimal | None = None
    ranked_symbols: Sequence[str] = ()
    items: Mapping[str, SymbolEvalInput] = field(default_factory=dict)
    allow_new_buy: bool = True
    position_count: int | None = None
    drawdown: Decimal = Decimal("0")
    peak_equity: Decimal | None = None
    sector_exposures: Mapping[str, Decimal] | None = None
    sector_counts: Mapping[str, int] | None = None


_OPEN_LIMIT_UP_THRESHOLD = 0.299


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
    sector: str = ""
    entry_atr_pct: float | None = None
    lower_limit: int | None = None
    upper_limit: int | None = None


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

    def build_gap_emergency_sell_decisions(
        self,
        *,
        trade_date: date,
        positions: Sequence[BrokerPosition],
        quotes: Mapping[str, Quote],
        market_state: MarketState,
        skip_symbols: AbstractSet[str] = frozenset(),
    ) -> list[AdapterDecision]:
        """09:00 시가 갭하락 비상 손절 결정을 산출한다(전일 이전 진입 보유분 한정)."""
        gap_stop_pct = self._def.sizing.gap_emergency_stop_pct
        if gap_stop_pct is None or gap_stop_pct <= 0.0:
            return []
        out: list[AdapterDecision] = []
        stop_factor = Decimal("1") - Decimal(str(gap_stop_pct))
        for pos in positions:
            if pos.quantity <= 0 or pos.code in skip_symbols:
                continue
            meta = self._store.get_position_meta(pos.code)
            if meta is None or meta.entry_date >= trade_date:
                continue
            quote = quotes.get(pos.code)
            if quote is None:
                continue
            open_px = quote.open_price if quote.open_price > 0 else quote.current_price
            avg_px = pos.avg_price if pos.avg_price > 0 else meta.avg_price
            if open_px <= 0 or avg_px <= 0:
                continue
            stop_px = Decimal(avg_px) * stop_factor
            if Decimal(open_px) > stop_px:
                continue
            out.append(
                AdapterDecision(
                    symbol=pos.code,
                    as_of=trade_date,
                    action=SignalAction.SELL,
                    reason=f"gap_emergency_stop: open={open_px}<=stop={stop_px:.2f}",
                    market_state=market_state,
                    intent=OrderIntent(
                        order_id=f"{pos.code}-GAPSTOP-{trade_date.isoformat()}",
                        symbol=pos.code,
                        side=Side.SELL,
                        quantity=Decimal(pos.quantity),
                    ),
                    sell_ratio=1.0,
                    triggers_stop_lockout=True,
                    reference_price=Decimal(open_px),
                    sector=meta.sector,
                    entry_atr_pct=meta.entry_atr_pct,
                )
            )
        return out

    def _adjust_buy_for_open_quote(
        self,
        decision: AdapterDecision,
        intent: OrderIntent,
        quote: Quote,
        open_px: int,
        available_orderable_cash: int | None,
    ) -> tuple[AdapterDecision | None, str | None]:
        prev_close = quote.prev_close if quote.prev_close > 0 else int(decision.reference_price)
        open_gap = (open_px / prev_close) - 1.0 if prev_close > 0 else 0.0
        if open_gap >= _OPEN_LIMIT_UP_THRESHOLD or (
            quote.upper_limit > 0 and open_px >= quote.upper_limit
        ):
            return None, "limit_up_blocked"
        max_gap = self._def.sizing.max_open_gap_pct
        if max_gap is not None and open_gap > max_gap:
            return None, f"open_gap_blocked: gap={open_gap:.4f}"

        limit_px = self._bridge.compute_limit_price_for_symbol(
            decision.symbol, Decimal(open_px), Side.BUY
        )
        if quote.upper_limit > 0:
            limit_px = min(limit_px, quote.upper_limit)

        orig_qty = floor_share_quantity(intent.quantity)
        orig_budget = (
            orig_qty * int(decision.reference_price)
            if decision.reference_price > 0
            else orig_qty * open_px
        )
        if orig_budget <= 0:
            return None, "invalid_budget"
        new_qty = min(orig_qty, orig_budget // open_px)
        if available_orderable_cash is not None:
            unit_cost = Decimal(limit_px) * (
                Decimal("1") + Decimal(str(self._def.sizing.cost_buffer_pct))
            )
            cash_qty = int(
                (Decimal(max(0, available_orderable_cash)) / unit_cost).to_integral_value(
                    rounding=ROUND_FLOOR
                )
            )
            new_qty = min(new_qty, cash_qty)
        if new_qty <= 0:
            return None, "insufficient_orderable_cash"

        adjusted_intent = OrderIntent(
            order_id=intent.order_id,
            symbol=decision.symbol,
            side=Side.BUY,
            quantity=Decimal(new_qty),
            created_at=intent.created_at,
        )
        upper_limit = quote.upper_limit if quote.upper_limit > 0 else None
        return (
            replace(
                decision,
                intent=adjusted_intent,
                reference_price=Decimal(open_px),
                upper_limit=upper_limit,
            ),
            None,
        )

    def adjust_decision_for_open_quote(
        self,
        decision: AdapterDecision,
        quote: Quote,
        *,
        available_orderable_cash: int | None = None,
    ) -> tuple[AdapterDecision | None, str | None]:
        """09:00 시가 기준으로 상한가/갭과열 차단, 예산·주문가능현금 수량 재계산을 수행한다."""
        if decision.intent is None:
            return None, "missing_intent"
        open_px = quote.open_price if quote.open_price > 0 else quote.current_price
        if open_px <= 0:
            return None, "invalid_open_price"
        if decision.action == SignalAction.SELL:
            eff_px = max(open_px, quote.lower_limit) if quote.lower_limit > 0 else open_px
            lower_limit = quote.lower_limit if quote.lower_limit > 0 else None
            warning = (
                "limit_down_warning"
                if (quote.lower_limit > 0 and open_px <= quote.lower_limit)
                else None
            )
            return replace(
                decision, reference_price=Decimal(eff_px), lower_limit=lower_limit
            ), warning
        return self._adjust_buy_for_open_quote(
            decision, decision.intent, quote, open_px, available_orderable_cash
        )

    def estimate_buy_cash_needed(self, decision: AdapterDecision) -> int:
        """BUY 주문 제출 후 예약 차감할 예상 소요 현금(비용 버퍼 포함)을 계산한다."""
        if (
            decision.intent is None
            or decision.intent.side != Side.BUY
            or decision.reference_price <= 0
        ):
            return 0
        qty = floor_share_quantity(decision.intent.quantity)
        if qty <= 0:
            return 0
        limit_px = self._bridge.compute_limit_price_for_symbol(
            decision.symbol, decision.reference_price, Side.BUY
        )
        unit_cost = Decimal(limit_px) * (
            Decimal("1") + Decimal(str(self._def.sizing.cost_buffer_pct))
        )
        return int((Decimal(qty) * unit_cost).to_integral_value(rounding=ROUND_CEILING))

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
                    triggers_stop_lockout=is_stop_lockout_reason(reason),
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
                        sector=sector_map.get(buy_order.symbol, "") if sector_map else "",
                        entry_atr_pct=atr_map.get(buy_order.symbol) if atr_map else None,
                    )
                )
        return out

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
                self._store.record_sell_fill(decision.symbol, filled_qty=delta_qty)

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
        for stored in open_orders:
            b_ord = broker_orders.get(stored.order_id)
            if b_ord is not None:
                b_status_obj = getattr(b_ord, "status", None)
                raw_st = getattr(b_status_obj, "value", b_status_obj)
                live_st = status_map.get(str(raw_st).upper(), LiveOrderStatus.PENDING)
                filled_qty = int(getattr(b_ord, "filled_quantity", 0) or 0)
                raw_px = getattr(b_ord, "price", None)
                fill_px = int(raw_px) if raw_px is not None else (stored.price or 0)
                dec = self._decision_from_stored_order(stored, as_of)
                side = Side.BUY if stored.side == BrokerOrderSide.BUY else Side.SELL
                prev_state = stored.state
                prev_filled = stored.filled_quantity
                self._apply_order_progress(
                    dec,
                    order_id=stored.order_id,
                    side=side,
                    status=live_st,
                    filled_qty=filled_qty,
                    fill_price=fill_px,
                    fill_date=as_of,
                )
                after = self._store.get_order(stored.order_id)
                if after is not None and (
                    after.state != prev_state or after.filled_quantity != prev_filled
                ):
                    updated += 1
            elif stored.updated_at.date() < as_of:
                term_state = (
                    StoredOrderState.FAILED
                    if stored.state == StoredOrderState.PENDING
                    else StoredOrderState.CANCELLED
                )
                self._store.transition_order(stored.order_id, term_state)
                updated += 1
        return updated

    async def submit_decision(  # noqa: PLR0913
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

    async def _lookup_broker_filled_qty(self, order_ids: AbstractSet[str]) -> dict[str, int]:
        out: dict[str, int] = {}
        get_orders_fn = getattr(self._broker, "get_today_orders", None)
        if not callable(get_orders_fn):
            return out
        try:
            for b_ord in await get_orders_fn():
                oid = str(getattr(b_ord, "order_id", ""))
                if oid in order_ids:
                    out[oid] = int(getattr(b_ord, "filled_quantity", 0) or 0)
        except Exception:
            logger.exception("Failed to refresh broker filled quantities after reprice")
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
        real_fills = await self._lookup_broker_filled_qty(all_ids)
        old_filled = max(cur_filled, real_fills.get(cur_order_id, cur_filled))

        cancelled_ids = list(retry_res.cancelled_order_ids)
        cumulative_cancelled_filled = 0
        for cid in cancelled_ids:
            cid_filled = (
                old_filled if cid == cur_order_id else real_fills.get(cid, 0)
            )
            cumulative_cancelled_filled += cid_filled
            if self._store.get_order(cid) is None:
                cid_qty = max(1, submitted_qty - (cumulative_cancelled_filled - cid_filled))
                self._store.create_order(
                    order_id=cid,
                    code=decision.symbol,
                    side=BrokerOrderSide.SELL,
                    quantity=cid_qty,
                    price=next_price,
                    state=StoredOrderState.SUBMITTED,
                    meta=self._decision_meta(decision),
                )
            self._apply_order_progress(
                decision,
                order_id=cid,
                side=side,
                status=LiveOrderStatus.CANCELLED,
                filled_qty=cid_filled,
                fill_price=next_price,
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
                    fill_price=next_price,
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
            if self._store.get_order(new_order_id) is None:
                self._store.create_order(
                    order_id=new_order_id,
                    code=decision.symbol,
                    side=BrokerOrderSide.SELL,
                    quantity=reprice_qty,
                    price=next_price,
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
                return new_order_id, LiveOrderStatus.PENDING, next_price
            self._apply_order_progress(
                decision,
                order_id=new_order_id,
                side=side,
                status=final_st,
                filled_qty=final_qty,
                fill_price=next_price,
                fill_date=fill_date,
            )
            return new_order_id, final_st, next_price

        if term_st is not None or retry_res.filled:
            final_st = term_st if term_st is not None else LiveOrderStatus.FILLED
            final_qty = old_filled if term_st is not None else submitted_qty
            self._apply_order_progress(
                decision,
                order_id=cur_order_id,
                side=side,
                status=final_st,
                filled_qty=final_qty,
                fill_price=next_price,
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
