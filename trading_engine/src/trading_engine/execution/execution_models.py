"""Execution 모델 — OrderIntent, ExecutionBar.

03_EXECUTION_SIMULATOR.md §4, §14 근거.
Fill, ExecutionStatus, Side, OrderType은 common.py에 정의.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from trading_engine.common import OrderType, Side


@dataclass(frozen=True)
class OrderIntent:
    """전략이 생성한 주문 의도 (03_EXECUTION_SIMULATOR §4).

    Execution Simulator는 이 입력을 받아 Fill을 생성한다.
    초기 버전: MARKET 주문만 지원.
    """

    order_id: str
    symbol: str
    side: Side
    quantity: Decimal
    order_type: OrderType = OrderType.MARKET
    created_at: datetime | None = None


@dataclass(frozen=True)
class ExecutionBar:
    """체결에 사용할 시장 데이터 (03_EXECUTION_SIMULATOR §14).

    일봉 백테스트: 다음 거래일의 OHLCV 봉 하나를 나타낸다.
    모든 가격은 Decimal (금융 계산 정밀도).
    """

    symbol: str
    timestamp: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
