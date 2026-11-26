"""Point-in-Time KOSPI 시총 상위 스냅샷 빌더.

리밸런스일(기본 월말)마다 pykrx 시가총액 상위 보통주를 추출해
``{YYYY-MM-DD: [codes]}`` JSON으로 저장한다. 생존편향 없는
백테스트 유니버스 공급이 목적이다.
"""
from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pandas as pd

CAP_COLUMNS = ("시가총액", "Marcap", "market_cap")
TICKER_COLUMNS = ("티커", "종목코드")


def _detect_cap_column(frame: pd.DataFrame) -> str:
    """시가총액 컬럼명을 찾는다. 없으면 ValueError."""
    for col in CAP_COLUMNS:
        if col in frame.columns:
            return col
    raise ValueError(f"market-cap column not found: {list(frame.columns)}")


def _extract_codes(frame: pd.DataFrame, cap_col: str, top_n: int) -> list[str]:
    """보통주(code 끝자리가 0)만 남겨 시총 상위 코드를 돌려준다."""
    if TICKER_COLUMNS[0] in frame.columns:
        codes = frame[TICKER_COLUMNS[0]].astype(str)
    elif TICKER_COLUMNS[1] in frame.columns:
        codes = frame[TICKER_COLUMNS[1]].astype(str)
    else:
        codes = pd.Series(frame.index.astype(str))
    caps = pd.to_numeric(frame[cap_col], errors="coerce")
    table = pd.DataFrame({"code": codes.values, "cap": caps.values})
    table = table[table["code"].str.endswith("0")]
    table = table.dropna(subset=["cap"]).sort_values("cap", ascending=False)
    return [str(code) for code in table["code"].head(top_n).tolist()]


def build_pit_snapshots(
    start: date,
    end: date,
    top_n: int = 200,
    freq: str = "ME",
    fetch_market_cap: Callable[[str], pd.DataFrame] | None = None,
) -> dict[str, list[str]]:
    """리밸런스일별 시총 상위 보통주 스냅샷을 만든다.

    ``fetch_market_cap``에 ``YYYYMMDD`` 문자열을 받아 시가총액
    DataFrame을 돌려주는 함수를 주입할 수 있다(오프라인 테스트용).
    생략하면 pykrx 일별 시가총액을 조회한다.
    """
    if fetch_market_cap is None:
        from pykrx import stock  # noqa: PLC0415 — 무거운 의존성 지연 로딩

        def _fetch(ymd: str) -> pd.DataFrame:
            return stock.get_market_cap(ymd, market="KOSPI")

        fetch_market_cap = _fetch
    snapshots: dict[str, list[str]] = {}
    for ts in pd.date_range(start, end, freq=freq):
        day = ts.date()
        frame = fetch_market_cap(day.strftime("%Y%m%d"))
        if frame is None or frame.empty:
            continue
        codes = _extract_codes(frame, _detect_cap_column(frame), top_n)
        if codes:
            snapshots[day.isoformat()] = codes
    return snapshots


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True, help="YYYY-MM-DD")
    ap.add_argument("--end", required=True, help="YYYY-MM-DD")
    ap.add_argument("--out", required=True)
    ap.add_argument("--top-n", type=int, default=200)
    ap.add_argument("--freq", default="ME")
    args = ap.parse_args()
    snapshots = build_pit_snapshots(
        date.fromisoformat(args.start),
        date.fromisoformat(args.end),
        top_n=args.top_n,
        freq=args.freq,
    )
    Path(args.out).write_text(
        json.dumps(snapshots, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
