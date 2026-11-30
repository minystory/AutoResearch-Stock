"""OHLCV DB 캐시 기반 거래대금(ADTV20) 시점별(PIT) 유니버스 빌더."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd
from numpy.typing import NDArray

_REQUIRED_COLUMNS = ("open", "close", "volume")


@dataclass(frozen=True, slots=True)
class _PreparedPriceSeries:
    """종목별 정렬된 나노초 타임스탬프와 사전 검증된 NumPy 일봉 배열."""

    timestamps_ns: NDArray[np.int64]
    valid_bar: NDArray[np.bool_]
    turnover: NDArray[np.float64]


def _prepare_price_frame(frame: pd.DataFrame) -> _PreparedPriceSeries | None:
    """일봉 DataFrame을 정렬된 NumPy 배열로 사전 변환하고 수치 강제 변환을 1회만 수행한다."""
    if frame.empty or not set(_REQUIRED_COLUMNS).issubset(frame.columns):
        return None
    idx = pd.to_datetime(frame.index, errors="coerce")
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Seoul").tz_localize(None)
    valid_mask = np.asarray(~idx.isna(), dtype=bool)
    if not bool(valid_mask.any()):
        return None

    valid_idx = pd.DatetimeIndex(idx[valid_mask])
    raw_ts_ns = valid_idx.as_unit("ns").asi8.astype(np.int64, copy=False)
    timestamps_ns = valid_idx.normalize().as_unit("ns").asi8.astype(np.int64, copy=False)
    opens = pd.to_numeric(frame["open"], errors="coerce").to_numpy(dtype=np.float64)[valid_mask]
    closes = pd.to_numeric(frame["close"], errors="coerce").to_numpy(dtype=np.float64)[valid_mask]
    volumes = pd.to_numeric(frame["volume"], errors="coerce").to_numpy(dtype=np.float64)[valid_mask]

    if len(raw_ts_ns) > 1 and bool(np.any(raw_ts_ns[1:] < raw_ts_ns[:-1])):
        order = np.argsort(raw_ts_ns, kind="stable")
        timestamps_ns = timestamps_ns[order]
        opens = opens[order]
        closes = closes[order]
        volumes = volumes[order]

    # 동일 일자 중복 봉은 마지막(최신) 행만 유지해 20일 워밍업 일수가 부풀려지지 않도록 방지한다.
    if len(timestamps_ns) > 1:
        keep_mask = np.empty(len(timestamps_ns), dtype=bool)
        keep_mask[:-1] = timestamps_ns[:-1] != timestamps_ns[1:]
        keep_mask[-1] = True
        if not bool(keep_mask.all()):
            timestamps_ns = timestamps_ns[keep_mask]
            opens = opens[keep_mask]
            closes = closes[keep_mask]
            volumes = volumes[keep_mask]

    valid_bar = (
        np.isfinite(opens)
        & (opens > 0.0)
        & np.isfinite(closes)
        & (closes > 0.0)
        & np.isfinite(volumes)
        & (volumes >= 0.0)
    )
    turnover = np.where(valid_bar, closes * volumes, 0.0)
    return _PreparedPriceSeries(
        timestamps_ns=timestamps_ns,
        valid_bar=valid_bar,
        turnover=turnover,
    )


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

    prepared_prices: dict[str, _PreparedPriceSeries] = {}
    for code, frame in prices.items():
        prepared = _prepare_price_frame(frame)
        if prepared is not None:
            prepared_prices[code] = prepared

    universe: dict[date, list[str]] = {}
    for day in sorted_days:
        cutoff_ns = int(pd.Timestamp(day).as_unit("ns").value)
        candidates: list[tuple[float, str]] = []
        for code, series in prepared_prices.items():
            end_idx = int(np.searchsorted(series.timestamps_ns, cutoff_ns, side="right"))
            if end_idx < warmup_days or int(series.timestamps_ns[end_idx - 1]) != cutoff_ns:
                continue
            start_idx = end_idx - warmup_days
            if not bool(np.all(series.valid_bar[start_idx:end_idx])):
                continue
            adtv20 = float(np.mean(series.turnover[start_idx:end_idx]))
            if not math.isfinite(adtv20) or adtv20 < min_adtv20:
                continue
            candidates.append((adtv20, code))

        # 거래대금 내림차순, 동률 시 종목코드 내림차순으로 결정적 정렬
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        universe[day] = [code for _, code in candidates[:top_n]]

    return universe
