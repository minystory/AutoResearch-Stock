"""OHLCV_DB 기반 KRX 전 보통주 인과적 breadth_60 집계 유틸리티 (P0-A)."""

from __future__ import annotations

import contextlib
import logging
import os
from collections.abc import Callable
from collections.abc import Set as AbstractSet
from datetime import date, timedelta
from typing import Any

import pandas as pd

logger = logging.getLogger(__name__)

_DEFAULT_MA_WINDOW = 60
_DEFAULT_WARMUP_DAYS = 140


def _to_ohlcv_key(symbol: str) -> str:
    return f"stock:krx:{symbol.strip().upper()}@Asia/Seoul"


def _connect_ohlcv_db() -> Any:
    """환경변수 기반 OHLCV_DB 연결 (비밀번호 미설정 시 즉시 None 처리, 값 출력 금지)."""
    password = os.environ.get("OHLCV_DB_PASSWORD")
    if not password:
        raise RuntimeError("OHLCV_DB_PASSWORD is not set")
    import psycopg  # noqa: PLC0415

    return psycopg.connect(
        host=os.environ.get("OHLCV_DB_HOST", "127.0.0.1"),
        port=int(os.environ.get("OHLCV_DB_PORT", "5432")),
        dbname=os.environ.get("OHLCV_DB_NAME", "ohlcv"),
        user=os.environ.get("OHLCV_DB_USER", "ohlcv"),
        password=password,
        connect_timeout=10,
    )


def build_full_market_breadth60_sql(
    *,
    start_date: date,
    end_date: date,
    exclude_symbols: AbstractSet[str] = frozenset(),
    ma_window: int = _DEFAULT_MA_WINDOW,
) -> tuple[str, tuple[object, ...]]:
    """KRX 전 보통주(끝자리 0)·비-ETF·확정봉(KST 15:35+) 기준 breadth_60 SQL을 생성한다."""
    if ma_window < 1:
        raise ValueError(f"ma_window must be >= 1, got {ma_window}")
    excluded_keys = sorted(_to_ohlcv_key(sym) for sym in exclude_symbols if sym.strip())
    preceding = ma_window - 1
    query = (
        "WITH sym AS ("
        " SELECT symbol FROM symbols"
        " WHERE exchange = 'krx'"
        " AND native_symbol ~ '^[0-9]{5}0$'"
        " AND COALESCE(instrument_type, 'stock') <> 'etf'"
        " AND NOT (symbol = ANY(%s))"
        "), bars AS ("
        " SELECT o.symbol,"
        " (o.ts AT TIME ZONE 'Asia/Seoul')::date AS d,"
        " o.close,"
        f" AVG(o.close) OVER (PARTITION BY o.symbol ORDER BY o.ts"
        f" ROWS BETWEEN {preceding} PRECEDING AND CURRENT ROW) AS ma60,"
        f" COUNT(o.close) OVER (PARTITION BY o.symbol ORDER BY o.ts"
        f" ROWS BETWEEN {preceding} PRECEDING AND CURRENT ROW) AS n60"
        " FROM ohlcv o"
        " JOIN sym s ON s.symbol = o.symbol"
        " WHERE o.timeframe = '1d'"
        " AND o.ts >= %s::timestamptz"
        " AND o.ts < (%s::date + INTERVAL '1 day')::timestamptz"
        " AND o.close > 0"
        " AND o.fetched_at >= (((o.ts AT TIME ZONE 'Asia/Seoul')::date::timestamp"
        " + interval '15 hours 35 minutes') AT TIME ZONE 'Asia/Seoul')"
        ") SELECT d,"
        " AVG(CASE WHEN close > ma60 THEN 1.0 ELSE 0.0 END) AS breadth_60,"
        " COUNT(*) AS valid_cnt"
        f" FROM bars WHERE n60 = {ma_window}"
        " GROUP BY d ORDER BY d"
    )
    return query, (excluded_keys, start_date.isoformat(), end_date.isoformat())


def fetch_full_market_breadth60(  # noqa: PLR0913
    as_of: date,
    index: pd.DatetimeIndex,
    *,
    exclude_symbols: AbstractSet[str] = frozenset(),
    conn_factory: Callable[[], Any] | None = None,
    ma_window: int = _DEFAULT_MA_WINDOW,
    warmup_days: int = _DEFAULT_WARMUP_DAYS,
) -> pd.Series | None:
    """OHLCV_DB에서 전 보통주 인과적 breadth_60을 조회해 index에 정렬한다."""
    if len(index) == 0:
        return None
    norm_idx = pd.DatetimeIndex(pd.to_datetime(index).tz_localize(None).normalize())
    start_date = pd.Timestamp(norm_idx.min()).date() - timedelta(days=max(0, warmup_days))
    sql, params = build_full_market_breadth60_sql(
        start_date=start_date,
        end_date=as_of,
        exclude_symbols=exclude_symbols,
        ma_window=ma_window,
    )
    connect = _connect_ohlcv_db if conn_factory is None else conn_factory
    conn: Any = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
    except Exception as exc:
        logger.warning(
            "Full-market breadth_60 query failed (%s); caller will fall back to local cache",
            type(exc).__name__,
        )
        return None
    finally:
        if conn is not None:
            with contextlib.suppress(Exception):
                conn.close()

    if not rows:
        logger.warning("Full-market breadth_60 query returned 0 rows up to %s", as_of)
        return None
    dates = pd.DatetimeIndex([pd.Timestamp(r[0]).normalize() for r in rows])
    values = [float(r[1]) for r in rows]
    series = pd.Series(values, index=dates, dtype=float)
    series = series.loc[~series.index.duplicated(keep="last")].sort_index()
    return series.reindex(norm_idx)
