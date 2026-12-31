"""시가 갭 가드 믹스인 모듈."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import replace
from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from trading_engine.common import Side
from trading_engine.execution.execution_models import OrderIntent
from trading_engine.execution.live_bridge import LiveExecutionBridge, floor_share_quantity
from trading_engine.strategy.models import MarketState, SignalAction
from trading_engine.strategy_def.schemas import StrategyDefinition

from src.broker.base import Position as BrokerPosition
from src.broker.base import Quote
from src.executor.adapter_types import _OPEN_LIMIT_UP_THRESHOLD, AdapterDecision
from src.executor.order_store import OrderStore

__all__ = [
    "OpenQuoteGuardMixin",
]


class OpenQuoteGuardMixin:
    """시가 갭 비상 손절·시가 조정·주문 현금 추정 믹스인."""

    _def: StrategyDefinition
    _store: OrderStore
    _bridge: LiveExecutionBridge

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
