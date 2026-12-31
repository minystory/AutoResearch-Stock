"""KRX 2023-01-25 이후 유가·코스닥 통합 호가단위(Tick Size) 보정기.

주의:
- 호가단위 테이블의 정본(SSOT)은 `trading_engine.execution.cost_model`이며,
  이 모듈은 실전/모의 주문(`KIS` 지정가)용으로 `2023+` 통합 호가를 위임한다.
- `trading_engine/src` 경로가 없는 레거시 격리 실행 환경에서는 동일한 2023+
  통합 호가표 폴백을 사용한다 (ETF/ETN은 2,000원 미만 1원, 이상 5원).
- 과거 백테스트 재현용 `src/backtest/kr_guard.py`의 구(2023년 이전) 틱 테이블과
  구분해 실전/모의 주문에는 이 모듈을 사용한다.
- 주문가 보정 방향은 보수적(매수 내림 / 매도 올림)이며, 체결가 보정용
  `cost_model.round_price_to_krx_tick`(매수 올림 / 매도 내림)과 방향이 반대이므로
  혼용하지 않는다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from src.broker.base import OrderSide

logger = logging.getLogger("autoresearchstock.broker.krx_tick")

__all__ = ["krx_tick_size", "round_krx_tick"]

_cost_model_krx_tick_size: Callable[..., int] | None = None
try:
    from trading_engine.execution.cost_model import (
        krx_tick_size as _cost_model_krx_tick_size,
    )
except ModuleNotFoundError:  # trading_engine 경로 없는 레거시 격리 환경에서는 폴백 호가표 사용
    logger.warning(
        "trading_engine.execution.cost_model 없음: 레거시 폴백 호가표 사용 (SSOT 위임 불가)"
    )
    _cost_model_krx_tick_size = None

# 실전 주문은 KRX 2023-01-25 통합 개편 호가를 정본으로 고정한다.
_KRX_UNIFIED_TICK_YEAR = 2023

# 폴백 전용 2023+ 통합 호가표 (cost_model._KRX_TICK_2023_PLUS와 동일, SSOT 우선 사용)
_FALLBACK_TICKS_2023: tuple[tuple[int, int], ...] = (
    (2_000, 1),
    (5_000, 5),
    (20_000, 10),
    (50_000, 50),
    (200_000, 100),
    (500_000, 500),
)
_FALLBACK_TOP_TICK = 1_000
_FALLBACK_ETF_THRESHOLD = 2_000
_FALLBACK_ETF_TICK = 5


def _fallback_krx_tick_size(price: int, *, is_etf: bool = False) -> int:
    """`trading_engine` 경로가 없을 때만 쓰는 2023+ 통합 호가표 폴백."""
    if is_etf:
        return 1 if price < _FALLBACK_ETF_THRESHOLD else _FALLBACK_ETF_TICK
    for upper, tick in _FALLBACK_TICKS_2023:
        if price < upper:
            return tick
    return _FALLBACK_TOP_TICK


def krx_tick_size(price: int, *, is_etf: bool = False) -> int:
    """가격대별 KRX 호가단위(원)를 반환한다.

    호가단위표 자체는 `cost_model`이 정본이며, 이 모듈은 2023+ 통합 호가만 위임한다.
    비양수 가격은 실전 주문 오입력을 막기 위해 예외를 발생시킨다.
    """
    if price <= 0:
        raise ValueError(f"price는 양수여야 합니다: {price}")
    if _cost_model_krx_tick_size is not None:
        tick: int = _cost_model_krx_tick_size(
            price, year=_KRX_UNIFIED_TICK_YEAR, is_etf=is_etf
        )
        return tick
    return _fallback_krx_tick_size(price, is_etf=is_etf)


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
