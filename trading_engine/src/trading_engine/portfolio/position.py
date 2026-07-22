"""Position 모델 및 평균 매입가 계산.

02_PORTFOLIO_MANAGER.md §6~§8 근거.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass
class Position:
    """단일 종목 보유 포지션 (02_PORTFOLIO_MANAGER §6).

    현물 Long-only 시스템: quantity > 0 (음수·공매도 금지 §7.1).
    """

    symbol: str
    quantity: Decimal
    average_entry_price: Decimal
    current_price: Decimal = Decimal("0")
    realized_pnl: Decimal = Decimal("0")
    unrealized_pnl: Decimal = Decimal("0")
    entry_timestamp: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.quantity <= 0:
            raise ValueError(f"Position 수량은 양수여야 합니다: {self.quantity}")


def calculate_average_entry_price(
    old_quantity: Decimal,
    old_avg_price: Decimal,
    new_quantity: Decimal,
    new_price: Decimal,
) -> Decimal:
    """추가 매수 시 가중평균 매입가 계산 (02_PORTFOLIO_MANAGER §7.2).

    공식: (old_qty × old_avg + new_qty × new_price) / total_qty

    예시:
    기존 10주 × 100원 = 1,000원
    추가 10주 × 120원 = 1,200원
    총 20주 / 총원가 2,200원 → 평균 110원
    """
    if old_quantity <= 0:
        return new_price
    total_cost = old_quantity * old_avg_price + new_quantity * new_price
    total_quantity = old_quantity + new_quantity
    return total_cost / total_quantity


def calculate_position_market_value(position: Position) -> Decimal:
    """포지션 시장 평가액 (02_PORTFOLIO_MANAGER §14)."""
    return position.quantity * position.current_price


def calculate_unrealized_pnl(position: Position) -> Decimal:
    """미실현 손익 (02_PORTFOLIO_MANAGER §11).

    Gross: (current_price - avg_entry) × quantity
    """
    return (position.current_price - position.average_entry_price) * position.quantity
