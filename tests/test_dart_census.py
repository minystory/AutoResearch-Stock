"""OpenDART list.json 정정 Census 수집기 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from src.dart.census import (
    collect_census_for_corp,
    link_event_corrections,
    parse_list_items,
    parse_report_meta,
    run_census,
)
from src.dart.store import DartStore, make_dart_engine


def test_parse_report_meta_handles_regular_and_correction_names() -> None:
    assert parse_report_meta("사업보고서 (2022.12)", date(2023, 3, 20)) == (2022, "11011")
    assert parse_report_meta("[기재정정]사업보고서 (2022.12)", date(2023, 6, 1)) == (2022, "11011")
    assert parse_report_meta("[첨부정정]반기보고서 (2022.06)", date(2022, 8, 20)) == (2022, "11012")
    assert parse_report_meta("분기보고서 (2022.03)", date(2022, 5, 16)) == (2022, "11013")
    assert parse_report_meta("분기보고서 (2022.09)", date(2022, 11, 14)) == (2022, "11014")
    assert parse_report_meta("사업보고서 (2022.03)", date(2022, 6, 28)) == (2022, "11011")


async def test_run_census_paginates_links_corrections_and_is_idempotent(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/census.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    calls: list[tuple[str, str, str, int]] = []

    async def fetch_page(
        corp_code: str, bgn_de: str, end_de: str, page_no: int
    ) -> tuple[dict[str, Any], str, str]:
        calls.append((corp_code, bgn_de, end_de, page_no))
        pages = {
            1: {
                "status": "000",
                "page_no": 1,
                "total_page": 2,
                "list": [
                    {
                        "corp_code": corp_code,
                        "stock_code": "005930",
                        "report_nm": "사업보고서 (2022.12)",
                        "rcept_no": "20230320000001",
                        "rcept_dt": "20230320",
                    }
                ],
            },
            2: {
                "status": "000",
                "page_no": 2,
                "total_page": 2,
                "list": [
                    {
                        "corp_code": corp_code,
                        "stock_code": "005930",
                        "report_nm": "[기재정정]사업보고서 (2022.12)",
                        "rcept_no": "20230601000099",
                        "rcept_dt": "20230601",
                    }
                ],
            },
        }
        return pages[page_no], f"{page_no}" * 64, "https://opendart.fss.or.kr/api/list.json"

    try:
        stats = await run_census(
            store,
            corp_codes=["00126380"],
            start_year=2022,
            end_year=2022,
            fetch_page=fetch_page,
            jitter_range=(0.0, 0.0),
        )
        assert stats.success == 1
        assert stats.events_upserted == 2
        assert calls == [
            ("00126380", "20220101", "20231231", 1),
            ("00126380", "20220101", "20231231", 2),
        ]
        events = await store.get_filing_events_for_corp("00126380")
        assert [(e.rcept_no, e.is_correction, e.supersedes_rcept_no) for e in events] == [
            ("20230320000001", False, None),
            ("20230601000099", True, "20230320000001"),
        ]

        rerun = await run_census(
            store,
            corp_codes=["00126380"],
            start_year=2022,
            end_year=2022,
            fetch_page=fetch_page,
            jitter_range=(0.0, 0.0),
        )
        assert rerun.requested == 0
        assert len(calls) == 2
    finally:
        await engine.dispose()


async def test_run_census_records_no_data_and_respects_refresh_no_data(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/census_empty.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    call_count = 0

    async def fetch_page(
        _corp_code: str, _bgn: str, _end: str, _page: int
    ) -> tuple[dict[str, Any], str, str]:
        nonlocal call_count
        call_count += 1
        return {"status": "013", "list": []}, "0" * 64, "https://opendart.fss.or.kr/api/list.json"

    try:
        s1 = await run_census(
            store,
            corp_codes=["00999999"],
            start_year=2022,
            end_year=2022,
            fetch_page=fetch_page,
            jitter_range=(0.0, 0.0),
        )
        assert s1.no_data == 1
        assert await store.get_census_states(["00999999"]) == {"00999999": "no_data"}

        s2 = await run_census(
            store,
            corp_codes=["00999999"],
            start_year=2022,
            end_year=2022,
            fetch_page=fetch_page,
            jitter_range=(0.0, 0.0),
        )
        assert s2.requested == 0
        assert call_count == 1

        s3 = await run_census(
            store,
            corp_codes=["00999999"],
            start_year=2022,
            end_year=2022,
            fetch_page=fetch_page,
            refresh_no_data=True,
            jitter_range=(0.0, 0.0),
        )
        assert s3.no_data == 1
        assert call_count == 2
    finally:
        await engine.dispose()


def test_link_event_corrections_marks_report_nm_even_without_prior_event() -> None:
    events = parse_list_items(
        [
            {
                "corp_code": "00126380",
                "stock_code": "005930",
                "report_nm": "[기재정정]사업보고서 (2015.12)",
                "rcept_no": "20160501000111",
                "rcept_dt": "20160501",
            }
        ],
        raw_sha256="a" * 64,
        source_url="https://opendart.fss.or.kr/api/list.json",
    )
    linked = link_event_corrections(events)
    assert linked[0].is_correction is True
    assert linked[0].supersedes_rcept_no is None


def test_link_event_corrections_sorts_chain_by_date_and_rcept_no() -> None:
    events = parse_list_items(
        [
            {
                "corp_code": "00126380",
                "stock_code": "005930",
                "report_nm": "[기재정정]사업보고서 (2022.12)",
                "rcept_no": "20230801000002",
                "rcept_dt": "20230801",
            },
            {
                "corp_code": "00126380",
                "stock_code": "005930",
                "report_nm": "사업보고서 (2022.12)",
                "rcept_no": "20230320000001",
                "rcept_dt": "20230320",
            },
            {
                "corp_code": "00126380",
                "stock_code": "005930",
                "report_nm": "[기재정정]사업보고서 (2022.12)",
                "rcept_no": "20230601000099",
                "rcept_dt": "20230601",
            },
        ],
        raw_sha256="a" * 64,
        source_url="https://opendart.fss.or.kr/api/list.json",
    )
    linked = {event.rcept_no: event for event in link_event_corrections(events)}
    assert linked["20230320000001"].is_correction is False
    assert linked["20230601000099"].supersedes_rcept_no == "20230320000001"
    assert linked["20230801000002"].supersedes_rcept_no == "20230601000099"


async def test_collect_census_for_corp_dry_run_skips_quota_and_db_writes(
    tmp_path: Path,
) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/census_dry.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    call_date = date(2024, 1, 2)

    async def fetch_page(
        corp_code: str, _bgn: str, _end: str, _page: int
    ) -> tuple[dict[str, Any], str, str]:
        return (
            {
                "status": "000",
                "page_no": 1,
                "total_page": 1,
                "list": [
                    {
                        "corp_code": corp_code,
                        "stock_code": "005930",
                        "report_nm": "사업보고서 (2022.12)",
                        "rcept_no": "20230320000001",
                        "rcept_dt": "20230320",
                    }
                ],
            },
            "b" * 64,
            "https://opendart.fss.or.kr/api/list.json",
        )

    try:
        status, pages_fetched, events_written = await collect_census_for_corp(
            store,
            corp_code="00126380",
            bgn_de="20220101",
            end_de="20231231",
            fetch_page=fetch_page,
            call_date=call_date,
            dry_run=True,
        )
        assert (status, pages_fetched, events_written) == ("success", 1, 1)
        assert await store.get_quota_used(call_date) == 0
        assert await store.get_filing_events_for_corp("00126380") == []
        assert await store.get_census_states(["00126380"]) == {}
    finally:
        await engine.dispose()


async def test_collect_census_for_corp_treats_empty_first_page_as_no_data(
    tmp_path: Path,
) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/census_blank.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()

    async def fetch_page(
        _corp_code: str, _bgn: str, _end: str, _page: int
    ) -> tuple[dict[str, Any], str, str]:
        return (
            {"status": "000", "page_no": 1, "total_page": 1, "list": []},
            "c" * 64,
            "https://opendart.fss.or.kr/api/list.json",
        )

    try:
        status, pages_fetched, events_written = await collect_census_for_corp(
            store,
            corp_code="00999999",
            bgn_de="20220101",
            end_de="20231231",
            fetch_page=fetch_page,
            call_date=date(2024, 1, 2),
        )
        assert (status, pages_fetched, events_written) == ("no_data", 1, 0)
        assert await store.get_census_states(["00999999"]) == {"00999999": "no_data"}
    finally:
        await engine.dispose()


async def test_collect_census_for_corp_treats_status_013_on_later_page_as_error(
    tmp_path: Path,
) -> None:
    """1페이지 성공 후 다음 페이지가 013이면 no_data가 아니라 페이지 불일치
    오류로 기록하고, 앞 페이지 이벤트를 부분 기록하지 않는다."""
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/census_013_late.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()

    async def fetch_page(
        _corp_code: str, _bgn: str, _end: str, page_no: int
    ) -> tuple[dict[str, Any], str, str]:
        if page_no == 1:
            return (
                {
                    "status": "000",
                    "page_no": 1,
                    "total_page": 2,
                    "list": [
                        {
                            "corp_code": "00126380",
                            "stock_code": "005930",
                            "report_nm": "사업보고서 (2022.12)",
                            "rcept_no": "20230320000001",
                            "rcept_dt": "20230320",
                        }
                    ],
                },
                "a" * 64,
                "https://opendart.fss.or.kr/api/list.json",
            )
        return (
            {"status": "013", "list": []},
            "b" * 64,
            "https://opendart.fss.or.kr/api/list.json",
        )

    try:
        status, pages_fetched, events_written = await collect_census_for_corp(
            store,
            corp_code="00126380",
            bgn_de="20220101",
            end_de="20231231",
            fetch_page=fetch_page,
            call_date=date(2024, 1, 2),
        )
        assert (status, pages_fetched, events_written) == ("error", 2, 0)
        assert await store.get_census_states(["00126380"]) == {"00126380": "error"}
        assert await store.get_filing_events_for_corp("00126380") == []
    finally:
        await engine.dispose()


async def test_run_census_dry_run_enforces_max_requests_in_memory(tmp_path: Path) -> None:
    """dry_run에서 일일 쿼터를 DB가 아닌 메모리 카운터로 강제한다."""
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/census_dry_cap.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    calls = 0

    async def fetch_page(
        _corp_code: str, _bgn: str, _end: str, _page: int
    ) -> tuple[dict[str, Any], str, str]:
        nonlocal calls
        calls += 1
        return (
            {
                "status": "000",
                "page_no": 1,
                "total_page": 1,
                "list": [
                    {
                        "corp_code": "00126380",
                        "stock_code": "005930",
                        "report_nm": "사업보고서 (2022.12)",
                        "rcept_no": "20230320000001",
                        "rcept_dt": "20230320",
                    }
                ],
            },
            "a" * 64,
            "https://opendart.fss.or.kr/api/list.json",
        )

    try:
        stats = await run_census(
            store,
            corp_codes=["00126380", "00123456"],
            start_year=2022,
            end_year=2022,
            fetch_page=fetch_page,
            max_requests=1,
            dry_run=True,
            jitter_range=(0.0, 0.0),
        )
        assert calls == 1
        assert stats.quota_exhausted is True
        assert await store.get_quota_used(date(2024, 1, 2)) == 0
        assert await store.get_filing_events_for_corp("00126380") == []
    finally:
        await engine.dispose()


async def test_collect_census_for_corp_error_does_not_write_partial_events(
    tmp_path: Path,
) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/census_error.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()

    async def fetch_page(
        corp_code: str, _bgn: str, _end: str, page_no: int
    ) -> tuple[dict[str, Any], str, str]:
        pages = {
            1: {
                "status": "000",
                "page_no": 1,
                "total_page": 2,
                "list": [
                    {
                        "corp_code": corp_code,
                        "stock_code": "005930",
                        "report_nm": "사업보고서 (2022.12)",
                        "rcept_no": "20230320000001",
                        "rcept_dt": "20230320",
                    }
                ],
            },
            2: {"status": "010", "message": "temporary failure"},
        }
        return pages[page_no], "d" * 64, "https://opendart.fss.or.kr/api/list.json"

    try:
        status, pages_fetched, events_written = await collect_census_for_corp(
            store,
            corp_code="00126380",
            bgn_de="20220101",
            end_de="20231231",
            fetch_page=fetch_page,
            call_date=date(2024, 1, 2),
        )
        assert (status, pages_fetched, events_written) == ("error", 2, 0)
        assert await store.get_filing_events_for_corp("00126380") == []
        assert await store.get_census_states(["00126380"]) == {"00126380": "error"}
    finally:
        await engine.dispose()


async def test_collect_census_for_corp_returns_quota_exhausted_on_status_020(
    tmp_path: Path,
) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/census_020.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    call_date = date(2024, 1, 2)

    async def fetch_page(
        _corp_code: str, _bgn: str, _end: str, _page: int
    ) -> tuple[dict[str, Any], str, str]:
        return (
            {"status": "020", "message": "request limit exceeded"},
            "e" * 64,
            "https://opendart.fss.or.kr/api/list.json",
        )

    try:
        status, pages_fetched, events_written = await collect_census_for_corp(
            store,
            corp_code="00126380",
            bgn_de="20220101",
            end_de="20231231",
            fetch_page=fetch_page,
            call_date=call_date,
        )
        assert (status, pages_fetched, events_written) == ("quota_exhausted", 1, 0)
        assert await store.get_quota_used(call_date) == 1
        assert await store.get_census_states(["00126380"]) == {}
    finally:
        await engine.dispose()


async def test_run_census_stops_when_daily_quota_is_exhausted(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/census_quota.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    calls: list[tuple[str, int]] = []

    async def fetch_page(
        corp_code: str, _bgn: str, _end: str, page_no: int
    ) -> tuple[dict[str, Any], str, str]:
        calls.append((corp_code, page_no))
        return (
            {
                "status": "000",
                "page_no": 1,
                "total_page": 1,
                "list": [
                    {
                        "corp_code": corp_code,
                        "stock_code": "005930",
                        "report_nm": "사업보고서 (2022.12)",
                        "rcept_no": "20230320000001",
                        "rcept_dt": "20230320",
                    }
                ],
            },
            "f" * 64,
            "https://opendart.fss.or.kr/api/list.json",
        )

    try:
        stats = await run_census(
            store,
            corp_codes=["00126380", "00126381"],
            start_year=2022,
            end_year=2022,
            fetch_page=fetch_page,
            concurrency=1,
            max_requests=1,
            jitter_range=(0.0, 0.0),
        )
        assert stats.requested == 2
        assert stats.success == 1
        assert stats.events_upserted == 1
        assert stats.quota_used == 1
        assert stats.quota_exhausted is True
        assert calls == [("00126380", 1)]
        assert await store.get_census_states(["00126381"]) == {}
    finally:
        await engine.dispose()
