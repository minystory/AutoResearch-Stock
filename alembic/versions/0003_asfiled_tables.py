"""as-filed Phase 1.5 원문 문서·지표 테이블 신설.

Phase 1(`filing`/`pit_metric`)은 restated-only다. 정정된 기업-연도의
원공시 문서와 파싱 결과를 별도 테이블에 보관해 두 모드를 섞지 않는다.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "asfiled_document",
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
        schema="dart",
    )
    op.create_index(
        "ix_asfiled_document_year",
        "asfiled_document",
        ["bsns_year", "stock_code"],
        schema="dart",
    )
    op.create_table(
        "asfiled_metric",
        sa.Column(
            "rcept_no",
            sa.CHAR(14),
            sa.ForeignKey("dart.asfiled_document.rcept_no", ondelete="CASCADE"),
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
        schema="dart",
    )


def downgrade() -> None:
    op.drop_table("asfiled_metric", schema="dart")
    op.drop_index("ix_asfiled_document_year", table_name="asfiled_document", schema="dart")
    op.drop_table("asfiled_document", schema="dart")
