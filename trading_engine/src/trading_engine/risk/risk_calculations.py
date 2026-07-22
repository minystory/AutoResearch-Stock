"""Risk Manager — 순수 계산 함수.

04_RISK_MANAGER.md §22 근거.
모든 함수는 DB/API/전역 상태에 의존하지 않는다.
"""

from __future__ import annotations

from decimal import Decimal

from trading_engine.common import Money


def calculate_position_limit(
    equity: Money, current_value: Money, max_position_pct: Money
) -> Money:
    """종목별 최대 투자 가능 금액 (04_RISK_MANAGER §10)."""
    max_value = equity * max_position_pct
    remaining = max_value - current_value
    return max(Decimal("0"), remaining)


def calculate_cash_limit(cash: Money, min_cash_pct: Money, equity: Money) -> Money:
    """현금 여유 한도 (04_RISK_MANAGER §9, §13)."""
    min_cash = equity * min_cash_pct
    available = cash - min_cash
    return max(Decimal("0"), available)


def calculate_order_limit(equity: Money, max_order_pct: Money) -> Money:
    """단일 주문 최대 금액 (04_RISK_MANAGER §16)."""
    return equity * max_order_pct


def calculate_total_investment_limit(
    equity: Money, invested: Money, max_invested_pct: Money
) -> Money:
    """전체 투자 한도 잔여 금액."""
    max_invested = equity * max_invested_pct
    remaining = max_invested - invested
    return max(Decimal("0"), remaining)


def check_daily_loss(
    current_equity: Money,
    start_equity: Money,
    max_loss_pct: Money,
) -> bool:
    """일일 손실 한도 초과 여부 (04_RISK_MANAGER §15)."""
    if start_equity <= 0:
        return True
    loss_pct = (start_equity - current_equity) / start_equity
    return loss_pct >= max_loss_pct
