"""KRX 거래일 캘린더 단일 진실 공급원(SSOT, RT-09).

`trading_engine/scripts/trading_calendar.py`, `src/executor/v2_strategy_adapter.py`,
`src/executor/live_runner.py`, `scripts/refresh_ohlcv_cache.py` 등이 동일한 보정 규칙
(`EXTRA_HOLIDAYS` > `TEMP_HOLIDAYS` > 대한민국 공휴일)과 연도별 동적 캐시를 공유한다.
"""

from __future__ import annotations

from collections.abc import Set as AbstractSet
from datetime import date, timedelta

import holidays as py_holidays

WEEKDAY_COUNT = 5

# 기존 호출부 호환 상수(연도 캐시는 조회 시점 year 기준으로 동적 생성한다).
POSITION_YEARS: tuple[int, int] = (2026, 2030)
SNAPSHOT_YEARS: tuple[int, int] = (2026, 2031)

# 라이브러리가 휴일로 오기재한 날짜의 수동 정상 개장 보정.
# 2026-09-28은 대체공휴일로 오기재되었으나 당일 정상 개장 확인(09-28 신규 종가 입증).
TEMP_HOLIDAYS: set[date] = {date(2026, 9, 28)}

# 라이브러리에 없는 임시·연말 휴장일(2026년 KRX 연말 휴장일 포함).
# 12-31 전역 규칙은 기존 연도별 검증 테스트와 충돌할 수 있으므로 연도별로 명시한다.
EXTRA_HOLIDAYS: set[date] = {date(2026, 12, 31)}

_YEAR_HOLIDAY_CACHE: dict[int, py_holidays.HolidayBase] = {}


def _korean_holidays_for_year(year: int) -> py_holidays.HolidayBase:
    """연도별 대한민국 공휴일표(연도당 1회 생성 후 캐시)."""
    table = _YEAR_HOLIDAY_CACHE.get(year)
    if table is None:
        table = py_holidays.country_holidays("KR", years={year})
        _YEAR_HOLIDAY_CACHE[year] = table
    return table


def is_krx_trading_day(
    day: date,
    years: tuple[int, int] | None = None,
    *,
    extra_holidays: AbstractSet[date] | None = None,
    temp_holidays: AbstractSet[date] | None = None,
) -> bool:
    """거래일 여부를 반환한다. EXTRA_HOLIDAYS가 TEMP_HOLIDAYS보다 우선한다.

    `years` 인자는 기존 호출부 시그니처 호환용이며, 실제 공휴일 조회는 `day.year`를
    기준으로 동적 캐싱한다(연도 범위 하드코딩 제거).
    """
    _ = years
    extra = EXTRA_HOLIDAYS if extra_holidays is None else extra_holidays
    temp = TEMP_HOLIDAYS if temp_holidays is None else temp_holidays
    if day in extra:
        return False
    if day in temp:
        return True
    return day.weekday() < WEEKDAY_COUNT and day not in _korean_holidays_for_year(day.year)


def next_trading_day(
    day: date,
    years: tuple[int, int] | None = None,
    *,
    max_lookahead_days: int = 30,
    extra_holidays: AbstractSet[date] | None = None,
    temp_holidays: AbstractSet[date] | None = None,
) -> date:
    """주어진 날짜 다음 KRX 거래일을 반환한다."""
    if max_lookahead_days < 1:
        raise ValueError("max_lookahead_days must be >= 1")
    cur = day
    for _ in range(max_lookahead_days):
        cur += timedelta(days=1)
        if is_krx_trading_day(
            cur,
            years,
            extra_holidays=extra_holidays,
            temp_holidays=temp_holidays,
        ):
            return cur
    raise RuntimeError(f"no next trading day from {day.isoformat()}")


def next_trading_day_str(
    date_str: str,
    years: tuple[int, int] | None = None,
    *,
    max_lookahead_days: int = 30,
    extra_holidays: AbstractSet[date] | None = None,
    temp_holidays: AbstractSet[date] | None = None,
) -> str:
    """주어진 날짜(YYYY-MM-DD) 다음 KRX 거래일 문자열을 반환한다."""
    return next_trading_day(
        date.fromisoformat(date_str),
        years,
        max_lookahead_days=max_lookahead_days,
        extra_holidays=extra_holidays,
        temp_holidays=temp_holidays,
    ).isoformat()


def add_krx_trading_days(
    start: date,
    trading_days: int,
    *,
    extra_holidays: AbstractSet[date] | None = None,
    temp_holidays: AbstractSet[date] | None = None,
) -> date:
    """주말 및 KRX 공휴일(보정 포함)을 제외한 `trading_days` 거래일 뒤 날짜."""
    cur = start
    remaining = max(0, trading_days)
    while remaining > 0:
        cur += timedelta(days=1)
        if is_krx_trading_day(
            cur,
            extra_holidays=extra_holidays,
            temp_holidays=temp_holidays,
        ):
            remaining -= 1
    return cur
