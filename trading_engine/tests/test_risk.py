"""Risk Manager 테스트.

04_RISK_MANAGER.md §23 근거 (최소 20개 단위 테스트).
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from trading_engine.common import Side
from trading_engine.portfolio.portfolio_snapshot import PortfolioSnapshot
from trading_engine.risk.risk_calculations import (
    calculate_cash_limit,
    calculate_order_limit,
    calculate_position_limit,
    calculate_total_investment_limit,
    check_daily_loss,
)
from trading_engine.risk.risk_manager import RiskManager
from trading_engine.risk.risk_models import (
    MarketSnapshot,
    ProposedOrder,
    RiskCheckRequest,
    RiskConfig,
    RiskDecisionType,
)

NOW = datetime(2024, 6, 15, 9, 0, tzinfo=UTC)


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
    # max_position = 10M x 20% = 2M, remaining = 2M - 1.9M = 100K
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


# ---------------------------------------------------------------------------
# 확장 리스크 가드 (낙폭 디리스킹/중단, 참여율 Fail-Closed, 섹터 집중 한도)
# ---------------------------------------------------------------------------


def test_drawdown_halt_blocks_buy_allows_sell() -> None:
    """drawdown >= dd_halt_pct 시 신규 BUY는 REJECT(DRAWDOWN_HALT), SELL은 승인해야 한다."""
    rm = RiskManager(config=RiskConfig(dd_halt_pct=Decimal("0.15")))
    dd_port = PortfolioSnapshot(
        timestamp=NOW,
        cash=Decimal("5000000"),
        equity=Decimal("8500000"),
        realized_pnl=Decimal("0"),
        unrealized_pnl=Decimal("-1500000"),
        total_exposure=Decimal("3500000"),
        position_count=2,
        peak_equity=Decimal("10000000"),
        drawdown=Decimal("0.15"),
    )
    buy_dec = rm.evaluate(
        _request(order=_order(side=Side.BUY, quantity=10, price=10000), portfolio=dd_port)
    )
    assert buy_dec.decision == RiskDecisionType.REJECT
    assert any(r.code == "DRAWDOWN_HALT" for r in buy_dec.reasons)

    sell_dec = rm.evaluate(
        _request(order=_order(side=Side.SELL, quantity=10, price=10000), portfolio=dd_port)
    )
    assert sell_dec.approved is True
    assert sell_dec.approved_quantity == Decimal("10")


def test_drawdown_throttle_scales_position_and_total_caps() -> None:
    """dd_throttle 도달 시 max_position_pct·max_total_invested_pct가 scale로 감축된다."""
    rm = RiskManager(
        config=RiskConfig(
            max_position_pct=Decimal("0.20"),
            max_order_pct=Decimal("0.20"),
            max_total_invested_pct=Decimal("1.00"),
            min_cash_pct=Decimal("0.0"),
            dd_throttle_pct=Decimal("0.08"),
            dd_throttle_scale=Decimal("0.5"),
            dd_halt_pct=Decimal("0.15"),
        )
    )
    dd_port = PortfolioSnapshot(
        timestamp=NOW,
        cash=Decimal("9000000"),
        equity=Decimal("10000000"),
        realized_pnl=Decimal("0"),
        unrealized_pnl=Decimal("0"),
        total_exposure=Decimal("1000000"),
        position_count=1,
        peak_equity=Decimal("11000000"),
        drawdown=Decimal("0.09"),
    )
    # 종목당 상한 20% * 0.5 = 10% = 1,000,000원 -> 10,000원 100주
    dec = rm.evaluate(
        _request(
            order=ProposedOrder(
                symbol="005930",
                side=Side.BUY,
                quantity=Decimal("150"),
                estimated_price=Decimal("10000"),
                current_symbol_exposure=Decimal("0"),
            ),
            portfolio=dd_port,
        )
    )
    assert dec.decision == RiskDecisionType.REDUCE
    assert dec.approved_quantity == Decimal("100")


def test_participation_limit_fail_closed_on_missing_or_zero_adtv() -> None:
    """옵션 B: max_participation_pct 설정 시 adtv_20 결측/0은 차단, 양수는 정수주 절삭."""
    rm = RiskManager(
        config=RiskConfig(
            max_position_pct=Decimal("1.0"),
            max_order_pct=Decimal("1.0"),
            max_total_invested_pct=Decimal("1.0"),
            min_cash_pct=Decimal("0.0"),
            max_participation_pct=Decimal("0.005"),
            fail_closed_on_missing_adtv=True,
        )
    )
    port = _portfolio(equity=10000000, cash=10000000, invested=0, positions=0)
    # 결측(None) -> 차단
    miss_dec = rm.evaluate(
        _request(
            order=_order(quantity=10, price=10000),
            portfolio=port,
            market=MarketSnapshot(symbol="005930", last_price=Decimal("10000"), adtv_20=None),
        )
    )
    assert miss_dec.decision == RiskDecisionType.REJECT
    assert any(r.code == "MISSING_OR_ZERO_ADTV" for r in miss_dec.reasons)

    # 유효 거래대금 100,000,000원 * 0.5% = 500,000원 -> 10,000원 50주
    ok_dec = rm.evaluate(
        _request(
            order=_order(quantity=80, price=10000),
            portfolio=port,
            market=MarketSnapshot(
                symbol="005930", last_price=Decimal("10000"), adtv_20=Decimal("100000000")
            ),
        )
    )
    assert ok_dec.decision == RiskDecisionType.REDUCE
    assert ok_dec.approved_quantity == Decimal("50")


def test_sector_limit_pct_max_positions_and_unknown_bucket() -> None:
    """섹터 비중 상한, 최대 섹터 종목 수, 미분류('')의 UNKNOWN 버킷 합산을 강제한다."""
    rm = RiskManager(
        config=RiskConfig(
            max_position_pct=Decimal("0.50"),
            max_order_pct=Decimal("0.50"),
            max_total_invested_pct=Decimal("1.00"),
            min_cash_pct=Decimal("0.0"),
            max_sector_pct=Decimal("0.35"),
            max_sector_positions=2,
        )
    )
    port = PortfolioSnapshot(
        timestamp=NOW,
        cash=Decimal("7000000"),
        equity=Decimal("10000000"),
        realized_pnl=Decimal("0"),
        unrealized_pnl=Decimal("0"),
        total_exposure=Decimal("3000000"),
        position_count=2,
        peak_equity=Decimal("10000000"),
        drawdown=Decimal("0"),
        sector_exposures={"IT": Decimal("2000000"), "UNKNOWN": Decimal("1000000")},
        sector_counts={"IT": 1, "UNKNOWN": 2},
    )
    # IT 잔여 한도: 3,500,000 - 2,000,000 = 1,500,000원 -> 10,000원 150주
    it_dec = rm.evaluate(
        _request(
            order=ProposedOrder(
                symbol="000660",
                side=Side.BUY,
                quantity=300,
                estimated_price=Decimal("10000"),
                current_symbol_exposure=Decimal("0"),
                sector="IT",
            ),
            portfolio=port,
        )
    )
    assert it_dec.decision == RiskDecisionType.REDUCE
    assert it_dec.approved_quantity == Decimal("150")

    # sector="" -> "UNKNOWN" 버킷 매핑 -> 이미 2종목이라 MAX_SECTOR_POSITIONS 차단
    unk_dec = rm.evaluate(
        _request(
            order=ProposedOrder(
                symbol="999999",
                side=Side.BUY,
                quantity=50,
                estimated_price=Decimal("10000"),
                current_symbol_exposure=Decimal("0"),
                sector="",
            ),
            portfolio=port,
        )
    )
    assert unk_dec.decision == RiskDecisionType.REJECT
    assert any(r.code == "MAX_SECTOR_POSITIONS" for r in unk_dec.reasons)

