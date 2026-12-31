"""리밸런싱 어댑터 믹스인 모듈."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from decimal import Decimal

from trading_engine.backtest.rebalance import (
    RebalanceConfig,
    RebalanceRequest,
    plan_rebalance_orders,
    rebalance_config_from_definition,
)
from trading_engine.common import Side
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.portfolio.portfolio_snapshot import PortfolioSnapshot
from trading_engine.portfolio.position import Position
from trading_engine.risk.position_sizer import build_target_weights
from trading_engine.risk.risk_manager import RiskManager
from trading_engine.strategy.models import MarketState, SignalAction
from trading_engine.strategy.universe_selector import SelectionResult
from trading_engine.strategy_def.loader import is_stop_lockout_reason
from trading_engine.strategy_def.schemas import StrategyDefinition

from src.executor.adapter_types import AdapterDecision
from src.executor.order_store import OrderStore

__all__ = [
    "RebalanceAdapterMixin",
]


class RebalanceAdapterMixin:
    """정기 리밸런싱 평가 믹스인."""

    _def: StrategyDefinition
    _store: OrderStore
    _risk: RiskManager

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
