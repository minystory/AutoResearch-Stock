"""CostModel — 거래 비용 계산 (KRX 연도별 거래세·슬리피지 지원).

03_EXECUTION_SIMULATOR.md §9~§12 및 ADR-040 근거.

모든 비용은 설정으로 변경 가능해야 한다 (하드코딩 금지).
"""

from __future__ import annotations

from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

_KRX_TICK_PRE_2023: tuple[tuple[int, int], ...] = (
    (1000, 1),
    (5000, 5),
    (10000, 10),
    (50000, 50),
    (100000, 100),
    (500000, 500),
)
_KRX_TICK_2023_PLUS: tuple[tuple[int, int], ...] = (
    (2000, 1),
    (5000, 5),
    (20000, 10),
    (50000, 50),
    (200000, 100),
    (500000, 500),
)
_KRX_2023_TICK_REFORM_YEAR = 2023
_KRX_ETF_LOW_PRICE = 2000
_KRX_ETF_TICK_HIGH = 5
_KRX_MAX_STOCK_TICK = 1000
_KRX_LIMIT_RATIO = Decimal("0.30")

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
    round_to_krx_tick: bool = False
    etf_symbols: AbstractSet[str] = frozenset()

    def resolve_tax_rate(self, year: int, *, symbol: str | None = None) -> Decimal:
        """매도 연도별 세율 및 ETF 면세(0%)를 조회한다."""
        if symbol is not None and symbol in self.etf_symbols:
            return Decimal("0")
        if self.sell_tax_by_year is None:
            return self.tax_rate
        return self.sell_tax_by_year.get(year, self.tax_rate)


def krx_tick_size(price: int, *, year: int = 2023, is_etf: bool = False) -> int:
    """KRX 연도별(2023+ 개편 반영) 호가단위(원)를 반환한다."""
    if price <= 0:
        return 1
    if is_etf:
        if year >= _KRX_2023_TICK_REFORM_YEAR and price < _KRX_ETF_LOW_PRICE:
            return 1
        return _KRX_ETF_TICK_HIGH
    table = _KRX_TICK_2023_PLUS if year >= _KRX_2023_TICK_REFORM_YEAR else _KRX_TICK_PRE_2023
    for ceiling, tick in table:
        if price < ceiling:
            return tick
    return _KRX_MAX_STOCK_TICK


def round_price_to_krx_tick(
    price: Decimal,
    *,
    side_is_buy: bool,
    year: int = 2023,
    is_etf: bool = False,
) -> Decimal:
    """체결가를 보수적 방향(매수 올림, 매도 내림)의 KRX 유효 호가단위로 맞춘다."""
    tick = krx_tick_size(max(1, int(price)), year=year, is_etf=is_etf)
    tick_dec = Decimal(tick)
    rounding = ROUND_CEILING if side_is_buy else ROUND_FLOOR
    units = (price / tick_dec).to_integral_value(rounding=rounding)
    rounded = units * tick_dec
    return rounded if rounded > Decimal("0") else tick_dec


def krx_lower_limit_price(
    prev_close: Decimal,
    *,
    year: int = 2023,
    is_etf: bool = False,
) -> Decimal:
    """KRX 기준가(전일 종가) 대비 실제 일일 하한가(-30% 호가단위 절사)를 산출한다."""
    if prev_close <= Decimal("0"):
        return Decimal("0")
    base_tick = Decimal(krx_tick_size(max(1, int(prev_close)), year=year, is_etf=is_etf))
    width_units = (prev_close * _KRX_LIMIT_RATIO / base_tick).to_integral_value(
        rounding=ROUND_FLOOR
    )
    raw_lower = prev_close - width_units * base_tick
    if raw_lower <= Decimal("0"):
        return Decimal(krx_tick_size(1, year=year, is_etf=is_etf))
    return round_price_to_krx_tick(raw_lower, side_is_buy=True, year=year, is_etf=is_etf)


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


# KRX 연구 백테스트 표준 비용 상수 (ADR-040 / oos-policy v2.0 정합)
KRX_RESEARCH_FEE_RATE: Decimal = Decimal("0.00015")
KRX_RESEARCH_SLIPPAGE_RATE: Decimal = Decimal("0.002")


def build_research_cost_model(
    cost_mult: Decimal = Decimal("1"),
    *,
    round_to_krx_tick: bool = False,
    etf_symbols: AbstractSet[str] = frozenset(),
) -> CostModel:
    """KRX 연도별 거래세·연구 표준 슬리피지(0.20%)를 적용한 CostModel을 반환한다."""
    if cost_mult <= 0:
        raise ValueError(f"cost_mult는 양수여야 합니다: {cost_mult}")
    tax_map = {year: rate * cost_mult for year, rate in KRX_SELL_TAX_BY_YEAR.items()}
    return CostModel(
        fee_rate=KRX_RESEARCH_FEE_RATE * cost_mult,
        slippage_rate=KRX_RESEARCH_SLIPPAGE_RATE * cost_mult,
        sell_tax_by_year=tax_map,
        round_to_krx_tick=round_to_krx_tick,
        etf_symbols=frozenset(etf_symbols),
    )
