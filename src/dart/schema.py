"""`dart` 스키마 테이블 정의.

앱 ORM(`src.database.models`)과 FK·모델 결합 없이 독립 `MetaData`를 사용한다.
운영은 PostgreSQL `dart` 스키마, 테스트는 `schema=None` 복제본을 SQLite에 생성한다.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlalchemy as sa

SCHEMA_NAME = "dart"
SCHEMA_VERSION = "1"


def _fk(schema: str | None, table: str, column: str) -> str:
    """스키마 유무에 맞는 외래키 대상 문자열을 만든다."""
    if schema is None:
        return f"{table}.{column}"
    return f"{schema}.{table}.{column}"


def _surrogate_id() -> sa.types.TypeEngine[int]:
    """SQLite에서도 자동 증가하는 surrogate PK 타입을 만든다."""
    return sa.BigInteger().with_variant(sa.Integer(), "sqlite")


@dataclass(frozen=True, slots=True)
class DartTables:
    """`dart` 스키마 테이블 핸들 묶음."""

    metadata: sa.MetaData
    schema_meta: sa.Table
    corp_code: sa.Table
    filing: sa.Table
    pit_metric: sa.Table
    filing_event: sa.Table
    census_state: sa.Table
    collection_state: sa.Table
    api_call_log: sa.Table
    asfiled_document: sa.Table
    asfiled_metric: sa.Table


def create_dart_tables(schema: str | None = SCHEMA_NAME) -> DartTables:
    """`dart` 스키마 테이블 정의를 새 `MetaData`에 생성한다.

    Args:
        schema: 스키마 이름. `None`이면 스키마 없는 복제본을 만든다.

    Returns:
        테이블 핸들과 `MetaData`를 담은 `DartTables`.
    """
    metadata = sa.MetaData(schema=schema)

    schema_meta = sa.Table(
        "schema_meta",
        metadata,
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    corp_code = sa.Table(
        "corp_code",
        metadata,
        sa.Column("corp_code", sa.CHAR(8), primary_key=True),
        sa.Column("stock_code", sa.CHAR(6), nullable=True),
        sa.Column("corp_name", sa.Text(), nullable=False),
        sa.Column("modified_date", sa.Date(), nullable=True),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("stock_code", name="uq_corp_code_stock_code"),
    )

    filing = sa.Table(
        "filing",
        metadata,
        sa.Column("filing_id", _surrogate_id(), primary_key=True),
        sa.Column("rcept_no", sa.CHAR(14), nullable=False),
        sa.Column(
            "corp_code",
            sa.CHAR(8),
            sa.ForeignKey(_fk(schema, "corp_code", "corp_code")),
            nullable=False,
        ),
        sa.Column("stock_code", sa.CHAR(6), nullable=True),
        sa.Column("rcept_dt", sa.Date(), nullable=False),
        sa.Column("bsns_year", sa.SmallInteger(), nullable=False),
        sa.Column("reprt_code", sa.CHAR(5), nullable=False),
        sa.Column("fs_div", sa.CHAR(3), nullable=False),
        sa.Column("report_nm", sa.Text(), nullable=True),
        sa.Column(
            "is_correction",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "supersedes_filing_id",
            _surrogate_id(),
            sa.ForeignKey(_fk(schema, "filing", "filing_id")),
            nullable=True,
        ),
        sa.Column("raw_sha256", sa.CHAR(64), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column(
            "collected_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("fs_div IN ('CFS', 'OFS')", name="ck_filing_fs_div"),
        sa.UniqueConstraint("rcept_no", "fs_div", name="uq_filing_rcept_no_fs_div"),
    )
    sa.Index(
        "ix_filing_pit",
        filing.c.stock_code,
        filing.c.rcept_dt.desc(),
        filing.c.rcept_no.desc(),
    )
    sa.Index(
        "ix_filing_corp_year",
        filing.c.corp_code,
        filing.c.bsns_year,
        filing.c.reprt_code,
        filing.c.fs_div,
    )

    pit_metric = sa.Table(
        "pit_metric",
        metadata,
        sa.Column(
            "filing_id",
            _surrogate_id(),
            sa.ForeignKey(_fk(schema, "filing", "filing_id"), ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("operating_income", sa.BigInteger(), nullable=True),
        sa.Column("liabilities", sa.BigInteger(), nullable=True),
        sa.Column("equity", sa.BigInteger(), nullable=True),
        sa.Column("debt_ratio", sa.Float(), nullable=True),
        sa.Column("currency", sa.CHAR(3), nullable=False, server_default="KRW"),
    )

    filing_event = sa.Table(
        "filing_event",
        metadata,
        sa.Column("event_id", _surrogate_id(), primary_key=True),
        sa.Column("rcept_no", sa.CHAR(14), nullable=False),
        sa.Column("corp_code", sa.CHAR(8), nullable=False),
        sa.Column("stock_code", sa.CHAR(6), nullable=True),
        sa.Column("rcept_dt", sa.Date(), nullable=False),
        sa.Column("bsns_year", sa.SmallInteger(), nullable=True),
        sa.Column("reprt_code", sa.CHAR(5), nullable=True),
        sa.Column("report_nm", sa.Text(), nullable=True),
        sa.Column(
            "is_correction",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("supersedes_rcept_no", sa.CHAR(14), nullable=True),
        sa.Column("raw_sha256", sa.CHAR(64), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column(
            "collected_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("rcept_no", name="uq_filing_event_rcept_no"),
    )
    sa.Index(
        "ix_filing_event_pit",
        filing_event.c.stock_code,
        filing_event.c.rcept_dt.desc(),
        filing_event.c.rcept_no.desc(),
    )

    census_state = sa.Table(
        "census_state",
        metadata,
        sa.Column("corp_code", sa.CHAR(8), primary_key=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "pages_fetched",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('success', 'no_data', 'error')",
            name="ck_census_state_status",
        ),
    )

    collection_state = sa.Table(
        "collection_state",
        metadata,
        sa.Column("stock_code", sa.CHAR(6), nullable=False),
        sa.Column("corp_code", sa.CHAR(8), nullable=True),
        sa.Column("bsns_year", sa.SmallInteger(), nullable=False),
        sa.Column("reprt_code", sa.CHAR(5), nullable=False),
        sa.Column("fs_div", sa.CHAR(3), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("last_rcept_no", sa.CHAR(14), nullable=True),
        sa.Column(
            "attempts",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('success', 'no_data', 'no_corp_code', 'error')",
            name="ck_collection_state_status",
        ),
        sa.PrimaryKeyConstraint(
            "stock_code",
            "bsns_year",
            "reprt_code",
            "fs_div",
            name="pk_collection_state",
        ),
    )

    api_call_log = sa.Table(
        "api_call_log",
        metadata,
        sa.Column("call_date", sa.Date(), primary_key=True),
        sa.Column(
            "request_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )

    asfiled_document = sa.Table(
        "asfiled_document",
        metadata,
        sa.Column("rcept_no", sa.CHAR(14), primary_key=True),
        sa.Column("corp_code", sa.CHAR(8), nullable=False),
        sa.Column("stock_code", sa.CHAR(6), nullable=True),
        sa.Column("bsns_year", sa.SmallInteger(), nullable=False),
        sa.Column("reprt_code", sa.CHAR(5), nullable=False),
        sa.Column("rcept_dt", sa.Date(), nullable=False),
        sa.Column(
            "correction_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("zip_sha256", sa.CHAR(64), nullable=True),
        sa.Column("zip_bytes", sa.BigInteger(), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('success', 'no_data', 'error')",
            name="ck_asfiled_document_status",
        ),
    )
    sa.Index(
        "ix_asfiled_document_year",
        asfiled_document.c.bsns_year,
        asfiled_document.c.stock_code,
    )

    asfiled_metric = sa.Table(
        "asfiled_metric",
        metadata,
        sa.Column(
            "rcept_no",
            sa.CHAR(14),
            sa.ForeignKey(_fk(schema, "asfiled_document", "rcept_no"), ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("fs_div", sa.CHAR(3), primary_key=True),
        sa.Column("operating_income", sa.BigInteger(), nullable=True),
        sa.Column("liabilities", sa.BigInteger(), nullable=True),
        sa.Column("equity", sa.BigInteger(), nullable=True),
        sa.Column("debt_ratio", sa.Float(), nullable=True),
        sa.Column("currency", sa.CHAR(3), nullable=False, server_default="KRW"),
        sa.Column("parse_method", sa.Text(), nullable=False),
        sa.Column(
            "parsed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("fs_div IN ('CFS', 'OFS')", name="ck_asfiled_metric_fs_div"),
    )

    return DartTables(
        metadata=metadata,
        schema_meta=schema_meta,
        corp_code=corp_code,
        filing=filing,
        pit_metric=pit_metric,
        filing_event=filing_event,
        census_state=census_state,
        collection_state=collection_state,
        api_call_log=api_call_log,
        asfiled_document=asfiled_document,
        asfiled_metric=asfiled_metric,
    )


def clone_schemaless_metadata() -> DartTables:
    """SQLite 테스트용 스키마 없는 테이블 복제본을 만든다."""
    return create_dart_tables(schema=None)


DART_TABLES = create_dart_tables()
DART_METADATA = DART_TABLES.metadata
