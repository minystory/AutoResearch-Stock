"""Execution Simulator — OrderIntent를 Fill로 변환.

03_EXECUTION_SIMULATOR.md §1~§37 근거.

핵심 규칙:
- Signal(Day N Close) → Fill(Day N+1 Open) — Same-bar execution 금지
- 결정론적: 같은 입력 → 같은 출력
- 초기 버전: MARKET 주문만, Full Fill or Rejected
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from trading_engine.common import ExecutionStatus, Fill, Side
from trading_engine.execution.cost_model import (
    CostModel,
    calculate_fee,
    calculate_slippage_price,
    calculate_tax,
)
from trading_engine.execution.execution_errors import (
    DuplicateOrderError,
    MissingMarketDataError,
    OrderRejectedError,
)
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent


class ExecutionSimulator:
    """백테스트용 주문 체결 시뮬레이터 (03_EXECUTION_SIMULATOR §18).

    OrderIntent → ExecutionResult (Fill or Rejected)
    Portfolio를 직접 변경하지 않는다 — Fill만 반환.
    """

    def __init__(self, cost_model: CostModel | None = None) -> None:
        self._cost_model = cost_model or CostModel()
        self._processed_orders: set[str] = set()

    def execute(
        self, order: OrderIntent, bar: ExecutionBar
    ) -> tuple[ExecutionStatus, Fill | None, str | None]:
        """주문을 체결하여 (status, fill, reason)을 반환한다.

        결정론적 실행 (§28): 같은 입력 → 항상 같은 결과.
        """
        # 중복 주문 검증 (§25)
        if order.order_id in self._processed_orders:
            return (
                ExecutionStatus.REJECTED,
                None,
                f"중복 주문: {order.order_id}",
            )

        # 수량 검증 (§16)
        if order.quantity <= 0:
            return (
                ExecutionStatus.REJECTED,
                None,
                f"잘못된 수량: {order.quantity}",
            )

        # 시장 가격 검증 (§16)
        market_price = bar.open
        if market_price <= 0:
            return (
                ExecutionStatus.REJECTED,
                None,
                f"유효하지 않은 시장가: {market_price}",
            )

        is_buy = order.side == Side.BUY

        # 체결 가격 = 다음날 시가 + 슬리피지 (§7.2, §8)
        execution_price = calculate_slippage_price(
            market_price=market_price,
            side_is_buy=is_buy,
            slippage_rate=self._cost_model.slippage_rate,
        )

        gross_value = execution_price * order.quantity

        # 수수료 (§10)
        fee = calculate_fee(gross_value, self._cost_model.fee_rate)

        # 거래세 (§11)
        tax = calculate_tax(gross_value, self._cost_model.tax_rate, is_sell=not is_buy)

        # 슬리피지 금액 (시장가와의 차이)
        slippage_amount = abs(execution_price - market_price) * order.quantity

        fill = Fill(
            fill_id=f"fill-{uuid.uuid4().hex[:12]}",
            order_id=order.order_id,
            symbol=order.symbol,
            side=order.side,
            quantity=order.quantity,
            price=execution_price,
            gross_value=gross_value,
            fee=fee,
            tax=tax,
            slippage=slippage_amount,
            timestamp=bar.timestamp,
        )

        self._processed_orders.add(order.order_id)
        return (ExecutionStatus.FILLED, fill, None)
