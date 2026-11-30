"""OHLCV DB 캐시 기반 거래대금(ADTV20) 시점별(PIT) 유니버스 빌더."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import date

import pandas as pd

_REQUIRED_COLUMNS = ("open", "close", "volume")


def _prepare_price_frame(frame: pd.DataFrame) -> pd.DataFrame | None:
    """일봉 DataFrame의 인덱스를 tz-naive DatetimeIndex로 정규화하고 정렬한다."""
    if frame.empty or not set(_REQUIRED_COLUMNS).issubset(frame.columns):
        return None
    idx = pd.to_datetime(frame.index, errors="coerce")
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Seoul").tz_localize(None)
    valid_mask = ~idx.isna()
    if not bool(valid_mask.any()):
        return None
    prepared = frame.loc[valid_mask, list(_REQUIRED_COLUMNS)].copy()
    prepared.index = pd.DatetimeIndex(idx[valid_mask])
    if not prepared.index.is_monotonic_increasing:
        prepared = prepared.sort_index()
    return prepared


def build_liquidity_pit_universe(
    prices: Mapping[str, pd.DataFrame],
    days: Sequence[date],
    *,
    top_n: int = 200,
    min_adtv20: float = 5_000_000_000.0,
    warmup_days: int = 20,
) -> dict[date, list[str]]:
    """각 기준일(D) 이하(<= D) 봉만 사용해 ADTV20 상위 N개 종목 유니버스를 생성한다.

    KRX 시가총액 이력이 차단된 환경에서 OHLCV DB 주식 캐시만으로
    미래참조 없는(strictly causal) 일자별 유동성 근사 유니버스를 구성한다.
    """
    if warmup_days <= 0:
        raise ValueError("warmup_days must be positive")
    if not days:
        return {}

    sorted_days = sorted(days)
    if top_n <= 0:
        return {day: [] for day in sorted_days}

    prepared_prices: dict[str, pd.DataFrame] = {}
    for code, frame in prices.items():
        prepared = _prepare_price_frame(frame)
        if prepared is not None:
            prepared_prices[code] = prepared

    universe: dict[date, list[str]] = {}
    for day in sorted_days:
        cutoff = pd.Timestamp(day)
        candidates: list[tuple[float, str]] = []
        for code, frame in prepared_prices.items():
            window = frame.loc[:cutoff]
            if len(window) < warmup_days:
                continue
            tail = window.iloc[-warmup_days:]
            opens = pd.to_numeric(tail["open"], errors="coerce")
            closes = pd.to_numeric(tail["close"], errors="coerce")
            volumes = pd.to_numeric(tail["volume"], errors="coerce")
            if not bool((opens > 0).all() and (closes > 0).all() and (volumes >= 0).all()):
                continue
            adtv20 = float((closes * volumes).mean())
            if not math.isfinite(adtv20) or adtv20 < min_adtv20:
                continue
            candidates.append((adtv20, code))

        # 거래대금 내림차순, 동률 시 종목코드 내림차순으로 결정적 정렬
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        universe[day] = [code for _, code in candidates[:top_n]]

    return universe
