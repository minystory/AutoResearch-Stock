"""G0 Pre-Flight 검사 (단위 테스트용 순수 함수, 원장 무접촉)."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence

import pandas as pd


def prefix_invariance_ok(
    compute_signals: Callable[[pd.DataFrame], pd.Series],
    frame: pd.DataFrame,
    cuts: Sequence[int],
) -> tuple[bool, str]:
    """룩어헤드 자동 탐지: 절단 재실행과 앞부분 비트 일치."""
    try:
        full = compute_signals(frame)
    except (ValueError, KeyError, IndexError) as exc:
        return False, f"compute_failed:{exc}"
    full = full.fillna(False).astype(bool)
    for cut in cuts:
        if cut <= 0 or cut >= len(frame):
            return False, f"bad_cut:{cut}"
        try:
            part = compute_signals(frame.iloc[:cut])
        except (ValueError, KeyError, IndexError) as exc:
            return False, f"compute_failed_at_{cut}:{exc}"
        part = part.fillna(False).astype(bool)
        if len(part) > cut:
            return False, f"length_mismatch_at_{cut}"
        head_full = full.iloc[: len(part)]
        same = bool(((head_full == part) | (head_full.isna() & part.isna())).all())
        if not same:
            return False, f"prefix_mismatch_at_{cut}"
    return True, "ok"


def state_integrity_ok(
    equity: Sequence[float],
    cash: Sequence[float],
    invested: Sequence[float],
    tol: float = 1e-9,
) -> tuple[bool, str]:
    """현금·익스포저·자본 불변식 검사."""
    if not (len(equity) == len(cash) == len(invested)):
        return False, "length_mismatch"
    for day, (eq, ca, iv) in enumerate(zip(equity, cash, invested, strict=True)):
        if not (ca >= -tol):
            return False, f"negative_cash_at_{day}"
        if not (iv >= -tol):
            return False, f"negative_invested_at_{day}"
        if not (iv <= eq + tol):
            return False, f"over_invested_at_{day}"
    return True, "ok"


def mutual_exclusion_ok(
    weights_a: Sequence[float], weights_b: Sequence[float]
) -> tuple[bool, str]:
    """두 슬롯이 동시에 보유되지 않음을 검증한다."""
    if len(weights_a) != len(weights_b):
        return False, "length_mismatch"
    for day, (weight_a, weight_b) in enumerate(zip(weights_a, weights_b, strict=True)):
        if weight_a > 0.0 and weight_b > 0.0:
            return False, f"overlap_at_{day}"
    return True, "ok"


def cost_double_count_ok(cost_counts: Sequence[tuple[int, int]]) -> tuple[bool, str]:
    """모든 왕복 거래에 편도 비용이 정확히 2회(진입 1·청산 1)인지 검증."""
    for i, (entry_n, exit_n) in enumerate(cost_counts):
        if entry_n != 1 or exit_n != 1:
            return False, f"bad_cost_count_at_{i}:{entry_n},{exit_n}"
    return True, "ok"


def reentry_gap_ok(
    exit_positions: Sequence[int],
    entry_positions: Sequence[int],
    min_gap_bars: int,
) -> tuple[bool, str]:
    """청산 후 동일 방향 재진입까지 최소 봉 간격 검증."""
    if min_gap_bars < 0:
        return False, "bad_gap"
    exits = sorted(exit_positions)
    entries = sorted(entry_positions)
    j = 0
    for exit_pos in exits:
        while j < len(entries) and entries[j] <= exit_pos:
            j += 1
        if j < len(entries) and entries[j] - exit_pos < min_gap_bars:
            return False, f"reentry_violation_after_{exit_pos}"
    return True, "ok"


def fee_totals_ok(
    fees: Mapping[str, float],
    *,
    tolerance: float = 1e-6,
) -> tuple[bool, str]:
    """수수료 합계가 음수가 아니고 유한한지 검증한다."""
    for key, value in fees.items():
        if value < -tolerance or math.isnan(value):
            return False, f"bad_fee:{key}"
    return True, "ok"
