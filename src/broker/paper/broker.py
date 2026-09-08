"""
AutoResearchStock — In-memory paper trading broker.

PaperBroker implements the BrokerAdapter protocol with an in-memory
order book and position tracker. All orders execute immediately
(market orders) — no queue or delayed fills.

For replay mode, use tick() to feed historical close prices and
update position valuations.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from src.broker.base import (
    Balance,
    Order,
    OrderResult,
    OrderSide,
    OrderStatusKind,
    Position,
)

TAX_RATE_SELL = 0.003     # 0.3% sell tax
COMMISSION_RATE = 0.00015 # 0.015% per side


@dataclass
class _PaperPosition:
    """Internal mutable position tracking."""

    code: str
    name: str
    quantity: int
    avg_price: int
    current_price: int | None = None

    @property
    def value(self) -> int:
        price = self.current_price or self.avg_price
        return self.quantity * price

    @property
    def profit_krw(self) -> int:
        price = self.current_price or self.avg_price
        return self.quantity * (price - self.avg_price)

    @property
    def profit_pct(self) -> float:
        price = self.current_price or self.avg_price
        if self.avg_price == 0:
            return 0.0
        return (price / self.avg_price - 1.0) * 100

    def to_public(self) -> Position:
        return Position(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            avg_price=self.avg_price,
            current_price=self.current_price,
            profit_krw=self.profit_krw,
            profit_pct=round(self.profit_pct, 2),
        )


class PaperBroker:
    """In-memory paper trading broker that satisfies BrokerAdapter."""

    def __init__(self, initial_capital: int = 10_000_000) -> None:
        self._capital = initial_capital
        self._cash = initial_capital
        self._positions: dict[str, _PaperPosition] = {}
        self._orders: list[Order] = []
        self._order_counter = 0

    # ── BrokerAdapter protocol ────────────────────────────────────────

    @property
    def is_paper(self) -> bool:
        return True

    async def get_balance(self) -> Balance:
        positions_value = sum(p.value for p in self._positions.values())
        return Balance(
            total_krw=self._cash + positions_value,
            available_krw=self._cash,
            total_value_krw=self._cash + positions_value,
        )

    async def get_positions(self) -> list[Position]:
        return [p.to_public() for p in self._positions.values()]

    async def place_buy_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        order_id = self._next_id()
        exec_price = price or 0  # market order → actual price set by tick()
        cost = int(exec_price * qty * (1.0 + COMMISSION_RATE))

        if cost > self._cash:
            return OrderResult(
                order_id, code, OrderSide.BUY, qty, price,
                OrderStatusKind.REJECTED, "Insufficient cash",
            )

        self._cash -= cost
        existing = self._positions.get(code)
        if existing is not None:
            total_qty = existing.quantity + qty
            total_cost = existing.avg_price * existing.quantity + exec_price * qty
            existing.quantity = total_qty
            existing.avg_price = total_cost // total_qty if total_qty else 0
        else:
            name = code  # name lookup happens at tick() time
            self._positions[code] = _PaperPosition(code, name, qty, exec_price)

        order = Order(
            order_id, code, OrderSide.BUY, qty, price,
            qty, OrderStatusKind.FILLED,
        )
        self._orders.append(order)
        return OrderResult(
            order_id, code, OrderSide.BUY, qty, price,
            OrderStatusKind.FILLED,
        )

    async def place_sell_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        order_id = self._next_id()
        pos = self._positions.get(code)
        if pos is None or pos.quantity < qty:
            return OrderResult(
                order_id, code, OrderSide.SELL, qty, price,
                OrderStatusKind.REJECTED, "No position or insufficient quantity",
            )

        exec_price = price or (pos.current_price or pos.avg_price)
        proceeds = int(exec_price * qty * (1.0 - COMMISSION_RATE - TAX_RATE_SELL))

        pos.quantity -= qty
        if pos.quantity == 0:
            del self._positions[code]
        self._cash += proceeds

        order = Order(
            order_id, code, OrderSide.SELL, qty, price,
            qty, OrderStatusKind.FILLED,
        )
        self._orders.append(order)
        return OrderResult(
            order_id, code, OrderSide.SELL, qty, price,
            OrderStatusKind.FILLED,
        )

    async def cancel_order(self, order_id: str) -> bool:
        for idx, o in enumerate(self._orders):
            if o.order_id == order_id and o.status == OrderStatusKind.PENDING:
                self._orders[idx] = Order(
                    o.order_id, o.code, o.side, o.quantity, o.price,
                    o.filled_quantity, OrderStatusKind.CANCELLED,
                )
                return True
        return False

    async def get_order_status(self, order_id: str) -> OrderStatusKind:
        for o in self._orders:
            if o.order_id == order_id:
                return o.status
        return OrderStatusKind.REJECTED

    async def get_today_orders(self) -> list[Order]:
        today = datetime.now(UTC).date()
        return [o for o in self._orders if o.created_at.date() == today]

    # ── Replay helpers ────────────────────────────────────────────────

    def tick(self, prices: dict[str, int]) -> None:
        """Update position valuations with latest prices (replay mode).

        Args:
            prices: {code: current_close_price}
        """
        for code, p in self._positions.items():
            if code in prices:
                p.current_price = prices[code]

    def reset(self, capital: int | None = None) -> None:
        """Reset the broker to initial state."""
        self._capital = capital or self._capital
        self._cash = self._capital
        self._positions.clear()
        self._orders.clear()
        self._order_counter = 0

    # ── Internal ──────────────────────────────────────────────────────

    def _next_id(self) -> str:
        self._order_counter += 1
        return f"paper-{self._order_counter:06d}"
