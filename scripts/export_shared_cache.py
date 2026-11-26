"""공유 PostgreSQL OHLCV 캐시를 백테스트용 pkl로 내보낸다.

출력 스키마는 기존 파이프라인과 동일하다: 종목코드.pkl,
DatetimeIndex + open/high/low/close/volume 컬럼.
DB 비밀번호는 환경 변수(OHLCV_DB_PASSWORD)로만 전달한다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pandas as pd

SYMBOL_PARTS_MIN = 3
KRX_CODE_LEN = 6

try:
    import psycopg
except ImportError:  # pragma: no cover - 실행 환경 의존
    psycopg = None  # type: ignore[assignment]


def strip_symbol(key: str) -> str:
    """'stock:krx:005930@Asia/Seoul' -> '005930'."""
    parts = key.split(":")
    if len(parts) < SYMBOL_PARTS_MIN:
        raise ValueError(f"unknown symbol key: {key}")
    code = parts[-1].split("@")[0]
    if not (len(code) == KRX_CODE_LEN and code.isdigit()):
        raise ValueError(f"unknown symbol key: {key}")
    return code


def normalize_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """DB 행을 백테스트용 OHLCV 프레임으로 정규화한다.

    DB 시각(KST 자정 = 전날 15:00 UTC)을 KST 자정 naive로 맞춘다.
    기존 pykrx 캐시와 동일한 자정 기준 인덱스를 유지하기 위함이다.
    """
    stamps = pd.to_datetime(frame["ts"])
    if stamps.dt.tz is None:
        days = stamps.dt.normalize()
    else:
        days = stamps.dt.tz_convert("Asia/Seoul").dt.normalize().dt.tz_localize(None)
    out = pd.DataFrame(
        {
            "open": pd.to_numeric(frame["open"].to_numpy(), errors="coerce"),
            "high": pd.to_numeric(frame["high"].to_numpy(), errors="coerce"),
            "low": pd.to_numeric(frame["low"].to_numpy(), errors="coerce"),
            "close": pd.to_numeric(frame["close"].to_numpy(), errors="coerce"),
            "volume": pd.to_numeric(frame["volume"].to_numpy(), errors="coerce"),
        },
        index=pd.DatetimeIndex(days),
    )
    return out.sort_index()


def _connect() -> Any:
    if psycopg is None:
        raise SystemExit("psycopg is required (pip install psycopg[binary])")
    return psycopg.connect(
        host=os.environ.get("OHLCV_DB_HOST", "127.0.0.1"),
        port=int(os.environ.get("OHLCV_DB_PORT", "5432")),
        dbname=os.environ.get("OHLCV_DB_NAME", "ohlcv"),
        user=os.environ.get("OHLCV_DB_USER", "ohlcv"),
        password=os.environ.get("OHLCV_DB_PASSWORD"),
        connect_timeout=10,
    )


def fetch_symbol(conn: Any, key: str, start: str, end: str) -> pd.DataFrame:
    """한 심볼의 일봉을 조회한다. 없으면 빈 프레임을 돌려준다."""
    query = (
        'SELECT ts, "open", high, low, close, volume FROM ohlcv '
        "WHERE symbol = %s AND timeframe = '1d' AND ts >= %s AND ts < %s "
        "ORDER BY ts"
    )
    with conn.cursor() as cur:
        cur.execute(query, (key, start, end))
        rows = cur.fetchall()
    return pd.DataFrame(
        rows, columns=["ts", "open", "high", "low", "close", "volume"]
    )


def export_shared_cache(
    out_dir: str,
    codes: Sequence[str],
    start: str,
    end: str,
) -> dict[str, object]:
    """DB에서 읽어 pkl로 저장하고 메타데이터를 돌려준다."""
    conn = _connect()
    try:
        manifest: dict[str, object] = {
            "start": start,
            "end": end,
            "symbols": [],
            "missing": [],
        }
        symbols: list[str] = []
        missing: list[str] = []
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        for code in codes:
            key = f"stock:krx:{code}@Asia/Seoul"
            frame = fetch_symbol(conn, key, start, end)
            if frame.empty:
                missing.append(code)
                continue
            normalized = normalize_frame(frame)
            if normalized.empty:
                missing.append(code)
                continue
            normalized.to_pickle(out_path / f"{code}.pkl")
            symbols.append(code)
        manifest["symbols"] = symbols
        manifest["missing"] = missing
        return manifest
    finally:
        conn.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--tickers", required=True, help="종목코드 JSON 배열")
    ap.add_argument("--start", default="2021-01-01")
    ap.add_argument("--end", default="2026-11-17")
    ap.add_argument("--manifest", default="")
    args = ap.parse_args()

    codes = json.loads(Path(args.tickers).read_text(encoding="utf-8"))
    manifest = export_shared_cache(args.out_dir, codes, args.start, args.end)
    summary = {
        key: (len(value) if isinstance(value, list) else value)
        for key, value in manifest.items()
    }
    sys.stdout.write(json.dumps(summary, ensure_ascii=False) + "\n")
    if args.manifest:
        Path(args.manifest).write_text(
            json.dumps(manifest, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    if manifest["missing"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
