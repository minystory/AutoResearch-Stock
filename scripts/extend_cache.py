"""가격 캐시 연장: 만료일 다음날부터 오늘까지 일봉만 추가 수집한다."""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from itertools import pairwise
from pathlib import Path

import pandas as pd

KST = timezone(timedelta(hours=9))
FETCH_TIMEOUT_SEC = 120


def find_trading_gap(dates: Sequence[str]) -> tuple[str, str] | None:
    """정렬된 날짜 문자열에서 첫 공백 구간을 반환한다. 없으면 None."""
    days = sorted(dates)
    for prev, nxt in pairwise(days):
        first = date.fromisoformat(prev)
        last = date.fromisoformat(nxt)
        if (last - first).days > 1:
            start = (first + timedelta(days=1)).isoformat()
            end = (last - timedelta(days=1)).isoformat()
            return (start, end)
    return None


COLUMN_MAP = {"시가": "open", "고가": "high", "저가": "low", "종가": "close", "거래량": "volume"}


def normalize_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """pykrx 한글 컬럼을 영어 OHLCV로 정규화한다."""
    renamed = frame.rename(columns=COLUMN_MAP)
    cols = ["open", "high", "low", "close", "volume"]
    missing = [col for col in cols if col not in renamed.columns]
    if missing:
        raise ValueError(f"missing OHLCV columns: {missing}")
    out = renamed.loc[:, ~renamed.columns.duplicated()].copy()
    return out[cols].apply(pd.to_numeric, errors="coerce")


def is_fresh_enough(last_date: str, today: str, max_lag_days: int = 7) -> bool:
    """ETF 최종 봉이 today 기준 max_lag_days 이내면 True."""
    return (date.fromisoformat(today) - date.fromisoformat(last_date)).days <= max_lag_days


def drop_bad_append(frame: pd.DataFrame) -> pd.DataFrame:
    """잘못 붙은 한글 컬럼 봉(영어 종가 NaN)을 제거한다."""
    frame = frame.drop(columns=[c for c in frame.columns if c in COLUMN_MAP])
    return frame[frame["open"].notna()]


def _fetch_window(ticker: str, start: str, end: str) -> pd.DataFrame | None:
    from pykrx import stock  # noqa: PLC0415 — 임포트 시 로그인 경고를 늦추기 위한 지연 로딩

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(stock.get_market_ohlcv, start, end, ticker)
            frame = future.result(timeout=FETCH_TIMEOUT_SEC)
    except Exception as exc:
        sys.stdout.write(f"  {ticker} fetch failed: {exc}\n")
        return None
    if frame is None or frame.empty:
        return None
    return frame


def extend_cache(cache_dir: str, etf_file: str, today: str) -> dict[str, object]:
    """캐시 만료일 다음날부터 today까지 추가 수집하고 결과를 기록한다."""
    tickers = sorted(path.stem for path in Path(cache_dir).glob("*.pkl"))
    failed: list[str] = []
    extended = 0
    for ticker in tickers:
        path = str(Path(cache_dir) / f"{ticker}.pkl")
        frame = drop_bad_append(pd.read_pickle(path))
        frame = normalize_frame(frame)
        last = frame.index.max().date().isoformat()
        start = (date.fromisoformat(last) + timedelta(days=1)).isoformat()
        if start > today:
            continue
        fresh = _fetch_window(
            ticker, start.replace("-", ""), today.replace("-", "")
        )
        if fresh is None or fresh.empty:
            failed.append(ticker)
            continue
        fresh = normalize_frame(fresh)
        frame = pd.concat([frame, fresh[~fresh.index.isin(frame.index)]])
        frame.to_pickle(path)
        extended += 1

    etf = drop_bad_append(pd.read_pickle(etf_file))
    etf = normalize_frame(etf)
    etf_last = etf.index.max().date().isoformat()
    etf_start = (date.fromisoformat(etf_last) + timedelta(days=1)).isoformat()
    if etf_start <= today:
        fresh_etf = _fetch_window(
            "102110", etf_start.replace("-", ""), today.replace("-", "")
        )
        if fresh_etf is None or fresh_etf.empty:
            failed.append("ETF:102110")
        else:
            fresh_etf = normalize_frame(fresh_etf)
            etf = pd.concat([etf, fresh_etf[~fresh_etf.index.isin(etf.index)]])
            etf.to_pickle(etf_file)

    etf_last = etf.index.max().date().isoformat()
    if not is_fresh_enough(etf_last, today):
        sys.stdout.write(f"  ETF cache stale: last={etf_last} today={today}\n")
        failed.append("ETF:stale")

    return {
        "extended_symbols": extended,
        "total_symbols": len(tickers),
        "failed": failed,
        "today": today,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache-dir", required=True)
    ap.add_argument("--etf-file", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--today", default=datetime.now(KST).date().isoformat())
    args = ap.parse_args()

    result = extend_cache(args.cache_dir, args.etf_file, args.today)
    Path(args.out).write_text(
        json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    sys.stdout.write(json.dumps(result, indent=1, ensure_ascii=False) + "\n")
    if result["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
