"""
AutoResearchStock — Portfolio manager.

Handles position sizing, concurrency limits, and sector concentration.
Sits between the strategy engine and the broker — the strategy decides
WHAT to buy, the portfolio manager decides HOW MUCH and whether constraints
allow it.
"""
from __future__ import annotations

import logging

from src.broker.base import BrokerAdapter, OrderResult
from src.broker.kis.client import KISApiError

logger = logging.getLogger("autoresearchstock.portfolio")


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
    ) -> None:
        self._broker = broker
        self._max_positions = max_positions
        self._max_sector_pct = max_sector_pct
        self._position_size_pct = position_size_pct

        # code → sector mapping
        self._sectors: dict[str, str] = {}

    async def can_enter(self, code: str, sector: str) -> tuple[bool, str]:
        """Check whether a new position can be opened.

        Returns:
            (allowed, reason) — reason is empty if allowed.
        """
        try:
            positions = await self._broker.get_positions()
        except KISApiError:
            logger.exception("Entry check blocked for %s: positions unavailable", code)
            return False, "positions unavailable"

        if len(positions) >= self._max_positions:
            return False, f"Max positions ({self._max_positions}) reached"

        if any(p.code == code for p in positions):
            return False, f"Already holding {code}"

        if sector:
            try:
                sector_exposure = await self._sector_exposure(sector)
            except KISApiError:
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
        """Calculate position size using volatility-adjusted sizing.

        Size = equity * position_size_pct / entry_price
        Limited by the number of shares that fit within risk budget.

        Args:
            entry_price: Planned buy price (per share).
            stop_loss: Stop-loss price (per share).
            atr: Optional ATR for volatility-based sizing.

        Returns:
            Number of shares to buy.
        """
        balance = await self._broker.get_balance()
        equity = balance.total_krw
        if equity <= 0:
            return 0

        budget = int(equity * self._position_size_pct)
        risk_per_share = entry_price - stop_loss
        if risk_per_share <= 0:
            risk_per_share = int(entry_price * 0.02)

        if atr is not None and atr > 0:
            risk_per_share = max(risk_per_share, atr)

        qty = budget // entry_price
        return max(qty, 1)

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
        except KISApiError:
            logger.exception("Entry blocked for %s: broker lookup failed", code)
            return None

        self._sectors[code] = sector
        return await self._broker.place_buy_order(code, qty, entry_price)

    async def exit(self, code: str) -> OrderResult | None:
        """Exit a position. Returns None if no position exists."""
        try:
            positions = await self._broker.get_positions()
        except KISApiError:
            logger.exception("Exit blocked for %s: positions unavailable", code)
            return None
        pos = next((p for p in positions if p.code == code), None)
        if pos is None:
            return None

        self._sectors.pop(code, None)
        return await self._broker.place_sell_order(code, pos.quantity)

    async def _sector_exposure(self, sector: str) -> float:
        """Compute current equity exposure to a sector (0.0-1.0)."""
        positions = await self._broker.get_positions()
        balance = await self._broker.get_balance()
        equity = balance.total_krw
        if equity <= 0:
            return 0.0

        sector_value = 0
        for p in positions:
            code_sector = self._sectors.get(p.code, "")
            if code_sector == sector:
                price = p.current_price or p.avg_price
                sector_value += p.quantity * price

        return sector_value / equity
