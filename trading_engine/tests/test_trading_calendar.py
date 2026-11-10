"""RT-09 — 단일 거래일 캘린더 테스트. trading_calendar가 유일한 진실 공급원."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from trading_calendar import TEMP_HOLIDAYS, is_trading_day, next_trading_day_str


def test_temp_holidays_keeps_verified_sep28_correction() -> None:
    assert date(2026, 9, 28) in TEMP_HOLIDAYS


def test_sep28_is_trading_day() -> None:
    assert is_trading_day(date(2026, 9, 28)) is True


def test_next_trading_day_includes_sep28() -> None:
    # 09-25(금) → 09-28(월) 정상 개장. 건너뛰지 않는다.
    assert next_trading_day_str("2026-09-25") == "2026-09-28"
    # 09-27(일) → 09-28(월).
    assert next_trading_day_str("2026-09-27") == "2026-09-28"


def test_temp_holidays_addition_corrects_unregistered_holiday() -> None:
    # 라이브러리가 휴일로 아는 날짜(한글날)를 TEMP_HOLIDAYS에 추가하면 거래일로 보정.
    assert is_trading_day(date(2026, 10, 9)) is False
    TEMP_HOLIDAYS.add(date(2026, 10, 9))
    try:
        assert is_trading_day(date(2026, 10, 9)) is True
    finally:
        TEMP_HOLIDAYS.discard(date(2026, 10, 9))
    assert is_trading_day(date(2026, 10, 9)) is False
