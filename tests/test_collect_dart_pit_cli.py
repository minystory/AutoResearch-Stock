"""scripts/collect_dart_pit.py CLI 인자·플랜·드라이런·종료 코드 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

import scripts.collect_dart_pit as cli_module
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


def _corp_code_zip(stock_code: str, corp_code: str) -> bytes:
    """`CORPCODE.xml` 한 건을 담은 zip 바이트를 만든다."""
    xml = (
        "<result><list>"
        f"<corp_code>{corp_code}</corp_code>"
        "<corp_name>테스트기업</corp_name>"
        f"<stock_code>{stock_code}</stock_code>"
        "<modify_date>20230102</modify_date>"
        "</list></result>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("CORPCODE.xml", xml)
    return buffer.getvalue()


class _SuccessOpenDart:
    """경로별 OpenDART 성공 응답을 돌려주고 호출 경로를 기록한다."""

    def __init__(
        self,
        *,
        stock_code: str = "005930",
        corp_code: str = "00126380",
        include_corp_code: bool = True,
    ) -> None:
        self.stock_code = stock_code
        self.corp_code = corp_code
        self.include_corp_code = include_corp_code
        self.calls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if path.endswith("corpCode.xml"):
            if not self.include_corp_code:
                return httpx.Response(500, json={"status": "500"})
            return httpx.Response(
                200,
                content=_corp_code_zip(self.stock_code, self.corp_code),
            )
        if path.endswith("list.json"):
            return httpx.Response(
                200,
                json={
                    "status": "000",
                    "page_no": 1,
                    "total_page": 1,
                    "list": [
                        {
                            "corp_code": self.corp_code,
                            "stock_code": self.stock_code,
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


def _client_factory(
    handler: Callable[[httpx.Request], httpx.Response],
) -> Callable[[str], OpenDartClient]:
    """MockTransport를 쓰는 OpenDartClient 팩토리를 만든다."""

    def factory(api_key: str) -> OpenDartClient:
        return OpenDartClient(
            api_key,
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
            backoff_base=0.0,
            max_retries=0,
        )

    return factory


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


async def test_cli_stage_all_non_dry_run_writes_all_tables(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/all.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])

    handler = _SuccessOpenDart()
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
        ],
        client_factory=_client_factory(handler),
    )

    assert code == EXIT_OK
    summary = json.loads(capsys.readouterr().out)
    assert summary["requested"] == 2
    assert summary["success"] == 2
    assert summary["errors"] == 0
    assert summary["records"] == 2
    assert sum(path.endswith("corpCode.xml") for path in handler.calls) == 0
    assert sum(path.endswith("list.json") for path in handler.calls) == 1
    assert sum(path.endswith("fnlttSinglAcntAll.json") for path in handler.calls) == 1
    async with store.session_factory() as session:
        for table in (
            store.tables.filing,
            store.tables.pit_metric,
            store.tables.filing_event,
            store.tables.collection_state,
            store.tables.census_state,
        ):
            count = await session.scalar(select(func.count()).select_from(table))
            assert count == 1
        quota = await session.scalar(select(store.tables.api_call_log.c.request_count))
    assert quota == 2
    await engine.dispose()


async def test_cli_sync_corp_codes_runs_when_missing_and_skips_when_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/sync.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await engine.dispose()

    handler = _SuccessOpenDart()
    monkeypatch.setenv("DART_API_KEY", "test-key")
    args = [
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
    ]

    first = await run_collect_cli(args, client_factory=_client_factory(handler))
    assert first == EXIT_OK
    assert sum(path.endswith("corpCode.xml") for path in handler.calls) == 1

    second = await run_collect_cli(args, client_factory=_client_factory(handler))
    assert second == EXIT_OK
    assert sum(path.endswith("corpCode.xml") for path in handler.calls) == 1

    third = await run_collect_cli(
        [*args, "--refresh"],
        client_factory=_client_factory(handler),
    )
    assert third == EXIT_OK
    assert sum(path.endswith("corpCode.xml") for path in handler.calls) == 2


async def test_cli_sync_failure_does_not_write_no_corp_code_and_resume_succeeds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/sync-fail.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()

    monkeypatch.setenv("DART_API_KEY", "test-key")
    args = [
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
    ]

    failing = _SuccessOpenDart(include_corp_code=False)
    first = await run_collect_cli(args, client_factory=_client_factory(failing))
    assert first == EXIT_PARTIAL_ERROR
    first_summary = json.loads(capsys.readouterr().out)
    assert first_summary["requested"] == 0
    assert first_summary["errors"] == 1
    assert sum(path.endswith("corpCode.xml") for path in failing.calls) == 1
    async with store.session_factory() as session:
        states = await session.scalar(
            select(func.count()).select_from(store.tables.collection_state)
        )
    assert states == 0

    success = _SuccessOpenDart()
    second = await run_collect_cli(args, client_factory=_client_factory(success))
    assert second == EXIT_OK
    collection_states = await store.get_collection_states(["005930"])
    assert collection_states == {("005930", 2022, "11011", "CFS"): "success"}
    async with store.session_factory() as session:
        filings = await session.scalar(select(func.count()).select_from(store.tables.filing))
    assert filings == 1
    await engine.dispose()


async def test_cli_stage_census_writes_events_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/census.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])

    handler = _SuccessOpenDart()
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
            "census",
            "--db-url",
            db_url,
        ],
        client_factory=_client_factory(handler),
    )

    assert code == EXIT_OK
    summary = json.loads(capsys.readouterr().out)
    assert summary["requested"] == 1
    assert summary["records"] == 1
    async with store.session_factory() as session:
        events = await session.scalar(select(func.count()).select_from(store.tables.filing_event))
        filings = await session.scalar(select(func.count()).select_from(store.tables.filing))
        states = await session.scalar(
            select(func.count()).select_from(store.tables.collection_state)
        )
        quota = await session.scalar(select(store.tables.api_call_log.c.request_count))
    assert events == 1
    assert filings == 0
    assert states == 0
    assert quota == 1
    await engine.dispose()


async def test_cli_db_url_env_fallback_and_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/env.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await engine.dispose()

    missing_db = f"sqlite+aiosqlite:///{tmp_path}/missing/db.sqlite"
    monkeypatch.delenv("DART_API_KEY", raising=False)
    monkeypatch.setenv("DART_DB_URL", db_url)
    monkeypatch.setenv("DB_URL", missing_db)
    first = await run_collect_cli(["--codes-file", str(codes_json), "--plan"])
    assert first == EXIT_OK

    monkeypatch.delenv("DART_DB_URL")
    monkeypatch.setenv("DB_URL", db_url)
    second = await run_collect_cli(["--codes-file", str(codes_json), "--plan"])
    assert second == EXIT_OK


async def test_cli_plan_respects_existing_states_refresh_flags_and_stock_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930", "000660", "035420"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/plan-states.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes(
        [
            CorpCodeInput("00126380", "005930", "삼성전자", None),
            CorpCodeInput("00126381", "000660", "SK하이닉스", None),
            CorpCodeInput("00126382", "035420", "NAVER", None),
        ]
    )
    await store.upsert_census_state("00126380", "success")
    await store.upsert_census_state("00126381", "no_data")
    for year in (2022, 2023):
        for fs_div in ("CFS", "OFS"):
            await store.upsert_collection_state(
                stock_code="005930",
                corp_code="00126380",
                bsns_year=year,
                reprt_code="11011",
                fs_div=fs_div,
                status="success",
            )
            await store.upsert_collection_state(
                stock_code="000660",
                corp_code="00126381",
                bsns_year=year,
                reprt_code="11011",
                fs_div=fs_div,
                status="no_data",
            )
    await engine.dispose()

    monkeypatch.delenv("DART_API_KEY", raising=False)
    base_args = [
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

    async def plan(*extra: str) -> dict[str, object]:
        capsys.readouterr()
        code = await run_collect_cli([*base_args, *extra])
        assert code == EXIT_OK
        return json.loads(capsys.readouterr().out)

    base = await plan()
    assert base["census_requests_est"] == 1
    assert base["financial_requests_est"] == 2
    assert base["total_requests_est"] == 3

    refreshed = await plan("--refresh")
    assert refreshed["census_requests_est"] == 2
    assert refreshed["financial_requests_est"] == 4
    assert refreshed["total_requests_est"] == 6

    no_data = await plan("--refresh-no-data")
    assert no_data["census_requests_est"] == 2
    assert no_data["financial_requests_est"] == 4
    assert no_data["total_requests_est"] == 6

    limited = await plan("--refresh-no-data", "--limit", "1")
    assert limited["census_requests_est"] == 1
    assert limited["financial_requests_est"] == 2
    assert limited["total_requests_est"] == 3


async def test_cli_skips_financial_when_census_quota_exhausted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/quota-skip.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])

    handler = _SuccessOpenDart()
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
            "--max-requests-per-day",
            "0",
        ],
        client_factory=_client_factory(handler),
    )

    assert code == EXIT_QUOTA_EXCEEDED
    summary = json.loads(capsys.readouterr().out)
    assert summary["requested"] == 1
    assert handler.calls == []
    async with store.session_factory() as session:
        states = await session.scalar(
            select(func.count()).select_from(store.tables.collection_state)
        )
    assert states == 0
    await engine.dispose()


async def test_cli_initial_state_error_returns_exit_4_without_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/missing/db.sqlite"
    handler = _SuccessOpenDart()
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
            "financial",
            "--db-url",
            db_url,
        ],
        client_factory=_client_factory(handler),
    )

    assert code == EXIT_CONFIG_ERROR
    assert handler.calls == []


async def test_cli_mid_collection_error_emits_summary_and_returns_exit_2(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/mid-error.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await engine.dispose()

    async def boom(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("boom")

    handler = _SuccessOpenDart()
    monkeypatch.setattr(cli_module, "run_census", boom)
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
            "census",
            "--db-url",
            db_url,
        ],
        client_factory=_client_factory(handler),
    )

    assert code == EXIT_PARTIAL_ERROR
    summary = json.loads(capsys.readouterr().out)
    assert summary["errors"] == 1
    assert handler.calls == []


async def test_collect_cli_returns_config_error_for_malformed_db_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    monkeypatch.setenv("DART_API_KEY", "test-key")

    code = await run_collect_cli(["--codes-file", str(codes_json), "--db-url", "not a url"])

    assert code == EXIT_CONFIG_ERROR
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
    assert "test-key" not in captured.out
    assert "test-key" not in captured.err


def test_cli_default_start_year_is_2015() -> None:
    args = cli_module._build_parser().parse_args(  # noqa: SLF001 — 기본값 검증
        ["--codes-file", "dummy.json"]
    )

    assert args.start_year == 2015
    assert args.end_year == 2023
    assert args.requests_per_second == 1.0
    assert args.jitter_max == 0.3
    assert args.rate_limit_cooldown == 1800


async def test_cli_rejects_active_cooldown_before_http(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/cooldown.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    until = datetime.now(UTC) + timedelta(minutes=30)
    await store.set_cooldown_until(until)
    await engine.dispose()

    monkeypatch.setenv("DART_API_KEY", "test-key")
    code = await run_collect_cli(
        ["--codes-file", str(codes_json), "--stage", "census", "--db-url", db_url],
        client_factory=lambda _key: (_ for _ in ()).throw(AssertionError("HTTP called")),
    )

    assert code == EXIT_QUOTA_EXCEEDED
    summary = json.loads(capsys.readouterr().out)
    assert "cooldown_until" in summary


async def test_cli_429_persists_cooldown_and_returns_exit_3(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/rate_limited.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await engine.dispose()

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "60"}, json={"status": "999"})

    monkeypatch.setenv("DART_API_KEY", "test-key")
    code = await run_collect_cli(
        ["--codes-file", str(codes_json), "--stage", "census", "--db-url", db_url],
        client_factory=lambda key: OpenDartClient(
            key,
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
            backoff_base=0.0,
        ),
    )

    assert code == EXIT_QUOTA_EXCEEDED
    summary = json.loads(capsys.readouterr().out)
    assert "cooldown_until" in summary

    engine2 = make_dart_engine(db_url)
    store2 = DartStore(engine2, schema=None)
    cooldown = await store2.get_cooldown_until()
    await engine2.dispose()
    assert cooldown is not None
    assert cooldown > datetime.now(UTC)


@pytest.mark.parametrize(("max_requests", "expected_calls"), [(0, 0), (1, 1), (3, 3)])
async def test_cli_dry_run_enforces_max_requests_in_memory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    max_requests: int,
    expected_calls: int,
) -> None:
    """`--dry-run`도 일일 쿼터를 DB 대신 메모리 카운터로 강제해야 한다.

    `max_requests=3`은 census 2호출(2기업) + financial 1호출 = 총 3호출로
    소진되어야 한다. 단계별 카운터였다면 financial이 추가 3호출을 만들어
    총 5호출이 된다 — 공유 예산 검증.
    """
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930", "000020"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/dry_cap.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes(
        [
            CorpCodeInput("00126380", "005930", "삼성전자", None),
            CorpCodeInput("00123456", "000020", "동원F&B", None),
        ]
    )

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
        return httpx.Response(200, json={"status": "000", "list": []})

    monkeypatch.setenv("DART_API_KEY", "test-key")
    code = await run_collect_cli(
        [
            "--codes-file",
            str(codes_json),
            "--stage",
            "all",
            "--db-url",
            db_url,
            "--dry-run",
            "--max-requests-per-day",
            str(max_requests),
        ],
        client_factory=lambda key: OpenDartClient(
            key,
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
            backoff_base=0.0,
        ),
    )

    assert code == EXIT_QUOTA_EXCEEDED
    assert http_calls == expected_calls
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
