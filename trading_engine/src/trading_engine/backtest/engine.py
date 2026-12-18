"""Backtest Engine — 모듈 오케스트레이터.

06_BACKTEST_ENGINE.md §1~§45 근거.

Event-driven 9-stage loop:
  Clock → Fill 이전 주문 → Portfolio 갱신 → MTM → Strategy →
  Risk → Portfolio Target → 주문 예약 → Equity 기록
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from trading_engine.common import ExecutionStatus, Money, Side
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.portfolio.portfolio_errors import (
    ExcessiveSellError,
    InsufficientCashError,
    PositionNotFoundError,
)
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.portfolio.portfolio_snapshot import PortfolioSnapshot
from trading_engine.risk.risk_manager import RiskManager
from trading_engine.risk.risk_models import (
    MarketSnapshot,
    ProposedOrder,
    RiskCheckRequest,
    RiskConfig,
)
from trading_engine.risk.risk_models import (
    PortfolioSnapshot as RiskPortfolioSnapshot,
)
from trading_engine.strategy.market_state import RegimeGate

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BacktestConfig:
    initial_capital: Money
    start_date: datetime
    end_date: datetime
    symbols: list[str] = field(default_factory=list)
    # None이면 기존 Baseline 동작(10주 고정 x 레짐 스케일) 유지, 정수면 slot 예산 배분
    slot_count: int | None = None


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


@dataclass
class BacktestResult:
    initial_capital: Money
    final_equity: Money
    total_return_pct: float = 0.0
    trades: list[Trade] = field(default_factory=list)
    equity_curve: list[EquityPoint] = field(default_factory=list)


class BacktestEngine:
    """백테스트 실행 엔진 (06_BACKTEST_ENGINE §2).

    각 모듈의 내부 로직을 직접 구현하지 않고 오케스트레이션만 수행.
    """

    def __init__(
        self,
        config: BacktestConfig,
        portfolio: PortfolioManager,
        execution: ExecutionSimulator,
        risk: RiskManager | None = None,
    ) -> None:
        self._config = config
        self._portfolio = portfolio
        self._execution = execution
        self._risk = risk or RiskManager()
        self._trades: list[Trade] = []
        self._equity_curve: list[EquityPoint] = []

    def run(  # noqa: PLR0912
        self,
        timeline: list[datetime],
        get_bar: Callable[[str, datetime], ExecutionBar],
        get_signal: Callable[[str, datetime], Any] | None = None,
        get_regime: Callable[[datetime], RegimeGate | None] | None = None,
    ) -> BacktestResult:
        pending_orders: list[OrderIntent] = []
        pending_buy_symbols: set[str] = set()
        slot_mode = self._config.slot_count is not None

        for ts in timeline:
            # 1. 이전 주문 체결 (§10 step 1-2)
            self._fill_pending_orders(pending_orders, get_bar, ts)
            pending_orders.clear()
            pending_buy_symbols.clear()

            # 2. MTM (§10 step 4)
            self._record_equity(ts)

            # 3. 전략 신호 (§10 step 5)
            regime = get_regime(ts) if get_regime is not None else None
            if regime is not None and regime.forced_reduce_pct >= 1.0:
                pending_orders.extend(self._crisis_sell_orders(ts))
                continue

            if get_signal:
                for symbol in self._config.symbols:
                    signal = get_signal(symbol, ts)
                    if signal is None:
                        continue

                    bar = get_bar(symbol, ts)
                    action = signal.action.value

                    if action == "BUY":
                        if slot_mode:
                            max_positions = getattr(self._risk, "max_positions", None)
                            occupied = (
                                {p.symbol for p in self._portfolio.get_positions()}
                                | pending_buy_symbols
                            )
                            if max_positions is not None and len(occupied) >= max_positions:
                                continue
                            base_qty = _resolve_slot_qty(
                                self._portfolio.snapshot(ts),
                                bar.open,
                                int(self._config.slot_count or 1),
                                regime,
                            )
                        else:
                            base_qty = _resolve_buy_qty(regime)
                        if base_qty <= 0:
                            continue
                        order = OrderIntent(
                            order_id=f"{symbol}-B-{ts.isoformat()}",
                            symbol=symbol,
                            side=Side.BUY,
                            quantity=base_qty,
                        )
                        decision = self._risk.evaluate(
                            RiskCheckRequest(
                                order=ProposedOrder(
                                    symbol=symbol,
                                    side=Side.BUY,
                                    quantity=base_qty,
                                    estimated_price=bar.open,
                                ),
                                portfolio=_to_risk_snapshot(
                                    self._portfolio.snapshot(ts)
                                ),
                                market=MarketSnapshot(
                                    symbol=symbol, last_price=bar.close
                                ),
                                risk_config=RiskConfig(),
                            )
                        )
                        if decision.approved:
                            if slot_mode:
                                approved_qty = decision.approved_quantity
                                if approved_qty <= 0:
                                    continue
                                order = OrderIntent(
                                    order_id=order.order_id,
                                    symbol=symbol,
                                    side=Side.BUY,
                                    quantity=approved_qty,
                                )
                                pending_buy_symbols.add(symbol)
                            pending_orders.append(order)

                    elif action == "SELL":
                        pos = self._portfolio.get_position(symbol)
                        if pos is None:
                            continue
                        order = OrderIntent(
                            order_id=f"{symbol}-S-{ts.isoformat()}",
                            symbol=symbol,
                            side=Side.SELL,
                            quantity=pos.quantity,
                        )
                        pending_orders.append(order)

        final_equity = self._portfolio.snapshot().equity
        total_return_pct = float(
            (final_equity - self._config.initial_capital)
            / self._config.initial_capital
            * 100
        )
        return BacktestResult(
            initial_capital=self._config.initial_capital,
            final_equity=final_equity,
            total_return_pct=total_return_pct,
            trades=list(self._trades),
            equity_curve=list(self._equity_curve),
        )

    def _fill_pending_orders(
        self,
        pending_orders: list[OrderIntent],
        get_bar: Callable[[str, datetime], ExecutionBar],
        ts: datetime,
    ) -> None:
        for order in pending_orders:
            bar = get_bar(order.symbol, ts)
            status, fill, _ = self._execution.execute(order, bar)
            if status == ExecutionStatus.FILLED and fill:
                try:
                    if fill.side.name == "BUY":
                        self._portfolio.apply_buy(fill)
                    else:
                        self._portfolio.apply_sell(fill)
                except (InsufficientCashError, PositionNotFoundError, ExcessiveSellError) as e:
                    logger.warning("order skipped: %s %s (%s)", order.order_id, order.symbol, e)

    def _crisis_sell_orders(self, ts: datetime) -> list[OrderIntent]:
        orders: list[OrderIntent] = []
        for symbol in self._config.symbols:
            pos = self._portfolio.get_position(symbol)
            if pos is not None and pos.quantity > 0:
                orders.append(
                    OrderIntent(
                        order_id=f"{symbol}-CRISIS-{ts.isoformat()}",
                        symbol=symbol,
                        side=Side.SELL,
                        quantity=pos.quantity,
                    )
                )
        return orders

    def _record_equity(self, ts: datetime) -> None:
        snap = self._portfolio.snapshot(ts)
        self._equity_curve.append(
            EquityPoint(
                timestamp=ts,
                cash=snap.cash,
                invested_value=snap.total_exposure,
                total_equity=snap.equity,
            )
        )


def _resolve_buy_qty(regime: RegimeGate | None) -> Decimal:
    """레짐 게이트의 진입 허용 여부와 최대 총노출 비율을 반영해 기본 주문 수량을 계산한다."""
    if regime is None:
        return Decimal("10")
    if not regime.allow_new_entry or regime.max_gross_exposure <= 0.0:
        return Decimal("0")
    scale = Decimal(str(min(1.0, max(0.0, regime.max_gross_exposure))))
    return (Decimal("10") * scale).to_integral_value()


def _resolve_slot_qty(
    snapshot: PortfolioSnapshot,
    price: Money,
    slot_count: int,
    regime: RegimeGate | None,
) -> Decimal:
    """슬롯 수(1/5/10 등) 기준 예산을 주문 가능 주식 수(정수)로 환산한다."""
    if price <= 0 or slot_count < 1:
        return Decimal("0")
    if regime is not None and (
        not regime.allow_new_entry or regime.max_gross_exposure <= 0.0
    ):
        return Decimal("0")
    scale = (
        Decimal(str(min(1.0, max(0.0, regime.max_gross_exposure))))
        if regime is not None
        else Decimal("1")
    )
    budget = min(snapshot.equity / Decimal(slot_count), snapshot.cash) * scale
    # 체결 슬리피지·수수료 여유(약 0.2%)를 남겨 현금 부족으로 주문이 누락되지 않게 한다.
    qty = int(budget / (price * Decimal("1.002")))
    return Decimal(max(0, qty))


def _to_risk_snapshot(ps: PortfolioSnapshot) -> RiskPortfolioSnapshot:
    return RiskPortfolioSnapshot(
        timestamp=ps.timestamp,
        cash=ps.cash,
        equity=ps.equity,
        realized_pnl=ps.realized_pnl,
        unrealized_pnl=ps.unrealized_pnl,
        total_exposure=ps.total_exposure,
        position_count=ps.position_count,
        peak_equity=ps.peak_equity,
        drawdown=ps.drawdown,
    )
