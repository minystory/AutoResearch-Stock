"""CostModel — 거래 비용 계산 (KRX 연도별 거래세·슬리피지 지원).

03_EXECUTION_SIMULATOR.md §9~§12 및 ADR-040 근거.

모든 비용은 설정으로 변경 가능해야 한다 (하드코딩 금지).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

# KRX 개별주 연도별 매도 측 증권거래세율 (src/backtest/kr_guard.py 정합)
KRX_SELL_TAX_BY_YEAR: dict[int, Decimal] = {
    2016: Decimal("0.0030"),
    2017: Decimal("0.0030"),
    2018: Decimal("0.0030"),
    2019: Decimal("0.0030"),
    2020: Decimal("0.0025"),
    2021: Decimal("0.0023"),
    2022: Decimal("0.0023"),
    2023: Decimal("0.0020"),
    2024: Decimal("0.0018"),
    2025: Decimal("0.0015"),
    2026: Decimal("0.0020"),
}


@dataclass(frozen=True)
class CostModel:
    """거래 비용 모델 (03_EXECUTION_SIMULATOR §9).

    기본값(하위 호환):
    - fee_rate: 0.015% (매수·매도 공통)
    - tax_rate: 0.18% (매도 시에만, sell_tax_by_year 미지정 시 사용)
    - slippage_rate: 0.05%
    """

    fee_rate: Decimal = Decimal("0.00015")
    tax_rate: Decimal = Decimal("0.0018")
    slippage_rate: Decimal = Decimal("0.0005")
    sell_tax_by_year: Mapping[int, Decimal] | None = None

    def resolve_tax_rate(self, year: int) -> Decimal:
        """매도 연도별 세율 매핑이 있으면 조회하고, 없으면 기본 tax_rate를 반환한다."""
        if self.sell_tax_by_year is None:
            return self.tax_rate
        return self.sell_tax_by_year.get(year, self.tax_rate)


def calculate_slippage_price(
    market_price: Decimal,
    side_is_buy: bool,
    slippage_rate: Decimal,
) -> Decimal:
    """슬리피지 적용 체결가 (03_EXECUTION_SIMULATOR §8).

    매수: market_price x (1 + slippage_rate)
    매도: market_price x (1 - slippage_rate)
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
    매도: tax = gross_value x tax_rate
    """
    if not is_sell:
        return Decimal("0")
    return gross_value * tax_rate
