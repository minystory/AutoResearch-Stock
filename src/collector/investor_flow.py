"""KRX 외국인·기관 수급 수집기.

일별 외국인·기관 순매수 대금을 수집·정규화·캐시한다. pykrx는 지연
로딩하며, 컬럼명 변형에 대비해 후보 목록으로 탐색한다(미발견 시 loud 실패).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

FOREIGN_COLUMNS = ("외국인합계", "외국인", "foreign_net", "foreign")
INSTITUTION_COLUMNS = ("기관합계", "기관", "inst_net", "institution")


@dataclass(frozen=True, slots=True)
class PitFundamentalRecord:
    """DART 공시 기반 PIT 재무 레코드(부정적 스크리닝용)."""

    code: str
    available_date: date
    operating_income: float | None
    debt_ratio: float | None


def _pick_column(frame: pd.DataFrame, candidates: tuple[str, ...]) -> str:
    """후보 중 존재하는 첫 컬럼을 돌려준다. 없으면 ValueError."""
    for col in candidates:
        if col in frame.columns:
            return col
    raise ValueError(f"investor flow columns not found: {list(frame.columns)}")


def _normalize_flow(frame: pd.DataFrame) -> pd.DataFrame:
    """수급 원시 프레임을 표준 컬럼으로 정규화한다."""
    foreign = pd.to_numeric(frame[_pick_column(frame, FOREIGN_COLUMNS)], errors="coerce")
    inst = pd.to_numeric(frame[_pick_column(frame, INSTITUTION_COLUMNS)], errors="coerce")
    out = pd.DataFrame(
        {
            "foreign_net": foreign.fillna(0.0).values,
            "inst_net": inst.fillna(0.0).values,
        },
        index=pd.DatetimeIndex(pd.to_datetime(frame.index)),
    )
    out["net_sum"] = out["foreign_net"] + out["inst_net"]
    return out.sort_index()


def _cache_path(cache_dir: str, ticker: str, start: str, end: str) -> Path:
    """수급 캐시 파일 경로."""
    return Path(cache_dir) / f"{ticker}_{start}_{end}.pkl"


def load_or_flow_cache(
    ticker: str, start: str, end: str, *, cache_dir: str
) -> pd.DataFrame | None:
    """캐시 적중 시 DataFrame, 없으면 None."""
    path = _cache_path(cache_dir, ticker, start, end)
    if not path.exists():
        return None
    return pd.read_pickle(path)


def normalize_datetime_frame_index(frame: pd.DataFrame) -> pd.DataFrame:
    """DataFrame 인덱스를 정렬된 tz-naive 자정 기준 DatetimeIndex로 정규화한다."""
    idx = pd.to_datetime(frame.index, errors="coerce")
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Seoul").tz_localize(None)
    valid_mask = ~idx.isna()
    if not bool(valid_mask.any()):
        return frame.iloc[0:0].copy()
    normalized = frame.iloc[valid_mask].copy()
    normalized.index = pd.DatetimeIndex(idx[valid_mask]).normalize()
    if not normalized.index.is_monotonic_increasing:
        normalized = normalized.sort_index(kind="mergesort")
    if normalized.index.has_duplicates:
        normalized = normalized.loc[~normalized.index.duplicated(keep="last")]
    return normalized


_normalize_flow_frame_index = normalize_datetime_frame_index


def load_flow_cache_slice(
    ticker: str,
    start: date,
    end: date,
    *,
    cache_dir: str,
) -> pd.DataFrame | None:
    """종목의 다중 수급 캐시 파일을 병합한 뒤 ``[start, end]`` 구간만 인과적으로 절단한다."""
    if start > end:
        return None
    root = Path(cache_dir)
    if not root.exists():
        return None
    candidate_paths = sorted(root.glob(f"{ticker}_*.pkl"))
    fallback_path = root / f"{ticker}.pkl"
    if fallback_path.exists():
        candidate_paths.append(fallback_path)

    frames: list[pd.DataFrame] = []
    for path in candidate_paths:
        raw = pd.read_pickle(path)
        if not isinstance(raw, pd.DataFrame) or raw.empty:
            continue
        normalized = _normalize_flow_frame_index(raw)
        if not normalized.empty:
            frames.append(normalized)
    if not frames:
        return None

    merged = pd.concat(frames, axis=0)
    if not merged.index.is_monotonic_increasing:
        merged = merged.sort_index(kind="mergesort")
    if merged.index.has_duplicates:
        merged = merged.loc[~merged.index.duplicated(keep="last")]

    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end)
    sliced = merged.loc[(merged.index >= start_ts) & (merged.index <= end_ts)].copy()
    if sliced.empty:
        return None
    return sliced


def fetch_investor_flow(
    ticker: str, start: str, end: str, *, cache_dir: str | None = None
) -> pd.DataFrame:
    """일별 외국인·기관 순매수를 수집한다(`YYYYMMDD`).

    `cache_dir` 지정 시 pkl 캐시를 먼저 조회하고 미적중 시 저장한다.
    """
    if cache_dir is not None:
        hit = load_or_flow_cache(ticker, start, end, cache_dir=cache_dir)
        if hit is not None:
            return hit
    from pykrx import stock  # noqa: PLC0415 — 무거운 의존성 지연 로딩

    raw = stock.get_market_trading_value_by_date(start, end, ticker)
    out = _normalize_flow(raw)
    if cache_dir is not None:
        Path(cache_dir).mkdir(parents=True, exist_ok=True)
        out.to_pickle(_cache_path(cache_dir, ticker, start, end))
    return out
