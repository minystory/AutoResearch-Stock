"""DART read-only query API(load_pit_fundamentals) 테스트."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from src.collector.investor_flow import PitFundamentalRecord
from src.dart.query import load_pit_fundamentals
from src.dart.store import (
    CorpCodeInput,
    DartStore,
    FilingInput,
    MetricInput,
    make_dart_engine,
)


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
