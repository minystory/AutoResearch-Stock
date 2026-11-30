"""DART PIT 전체 이력 export · 동일자 CFS 우선 중복 제거 · manifest · 룩어헤드 0 검증."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from scripts.export_dart_pit import run_export_cli
from scripts.run_edge_discovery import load_pit_records
from src.dart.export import dedupe_and_sort_export_rows, export_dart_pit_from_store
from src.dart.store import (
    CorpCodeInput,
    DartStore,
    ExportPitRow,
    FilingInput,
    MetricInput,
    make_dart_engine,
)
from src.rule_engine.factor_library import panel_pit_quality


def test_export_dedupes_same_day_with_cfs_priority_and_keeps_full_history() -> None:
    rows = [
        ExportPitRow(
            "005930",
            date(2022, 3, 15),
            100.0,
            50.0,
            "20220315000010",
            2021,
            "11011",
            "OFS",
            False,
        ),
        ExportPitRow(
            "005930",
            date(2022, 3, 15),
            200.0,
            40.0,
            "20220315000005",
            2021,
            "11011",
            "CFS",
            False,
        ),
        ExportPitRow(
            "005930",
            date(2023, 3, 15),
            300.0,
            30.0,
            "20230315000001",
            2022,
            "11011",
            "CFS",
            False,
        ),
        ExportPitRow(
            "005930",
            date(2023, 3, 15),
            350.0,
            25.0,
            "20230315000099",
            2022,
            "11011",
            "CFS",
            True,
        ),
    ]
    out = dedupe_and_sort_export_rows(rows)
    assert [(r.available_date, r.fs_div, r.rcept_no) for r in out] == [
        (date(2022, 3, 15), "CFS", "20220315000005"),
        (date(2023, 3, 15), "CFS", "20230315000099"),
    ]


async def test_export_full_history_prevents_lookahead_in_panel_pit_quality(
    tmp_path: Path,
) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/exp_hist.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await store.record_filing_and_metric(
        FilingInput(
            "20160330000001",
            "00126380",
            "005930",
            date(2016, 3, 30),
            2015,
            "11011",
            "CFS",
            "사업보고서",
            "a" * 64,
            "https://x",
        ),
        MetricInput(-100, 500, 1000, 50.0),
    )
    await store.record_filing_and_metric(
        FilingInput(
            "20230330000001",
            "00126380",
            "005930",
            date(2023, 3, 30),
            2022,
            "11011",
            "CFS",
            "사업보고서",
            "b" * 64,
            "https://x",
        ),
        MetricInput(500, 300, 1000, 30.0),
    )

    out_path = tmp_path / "pit.json"
    await export_dart_pit_from_store(
        store, as_of=date(2023, 12, 31), codes=["005930"], out_path=out_path
    )
    await engine.dispose()

    records = load_pit_records(str(out_path))
    assert [r.available_date for r in records] == [date(2016, 3, 30), date(2023, 3, 30)]

    idx = pd.to_datetime(["2016-06-01", "2023-06-01"])
    days = [date(2016, 6, 1), date(2023, 6, 1)]
    full_idx = pd.bdate_range("2016-05-01", "2023-06-05")
    prices = {
        "005930": pd.DataFrame(
            {"open": 100.0, "close": 100.0, "volume": 100_000_000.0},
            index=full_idx,
        )
    }
    panel = panel_pit_quality(prices, days, records, max_debt_ratio=300.0)
    assert panel.loc[idx[0], "005930"] == pytest.approx(-1.0)
    assert panel.loc[idx[1], "005930"] == pytest.approx(0.9)


async def test_export_cli_requires_as_of_and_writes_manifest(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        await run_export_cli(["--out", str(tmp_path / "missing_asof.json")])

    db_url = f"sqlite+aiosqlite:///{tmp_path}/exp_cli.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await store.record_filing_and_metric(
        FilingInput(
            "20230315000001",
            "00126380",
            "005930",
            date(2023, 3, 15),
            2022,
            "11011",
            "CFS",
            "사업보고서",
            "a" * 64,
            "https://x",
        ),
        MetricInput(1000, 500, 1000, 50.0),
    )
    await engine.dispose()

    out_path = tmp_path / "out.json"
    manifest_path = tmp_path / "out.manifest.json"
    exit_code = await run_export_cli(
        [
            "--as-of",
            "2023-12-31",
            "--db-url",
            db_url,
            "--out",
            str(out_path),
            "--manifest",
            str(manifest_path),
        ]
    )
    assert exit_code == 0
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["schema_version"] == "1"
    assert manifest["revision_mode"] == "restated_only"
    assert manifest["as_of"] == "2023-12-31"
    assert manifest["record_count"] == 1
    assert manifest["code_count"] == 1
    assert manifest["source"] == "dart"
    assert manifest["sha256"] == hashlib.sha256(out_path.read_bytes()).hexdigest()
