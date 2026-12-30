"""RT-09 — 단일 거래일 캘린더 테스트. trading_calendar가 유일한 진실 공급원."""

from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import holidays as py_holidays
import scheduler
from aftermarket_snapshot import is_trading_day as snapshot_is_trading_day
from position_tracker import next_trading_day as position_next_trading_day
from trading_calendar import (
    EXTRA_HOLIDAYS,
    POSITION_YEARS,
    SNAPSHOT_YEARS,
    TEMP_HOLIDAYS,
    is_trading_day,
    next_trading_day_str,
)

KST = ZoneInfo("Asia/Seoul")


def test_temp_holidays_keeps_verified_sep28_correction() -> None:
    assert date(2026, 9, 28) in TEMP_HOLIDAYS


def test_sep28_is_trading_day() -> None:
    assert is_trading_day(date(2026, 9, 28)) is True


def test_next_trading_day_includes_sep28() -> None:
    # 09-25(금) → 09-28(월) 정상 개장. 건너뛰지 않는다.
    assert next_trading_day_str("2026-09-25") == "2026-09-28"
    # 09-27(일) → 09-28(월).
    assert next_trading_day_str("2026-09-27") == "2026-09-28"


def test_temp_holidays_overrides_library_holiday_as_trading() -> None:
    # 라이브러리가 휴일로 아는 날짜(한글날)를 TEMP_HOLIDAYS에 추가하면 거래일로 보정.
    assert is_trading_day(date(2026, 10, 9)) is False
    TEMP_HOLIDAYS.add(date(2026, 10, 9))
    try:
        assert is_trading_day(date(2026, 10, 9)) is True
    finally:
        TEMP_HOLIDAYS.discard(date(2026, 10, 9))
    assert is_trading_day(date(2026, 10, 9)) is False


def test_extra_holidays_skip_and_win_over_temp() -> None:
    EXTRA_HOLIDAYS.add(date(2026, 9, 28))
    try:
        assert is_trading_day(date(2026, 9, 28)) is False
        assert next_trading_day_str("2026-09-25") == "2026-09-29"
    finally:
        EXTRA_HOLIDAYS.discard(date(2026, 9, 28))
    assert is_trading_day(date(2026, 9, 28)) is True


def test_2030_holiday_range_matches_base_per_caller() -> None:
    # 2030-10-03(목, 개천절)은 설치 라이브러리의 진짜 2030 KR 휴일.
    # 설치 라이브러리는 조회 시 연도를 확장하므로 BASE range(2026, 2030)도
    # 2030 휴일을 인식한다. 양 경로 모두 BASE 테이블과 바이트 동일해야 한다.
    base_position = py_holidays.KR(years=range(2026, 2030))
    base_snapshot = py_holidays.country_holidays("KR", years=range(2026, 2031))
    sample = [
        date(2026, 9, 25),
        date(2026, 9, 28),
        date(2026, 10, 9),
        date(2029, 12, 31),
        date(2030, 1, 1),
        date(2030, 10, 2),
        date(2030, 10, 3),
        date(2030, 12, 25),
    ]
    for day in sample:
        assert is_trading_day(day, POSITION_YEARS) == _base_is_trading(day, base_position, set())
        assert is_trading_day(day, SNAPSHOT_YEARS) == _base_is_trading(
            day, base_snapshot, {date(2026, 9, 28)}
        )
    assert position_next_trading_day("2030-10-02") == "2030-10-04"
    assert snapshot_is_trading_day(date(2030, 10, 3)) is False
    assert scheduler.should_run(datetime(2030, 10, 3, 15, 45, tzinfo=KST)) is False


def _base_is_trading(day: date, table: py_holidays.HolidayBase, excluded: set[date]) -> bool:
    """BASE 3파일의 기존 판정식을 독립 테이블로 재현한다."""
    if day in excluded:
        return True
    return day.weekday() < 5 and day.isoformat() not in table


def test_trading_calendar_imports_without_pythonpath() -> None:
    """cron·호스트 단독 실행(PYTHONPATH 미설정)에서도 trading_calendar import가 동작한다."""
    import os  # noqa: PLC0415
    import subprocess  # noqa: PLC0415

    scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import datetime, sys; "
                f"sys.path.insert(0, {scripts_dir!r}); "
                "import trading_calendar as tc; "
                "assert tc.is_trading_day(datetime.date(2026, 9, 28)) is True"
            ),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_2026_year_end_closing_day_is_not_trading_day() -> None:
    """2026-12-31(목) KRX 연말 휴장일은 거래일이 아니다."""
    assert date(2026, 12, 31) in EXTRA_HOLIDAYS
    assert is_trading_day(date(2026, 12, 31)) is False
    assert next_trading_day_str("2026-12-30") == "2027-01-04"


def test_krx_calendar_supports_late_bound_holiday_overrides() -> None:
    """전역 set 변이 없이 extra/temp 휴장일 및 lookahead 인자를 지연 주입할 수 있다."""
    from trading_engine.krx_calendar import (  # noqa: PLC0415
        add_krx_trading_days,
        is_krx_trading_day,
        next_trading_day,
        next_trading_day_str,
    )

    sep28 = date(2026, 9, 28)
    oct09 = date(2026, 10, 9)
    assert sep28 not in EXTRA_HOLIDAYS
    assert is_krx_trading_day(sep28, extra_holidays={sep28}) is False
    assert is_krx_trading_day(oct09, temp_holidays={oct09}) is True
    assert is_krx_trading_day(oct09, extra_holidays={oct09}, temp_holidays={oct09}) is False
    assert next_trading_day(date(2026, 9, 25), extra_holidays={sep28}) == date(2026, 9, 29)
    assert next_trading_day_str("2026-09-25", extra_holidays={sep28}) == "2026-09-29"
    assert add_krx_trading_days(date(2026, 9, 25), 1, extra_holidays={sep28}) == date(2026, 9, 29)
    assert is_krx_trading_day(sep28) is True
    assert sep28 not in EXTRA_HOLIDAYS

    import pytest  # noqa: PLC0415

    with pytest.raises(RuntimeError, match="no next trading day"):
        next_trading_day(date(2026, 9, 25), max_lookahead_days=2)
    with pytest.raises(ValueError, match="max_lookahead_days must be >= 1"):
        next_trading_day(date(2026, 9, 25), max_lookahead_days=0)
    with pytest.raises(ValueError, match="max_lookahead_days must be >= 1"):
        next_trading_day(date(2026, 9, 25), max_lookahead_days=-1)
