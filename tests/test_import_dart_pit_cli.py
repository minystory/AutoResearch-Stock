"""scripts/import_dart_pit.py JSON -> DB 멱등 이관 및 corp_code 누락 처리 테스트."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.import_dart_pit import import_pit_json_to_store, run_import_cli
from src.dart.store import DartStore, make_dart_engine


async def test_import_dart_pit_is_idempotent_by_rcept_no_and_fs_div(tmp_path: Path) -> None:
    pit_json = tmp_path / "pit.json"
    pit_json.write_text(
        json.dumps(
            [
                {
                    "code": "005930",
                    "available_date": "2023-03-15",
                    "operating_income": 1000,
                    "debt_ratio": 50.0,
                    "rcept_no": "20230315000001",
                    "bsns_year": 2022,
                    "reprt_code": "11011",
                    "fs_div": "CFS",
                    "is_correction": False,
                }
            ]
        ),
        encoding="utf-8",
    )
    corp_map_file = tmp_path / "corp_map.json"
    corp_map_file.write_text('{"005930": "00126380"}', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/import.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await engine.dispose()

    exit1 = await run_import_cli(
        [
            "--in",
            str(pit_json),
            "--db-url",
            db_url,
            "--corp-map-file",
            str(corp_map_file),
        ]
    )
    assert exit1 == 0

    engine2 = make_dart_engine(db_url)
    store2 = DartStore(engine2, schema=None)
    stats2 = await import_pit_json_to_store(
        store2, pit_json, corp_map_override={"005930": "00126380"}
    )
    assert stats2 == {"total": 1, "inserted": 0, "updated_or_existing": 1, "errors": 0}
    await engine2.dispose()


async def test_import_dart_pit_skips_and_counts_error_when_corp_code_missing(
    tmp_path: Path,
) -> None:
    pit_json = tmp_path / "pit_missing.json"
    pit_json.write_text(
        json.dumps(
            [
                {
                    "code": "999999",
                    "available_date": "2023-03-15",
                    "operating_income": 1000,
                    "debt_ratio": 50.0,
                    "rcept_no": "20230315000001",
                    "bsns_year": 2022,
                    "reprt_code": "11011",
                    "fs_div": "CFS",
                    "is_correction": False,
                }
            ]
        ),
        encoding="utf-8",
    )
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/import_err.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    stats = await import_pit_json_to_store(store, pit_json)
    assert stats == {"total": 1, "inserted": 0, "updated_or_existing": 0, "errors": 1}
    await engine.dispose()
