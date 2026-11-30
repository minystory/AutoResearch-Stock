"""DART PIT 8테이블·인덱스·조회 뷰 신설.

`dart` 스키마는 앱 ORM과 분리된 독립 마이그레이션이다.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

_VIEW_SQL = """
CREATE VIEW dart.v_pit_latest AS
SELECT DISTINCT ON (f.stock_code)
    f.stock_code,
    f.rcept_no,
    f.rcept_dt,
    f.bsns_year,
    f.reprt_code,
    f.fs_div,
    m.operating_income,
    m.liabilities,
    m.equity,
    m.debt_ratio
FROM dart.filing f
JOIN dart.pit_metric m ON m.filing_id = f.filing_id
WHERE f.stock_code IS NOT NULL
ORDER BY
    f.stock_code,
    f.bsns_year DESC,
    f.rcept_dt DESC,
    CASE f.fs_div WHEN 'CFS' THEN 0 ELSE 1 END,
    f.rcept_no DESC
"""


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS dart")

    op.create_table(
        "schema_meta",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        schema="dart",
    )
    op.create_table(
        "corp_code",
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
        schema="dart",
    )
    op.create_table(
        "filing",
        sa.Column("filing_id", sa.BigInteger(), primary_key=True),
        sa.Column("rcept_no", sa.CHAR(14), nullable=False),
        sa.Column(
            "corp_code",
            sa.CHAR(8),
            sa.ForeignKey("dart.corp_code.corp_code"),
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
            sa.BigInteger(),
            sa.ForeignKey("dart.filing.filing_id"),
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
        schema="dart",
    )
    op.create_index(
        "ix_filing_pit",
        "filing",
        ["stock_code", sa.text("rcept_dt DESC"), sa.text("rcept_no DESC")],
        schema="dart",
    )
    op.create_index(
        "ix_filing_corp_year",
        "filing",
        ["corp_code", "bsns_year", "reprt_code", "fs_div"],
        schema="dart",
    )
    op.create_table(
        "pit_metric",
        sa.Column(
            "filing_id",
            sa.BigInteger(),
            sa.ForeignKey("dart.filing.filing_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("operating_income", sa.BigInteger(), nullable=True),
        sa.Column("liabilities", sa.BigInteger(), nullable=True),
        sa.Column("equity", sa.BigInteger(), nullable=True),
        sa.Column("debt_ratio", sa.Float(), nullable=True),
        sa.Column("currency", sa.CHAR(3), nullable=False, server_default="KRW"),
        schema="dart",
    )
    op.create_table(
        "filing_event",
        sa.Column("event_id", sa.BigInteger(), primary_key=True),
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
        schema="dart",
    )
    op.create_index(
        "ix_filing_event_pit",
        "filing_event",
        ["stock_code", sa.text("rcept_dt DESC"), sa.text("rcept_no DESC")],
        schema="dart",
    )
    op.create_table(
        "census_state",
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
        schema="dart",
    )
    op.create_table(
        "collection_state",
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
        schema="dart",
    )
    op.create_table(
        "api_call_log",
        sa.Column("call_date", sa.Date(), primary_key=True),
        sa.Column(
            "request_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        schema="dart",
    )

    op.execute(
        sa.text(
            "INSERT INTO dart.schema_meta (key, value) "
            "VALUES ('schema_version', '1') "
            "ON CONFLICT (key) DO UPDATE "
            "SET value = EXCLUDED.value, updated_at = now()"
        )
    )
    op.execute(_VIEW_SQL)


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS dart.v_pit_latest")
    op.drop_index("ix_filing_event_pit", table_name="filing_event", schema="dart")
    op.drop_index("ix_filing_corp_year", table_name="filing", schema="dart")
    op.drop_index("ix_filing_pit", table_name="filing", schema="dart")
    op.drop_table("api_call_log", schema="dart")
    op.drop_table("collection_state", schema="dart")
    op.drop_table("census_state", schema="dart")
    op.drop_table("filing_event", schema="dart")
    op.drop_table("pit_metric", schema="dart")
    op.drop_table("filing", schema="dart")
    op.drop_table("corp_code", schema="dart")
    op.drop_table("schema_meta", schema="dart")
    op.execute("DROP SCHEMA IF EXISTS dart")
