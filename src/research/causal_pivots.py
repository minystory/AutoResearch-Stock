"""인과 피봇 엔진 (미래 참조 없는 스윙 확인)."""

from __future__ import annotations

import math

import pandas as pd


def confirmed_swings(
    series: pd.Series,
    left: int,
    right_confirm: int,
    end_pos: int | None = None,
) -> list[tuple[int, int, str]]:
    """좌 left봉 중 극값 + 우 right_confirm봉 확인된 스윙 목록.

    반환: (피봇 위치, 확인 위치, 종류['high'|'low']) — 확인 시점에
    과거 데이터만으로 판정이 확정된다. `argrelextrema`·중앙 윈도우 금지.
    """
    if left < 1 or right_confirm < 1:
        raise ValueError("left and right_confirm must be >= 1")
    values = series.to_numpy(dtype=float)
    limit = len(values) if end_pos is None else min(end_pos, len(values))
    out: list[tuple[int, int, str]] = []
    for pivot in range(left, limit - right_confirm):
        window = values[pivot - left : pivot + right_confirm + 1]
        if len(window) != left + right_confirm + 1:
            continue
        center = window[left]
        if math.isnan(center):
            continue
        left_ok = bool((window[:left] < center).all())
        right_ok = bool((window[left + 1 :] < center).all())
        if left_ok and right_ok:
            out.append((pivot, pivot + right_confirm, "high"))
            continue
        left_ok = bool((window[:left] > center).all())
        right_ok = bool((window[left + 1 :] > center).all())
        if left_ok and right_ok:
            out.append((pivot, pivot + right_confirm, "low"))
    return out
