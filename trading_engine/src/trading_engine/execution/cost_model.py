"""CostModel — 거래 비용 계산.

03_EXECUTION_SIMULATOR.md §9~§12 근거.

모든 비용은 설정으로 변경 가능해야 한다 (하드코딩 금지).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class CostModel:
    """거래 비용 모델 (03_EXECUTION_SIMULATOR §9).

    초기값 (한국 주식시장 기준):
    - fee_rate: 0.015% (매수·매도 공통)
    - tax_rate: 0.18% (매도 시에만)
    - slippage_rate: 0.05%
    """

    fee_rate: Decimal = Decimal("0.00015")
    tax_rate: Decimal = Decimal("0.0018")
    slippage_rate: Decimal = Decimal("0.0005")


def calculate_slippage_price(
    market_price: Decimal,
    side_is_buy: bool,
    slippage_rate: Decimal,
) -> Decimal:
    """슬리피지 적용 체결가 (03_EXECUTION_SIMULATOR §8).

    매수: market_price × (1 + slippage_rate)
    매도: market_price × (1 - slippage_rate)
    """
    if side_is_buy:
        return market_price * (Decimal("1") + slippage_rate)
    return market_price * (Decimal("1") - slippage_rate)


def calculate_fee(gross_value: Decimal, fee_rate: Decimal) -> Decimal:
    """수수료 계산 (03_EXECUTION_SIMULATOR §10)."""
    return gross_value * fee_rate


def calculate_tax(gross_value: Decimal, tax_rate: Decimal, is_sell: bool) -> Decimal:
    """거래세 계산 (03_EXECUTION_SIMULATOR §11).

    매수: tax = 0
    매도: tax = gross_value × tax_rate
    """
    if not is_sell:
        return Decimal("0")
    return gross_value * tax_rate
