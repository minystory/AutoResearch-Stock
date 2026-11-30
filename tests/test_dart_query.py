"""DART read-only query API(load_pit_fundamentals) 테스트."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from src.collector.investor_flow import PitFundamentalRecord
from src.dart.query import load_pit_fundamentals
from src.dart.store import (
    CorpCodeInput,
    DartStore,
    FilingInput,
    MetricInput,
    make_dart_engine,
)


async def _seed_database(db_url: str) -> None:
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    try:
        await store.create_tables_for_test()
        await store.upsert_corp_codes(
            [CorpCodeInput("00126380", "005930", "삼성전자", date(2023, 1, 1))]
        )
        await store.record_filing_and_metric(
            FilingInput(
                "20230315000001",
                "00126380",
                "005930",
                date(2023, 3, 15),
                2022,
                "11011",
                "CFS",
                "사업보고서 (2022.12)",
                "a" * 64,
                "https://x",
            ),
            MetricInput(1234, 500, 1000, 50.0),
        )
    finally:
        await engine.dispose()


async def test_load_pit_fundamentals_returns_as_of_records_via_sqlite_url(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path}/query.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes(
        [CorpCodeInput("00126380", "005930", "삼성전자", date(2023, 1, 1))]
    )
    await store.record_filing_and_metric(
        FilingInput(
            "20230315000001",
            "00126380",
            "005930",
            date(2023, 3, 15),
            2022,
            "11011",
            "CFS",
            "사업보고서 (2022.12)",
            "a" * 64,
            "https://x",
        ),
        MetricInput(1234, 500, 1000, 50.0),
    )
    await engine.dispose()

    records = await load_pit_fundamentals(["005930"], date(2023, 3, 15), db_url=db_url)
    assert records == [
        PitFundamentalRecord(
            code="005930",
            available_date=date(2023, 3, 15),
            operating_income=pytest.approx(1234.0),
            debt_ratio=pytest.approx(50.0),
        )
    ]
    assert await load_pit_fundamentals(["005930"], date(2023, 3, 14), db_url=db_url) == []


async def test_load_pit_fundamentals_with_supplied_engine_does_not_dispose_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path}/engine.db"
    await _seed_database(db_url)
    engine = make_dart_engine(db_url)
    original_dispose = AsyncEngine.dispose
    disposed = False

    async def _track_dispose(engine_instance: AsyncEngine) -> None:
        nonlocal disposed
        if engine_instance is engine:
            disposed = True
            return
        await original_dispose(engine_instance)

    monkeypatch.setattr(AsyncEngine, "dispose", _track_dispose)
    try:
        records = await load_pit_fundamentals(["005930"], date(2023, 3, 15), engine=engine)
        assert disposed is False
        assert [record.code for record in records] == ["005930"]
        assert records[0].operating_income == pytest.approx(1234.0)
    finally:
        monkeypatch.setattr(AsyncEngine, "dispose", original_dispose)
        await engine.dispose()


@pytest.mark.parametrize("env_name", ["DART_DB_URL", "DB_URL"])
async def test_load_pit_fundamentals_falls_back_to_env_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env_name: str
) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path}/{env_name}.db"
    await _seed_database(db_url)
    monkeypatch.delenv("DART_DB_URL", raising=False)
    monkeypatch.delenv("DB_URL", raising=False)
    monkeypatch.setenv(env_name, db_url)

    records = await load_pit_fundamentals(["005930"], date(2023, 3, 15))
    assert [record.code for record in records] == ["005930"]
    assert records[0].debt_ratio == pytest.approx(50.0)


async def test_load_pit_fundamentals_requires_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DART_DB_URL", raising=False)
    monkeypatch.delenv("DB_URL", raising=False)
    with pytest.raises(ValueError, match="required"):
        await load_pit_fundamentals(["005930"], date(2023, 3, 15))
