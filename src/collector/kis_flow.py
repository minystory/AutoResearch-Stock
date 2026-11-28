"""KIS 투자자 수급 수집기 (pykrx 비의존).

KIS API 응답의 외국인·기관 순매수 대금을 표준 컬럼으로 정규화하고
기존 investor_flow 캐시 규약(`{ticker}_{start}_{end}.pkl`)을 그대로
재사용한다. 네트워크 호출은 주입식 `fetch_rows`로 분리한다.
``frgn_ntby_tr_pbmn``/``orgn_ntby_tr_pbmn``은 거래대금(백만 원 단위)
컬럼이며 수량 컬럼과 혼용하지 않는다.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pandas as pd

from src.collector.investor_flow import _cache_path, load_or_flow_cache

DATE_COLUMN = "stck_bsop_date"
FOREIGN_COLUMN = "frgn_ntby_tr_pbmn"
INSTITUTION_COLUMN = "orgn_ntby_tr_pbmn"
OUTPUT_COLUMNS = ("foreign_net", "inst_net", "net_sum")
KisFlowFetcher = Callable[[str, str, str], Sequence[Mapping[str, Any]]]


def _numeric_series(values: pd.Series) -> pd.Series:
    """콤마·공백이 섞인 금액 컬럼을 float로 변환한다."""
    if pd.api.types.is_numeric_dtype(values):
        return values.astype(float)
    cleaned = values.astype(str).str.replace(",", "", regex=False).str.strip()
    return pd.to_numeric(cleaned, errors="coerce")


def normalize_kis_investor_rows(
    rows: Sequence[Mapping[str, Any]],
) -> pd.DataFrame:
    """KIS 일별 수급 행을 표준 DataFrame으로 정규화한다.

    Returns:
        DatetimeIndex(오름차순)와 ``foreign_net``, ``inst_net``,
        ``net_sum`` float 컬럼을 가진 DataFrame.
    """
    if not rows:
        return pd.DataFrame(
            columns=list(OUTPUT_COLUMNS), index=pd.DatetimeIndex([])
        )
    frame = pd.DataFrame(rows)
    required = (DATE_COLUMN, FOREIGN_COLUMN, INSTITUTION_COLUMN)
    missing = [column for column in required if column not in frame.columns]
    if missing:
        raise ValueError(f"KIS investor flow columns missing: {missing}")
    dates = pd.to_datetime(
        frame[DATE_COLUMN].astype(str), format="%Y%m%d", errors="coerce"
    )
    foreign = _numeric_series(frame[FOREIGN_COLUMN]).fillna(0.0)
    inst = _numeric_series(frame[INSTITUTION_COLUMN]).fillna(0.0)
    out = pd.DataFrame(
        {
            "foreign_net": foreign.to_numpy(dtype=float),
            "inst_net": inst.to_numpy(dtype=float),
        },
        index=pd.DatetimeIndex(dates),
    )
    out = out.loc[out.index.notna()].sort_index()
    out = out.groupby(level=0).last()
    out["net_sum"] = out["foreign_net"] + out["inst_net"]
    return out


def fetch_kis_investor_flow(
    ticker: str,
    start: str,
    end: str,
    *,
    fetch_rows: KisFlowFetcher,
    cache_dir: str | None = None,
) -> pd.DataFrame:
    """KIS 수급을 수집·정규화하고 선택적으로 pkl 캐시에 저장한다."""
    if cache_dir is not None:
        cached = load_or_flow_cache(ticker, start, end, cache_dir=cache_dir)
        if cached is not None:
            return cached
    rows = fetch_rows(ticker, start, end)
    out = normalize_kis_investor_rows(rows)
    if cache_dir is not None and not out.empty:
        Path(cache_dir).mkdir(parents=True, exist_ok=True)
        out.to_pickle(_cache_path(cache_dir, ticker, start, end))
    return out
