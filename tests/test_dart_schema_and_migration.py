"""DART 스키마 정의 및 Alembic 0002 마이그레이션 오프라인 테스트."""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator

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
    "asfiled_document",
    "asfiled_metric",
}


@pytest.fixture(autouse=True)
def _restore_logging_after_alembic() -> Iterator[None]:
    """alembic `fileConfig`이 root에 콘솔 핸들러를 붙이므로 원상 복원한다.

    `alembic.ini`의 `[logger_root] handlers = console` 때문에 `fileConfig`는
    이 테스트가 캡처 중인 `sys.stderr`를 물고 있는 StreamHandler를 root에
    추가한다. 캡처가 끝나면 스트림이 닫히므로, 이후 테스트의 로그 emit이
    "--- Logging error ---"로 새어 나가지 않도록 핸들러·레벨을 복원한다.
    """
    root = logging.getLogger()
    saved_handlers = list(root.handlers)
    saved_level = root.level
    saved_disabled = root.disabled
    saved_sqlalchemy_level = logging.getLogger("sqlalchemy.engine").level
    saved_alembic_level = logging.getLogger("alembic").level
    yield
    root.handlers[:] = saved_handlers
    root.setLevel(saved_level)
    root.disabled = saved_disabled
    logging.getLogger("sqlalchemy.engine").setLevel(saved_sqlalchemy_level)
    logging.getLogger("alembic").setLevel(saved_alembic_level)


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
    assert script.get_current_head() == "0003"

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


def test_alembic_0003_offline_sql_includes_asfiled_tables(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if not os.environ.get("DB_URL"):
        monkeypatch.setenv("DB_URL", "postgresql+asyncpg://user:pass@localhost:5432/test")
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", "postgresql+psycopg://user:pass@localhost:5432/test")

    command.upgrade(cfg, "0003", sql=True)
    upgrade_sql = capsys.readouterr().out
    assert "CREATE TABLE dart.asfiled_document" in upgrade_sql
    assert "CREATE TABLE dart.asfiled_metric" in upgrade_sql
    assert "ix_asfiled_document_year" in upgrade_sql
    assert "ck_asfiled_metric_fs_div" in upgrade_sql

    command.downgrade(cfg, "0003:0002", sql=True)
    downgrade_sql = capsys.readouterr().out
    assert "DROP TABLE dart.asfiled_metric" in downgrade_sql
    assert "DROP TABLE dart.asfiled_document" in downgrade_sql


def test_alembic_offline_upgrade_does_not_disable_existing_loggers(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """오프라인 upgrade가 기존 로거를 끄지 않는지 확인한다.

    `env.py`가 기본 `fileConfig(disable_existing_loggers=True)`를 쓰면 이
    파일 이후의 모든 테스트에서 `autoresearchstock.*` caplog가 비어,
    `test_executor_scheduler`/`test_idempotency`/`test_portfolio_manager`의
    로그 회귀 6건이 가려진다.
    """
    if not os.environ.get("DB_URL"):
        monkeypatch.setenv("DB_URL", "postgresql+asyncpg://user:pass@localhost:5432/test")
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", "postgresql+psycopg://user:pass@localhost:5432/test")
    probe = logging.getLogger("autoresearchstock.dart")
    probe.disabled = False
    command.upgrade(cfg, "0002", sql=True)
    capsys.readouterr()
    assert probe.disabled is False
