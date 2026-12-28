"""Portfolio 상태 스냅샷.

02_PORTFOLIO_MANAGER.md §16 근거.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class PortfolioSnapshot:
    """특정 시점의 Portfolio 상태 (02_PORTFOLIO_MANAGER §16)."""

    timestamp: datetime
    cash: Decimal
    equity: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    total_exposure: Decimal
    position_count: int
    peak_equity: Decimal
    drawdown: Decimal
    sector_exposures: dict[str, Decimal] = field(default_factory=dict)
    sector_counts: dict[str, int] = field(default_factory=dict)
