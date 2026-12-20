"""OpenDART 호출 거버넌스 공용 가드 단위 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

import scripts.collect_h004_step0 as h004
import scripts.collect_h005_step0 as h005
from scripts.collect_h004_step0 import _parse_args as h004_parse_args
from scripts.collect_h005_step0 import _parse_args as h005_parse_args
from src.collector.dart_quota import (
    DEFAULT_DART_CALL_LEDGER,
    DEFAULT_OPEN_DART_DAILY_CAP,
    DailyCallLedger,
    is_opendart_url,
    opendart_guard,
)
from src.dart.collector import DartQuotaApiError
from src.dart.rate_limit import DartRateLimitError


def test_is_opendart_url() -> None:
    assert is_opendart_url("https://opendart.fss.or.kr/api/fnlttMultiAcnt.json") is True
    assert is_opendart_url("https://openapi.koreainvestment.com:9443/uapi/test") is False


def test_daily_call_ledger_resets_by_day_and_persists(tmp_path: Path) -> None:
    path = tmp_path / "dart_ledger.json"
    path.write_text(json.dumps({"date": "2026-12-19", "calls": 17999}), encoding="utf-8")
    ledger = DailyCallLedger(path, daily_cap=18000, day="2026-12-20", seed_calls=450)
    assert ledger.calls == 450
    assert ledger.reserve() == 451
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["date"] == "2026-12-20"
    assert saved["calls"] == 451
    reloaded = DailyCallLedger(path, daily_cap=18000, day="2026-12-20")
    assert reloaded.calls == 451


def test_daily_call_ledger_raises_at_cap(tmp_path: Path) -> None:
    path = tmp_path / "dart_ledger.json"
    ledger = DailyCallLedger(path, daily_cap=3, day="2026-12-20", seed_calls=2)
    assert ledger.reserve() == 3
    with pytest.raises(DartQuotaApiError, match="safety cap"):
        ledger.reserve()
    assert ledger.calls == 3


def test_opendart_guard_counts_only_opendart_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "dart_ledger.json"
    ledger = DailyCallLedger(path, daily_cap=2, day="2026-12-20")

    async def fake_get(
        self: httpx.AsyncClient, url: str, *args: object, **kwargs: object
    ) -> httpx.Response:
        del self, args, kwargs
        return httpx.Response(200, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    with opendart_guard(ledger):

        async def exercise() -> None:
            client = httpx.AsyncClient()
            await client.get("https://openapi.koreainvestment.com/uapi/test")
            assert ledger.calls == 0
            await client.get("https://opendart.fss.or.kr/api/a.json")
            await client.get("https://opendart.fss.or.kr/api/b.json")
            assert ledger.calls == 2
            with pytest.raises(DartQuotaApiError, match="safety cap"):
                await client.get("https://opendart.fss.or.kr/api/c.json")

        asyncio.run(exercise())


def test_collectors_default_to_daily_cap_18000() -> None:
    h005_args = h005_parse_args([])
    assert h005_args.dart_daily_cap == DEFAULT_OPEN_DART_DAILY_CAP == 18_000
    assert h005_args.dart_call_ledger == DEFAULT_DART_CALL_LEDGER
    assert h005_args.dart_prior_calls == 0
    h004_args = h004_parse_args([])
    assert h004_args.dart_daily_cap == DEFAULT_OPEN_DART_DAILY_CAP
    assert h004_args.dart_call_ledger == DEFAULT_DART_CALL_LEDGER
    assert h004_args.dart_prior_calls == 0
    assert h004._DEFAULT_DART_PACE_S == 0.5  # noqa: SLF001


def test_h004_request_429_raises_without_retry() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        nonlocal calls
        calls += 1
        return httpx.Response(429, json={"status": "429", "message": "rate limited"})

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(DartRateLimitError):
                await h004._request_opendart_json(  # noqa: SLF001
                    client, "fnlttMultiAcnt.json", {}
                )

    asyncio.run(run())
    assert calls == 1


def test_h005_main_enforces_daily_cap_via_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_get(
        self: httpx.AsyncClient, url: str, *args: object, **kwargs: object
    ) -> httpx.Response:
        del self, args, kwargs
        return httpx.Response(200, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    def fake_execute(args: object, start: object, end: object) -> dict[str, object]:
        del args, start, end

        async def run() -> None:
            async with httpx.AsyncClient() as client:
                await client.get("https://opendart.fss.or.kr/api/a.json")
                await client.get("https://opendart.fss.or.kr/api/b.json")

        asyncio.run(run())
        return {"ok": True}

    monkeypatch.setattr(h005, "_execute_stages", fake_execute)
    ledger_path = tmp_path / "dart_ledger.json"
    with pytest.raises(SystemExit) as exc_info:
        h005.main(
            [
                "--stage",
                "qmj",
                "--dart-daily-cap",
                "1",
                "--dart-call-ledger",
                str(ledger_path),
            ]
        )
    assert exc_info.value.code == 3
    saved = json.loads(ledger_path.read_text(encoding="utf-8"))
    assert saved["calls"] == 1
