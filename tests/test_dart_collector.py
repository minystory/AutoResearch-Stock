"""OpenDART HTTP 클라이언트 및 fnlttSinglAcntAll financial 수집기 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from src.collector.dart_pit import CAPITAL_IMPAIRED_DEBT_RATIO
from src.dart.collector import (
    DartQuotaApiError,
    OpenDartClient,
    extract_fnltt_payload,
    run_financial_collection,
    sanitize_url,
    validate_rcept_no,
)
from src.dart.store import CorpCodeInput, DartStore, FilingEventInput, make_dart_engine


def test_sanitize_url_strips_crtfc_key() -> None:
    raw = "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json?crtfc_key=SECRET123&corp_code=00126380"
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
