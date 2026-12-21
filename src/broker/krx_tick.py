"""KRX 2023-01-25 이후 유가·코스닥 통합 호가단위(Tick Size) 보정기.

주의:
- 과거 백테스트 재현용 `src/backtest/kr_guard.py`의 구(2023년 이전) 틱 테이블과
  구분해 실전/모의 주문(KIS 지정가)에는 이 모듈을 정본으로 사용한다.
- ETF/ETN(`is_etf=True`)은 2,000원 미만 1원, 2,000원 이상 5원 단일 호가를 적용한다.
"""

from __future__ import annotations

from src.broker.base import OrderSide

# (상한 미만 가격, 호가단위) — KRX 2023-01-25 통합 개정안
_UNIFIED_TICK_TABLE: tuple[tuple[int, int], ...] = (
    (2_000, 1),
    (5_000, 5),
    (20_000, 10),
    (50_000, 50),
    (200_000, 100),
    (500_000, 500),
)
_TOP_TICK = 1_000
_ETF_THRESHOLD = 2_000
_ETF_TICK = 5


def krx_tick_size(price: int, *, is_etf: bool = False) -> int:
    """가격대별 KRX 호가단위(원)를 반환한다."""
    if price <= 0:
        raise ValueError(f"price는 양수여야 합니다: {price}")
    if is_etf:
        return 1 if price < _ETF_THRESHOLD else _ETF_TICK
    for upper, tick in _UNIFIED_TICK_TABLE:
        if price < upper:
            return tick
    return _TOP_TICK


def round_krx_tick(price: int, side: OrderSide, *, is_etf: bool = False) -> int:
    """주문 방향에 따라 보수적(매수 내림 / 매도 올림)으로 KRX 호가단위에 맞춘다."""
    if price <= 0:
        raise ValueError(f"price는 양수여야 합니다: {price}")
    tick = krx_tick_size(price, is_etf=is_etf)
    remainder = price % tick
    if remainder == 0:
        return price
    if side == OrderSide.BUY:
        return max(1, price - remainder)
    return price + (tick - remainder)
