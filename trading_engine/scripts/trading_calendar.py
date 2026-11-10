"""단일 거래일 캘린더 — KRX 거래일 판정의 유일한 진실 공급원 (RT-09).

position_tracker / scheduler / aftermarket_snapshot이 이 모듈을 공유한다.
라이브러리 오기재 보정은 TEMP_HOLIDAYS에만 추가한다. 호출자별 연도 범위는
BASE와 동일하게 유지한다 (position_tracker·scheduler: 2026-2029,
aftermarket_snapshot: 2026-2030).
"""

from __future__ import annotations

from datetime import date, timedelta

import holidays as py_holidays

WEEKDAY_COUNT = 5

# 호출자별 연도 범위 (BASE와 동일). stop은 exclusive.
POSITION_YEARS: tuple[int, int] = (2026, 2030)
SNAPSHOT_YEARS: tuple[int, int] = (2026, 2031)

# 라이브러리가 휴일로 오기재한 날짜의 수동 보정. 2026-09-28은 대체공휴일로
# 오기재되었으나 당일 정상 개장 확인 (09-28 로그 신규 종가로 입증).
TEMP_HOLIDAYS: set[date] = {date(2026, 9, 28)}

# 임시 휴장일 (라이브러리에 없는 휴장). 비어 있음이 정상 상태.
EXTRA_HOLIDAYS: set[date] = set()

_HOLIDAY_CACHE: dict[tuple[int, int], py_holidays.HolidayBase] = {}


def _korean_holidays(years: tuple[int, int]) -> py_holidays.HolidayBase:
    """연도 범위별 공휴일표 (범위당 1회 생성 후 캐시)."""
    table = _HOLIDAY_CACHE.get(years)
    if table is None:
        table = py_holidays.KR(years=range(years[0], years[1]))
        _HOLIDAY_CACHE[years] = table
    return table


def is_trading_day(day: date, years: tuple[int, int] = SNAPSHOT_YEARS) -> bool:
    """거래일이면 참. EXTRA_HOLIDAYS(추가 휴장)가 TEMP_HOLIDAYS(정상 개장 보정)보다 우선한다."""
    # EXTRA(추가 휴장) > TEMP(정상 개장 보정) 순으로 우선.
    if day in EXTRA_HOLIDAYS:
        return False
    if day in TEMP_HOLIDAYS:
        return True
    return day.weekday() < WEEKDAY_COUNT and day.isoformat() not in _korean_holidays(years)


def next_trading_day_str(date_str: str, years: tuple[int, int] = SNAPSHOT_YEARS) -> str:
    """주어진 날짜(YYYY-MM-DD) 다음 거래일."""
    day = date.fromisoformat(date_str)
    for _ in range(30):
        day += timedelta(days=1)
        if is_trading_day(day, years):
            return day.isoformat()
    raise RuntimeError(f"no next trading day from {date_str}")
