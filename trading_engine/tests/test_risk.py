"""Risk Manager 테스트.

04_RISK_MANAGER.md §23 근거 (최소 20개 단위 테스트).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest

from trading_engine.common import Money, Side
from trading_engine.portfolio.portfolio_snapshot import PortfolioSnapshot
from trading_engine.risk.risk_calculations import (
    calculate_cash_limit,
    calculate_order_limit,
    calculate_position_limit,
    calculate_total_investment_limit,
    check_daily_loss,
)
from trading_engine.risk.risk_models import (
    MarketSnapshot,
    PortfolioSnapshot,
    ProposedOrder,
    RiskCheckRequest,
    RiskConfig,
    RiskDecisionType,
)
from trading_engine.risk.risk_manager import RiskManager

NOW = datetime(2024, 6, 15, 9, 0)


def _portfolio(
    equity: int = 10000000,
    cash: int = 5000000,
    invested: int = 5000000,
    positions: int = 3,
) -> PortfolioSnapshot:
    return PortfolioSnapshot(
        timestamp=NOW,
        cash=Decimal(str(cash)),
        equity=Decimal(str(equity)),
        realized_pnl=Decimal("0"),
        unrealized_pnl=Decimal("0"),
        total_exposure=Decimal(str(invested)),
        position_count=positions,
        peak_equity=Decimal(str(equity)),
        drawdown=Decimal("0"),
    )


def _order(
    symbol: str = "005930",
    side: Side = Side.BUY,
    quantity: int = 100,
    price: int = 10000,
) -> ProposedOrder:
    return ProposedOrder(
        symbol=symbol,
        side=side,
        quantity=Decimal(str(quantity)),
        estimated_price=Decimal(str(price)),
    )


def _market(status: str = "NORMAL") -> MarketSnapshot:
    return MarketSnapshot(
        symbol="005930",
        last_price=Decimal("70000"),
        market_status=status,
    )


def _request(
    order: ProposedOrder | None = None,
    portfolio: PortfolioSnapshot | None = None,
    market: MarketSnapshot | None = None,
    config: RiskConfig | None = None,
) -> RiskCheckRequest:
    return RiskCheckRequest(
        order=order or _order(),
        portfolio=portfolio or _portfolio(),
        market=market or _market(),
        risk_config=config or RiskConfig(),
    )


# ---------------------------------------------------------------------------
# §23.1 현금 부족 → REDUCE
# ---------------------------------------------------------------------------


def test_cash_insufficient_reduce() -> None:
    """Cash=100K, Order=500K → REDUCE."""
    rm = RiskManager()
    decision = rm.evaluate(
        _request(
            order=_order(quantity=50, price=10000),  # 500K
            portfolio=_portfolio(equity=1000000, cash=100000, invested=0),
        )
    )
    assert decision.decision == RiskDecisionType.REDUCE
    assert decision.approved_quantity < decision.original_quantity


def test_reduce_approved_quantity_is_integral_shares() -> None:
    """REDUCE 시 승인 수량은 정수 주식이어야 한다 (소수점 수량 버그 회귀)."""
    rm = RiskManager()
    decision = rm.evaluate(
        _request(
            order=_order(quantity=50, price=30000),
            portfolio=_portfolio(equity=1000000, cash=100000, invested=0),
        )
    )
    # cash_limit = (100K - 5%*1M) / 30K = 1.666... -> 1주로 내림
    assert decision.decision == RiskDecisionType.REDUCE
    assert decision.approved_quantity == Decimal("1")
    assert decision.approved_quantity == decision.approved_quantity.to_integral_value()


def test_reduce_floor_to_zero_rejects() -> None:
    """한도/가격 < 1주면 내림 후 0주 -> REJECT (소수점 승인 방지)."""
    rm = RiskManager()
    decision = rm.evaluate(
        _request(
            order=_order(quantity=50, price=30000),
            portfolio=_portfolio(equity=1000000, cash=60000, invested=0),
        )
    )
    # cash_limit = (60K - 50K) / 30K = 0.333... -> 0주
    assert decision.decision == RiskDecisionType.REJECT
    assert decision.approved_quantity == Decimal("0")


# ---------------------------------------------------------------------------
# §23.2 포지션 한도 초과 → REDUCE
# ---------------------------------------------------------------------------


def test_position_limit_reduce() -> None:
    """Equity=10M, Current Position=1.9M, Max=20% → 100K만 승인."""
    rm = RiskManager()
    decision = rm.evaluate(
        _request(
            order=_order(quantity=50, price=10000),  # 500K 주문
            portfolio=_portfolio(equity=10000000, cash=5000000, invested=1900000),
        )
    )
    # max_position = 10M × 20% = 2M, remaining = 2M - 1.9M = 100K
    # 100K / 10000 = 10주까지만 가능
    assert decision.approved_quantity <= Decimal("10")
    assert decision.decision in (RiskDecisionType.REDUCE, RiskDecisionType.REJECT)


# ---------------------------------------------------------------------------
# §23.3 최대 포지션 수 초과 → REJECT
# ---------------------------------------------------------------------------


def test_max_positions_reject() -> None:
    rm = RiskManager(config=RiskConfig(max_positions=5))
    decision = rm.evaluate(
        _request(
            order=_order(symbol="NEW_STOCK"),
            portfolio=_portfolio(positions=5),  # 이미 5개 보유
        )
    )
    assert decision.decision == RiskDecisionType.REJECT


# ---------------------------------------------------------------------------
# §23.4 일일 손실 한도 → 신규 매수 REJECT
# ---------------------------------------------------------------------------


def test_daily_loss_reject_buy() -> None:
    """Start=10M, Current=9.6M, Limit=3% → 신규 매수 거부."""
    rm = RiskManager(
        config=RiskConfig(max_daily_loss_pct=Decimal("0.03")),
        start_of_day_equity=Decimal("10000000"),
    )
    decision = rm.evaluate(
        _request(
            order=_order(side=Side.BUY),
            portfolio=_portfolio(equity=9600000),
        )
    )
    assert decision.decision == RiskDecisionType.REJECT


# ---------------------------------------------------------------------------
# §23.5 일일 손실 한도 → 기존 포지션 매도 APPROVE
# ---------------------------------------------------------------------------


def test_daily_loss_allow_sell() -> None:
    """손실 한도 도달해도 매도는 허용."""
    rm = RiskManager(
        config=RiskConfig(max_daily_loss_pct=Decimal("0.03")),
        start_of_day_equity=Decimal("10000000"),
    )
    decision = rm.evaluate(
        _request(
            order=_order(side=Side.SELL),
            portfolio=_portfolio(equity=9600000),
        )
    )
    assert decision.decision == RiskDecisionType.APPROVE


# ---------------------------------------------------------------------------
# §23.6 시장 비정상 → REJECT
# ---------------------------------------------------------------------------


def test_market_halt_reject() -> None:
    decision = RiskManager().evaluate(
        _request(market=_market(status="TRADING_HALTED"))
    )
    assert decision.decision == RiskDecisionType.REJECT


# ---------------------------------------------------------------------------
# Hard Reject: 잘못된 수량
# ---------------------------------------------------------------------------


def test_reject_invalid_quantity() -> None:
    decision = RiskManager().evaluate(
        _request(order=_order(quantity=0))
    )
    assert decision.decision == RiskDecisionType.REJECT


def test_reject_invalid_price() -> None:
    decision = RiskManager().evaluate(
        _request(order=_order(price=0))
    )
    assert decision.decision == RiskDecisionType.REJECT


def test_reject_no_equity() -> None:
    decision = RiskManager().evaluate(
        _request(portfolio=_portfolio(equity=0))
    )
    assert decision.decision == RiskDecisionType.REJECT


# ---------------------------------------------------------------------------
# 정상 승인
# ---------------------------------------------------------------------------


def test_normal_approve() -> None:
    rm = RiskManager()
    decision = rm.evaluate(_request(
        order=_order(quantity=10, price=10000),  # 100K
        portfolio=_portfolio(equity=10000000, cash=5000000, invested=1000000),
    ))
    assert decision.decision == RiskDecisionType.APPROVE
    assert decision.approved_quantity == Decimal("10")


# ---------------------------------------------------------------------------
# Order Size Limit → REDUCE
# ---------------------------------------------------------------------------


def test_order_size_limit_reduce() -> None:
    """max_order=10% of 10M = 1M, 주문=2M → 1M로 축소."""
    rm = RiskManager(config=RiskConfig(max_order_pct=Decimal("0.10")))
    decision = rm.evaluate(_request(
        order=_order(quantity=200, price=10000),  # 2M
        portfolio=_portfolio(equity=10000000, cash=5000000, invested=0),
    ))
    assert decision.approved_quantity <= Decimal("100")
    assert decision.decision == RiskDecisionType.REDUCE


# ---------------------------------------------------------------------------
# 순수 계산 함수 테스트 (§22)
# ---------------------------------------------------------------------------


def test_calc_position_limit() -> None:
    remaining = calculate_position_limit(
        Decimal("10000000"), Decimal("1500000"), Decimal("0.20")
    )
    assert remaining == Decimal("500000")


def test_calc_position_limit_exceeded() -> None:
    remaining = calculate_position_limit(
        Decimal("10000000"), Decimal("2500000"), Decimal("0.20")
    )
    assert remaining == Decimal("0")


def test_calc_cash_limit() -> None:
    available = calculate_cash_limit(
        Decimal("5000000"), Decimal("0.05"), Decimal("10000000")
    )
    assert available == Decimal("4500000")


def test_calc_order_limit() -> None:
    cap = calculate_order_limit(
        Decimal("10000000"), Decimal("0.10")
    )
    assert cap == Decimal("1000000")


def test_calc_total_investment_limit() -> None:
    remaining = calculate_total_investment_limit(
        Decimal("10000000"), Decimal("8000000"), Decimal("0.95")
    )
    assert remaining == Decimal("1500000")


def test_check_daily_loss_triggered() -> None:
    assert check_daily_loss(
        Decimal("9600000"), Decimal("10000000"), Decimal("0.03")
    )


def test_check_daily_loss_not_triggered() -> None:
    assert not check_daily_loss(
        Decimal("9900000"), Decimal("10000000"), Decimal("0.03")
    )
