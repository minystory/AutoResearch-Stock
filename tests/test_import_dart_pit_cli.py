"""scripts/import_dart_pit.py JSON -> DB 멱등 이관 및 corp_code 누락 처리 테스트."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine

from scripts.import_dart_pit import (
    EXIT_CONFIG_ERROR,
    EXIT_OK,
    EXIT_PARTIAL_ERROR,
    import_pit_json_to_store,
    run_import_cli,
)
from src.dart.store import CorpCodeInput, DartStore, make_dart_engine


def _record(**overrides: Any) -> dict[str, Any]:
    """기본 PIT 레코드를 만들고 필요한 필드만 덮어쓴다."""
    record: dict[str, Any] = {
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
    record.update(overrides)
    return record


def _write_json(path: Path, payload: object) -> Path:
    """JSON 파일을 쓰고 경로를 돌려준다."""
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


@asynccontextmanager
async def _store(
    tmp_path: Path, name: str = "import.db"
) -> AsyncIterator[tuple[DartStore, AsyncEngine]]:
    """SQLite 스키마 복제본과 엔진을 준비한다."""
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/{name}")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    try:
        yield store, engine
    finally:
        await engine.dispose()


async def _count(store: DartStore, table: sa.Table) -> int:
    """테이블 전체 행 수를 돌려준다."""
    async with store.session_factory() as session:
        value = await session.scalar(sa.select(sa.func.count()).select_from(table))
    return int(value or 0)


async def _filing_count(store: DartStore) -> int:
    """`dart.filing` 행 수를 돌려준다."""
    return await _count(store, store.tables.filing)


def _db_url(tmp_path: Path, name: str = "import.db") -> str:
    """테스트용 SQLite URL을 만든다."""
    return f"sqlite+aiosqlite:///{tmp_path}/{name}"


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
    assert exit1 == EXIT_OK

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


async def test_import_uses_prepopulated_corp_code_map_without_override(
    tmp_path: Path,
) -> None:
    async with _store(tmp_path) as (store, _engine):
        await store.upsert_corp_codes(
            [CorpCodeInput("00126380", "005930", "삼성전자", date(2023, 1, 2))]
        )
        pit_json = _write_json(tmp_path / "pit.json", [_record()])

        stats = await import_pit_json_to_store(store, pit_json)

        assert stats == {"total": 1, "inserted": 1, "updated_or_existing": 0, "errors": 0}
        assert await _filing_count(store) == 1


async def test_import_override_preserves_existing_corp_metadata(tmp_path: Path) -> None:
    async with _store(tmp_path) as (store, _engine):
        await store.upsert_corp_codes(
            [CorpCodeInput("00126380", "005930", "삼성전자", date(2023, 1, 2))]
        )
        pit_json = _write_json(tmp_path / "pit.json", [_record()])

        stats = await import_pit_json_to_store(
            store, pit_json, corp_map_override={"005930": "00126380"}
        )

        assert stats == {"total": 1, "inserted": 1, "updated_or_existing": 0, "errors": 0}
        table = store.tables.corp_code
        async with store.session_factory() as session:
            row = (
                await session.execute(
                    sa.select(table.c.corp_name, table.c.modified_date).where(
                        table.c.corp_code == "00126380"
                    )
                )
            ).one()
        assert row.corp_name == "삼성전자"
        assert row.modified_date == date(2023, 1, 2)
        assert await _count(store, table) == 1


async def test_import_override_conflicting_corp_mapping_skips_records(
    tmp_path: Path,
) -> None:
    async with _store(tmp_path) as (store, _engine):
        await store.upsert_corp_codes(
            [CorpCodeInput("00000001", "005930", "기존회사", date(2023, 1, 2))]
        )
        pit_json = _write_json(tmp_path / "pit.json", [_record()])

        stats = await import_pit_json_to_store(
            store, pit_json, corp_map_override={"005930": "00126380"}
        )

        assert stats == {"total": 1, "inserted": 0, "updated_or_existing": 0, "errors": 1}
        assert await _filing_count(store) == 0
        table = store.tables.corp_code
        async with store.session_factory() as session:
            mapping = (
                await session.execute(sa.select(table.c.corp_code, table.c.stock_code))
            ).all()
        assert [(row.corp_code, row.stock_code) for row in mapping] == [("00000001", "005930")]


async def test_import_counts_invalid_records_as_errors(tmp_path: Path) -> None:
    async with _store(tmp_path) as (store, _engine):
        pit_json = _write_json(
            tmp_path / "pit.json",
            [
                _record(code="111111", rcept_no="not-a-rcept"),
                _record(code="222222", available_date="2023-03-16"),
                _record(code="333333", fs_div="XXX"),
                _record(code="444444", bsns_year="abc"),
                _record(code="555555", debt_ratio=float("nan")),
            ],
        )
        override = {
            "111111": "00000001",
            "222222": "00000002",
            "333333": "00000003",
            "444444": "00000004",
            "555555": "00000005",
        }

        stats = await import_pit_json_to_store(store, pit_json, corp_map_override=override)

        assert stats == {"total": 5, "inserted": 0, "updated_or_existing": 0, "errors": 5}
        assert await _filing_count(store) == 0


async def test_import_cli_dry_run_writes_nothing_and_prints_summary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_url = _db_url(tmp_path)
    async with _store(tmp_path) as (store, _engine):
        pit_json = _write_json(tmp_path / "pit.json", [_record()])
        corp_map = _write_json(tmp_path / "corp_map.json", {"005930": "00126380"})

        exit_code = await run_import_cli(
            [
                "--in",
                str(pit_json),
                "--db-url",
                db_url,
                "--corp-map-file",
                str(corp_map),
                "--dry-run",
            ]
        )
        summary = json.loads(capsys.readouterr().out.strip())

        assert exit_code == EXIT_OK
        assert summary["total"] == 1
        assert summary["inserted"] == 1
        assert summary["updated_or_existing"] == 0
        assert summary["errors"] == 0
        assert summary["dry_run"] is True
        assert isinstance(summary["elapsed"], float)
        assert await _count(store, store.tables.corp_code) == 0
        assert await _filing_count(store) == 0
        assert await _count(store, store.tables.pit_metric) == 0


async def test_import_dry_run_counts_duplicate_key_as_existing(tmp_path: Path) -> None:
    async with _store(tmp_path) as (store, _engine):
        pit_json = _write_json(tmp_path / "pit.json", [_record(), _record()])

        stats = await import_pit_json_to_store(
            store,
            pit_json,
            corp_map_override={"005930": "00126380"},
            dry_run=True,
        )

        assert stats == {"total": 2, "inserted": 1, "updated_or_existing": 1, "errors": 0}
        assert await _filing_count(store) == 0


async def test_import_cli_returns_2_and_prints_summary_on_record_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_url = _db_url(tmp_path, "cli_errors.db")
    async with _store(tmp_path, "cli_errors.db"):
        pit_json = _write_json(tmp_path / "pit.json", [_record(code="999999")])

        exit_code = await run_import_cli(["--in", str(pit_json), "--db-url", db_url])
        summary = json.loads(capsys.readouterr().out.strip())

        assert exit_code == EXIT_PARTIAL_ERROR
        assert summary["total"] == 1
        assert summary["inserted"] == 0
        assert summary["updated_or_existing"] == 0
        assert summary["errors"] == 1
        assert summary["dry_run"] is False


@pytest.mark.parametrize("env_name", ["DART_DB_URL", "DB_URL"])
async def test_import_cli_falls_back_to_env_db_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env_name: str
) -> None:
    db_url = _db_url(tmp_path, f"{env_name}.db")
    async with _store(tmp_path, f"{env_name}.db") as (store, _engine):
        await store.upsert_corp_codes(
            [CorpCodeInput("00126380", "005930", "삼성전자", date(2023, 1, 2))]
        )
        pit_json = _write_json(tmp_path / "pit.json", [_record()])
        monkeypatch.delenv("DART_DB_URL", raising=False)
        monkeypatch.delenv("DB_URL", raising=False)
        monkeypatch.setenv(env_name, db_url)

        exit_code = await run_import_cli(["--in", str(pit_json)])

        assert exit_code == EXIT_OK
        assert await _filing_count(store) == 1


async def test_import_cli_returns_4_when_db_url_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DART_DB_URL", raising=False)
    monkeypatch.delenv("DB_URL", raising=False)
    pit_json = _write_json(tmp_path / "pit.json", [_record()])

    assert await run_import_cli(["--in", str(pit_json)]) == EXIT_CONFIG_ERROR


async def test_import_cli_returns_4_for_missing_input_file(tmp_path: Path) -> None:
    missing = tmp_path / "missing.json"

    exit_code = await run_import_cli(["--in", str(missing), "--db-url", _db_url(tmp_path)])

    assert exit_code == EXIT_CONFIG_ERROR


async def test_import_cli_returns_4_for_invalid_corp_map_file(tmp_path: Path) -> None:
    pit_json = _write_json(tmp_path / "pit.json", [_record()])
    bad_map = _write_json(tmp_path / "bad_map.json", ["005930", "00126380"])

    exit_code = await run_import_cli(
        [
            "--in",
            str(pit_json),
            "--db-url",
            _db_url(tmp_path),
            "--corp-map-file",
            str(bad_map),
        ]
    )

    assert exit_code == EXIT_CONFIG_ERROR
