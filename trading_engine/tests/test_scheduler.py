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


def _completed(returncode: int, stdout: str = "", stderr: str = "") -> object:
    return scheduler.subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr
    )


def _prepare_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scheduler, "LOG_DIR", tmp_path)
    monkeypatch.setattr(scheduler, "REPORT_DIR", tmp_path)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: True)
    monkeypatch.setattr(scheduler, "sleep", lambda _seconds: None)
    monkeypatch.setattr(scheduler, "retry_allowed", lambda *_a, **_k: True)


def _log_text(tmp_path: Path) -> str:
    logs = [p for p in tmp_path.glob("paper_*.log") if "latest" not in p.name]
    assert len(logs) == 1
    return logs[0].read_text(encoding="utf-8")


def testretry_allowed_respects_gate_close_and_attempt_limit() -> None:
    ok_at = _at("2026-10-23", 15, 45, 0)
    too_late = _at("2026-10-23", 15, 59, 30)

    assert scheduler.retry_allowed(ok_at, 1) is True
    assert scheduler.retry_allowed(too_late, 1) is False
    assert scheduler.retry_allowed(ok_at, scheduler.MAX_ATTEMPTS) is False


def test_script_failure_retries_then_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "verify_bars", lambda *_a, **_k: (True, "ok"))
    codes = [1, 0]
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs: object) -> object:
        calls.append(cmd)
        return _completed(codes[len(calls) - 1])

    monkeypatch.setattr(scheduler.subprocess, "run", fake_run)

    scheduler.main()

    assert len(calls) == 2
    text = _log_text(tmp_path)
    assert "[RETRY] exit 1" in text
    assert text.rstrip().endswith("Exit code: 0")


def test_script_failure_stops_after_max_attempts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "verify_bars", lambda *_a, **_k: (True, "ok"))
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs: object) -> object:
        calls.append(cmd)
        return _completed(1)

    monkeypatch.setattr(scheduler.subprocess, "run", fake_run)

    scheduler.main()

    assert len(calls) == scheduler.MAX_ATTEMPTS


def test_script_failure_outside_gate_is_not_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "retry_allowed", lambda *_a, **_k: False)
    monkeypatch.setattr(scheduler, "verify_bars", lambda *_a, **_k: (True, "ok"))
    calls: list[list[str]] = []
    monkeypatch.setattr(
        scheduler.subprocess, "run", lambda cmd, **_kw: calls.append(cmd) or _completed(1)
    )

    scheduler.main()

    assert len(calls) == 1
    assert "[RETRY]" not in _log_text(tmp_path)


def test_stale_bar_is_not_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "verify_bars", lambda *_a, **_k: (False, "stale bar: 000660"))
    calls: list[list[str]] = []
    monkeypatch.setattr(
        scheduler.subprocess, "run", lambda cmd, **_kw: calls.append(cmd) or _completed(0)
    )

    scheduler.main()

    assert calls == []
    text = _log_text(tmp_path)
    assert text.count("[ATTEMPT") == 1
    assert "[ABORT]" in text


def test_preflight_error_retries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _prepare_main(tmp_path, monkeypatch)
    results = [(False, "preflight error 005930: DNS"), (True, "ok")]
    monkeypatch.setattr(scheduler, "verify_bars", lambda *_a, **_k: results.pop(0))
    calls: list[list[str]] = []
    monkeypatch.setattr(
        scheduler.subprocess, "run", lambda cmd, **_kw: calls.append(cmd) or _completed(0)
    )

    scheduler.main()

    assert len(calls) == 1
    assert "[RETRY] 수집 실패" in _log_text(tmp_path)


def test_strip_noise_removes_login_lines_only() -> None:
    text = (
        "KRX 로그인 실패: KRX_ID 또는 KRX_PW 환경 변수가 설정되지 않았습니다.\n"
        "  로그인 ID: someone\n"
        "KRX 로그인 시도...\n"
        "  로그인 시간: 2026-10-30 15:45:00\n"
        "  만료 시간: 2026-10-30 17:45:00\n"
        "  Benchmark close: 451,820\n"
        "Exit code: 0\n"
    )

    assert scheduler.strip_noise(text) == "  Benchmark close: 451,820\nExit code: 0\n"


def test_main_filters_pykrx_login_noise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "verify_bars", lambda *_a, **_k: (True, "ok"))
    noisy = (
        "KRX 로그인 실패: KRX_ID 또는 KRX_PW 환경 변수가 설정되지 않았습니다.\n"
        "  로그인 ID: someone\n"
        "  S-003 Paper Trading (Execute)\n"
    )
    monkeypatch.setattr(scheduler.subprocess, "run", lambda *_a, **_k: _completed(0, noisy))

    scheduler.main()

    text = _log_text(tmp_path)
    assert "로그인 ID" not in text
    assert "KRX 로그인 실패" not in text
    assert "S-003 Paper Trading (Execute)" in text


def test_main_returns_2_and_writes_no_log_when_gate_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scheduler, "LOG_DIR", tmp_path)
    monkeypatch.setattr(scheduler, "REPORT_DIR", tmp_path)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: False)

    assert scheduler.main() == 2
    assert list(tmp_path.glob("paper_*.log")) == []


def test_main_returns_0_on_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: True)
    monkeypatch.setattr(scheduler, "verify_bars", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(scheduler.subprocess, "run", lambda *_a, **_k: _completed(0))

    assert scheduler.main() == 0


def test_main_returns_1_when_script_fails_after_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: True)
    monkeypatch.setattr(scheduler, "retry_allowed", lambda *_a, **_k: False)
    monkeypatch.setattr(scheduler, "verify_bars", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(scheduler.subprocess, "run", lambda *_a, **_k: _completed(1))

    assert scheduler.main() == 1


def test_main_returns_2_on_stale_bar_abort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: True)
    monkeypatch.setattr(scheduler, "verify_bars", lambda *_a, **_k: (False, "stale bar: 000660"))
    monkeypatch.setattr(scheduler.subprocess, "run", lambda *_a, **_k: _completed(0))

    assert scheduler.main() == 2


def test_main_returns_1_on_preflight_error_exhausted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: True)
    monkeypatch.setattr(scheduler, "retry_allowed", lambda *_a, **_k: False)
    monkeypatch.setattr(
        scheduler, "verify_bars", lambda *_a, **_k: (False, "preflight error 005930: DNS")
    )
    monkeypatch.setattr(scheduler.subprocess, "run", lambda *_a, **_k: _completed(0))

    assert scheduler.main() == 1


def test_main_returns_1_and_records_traceback_on_unexpected_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: True)

    def boom(*_a: object, **_k: object) -> int:
        raise scheduler.subprocess.TimeoutExpired(cmd=["paper_trade", "--execute"], timeout=120)

    monkeypatch.setattr(scheduler, "_run_with_retry", boom)

    assert scheduler.main() == 1
    text = _log_text(tmp_path)
    assert "[ERROR]" in text
    assert "TimeoutExpired" in text


def _notify_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def fake_notify(message: str, **_kwargs: object) -> bool:
        calls.append(message)
        return True

    monkeypatch.setattr(scheduler, "notify", fake_notify)
    return calls


def _notify_env_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, object]]:
    calls: list[tuple[str, object]] = []

    def fake_notify(message: str, **kwargs: object) -> bool:
        calls.append((message, kwargs.get("env")))
        return True

    monkeypatch.setattr(scheduler, "notify", fake_notify)
    return calls


def test_main_notifies_and_returns_1_on_script_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: True)
    monkeypatch.setattr(scheduler, "retry_allowed", lambda *_a, **_k: False)
    monkeypatch.setattr(scheduler, "verify_bars", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(scheduler.subprocess, "run", lambda *_a, **_k: _completed(1))
    calls = _notify_calls(monkeypatch)

    assert scheduler.main() == 1

    assert len(calls) == 1
    assert "paper scheduler failed exit=1" in calls[0]
    assert "Traceback" not in calls[0]


def test_main_notifies_on_stale_bar_abort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: True)
    monkeypatch.setattr(scheduler, "verify_bars", lambda *_a, **_k: (False, "stale bar: 000660"))
    monkeypatch.setattr(
        scheduler.subprocess, "run", lambda *_a, **_k: _completed(0)
    )
    calls = _notify_calls(monkeypatch)

    assert scheduler.main() == 2

    assert len(calls) == 1
    assert "scheduler aborted:" in calls[0]
    assert "000660" in calls[0]


def test_main_notifies_on_expired_pendings_with_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: True)
    monkeypatch.setattr(scheduler, "verify_bars", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(
        scheduler.subprocess,
        "run",
        lambda *_a, **_k: _completed(0, stdout="  [EXPIRED] 005930 (open=70,000)\n"),
    )
    calls = _notify_calls(monkeypatch)

    assert scheduler.main() == 0

    assert len(calls) == 1
    assert "expired" in calls[0].lower()


def test_main_silent_on_gate_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scheduler, "LOG_DIR", tmp_path)
    monkeypatch.setattr(scheduler, "REPORT_DIR", tmp_path)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: False)

    def boom(message: str, **_kwargs: object) -> bool:
        raise AssertionError(f"notify must not fire on gate-closed skip: {message}")

    monkeypatch.setattr(scheduler, "notify", boom)

    assert scheduler.main() == 2
    assert list(tmp_path.glob("paper_*.log")) == []


def test_main_silent_on_clean_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: True)
    monkeypatch.setattr(scheduler, "verify_bars", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(scheduler.subprocess, "run", lambda *_a, **_k: _completed(0, "ok\n"))
    calls = _notify_calls(monkeypatch)

    assert scheduler.main() == 0

    assert calls == []


def test_main_notifies_failure_on_preflight_exhausted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: True)
    monkeypatch.setattr(scheduler, "retry_allowed", lambda *_a, **_k: False)
    monkeypatch.setattr(
        scheduler, "verify_bars", lambda *_a, **_k: (False, "preflight error 005930: DNS")
    )
    monkeypatch.setattr(scheduler.subprocess, "run", lambda *_a, **_k: _completed(0))
    calls = _notify_calls(monkeypatch)

    assert scheduler.main() == 1

    assert len(calls) == 1
    assert "paper scheduler failed exit=1" in calls[0]


def test_main_notifies_on_unexpected_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: True)

    def boom(*_a: object, **_k: object) -> int:
        raise scheduler.subprocess.TimeoutExpired(cmd=["paper_trade", "--execute"], timeout=120)

    monkeypatch.setattr(scheduler, "_run_with_retry", boom)
    calls = _notify_calls(monkeypatch)

    assert scheduler.main() == 1

    assert len(calls) == 1
    assert "paper scheduler unexpected error" in calls[0]
    assert "exit=1" in calls[0]
    assert "Traceback" not in calls[0]
    assert "TimeoutExpired" not in calls[0]


def test_main_passes_loaded_env_to_notify(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_main(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler, "should_run", lambda *_a, **_k: True)
    monkeypatch.setattr(scheduler, "retry_allowed", lambda *_a, **_k: False)
    monkeypatch.setattr(scheduler, "verify_bars", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(scheduler.subprocess, "run", lambda *_a, **_k: _completed(1))
    calls = _notify_env_calls(monkeypatch)

    assert scheduler.main() == 1

    assert len(calls) == 1
    assert isinstance(calls[0][1], dict)
