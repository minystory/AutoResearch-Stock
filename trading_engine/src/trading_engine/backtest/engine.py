"""Backtest Engine — 모듈 오케스트레이터 (4계층 실전형 확장 포함).

06_BACKTEST_ENGINE.md §1~§45 및 ADR-040 근거.

Event-driven 9-stage loop:
  Clock → Fill 이전 주문 → Portfolio 갱신 → MTM → Strategy(Exit 우선 → Entry) →
  Risk → Portfolio Target → 주문 예약 → Equity 기록
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from statistics import median
from typing import Any

from trading_engine.backtest.rebalance import (
    RebalanceConfig,
    RebalanceRequest,
    plan_rebalance_orders,
)
from trading_engine.common import ExecutionStatus, Fill, Money, Side
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.execution_simulator import (
    LIMIT_DOWN_REJECTION_PREFIX,
    LIMIT_UP_REJECTION_PREFIX,
    OPEN_GAP_REJECTION_PREFIX,
    ExecutionSimulator,
)
from trading_engine.portfolio.portfolio_errors import (
    ExcessiveSellError,
    InsufficientCashError,
    PositionNotFoundError,
)
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.portfolio.portfolio_snapshot import (
    PortfolioSnapshot,
)
from trading_engine.portfolio.portfolio_snapshot import (
    PortfolioSnapshot as RiskPortfolioSnapshot,
)
from trading_engine.risk.risk_manager import RiskManager
from trading_engine.risk.risk_models import (
    MarketSnapshot,
    ProposedOrder,
    RiskCheckRequest,
)
from trading_engine.strategy.market_state import RegimeGate

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BacktestConfig:
    initial_capital: Money
    start_date: datetime
    end_date: datetime
    symbols: list[str] = field(default_factory=list)
    # None이면 기존 Baseline 동작(10주 고정 x 레짐 스케일) 유지, 정수면 slot 예산 배분
    slot_count: int | None = None


@dataclass
class EquityPoint:
    timestamp: datetime
    cash: Money
    invested_value: Money = Decimal("0")
    total_equity: Money = Decimal("0")


@dataclass
class Trade:
    trade_id: str
    symbol: str
    entry_timestamp: datetime
    entry_price: Money
    entry_quantity: Money
    exit_timestamp: datetime | None = None
    exit_price: Money | None = None
    exit_reason: str | None = None
    net_pnl: Money = Decimal("0")
    roundtrip_net_pnl: Money | None = None
    fee: Money = Decimal("0")
    tax: Money = Decimal("0")
    slippage: Money = Decimal("0")
    buy_fee: Money = Decimal("0")
    buy_slippage: Money = Decimal("0")


@dataclass
class BacktestResult:
    initial_capital: Money
    final_equity: Money
    total_return_pct: float = 0.0
    trades: list[Trade] = field(default_factory=list)
    equity_curve: list[EquityPoint] = field(default_factory=list)
    universe_stats: dict[str, float | int] = field(default_factory=dict)


class BacktestEngine:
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

    def _schedule_held_exits(
        self,
        *,
        ts: datetime,
        get_signal: Callable[[str, datetime], Any],
        pending_orders: list[OrderIntent],
        skip_symbols: AbstractSet[str] = frozenset(),
    ) -> set[str]:
        held_symbols = [p.symbol for p in self._portfolio.get_positions()]
        pending_sell_symbols: set[str] = set()
        for symbol in held_symbols:
            if symbol in skip_symbols:
                continue
            signal = get_signal(symbol, ts)
            if signal is None or signal.action.value != "SELL":
                continue
            pos = self._portfolio.get_position(symbol)
            if pos is None:
                continue
            reason = getattr(signal, "reason", "") or "signal_exit"
            raw_ratio = getattr(signal, "sell_ratio", 1.0)
            sell_qty = pos.quantity
            if (
                isinstance(raw_ratio, (int, float))
                and not isinstance(raw_ratio, bool)
                and math.isfinite(raw_ratio)
                and 0.0 < float(raw_ratio) < 1.0
            ):
                floored = int(pos.quantity * Decimal(str(raw_ratio)))
                if 1 <= floored < pos.quantity:
                    sell_qty = Decimal(floored)
            self._pending_exit_reasons[symbol] = str(reason)
            pending_orders.append(
                OrderIntent(
                    order_id=f"{symbol}-S-{ts.isoformat()}",
                    symbol=symbol,
                    side=Side.SELL,
                    quantity=sell_qty,
                )
            )
            pending_sell_symbols.add(symbol)
        return pending_sell_symbols

    def _schedule_rebalance_step(
        self,
        request: RebalanceRequest,
        *,
        pending_orders: list[OrderIntent],
        daily_universe_counts: list[int],
        daily_buy_signal_counts: list[int],
    ) -> None:
        daily_universe_counts.append(len(request.target_weights))
        plan = plan_rebalance_orders(request)
        for sell_order, reason in plan.sell_orders:
            self._pending_exit_reasons[sell_order.symbol] = reason
            pending_orders.append(sell_order)
        pending_orders.extend(plan.buy_orders)
        daily_buy_signal_counts.append(len(plan.buy_orders))

    def _record_rejected_order(
        self, order: OrderIntent, reason: str | None
    ) -> tuple[int, int]:
        if order.side == Side.SELL:
            self._pending_exit_reasons.pop(order.symbol, None)
            ld_skip = 1 if reason and reason.startswith(LIMIT_DOWN_REJECTION_PREFIX) else 0
            logger.debug("sell order rejected: %s %s (%s)", order.order_id, order.symbol, reason)
            return 0, ld_skip
        gap_skip = 0
        if reason:
            is_limit_up = reason.startswith(LIMIT_UP_REJECTION_PREFIX)
            if reason.startswith(OPEN_GAP_REJECTION_PREFIX) or is_limit_up:
                gap_skip = 1
            logger.debug("buy order rejected: %s %s (%s)", order.order_id, order.symbol, reason)
        return gap_skip, 0

    def _fill_pending_orders(  # noqa: PLR0913
        self,
        pending_orders: list[OrderIntent],
        get_bar: Callable[[str, datetime], ExecutionBar],
        ts: datetime,
        *,
        get_prev_close: Callable[[str, datetime], Decimal | None] | None = None,
        on_trade_closed: Callable[[Trade], None] | None = None,
        on_sell_filled: Callable[[Trade], None] | None = None,
        block_limit_down_sell: bool = False,
        block_zero_volume: bool = False,
    ) -> tuple[int, int, int]:
        gap_skipped = 0
        limit_down_skipped = 0
        cash_skipped = 0
        gap_limit = self._run_max_open_gap_pct
        for order in pending_orders:
            bar = get_bar(order.symbol, ts)
            prev_close = get_prev_close(order.symbol, ts) if get_prev_close is not None else None
            status, fill, reason = self._execution.execute(
                order,
                bar,
                prev_close=prev_close,
                max_open_gap_pct=gap_limit,
                block_limit_down_sell=block_limit_down_sell,
                block_zero_volume=block_zero_volume,
            )
            if status != ExecutionStatus.FILLED or fill is None:
                g_add, ld_add = self._record_rejected_order(order, reason)
                gap_skipped += g_add
                limit_down_skipped += ld_add
                continue
            try:
                if fill.side == Side.BUY:
                    self._portfolio.apply_buy(fill)
                    pos = self._portfolio.get_position(fill.symbol)
                    meta = self._open_trade_meta.get(fill.symbol)
                    if meta is None:
                        self._open_trade_meta[fill.symbol] = {
                            "entry_timestamp": fill.timestamp,
                            "entry_price": pos.average_entry_price if pos else fill.price,
                            "buy_fee": fill.fee,
                            "buy_slippage": fill.slippage,
                        }
                    else:
                        meta["entry_price"] = pos.average_entry_price if pos else fill.price
                        meta["buy_fee"] = meta["buy_fee"] + fill.fee
                        meta["buy_slippage"] = (
                            meta.get("buy_slippage", Decimal("0")) + fill.slippage
                        )
                else:
                    self._apply_filled_sell(
                        fill,
                        on_sell_filled=on_sell_filled,
                        on_trade_closed=on_trade_closed,
                    )
            except (InsufficientCashError, PositionNotFoundError, ExcessiveSellError) as e:
                if isinstance(e, InsufficientCashError):
                    cash_skipped += 1
                logger.warning("order skipped: %s %s (%s)", order.order_id, order.symbol, e)
        return gap_skipped, limit_down_skipped, cash_skipped

    def _apply_filled_sell(
        self,
        fill: Fill,
        *,
        on_sell_filled: Callable[[Trade], None] | None,
        on_trade_closed: Callable[[Trade], None] | None,
    ) -> None:
        pos_before = self._portfolio.get_position(fill.symbol)
        pre_qty = pos_before.quantity if pos_before is not None else fill.quantity
        res = self._portfolio.apply_sell(fill)
        exit_reason = self._pending_exit_reasons.pop(fill.symbol, "signal_exit")
        meta = self._open_trade_meta.get(fill.symbol)
        is_partial = fill.quantity < pre_qty and meta is not None
        if is_partial and meta is not None:
            buy_fee_share = meta["buy_fee"] * fill.quantity / pre_qty
            buy_slip_share = meta.get("buy_slippage", Decimal("0")) * fill.quantity / pre_qty
            leg_pnl = res.realized_pnl - buy_fee_share
            meta["buy_fee"] = meta["buy_fee"] - buy_fee_share
            meta["buy_slippage"] = meta.get("buy_slippage", Decimal("0")) - buy_slip_share
            meta["leg_pnl_sum"] = meta.get("leg_pnl_sum", Decimal("0")) + leg_pnl
            entry_ts = meta["entry_timestamp"]
            entry_px = meta["entry_price"]
            roundtrip_pnl: Decimal | None = None
        else:
            meta = self._open_trade_meta.pop(fill.symbol, None)
            buy_fee_share = meta["buy_fee"] if meta is not None else Decimal("0")
            buy_slip_share = (
                meta.get("buy_slippage", Decimal("0")) if meta is not None else Decimal("0")
            )
            entry_ts = meta["entry_timestamp"] if meta is not None else fill.timestamp
            entry_px = meta["entry_price"] if meta is not None else fill.price
            leg_pnl = res.realized_pnl - buy_fee_share
            roundtrip_pnl = (
                meta.get("leg_pnl_sum", Decimal("0")) + leg_pnl if meta is not None else None
            )
        trade = Trade(
            trade_id=fill.order_id,
            symbol=fill.symbol,
            entry_timestamp=entry_ts,
            entry_price=entry_px,
            entry_quantity=fill.quantity,
            exit_timestamp=fill.timestamp,
            exit_price=fill.price,
            exit_reason=exit_reason,
            net_pnl=leg_pnl,
            roundtrip_net_pnl=roundtrip_pnl,
            fee=buy_fee_share + fill.fee,
            tax=fill.tax,
            slippage=buy_slip_share + fill.slippage,
            buy_fee=buy_fee_share,
            buy_slippage=buy_slip_share,
        )
        self._trades.append(trade)
        if on_sell_filled is not None:
            on_sell_filled(trade)
        if not is_partial and on_trade_closed is not None:
            on_trade_closed(trade)

    def _handle_gap_emergency_stops(  # noqa: PLR0913
        self,
        *,
        ts: datetime,
        get_bar: Callable[[str, datetime], ExecutionBar],
        stop_pct: Decimal,
        on_trade_closed: Callable[[Trade], None] | None,
        on_sell_filled: Callable[[Trade], None] | None = None,
        get_prev_close: Callable[[str, datetime], Decimal | None] | None = None,
        block_limit_down_sell: bool = False,
        block_zero_volume: bool = False,
    ) -> tuple[int, int]:
        """전일 이전 진입 포지션이 당일 시가에서 -stop_pct 이하로 갭하락 시 시가 즉시 청산."""
        triggered = 0
        limit_down_skipped = 0
        for pos in self._portfolio.get_positions():
            if pos.entry_timestamp is None or pos.entry_timestamp >= ts:
                continue
            bar = get_bar(pos.symbol, ts)
            if bar.open <= 0 or pos.average_entry_price <= 0:
                continue
            stop_px = pos.average_entry_price * (Decimal("1") - stop_pct)
            if bar.open > stop_px:
                continue
            order = OrderIntent(
                order_id=f"{pos.symbol}-GAPSTOP-{ts.isoformat()}",
                symbol=pos.symbol,
                side=Side.SELL,
                quantity=pos.quantity,
            )
            prev_close = get_prev_close(pos.symbol, ts) if get_prev_close is not None else None
            status, fill, reason = self._execution.execute(
                order,
                bar,
                prev_close=prev_close,
                block_limit_down_sell=block_limit_down_sell,
                block_zero_volume=block_zero_volume,
            )
            if status != ExecutionStatus.FILLED or fill is None:
                if reason and reason.startswith(LIMIT_DOWN_REJECTION_PREFIX):
                    limit_down_skipped += 1
                logger.debug("gap_emergency_stop skipped: %s (%s)", pos.symbol, reason)
                continue
            res = self._portfolio.apply_sell(fill)
            meta = self._open_trade_meta.pop(pos.symbol, None)
            self._pending_exit_reasons.pop(pos.symbol, None)
            buy_fee = meta["buy_fee"] if meta is not None else Decimal("0")
            buy_slip = meta.get("buy_slippage", Decimal("0")) if meta is not None else Decimal("0")
            entry_ts = meta["entry_timestamp"] if meta is not None else fill.timestamp
            entry_px = meta["entry_price"] if meta is not None else pos.average_entry_price
            leg_pnl = res.realized_pnl - buy_fee
            roundtrip_pnl = (
                meta.get("leg_pnl_sum", Decimal("0")) + leg_pnl
                if meta is not None
                else None
            )
            trade = Trade(
                trade_id=fill.order_id,
                symbol=fill.symbol,
                entry_timestamp=entry_ts,
                entry_price=entry_px,
                entry_quantity=fill.quantity,
                exit_timestamp=fill.timestamp,
                exit_price=fill.price,
                exit_reason=f"gap_emergency_stop: open={bar.open}<=stop={stop_px:.2f}",
                net_pnl=leg_pnl,
                roundtrip_net_pnl=roundtrip_pnl,
                fee=buy_fee + fill.fee,
                tax=fill.tax,
                slippage=buy_slip + fill.slippage,
                buy_fee=buy_fee,
                buy_slippage=buy_slip,
            )
            self._trades.append(trade)
            if on_sell_filled is not None:
                on_sell_filled(trade)
            if on_trade_closed is not None:
                on_trade_closed(trade)
            triggered += 1
        return triggered, limit_down_skipped

    def _handle_delisted_positions(  # noqa: PLR0913
        self,
        *,
        ts: datetime,
        get_bar: Callable[[str, datetime], ExecutionBar],
        missing_streaks: dict[str, int],
        max_missing_bars: int,
        recovery_ratio: Decimal,
        on_trade_closed: Callable[[Trade], None] | None,
        on_sell_filled: Callable[[Trade], None] | None = None,
    ) -> int:
        forced_exits = 0
        held = self._portfolio.get_positions()
        held_syms = {p.symbol for p in held}
        for sym in list(missing_streaks):
            if sym not in held_syms:
                del missing_streaks[sym]

        for pos in held:
            bar = get_bar(pos.symbol, ts)
            if bar.close > 0:
                missing_streaks[pos.symbol] = 0
                continue
            streak = missing_streaks.get(pos.symbol, 0) + 1
            missing_streaks[pos.symbol] = streak
            if streak < max_missing_bars:
                continue

            liq_price = pos.current_price * recovery_ratio
            forced_fill = Fill(
                fill_id=f"delist-{pos.symbol}-{ts.isoformat()}",
                order_id=f"{pos.symbol}-DELIST-{ts.isoformat()}",
                symbol=pos.symbol,
                side=Side.SELL,
                quantity=pos.quantity,
                price=liq_price,
                gross_value=liq_price * pos.quantity,
                fee=Decimal("0"),
                tax=Decimal("0"),
                slippage=Decimal("0"),
                timestamp=ts,
            )
            res = self._portfolio.apply_sell(forced_fill)
            meta = self._open_trade_meta.pop(pos.symbol, None)
            self._pending_exit_reasons.pop(pos.symbol, None)
            missing_streaks.pop(pos.symbol, None)
            buy_fee = meta["buy_fee"] if meta is not None else Decimal("0")
            buy_slip = meta.get("buy_slippage", Decimal("0")) if meta is not None else Decimal("0")
            entry_ts = meta["entry_timestamp"] if meta is not None else ts
            entry_px = meta["entry_price"] if meta is not None else pos.average_entry_price
            leg_pnl = res.realized_pnl - buy_fee
            roundtrip_pnl = (
                meta.get("leg_pnl_sum", Decimal("0")) + leg_pnl
                if meta is not None
                else None
            )
            trade = Trade(
                trade_id=forced_fill.order_id,
                symbol=pos.symbol,
                entry_timestamp=entry_ts,
                entry_price=entry_px,
                entry_quantity=pos.quantity,
                exit_timestamp=ts,
                exit_price=liq_price,
                exit_reason=f"delisted_forced_exit(missing={streak})",
                net_pnl=leg_pnl,
                roundtrip_net_pnl=roundtrip_pnl,
                fee=buy_fee,
                tax=Decimal("0"),
                slippage=buy_slip,
                buy_fee=buy_fee,
                buy_slippage=buy_slip,
            )
            self._trades.append(trade)
            if on_sell_filled is not None:
                on_sell_filled(trade)
            if on_trade_closed is not None:
                on_trade_closed(trade)
            forced_exits += 1
        return forced_exits

    def _crisis_sell_orders(self, ts: datetime) -> list[OrderIntent]:
        orders: list[OrderIntent] = []
        for pos in self._portfolio.get_positions():
            if pos.quantity > 0:
                self._pending_exit_reasons[pos.symbol] = "crisis_liquidation"
                orders.append(
                    OrderIntent(
                        order_id=f"{pos.symbol}-CRISIS-{ts.isoformat()}",
                        symbol=pos.symbol,
                        side=Side.SELL,
                        quantity=pos.quantity,
                    )
                )
        return orders

    def _record_equity(
        self,
        ts: datetime,
        *,
        get_bar: Callable[[str, datetime], ExecutionBar] | None = None,
    ) -> None:
        if get_bar is not None:
            mtm_prices: dict[str, Money] = {}
            for pos in self._portfolio.get_positions():
                bar = get_bar(pos.symbol, ts)
                if bar.close > 0:
                    mtm_prices[pos.symbol] = bar.close
            snap = self._portfolio.mark_to_market(mtm_prices, ts)
        else:
            snap = self._portfolio.snapshot(ts)
        self._equity_curve.append(
            EquityPoint(
                timestamp=ts,
                cash=snap.cash,
                invested_value=snap.total_exposure,
                total_equity=snap.equity,
            )
        )


def _resolve_buy_qty(regime: RegimeGate | None) -> Decimal:
    """레짐 게이트의 진입 허용 여부와 최대 총노출 비율을 반영해 기본 주문 수량을 계산한다."""
    if regime is None:
        return Decimal("10")
    if not regime.allow_new_entry or regime.max_gross_exposure <= 0.0:
        return Decimal("0")
    scale = Decimal(str(min(1.0, max(0.0, regime.max_gross_exposure))))
    return (Decimal("10") * scale).to_integral_value()


def _resolve_slot_qty(
    snapshot: PortfolioSnapshot,
    price: Money,
    slot_count: int,
    regime: RegimeGate | None,
) -> Decimal:
    """슬롯 수(1/5/10 등) 기준 예산을 주문 가능 주식 수(정수)로 환산한다."""
    if price <= 0 or slot_count < 1:
        return Decimal("0")
    if regime is not None and (
        not regime.allow_new_entry or regime.max_gross_exposure <= 0.0
    ):
        return Decimal("0")
    scale = (
        Decimal(str(min(1.0, max(0.0, regime.max_gross_exposure))))
        if regime is not None
        else Decimal("1")
    )
    budget = min(snapshot.equity / Decimal(slot_count), snapshot.cash) * scale
    # 체결 슬리피지·수수료 여유(약 0.3%)를 남겨 현금 부족으로 주문이 누락되지 않게 한다.
    qty = int(budget / (price * Decimal("1.003")))
    return Decimal(max(0, qty))


def _to_risk_snapshot(ps: PortfolioSnapshot) -> RiskPortfolioSnapshot:
    return RiskPortfolioSnapshot(
        timestamp=ps.timestamp,
        cash=ps.cash,
        equity=ps.equity,
        realized_pnl=ps.realized_pnl,
        unrealized_pnl=ps.unrealized_pnl,
        total_exposure=ps.total_exposure,
        position_count=ps.position_count,
        peak_equity=ps.peak_equity,
        drawdown=ps.drawdown,
        sector_exposures=dict(ps.sector_exposures),
        sector_counts=dict(ps.sector_counts),
    )


def _build_universe_stats(  # noqa: PLR0913
    daily_universe_counts: list[int],
    daily_buy_signal_counts: list[int],
    *,
    gap_skipped_count: int = 0,
    limit_down_skipped_count: int = 0,
    cash_skipped_count: int = 0,
    delisted_forced_exits: int = 0,
) -> dict[str, float | int]:
    """일별 유니버스 및 매수 신호 발생 기업수 요약 통계를 산출한다."""
    if not daily_universe_counts:
        return {
            "universe_days": 0,
            "avg_daily_universe": 0.0,
            "median_daily_universe": 0.0,
            "min_daily_universe": 0,
            "max_daily_universe": 0,
            "zero_universe_days": 0,
            "avg_daily_buy_signals": 0.0,
            "gap_skipped_count": gap_skipped_count,
            "limit_down_skipped_count": limit_down_skipped_count,
            "cash_skipped_count": cash_skipped_count,
            "delisted_forced_exits": delisted_forced_exits,
        }
    n_days = len(daily_universe_counts)
    avg_buy = (
        round(sum(daily_buy_signal_counts) / len(daily_buy_signal_counts), 2)
        if daily_buy_signal_counts
        else 0.0
    )
    return {
        "universe_days": n_days,
        "avg_daily_universe": round(sum(daily_universe_counts) / n_days, 2),
        "median_daily_universe": round(float(median(daily_universe_counts)), 1),
        "min_daily_universe": min(daily_universe_counts),
        "max_daily_universe": max(daily_universe_counts),
        "zero_universe_days": sum(1 for c in daily_universe_counts if c == 0),
        "avg_daily_buy_signals": avg_buy,
        "gap_skipped_count": gap_skipped_count,
        "limit_down_skipped_count": limit_down_skipped_count,
        "cash_skipped_count": cash_skipped_count,
        "delisted_forced_exits": delisted_forced_exits,
    }
