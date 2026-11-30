"""OpenDART HTTP 클라이언트 및 fnlttSinglAcntAll financial 수집기 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

import hashlib
import io
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from src.collector.dart_pit import CAPITAL_IMPAIRED_DEBT_RATIO
from src.dart.collector import (
    DartApiError,
    DartQuotaApiError,
    OpenDartClient,
    canonical_json_sha256,
    extract_fnltt_payload,
    parse_corp_code_records,
    run_financial_collection,
    sanitize_url,
    sync_corp_codes,
    validate_rcept_no,
)
from src.dart.rate_limit import DartRateLimitError
from src.dart.store import (
    CorpCodeInput,
    DartStore,
    FilingEventInput,
    QuotaExceededError,
    make_dart_engine,
)

_OPENDART_URL = "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json"

_CORP_CODE_XML = (
    "<result>"
    "<list><corp_code>00126380</corp_code><corp_name>삼성전자</corp_name>"
    "<stock_code>005930</stock_code><modify_date>20230102</modify_date></list>"
    "<list><corp_code>00999999</corp_code><corp_name>비상장사</corp_name>"
    "<stock_code> </stock_code><modify_date>2023-01-02</modify_date></list>"
    "</result>"
)


def _corp_code_zip(xml: str = _CORP_CODE_XML) -> bytes:
    """`CORPCODE.xml`을 담은 zip 바이트를 만든다."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("CORPCODE.xml", xml)
    return buffer.getvalue()


def test_sanitize_url_strips_crtfc_key() -> None:
    raw = (
        "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json"
        "?crtfc_key=SECRET123&corp_code=00126380"
    )
    cleaned = sanitize_url(raw)
    assert "SECRET123" not in cleaned
    assert "crtfc_key" not in cleaned
    assert "corp_code=00126380" in cleaned


def test_validate_rcept_no_accepts_14_digits_and_rejects_bad_inputs() -> None:
    assert validate_rcept_no("20230315000123") == ("20230315000123", date(2023, 3, 15))
    for bad in ("", None, "20230315", "2023031500012A", "20230230000001"):
        with pytest.raises(ValueError):
            validate_rcept_no(bad)


def test_extract_fnltt_payload_preserves_capital_impairment_and_liabilities_equity() -> None:
    rows = [
        {
            "rcept_no": "20230315000123",
            "fs_div": "CFS",
            "account_nm": "영업이익",
            "thstrm_amount": "(500)",
        },
        {
            "rcept_no": "20230315000123",
            "fs_div": "CFS",
            "account_nm": "부채총계",
            "thstrm_amount": "10,000",
        },
        {
            "rcept_no": "20230315000123",
            "fs_div": "CFS",
            "account_nm": "자본총계",
            "thstrm_amount": "-2,000",
        },
    ]
    extracted = extract_fnltt_payload(
        rows,
        stock_code="005930",
        corp_code="00126380",
        bsns_year=2022,
        reprt_code="11011",
        fs_div="CFS",
        raw_sha256="a" * 64,
        source_url="https://x",
    )
    assert extracted is not None
    filing_in, metric_in = extracted
    assert filing_in.rcept_dt == date(2023, 3, 15)
    assert metric_in.operating_income == -500
    assert metric_in.liabilities == 10000
    assert metric_in.equity == -2000
    assert metric_in.debt_ratio == CAPITAL_IMPAIRED_DEBT_RATIO


def test_extract_fnltt_payload_accepts_rows_without_fs_div() -> None:
    rows = [
        {"rcept_no": "20230315000123", "account_nm": "영업이익", "thstrm_amount": "500"},
        {"rcept_no": "20230315000123", "account_nm": "부채총계", "thstrm_amount": "1,000"},
        {"rcept_no": "20230315000123", "account_nm": "자본총계", "thstrm_amount": "2,000"},
    ]
    extracted = extract_fnltt_payload(
        rows,
        stock_code="005930",
        corp_code="00126380",
        bsns_year=2022,
        reprt_code="11011",
        fs_div="CFS",
        raw_sha256="a" * 64,
        source_url="https://x",
    )
    assert extracted is not None
    _, metric_in = extracted
    assert metric_in.liabilities == 1000
    assert metric_in.equity == 2000
    assert metric_in.debt_ratio == 50.0


async def test_client_retries_5xx_and_429_but_aborts_immediately_on_status_020() -> None:
    attempts = 0

    def retry_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(503, json={"status": "999"})
        return httpx.Response(200, json={"status": "000", "list": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(retry_handler)) as raw_client:
        client = OpenDartClient("SECRET", client=raw_client, backoff_base=0.0)
        payload, _sha, source_url = await client.fetch_fnltt_all("00126380", 2022, "11011", "CFS")
        assert attempts == 3
        assert payload["status"] == "000"
        assert "SECRET" not in source_url

    quota_attempts = 0

    def quota_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal quota_attempts
        quota_attempts += 1
        return httpx.Response(200, json={"status": "020", "message": "요청 제한 초과"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(quota_handler)) as raw_client:
        client = OpenDartClient("SECRET", client=raw_client, backoff_base=0.0)
        with pytest.raises(DartQuotaApiError):
            await client.fetch_fnltt_all("00126380", 2022, "11011", "CFS")
        assert quota_attempts == 1


async def test_collect_financial_falls_back_cfs_to_ofs_and_handles_no_data(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/fin_fb.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes(
        [
            CorpCodeInput("00126380", "005930", "삼성전자", None),
            CorpCodeInput("00164779", "000660", "SK하이닉스", None),
        ]
    )

    async def fetch_fnltt(
        corp_code: str, _year: int, _reprt: str, fs_div: str
    ) -> tuple[dict[str, Any], str, str]:
        if corp_code == "00126380" and fs_div == "OFS":
            return (
                {
                    "status": "000",
                    "list": [
                        {
                            "rcept_no": "20230315000010",
                            "fs_div": "OFS",
                            "account_nm": "영업이익",
                            "thstrm_amount": "500",
                        },
                        {
                            "rcept_no": "20230315000010",
                            "fs_div": "OFS",
                            "account_nm": "부채비율",
                            "thstrm_amount": "80",
                        },
                    ],
                },
                "a" * 64,
                "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json",
            )
        return (
            {"status": "013", "list": []},
            "b" * 64,
            "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json",
        )

    try:
        stats = await run_financial_collection(
            store,
            stock_codes=["005930", "000660", "999999"],
            corp_code_map={"005930": "00126380", "000660": "00164779"},
            years=[2022],
            report_codes=["11011"],
            fetch_fnltt=fetch_fnltt,
            jitter_range=(0.0, 0.0),
        )
        assert stats.success == 1
        assert stats.no_data == 1
        assert stats.no_corp_code == 1
        assert stats.records == 1
        states = await store.get_collection_states(["005930", "000660", "999999"])
        assert states[("005930", 2022, "11011", "CFS")] == "no_data"
        assert states[("005930", 2022, "11011", "OFS")] == "success"
        assert states[("000660", 2022, "11011", "OFS")] == "no_data"
        assert states[("999999", 2022, "11011", "ALL")] == "no_corp_code"
    finally:
        await engine.dispose()


async def test_collect_financial_rejects_missing_or_malformed_rcept_no(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/fin_bad_rcept.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])

    async def fetch_bad(
        _corp: str, _yr: int, _rp: str, _fs: str
    ) -> tuple[dict[str, Any], str, str]:
        return (
            {
                "status": "000",
                "list": [
                    {
                        "rcept_no": "BAD",
                        "fs_div": "CFS",
                        "account_nm": "영업이익",
                        "thstrm_amount": "100",
                    }
                ],
            },
            "a" * 64,
            "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json",
        )

    try:
        stats = await run_financial_collection(
            store,
            stock_codes=["005930"],
            corp_code_map={"005930": "00126380"},
            years=[2022],
            report_codes=["11011"],
            fetch_fnltt=fetch_bad,
            jitter_range=(0.0, 0.0),
        )
        assert stats.errors == 1
        assert stats.records == 0
        assert await store.query_as_of_pit(["005930"], date(2023, 12, 31)) == []
        states = await store.get_collection_states(["005930"])
        assert states[("005930", 2022, "11011", "CFS")] == "error"
    finally:
        await engine.dispose()


async def test_collect_financial_links_census_event_correction_chain(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/fin_event.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await store.upsert_filing_events(
        [
            FilingEventInput(
                "20230315000001",
                "00126380",
                "005930",
                date(2023, 3, 15),
                2022,
                "11011",
                "사업보고서",
                False,
                None,
                "a" * 64,
                "https://x",
            ),
            FilingEventInput(
                "20230615000099",
                "00126380",
                "005930",
                date(2023, 6, 15),
                2022,
                "11011",
                "[기재정정]사업보고서",
                True,
                "20230315000001",
                "b" * 64,
                "https://x",
            ),
        ]
    )

    async def fetch_corr(
        _corp: str, _yr: int, _rp: str, _fs: str
    ) -> tuple[dict[str, Any], str, str]:
        return (
            {
                "status": "000",
                "list": [
                    {
                        "rcept_no": "20230615000099",
                        "fs_div": "CFS",
                        "account_nm": "영업이익",
                        "thstrm_amount": "700",
                    },
                    {
                        "rcept_no": "20230615000099",
                        "fs_div": "CFS",
                        "account_nm": "부채비율",
                        "thstrm_amount": "60",
                    },
                ],
            },
            "c" * 64,
            "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json",
        )

    try:
        stats = await run_financial_collection(
            store,
            stock_codes=["005930"],
            corp_code_map={"005930": "00126380"},
            years=[2022],
            report_codes=["11011"],
            fetch_fnltt=fetch_corr,
            jitter_range=(0.0, 0.0),
        )
        assert stats.records == 1
        exported = await store.fetch_history_for_export(["005930"], date(2023, 12, 31))
        assert len(exported) == 1
        assert exported[0].is_correction is True
        assert exported[0].rcept_no == "20230615000099"
    finally:
        await engine.dispose()


def test_extract_fnltt_payload_returns_none_for_other_fs_div() -> None:
    rows = [
        {
            "rcept_no": "20230315000123",
            "fs_div": "OFS",
            "account_nm": "영업이익",
            "thstrm_amount": "100",
        }
    ]
    assert (
        extract_fnltt_payload(
            rows,
            stock_code="005930",
            corp_code="00126380",
            bsns_year=2022,
            reprt_code="11011",
            fs_div="CFS",
            raw_sha256="a" * 64,
            source_url="https://x",
        )
        is None
    )


def test_parse_corp_code_records_handles_zip_xml_and_optional_fields() -> None:
    xml = _CORP_CODE_XML.encode("utf-8")
    raw_records = parse_corp_code_records(xml)
    zip_records = parse_corp_code_records(_corp_code_zip())
    for records in (raw_records, zip_records):
        assert records[0] == CorpCodeInput("00126380", "005930", "삼성전자", date(2023, 1, 2))
        assert records[1].stock_code is None
        assert records[1].modified_date is None


def test_parse_corp_code_records_rejects_empty_xml() -> None:
    with pytest.raises(ValueError):
        parse_corp_code_records(b"<result></result>")


def test_canonical_json_sha256_is_key_order_independent() -> None:
    expected = hashlib.sha256(b'{"a":[2,3],"b":1}').hexdigest()
    assert canonical_json_sha256({"b": 1, "a": [2, 3]}) == expected
    assert canonical_json_sha256({"a": [2, 3], "b": 1}) == expected


async def test_client_fetch_list_page_returns_sha_and_sanitized_url() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "list.json" in str(request.url)
        assert request.url.params["pblntf_ty"] == "A"
        assert request.url.params["page_no"] == "2"
        assert request.url.params["page_count"] == "50"
        return httpx.Response(
            200,
            json={"status": "000", "list": [{"rcept_no": "20230315000001"}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as raw_client:
        client = OpenDartClient("SECRET", client=raw_client, backoff_base=0.0)
        payload, sha, source_url = await client.fetch_list_page(
            "00126380", "20220101", "20231231", 2, page_count=50
        )
    assert payload["list"] == [{"rcept_no": "20230315000001"}]
    assert sha == canonical_json_sha256(payload)
    assert "crtfc_key" not in source_url
    assert "SECRET" not in source_url


async def test_client_raises_rate_limit_without_retry_on_429() -> None:
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            429,
            json={"status": "999"},
            headers={"Retry-After": "120"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as raw_client:
        client = OpenDartClient("SECRET", client=raw_client, backoff_base=0.0)
        with pytest.raises(DartRateLimitError) as exc_info:
            await client.fetch_fnltt_all("00126380", 2022, "11011", "CFS")
    assert attempts == 1
    assert exc_info.value.retry_after == 120.0
    assert "SECRET" not in str(exc_info.value)


async def test_client_retries_timeout() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.TimeoutException("timeout", request=request)
        return httpx.Response(200, json={"status": "000", "list": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as raw_client:
        client = OpenDartClient("SECRET", client=raw_client, backoff_base=0.0)
        payload, _sha, _source_url = await client.fetch_fnltt_all("00126380", 2022, "11011", "CFS")
    assert attempts == 2
    assert payload["status"] == "000"


async def test_client_retry_exhaustion_raises_dart_api_error() -> None:
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(503, json={"status": "999"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as raw_client:
        client = OpenDartClient(
            "SECRET",
            client=raw_client,
            max_retries=1,
            backoff_base=0.0,
        )
        with pytest.raises(DartApiError) as exc_info:
            await client.fetch_fnltt_all("00126380", 2022, "11011", "CFS")
    assert attempts == 2
    assert "SECRET" not in str(exc_info.value)


async def test_client_does_not_retry_4xx_or_invalid_json() -> None:
    bad_status_calls = 0

    def bad_status(_request: httpx.Request) -> httpx.Response:
        nonlocal bad_status_calls
        bad_status_calls += 1
        return httpx.Response(400, json={"status": "010"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(bad_status)) as raw_client:
        client = OpenDartClient("SECRET", client=raw_client, backoff_base=0.0)
        with pytest.raises(DartApiError):
            await client.fetch_fnltt_all("00126380", 2022, "11011", "CFS")
    assert bad_status_calls == 1

    bad_json_calls = 0

    def bad_json(_request: httpx.Request) -> httpx.Response:
        nonlocal bad_json_calls
        bad_json_calls += 1
        return httpx.Response(
            200,
            content=b"not-json",
            headers={"content-type": "application/json"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(bad_json)) as raw_client:
        client = OpenDartClient("SECRET", client=raw_client, backoff_base=0.0)
        with pytest.raises(DartApiError) as exc_info:
            await client.fetch_fnltt_all("00126380", 2022, "11011", "CFS")
    assert bad_json_calls == 1
    assert exc_info.value.status == "invalid_json"


async def test_sync_corp_codes_respects_dry_run(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/corp_sync.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    payload = _corp_code_zip()

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=payload)

    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as raw_client:
            client = OpenDartClient("SECRET", client=raw_client, backoff_base=0.0)
            dry_mapping = await sync_corp_codes(store, client, dry_run=True)
            assert dry_mapping == {"005930": "00126380"}
            assert await store.get_corp_code_map() == {}
            mapping = await sync_corp_codes(store, client)
            assert mapping == {"005930": "00126380"}
            assert await store.get_corp_code_map() == {"005930": "00126380"}
    finally:
        await engine.dispose()


async def test_collect_financial_dry_run_skips_quota_and_db_writes(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/fin_dry.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])

    async def fetch_fnltt(
        _corp: str, _yr: int, _rp: str, _fs: str
    ) -> tuple[dict[str, Any], str, str]:
        return (
            {
                "status": "000",
                "list": [
                    {
                        "rcept_no": "20230315000001",
                        "account_nm": "영업이익",
                        "thstrm_amount": "100",
                    }
                ],
            },
            "a" * 64,
            _OPENDART_URL,
        )

    try:
        stats = await run_financial_collection(
            store,
            stock_codes=["005930"],
            corp_code_map={"005930": "00126380"},
            years=[2022],
            report_codes=["11011"],
            fetch_fnltt=fetch_fnltt,
            dry_run=True,
            jitter_range=(0.0, 0.0),
        )
        assert stats.success == 1
        assert stats.records == 1
        assert stats.quota_used == 0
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
    finally:
        await engine.dispose()


async def test_collect_financial_dry_run_enforces_max_requests_in_memory(
    tmp_path: Path,
) -> None:
    """dry_run에서 일일 쿼터를 DB가 아닌 메모리 카운터로 강제한다."""
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/fin_dry_cap.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    calls = 0

    async def fetch_fnltt(
        _corp: str, _yr: int, _rp: str, _fs: str
    ) -> tuple[dict[str, Any], str, str]:
        nonlocal calls
        calls += 1
        return (
            {
                "status": "000",
                "list": [
                    {
                        "rcept_no": "20230315000001",
                        "account_nm": "영업이익",
                        "thstrm_amount": "100",
                    }
                ],
            },
            "a" * 64,
            _OPENDART_URL,
        )

    try:
        stats = await run_financial_collection(
            store,
            stock_codes=["005930", "000020"],
            corp_code_map={"005930": "00126380", "000020": "00123456"},
            years=[2022],
            report_codes=["11011"],
            fetch_fnltt=fetch_fnltt,
            max_requests=1,
            dry_run=True,
            jitter_range=(0.0, 0.0),
        )
        assert calls == 1
        assert stats.quota_exhausted is True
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
    finally:
        await engine.dispose()


async def test_collect_financial_dry_run_consumes_external_shared_budget(
    tmp_path: Path,
) -> None:
    """CLI가 census와 공유하는 외부 예산 카운터를 받아 남은 예산만 소비한다."""
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/fin_dry_shared.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    calls = 0

    async def fetch_fnltt(
        _corp: str, _yr: int, _rp: str, _fs: str
    ) -> tuple[dict[str, Any], str, str]:
        nonlocal calls
        calls += 1
        return (
            {
                "status": "000",
                "list": [
                    {
                        "rcept_no": "20230315000001",
                        "account_nm": "영업이익",
                        "thstrm_amount": "100",
                    }
                ],
            },
            "a" * 64,
            _OPENDART_URL,
        )

    try:
        stats = await run_financial_collection(
            store,
            stock_codes=["005930"],
            corp_code_map={"005930": "00126380"},
            years=[2022],
            report_codes=["11011"],
            fetch_fnltt=fetch_fnltt,
            max_requests=1,
            dry_run=True,
            dry_run_counter={"count": 1},
            jitter_range=(0.0, 0.0),
        )
        assert calls == 0
        assert stats.quota_exhausted is True
    finally:
        await engine.dispose()


async def test_collect_financial_stops_remaining_tasks_on_quota(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/fin_quota_stop.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes(
        [
            CorpCodeInput("00126380", "005930", "삼성전자", None),
            CorpCodeInput("00164779", "000660", "SK하이닉스", None),
        ]
    )
    calls: list[str] = []

    async def fetch_fnltt(
        corp_code: str, _yr: int, _rp: str, _fs: str
    ) -> tuple[dict[str, Any], str, str]:
        calls.append(corp_code)
        rcept_no = "20230315000001" if corp_code == "00126380" else "20230315000002"
        return (
            {
                "status": "000",
                "list": [
                    {
                        "rcept_no": rcept_no,
                        "account_nm": "영업이익",
                        "thstrm_amount": "100",
                    }
                ],
            },
            "a" * 64,
            _OPENDART_URL,
        )

    try:
        stats = await run_financial_collection(
            store,
            stock_codes=["005930", "000660"],
            corp_code_map={"005930": "00126380", "000660": "00164779"},
            years=[2022],
            report_codes=["11011"],
            fetch_fnltt=fetch_fnltt,
            concurrency=1,
            max_requests=1,
            jitter_range=(0.0, 0.0),
        )
        assert stats.requested == 2
        assert stats.success == 1
        assert stats.quota_used == 1
        assert stats.quota_exhausted is True
        assert calls == ["00126380"]
    finally:
        await engine.dispose()


async def test_collect_financial_resume_limit_and_refresh_flags(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/fin_resume.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes(
        [
            CorpCodeInput("00126380", "005930", "삼성전자", None),
            CorpCodeInput("00164779", "000660", "SK하이닉스", None),
            CorpCodeInput("00266961", "035420", "NAVER", None),
        ]
    )
    await store.upsert_collection_state(
        stock_code="005930",
        corp_code="00126380",
        bsns_year=2022,
        reprt_code="11011",
        fs_div="CFS",
        status="success",
    )
    for fs_div in ("CFS", "OFS"):
        await store.upsert_collection_state(
            stock_code="000660",
            corp_code="00164779",
            bsns_year=2022,
            reprt_code="11011",
            fs_div=fs_div,
            status="no_data",
        )
    await store.upsert_collection_state(
        stock_code="035420",
        corp_code="00266961",
        bsns_year=2022,
        reprt_code="11011",
        fs_div="CFS",
        status="error",
    )
    rcept_by_corp = {
        "00126380": "20230315000001",
        "00164779": "20230315000002",
        "00266961": "20230315000003",
    }
    calls: list[str] = []

    async def fetch_fnltt(
        corp_code: str, _yr: int, _rp: str, _fs: str
    ) -> tuple[dict[str, Any], str, str]:
        calls.append(corp_code)
        return (
            {
                "status": "000",
                "list": [
                    {
                        "rcept_no": rcept_by_corp[corp_code],
                        "account_nm": "영업이익",
                        "thstrm_amount": "100",
                    }
                ],
            },
            "a" * 64,
            _OPENDART_URL,
        )

    try:
        stats = await run_financial_collection(
            store,
            stock_codes=["005930", "000660", "035420"],
            corp_code_map={
                "005930": "00126380",
                "000660": "00164779",
                "035420": "00266961",
            },
            years=[2022],
            report_codes=["11011"],
            fetch_fnltt=fetch_fnltt,
            limit=1,
            jitter_range=(0.0, 0.0),
        )
        assert stats.requested == 1
        assert stats.success == 1
        assert calls == ["00266961"]

        calls.clear()
        refreshed = await run_financial_collection(
            store,
            stock_codes=["005930", "000660", "035420"],
            corp_code_map={
                "005930": "00126380",
                "000660": "00164779",
                "035420": "00266961",
            },
            years=[2022],
            report_codes=["11011"],
            fetch_fnltt=fetch_fnltt,
            refresh=True,
            limit=1,
            jitter_range=(0.0, 0.0),
        )
        assert refreshed.requested == 1
        assert refreshed.success == 1
        assert calls == ["00126380"]

        calls.clear()
        skipped = await run_financial_collection(
            store,
            stock_codes=["000660"],
            corp_code_map={"000660": "00164779"},
            years=[2022],
            report_codes=["11011"],
            fetch_fnltt=fetch_fnltt,
            jitter_range=(0.0, 0.0),
        )
        assert skipped.requested == 0
        assert calls == []

        refreshed_no_data = await run_financial_collection(
            store,
            stock_codes=["000660"],
            corp_code_map={"000660": "00164779"},
            years=[2022],
            report_codes=["11011"],
            fetch_fnltt=fetch_fnltt,
            refresh_no_data=True,
            jitter_range=(0.0, 0.0),
        )
        assert refreshed_no_data.success == 1
        assert calls == ["00164779"]
    finally:
        await engine.dispose()


async def test_collect_financial_resumes_ofs_after_quota_stop_mid_fallback(
    tmp_path: Path,
) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/fin_quota_mid.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    calls: list[tuple[str, int]] = []
    run_no = 1

    async def fetch_fnltt(
        _corp: str, _yr: int, _rp: str, fs_div: str
    ) -> tuple[dict[str, Any], str, str]:
        calls.append((fs_div, run_no))
        if fs_div == "CFS":
            return {"status": "013", "list": []}, "a" * 64, _OPENDART_URL
        if run_no == 1:
            raise QuotaExceededError("simulated quota")
        return (
            {
                "status": "000",
                "list": [
                    {
                        "rcept_no": "20230315000010",
                        "fs_div": "OFS",
                        "account_nm": "영업이익",
                        "thstrm_amount": "500",
                    }
                ],
            },
            "b" * 64,
            _OPENDART_URL,
        )

    try:
        first = await run_financial_collection(
            store,
            stock_codes=["005930"],
            corp_code_map={"005930": "00126380"},
            years=[2022],
            report_codes=["11011"],
            fetch_fnltt=fetch_fnltt,
            jitter_range=(0.0, 0.0),
        )
        assert first.quota_exhausted is True
        states = await store.get_collection_states(["005930"])
        assert states == {("005930", 2022, "11011", "CFS"): "no_data"}

        calls.clear()
        run_no = 2
        second = await run_financial_collection(
            store,
            stock_codes=["005930"],
            corp_code_map={"005930": "00126380"},
            years=[2022],
            report_codes=["11011"],
            fetch_fnltt=fetch_fnltt,
            refresh_no_data=False,
            jitter_range=(0.0, 0.0),
        )
        assert second.success == 1
        assert second.records == 1
        assert calls == [("CFS", 2), ("OFS", 2)]
        states = await store.get_collection_states(["005930"])
        assert states[("005930", 2022, "11011", "OFS")] == "success"
    finally:
        await engine.dispose()
