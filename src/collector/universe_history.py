"""
AutoResearchStock — KRX universe history collector.

Builds and queries the HistoricalUniverse table to prevent survivorship bias.
A stock is "in universe" at date D if it was listed before or on D
and (if delisted) delisted after D.

Usage:
    collector = UniverseHistoryCollector(session_maker)
    await collector.build_snapshot()
    universe = await collector.get_universe_at_date(date(2020, 6, 1))
"""
from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.collector import retry_pykrx_call
from src.database.models import HistoricalUniverse

logger = logging.getLogger("autoresearchstock.collector.universe")


class UniverseBuildError(RuntimeError):
    """Raised when the universe snapshot build fails."""


class UniverseHistoryCollector:
    """Builds and queries the historical stock universe to prevent survivorship bias."""

    def __init__(self, session_maker: async_sessionmaker[AsyncSession]) -> None:
        self._session_maker = session_maker

    async def build_snapshot(self) -> int:
        """Fetch currently listed + delisted tickers and insert new records.

        Skips (code, snapshot_date) combinations already present in the DB.
        Returns the number of new records inserted.
        """
        return await self.build_snapshot_for_date(datetime.now(UTC).date())

    async def build_snapshot_for_date(self, target: date) -> int:
        """특정 과거 기준일(target)의 스냅샷을 적재한다.

        ``build_snapshot()``과 동일한 수집 규칙을 쓰되 기준일만 바꾼다.
        일별 시가총액 스냅샷 누적 적재의 진입점이다.
        """
        today = target
        existing_keys = await self._existing_keys_for_today(today)
        pykrx = self._ensure_pykrx()
        tickers_seen: set[str] = set()
        inserted = 0

        async with self._session_maker() as session:
            for market in ("KOSPI", "KOSDAQ"):
                market_tickers: list[str] = await retry_pykrx_call(
                    pykrx.stock.get_market_ticker_list,
                    market,
                    label=f"ticker_list_{market}",
                )
                for ticker in market_tickers:
                    if ticker in tickers_seen:
                        continue
                    tickers_seen.add(ticker)
                    if (ticker, today) in existing_keys:
                        continue

                    name = await retry_pykrx_call(
                        pykrx.stock.get_market_ticker_name,
                        ticker,
                        label=f"name_{ticker}",
                    )
                    session.add(
                        HistoricalUniverse(
                            code=ticker,
                            name=name,
                            market=market,
                            listed_date=today,
                            delisted_date=None,
                            snapshot_date=today,
                        )
                    )
                    inserted += 1

            for market in ("KOSPI", "KOSDAQ"):
                delisted: list[str] = await retry_pykrx_call(
                    pykrx.stock.get_market_delisting_list,
                    market,
                    label=f"delist_{market}",
                )
                for ticker in delisted:
                    if ticker in tickers_seen:
                        continue
                    tickers_seen.add(ticker)
                    if (ticker, today) in existing_keys:
                        continue

                    name = await retry_pykrx_call(
                        pykrx.stock.get_market_ticker_name,
                        ticker,
                        label=f"name_delist_{ticker}",
                    )
                    session.add(
                        HistoricalUniverse(
                            code=ticker,
                            name=name,
                            market=market,
                            listed_date=today,
                            delisted_date=today,
                            snapshot_date=today,
                        )
                    )
                    inserted += 1

            await session.commit()

        logger.info(
            "Universe snapshot: %d new records (%d unique tickers)",
            inserted,
            len(tickers_seen),
        )
        return inserted

    async def get_universe_at_date(self, target: date) -> list[HistoricalUniverse]:
        """Return all tickers that were listed at the given date.

        A ticker is in universe at date D iff:
          listed_date <= D AND (delisted_date IS NULL OR delisted_date > D)
        """
        async with self._session_maker() as session:
            result = await session.execute(
                select(HistoricalUniverse).where(
                    HistoricalUniverse.listed_date <= target,
                    (HistoricalUniverse.delisted_date.is_(None))
                    | (HistoricalUniverse.delisted_date > target),
                )
            )
            rows = list(result.scalars().all())
        logger.debug("Universe at %s: %d tickers", target.isoformat(), len(rows))
        return rows

    # ── helpers ────────────────────────────────────────────────────

    async def _existing_keys_for_today(self, today: date) -> set[tuple[str, date]]:
        """Return set of (code, snapshot_date) for records already stored today."""
        keys: set[tuple[str, date]] = set()
        async with self._session_maker() as session:
            result = await session.execute(
                select(HistoricalUniverse.code, HistoricalUniverse.snapshot_date).where(
                    HistoricalUniverse.snapshot_date == today
                )
            )
            for row in result:
                keys.add((row.code, row.snapshot_date))
        return keys

    # ── pykrx helpers ──────────────────────────────────────────────

    @staticmethod
    def _ensure_pykrx() -> Any:
        """Lazy-import pykrx so missing dependency is a runtime error."""
        try:
            import pykrx  # noqa: PLC0415  # lazy import

            return pykrx
        except ImportError as exc:
            raise UniverseBuildError(
                "pykrx is not installed. Run: uv add pykrx"
            ) from exc
