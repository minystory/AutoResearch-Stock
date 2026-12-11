"""Step0 진단 공용 모듈 (수익률 평가 없음, 신호 계수·회전율 전용)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True, slots=True)
class FixedHorizonResult:
    """고정 보유기간 진단 결과 (진단 전용, 게이트 아님)."""

    horizon_days: tuple[int, ...]
    mean_by_horizon: dict[int, float]
    median_by_horizon: dict[int, float]
    n_entries: int


def yearly_distribution(days: Sequence[pd.Timestamp]) -> dict[int, int]:
    """연도별 신호 건수."""
    counts: dict[int, int] = {}
    for day in days:
        counts[day.year] = counts.get(day.year, 0) + 1
    return dict(sorted(counts.items()))


def zero_trade_years(
    yearly: Mapping[int, int], start_year: int, end_year: int
) -> list[int]:
    """신호가 0건인 연도 목록 (Step0 경고용)."""
    return [year for year in range(start_year, end_year + 1) if yearly.get(year, 0) <= 0]


def effective_flat_entries(
    signal_days: Sequence[pd.Timestamp],
    calendar: pd.DatetimeIndex,
    max_hold_days: int,
) -> list[pd.Timestamp]:
    """FLAT 상태 가정 탐욕 진입일 목록 (중복 보유 불가 가정).

    각 신호는 이전 수락분으로부터 ``max_hold_days`` 거래일이 지났을 때만
    수락된다. 청산식이 고정 보유기간이 아닌 전략에는 상한 추정치로만 쓴다.
    """
    order = {day: i for i, day in enumerate(calendar)}
    accepted: list[pd.Timestamp] = []
    last_end = -10**18
    for day in sorted(set(signal_days)):
        pos = order.get(day)
        if pos is None:
            continue
        if pos - last_end >= max_hold_days:
            accepted.append(day)
            last_end = pos
    return accepted


def fixed_horizon_returns(
    prices: pd.DataFrame,
    entries: Sequence[tuple[pd.Timestamp, str]],
    horizons: Sequence[int],
    price_col: str = "close",
    open_col: str = "open",
) -> FixedHorizonResult:
    """진입 신호의 고정 보유기간 수익률 분포 (청산식 미적용 진단용).

    진입가는 신호 다음 거래일 시가, 보유 N일은 진입일 종가 기준이다.
    """
    closes = prices[price_col].astype(float)
    opens = prices[open_col].astype(float) if open_col in prices.columns else closes
    by_horizon: dict[int, list[float]] = {int(h): [] for h in horizons}
    days = closes.index
    pos_of = {day: i for i, day in enumerate(days)}
    for day_str, _code in entries:
        day = pd.Timestamp(day_str)
        i = pos_of.get(day)
        if i is None or i + 1 >= len(days):
            continue
        entry_px = float(opens.iloc[i + 1])
        if not math.isfinite(entry_px) or entry_px <= 0:
            continue
        for horizon in horizons:
            j = i + 1 + int(horizon)
            if j >= len(days):
                continue
            exit_px = float(closes.iloc[j])
            if math.isfinite(exit_px) and exit_px > 0:
                by_horizon[int(horizon)].append(exit_px / entry_px - 1.0)
    means = {
        h: float(np.mean(vals)) if vals else float("nan") for h, vals in by_horizon.items()
    }
    medians = {
        h: float(np.median(vals)) if vals else float("nan")
        for h, vals in by_horizon.items()
    }
    return FixedHorizonResult(
        horizon_days=tuple(int(h) for h in horizons),
        mean_by_horizon=means,
        median_by_horizon=medians,
        n_entries=len(entries),
    )


def exit_overfit_flag(
    fixed_means: Mapping[int, float],
    realized_mean: float,
    min_fixed_edge: float = 0.0,
) -> bool:
    """고정 보유기간에 방향성이 없는데 실현 성과만 크면 True (경고)."""
    vals = [v for v in fixed_means.values() if math.isfinite(v)]
    if not vals:
        return True
    return max(vals) <= min_fixed_edge and realized_mean > min_fixed_edge


def turnover_drag_estimate(roundtrips_per_year: float, roundtrip_cost: float) -> float:
    """연간 예상 비용 드래그 (회전율 * 왕복 비용)."""
    return float(roundtrips_per_year * roundtrip_cost)
