"""DartStore SQLite 저장소(멱등 upsert·정정 체인·원자적 쿼터·as-of 조회) 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select

from src.dart.store import (
    CorpCodeInput,
    DartStore,
    FilingEventInput,
    FilingInput,
    MetricInput,
    QuotaExceededError,
    make_dart_engine,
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
