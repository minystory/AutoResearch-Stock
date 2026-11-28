"""OHLCV 서버 기반 가격 캐시 갱신 (KRX 차단 시 대체 경로).

KRX MDC 계열(`get_market_trading_value*`, `get_market_cap` 등)이 차단·파손된
상황에서도 일봉 OHLCV는 OHLCV 서버(FDR/브로커 폴백 내장)에서 조달한다.
수급(외국인·기관 순매수)은 서버에 엔드포인트가 없으므로 본 모듈의 범위가
아니다. 네트워크 호출은 주입된 `fetch` 로만 수행하며, 토큰은 환경변수에서
읽는다(코드·로그에 값을 남기지 않는다).
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pandas as pd

TOKEN_ENV = "OHLCV_MCP_TOKEN"
MARKET = "stock"
EXCHANGE = "krx"
TIMEZONE = "Asia/Seoul"
PRICE_COLUMNS = ("open", "high", "low", "close", "volume")

# transport 시그니처: (server_symbol, start_iso, end_iso) -> candle rows
FetchCandles = Callable[[str, str, str], list[dict[str, Any]]]


def server_symbol(code: str) -> str:
    """종목 코드를 OHLCV 서버 심볼로 변환한다."""
    normalized = code.strip().upper()
    if not normalized or not normalized.isalnum():
        raise ValueError(f"invalid code: {code!r}")
    return f"{MARKET}:{EXCHANGE}:{normalized}@{TIMEZONE}"


def require_token() -> str:
    """서버 토큰을 환경변수에서 읽는다. 없으면 안내와 함께 실패한다."""
    token = os.environ.get(TOKEN_ENV)
    if not token:
        raise RuntimeError(f"{TOKEN_ENV} is not set; OHLCV 서버 호출 전에 환경변수로 주입하시오")
    return token


def normalize_server_candles(rows: Sequence[dict[str, Any]]) -> pd.DataFrame:
    """서버 캔들 응답을 pkl 캐시 스키마로 정규화한다."""
    frame = pd.DataFrame(rows)
    missing = [c for c in (*PRICE_COLUMNS, "timestamp") if c not in frame.columns]
    if missing:
        raise ValueError(f"server candles missing columns: {missing}")
    index = pd.DatetimeIndex(pd.to_datetime(frame["timestamp"], utc=True))
    out = pd.DataFrame(
        {c: pd.to_numeric(frame[c], errors="raise").astype(float).values for c in PRICE_COLUMNS},
        index=index,
    )
    return out.sort_index()


def refresh_cache_from_server(
    codes: Sequence[str],
    start: str,
    end: str,
    cache_dir: str,
    *,
    fetch: FetchCandles,
) -> dict[str, int]:
    """서버에서 일봉을 받아 pkl 캐시에 기록한다. 종목별 봉 수를 돌려준다."""
    if start > end:
        raise ValueError(f"invalid range: {start}..{end}")
    out_dir = Path(cache_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, int] = {}
    for code in codes:
        frame = normalize_server_candles(fetch(server_symbol(code), start, end))
        frame.to_pickle(out_dir / f"{code}.pkl")
        summary[code] = len(frame)
    return summary
