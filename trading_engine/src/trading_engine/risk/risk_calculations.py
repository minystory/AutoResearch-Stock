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


def calculate_participation_limit(
    adtv_20: Money,
    max_participation_pct: Money,
) -> Money:
    """20일 평균 거래대금 대비 최대 주문 가능 금액."""
    if adtv_20 <= 0 or max_participation_pct <= 0:
        return Decimal("0")
    return adtv_20 * max_participation_pct


def calculate_sector_limit(
    equity: Money,
    current_sector_value: Money,
    max_sector_pct: Money,
) -> Money:
    """섹터별 최대 추가 투자 가능 금액."""
    max_sector_value = equity * max_sector_pct
    return max(Decimal("0"), max_sector_value - current_sector_value)


def resolve_drawdown_scale(
    drawdown: Money,
    *,
    dd_throttle_pct: Money | None,
    dd_throttle_scale: Money,
    dd_halt_pct: Money | None,
) -> Money:
    """포트폴리오 낙폭에 따른 노출 스케일(0=HALT, throttle_scale=감속, 1=정상)을 산출한다."""
    if dd_halt_pct is not None and drawdown >= dd_halt_pct:
        return Decimal("0")
    if dd_throttle_pct is not None and drawdown >= dd_throttle_pct:
        return max(Decimal("0"), min(Decimal("1"), dd_throttle_scale))
    return Decimal("1")
