"""scripts/collect_dart_pit.py CLI 인자·플랜·드라이런·종료 코드 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from scripts.collect_dart_pit import (
    EXIT_CONFIG_ERROR,
    EXIT_OK,
    EXIT_PARTIAL_ERROR,
    EXIT_QUOTA_EXCEEDED,
    load_codes_input,
    run_collect_cli,
)
from src.dart.collector import OpenDartClient
from src.dart.store import CorpCodeInput, DartStore, make_dart_engine


def test_load_codes_input_from_file_and_cache_dir(tmp_path: Path) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930", "000660", "005930"]', encoding="utf-8")
    assert load_codes_input(codes_json, None) == ["000660", "005930"]

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "005930.pkl").write_bytes(b"")
    (cache_dir / "035420.pkl").write_bytes(b"")
    assert load_codes_input(None, cache_dir) == ["005930", "035420"]


async def test_cli_returns_exit_4_when_api_key_or_db_url_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    monkeypatch.delenv("DART_API_KEY", raising=False)
    monkeypatch.delenv("DART_DB_URL", raising=False)
    monkeypatch.delenv("DB_URL", raising=False)
    code = await run_collect_cli(["--codes-file", str(codes_json), "--stage", "financial"])
    assert code == EXIT_CONFIG_ERROR


async def test_cli_returns_exit_4_on_empty_codes_or_invalid_year_range(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path}/invalid.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await engine.dispose()
    monkeypatch.delenv("DART_API_KEY", raising=False)

    empty_codes = tmp_path / "empty.json"
    empty_codes.write_text("[]", encoding="utf-8")
    empty_exit = await run_collect_cli(
        ["--codes-file", str(empty_codes), "--db-url", db_url, "--plan"]
    )
    assert empty_exit == EXIT_CONFIG_ERROR

    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    range_exit = await run_collect_cli(
        [
            "--codes-file",
            str(codes_json),
            "--start-year",
            "2023",
            "--end-year",
            "2022",
            "--db-url",
            db_url,
            "--plan",
        ]
    )
    assert range_exit == EXIT_CONFIG_ERROR


async def test_cli_plan_outputs_estimate_without_http_or_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930", "000660"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/plan.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await engine.dispose()

    monkeypatch.delenv("DART_API_KEY", raising=False)
    code = await run_collect_cli(
        [
            "--codes-file",
            str(codes_json),
            "--start-year",
            "2022",
            "--end-year",
            "2023",
            "--report-codes",
            "11011",
            "--stage",
            "all",
            "--db-url",
            db_url,
            "--plan",
        ]
    )
    assert code == EXIT_OK
    summary = json.loads(capsys.readouterr().out)
    assert summary["code_count"] == 2
    assert summary["census_requests_est"] == 2
    assert summary["financial_requests_est"] == 4
    assert summary["total_requests_est"] == 6


async def test_cli_dry_run_makes_http_calls_without_writing_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/dry.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])

    http_calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        if "list.json" in str(req.url):
            return httpx.Response(
                200,
                json={
                    "status": "000",
                    "page_no": 1,
                    "total_page": 1,
                    "list": [
                        {
                            "corp_code": "00126380",
                            "stock_code": "005930",
                            "report_nm": "사업보고서 (2022.12)",
                            "rcept_no": "20230315000001",
                            "rcept_dt": "20230315",
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "status": "000",
                "list": [
                    {
                        "rcept_no": "20230315000001",
                        "fs_div": "CFS",
                        "account_nm": "영업이익",
                        "thstrm_amount": "100",
                    },
                    {
                        "rcept_no": "20230315000001",
                        "fs_div": "CFS",
                        "account_nm": "부채비율",
                        "thstrm_amount": "50",
                    },
                ],
            },
        )

    monkeypatch.setenv("DART_API_KEY", "test-key")
    code = await run_collect_cli(
        [
            "--codes-file",
            str(codes_json),
            "--start-year",
            "2022",
            "--end-year",
            "2022",
            "--stage",
            "all",
            "--db-url",
            db_url,
            "--dry-run",
        ],
        client_factory=lambda key: OpenDartClient(
            key,
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
            backoff_base=0.0,
        ),
    )
    assert code == EXIT_OK
    assert http_calls == 2
    async with store.session_factory() as session:
        for table in (
            store.tables.filing,
            store.tables.pit_metric,
            store.tables.filing_event,
            store.tables.collection_state,
            store.tables.census_state,
            store.tables.api_call_log,
        ):
            count = await session.scalar(select(func.count()).select_from(table))
            assert count == 0
    await engine.dispose()


async def test_cli_returns_exit_3_on_quota_exceeded_and_exit_2_on_partial_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    monkeypatch.setenv("DART_API_KEY", "test-key")

    db_q = f"sqlite+aiosqlite:///{tmp_path}/quota.db"
    eng_q = make_dart_engine(db_q)
    st_q = DartStore(eng_q, schema=None)
    await st_q.create_tables_for_test()
    await st_q.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await eng_q.dispose()

    http_calls = 0

    def counting_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(200, json={"status": "013", "list": []})

    exit_q = await run_collect_cli(
        [
            "--codes-file",
            str(codes_json),
            "--start-year",
            "2022",
            "--end-year",
            "2022",
            "--stage",
            "financial",
            "--db-url",
            db_q,
            "--max-requests-per-day",
            "0",
        ],
        client_factory=lambda key: OpenDartClient(
            key,
            client=httpx.AsyncClient(transport=httpx.MockTransport(counting_handler)),
            backoff_base=0.0,
        ),
    )
    assert exit_q == EXIT_QUOTA_EXCEEDED
    assert http_calls == 0

    db_e = f"sqlite+aiosqlite:///{tmp_path}/err.db"
    eng_e = make_dart_engine(db_e)
    st_e = DartStore(eng_e, schema=None)
    await st_e.create_tables_for_test()
    await st_e.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await eng_e.dispose()

    def bad_rcept_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "000",
                "list": [
                    {
                        "rcept_no": "SHORT",
                        "fs_div": "CFS",
                        "account_nm": "영업이익",
                        "thstrm_amount": "100",
                    }
                ],
            },
        )

    capsys.readouterr()
    exit_e = await run_collect_cli(
        [
            "--codes-file",
            str(codes_json),
            "--start-year",
            "2022",
            "--end-year",
            "2022",
            "--stage",
            "financial",
            "--db-url",
            db_e,
        ],
        client_factory=lambda key: OpenDartClient(
            key,
            client=httpx.AsyncClient(transport=httpx.MockTransport(bad_rcept_handler)),
            backoff_base=0.0,
        ),
    )
    assert exit_e == EXIT_PARTIAL_ERROR
    err_summary = json.loads(capsys.readouterr().out)
    assert err_summary["errors"] == 1
