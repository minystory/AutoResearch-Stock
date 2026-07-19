"""
AutoResearchStock — Naver news crawler for stock analysis.

Collects news articles by company name search and stores them in the
news_article table for subsequent LLM labeling.

Usage:
    collector = NewsCollector(session_maker)
    articles = await collector.collect_for_code("005930", max_pages=3)
    await collector.collect_recent_for_all(days=3)
"""
from __future__ import annotations

import logging
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

import anyio
import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.database.models import NewsArticle

logger = logging.getLogger("autoresearchstock.collector.news")

NAVER_SEARCH_URL = "https://search.naver.com/search.naver"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)


class NewsFetchError(RuntimeError):
    """Raised when fetching news from Naver fails."""


class NewsCollector:
    """Collects news articles from Naver for stock tickers."""

    def __init__(self, session_maker: async_sessionmaker[AsyncSession]) -> None:
        self._session_maker = session_maker
        self._http = httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
            timeout=15.0,
        )

    async def collect_for_code(
        self,
        code: str,
        name: str | None = None,
        max_pages: int = 3,
        max_days_back: int = 30,
    ) -> list[NewsArticle]:
        """Search Naver news for a stock ticker and store results.

        Args:
            code: Stock ticker (e.g. "005930")
            name: Company name; fetched from pykrx if omitted
            max_pages: Number of search result pages to crawl
            max_days_back: Only collect articles published within this many days

        Returns:
            List of newly created NewsArticle records.
        """
        stock_name = name or await self._fetch_company_name(code)
        if not stock_name:
            logger.warning("No company name found for code %s", code)
            return []

        cutoff = datetime.now(UTC).date() - timedelta(days=max_days_back)
        new_articles: list[NewsArticle] = []

        for page in range(1, max_pages + 1):
            try:
                html = await self._fetch_search_page(stock_name, page)
                parsed = self._parse_search_results(html, code, cutoff)
                if not parsed:
                    break
                for article_data in parsed:
                    existing = await self._find_existing(article_data["url"])
                    if existing is not None:
                        continue
                    article = await self._store_article(article_data)
                    new_articles.append(article)
            except NewsFetchError:
                logger.warning("Failed to fetch page %d for %s", page, code)
                continue

        logger.info(
            "Collected %d new articles for %s (%s)",
            len(new_articles),
            code,
            stock_name,
        )
        return new_articles

    async def collect_recent_for_all(self, days: int = 3, max_pages: int = 1) -> int:
        """Collect recent news for all KOSPI/KOSDAQ tickers."""
        pykrx = self._ensure_pykrx()
        total = 0

        for market in ("KOSPI", "KOSDAQ"):
            tickers: list[str] = await anyio.to_thread.run_sync(
                pykrx.stock.get_market_ticker_list, market
            )
            for ticker in tickers:
                name = await anyio.to_thread.run_sync(
                    pykrx.stock.get_market_ticker_name, ticker
                )
                articles = await self.collect_for_code(
                    ticker, name=name, max_pages=max_pages, max_days_back=days
                )
                total += len(articles)

        return total

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._http.aclose()

    # ── HTTP helpers ───────────────────────────────────────────────

    async def _fetch_search_page(self, query: str, page: int = 1) -> str:
        """Fetch a Naver search result page for news."""
        params: dict[str, str] = {
            "where": "news",
            "query": query,
            "start": str((page - 1) * 10 + 1),
            "display": "10",
        }
        try:
            response = await self._http.get(NAVER_SEARCH_URL, params=params)
            response.raise_for_status()
            return response.text
        except httpx.HTTPError as exc:
            raise NewsFetchError(
                f"Naver search failed for {query!r} page {page}: {exc}"
            ) from exc

    @staticmethod
    def _parse_search_results(
        html: str, code: str, cutoff: date
    ) -> list[dict[str, Any]]:
        """Parse Naver search HTML into article metadata dicts.

        Returns only articles published on or after cutoff.
        """
        soup = BeautifulSoup(html, "html.parser")
        results: list[dict[str, Any]] = []

        for item in soup.select("div.news_wrap.api_ani_send"):
            title_tag = item.select_one("a.news_tit")
            if title_tag is None:
                continue
            title = title_tag.get_text(strip=True)
            url = title_tag.get("href", "")
            if not url or not title:
                continue

            date_tag = item.select_one("span.info")
            date_text = date_tag.get_text(strip=True) if date_tag else ""
            pub_date = _parse_naver_date(date_text)

            if pub_date is not None and pub_date < cutoff:
                continue

            body_tag = item.select_one("div.news_dsc")
            body = body_tag.get_text(strip=True) if body_tag else ""

            source_tag = item.select_one("a.info")
            source = source_tag.get_text(strip=True) if source_tag else "naver"

            results.append({
                "code": code,
                "title": title,
                "body": body,
                "url": url,
                "source": source,
                "date": pub_date or datetime.now(UTC).date(),
            })

        return results

    # ── DB helpers ──────────────────────────────────────────────────

    async def _find_existing(self, url: str) -> NewsArticle | None:
        """Check if an article with the same URL already exists."""
        async with self._session_maker() as session:
            result = await session.execute(
                select(NewsArticle).where(NewsArticle.url == url)
            )
            return result.scalar_one_or_none()

    async def _store_article(self, data: dict[str, Any]) -> NewsArticle:
        """Insert a new article record into the DB."""
        async with self._session_maker() as session:
            article = NewsArticle(
                code=data["code"],
                date=data["date"],
                title=data["title"],
                body=data["body"],
                source=data["source"],
                url=data["url"],
            )
            session.add(article)
            await session.commit()
            await session.refresh(article)
            return article

    # ── pykrx helpers ──────────────────────────────────────────────

    @staticmethod
    async def _fetch_company_name(code: str) -> str | None:
        """Look up a company name from its ticker via pykrx."""
        try:
            import pykrx  # noqa: PLC0415

            name = await anyio.to_thread.run_sync(
                pykrx.stock.get_market_ticker_name, code
            )
            return name if name else None
        except ImportError:
            logger.warning("pykrx not available for name lookup")
            return None
        except Exception as exc:
            logger.warning("Failed to fetch name for %s: %s", code, exc)
            return None

    @staticmethod
    def _ensure_pykrx() -> Any:
        """Lazy-import pykrx so missing dependency is a runtime error."""
        try:
            import pykrx  # noqa: PLC0415

            return pykrx
        except ImportError as exc:
            raise ImportError("pykrx is not installed") from exc


def _parse_naver_date(text: str) -> date | None:
    """Parse a Naver news date string into a date object.

    Handles formats like '2024.01.15', '1시간 전', '3일 전', '어제'.
    """
    text = text.strip()

    today = datetime.now(UTC).date()

    # Relative dates
    if text == "어제":
        return today - timedelta(days=1)
    m = re.match(r"(\d+)시간\s*전", text)
    if m:
        return today
    m = re.match(r"(\d+)일\s*전", text)
    if m:
        return today - timedelta(days=int(m.group(1)))
    m = re.match(r"(\d+)주\s*전", text)
    if m:
        return today - timedelta(weeks=int(m.group(1)))

    # Absolute date: 2024.01.15
    m = re.match(r"(\d{4})[./](\d{1,2})[./](\d{1,2})", text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass

    return None
