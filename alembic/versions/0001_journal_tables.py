"""저널 3테이블 신설 (ADR-031).

signal_daily / paper_trade / market_event.
기존 테이블은 본 리비전 범위 외 (미관리로 명시, 추후 베이스라인 과제).
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "signal_daily",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("strategy_id", sa.String(60), index=True, nullable=False),
        sa.Column("symbol", sa.String(12), index=True, nullable=False),
        sa.Column("signal_date", sa.Date(), index=True, nullable=False),
        sa.Column("signal", sa.String(20), nullable=False),
        sa.Column("signal_close", sa.Float(), nullable=True),
        sa.Column("regime", sa.String(20), nullable=True),
        sa.Column("bench_r20", sa.Float(), nullable=True),
        sa.Column("sym_r20", sa.Float(), nullable=True),
        sa.Column("sym_r5", sa.Float(), nullable=True),
        sa.Column("execution_date", sa.Date(), nullable=True),
        sa.Column("expected_entry_price", sa.Float(), nullable=True),
        sa.Column("expected_exit_date", sa.Date(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(), nullable=True,
        ),
        sa.UniqueConstraint(
            "strategy_id", "symbol", "signal_date",
            name="uq_signal_daily_strategy_symbol_date",
        ),
    )
    op.create_table(
        "paper_trade",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("strategy_id", sa.String(60), index=True, nullable=False),
        sa.Column("symbol", sa.String(12), index=True, nullable=False),
        sa.Column("signal_date", sa.Date(), index=True, nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=True),
        sa.Column("expected_entry_price", sa.Float(), nullable=True),
        sa.Column("market_open_price", sa.Float(), nullable=True),
        sa.Column("actual_entry_price", sa.Float(), nullable=True),
        sa.Column("quantity", sa.BigInteger(), nullable=True),
        sa.Column("expected_exit_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("exit_date", sa.Date(), nullable=True),
        sa.Column("exit_price", sa.Float(), nullable=True),
        sa.Column("gross_pnl", sa.Float(), nullable=True),
        sa.Column("buy_fee", sa.Float(), nullable=True),
        sa.Column("sell_fee", sa.Float(), nullable=True),
        sa.Column("tax", sa.Float(), nullable=True),
        sa.Column("total_cost", sa.Float(), nullable=True),
        sa.Column("net_pnl", sa.Float(), nullable=True),
        sa.Column("buy_slippage", sa.Float(), nullable=True),
        sa.Column("sell_slippage", sa.Float(), nullable=True),
        sa.Column("current_price", sa.Float(), nullable=True),
        sa.Column("unrealized_pnl", sa.Float(), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(), nullable=True,
        ),
        sa.UniqueConstraint(
            "strategy_id", "symbol", "signal_date",
            name="uq_paper_trade_strategy_symbol_date",
        ),
    )
    op.create_table(
        "market_event",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("date", sa.Date(), index=True, nullable=False),
        sa.Column("event_type", sa.String(30), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("affected", sa.JSON(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(), nullable=True,
        ),
        sa.UniqueConstraint(
            "date", "title", name="uq_market_event_date_title",
        ),
    )


def downgrade() -> None:
    op.drop_table("market_event")
    op.drop_table("paper_trade")
    op.drop_table("signal_daily")
