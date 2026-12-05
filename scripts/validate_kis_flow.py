"""KIS 종목별 일별 수급 수집 검증 CLI.

유동성 상위 종목을 골라 지정 기간의 외국인·기관 순매수 대금을 30일 윈도로
수집하고, 기존 `investor_flow` 캐시 규약으로 저장한다. KIS 토큰은 1분당
1회 제한이 있어 임시 파일에 캐시한다.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from collections.abc import Sequence
from datetime import date, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
from dotenv import load_dotenv

from src.collector.investor_flow import _cache_path
from src.collector.kis_flow import (
    DATE_COLUMN,
    normalize_kis_investor_rows,
)
from src.collector.kis_gate import KisBlockedError, KisCallGate

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

logger = logging.getLogger("autoresearchstock.kis")

KST = timezone(timedelta(hours=9))
PAPER_BASE = "https://openapivts.koreainvestment.com:29443"
TOKEN_CACHE = Path(r"C:\Users\jismm\AppData\Local\Temp\opencode\kis_token_cache.json")
WINDOW_DAYS = 30
DATE_TOKEN_LENGTH = 8
MAX_RETRIES = 3
HTTP_TOO_MANY_REQUESTS = 429
EXIT_OK = 0
EXIT_ERROR = 4

KIS_GATE = KisCallGate()


def _token() -> tuple[str, str]:
    """유효한 토큰과 appkey를 돌려준다(캐시 우선)."""
    appkey = os.environ.get("KIS_APP_KEY", "")
    appsecret = os.environ.get("KIS_APP_SECRET", "")
    if not appkey or not appsecret:
        raise RuntimeError("KIS_APP_KEY/KIS_APP_SECRET missing")
    if TOKEN_CACHE.exists():
        try:
            cached = json.loads(TOKEN_CACHE.read_text(encoding="utf-8"))
            if cached.get("appkey") == appkey and cached.get("expires_at", 0) > time.time() + 300:
                return str(cached["token"]), appkey
        except (OSError, ValueError, KeyError):
            pass
    for attempt in range(2):
        response = httpx.post(
            f"{PAPER_BASE}/oauth2/tokenP",
            json={"grant_type": "client_credentials", "appkey": appkey, "appsecret": appsecret},
            timeout=20.0,
        )
        payload = response.json()
        if payload.get("access_token"):
            TOKEN_CACHE.write_text(
                json.dumps(
                    {
                        "appkey": appkey,
                        "token": payload["access_token"],
                        "expires_at": time.time() + 23 * 3600,
                    }
                ),
                encoding="utf-8",
            )
            return str(payload["access_token"]), appkey
        if payload.get("error_code") == "EGW00133" and attempt == 0:
            logger.warning("token rate limited; waiting 65s")
            time.sleep(65)
            continue
        raise RuntimeError(f"token failed: {payload.get('error_code')}")
    raise RuntimeError("token failed")


async def _fetch_window(
    client: httpx.Client,
    token: str,
    appkey: str,
    ticker: str,
    anchor: date,
) -> list[dict[str, Any]]:
    """한 앵커 날짜의 30거래일 수급을 가져온다."""
    appsecret = os.environ.get("KIS_APP_SECRET", "")
    payload: dict[str, Any] = {}
    for _attempt in range(MAX_RETRIES):
        await KIS_GATE.acquire()
        response = client.get(
            f"{PAPER_BASE}/uapi/domestic-stock/v1/quotations/investor-trade-by-stock-daily",
            headers={
                "authorization": f"Bearer {token}",
                "appkey": appkey,
                "appsecret": appsecret,
                "tr_id": "FHPTJ04160001",
                "custtype": "P",
            },
            params={
                "FID_COND_MRKT_DIV_CODE": "J",
                "FID_INPUT_ISCD": ticker,
                "FID_INPUT_DATE_1": anchor.strftime("%Y%m%d"),
                "FID_ORG_ADJ_PRC": "",
                "FID_ETC_CLS_CODE": "",
            },
            timeout=30.0,
        )
        payload = response.json()
        message_code = payload.get("msg_cd")
        if response.status_code == HTTP_TOO_MANY_REQUESTS or message_code == "EGW00201":
            KIS_GATE.record_throttle()
            logger.warning("flow throttled ticker=%s anchor=%s", ticker, anchor)
            continue
        if message_code == "EGW00133":
            KIS_GATE.record_throttle(65.0)
            logger.warning("token throttle ticker=%s anchor=%s", ticker, anchor)
            continue
        if response.status_code in {401, 403} or message_code in {"EGW00103", "EGW00104"}:
            KIS_GATE.record_block()
            raise KisBlockedError(str(message_code))
        break
    if payload.get("rt_cd") != "0":
        logger.warning(
            "flow failed ticker=%s anchor=%s code=%s",
            ticker,
            anchor,
            payload.get("msg_cd"),
        )
        return []
    return list(payload.get("output2") or [])


async def _fetch_range(  # noqa: PLR0913 — 수집 입력 묶음
    client: httpx.Client,
    token: str,
    appkey: str,
    ticker: str,
    start: date,
    end: date,
) -> list[dict[str, Any]]:
    """`start`~`end`를 `WINDOW_DAYS` 윈도로 나눠 수집한다."""
    rows: dict[str, dict[str, Any]] = {}
    anchor = end
    while anchor >= start:
        window = await _fetch_window(client, token, appkey, ticker, anchor)
        for row in window:
            raw_date = str(row.get(DATE_COLUMN, ""))
            if len(raw_date) != DATE_TOKEN_LENGTH or not raw_date.isdigit():
                continue
            row_date = date(int(raw_date[:4]), int(raw_date[4:6]), int(raw_date[6:8]))
            if start <= row_date <= end:
                rows[raw_date] = row
        anchor -= timedelta(days=WINDOW_DAYS)
    return list(rows.values())


def _liquid_tickers(
    cache_dir: Path,
    *,
    end: date,
    limit: int,
) -> list[str]:
    """ADTV20 상위 종목코드를 고른다."""
    ranked: list[tuple[float, str]] = []
    for path in cache_dir.glob("*.pkl"):
        frame = pd.read_pickle(path)
        if frame.empty:
            continue
        recent = frame[frame.index <= pd.Timestamp(end)]
        if recent.empty or recent.index.max() < pd.Timestamp(end) - timedelta(days=30):
            continue
        traded = recent["close"].astype(float) * recent["volume"].astype(float)
        adtv = traded.rolling(20, min_periods=10).mean().iloc[-1]
        if pd.notna(adtv) and adtv > 0:
            ranked.append((float(adtv), path.stem))
    ranked.sort(reverse=True)
    return [code for _, code in ranked[:limit]]


def main(argv: Sequence[str] | None = None) -> None:
    """스크립트 진입점."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description="KIS 수급 수집 검증")
    parser.add_argument("--start", default="2026-01-01")
    parser.add_argument("--end", default="2026-12-02")
    parser.add_argument("--tickers", type=int, default=30)
    parser.add_argument(
        "--stock-data", type=Path, default=Path("data/shared_cache/krx_stocks_oos_v3")
    )
    parser.add_argument("--out-dir", type=Path, default=Path("data/flow_cache_validation"))
    args = parser.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    tickers = _liquid_tickers(args.stock_data, end=end, limit=args.tickers)
    logger.info("tickers=%d", len(tickers))

    try:
        token, appkey = _token()
    except RuntimeError as exc:
        logger.error("KIS auth failed: %s", exc)
        raise SystemExit(EXIT_ERROR) from exc

    success = 0
    empty = 0
    skipped = 0
    total_rows = 0
    start_tag = start.strftime("%Y%m%d")
    end_tag = end.strftime("%Y%m%d")
    with httpx.Client() as client:
        for index, ticker in enumerate(tickers, start=1):
            cache_path = _cache_path(str(args.out_dir), ticker, start_tag, end_tag)
            if cache_path.exists():
                skipped += 1
                continue
            rows = _fetch_range(client, token, appkey, ticker, start, end)
            frame = normalize_kis_investor_rows(rows)
            if frame.empty:
                empty += 1
                continue
            frame.to_pickle(cache_path)
            success += 1
            total_rows += len(frame)
            if index % 25 == 0:
                logger.info(
                    "progress=%d/%d success=%d skipped=%d rows=%d",
                    index,
                    len(tickers),
                    success,
                    skipped,
                    total_rows,
                )

    summary = {
        "tickers": len(tickers),
        "success": success,
        "empty": empty,
        "skipped": skipped,
        "rows": total_rows,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "out_dir": str(args.out_dir),
    }
    sys.stdout.write(json.dumps(summary, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
