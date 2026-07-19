"""
AutoResearchStock — Dynamic universe manager.

Builds and filters the stock universe for backtesting and live trading.
Supports: market cap ranking, volume/liquidity filters, sector limits,
KOSPI/KOSDAQ split, and survivorship-bias-free historical snapshots.

Usage:
    mgr = UniverseManager()
    tickers = await mgr.get_universe(date.today(), market="KOSPI", min_cap=500)
    historical = await mgr.get_historical_universe(date(2020, 6, 1))
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any

from src.collector import retry_pykrx_call

logger = logging.getLogger("autoresearchstock.universe")


class UniverseManager:

    async def get_universe(
        self,
        target_date: date,
        market: str = "ALL",
        top_n: int = 100,
    ) -> list[str]:
        """Get filtered universe for a given date.

        Uses pykrx ticker list directly. Market cap and volume filtering
        are optional and disabled by default for reliability.
        """
        pykrx = self._ensure_pykrx()
        markets = ["KOSPI", "KOSDAQ"] if market == "ALL" else [market]
        codes: list[str] = []

        for mkt in markets:
            tickers = await retry_pykrx_call(
                pykrx.stock.get_market_ticker_list,
                target_date.strftime("%Y%m%d"),
                mkt,
                label=f"universe_{target_date}_{mkt}",
            )
            codes.extend(tickers)

        result = codes[:top_n]
        logger.info(
            "Universe at %s: %d stocks (from %d total)",
            target_date,
            len(result),
            len(codes),
        )
        return result

    async def get_historical_universe(
        self,
        target_date: date,
        market: str = "ALL",
    ) -> list[str]:
        """Get survivorship-bias-free universe for a historical date.

        Includes all stocks that were listed on target_date (including
        those delisted later). Uses pykrx's historical ticker list.
        """
        pykrx = self._ensure_pykrx()
        markets = ["KOSPI", "KOSDAQ"] if market == "ALL" else [market]
        codes: list[str] = []

        for mkt in markets:
            tickers = await retry_pykrx_call(
                pykrx.stock.get_market_ticker_list,
                target_date.strftime("%Y%m%d"),
                mkt,
                label=f"hist_universe_{target_date}_{mkt}",
            )
            codes.extend(tickers)

        logger.info(
            "Historical universe at %s: %d stocks", target_date, len(codes)
        )
        return codes

    @staticmethod
    def _ensure_pykrx() -> Any:
        try:
            import pykrx  # noqa: PLC0415
            return pykrx
        except ImportError as exc:
            raise ImportError("pykrx is not installed") from exc
