"""Portfolio Manager — 현금·포지션·Equity 관리.

02_PORTFOLIO_MANAGER.md §2~§27 근거.

핵심 원칙:
- Portfolio Manager는 전략을 알지 못한다 (§2.1)
- 현금은 PortfolioManager만 소유한다 (§2.3)
- Fill 수신 시에만 상태가 변경된다 (§24)
- 모든 금액은 Decimal 사용 (§5)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from trading_engine.common import Fill, Money, Side
from trading_engine.portfolio.portfolio_errors import (
    DuplicateFillError,
    ExcessiveSellError,
    InsufficientCashError,
    PositionNotFoundError,
)
from trading_engine.portfolio.portfolio_snapshot import PortfolioSnapshot
from trading_engine.portfolio.position import (
    Position,
    calculate_average_entry_price,
    calculate_position_market_value,
    calculate_unrealized_pnl,
)


@dataclass
class TradeResult:
    """매수/매도 처리 결과."""

    success: bool
    realized_pnl: Money = Decimal("0")
    fee: Money = Decimal("0")
    tax: Money = Decimal("0")
    quantity: Money = Decimal("0")
    symbol: str = ""


class PortfolioManager:
    """투자 자산 상태 관리 (02_PORTFOLIO_MANAGER §1).

    책임: 현금, 포지션, 평균매입가, 평가금액, Equity, P&L
    비책임: 신호 생성, 주문 전송, 기술적 지표, 시장 국면
    """

    def __init__(self, initial_cash: Money) -> None:
        if initial_cash <= 0:
            raise ValueError(f"초기 현금은 양수여야 합니다: {initial_cash}")
        self._initial_cash: Money = initial_cash
        self._cash: Money = initial_cash
        self._positions: dict[str, Position] = {}
        self._realized_pnl: Money = Decimal("0")
        self._fees_paid: Money = Decimal("0")
        self._taxes_paid: Money = Decimal("0")
        self._peak_equity: Money = initial_cash
        self._processed_fills: set[str] = set()
        # 매수 시 지불한 수수료만 별도 추적 (매도 수수료는 realized_pnl에 포함)
        self._unaccounted_costs: Money = Decimal("0")

    # ------------------------------------------------------------------
    # 조회 API (02_PORTFOLIO_MANAGER §19)
    # ------------------------------------------------------------------

    def get_cash(self) -> Money:
        return self._cash

    def get_equity(
        self, prices: dict[str, Money] | None = None
    ) -> Money:
        """전체 Equity = cash + Σ(포지션 시장가치)."""
        position_value = self._calculate_total_position_value(prices)
        return self._cash + position_value

    def get_position(self, symbol: str) -> Position | None:
        return self._positions.get(symbol)

    def get_positions(self) -> list[Position]:
        return list(self._positions.values())

    def get_position_count(self) -> int:
        return len(self._positions)

    def get_total_exposure(
        self, prices: dict[str, Money] | None = None
    ) -> Money:
        return self._calculate_total_position_value(prices)

    def get_exposure_ratio(
        self, prices: dict[str, Money] | None = None
    ) -> Money:
        equity = self.get_equity(prices)
        if equity == 0:
            return Decimal("0")
        return self.get_total_exposure(prices) / equity

    def get_position_weight(
        self, symbol: str, prices: dict[str, Money] | None = None
    ) -> Money:
        pos = self._positions.get(symbol)
        if pos is None:
            return Decimal("0")
        if prices and symbol in prices:
            pos.current_price = prices[symbol]
        equity = self.get_equity(prices)
        if equity == 0:
            return Decimal("0")
        return calculate_position_market_value(pos) / equity

    def get_realized_pnl(self) -> Money:
        return self._realized_pnl

    def get_unrealized_pnl(
        self, prices: dict[str, Money] | None = None
    ) -> Money:
        return sum(
            (
                calculate_unrealized_pnl(self._update_position_price(p, prices))
                for p in self._positions.values()
            ),
            Decimal("0"),
        )

    # ------------------------------------------------------------------
    # 거래 처리 (02_PORTFOLIO_MANAGER §8~§12, §24)
    # ------------------------------------------------------------------

    def apply_buy(self, fill: Fill) -> TradeResult:
        """매수 Fill을 Portfolio에 반영 (§8~§12)."""
        self._check_duplicate_fill(fill)

        if fill.side != Side.BUY:
            raise ValueError(f"apply_buy에 SELL Fill 전달: {fill}")

        required_cash = fill.gross_value + fill.fee
        if required_cash > self._cash:
            raise InsufficientCashError(
                f"현금 부족: 필요 {required_cash}, 보유 {self._cash}"
            )

        # 현금 차감
        self._cash -= required_cash
        self._fees_paid += fill.fee
        self._unaccounted_costs += fill.fee  # 매수 수수료는 P&L 미포함

        # 포지션 갱신 (신규 or 추가)
        existing = self._positions.get(fill.symbol)
        if existing is None:
            self._positions[fill.symbol] = Position(
                symbol=fill.symbol,
                quantity=fill.quantity,
                average_entry_price=fill.price,
                current_price=fill.price,
                entry_timestamp=fill.timestamp,
                updated_at=fill.timestamp,
            )
        else:
            new_avg = calculate_average_entry_price(
                old_quantity=existing.quantity,
                old_avg_price=existing.average_entry_price,
                new_quantity=fill.quantity,
                new_price=fill.price,
            )
            existing.quantity += fill.quantity
            existing.average_entry_price = new_avg
            existing.current_price = fill.price
            existing.updated_at = fill.timestamp

        self._processed_fills.add(fill.fill_id)
        return TradeResult(
            success=True,
            quantity=fill.quantity,
            fee=fill.fee,
            symbol=fill.symbol,
        )

    def apply_sell(self, fill: Fill) -> TradeResult:
        """매도 Fill을 Portfolio에 반영 (§9~§10)."""
        self._check_duplicate_fill(fill)

        if fill.side != Side.SELL:
            raise ValueError(f"apply_sell에 BUY Fill 전달: {fill}")

        position = self._positions.get(fill.symbol)
        if position is None:
            raise PositionNotFoundError(f"보유하지 않은 종목 매도: {fill.symbol}")

        if fill.quantity > position.quantity:
            raise ExcessiveSellError(
                f"과도한 매도: 요청 {fill.quantity}, 보유 {position.quantity}"
            )

        # Realized P&L = (매도가 - 평균매입가) × 수량 - 수수료 - 세금
        cost_basis = position.average_entry_price * fill.quantity
        gross_proceeds = fill.gross_value
        realized = gross_proceeds - cost_basis - fill.fee - fill.tax

        # 현금 증가: 매도대금 - 수수료 - 세금
        self._cash += gross_proceeds - fill.fee - fill.tax
        self._realized_pnl += realized
        self._fees_paid += fill.fee
        self._taxes_paid += fill.tax

        # 포지션 갱신
        position.realized_pnl = position.realized_pnl + realized

        remaining = position.quantity - fill.quantity
        if remaining == Decimal("0"):
            del self._positions[fill.symbol]
        else:
            position.quantity = remaining
            position.updated_at = fill.timestamp

        self._processed_fills.add(fill.fill_id)
        return TradeResult(
            success=True,
            realized_pnl=realized,
            fee=fill.fee,
            tax=fill.tax,
            quantity=fill.quantity,
            symbol=fill.symbol,
        )

    # ------------------------------------------------------------------
    # Mark-to-Market & Snapshot (02_PORTFOLIO_MANAGER §16, §19)
    # ------------------------------------------------------------------

    def mark_to_market(
        self, prices: dict[str, Money], timestamp: datetime
    ) -> PortfolioSnapshot:
        """현재가로 포지션 재평가 후 스냅샷 반환."""
        for symbol, pos in self._positions.items():
            if symbol in prices:
                pos.current_price = prices[symbol]
                pos.unrealized_pnl = calculate_unrealized_pnl(pos)
        return self.snapshot(timestamp)

    def snapshot(self, timestamp: datetime | None = None) -> PortfolioSnapshot:
        """현재 포트폴리오 상태 스냅샷."""
        ts = timestamp or datetime.now()
        prices_for_equity = {
            s: p.current_price
            for s, p in self._positions.items()
            if p.current_price > 0
        }
        equity = self.get_equity(prices_for_equity)
        exposure = self._calculate_total_position_value(prices_for_equity)
        unrealized = self.get_unrealized_pnl(prices_for_equity)

        if equity > self._peak_equity:
            self._peak_equity = equity
        drawdown = (
            (self._peak_equity - equity) / self._peak_equity
            if self._peak_equity > 0
            else Decimal("0")
        )

        return PortfolioSnapshot(
            timestamp=ts,
            cash=self._cash,
            equity=equity,
            realized_pnl=self._realized_pnl,
            unrealized_pnl=unrealized,
            total_exposure=exposure,
            position_count=len(self._positions),
            peak_equity=self._peak_equity,
            drawdown=drawdown,
        )

    # ------------------------------------------------------------------
    # 상태 불변식 검증 (02_PORTFOLIO_MANAGER §27)
    # ------------------------------------------------------------------

    def verify_invariants(self, prices: dict[str, Money]) -> list[str]:
        """상태 불변식 검증. 위반 사항을 문자열 리스트로 반환."""
        violations: list[str] = []

        # cash >= 0
        if self._cash < 0:
            violations.append(f"현금 음수: {self._cash}")

        # quantity >= 0 (Position 생성 시 강제되므로 여기서는 확인만)
        for pos in self._positions.values():
            if pos.quantity <= 0:
                violations.append(f"{pos.symbol} 수량 <= 0: {pos.quantity}")

        # equity = cash + market_value
        market_value = self._calculate_total_position_value(prices)
        equity = self._cash + market_value
        # 부동소수점 오차 감안하여 1원 이내 허용
        calc_equity = self.get_equity(prices)
        if abs(equity - calc_equity) > Decimal("1"):
            violations.append(
                f"Equity 불일치: cash+mv={equity}, get_equity={calc_equity}"
            )

        # equity - initial_capital = realized + unrealized
        # 단, 매수 수수료는 P&L이 아닌 거래비용이므로 별도 차감
        # (매도 수수료/세금은 realized_pnl에 이미 포함됨)
        total_pnl = self._realized_pnl + self.get_unrealized_pnl(prices)
        equity_change = equity - self._initial_cash

        # 매수 수수료는 현금만 감소시키고 P&L에 반영되지 않음
        # equity_change = total_pnl - buy_fees (buy_fees = 총 수수료 - 매도 수수료)
        # → 단순화: 매수 수수료를 total_pnl에서 보정
        adjusted_pnl = total_pnl - self._unaccounted_costs
        if abs(equity_change - adjusted_pnl) > Decimal("1"):
            violations.append(
                f"P&L 불일치: equity_change={equity_change}, "
                f"adjusted_pnl={adjusted_pnl}, fees_paid={self._fees_paid}"
            )

        return violations

    # ------------------------------------------------------------------
    # 내부 헬퍼
    # ------------------------------------------------------------------

    def _calculate_total_position_value(
        self, prices: dict[str, Money] | None
    ) -> Money:
        total = Decimal("0")
        for pos in self._positions.values():
            updated = self._update_position_price(pos, prices)
            total += calculate_position_market_value(updated)
        return total

    @staticmethod
    def _update_position_price(
        pos: Position, prices: dict[str, Money] | None
    ) -> Position:
        if prices and pos.symbol in prices:
            pos.current_price = prices[pos.symbol]
        return pos

    def _check_duplicate_fill(self, fill: Fill) -> None:
        if fill.fill_id in self._processed_fills:
            raise DuplicateFillError(f"중복 Fill: {fill.fill_id}")
