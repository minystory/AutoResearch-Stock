"""notify.py 텔레그램 알림 단위 테스트. 실제 네트워크 호출 없음 (urlopen 목)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import TracebackType
from typing import Any
from urllib.error import URLError
from urllib.request import Request

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import notify
from notify import MAX_MESSAGE_LENGTH
from notify import notify as send

DUMMY_TOKEN = "x" * 8
DUMMY_CHAT = "y" * 8
DUMMY_ENV = {"TELEGRAM_BOT_TOKEN": DUMMY_TOKEN, "TELEGRAM_CHAT_ID": DUMMY_CHAT}


class FakeResponse:
    def __init__(self, status: int = 200) -> None:
        self.status = status

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        return None


def _boom(*_args: object, **_kwargs: object) -> FakeResponse:
    raise AssertionError("urlopen must not be called")


def _fake_ok(
    monkeypatch: pytest.MonkeyPatch,
    seen: list[Request],
    captured: dict[str, Any],
    status: int = 200,
) -> None:
    def fake(request: Request, timeout: float = 10) -> FakeResponse:
        seen.append(request)
        captured["timeout"] = timeout
        return FakeResponse(status)

    monkeypatch.setattr(notify, "urlopen", fake)


def test_notify_returns_false_without_call_when_token_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(notify, "urlopen", _boom)

    assert send("hello", env={}) is False


def test_notify_returns_false_without_call_when_token_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(notify, "urlopen", _boom)

    assert send("hello", env={"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": DUMMY_CHAT}) is False


def test_notify_returns_false_without_call_when_chat_id_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(notify, "urlopen", _boom)

    assert send("hello", env={"TELEGRAM_BOT_TOKEN": DUMMY_TOKEN}) is False


def test_notify_posts_to_telegram_on_success(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Request] = []
    captured: dict[str, Any] = {}
    _fake_ok(monkeypatch, seen, captured)

    assert send("paper scheduler failed exit=1 2026-11-10", env=DUMMY_ENV) is True

    assert len(seen) == 1
    assert seen[0].full_url == f"https://api.telegram.org/bot{DUMMY_TOKEN}/sendMessage"
    raw = seen[0].data
    assert isinstance(raw, bytes)
    payload = json.loads(raw.decode("utf-8"))
    assert payload == {"chat_id": DUMMY_CHAT, "text": "paper scheduler failed exit=1 2026-11-10"}
    assert captured["timeout"] == 10


def test_notify_truncates_long_message(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Request] = []
    captured: dict[str, Any] = {}
    _fake_ok(monkeypatch, seen, captured)

    assert send("a" * 5000, env=DUMMY_ENV) is True

    raw = seen[0].data
    assert isinstance(raw, bytes)
    payload = json.loads(raw.decode("utf-8"))
    assert len(payload["text"]) == MAX_MESSAGE_LENGTH
    assert MAX_MESSAGE_LENGTH == 4000


def test_notify_returns_false_on_non_2xx(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[Request] = []
    captured: dict[str, Any] = {}
    _fake_ok(monkeypatch, seen, captured, status=500)

    assert send("hello", env=DUMMY_ENV) is False

    err = capsys.readouterr().err
    assert "500" in err
    assert DUMMY_TOKEN not in err
    assert DUMMY_CHAT not in err


def test_notify_returns_false_on_network_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fake_fail(*_args: object, **_kwargs: object) -> FakeResponse:
        raise URLError("connection refused")

    monkeypatch.setattr(notify, "urlopen", fake_fail)

    assert send("hello", env=DUMMY_ENV) is False

    err = capsys.readouterr().err
    assert "URLError" in err
    assert DUMMY_TOKEN not in err
    assert DUMMY_CHAT not in err


def test_notify_reads_default_environ(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Request] = []
    captured: dict[str, Any] = {}
    _fake_ok(monkeypatch, seen, captured)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", DUMMY_TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", DUMMY_CHAT)

    assert send("hello") is True

    assert len(seen) == 1
