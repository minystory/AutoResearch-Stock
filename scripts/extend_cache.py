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


def _prepend_older(frame: pd.DataFrame, older: pd.DataFrame) -> pd.DataFrame:
    """기존 구간과 겹치지 않는 과거 봉만 앞에 붙이고 정렬한다."""
    kept = older[~older.index.isin(frame.index)]
    return pd.concat([kept, frame]).sort_index()


def _fetch_backward(
    ticker: str, first: str, start_date: str
) -> pd.DataFrame | None:
    """최초 봉 이전 구간을 조회한다. 불필요하거나 빈 응답이면 None."""
    if first <= start_date:
        return None
    back_end = (date.fromisoformat(first) - timedelta(days=1)).isoformat()
    if back_end < start_date:
        return None
    older = _fetch_window(
        ticker, start_date.replace("-", ""), back_end.replace("-", "")
    )
    if older is None or older.empty:
        return None
    return normalize_frame(older)


def _extend_forward_one(
    path: str, ticker: str, frame: pd.DataFrame, today: str
) -> tuple[pd.DataFrame, bool, bool]:
    """만료일 다음날부터 today까지 덧붙인다. (프레임, 연장 여부, 실패 여부)."""
    last = frame.index.max().date().isoformat()
    start = (date.fromisoformat(last) + timedelta(days=1)).isoformat()
    if start > today:
        return frame, False, False
    fresh = _fetch_window(ticker, start.replace("-", ""), today.replace("-", ""))
    if fresh is None or fresh.empty:
        return frame, False, True
    fresh = normalize_frame(fresh)
    frame = pd.concat([frame, fresh[~fresh.index.isin(frame.index)]])
    frame.to_pickle(path)
    return frame, True, False


def _extend_backward_one(
    path: str, ticker: str, frame: pd.DataFrame, start_date: str | None
) -> tuple[pd.DataFrame, bool, bool]:
    """최초 봉 이전 구간을 앞에 붙인다. (프레임, 연장 여부, 스킵 여부)."""
    if start_date is None or frame.index.min().date().isoformat() <= start_date:
        return frame, False, False
    older = _fetch_backward(ticker, frame.index.min().date().isoformat(), start_date)
    if older is None:
        return frame, False, True
    frame = _prepend_older(frame, older)
    frame.to_pickle(path)
    return frame, True, False


def _extend_missing_ticker(
    cache_dir: str, ticker: str, start_date: str | None, today: str
) -> str | None:
    """캐시에 없는 종목을 start_date..today 전체 수집한다.

    이미 있으면 None, 저장되면 saved, 빈 응답이면 skipped,
    시작일 미지정이면 failed를 돌려준다.
    """
    path = str(Path(cache_dir) / f"{ticker}.pkl")
    if Path(path).exists():
        return None
    if start_date is None:
        return "failed"
    full = _fetch_window(
        ticker, start_date.replace("-", ""), today.replace("-", "")
    )
    if full is None or full.empty:
        return "skipped"
    normalize_frame(full).sort_index().to_pickle(path)
    return "saved"


def _extend_extra_tickers(
    cache_dir: str, extra_tickers: Sequence[str], start_date: str | None, today: str
) -> tuple[int, list[str], list[str]]:
    """캐시에 없는 종목을 수집한다. (연장 수, 스킵 목록, 실패 목록)."""
    extended = 0
    skipped: list[str] = []
    failed: list[str] = []
    for ticker in extra_tickers:
        outcome = _extend_missing_ticker(cache_dir, ticker, start_date, today)
        if outcome == "saved":
            extended += 1
        elif outcome == "skipped":
            skipped.append(ticker)
        elif outcome == "failed":
            failed.append(f"{ticker}:no_start_date")
    return extended, skipped, failed


def extend_cache(
    cache_dir: str,
    etf_file: str,
    today: str,
    *,
    start_date: str | None = None,
    extra_tickers: Sequence[str] = (),
) -> dict[str, object]:
    """캐시 만료일 다음날부터 today까지 추가 수집하고 결과를 기록한다.

    ``start_date``를 지정하면 각 종목의 최초 봉 이전 구간을 역방향으로
    수집해 앞에 붙인다(기존 2021+ 구간은 훼손하지 않는다). 역방향 빈 응답은
    치명 실패가 아니라 ``skipped_backward``로 분리한다. ``extra_tickers``는
    캐시에 없는 종목(과거 상장폐지 포함)의 ``start_date..today`` 전체 수집용이다.
    """
    tickers = sorted(path.stem for path in Path(cache_dir).glob("*.pkl"))
    failed: list[str] = []
    skipped_backward: list[str] = []
    extended = 0
    for ticker in tickers:
        path = str(Path(cache_dir) / f"{ticker}.pkl")
        frame = drop_bad_append(pd.read_pickle(path))
        frame = normalize_frame(frame)
        frame, was_prepended, was_skipped = _extend_backward_one(
            path, ticker, frame, start_date
        )
        if was_prepended:
            extended += 1
        if was_skipped:
            skipped_backward.append(ticker)
        frame, was_extended, was_failed = _extend_forward_one(path, ticker, frame, today)
        if was_extended:
            extended += 1
        if was_failed:
            failed.append(ticker)

    extra_extended, extra_skipped, extra_failed = _extend_extra_tickers(
        cache_dir, extra_tickers, start_date, today
    )
    extended += extra_extended
    skipped_backward.extend(extra_skipped)
    failed.extend(extra_failed)

    etf = drop_bad_append(pd.read_pickle(etf_file))
    etf = normalize_frame(etf)
    etf, _etf_prepended, etf_skipped = _extend_backward_one(
        etf_file, "102110", etf, start_date
    )
    if etf_skipped:
        skipped_backward.append("102110")
    etf_last = etf.index.max().date().isoformat()
    etf, _etf_extended, etf_failed = _extend_forward_one(etf_file, "102110", etf, today)
    if etf_failed:
        failed.append("ETF:102110")

    etf_last = etf.index.max().date().isoformat()
    if not is_fresh_enough(etf_last, today):
        sys.stdout.write(f"  ETF cache stale: last={etf_last} today={today}\n")
        failed.append("ETF:stale")
    if start_date is not None:
        coverage_limit = (date.fromisoformat(start_date) + timedelta(days=14)).isoformat()
        if etf.index.min().date().isoformat() > coverage_limit:
            failed.append("ETF:backward_coverage")

    return {
        "extended_symbols": extended,
        "total_symbols": len(tickers),
        "failed": failed,
        "skipped_backward": skipped_backward,
        "today": today,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache-dir", required=True)
    ap.add_argument("--etf-file", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--today", default=datetime.now(KST).date().isoformat())
    ap.add_argument("--start-date", default=None, help="역방향 수집 시작일 YYYY-MM-DD")
    ap.add_argument("--tickers", default=None, help="추가 수집 종목 JSON 배열")
    args = ap.parse_args()

    extra: Sequence[str] = ()
    if args.tickers:
        extra = [str(code) for code in json.loads(Path(args.tickers).read_text(encoding="utf-8"))]
    result = extend_cache(
        args.cache_dir, args.etf_file, args.today,
        start_date=args.start_date, extra_tickers=extra,
    )
    Path(args.out).write_text(
        json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    sys.stdout.write(json.dumps(result, indent=1, ensure_ascii=False) + "\n")
    if result["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
