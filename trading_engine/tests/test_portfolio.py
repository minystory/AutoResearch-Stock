"""Portfolio Manager 테스트.

02_PORTFOLIO_MANAGER.md §28 근거 (8개 테스트 + 불변식).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest

from trading_engine.common import Fill, Money, Side
from trading_engine.portfolio.portfolio_errors import (
    DuplicateFillError,
    ExcessiveSellError,
    InsufficientCashError,
    PositionNotFoundError,
)
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.portfolio.position import calculate_average_entry_price

NOW = datetime(2023, 6, 15, 9, 0)


def _buy_fill(
    fill_id: str = "f1",
    symbol: str = "005930",
    quantity: int = 10,
    price: int = 10000,
    fee: int = 15,
) -> Fill:
    q = Decimal(str(quantity))
    p = Decimal(str(price))
    return Fill(
        fill_id=fill_id,
        order_id=fill_id.replace("f", "o"),
        symbol=symbol,
        side=Side.BUY,
        quantity=q,
        price=p,
        gross_value=q * p,
        fee=Decimal(str(fee)),
        tax=Decimal("0"),
        slippage=Decimal("0"),
        timestamp=NOW,
    )


def _sell_fill(
    fill_id: str = "f2",
    symbol: str = "005930",
    quantity: int = 10,
    price: int = 12000,
    fee: int = 18,
    tax: int = 216,
) -> Fill:
    q = Decimal(str(quantity))
    p = Decimal(str(price))
    return Fill(
        fill_id=fill_id,
        order_id=fill_id.replace("f", "o"),
        symbol=symbol,
        side=Side.SELL,
        quantity=q,
        price=p,
        gross_value=q * p,
        fee=Decimal(str(fee)),
        tax=Decimal(str(tax)),
        slippage=Decimal("0"),
        timestamp=NOW,
    )


# ---------------------------------------------------------------------------
# §28 Test 1: 최초 매수
# ---------------------------------------------------------------------------


def test_buy_initial() -> None:
    pm = PortfolioManager(initial_cash=Decimal("1000000"))
    fill = _buy_fill(quantity=10, price=10000, fee=15)

    result = pm.apply_buy(fill)

    assert result.success
    assert pm.get_cash() == Decimal("1000000") - Decimal("100015")
    pos = pm.get_position("005930")
    assert pos is not None
    assert pos.quantity == Decimal("10")
    assert pos.average_entry_price == Decimal("10000")


# ---------------------------------------------------------------------------
# §28 Test 2: 추가 매수 + 평균 매입가
# ---------------------------------------------------------------------------


def test_buy_add_to_position() -> None:
    pm = PortfolioManager(initial_cash=Decimal("1000000"))
    pm.apply_buy(_buy_fill(fill_id="f1", quantity=10, price=10000))
    pm.apply_buy(_buy_fill(fill_id="f2", quantity=10, price=12000))

    pos = pm.get_position("005930")
    assert pos is not None
    assert pos.quantity == Decimal("20")
    # (10×10000 + 10×12000) / 20 = 11000
    assert pos.average_entry_price == Decimal("11000")


# ---------------------------------------------------------------------------
# §28 Test 3: 부분 매도 + Realized P&L
# ---------------------------------------------------------------------------


def test_sell_partial() -> None:
    pm = PortfolioManager(initial_cash=Decimal("1000000"))
    pm.apply_buy(_buy_fill(fill_id="f1", quantity=20, price=11000))
    # 20주 매입 후 cash ≈ 780,000 (1000000 - 220000 - fee)

    result = pm.apply_sell(
        _sell_fill(fill_id="f2", quantity=10, price=12000, fee=18, tax=216)
    )

    assert result.success
    # Realized = 120000 - 110000 - 18 - 216 = 9766
    assert result.realized_pnl == Decimal("9766")
    pos = pm.get_position("005930")
    assert pos is not None
    assert pos.quantity == Decimal("10")


# ---------------------------------------------------------------------------
# §28 Test 4: 전량 매도 + Position 제거
# ---------------------------------------------------------------------------


def test_sell_all() -> None:
    pm = PortfolioManager(initial_cash=Decimal("1000000"))
    pm.apply_buy(_buy_fill(fill_id="f1", quantity=10, price=10000))
    result = pm.apply_sell(
        _sell_fill(fill_id="f2", quantity=10, price=12000, fee=18, tax=216)
    )

    assert result.success
    assert pm.get_position("005930") is None


# ---------------------------------------------------------------------------
# §28 Test 5: 현금 부족 거래 거부
# ---------------------------------------------------------------------------


def test_buy_insufficient_cash() -> None:
    pm = PortfolioManager(initial_cash=Decimal("100000"))
    # 10주 × 10000 = 100000 + fee = 초과

    with pytest.raises(InsufficientCashError):
        pm.apply_buy(_buy_fill(quantity=10, price=10000, fee=1))


# ---------------------------------------------------------------------------
# §28 Test 6: 과도한 매도 거부
# ---------------------------------------------------------------------------


def test_sell_excessive() -> None:
    pm = PortfolioManager(initial_cash=Decimal("1000000"))
    pm.apply_buy(_buy_fill(fill_id="f1", quantity=10, price=10000))

    with pytest.raises(ExcessiveSellError):
        pm.apply_sell(
            _sell_fill(fill_id="f2", quantity=20, price=12000)
        )


# ---------------------------------------------------------------------------
# §28 Test 7: Equity Mark-to-Market
# ---------------------------------------------------------------------------


def test_equity_mark_to_market() -> None:
    pm = PortfolioManager(initial_cash=Decimal("1000000"))
    pm.apply_buy(_buy_fill(fill_id="f1", quantity=10, price=50000))

    # 가격 60000으로 상승
    prices = {"005930": Decimal("60000")}
    equity_up = pm.get_equity(prices)
    # cash = 500,000 - fee(15) = 499,985
    # positions = 10 × 60000 = 600,000
    # equity = 1,099,985
    assert equity_up > Decimal("1000000")

    # 가격 40000으로 하락
    prices = {"005930": Decimal("40000")}
    equity_down = pm.get_equity(prices)
    assert equity_down < Decimal("1000000")


# ---------------------------------------------------------------------------
# §28 Test 8: 거래 비용 반영 (Equity = Cash + Position Value 검증)
# ---------------------------------------------------------------------------


def test_cost_reflected_in_equity() -> None:
    pm = PortfolioManager(initial_cash=Decimal("1000000"))
    pm.apply_buy(_buy_fill(fill_id="f1", quantity=10, price=10000, fee=15))

    prices = {"005930": Decimal("10000")}
    equity = pm.get_equity(prices)
    # cash = 1,000,000 - 100,000 - 15 = 899,985
    # positions = 10 × 10000 = 100,000
    # equity = 999,985
    assert equity == Decimal("999985")


# ---------------------------------------------------------------------------
# 불변식 검증 (§27)
# ---------------------------------------------------------------------------


def test_invariants_after_buy() -> None:
    pm = PortfolioManager(initial_cash=Decimal("1000000"))
    pm.apply_buy(_buy_fill(fill_id="f1", quantity=10, price=10000))
    violations = pm.verify_invariants({"005930": Decimal("10000")})
    assert len(violations) == 0, violations


def test_invariants_after_sell() -> None:
    pm = PortfolioManager(initial_cash=Decimal("1000000"))
    pm.apply_buy(_buy_fill(fill_id="f1", quantity=10, price=10000))
    pm.apply_sell(
        _sell_fill(fill_id="f2", quantity=10, price=12000, fee=18, tax=216)
    )
    violations = pm.verify_invariants({})
    assert len(violations) == 0, violations


# ---------------------------------------------------------------------------
# 추가: 중복 Fill 차단
# ---------------------------------------------------------------------------


def test_duplicate_fill_rejected() -> None:
    pm = PortfolioManager(initial_cash=Decimal("1000000"))
    fill = _buy_fill()
    pm.apply_buy(fill)
    with pytest.raises(DuplicateFillError):
        pm.apply_buy(fill)


# ---------------------------------------------------------------------------
# 추가: 보유하지 않은 종목 매도 거부
# ---------------------------------------------------------------------------


def test_sell_not_held() -> None:
    pm = PortfolioManager(initial_cash=Decimal("1000000"))
    with pytest.raises(PositionNotFoundError):
        pm.apply_sell(
            _sell_fill(symbol="999999", quantity=10, price=12000)
        )


# ---------------------------------------------------------------------------
# 추가: 평균 매입가 계산 순수 함수
# ---------------------------------------------------------------------------


def test_calculate_average_entry_price_new() -> None:
    # 첫 매수 → new_price 반환
    result = calculate_average_entry_price(
        old_quantity=Decimal("0"),
        old_avg_price=Decimal("0"),
        new_quantity=Decimal("10"),
        new_price=Decimal("100"),
    )
    assert result == Decimal("100")


def test_calculate_average_entry_price_add() -> None:
    result = calculate_average_entry_price(
        old_quantity=Decimal("10"),
        old_avg_price=Decimal("100"),
        new_quantity=Decimal("10"),
        new_price=Decimal("120"),
    )
    assert result == Decimal("110")
