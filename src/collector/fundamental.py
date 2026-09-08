"""
AutoResearchStock — DART (Data Analysis, Retrieval and Transfer) fundamental data collector.

Fetches financial metrics (ROE, EPS, debt ratio, FCF, PER) for KOSPI/KOSDAQ
stocks via the DART OpenAPI and stores them in the fundamental table.

Usage:
    collector = FundamentalCollector(session_maker, dart_api_key)
    await collector.collect_for_code("005930", year=2024)
    await collector.collect_all(year=2024)
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any

import anyio
import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.database.models import Fundamental

logger = logging.getLogger("autoresearchstock.collector.fundamental")

DART_API_BASE = "https://opendart.fss.or.kr/api"


class DartApiError(RuntimeError):
    """Raised when the DART API returns an error."""


class FundamentalCollector:
    """Collects fundamental financial data from DART OpenAPI."""

    def __init__(
        self,
        session_maker: async_sessionmaker[AsyncSession],
        api_key: str,
    ) -> None:
        self._session_maker = session_maker
        self._api_key = api_key
        self._http = httpx.AsyncClient(timeout=20.0)

    async def collect_for_code(
        self,
        code: str,
        year: int,
        report_code: str = "11011",
    ) -> Fundamental | None:
        """Fetch fundamental data for one ticker for a given fiscal year.

        Args:
            code: Stock ticker (e.g. "005930")
            year: Fiscal year (e.g. 2024)
            report_code: DART report code (11011=연결, 11012=별도)

        Returns:
            Fundamental record if data was found, None otherwise.
        """
        existing = await self._find_existing(code, year)
        if existing is not None:
            return existing

        try:
            raw = await self._fetch_finance_json(code, year, report_code)
        except DartApiError:
            return None

        parsed = self._parse_finance_json(raw, code, year)
        if parsed is None:
            return None

        return await self._store(parsed)

    async def collect_all(
        self,
        year: int,
        report_code: str = "11011",
        max_concurrent: int = 10,
    ) -> int:
        """Collect fundamental data for all KOSPI/KOSDAQ tickers.

        Returns total new records stored.
        """
        pykrx = self._ensure_pykrx()
        all_tickers: list[str] = []
        for market in ("KOSPI", "KOSDAQ"):
            tickers = await anyio.to_thread.run_sync(
                pykrx.stock.get_market_ticker_list, market
            )
            all_tickers.extend(tickers)

        total = 0
        semaphore = anyio.Semaphore(max_concurrent)

        async def collect_one(ticker: str) -> None:
            nonlocal total
            async with semaphore:
                result = await self.collect_for_code(ticker, year, report_code)
                if result is not None:
                    total += 1

        async with anyio.create_task_group() as tg:
            for ticker in all_tickers:
                tg.start_soon(collect_one, ticker)

        logger.info("Collected fundamental data for %d/%d tickers", total, len(all_tickers))
        return total

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._http.aclose()

    # ── DART API ────────────────────────────────────────────────────

    async def _fetch_finance_json(
        self, code: str, year: int, report_code: str
    ) -> dict[str, Any]:
        """Call DART API fnancStat API and return the JSON response."""
        params = {
            "crtfc_key": self._api_key,
            "corp_code": code,
            "bsns_year": str(year),
            "reprt_code": report_code,
        }
        try:
            resp = await self._http.get(
                f"{DART_API_BASE}/fnancStat.json", params=params
            )
            resp.raise_for_status()
            data: dict[str, Any] = resp.json()
        except httpx.HTTPError as exc:
            raise DartApiError(f"DART API request failed for {code}: {exc}") from exc
        except ValueError as exc:
            raise DartApiError(f"DART API returned non-JSON for {code}: {exc}") from exc

        if data.get("status") == "013":
            raise DartApiError(f"DART API key is not registered: {data.get('message', '')}")
        if data.get("status") != "000":
            logger.warning("DART API warning for %s: %s", code, data.get("message", ""))
            return {}

        return data

    @staticmethod
    def _extract_value(list_field: list[dict[str, Any]], label: str) -> float | None:
        """Extract a named financial value from a DART list-of-dict response.

        Returns the numeric value as a float. Integer fields (EPS, FCF) will
        have their exact value preserved (1000.0 → 1000).
        """
        labels: dict[str, tuple[str, ...]] = {
            "roe": ("ROE", "자기자본이익률"),
            "eps": ("EPS", "주당순이익"),
            "debt_ratio": ("부채비율",),
            "fcf": ("영업활동현금흐름", "FCF"),
            "per": ("PER", "주가수익비율"),
        }
        alternatives = labels.get(label, (label,))
        for item in list_field:
            name = (item.get("nm") or item.get("_name") or "").strip()
            if name in alternatives:
                val_str = (item.get("value") or item.get("val") or "").strip()
                val_str = val_str.replace(",", "").replace(" ", "")
                if val_str and val_str != "N/A":
                    try:
                        return float(val_str)
                    except ValueError:
                        return None
        return None

    @staticmethod
    def _parse_finance_json(
        raw: dict[str, Any], code: str, year: int
    ) -> dict[str, Any] | None:
        """Transform a DART API response into a Fundamental record dict."""
        if not raw:
            return None

        list_field = raw.get("list", [])
        if not list_field:
            return None

        roe = FundamentalCollector._extract_value(list_field, "roe")
        eps = FundamentalCollector._extract_value(list_field, "eps")
        debt_ratio = FundamentalCollector._extract_value(list_field, "debt_ratio")
        fcf = FundamentalCollector._extract_value(list_field, "fcf")
        per_val = FundamentalCollector._extract_value(list_field, "per")

        report_date = date(year, 12, 31)

        return {
            "code": code,
            "date": report_date,
            "roe": roe / 100.0 if roe is not None else None,
            "eps": int(eps) if eps is not None else None,
            "debt_ratio": debt_ratio,
            "fcf": int(fcf) if fcf is not None else None,
            "per": per_val,
        }

    # ── DB helpers ──────────────────────────────────────────────────

    async def _find_existing(self, code: str, year: int) -> Fundamental | None:
        """Check if fundamental data for (code, year) already exists."""
        async with self._session_maker() as session:
            result = await session.execute(
                select(Fundamental).where(
                    Fundamental.code == code,
                    Fundamental.date == date(year, 12, 31),
                )
            )
            return result.scalar_one_or_none()

    async def _store(self, data: dict[str, Any]) -> Fundamental:
        """Insert a new Fundamental record."""
        async with self._session_maker() as session:
            record = Fundamental(
                code=data["code"],
                date=data["date"],
                roe=data["roe"],
                eps=data["eps"],
                debt_ratio=data["debt_ratio"],
                fcf=data["fcf"],
                per=data["per"],
            )
            session.add(record)
            await session.commit()
            await session.refresh(record)
            return record

    @staticmethod
    def _ensure_pykrx() -> Any:
        """Lazy-import pykrx."""
        try:
            import pykrx  # noqa: PLC0415

            return pykrx
        except ImportError as exc:
            raise ImportError("pykrx is not installed") from exc
