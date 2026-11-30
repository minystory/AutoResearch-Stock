"""DART 스키마 정의 및 Alembic 0002 마이그레이션 오프라인 테스트."""

from __future__ import annotations

import os

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

from alembic import command
from src.dart.schema import DART_METADATA, SCHEMA_NAME, clone_schemaless_metadata

EXPECTED_TABLES = {
    "schema_meta",
    "corp_code",
    "filing",
    "pit_metric",
    "filing_event",
    "census_state",
    "collection_state",
    "api_call_log",
}


def test_dart_metadata_defines_isolated_schema_and_tables() -> None:
    assert DART_METADATA.schema == SCHEMA_NAME
    table_names = {table.name for table in DART_METADATA.tables.values()}
    assert table_names == EXPECTED_TABLES
    filing = DART_METADATA.tables["dart.filing"]
    uq_cols = [
        tuple(c.columns.keys()) for c in filing.constraints if isinstance(c, sa.UniqueConstraint)
    ]
    assert ("rcept_no", "fs_div") in uq_cols


def test_clone_schemaless_metadata_creates_sqlite_tables() -> None:
    tables = clone_schemaless_metadata()
    assert tables.metadata.schema is None
    engine = create_engine("sqlite:///:memory:")
    tables.metadata.create_all(engine)
    inspector = inspect(engine)
    assert set(inspector.get_table_names()) == EXPECTED_TABLES


def test_alembic_0002_offline_sql_includes_schema_tables_view_and_version(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if not os.environ.get("DB_URL"):
        monkeypatch.setenv("DB_URL", "postgresql+asyncpg://user:pass@localhost:5432/test")
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", "postgresql+psycopg://user:pass@localhost:5432/test")
    script = ScriptDirectory.from_config(cfg)
    assert script.get_current_head() == "0002"

    command.upgrade(cfg, "0002", sql=True)
    upgrade_sql = capsys.readouterr().out
    assert "CREATE SCHEMA IF NOT EXISTS dart" in upgrade_sql
    assert "CREATE TABLE dart.filing" in upgrade_sql
    assert "CREATE TABLE dart.pit_metric" in upgrade_sql
    assert "CREATE TABLE dart.filing_event" in upgrade_sql
    assert "ix_filing_pit" in upgrade_sql
    assert "ix_filing_corp_year" in upgrade_sql
    assert "ix_filing_event_pit" in upgrade_sql
    assert "schema_version" in upgrade_sql
    assert "CREATE VIEW dart.v_pit_latest" in upgrade_sql

    command.downgrade(cfg, "0002:0001", sql=True)
    downgrade_sql = capsys.readouterr().out
    assert "DROP VIEW IF EXISTS dart.v_pit_latest" in downgrade_sql
    assert "DROP SCHEMA IF EXISTS dart" in downgrade_sql
