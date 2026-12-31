"""백테스트 엔진 데이터 타입 (엔진·핸들러 공용, 의존성 없는 리프 모듈)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from trading_engine.common import Money

__all__ = [
    "BacktestResult",
    "EquityPoint",
    "Trade",
]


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
