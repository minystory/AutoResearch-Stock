"""Backtest Engine — 모듈 오케스트레이터 (4계층 실전형 확장 포함).

06_BACKTEST_ENGINE.md §1~§45 및 ADR-040 근거.

Event-driven 9-stage loop:
  Clock → Fill 이전 주문 → Portfolio 갱신 → MTM → Strategy(Exit 우선 → Entry) →
  Risk → Portfolio Target → 주문 예약 → Equity 기록
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from trading_engine.backtest.engine_handlers import BacktestHandlersMixin
from trading_engine.backtest.engine_helpers import (
    _build_universe_stats,
    _resolve_buy_qty,
    _resolve_slot_qty,
    _to_risk_snapshot,
)
from trading_engine.backtest.engine_types import (
    BacktestResult,
    EquityPoint,
    Trade,
)
from trading_engine.backtest.rebalance import (
    RebalanceConfig,
    RebalanceRequest,
)
from trading_engine.common import Money, Side
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.portfolio.portfolio_snapshot import (
    PortfolioSnapshot,
)
from trading_engine.risk.risk_manager import RiskManager
from trading_engine.risk.risk_models import (
    MarketSnapshot,
    ProposedOrder,
    RiskCheckRequest,
)
from trading_engine.strategy.market_state import RegimeGate

logger = logging.getLogger(__name__)

__all__ = [
    "BacktestConfig",
    "BacktestEngine",
    "BacktestResult",
    "EquityPoint",
    "Trade",
]


@dataclass(frozen=True)
class BacktestConfig:
    initial_capital: Money
    start_date: datetime
    end_date: datetime
    symbols: list[str] = field(default_factory=list)
    # None이면 기존 Baseline 동작(10주 고정 x 레짐 스케일) 유지, 정수면 slot 예산 배분
    slot_count: int | None = None


class BacktestEngine(BacktestHandlersMixin):
    """백테스트 실행 엔진 (06_BACKTEST_ENGINE §2, ADR-040).

    각 모듈의 내부 로직을 직접 구현하지 않고 오케스트레이션만 수행한다.
    """

    def __init__(
        self,
        config: BacktestConfig,
        portfolio: PortfolioManager,
        execution: ExecutionSimulator,
        risk: RiskManager | None = None,
    ) -> None:
        self._config = config
        self._portfolio = portfolio
        self._execution = execution
        self._risk = risk or RiskManager()
        self._trades: list[Trade] = []
        self._equity_curve: list[EquityPoint] = []
        self._open_trade_meta: dict[str, dict[str, Any]] = {}
        self._pending_exit_reasons: dict[str, str] = {}
        self._run_max_open_gap_pct: Decimal | None = None

    def run(  # noqa: PLR0912, PLR0913, PLR0915
        self,
        timeline: list[datetime],
        get_bar: Callable[[str, datetime], ExecutionBar],
        get_signal: Callable[[str, datetime], Any] | None = None,
        get_regime: Callable[[datetime], RegimeGate | None] | None = None,
        *,
        get_universe: Callable[[datetime], Sequence[str]] | None = None,
        get_order_qty: (
            Callable[[str, datetime, ExecutionBar, PortfolioSnapshot, RegimeGate | None], Decimal]
            | None
        ) = None,
        max_daily_new_positions: int | None = None,
        get_prev_close: Callable[[str, datetime], Decimal | None] | None = None,
        on_trade_closed: Callable[[Trade], None] | None = None,
        enable_daily_mtm: bool = True,
        max_open_gap_pct: Decimal | None = None,
        enable_daily_loss_guard: bool = False,
        max_missing_bars_for_delist: int | None = None,
        delist_recovery_ratio: Decimal = Decimal("0"),
        gap_emergency_stop_pct: Decimal | None = None,
        get_target_weights: (
            Callable[[datetime, PortfolioSnapshot, RegimeGate | None], Mapping[str, Decimal]]
            | None
        ) = None,
        rebalance_config: RebalanceConfig | None = None,
        is_rebalance_day: Callable[[datetime, int], bool] | None = None,
        get_uptrend_symbols: Callable[[datetime], AbstractSet[str]] | None = None,
        get_adtv_20: Callable[[str, datetime], Decimal | None] | None = None,
        get_sector: Callable[[str], str] | None = None,
        cost_buffer_pct: Decimal = Decimal("0.003"),
        block_limit_down_sell: bool = False,
        block_zero_volume: bool = False,
        on_sell_filled: Callable[[Trade], None] | None = None,
    ) -> BacktestResult:
        if max_open_gap_pct is not None and max_open_gap_pct < Decimal("0"):
            raise ValueError(f"max_open_gap_pct는 0 이상이어야 합니다: {max_open_gap_pct}")
        if max_open_gap_pct is not None and get_prev_close is None:
            raise ValueError("max_open_gap_pct 사용 시 get_prev_close 콜백이 필요합니다.")
        if max_missing_bars_for_delist is not None and max_missing_bars_for_delist < 1:
            raise ValueError("max_missing_bars_for_delist는 1 이상이어야 합니다.")
        if delist_recovery_ratio < Decimal("0") or delist_recovery_ratio > Decimal("1"):
            raise ValueError(
                f"delist_recovery_ratio는 [0, 1] 범위여야 합니다: {delist_recovery_ratio}"
            )
        if gap_emergency_stop_pct is not None and not (
            Decimal("0") < gap_emergency_stop_pct < Decimal("1")
        ):
            raise ValueError(
                f"gap_emergency_stop_pct는 (0, 1) 범위여야 합니다: {gap_emergency_stop_pct}"
            )
        active_reb_cfg = rebalance_config or RebalanceConfig()
        if get_target_weights is not None:
            if active_reb_cfg.cadence_bars is None and is_rebalance_day is None:
                raise ValueError(
                    "rebalance_config.cadence_bars가 None이면 "
                    "is_rebalance_day 콜백이 필요합니다."
                )
            if active_reb_cfg.protect_profitable_uptrend and get_uptrend_symbols is None:
                raise ValueError(
                    "protect_profitable_uptrend=True 시 get_uptrend_symbols 콜백이 필요합니다."
                )
        pending_orders: list[OrderIntent] = []
        pending_buy_symbols: set[str] = set()
        slot_mode = self._config.slot_count is not None
        enhanced_mode = (
            slot_mode or get_universe is not None or get_order_qty is not None
        )
        daily_universe_counts: list[int] = []
        daily_buy_signal_counts: list[int] = []
        gap_skipped_count = 0
        limit_down_skipped_count = 0
        cash_skipped_count = 0
        delisted_forced_exits = 0
        missing_streaks: dict[str, int] = {}
        prev_sod_equity = self._risk.start_of_day_equity
        self._run_max_open_gap_pct = max_open_gap_pct
        try:
            for bar_idx, ts in enumerate(timeline):
                if enable_daily_loss_guard:
                    sod_equity = (
                        self._equity_curve[-1].total_equity
                        if self._equity_curve
                        else self._config.initial_capital
                    )
                    self._risk.set_start_of_day_equity(sod_equity)

                # 1. 이전 주문 체결 (§10 step 1-2)
                g_skip, ld_skip, cash_skip = self._fill_pending_orders(
                    pending_orders,
                    get_bar,
                    ts,
                    get_prev_close=get_prev_close,
                    on_trade_closed=on_trade_closed,
                    on_sell_filled=on_sell_filled,
                    block_limit_down_sell=block_limit_down_sell,
                    block_zero_volume=block_zero_volume,
                )
                gap_skipped_count += g_skip
                limit_down_skipped_count += ld_skip
                cash_skipped_count += cash_skip
                pending_orders.clear()
                pending_buy_symbols.clear()

                # 1a. Open Phase 갭하락 비상 손절 (전일 이전 진입 보유분만, 인과적 시가 체결)
                if gap_emergency_stop_pct is not None:
                    _trig, ld_gap_skip = self._handle_gap_emergency_stops(
                        ts=ts,
                        get_bar=get_bar,
                        stop_pct=gap_emergency_stop_pct,
                        on_trade_closed=on_trade_closed,
                        on_sell_filled=on_sell_filled,
                        get_prev_close=get_prev_close,
                        block_limit_down_sell=block_limit_down_sell,
                        block_zero_volume=block_zero_volume,
                    )
                    limit_down_skipped_count += ld_gap_skip

                # 1b. 장기 거래정지/상장폐지 포지션 강제 정리 가드
                if max_missing_bars_for_delist is not None:
                    delisted_forced_exits += self._handle_delisted_positions(
                        ts=ts,
                        get_bar=get_bar,
                        missing_streaks=missing_streaks,
                        max_missing_bars=max_missing_bars_for_delist,
                        recovery_ratio=delist_recovery_ratio,
                        on_trade_closed=on_trade_closed,
                        on_sell_filled=on_sell_filled,
                    )

                # 2. 일일 MTM (§10 step 4) — 거래정지/결측 시 직전 평가가 유지
                self._record_equity(ts, get_bar=get_bar if enable_daily_mtm else None)

                # 3. 레짐 위기 체크
                regime = get_regime(ts) if get_regime is not None else None
                if regime is not None and regime.forced_reduce_pct >= 1.0:
                    pending_orders.extend(self._crisis_sell_orders(ts))
                    continue

                # 3b. 정기 리밸런싱 모드 (get_target_weights 제공 시, 기존 run() 0-diff 유지)
                if get_target_weights is not None:
                    reb_due = (
                        is_rebalance_day(ts, bar_idx)
                        if is_rebalance_day is not None
                        else (
                            active_reb_cfg.cadence_bars is not None
                            and bar_idx % active_reb_cfg.cadence_bars == 0
                        )
                    )
                    if reb_due:
                        snap = self._portfolio.snapshot(ts)
                        self._schedule_rebalance_step(
                            RebalanceRequest(
                                ts=ts,
                                snapshot=snap,
                                positions=self._portfolio.get_positions(),
                                target_weights=get_target_weights(ts, snap, regime),
                                get_bar=get_bar,
                                risk_manager=self._risk,
                                config=active_reb_cfg,
                                uptrend_symbols=(
                                    get_uptrend_symbols(ts)
                                    if get_uptrend_symbols is not None
                                    else None
                                ),
                                get_sector=get_sector,
                                get_adtv_20=get_adtv_20,
                            ),
                            pending_orders=pending_orders,
                            daily_universe_counts=daily_universe_counts,
                            daily_buy_signal_counts=daily_buy_signal_counts,
                        )
                    if active_reb_cfg.allow_non_rebalance_exits and get_signal is not None:
                        self._schedule_held_exits(
                            ts=ts,
                            get_signal=get_signal,
                            pending_orders=pending_orders,
                            skip_symbols={o.symbol for o in pending_orders},
                        )
                    continue

                if not get_signal:
                    continue

                # 4. Exit 우선 평가 (보유 포지션은 유니버스 이탈과 무관하게 청산 기회 보장)
                pending_sell_symbols = self._schedule_held_exits(
                    ts=ts,
                    get_signal=get_signal,
                    pending_orders=pending_orders,
                )

                # 5. Entry 평가 (동적 유니버스 또는 고정 symbols)
                candidate_symbols = (
                    get_universe(ts) if get_universe is not None else self._config.symbols
                )
                daily_universe_counts.append(len(candidate_symbols))
                reserved_cash = Decimal("0")
                reserved_sec_exp: dict[str, Decimal] = {}
                reserved_sec_cnt: dict[str, int] = {}
                daily_new_entries = 0
                daily_buy_signals = 0
                track_sectors = (
                    get_sector is not None
                    or self._risk.config.max_sector_pct is not None
                    or self._risk.config.max_sector_positions is not None
                )
                exec_cm = getattr(self._execution, "cost_model", None)
                min_exec_buf = (
                    exec_cm.slippage_rate + exec_cm.fee_rate
                    if exec_cm is not None
                    else Decimal("0")
                )
                unit_buf = Decimal("1") + max(cost_buffer_pct, min_exec_buf)

                for symbol in candidate_symbols:
                    if symbol in pending_sell_symbols or symbol in pending_buy_symbols:
                        continue
                    if self._portfolio.get_position(symbol) is not None:
                        continue
                    if (
                        max_daily_new_positions is not None
                        and daily_new_entries >= max_daily_new_positions
                    ):
                        break

                    signal = get_signal(symbol, ts)
                    if signal is None or signal.action.value != "BUY":
                        continue
                    daily_buy_signals += 1

                    if enhanced_mode:
                        max_positions = self._risk.max_positions
                        occupied = {
                            p.symbol for p in self._portfolio.get_positions()
                        } | pending_buy_symbols
                        if len(occupied) >= max_positions:
                            continue

                    bar = get_bar(symbol, ts)
                    base_snap = self._portfolio.snapshot(ts)
                    sec_exp: dict[str, Decimal] = {}
                    sec_cnt: dict[str, int] = {}
                    if track_sectors:
                        for p in self._portfolio.get_positions():
                            if p.quantity <= 0:
                                continue
                            s_raw = get_sector(p.symbol) if get_sector is not None else ""
                            s_key = s_raw.strip() or "UNKNOWN"
                            sec_exp[s_key] = (
                                sec_exp.get(s_key, Decimal("0")) + p.quantity * p.current_price
                            )
                            sec_cnt[s_key] = sec_cnt.get(s_key, 0) + 1
                        for s_key, add_v in reserved_sec_exp.items():
                            sec_exp[s_key] = sec_exp.get(s_key, Decimal("0")) + add_v
                        for s_key, add_c in reserved_sec_cnt.items():
                            sec_cnt[s_key] = sec_cnt.get(s_key, 0) + add_c

                    eff_cash = max(Decimal("0"), base_snap.cash - reserved_cash)
                    eff_snap = PortfolioSnapshot(
                        timestamp=base_snap.timestamp,
                        cash=eff_cash,
                        equity=base_snap.equity,
                        realized_pnl=base_snap.realized_pnl,
                        unrealized_pnl=base_snap.unrealized_pnl,
                        total_exposure=base_snap.total_exposure + reserved_cash,
                        position_count=base_snap.position_count
                        + (len(pending_buy_symbols) if enhanced_mode else 0),
                        peak_equity=base_snap.peak_equity,
                        drawdown=base_snap.drawdown,
                        sector_exposures=sec_exp,
                        sector_counts=sec_cnt,
                    )

                    if get_order_qty is not None:
                        base_qty = get_order_qty(symbol, ts, bar, eff_snap, regime)
                    elif slot_mode:
                        est_px = (
                            bar.close if (get_universe is not None and bar.close > 0) else bar.open
                        )
                        base_qty = _resolve_slot_qty(
                            eff_snap,
                            est_px,
                            int(self._config.slot_count or 1),
                            regime,
                        )
                    else:
                        base_qty = _resolve_buy_qty(regime)

                    if base_qty <= 0:
                        continue

                    est_price = (
                        bar.close
                        if (enhanced_mode and bar.close > 0)
                        else bar.open
                    )
                    order = OrderIntent(
                        order_id=f"{symbol}-B-{ts.isoformat()}",
                        symbol=symbol,
                        side=Side.BUY,
                        quantity=base_qty,
                    )
                    existing_pos = self._portfolio.get_position(symbol)
                    sym_exposure = (
                        existing_pos.quantity * existing_pos.current_price
                        if (enhanced_mode and existing_pos is not None)
                        else (Decimal("0") if enhanced_mode else None)
                    )
                    sym_sector = get_sector(symbol) if get_sector is not None else ""
                    sym_adtv = get_adtv_20(symbol, ts) if get_adtv_20 is not None else None
                    decision = self._risk.evaluate(
                        RiskCheckRequest(
                            order=ProposedOrder(
                                symbol=symbol,
                                side=Side.BUY,
                                quantity=base_qty,
                                estimated_price=est_price,
                                current_symbol_exposure=sym_exposure,
                                sector=sym_sector,
                            ),
                            portfolio=_to_risk_snapshot(eff_snap),
                            market=MarketSnapshot(
                                symbol=symbol, last_price=bar.close, adtv_20=sym_adtv
                            ),
                            risk_config=self._risk.config,
                        )
                    )
                    if decision.approved:
                        approved_qty = decision.approved_quantity if enhanced_mode else base_qty
                        if approved_qty <= 0:
                            continue
                        if enhanced_mode:
                            order = OrderIntent(
                                order_id=order.order_id,
                                symbol=symbol,
                                side=Side.BUY,
                                quantity=approved_qty,
                            )
                            reserved_cash += approved_qty * est_price * unit_buf
                            if track_sectors:
                                s_key = sym_sector.strip() or "UNKNOWN"
                                reserved_sec_exp[s_key] = (
                                    reserved_sec_exp.get(s_key, Decimal("0"))
                                    + approved_qty * est_price
                                )
                                reserved_sec_cnt[s_key] = reserved_sec_cnt.get(s_key, 0) + 1
                        pending_buy_symbols.add(symbol)
                        pending_orders.append(order)
                        daily_new_entries += 1

                daily_buy_signal_counts.append(daily_buy_signals)
        finally:
            self._run_max_open_gap_pct = None
            if enable_daily_loss_guard:
                self._risk.set_start_of_day_equity(prev_sod_equity)

        final_prices = {
            p.symbol: p.current_price
            for p in self._portfolio.get_positions()
            if p.current_price > 0
        }
        final_equity = self._portfolio.get_equity(final_prices)
        total_return_pct = float(
            (final_equity - self._config.initial_capital)
            / self._config.initial_capital
            * 100
        )
        return BacktestResult(
            initial_capital=self._config.initial_capital,
            final_equity=final_equity,
            total_return_pct=total_return_pct,
            trades=list(self._trades),
            equity_curve=list(self._equity_curve),
            universe_stats=_build_universe_stats(
                daily_universe_counts,
                daily_buy_signal_counts,
                gap_skipped_count=gap_skipped_count,
                limit_down_skipped_count=limit_down_skipped_count,
                cash_skipped_count=cash_skipped_count,
                delisted_forced_exits=delisted_forced_exits,
            ),
        )
