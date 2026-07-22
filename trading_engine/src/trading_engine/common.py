"""V2 전략 엔진 공통 타입.

01~04 모든 모듈이 공유하는 핵심 타입을 정의한다.
문서 근거: 02_PORTFOLIO_MANAGER §5(Money), 03_EXECUTION_SIMULATOR §4~§5(Fill, OrderType).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum


# 02_PORTFOLIO_MANAGER §5: 금액은 Decimal 사용 (float 금지)
Money = Decimal


class Side(Enum):
    """매수/매도 방향."""

    BUY = "BUY"
    SELL = "SELL"


class OrderType(Enum):
    """주문 유형. 초기 버전에서는 MARKET만 지원 (03_EXECUTION_SIMULATOR §4)."""

    MARKET = "MARKET"


class ExecutionStatus(Enum):
    """체결 상태 (03_EXECUTION_SIMULATOR §17)."""

    FILLED = "FILLED"
    REJECTED = "REJECTED"


@dataclass(frozen=True)
class Fill:
    """체결 결과 (03_EXECUTION_SIMULATOR §5).

    Execution Simulator가 생성하고 Portfolio Manager가 소비한다.
    Portfolio 상태는 Fill 수신 시점에만 변경된다 (02_PORTFOLIO_MANAGER §24).
    """

    fill_id: str
    order_id: str
    symbol: str
    side: Side
    quantity: Decimal
    price: Decimal  # 실제 체결가 (슬리피지 포함)
    gross_value: Decimal  # 체결가 × 수량
    fee: Decimal  # 수수료
    tax: Decimal  # 거래세 (매도 시 > 0)
    slippage: Decimal  # 적용된 슬리피지 금액
    timestamp: datetime
