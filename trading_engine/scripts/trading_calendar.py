"""단일 거래일 캘린더 — KRX 거래일 판정의 유일한 진실 공급원 (RT-09).

position_tracker / scheduler / aftermarket_snapshot이 이 모듈을 공유한다.
라이브러리 오기재 보정은 TEMP_HOLIDAYS에만 추가한다.
"""

from __future__ import annotations

from datetime import date, timedelta

import holidays as py_holidays

WEEKDAY_COUNT = 5

# 라이브러리가 휴일로 오기재한 날짜의 수동 보정. 2026-09-28은 대체공휴일로
# 오기재되었으나 당일 정상 개장 확인 (09-28 로그 신규 종가로 입증).
TEMP_HOLIDAYS: set[date] = {date(2026, 9, 28)}

_KOREAN_HOLIDAYS = py_holidays.KR(years=range(2026, 2031))


def is_trading_day(day: date) -> bool:
    """거래일이면 참. TEMP_HOLIDAYS는 정상 개장일로 취급한다."""
    if day in TEMP_HOLIDAYS:
        return True
    return day.weekday() < WEEKDAY_COUNT and day.isoformat() not in _KOREAN_HOLIDAYS


def next_trading_day_str(date_str: str) -> str:
    """주어진 날짜(YYYY-MM-DD) 다음 거래일."""
    day = date.fromisoformat(date_str)
    for _ in range(30):
        day += timedelta(days=1)
        if is_trading_day(day):
            return day.isoformat()
    raise RuntimeError(f"no next trading day from {date_str}")
