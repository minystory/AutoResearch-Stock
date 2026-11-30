"""DartStore SQLite 저장소(멱등 upsert·정정 체인·원자적 쿼터·as-of 조회) 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

import src.dart.store as store_module
from src.dart.store import (
    CorpCodeInput,
    DartStore,
    FilingEventInput,
    FilingInput,
    MetricInput,
    QuotaExceededError,
    infer_schema,
    make_dart_engine,
    normalize_async_db_url,
)


async def _make_store(tmp_path: Path) -> DartStore:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/dart.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes(
        [CorpCodeInput("00126380", "005930", "삼성전자", date(2023, 1, 1))]
    )
    return store


def _filing(
    rcept_no: str,
    rcept_dt: date,
    *,
    fs_div: str = "CFS",
    bsns_year: int = 2022,
) -> FilingInput:
    return FilingInput(
        rcept_no=rcept_no,
        corp_code="00126380",
        stock_code="005930",
        rcept_dt=rcept_dt,
        bsns_year=bsns_year,
        reprt_code="11011",
        fs_div=fs_div,
        report_nm="사업보고서 (2022.12)",
        raw_sha256="a" * 64,
        source_url="https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json",
    )


async def test_insert_filing_auto_increments_surrogate_pk_on_sqlite(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        r1 = await store.record_filing_and_metric(
            _filing("20230315000001", date(2023, 3, 15)),
            MetricInput(1000, 500, 1000, 50.0),
        )
        r2 = await store.record_filing_and_metric(
            _filing("20230315000001", date(2023, 3, 15), fs_div="OFS"),
            MetricInput(900, 400, 1000, 40.0),
        )
        assert r1.inserted is True
        assert r2.inserted is True
        assert r2.filing_id == r1.filing_id + 1
    finally:
        await store.engine.dispose()


async def test_record_filing_is_idempotent_on_same_rcept_no_and_fs_div(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        first = await store.record_filing_and_metric(
            _filing("20230315000001", date(2023, 3, 15)),
            MetricInput(1000, 500, 1000, 50.0),
        )
        second = await store.record_filing_and_metric(
            _filing("20230315000001", date(2023, 3, 15)),
            MetricInput(1200, 600, 1000, 60.0),
        )
        assert second.inserted is False
        assert second.filing_id == first.filing_id
        rows = await store.query_as_of_pit(["005930"], date(2023, 12, 31))
        assert len(rows) == 1
        assert rows[0].operating_income == pytest.approx(1200.0)
    finally:
        await store.engine.dispose()


async def test_same_rcept_no_prefers_cfs_over_ofs_in_as_of_query(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        await store.record_filing_and_metric(
            _filing("20230315000001", date(2023, 3, 15), fs_div="OFS"),
            MetricInput(900, 400, 1000, 40.0),
        )
        await store.record_filing_and_metric(
            _filing("20230315000001", date(2023, 3, 15), fs_div="CFS"),
            MetricInput(1500, 500, 1000, 50.0),
        )
        rows = await store.query_as_of_pit(["005930"], date(2023, 3, 15))
        assert len(rows) == 1
        assert rows[0].operating_income == pytest.approx(1500.0)
    finally:
        await store.engine.dispose()


async def test_correction_chain_uses_event_first_then_filing_fallback(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        await store.upsert_filing_events(
            [
                FilingEventInput(
                    "20230315000001",
                    "00126380",
                    "005930",
                    date(2023, 3, 15),
                    2022,
                    "11011",
                    "사업보고서 (2022.12)",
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
                    "[기재정정]사업보고서 (2022.12)",
                    True,
                    "20230315000001",
                    "b" * 64,
                    "https://x",
                ),
            ]
        )
        res = await store.record_filing_and_metric(
            _filing("20230615000099", date(2023, 6, 15)),
            MetricInput(800, 500, 1000, 50.0),
        )
        assert res.is_correction is True
        assert res.supersedes_filing_id is None

        orig = await store.record_filing_and_metric(
            _filing("20220315000010", date(2022, 3, 15), bsns_year=2021),
            MetricInput(700, 500, 1000, 50.0),
        )
        corr = await store.record_filing_and_metric(
            _filing("20220510000020", date(2022, 5, 10), bsns_year=2021),
            MetricInput(650, 500, 1000, 50.0),
        )
        assert orig.is_correction is False
        assert corr.is_correction is True
        assert corr.supersedes_filing_id == orig.filing_id
    finally:
        await store.engine.dispose()


async def test_quota_atomic_increment_blocks_concurrent_overshoot(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        call_day = date(2026, 11, 30)

        async def _try_consume() -> int | str:
            try:
                return await store.consume_quota(call_day, max_requests=3)
            except QuotaExceededError:
                return "exceeded"

        results = await asyncio.gather(*(_try_consume() for _ in range(5)))
        succeeded = sorted(r for r in results if isinstance(r, int))
        exceeded = [r for r in results if r == "exceeded"]
        assert succeeded == [1, 2, 3]
        assert len(exceeded) == 2
        assert await store.get_quota_used(call_day) == 3
    finally:
        await store.engine.dispose()


async def test_collection_and_census_state_resume_tracking(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        await store.upsert_census_state("00126380", "success", pages_fetched=2)
        await store.upsert_collection_state(
            stock_code="999999",
            corp_code=None,
            bsns_year=2022,
            reprt_code="11011",
            fs_div="ALL",
            status="no_corp_code",
        )
        await store.upsert_collection_state(
            stock_code="005930",
            corp_code="00126380",
            bsns_year=2022,
            reprt_code="11011",
            fs_div="CFS",
            status="error",
            last_error="timeout",
        )
        await store.upsert_collection_state(
            stock_code="005930",
            corp_code="00126380",
            bsns_year=2022,
            reprt_code="11011",
            fs_div="CFS",
            status="success",
            last_rcept_no="20230315000001",
        )
        assert await store.get_census_states(["00126380"]) == {"00126380": "success"}
        states = await store.get_collection_states(["005930", "999999"])
        assert states[("999999", 2022, "11011", "ALL")] == "no_corp_code"
        assert states[("005930", 2022, "11011", "CFS")] == "success"
        async with store.session_factory() as session:
            attempts = await session.scalar(
                select(func.max(store.tables.collection_state.c.attempts)).where(
                    store.tables.collection_state.c.stock_code == "005930"
                )
            )
            assert attempts == 2
    finally:
        await store.engine.dispose()


async def test_query_as_of_pit_excludes_future_rcept_dt_and_separates_correction(
    tmp_path: Path,
) -> None:
    store = await _make_store(tmp_path)
    try:
        await store.record_filing_and_metric(
            _filing("20230331000001", date(2023, 3, 31)),
            MetricInput(1000, 500, 1000, 50.0),
        )
        await store.record_filing_and_metric(
            _filing("20230615000002", date(2023, 6, 15)),
            MetricInput(800, 600, 1000, 60.0),
        )
        assert await store.query_as_of_pit(["005930"], date(2023, 3, 30)) == []
        at_orig = await store.query_as_of_pit(["005930"], date(2023, 3, 31))
        assert at_orig[0].operating_income == pytest.approx(1000.0)
        at_corr = await store.query_as_of_pit(["005930"], date(2023, 6, 15))
        assert at_corr[0].operating_income == pytest.approx(800.0)
    finally:
        await store.engine.dispose()


async def test_query_as_of_pit_prefers_newest_fiscal_year_over_late_old_year_correction(
    tmp_path: Path,
) -> None:
    """FY2016 원공시(2016-03) → FY2017(2018-03) → FY2016 정정(2018-05) 순서에서
    늦게 접수된 과거 사업연도 정정이 최신 사업연도를 덮어쓰면 안 된다."""
    store = await _make_store(tmp_path)
    try:
        await store.record_filing_and_metric(
            _filing("20160331000001", date(2016, 3, 31), bsns_year=2016),
            MetricInput(100, 500, 1000, 50.0),
        )
        await store.record_filing_and_metric(
            _filing("20180330000001", date(2018, 3, 30), bsns_year=2017),
            MetricInput(200, 500, 1000, 40.0),
        )
        await store.record_filing_and_metric(
            _filing("20180515000001", date(2018, 5, 15), bsns_year=2016),
            MetricInput(300, 500, 1000, 30.0),
        )

        rows = await store.query_as_of_pit(["005930"], date(2018, 12, 31))

        assert len(rows) == 1
        assert rows[0].operating_income == pytest.approx(200.0)
    finally:
        await store.engine.dispose()


def test_normalize_async_db_url_and_infer_schema() -> None:
    postgres_url = "postgresql://user:pass@localhost:5432/db"
    assert (
        normalize_async_db_url(postgres_url) == "postgresql+asyncpg://user:pass@localhost:5432/db"
    )
    assert (
        normalize_async_db_url("postgresql+psycopg://user:pass@localhost/db")
        == "postgresql+asyncpg://user:pass@localhost/db"
    )
    asyncpg_url = "postgresql+asyncpg://user:pass@localhost/db"
    assert normalize_async_db_url(asyncpg_url) == asyncpg_url

    sqlite_url = "sqlite+aiosqlite:///./dart.db"
    assert normalize_async_db_url(sqlite_url) == sqlite_url
    assert infer_schema(sqlite_url) is None
    assert infer_schema(postgres_url) == "dart"


async def test_ensure_schema_meta_upserts_schema_version(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        await store.ensure_schema_meta("1")
        await store.ensure_schema_meta("2")
        async with store.session_factory() as session:
            rows = (
                await session.execute(
                    select(
                        store.tables.schema_meta.c.key,
                        store.tables.schema_meta.c.value,
                    )
                )
            ).all()
        assert [(row.key, row.value) for row in rows] == [("schema_version", "2")]
    finally:
        await store.engine.dispose()


async def test_get_corp_code_map_excludes_null_and_filters_codes(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        await store.upsert_corp_codes(
            [
                CorpCodeInput("00164779", "000660", "SK하이닉스", None),
                CorpCodeInput("00999999", None, "비상장", None),
            ]
        )
        assert await store.get_corp_code_map() == {
            "005930": "00126380",
            "000660": "00164779",
        }
        assert await store.get_corp_code_map(["005930", "00999999"]) == {"005930": "00126380"}
    finally:
        await store.engine.dispose()


async def test_get_filing_events_for_corp_round_trips_in_ascending_order(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    original = FilingEventInput(
        "20230315000001",
        "00126380",
        "005930",
        date(2023, 3, 15),
        2022,
        "11011",
        "사업보고서 (2022.12)",
        False,
        None,
        "a" * 64,
        "https://x",
    )
    correction = FilingEventInput(
        "20230615000099",
        "00126380",
        "005930",
        date(2023, 6, 15),
        2022,
        "11011",
        "[기재정정]사업보고서 (2022.12)",
        True,
        "20230315000001",
        "b" * 64,
        "https://x",
    )
    try:
        await store.upsert_filing_events([correction, original])
        assert await store.get_filing_events_for_corp("00126380") == [original, correction]
        assert await store.get_filing_events_for_corp("99999999") == []
    finally:
        await store.engine.dispose()


async def test_upsert_corp_codes_updates_single_item(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        await store.upsert_corp_codes(
            [CorpCodeInput("00126380", "005930", "삼성전자(주)", date(2024, 1, 2))]
        )
        assert await store.get_corp_code_map() == {"005930": "00126380"}
        async with store.session_factory() as session:
            stored = (
                await session.execute(
                    select(
                        store.tables.corp_code.c.corp_name,
                        store.tables.corp_code.c.modified_date,
                    ).where(store.tables.corp_code.c.corp_code == "00126380")
                )
            ).one()
        assert stored.corp_name == "삼성전자(주)"
        assert stored.modified_date == date(2024, 1, 2)
    finally:
        await store.engine.dispose()


async def test_upsert_corp_codes_batches_multi_item_and_dedupes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = await _make_store(tmp_path)
    monkeypatch.setattr(store_module, "_CORP_CODE_BATCH_SIZE", 2)

    async def _corp_name(corp_code: str) -> str | None:
        async with store.session_factory() as session:
            return await session.scalar(
                select(store.tables.corp_code.c.corp_name).where(
                    store.tables.corp_code.c.corp_code == corp_code
                )
            )

    try:
        items = [
            CorpCodeInput("00000001", "000001", "first", None),
            CorpCodeInput("00000001", "000001", "dup-last", None),
            CorpCodeInput("00000002", "000002", "second", None),
            CorpCodeInput("00000003", "000003", "third", None),
            CorpCodeInput("00000004", "000004", "fourth", None),
        ]
        assert await store.upsert_corp_codes(items) == 5
        assert await store.get_corp_code_map() == {
            "005930": "00126380",
            "000001": "00000001",
            "000002": "00000002",
            "000003": "00000003",
            "000004": "00000004",
        }
        assert await _corp_name("00000001") == "dup-last"

        await store.upsert_corp_codes(
            [
                CorpCodeInput("00000002", "000002", "updated-second", date(2024, 2, 1)),
                CorpCodeInput("00000004", "000004", "updated-fourth", date(2024, 2, 2)),
            ]
        )
        assert await _corp_name("00000002") == "updated-second"
        assert await _corp_name("00000004") == "updated-fourth"
    finally:
        await store.engine.dispose()


async def test_record_filing_and_metric_upserts_collection_success_state(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        await store.record_filing_and_metric(
            _filing("20230315000001", date(2023, 3, 15)),
            MetricInput(1000, 500, 1000, 50.0),
        )
        async with store.session_factory() as session:
            row = (
                await session.execute(
                    select(
                        store.tables.collection_state.c.status,
                        store.tables.collection_state.c.last_rcept_no,
                        store.tables.collection_state.c.attempts,
                    ).where(store.tables.collection_state.c.stock_code == "005930")
                )
            ).one()
        assert (row.status, row.last_rcept_no, row.attempts) == (
            "success",
            "20230315000001",
            1,
        )
    finally:
        await store.engine.dispose()


async def test_concurrent_duplicate_filing_insert_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = await _make_store(tmp_path)
    barrier = asyncio.Barrier(2)
    original_find = store._find_existing_filing  # noqa: SLF001 — 동시성 결정론 확보
    calls = 0

    async def _synced_find(session: AsyncSession, filing_in: FilingInput) -> Any:
        nonlocal calls
        calls += 1
        found = await original_find(session, filing_in)
        if calls <= 2:
            await barrier.wait()
        return found

    monkeypatch.setattr(store, "_find_existing_filing", _synced_find)
    try:
        results = await asyncio.gather(
            store.record_filing_and_metric(
                _filing("20230315000001", date(2023, 3, 15)),
                MetricInput(1000, 500, 1000, 50.0),
            ),
            store.record_filing_and_metric(
                _filing("20230315000001", date(2023, 3, 15)),
                MetricInput(1200, 600, 1000, 60.0),
            ),
        )
        assert sorted(result.inserted for result in results) == [False, True]
        assert len({result.filing_id for result in results}) == 1
        rows = await store.query_as_of_pit(["005930"], date(2023, 12, 31))
        assert len(rows) == 1
        assert (rows[0].operating_income, rows[0].debt_ratio) in {
            (1000.0, 50.0),
            (1200.0, 60.0),
        }
        async with store.session_factory() as session:
            count = await session.scalar(select(func.count()).select_from(store.tables.filing))
        assert count == 1
    finally:
        await store.engine.dispose()


async def test_fetch_history_for_export_preserves_cfs_ofs_and_filters_as_of_and_codes(
    tmp_path: Path,
) -> None:
    store = await _make_store(tmp_path)
    try:
        await store.record_filing_and_metric(
            _filing("20230315000001", date(2023, 3, 15), fs_div="OFS"),
            MetricInput(900, 400, 1000, 40.0),
        )
        await store.record_filing_and_metric(
            _filing("20230315000001", date(2023, 3, 15), fs_div="CFS"),
            MetricInput(1000, 500, 1000, 50.0),
        )
        await store.record_filing_and_metric(
            _filing("20230615000002", date(2023, 6, 15)),
            MetricInput(800, 600, 1000, 60.0),
        )

        assert await store.fetch_history_for_export(None, date(2023, 3, 14)) == []
        first_day = await store.fetch_history_for_export(None, date(2023, 3, 15))
        assert [(row.code, row.available_date, row.fs_div, row.rcept_no) for row in first_day] == [
            ("005930", date(2023, 3, 15), "CFS", "20230315000001"),
            ("005930", date(2023, 3, 15), "OFS", "20230315000001"),
        ]
        all_rows = await store.fetch_history_for_export(["005930"], date(2023, 12, 31))
        assert len(all_rows) == 3
        assert {row.fs_div for row in all_rows} == {"CFS", "OFS"}
        assert all_rows[-1].is_correction is True
        assert await store.fetch_history_for_export([], date(2023, 12, 31)) == []
        assert await store.fetch_history_for_export(["999999"], date(2023, 12, 31)) == []
    finally:
        await store.engine.dispose()
