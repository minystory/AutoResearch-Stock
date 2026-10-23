"""Scheduler 게이트·봉 확정 가드 테스트.

S-003 전략 조건은 건드리지 않는다. 실행 시각 게이트와 데이터 확정 확인만 검증한다.
"""

from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import scheduler

TODAY = date(2026, 10, 23)
SYMBOLS = ("005930", "000660")
KST = ZoneInfo("Asia/Seoul")


def _at(day: str, hour: int, minute: int, second: int) -> datetime:
    year, month, date_ = (int(part) for part in day.split("-"))
    return datetime(year, month, date_, hour, minute, second, tzinfo=KST)


def _frame(day: str) -> pd.DataFrame:
    return pd.DataFrame(
        {"시가": [1], "고가": [1], "저가": [1], "종가": [1], "거래량": [1]},
        index=pd.to_datetime([day]),
    )


def test_verify_bars_ok_when_all_symbols_have_today_bar() -> None:
    ok, reason = scheduler.verify_bars(TODAY, SYMBOLS, lambda _sym, _ymd: _frame("2026-10-23"))
    assert ok is True
    assert reason == "ok"


def test_verify_bars_rejects_stale_bar() -> None:
    frames = {"005930": _frame("2026-10-23"), "000660": _frame("2026-10-22")}

    ok, reason = scheduler.verify_bars(TODAY, SYMBOLS, lambda sym, _ymd: frames[sym])

    assert ok is False
    assert "000660" in reason


def test_verify_bars_rejects_empty_frame() -> None:
    frames = {"005930": _frame("2026-10-23"), "000660": pd.DataFrame()}

    ok, reason = scheduler.verify_bars(TODAY, SYMBOLS, lambda sym, _ymd: frames[sym])

    assert ok is False
    assert "000660" in reason


def test_verify_bars_reports_fetch_error() -> None:
    def boom(_sym: str, _ymd: str) -> pd.DataFrame:
        raise RuntimeError("EGW00201")

    ok, reason = scheduler.verify_bars(TODAY, SYMBOLS, boom)

    assert ok is False
    assert "EGW00201" in reason


def test_should_run_gate_is_after_close_and_before_after_hours() -> None:
    assert scheduler.should_run(_at("2026-10-23", 15, 39, 0)) is False
    assert scheduler.should_run(_at("2026-10-23", 15, 44, 59)) is False
    assert scheduler.should_run(_at("2026-10-23", 15, 45, 0)) is True
    assert scheduler.should_run(_at("2026-10-23", 15, 59, 59)) is True
    assert scheduler.should_run(_at("2026-10-23", 16, 0, 0)) is False
    assert scheduler.should_run(_at("2026-10-23", 16, 55, 0)) is False


def test_should_run_false_on_weekend_and_holiday() -> None:
    assert scheduler.should_run(_at("2026-10-24", 15, 45, 0)) is False
    assert scheduler.should_run(_at("2026-10-09", 15, 45, 0)) is False


def test_main_aborts_before_running_script_when_bars_not_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scheduler, "LOG_DIR", tmp_path)
    monkeypatch.setattr(scheduler, "REPORT_DIR", tmp_path)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: True)
    monkeypatch.setattr(scheduler, "verify_bars", lambda *_a, **_k: (False, "stale bar: 000660"))
    called: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs: object) -> object:
        called.append(cmd)
        raise AssertionError("script must not run")

    monkeypatch.setattr(scheduler.subprocess, "run", fake_run)

    scheduler.main()

    assert called == []
    logs = [p for p in tmp_path.glob("paper_*.log") if "latest" not in p.name]
    assert len(logs) == 1
    text = logs[0].read_text(encoding="utf-8")
    assert "[ABORT]" in text
    assert "stale bar: 000660" in text
