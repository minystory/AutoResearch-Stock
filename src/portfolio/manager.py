"""
AutoResearchStock — Portfolio manager.

Handles position sizing, concurrency limits, and sector concentration.
Sits between the strategy engine and the broker — the strategy decides
WHAT to buy, the portfolio manager decides HOW MUCH and whether constraints
allow it.
"""
from __future__ import annotations

import logging
import math
from datetime import date, datetime, timedelta, timezone
from typing import TYPE_CHECKING

import httpx

from src.broker.base import BrokerAdapter, OrderResult, OrderSide, OrderStatusKind
from src.broker.kis.client import KISApiError

if TYPE_CHECKING:
    from src.executor.idempotency import IdempotencyGuard

logger = logging.getLogger("autoresearchstock.portfolio")
KST = timezone(timedelta(hours=9))


def _today_kst() -> date:
    return datetime.now(KST).date()


class PortfolioManager:
    """Manages entry/exit decisions with position sizing and risk limits.

    Constraints:
      - max_positions:  Maximum concurrent open positions (default 5).
      - max_sector_pct: Maximum equity exposure to a single sector (default 30%).
      - position_size_pct: Fraction of equity per position (default 20%).
    """

    def __init__(
        self,
        broker: BrokerAdapter,
        *,
        max_positions: int = 5,
        max_sector_pct: float = 0.3,
        position_size_pct: float = 0.2,
        risk_per_trade_pct: float = 0.01,
        guard: IdempotencyGuard | None = None,
    ) -> None:
        self._broker = broker
        self._max_positions = max_positions
        self._max_sector_pct = max_sector_pct
        self._position_size_pct = position_size_pct
        self._risk_per_trade_pct = risk_per_trade_pct
        self._guard = guard

        # code → sector mapping
        self._sectors: dict[str, str] = {}

    async def can_enter(self, code: str, sector: str) -> tuple[bool, str]:
        """Check whether a new position can be opened.

        Returns:
            (allowed, reason) — reason is empty if allowed.
        """
        try:
            positions = await self._broker.get_positions()
        except (KISApiError, httpx.HTTPError):
            logger.exception("Entry check blocked for %s: positions unavailable", code)
            return False, "positions unavailable"

        if len(positions) >= self._max_positions:
            return False, f"Max positions ({self._max_positions}) reached"

        if any(p.code == code for p in positions):
            return False, f"Already holding {code}"

        if sector:
            try:
                sector_exposure = await self._sector_exposure(sector)
            except (KISApiError, httpx.HTTPError):
                logger.exception("Entry check blocked for %s: exposure unknown", code)
                return False, "exposure unknown"
            if sector_exposure >= self._max_sector_pct:
                return (
                    False,
                    f"Sector {sector} at {sector_exposure:.1%} (max {self._max_sector_pct:.1%})",
                )

        return True, ""

    async def calculate_size(
        self, entry_price: int, stop_loss: int, atr: int | None = None
    ) -> int:
        """포지션 비중·위험 예산·주문가능현금 중 최솟값으로 주문 수량을 계산한다."""
        if entry_price <= 0:
            return 0
        balance = await self._broker.get_balance()
        equity = balance.total_value_krw or balance.total_krw
        available_cash = balance.available_krw
        if equity <= 0 or available_cash < entry_price:
            return 0

        budget = int(equity * self._position_size_pct)
        budget_qty = budget // entry_price
        cash_qty = available_cash // entry_price

        risk_per_share = entry_price - stop_loss
        if risk_per_share <= 0:
            risk_per_share = max(1, int(entry_price * 0.02))
        if atr is not None and atr > 0:
            risk_per_share = max(risk_per_share, atr)
        risk_budget = int(equity * self._risk_per_trade_pct)
        risk_qty = risk_budget // risk_per_share

        # 예산/현금 부족 시 1주 강제 매수를 하지 않고 0을 반환한다.
        return max(0, min(budget_qty, cash_qty, risk_qty))

    async def enter(
        self,
        code: str,
        sector: str,
        entry_price: int,
        stop_loss: int,
        atr: int | None = None,
    ) -> OrderResult | None:
        """Full entry flow: check → size → place buy order.

        Returns:
            OrderResult if successful, None if rejected by constraints.
        """
        try:
            allowed, reason = await self.can_enter(code, sector)
            if not allowed:
                logger.info("Entry blocked for %s: %s", code, reason)
                return None

            qty = await self.calculate_size(entry_price, stop_loss, atr)
            if qty <= 0:
                return None
        except (KISApiError, httpx.HTTPError):
            logger.exception("Entry blocked for %s: broker lookup failed", code)
            return None

        key = None
        if self._guard is not None:
            key = self._guard.make_key(_today_kst(), code, OrderSide.BUY)
            if self._guard.is_duplicate(key):
                logger.info("Entry blocked for %s: duplicate order", code)
                return None

        result = await self._broker.place_buy_order(code, qty, entry_price)
        if result is not None and result.status not in (
            OrderStatusKind.REJECTED,
            OrderStatusKind.CANCELLED,
        ):
            # 주문 성공 후에만 섹터 매핑과 멱등 키를 기록한다.
            self._sectors[code] = sector
            if key is not None and self._guard is not None:
                self._guard.record(key, result.order_id)
        return result

    async def exit(self, code: str, *, sell_ratio: float = 1.0) -> OrderResult | None:
        """Exit a position (full or partial via sell_ratio). Returns None if no position exists."""
        try:
            positions = await self._broker.get_positions()
        except (KISApiError, httpx.HTTPError):
            logger.exception("exit lookup failed for %s — position state unknown", code)
            return None
        pos = next((p for p in positions if p.code == code), None)
        if pos is None:
            logger.info("exit skipped for %s: no open position", code)
            return None

        sell_qty = pos.quantity
        is_partial = False
        if (
            isinstance(sell_ratio, (int, float))
            and not isinstance(sell_ratio, bool)
            and math.isfinite(sell_ratio)
            and 0.0 < float(sell_ratio) < 1.0
        ):
            floored = int(pos.quantity * float(sell_ratio))
            if 1 <= floored < pos.quantity:
                sell_qty = floored
                is_partial = True

        key = None
        if self._guard is not None:
            key = self._guard.make_key(_today_kst(), code, OrderSide.SELL)
            if self._guard.is_duplicate(key):
                logger.info("Exit blocked for %s: duplicate order", code)
                return None

        result = await self._broker.place_sell_order(
            code, sell_qty, pos.current_price or pos.avg_price
        )
        if result is not None and result.status not in (
            OrderStatusKind.REJECTED,
            OrderStatusKind.CANCELLED,
        ):
            # 부분 매도 시 섹터 매핑 유지, 전량 매도 시에만 해제한다.
            if not is_partial:
                self._sectors.pop(code, None)
            if key is not None and self._guard is not None:
                self._guard.record(key, result.order_id)
        return result

    async def _sector_exposure(self, sector: str) -> float:
        """Compute current equity exposure to a sector (0.0-1.0)."""
        positions = await self._broker.get_positions()
        balance = await self._broker.get_balance()
        equity = balance.total_value_krw or balance.total_krw
        if equity <= 0:
            return 0.0

        sector_value = 0
        for p in positions:
            code_sector = self._sectors.get(p.code, "")
            if code_sector == sector:
                price = p.current_price or p.avg_price
                sector_value += p.quantity * price

        return sector_value / equity
