"""백테스트 엔진 주문 처리 핸들러 믹스인.

주문 예약, 체결 적용, 비상 청산, 자기자본 기록 등 ``self`` 상태를 사용하는
메서드군을 분리한다. 체결 규칙과 비용 계산은 원본과 동일하게 유지한다.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from collections.abc import Set as AbstractSet
from datetime import datetime
from decimal import Decimal
from typing import Any

from trading_engine.backtest.engine_types import EquityPoint, Trade
from trading_engine.backtest.rebalance import RebalanceRequest, plan_rebalance_orders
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

logger = logging.getLogger("trading_engine.backtest.engine")

__all__ = ["BacktestHandlersMixin"]


class BacktestHandlersMixin:
    """``BacktestEngine``의 상태 사용 핸들러 메서드군을 제공하는 믹스인."""

    _equity_curve: list[EquityPoint]
    _execution: ExecutionSimulator
    _open_trade_meta: dict[str, dict[str, Any]]
    _pending_exit_reasons: dict[str, str]
    _portfolio: PortfolioManager
    _run_max_open_gap_pct: Decimal | None
    _trades: list[Trade]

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
