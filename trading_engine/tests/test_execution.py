"""Execution Simulator 테스트.

03_EXECUTION_SIMULATOR.md §30 근거 (10개 테스트).
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from trading_engine.common import ExecutionStatus, Side
from trading_engine.execution.cost_model import (
    KRX_RESEARCH_FEE_RATE,
    KRX_RESEARCH_SLIPPAGE_RATE,
    KRX_SELL_TAX_BY_YEAR,
    CostModel,
    build_research_cost_model,
    calculate_fee,
    calculate_slippage_price,
    calculate_tax,
    krx_lower_limit_price,
    krx_tick_size,
)
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.execution_simulator import (
    LIMIT_DOWN_REJECTION_PREFIX,
    ZERO_VOLUME_REJECTION_PREFIX,
    ExecutionSimulator,
)

NOW = datetime(2024, 1, 15, 9, 0, tzinfo=UTC)


def _bar(open_price: int = 70000) -> ExecutionBar:
    return ExecutionBar(
        symbol="005930",
        timestamp=NOW,
        open=Decimal(str(open_price)),
        high=Decimal("71000"),
        low=Decimal("69000"),
        close=Decimal("70500"),
        volume=Decimal("100000"),
    )


# ---------------------------------------------------------------------------
# §30 Test 1: Market Buy — 체결가 = 시가 x (1 + slippage)
# ---------------------------------------------------------------------------


def test_market_buy_price() -> None:
    sim = ExecutionSimulator()
    order = OrderIntent(
        order_id="o1", symbol="005930", side=Side.BUY, quantity=Decimal("10")
    )
    bar = _bar(70000)

    status, fill, _ = sim.execute(order, bar)
    assert status == ExecutionStatus.FILLED
    assert fill is not None
    # 70000 x 1.0005 = 70035
    assert fill.price == Decimal("70035.000")


# ---------------------------------------------------------------------------
# §30 Test 2: Market Sell — 체결가 = 시가 x (1 - slippage)
# ---------------------------------------------------------------------------


def test_market_sell_price() -> None:
    sim = ExecutionSimulator()
    order = OrderIntent(
        order_id="o1", symbol="005930", side=Side.SELL, quantity=Decimal("10")
    )
    bar = _bar(70000)

    status, fill, _ = sim.execute(order, bar)
    assert status == ExecutionStatus.FILLED
    # 70000 x 0.9995 = 69965
    assert fill is not None
    assert fill.price == Decimal("69965.000")


# ---------------------------------------------------------------------------
# §30 Test 3: Buy Fee
# ---------------------------------------------------------------------------


def test_buy_fee() -> None:
    fee = calculate_fee(Decimal("1000000"), Decimal("0.00015"))
    assert fee == Decimal("150")


# ---------------------------------------------------------------------------
# §30 Test 4: Sell Tax
# ---------------------------------------------------------------------------


def test_sell_tax() -> None:
    tax = calculate_tax(Decimal("1000000"), Decimal("0.0018"), is_sell=True)
    assert tax == Decimal("1800")


def test_buy_tax_zero() -> None:
    tax = calculate_tax(Decimal("1000000"), Decimal("0.0018"), is_sell=False)
    assert tax == Decimal("0")


# ---------------------------------------------------------------------------
# §30 Test 5: Buy Total Cost = gross_value + fee
# ---------------------------------------------------------------------------


def test_buy_total_cost() -> None:
    sim = ExecutionSimulator()
    order = OrderIntent(
        order_id="o1", symbol="005930", side=Side.BUY, quantity=Decimal("100")
    )
    bar = _bar(10000)  # price=10005, gross=1,000,500

    _, fill, _ = sim.execute(order, bar)
    assert fill is not None
    # gross=1,000,500, fee=1,000,500x0.00015≈150.075
    total = fill.gross_value + fill.fee
    assert total == Decimal("1000650.075")


# ---------------------------------------------------------------------------
# §30 Test 6: Sell Net Proceeds = gross - fee - tax
# ---------------------------------------------------------------------------


def test_sell_net_proceeds() -> None:
    sim = ExecutionSimulator()
    order = OrderIntent(
        order_id="o1", symbol="005930", side=Side.SELL, quantity=Decimal("100")
    )
    bar = _bar(10000)

    _, fill, _ = sim.execute(order, bar)
    assert fill is not None
    net = fill.gross_value - fill.fee - fill.tax
    # price=9995, gross=999,500
    # fee=999500x0.00015=149.925, tax=999500x0.0018=1799.1
    # net=999500-149.925-1799.1=997550.975
    assert net == Decimal("997550.975")


# ---------------------------------------------------------------------------
# §30 Test 7: Invalid Quantity → REJECTED
# ---------------------------------------------------------------------------


def test_reject_zero_quantity() -> None:
    sim = ExecutionSimulator()
    order = OrderIntent(
        order_id="o1", symbol="005930", side=Side.BUY, quantity=Decimal("0")
    )
    bar = _bar()

    status, fill, reason = sim.execute(order, bar)
    assert status == ExecutionStatus.REJECTED
    assert fill is None
    assert "수량" in (reason or "")


# ---------------------------------------------------------------------------
# §30 Test 8: Duplicate Order → REJECTED
# ---------------------------------------------------------------------------


def test_reject_duplicate_order() -> None:
    sim = ExecutionSimulator()
    order = OrderIntent(
        order_id="o1", symbol="005930", side=Side.BUY, quantity=Decimal("10")
    )
    bar = _bar()

    status1, _, _ = sim.execute(order, bar)
    assert status1 == ExecutionStatus.FILLED

    status2, _, reason = sim.execute(order, bar)
    assert status2 == ExecutionStatus.REJECTED
    assert "중복" in (reason or "")


# ---------------------------------------------------------------------------
# §30 Test 9: 결정론 — 같은 입력 → 같은 출력
# ---------------------------------------------------------------------------


def test_deterministic_execution() -> None:
    order = OrderIntent(
        order_id="o1", symbol="005930", side=Side.BUY, quantity=Decimal("10")
    )
    bar = _bar(70000)

    sim1 = ExecutionSimulator()
    sim2 = ExecutionSimulator()

    _, fill1, _ = sim1.execute(order, bar)
    _, fill2, _ = sim2.execute(order, bar)

    assert fill1 is not None
    assert fill2 is not None
    assert fill1.price == fill2.price
    assert fill1.gross_value == fill2.gross_value
    assert fill1.fee == fill2.fee


# ---------------------------------------------------------------------------
# CostModel 기본값
# ---------------------------------------------------------------------------


def test_cost_model_defaults() -> None:
    cm = CostModel()
    assert cm.fee_rate == Decimal("0.00015")
    assert cm.tax_rate == Decimal("0.0018")
    assert cm.slippage_rate == Decimal("0.0005")


def test_build_research_cost_model_defaults_and_mult() -> None:
    cm1 = build_research_cost_model()
    assert cm1.fee_rate == KRX_RESEARCH_FEE_RATE == Decimal("0.00015")
    assert cm1.slippage_rate == KRX_RESEARCH_SLIPPAGE_RATE == Decimal("0.002")
    assert cm1.sell_tax_by_year == KRX_SELL_TAX_BY_YEAR

    cm2 = build_research_cost_model(Decimal("2"))
    assert cm2.fee_rate == Decimal("0.00030")
    assert cm2.slippage_rate == Decimal("0.004")
    assert cm2.resolve_tax_rate(2023) == Decimal("0.0040")


@pytest.mark.parametrize("bad_mult", [Decimal("0"), Decimal("-1")])
def test_build_research_cost_model_rejects_non_positive_mult(bad_mult: Decimal) -> None:
    with pytest.raises(ValueError, match="cost_mult"):
        build_research_cost_model(bad_mult)


# ---------------------------------------------------------------------------
# 슬리피지 순수 함수
# ---------------------------------------------------------------------------


def test_slippage_buy() -> None:
    price = calculate_slippage_price(
        Decimal("70000"), side_is_buy=True, slippage_rate=Decimal("0.0005")
    )
    assert price == Decimal("70035")


def test_slippage_sell() -> None:
    price = calculate_slippage_price(
        Decimal("70000"), side_is_buy=False, slippage_rate=Decimal("0.0005")
    )
    assert price == Decimal("69965")


def test_limit_down_locked_sell_rejected_and_unlocked_filled() -> None:
    """점하한가(open <= -29.9% & high <= open) 매도 차단, 장중 해제 시 체결, 기본값 0-diff."""
    locked_bar = ExecutionBar(
        symbol="005930",
        timestamp=NOW,
        open=Decimal("7000"),
        high=Decimal("7000"),
        low=Decimal("7000"),
        close=Decimal("7000"),
        volume=Decimal("5000"),
    )
    unlocked_bar = ExecutionBar(
        symbol="005930",
        timestamp=NOW,
        open=Decimal("7000"),
        high=Decimal("7200"),
        low=Decimal("7000"),
        close=Decimal("7150"),
        volume=Decimal("50000"),
    )
    sell_order = OrderIntent(
        order_id="s-ld-1", symbol="005930", side=Side.SELL, quantity=Decimal("10")
    )

    # 기본값(False)은 기존 0-diff 유지
    default_sim = ExecutionSimulator()
    st_def, fill_def, _ = default_sim.execute(
        sell_order, locked_bar, prev_close=Decimal("10000")
    )
    assert st_def == ExecutionStatus.FILLED
    assert fill_def is not None

    # block_limit_down_sell=True: 점하한가 매도 차단, 재시도 허용(_processed_orders 미등록)
    strict_sim = ExecutionSimulator(block_limit_down_sell=True)
    st_lock, fill_lock, reason = strict_sim.execute(
        sell_order, locked_bar, prev_close=Decimal("10000")
    )
    assert st_lock == ExecutionStatus.REJECTED
    assert fill_lock is None
    assert (reason or "").startswith(LIMIT_DOWN_REJECTION_PREFIX)

    # 장중 하한가 해제 시(high > open) 동일 order_id라도 체결 가능
    st_unlock, fill_unlock, _ = strict_sim.execute(
        sell_order, unlocked_bar, prev_close=Decimal("10000")
    )
    assert st_unlock == ExecutionStatus.FILLED
    assert fill_unlock is not None


def test_block_zero_volume_guard() -> None:
    """block_zero_volume=True 시 거래량 0 체결 차단, 기본값(False)은 기존 동작 유지."""
    zero_vol_bar = ExecutionBar(
        symbol="005930",
        timestamp=NOW,
        open=Decimal("70000"),
        high=Decimal("70000"),
        low=Decimal("70000"),
        close=Decimal("70000"),
        volume=Decimal("0"),
    )
    order = OrderIntent(
        order_id="o-zv", symbol="005930", side=Side.BUY, quantity=Decimal("5")
    )

    st_def, _, _ = ExecutionSimulator().execute(order, zero_vol_bar)
    assert st_def == ExecutionStatus.FILLED

    st_blk, fill_blk, reason = ExecutionSimulator(block_zero_volume=True).execute(
        order, zero_vol_bar
    )
    assert st_blk == ExecutionStatus.REJECTED
    assert fill_blk is None
    assert (reason or "").startswith(ZERO_VOLUME_REJECTION_PREFIX)


def test_cost_model_krx_tick_rounding_and_etf_tax_exemption() -> None:
    """KRX 연도별 호가단위 라운딩(매수 올림/매도 내림)과 ETF 거래세 면제를 검증한다."""
    assert krx_tick_size(15000, year=2022) == 50
    assert krx_tick_size(15000, year=2023) == 10
    assert krx_tick_size(70000, year=2024) == 100

    cm = CostModel(
        fee_rate=Decimal("0.00015"),
        tax_rate=Decimal("0.0018"),
        slippage_rate=Decimal("0.0005"),
        round_to_krx_tick=True,
        etf_symbols=frozenset({"102110"}),
    )
    sim = ExecutionSimulator(cost_model=cm)
    buy_fill = sim.execute(
        OrderIntent(order_id="b-tk", symbol="005930", side=Side.BUY, quantity=Decimal("10")),
        _bar(70000),
    )[1]
    assert buy_fill is not None
    # 70,000 * 1.0005 = 70,035 -> 100원 호가 올림 = 70,100
    assert buy_fill.price == Decimal("70100")

    sell_stock = sim.execute(
        OrderIntent(order_id="s-tk", symbol="005930", side=Side.SELL, quantity=Decimal("10")),
        _bar(70000),
    )[1]
    assert sell_stock is not None
    # 70,000 * 0.9995 = 69,965 -> 100원 호가 내림 = 69,900
    assert sell_stock.price == Decimal("69900")
    assert sell_stock.tax > Decimal("0")

    sell_etf = sim.execute(
        OrderIntent(order_id="s-etf", symbol="102110", side=Side.SELL, quantity=Decimal("10")),
        _bar(70000),
    )[1]
    assert sell_etf is not None
    assert sell_etf.tax == Decimal("0")


def test_execution_fill_id_is_deterministic() -> None:
    """동일 OrderIntent·Bar로 실행 시 서로 다른 ExecutionSimulator도 동일 fill_id를 반환한다."""
    order = OrderIntent(
        order_id="det-001", symbol="005930", side=Side.BUY, quantity=Decimal("5")
    )
    bar = _bar(70000)
    st1, fill1, _ = ExecutionSimulator().execute(order, bar)
    st2, fill2, _ = ExecutionSimulator().execute(order, bar)
    assert st1 == ExecutionStatus.FILLED and st2 == ExecutionStatus.FILLED
    assert fill1 is not None and fill2 is not None
    assert fill1.fill_id == fill2.fill_id == "fill-det-001"


def test_block_limit_down_uses_exact_krx_lower_limit_for_low_price_stocks() -> None:
    """저가주(-29.6%~-29.8% 호가 절사) 점하한가를 전일 종가 기준 실제 KRX 하한가로 차단한다."""
    # 2022년 1,010원: 호가 5원 -> 폭 floor(303/5)*5 = 300 -> 하한가 710원 (-29.70%)
    assert krx_lower_limit_price(Decimal("1010"), year=2022) == Decimal("710")
    # 2024년 2,010원: 호가 5원 -> 폭 floor(603/5)*5 = 600 -> 하한가 1,410원 (-29.85%)
    assert krx_lower_limit_price(Decimal("2010"), year=2024) == Decimal("1410")
    # 2024년 1,500원: 호가 1원 -> 폭 450 -> 하한가 1,050원 (-30.00%)
    assert krx_lower_limit_price(Decimal("1500"), year=2024) == Decimal("1050")

    sim = ExecutionSimulator(block_limit_down_sell=True)
    bar_locked_2022 = ExecutionBar(
        symbol="000001",
        timestamp=datetime(2022, 6, 15, 9, 0, tzinfo=UTC),
        open=Decimal("710"),
        high=Decimal("710"),
        low=Decimal("710"),
        close=Decimal("710"),
        volume=Decimal("1000"),
    )
    st_ld, fill_ld, reason_ld = sim.execute(
        OrderIntent(order_id="ld-low-1", symbol="000001", side=Side.SELL, quantity=Decimal("10")),
        bar_locked_2022,
        prev_close=Decimal("1010"),
    )
    assert st_ld == ExecutionStatus.REJECTED
    assert fill_ld is None
    assert (reason_ld or "").startswith(LIMIT_DOWN_REJECTION_PREFIX)

    # 하한가보다 1호가 위(1,415원, 2024년 기준 2,010원)는 정상 체결 허용
    bar_above_2024 = ExecutionBar(
        symbol="000002",
        timestamp=datetime(2024, 6, 15, 9, 0, tzinfo=UTC),
        open=Decimal("1415"),
        high=Decimal("1415"),
        low=Decimal("1415"),
        close=Decimal("1415"),
        volume=Decimal("1000"),
    )
    st_ok, fill_ok, _ = sim.execute(
        OrderIntent(order_id="ld-low-2", symbol="000002", side=Side.SELL, quantity=Decimal("10")),
        bar_above_2024,
        prev_close=Decimal("2010"),
    )
    assert st_ok == ExecutionStatus.FILLED
    assert fill_ok is not None
