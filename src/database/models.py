"""
AutoResearchStock — SQLAlchemy ORM models.

All models inherit from Base (src.database.Base). Mutable by nature (ORM),
so annotated with # noqa: MUTABLE_OK.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Date, DateTime, Float, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from src.database import Base


class PriceDaily(Base):
    """Daily OHLCV price data for KOSPI/KOSDAQ stocks."""

    __tablename__ = "price_daily"
    __table_args__ = (UniqueConstraint("code", "date", name="uq_price_daily_code_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(12), index=True, nullable=False)
    date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    open_price: Mapped[int] = mapped_column(BigInteger, nullable=False)
    high_price: Mapped[int] = mapped_column(BigInteger, nullable=False)
    low_price: Mapped[int] = mapped_column(BigInteger, nullable=False)
    close_price: Mapped[int] = mapped_column(BigInteger, nullable=False)
    volume: Mapped[int] = mapped_column(BigInteger, nullable=False)
    trade_amount: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    def __repr__(self) -> str:
        return f"PriceDaily(code={self.code!r}, date={self.date!r}, close={self.close_price})"


class HistoricalUniverse(Base):
    """Snapshot of listed stocks at a point in time (survivorship-bias prevention)."""

    __tablename__ = "historical_universe"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(12), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    market: Mapped[str] = mapped_column(String(10), nullable=False)  # KOSPI / KOSDAQ
    listed_date: Mapped[date] = mapped_column(Date, nullable=False)
    delisted_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    snapshot_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class Fundamental(Base):
    """Fundamental data from DART API for stocks."""

    __tablename__ = "fundamental"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(12), index=True, nullable=False)
    date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    roe: Mapped[float | None] = mapped_column(Float, nullable=True)
    eps: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    debt_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    fcf: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    per: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class NewsArticle(Base):
    """News articles collected for stock analysis."""

    __tablename__ = "news_article"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(12), index=True, nullable=False)
    date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(60), nullable=False, server_default="naver")
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class NewsLabel(Base):
    """LLM-assigned sentiment labels for news articles."""

    __tablename__ = "news_label"

    id: Mapped[int] = mapped_column(primary_key=True)
    article_id: Mapped[int] = mapped_column(
        BigInteger, index=True, nullable=False
    )
    code: Mapped[str] = mapped_column(String(12), index=True, nullable=False)
    date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    label: Mapped[str] = mapped_column(String(10), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str] = mapped_column(String(60), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class FeatureDaily(Base):
    """Daily technical / fundamental features for backtesting."""

    __tablename__ = "feature_daily"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(12), index=True, nullable=False)
    date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    features: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class BacktestResult(Base):
    """Stored backtest results."""

    __tablename__ = "backtest_result"

    id: Mapped[int] = mapped_column(primary_key=True)
    strategy_name: Mapped[str] = mapped_column(String(120), nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class SignalDaily(Base):
    """페이퍼 트레이딩 일일 신호 기록 (ADR-031)."""

    __tablename__ = "signal_daily"
    __table_args__ = (
        UniqueConstraint(
            "strategy_id", "symbol", "signal_date",
            name="uq_signal_daily_strategy_symbol_date",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    strategy_id: Mapped[str] = mapped_column(String(60), index=True, nullable=False)
    symbol: Mapped[str] = mapped_column(String(12), index=True, nullable=False)
    signal_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    signal: Mapped[str] = mapped_column(String(20), nullable=False)
    signal_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    regime: Mapped[str | None] = mapped_column(String(20), nullable=True)
    bench_r20: Mapped[float | None] = mapped_column(Float, nullable=True)
    sym_r20: Mapped[float | None] = mapped_column(Float, nullable=True)
    sym_r5: Mapped[float | None] = mapped_column(Float, nullable=True)
    execution_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expected_entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    expected_exit_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class PaperTrade(Base):
    """페이퍼 포지션·청산 기록, MTM 갱신형 (ADR-031)."""

    __tablename__ = "paper_trade"
    __table_args__ = (
        UniqueConstraint(
            "strategy_id", "symbol", "signal_date",
            name="uq_paper_trade_strategy_symbol_date",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    strategy_id: Mapped[str] = mapped_column(String(60), index=True, nullable=False)
    symbol: Mapped[str] = mapped_column(String(12), index=True, nullable=False)
    signal_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    entry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expected_entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    market_open_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    quantity: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    expected_exit_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    exit_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    gross_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    buy_fee: Mapped[float | None] = mapped_column(Float, nullable=True)
    sell_fee: Mapped[float | None] = mapped_column(Float, nullable=True)
    tax: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    buy_slippage: Mapped[float | None] = mapped_column(Float, nullable=True)
    sell_slippage: Mapped[float | None] = mapped_column(Float, nullable=True)
    current_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    unrealized_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class MarketEvent(Base):
    """거시 충격 수기 기록 (ADR-031)."""

    __tablename__ = "market_event"
    __table_args__ = (
        UniqueConstraint("date", "title", name="uq_market_event_date_title"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    affected: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
