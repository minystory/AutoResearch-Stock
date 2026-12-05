"""
AutoResearchStock — pykrx-based daily OHLCV price collector.

Collects KOSPI/KOSDAQ daily price data into the price_daily table.
Designed for backfill (5 years) and daily incremental updates.

Usage:
    collector = PriceCollector(session_maker)
    await collector.backfill(start=date(2020,1,1), end=date(2024,12,31))
    await collector.collect_recent(days=5)
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

import anyio
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.collector import KRX_GATE
from src.collector.krx_gate import KrxBlockedError, is_block_error
from src.database.models import PriceDaily

logger = logging.getLogger("autoresearchstock.collector.price")


class PykrxNotInstalledError(RuntimeError):
    """Raised when pykrx is not installed."""


@dataclass(frozen=True, slots=True)
class PriceRow:
    """A single daily OHLCV record from pykrx."""

    code: str
    date: date
    open_price: int
    high_price: int
    low_price: int
    close_price: int
    volume: int
    trade_amount: int = 0


def is_suspended_bar(open_price: int, high_price: int, low_price: int) -> bool:
    """일봉이 거래정지·결측 봉인지 판정한다 (시가·고가·저가 중 하나라도 0 이하)."""
    return min(open_price, high_price, low_price) <= 0


@dataclass(frozen=True, slots=True)
class CollectResult:
    """Result summary for a collection run."""

    total_tickers: int = 0
    success_count: int = 0
    fail_count: int = 0
    total_rows: int = 0
    errors: tuple[str, ...] = field(default_factory=tuple)


class PriceCollector:
    """Collects daily OHLCV data from pykrx and stores in PostgreSQL."""

    def __init__(self, session_maker: async_sessionmaker[AsyncSession]) -> None:
        self._session_maker = session_maker

    async def backfill(self, start: date, end: date) -> CollectResult:
        """Backfill price data for all KOSPI/KOSDAQ tickers between start and end."""
        pykrx = self._ensure_pykrx()

        total_tickers = 0
        success_count = 0
        fail_count = 0
        total_rows = 0
        error_list: list[str] = []

        markets = ["KOSPI", "KOSDAQ"]

        for market in markets:
            tickers = await anyio.to_thread.run_sync(pykrx.stock.get_market_ticker_list, market)
            for ticker in tickers:
                total_tickers += 1
                await KRX_GATE.acquire()
                try:
                    rows = await self._fetch_ticker_with_retry(pykrx, ticker, start, end)
                    if not rows:
                        continue
                    await self._upsert_rows(rows)
                    success_count += 1
                    total_rows += len(rows)
                except Exception as exc:
                    fail_count += 1
                    msg = f"[{market}] {ticker}: {exc}"
                    error_list.append(msg)
                    logger.warning("Failed to collect %s: %s", ticker, exc)

        result = CollectResult(
            total_tickers=total_tickers,
            success_count=success_count,
            fail_count=fail_count,
            total_rows=total_rows,
            errors=tuple(error_list),
        )
        logger.info(
            "Backfill done: %d/%d ok, %d rows, %d errors",
            result.success_count,
            result.total_tickers,
            result.total_rows,
            result.fail_count,
        )
        return result

    async def _fetch_ticker_with_retry(
        self,
        pykrx_module: Any,
        ticker: str,
        start: date,
        end: date,
    ) -> list[PriceRow]:
        """_fetch_ticker_async 호출을 재시도 로직으로 감싼다."""
        max_retries = 3
        for attempt in range(max_retries):
            try:
                return await self._fetch_ticker_async(pykrx_module, ticker, start, end)
            except KrxBlockedError:
                raise
            except Exception as exc:
                if is_block_error(exc):
                    KRX_GATE.record_block()
                    raise KrxBlockedError(str(exc)) from exc
                if attempt < max_retries - 1:
                    wait = 1.0 * (2.0**attempt)
                    logger.warning(
                        "KRX fetch failed for %s (attempt %d/%d, retry in %.1fs): %s",
                        ticker,
                        attempt + 1,
                        max_retries,
                        wait,
                        exc,
                    )
                    await asyncio.sleep(wait)
                else:
                    logger.warning(
                        "KRX fetch failed for %s (attempt %d/%d, giving up): %s",
                        ticker,
                        attempt + 1,
                        max_retries,
                        exc,
                    )
                    raise
        return []  # unreachable

    async def collect_recent(self, days: int = 5) -> CollectResult:
        """Collect recent `days` of data for all tickers (daily update)."""
        end = datetime.now(UTC).date()
        start = end - timedelta(days=days)
        return await self.backfill(start, end)

    # ── pykrx helpers ──────────────────────────────────────────────

    @staticmethod
    def _ensure_pykrx() -> Any:
        """Lazy-import pykrx so missing dependency is a runtime error, not import error."""
        try:
            import pykrx  # noqa: PLC0415  # lazy import: only imported when needed

            return pykrx
        except ImportError as exc:
            raise PykrxNotInstalledError("pykrx is not installed. Run: uv add pykrx") from exc

    @staticmethod
    def _fetch_ticker_sync(
        pykrx_module: Any, ticker: str, start: date, end: date
    ) -> list[PriceRow]:
        """Synchronous pykrx call — runs in a thread to avoid blocking the event loop."""
        df = pykrx_module.stock.get_market_ohlcv_by_date(
            start.strftime("%Y%m%d"),
            end.strftime("%Y%m%d"),
            ticker,
        )
        if df is None or df.empty:
            return []

        rows: list[PriceRow] = []
        for idx, row in df.iterrows():
            row_date = idx
            if hasattr(idx, "to_pydatetime"):
                row_date = idx.to_pydatetime().date()

            open_price = int(row["시가"])
            high_price = int(row["고가"])
            low_price = int(row["저가"])
            # 거래정지·결측 봉은 저장하지 않는다 (TR/ATR·RVOL·VCP 오염 방지)
            if is_suspended_bar(open_price, high_price, low_price):
                continue

            rows.append(
                PriceRow(
                    code=ticker,
                    date=row_date,
                    open_price=open_price,
                    high_price=high_price,
                    low_price=low_price,
                    close_price=int(row["종가"]),
                    volume=int(row["거래량"]),
                    trade_amount=int(row.get("거래대금", 0)),
                )
            )
        return rows

    async def _fetch_ticker_async(
        self, pykrx_module: Any, ticker: str, start: date, end: date
    ) -> list[PriceRow]:
        """Fetch ticker data in a thread to avoid blocking the async loop."""
        return await anyio.to_thread.run_sync(
            self._fetch_ticker_sync, pykrx_module, ticker, start, end
        )

    # ── PostgreSQL upsert ──────────────────────────────────────────

    async def _upsert_rows(self, rows: list[PriceRow]) -> None:
        """Bulk upsert PriceRow list into price_daily (ON CONFLICT skip)."""
        if not rows:
            return
        async with self._session_maker() as session:
            stmt = pg_insert(PriceDaily).values(
                [
                    {
                        "code": r.code,
                        "date": r.date,
                        "open_price": r.open_price,
                        "high_price": r.high_price,
                        "low_price": r.low_price,
                        "close_price": r.close_price,
                        "volume": r.volume,
                        "trade_amount": r.trade_amount,
                    }
                    for r in rows
                ]
            )
            await session.execute(stmt.on_conflict_do_nothing())
            await session.commit()
