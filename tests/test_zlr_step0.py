"""H-015 Step0 ZLR 진입 판정 순수 함수 단위 테스트."""

from __future__ import annotations

import math

import pandas as pd

from src.research.zlr_signals import classic_cci, zlr_entry_bars

EXPECTED_LEN = 40
MIN_POSITION_CASE_LEN = 26


def _series(values: list[float]) -> pd.Series:
    """실수 리스트를 float Series로 변환한다."""
    return pd.Series(values, dtype=float)


def test_classic_cci_matches_manual_formula() -> None:
    values = [10.0, 11.0, 9.0, 12.0, 10.5, 13.0, 12.0, 11.5, 10.0, 9.5, 11.0, 12.5]
    period = 5
    tp = _series(values)

    def manual_sma(i: int) -> float:
        if i < period - 1:
            return math.nan
        window = values[i - period + 1 : i + 1]
        return sum(window) / period

    sma = [manual_sma(i) for i in range(len(values))]

    def manual_md(i: int) -> float:
        # md는 |tp - sma|의 period 이동평균이므로 sma가 모두 유효한 구간에서만 정의된다.
        if i < period - 1:
            return math.nan
        devs = [abs(values[j] - sma[j]) for j in range(i - period + 1, i + 1)]
        if any(math.isnan(d) for d in devs):
            return math.nan
        return sum(devs) / period

    result = classic_cci(tp, period)

    assert isinstance(result, pd.Series)
    assert result.index.equals(tp.index)
    # 워밍업 구간은 NaN이어야 한다(첫 md 값은 2*period-2 위치).
    warmup_end = 2 * period - 2
    assert result.iloc[:warmup_end].isna().all()
    for i in range(warmup_end, len(values)):
        expected = (values[i] - sma[i]) / (0.015 * manual_md(i))
        assert math.isclose(result.iloc[i], expected, rel_tol=1e-12, abs_tol=1e-12)


def test_zlr_entry_fires_on_hook_after_pullback() -> None:
    # 0..24: 워밍업, 25..33: +100 터치, 34..38: 양수 눌림, 39: 후크 상승
    values = [0.0] * 25 + [120.0] * 9 + [50.0, 50.0, 50.0, 50.0, 40.0] + [60.0]
    assert len(values) == EXPECTED_LEN
    cci = _series(values)

    result = zlr_entry_bars(cci)

    assert result.dtype == bool
    assert result.index.equals(cci.index)
    assert bool(result.iloc[-1]) is True
    # 직전 봉은 후크 상승이 없으므로 False여야 한다.
    assert bool(result.iloc[-2]) is False


def test_zlr_entry_rejects_lookahead() -> None:
    base = [0.0] * 25 + [120.0] * 9 + [50.0, 50.0, 50.0, 50.0, 40.0] + [60.0]
    future = [10.0, 20.0, 30.0, 5.0, 1.0, 0.0]
    prefix_len = len(base)

    prefix_result = zlr_entry_bars(_series(base))
    extended_result = zlr_entry_bars(_series(base + future))

    assert bool(prefix_result.any()) is True
    pd.testing.assert_series_equal(
        prefix_result,
        extended_result.iloc[:prefix_len],
        check_names=False,
    )


def test_zlr_entry_warmup_nan_is_false() -> None:
    values = [float("nan")] * 30 + [100.0] * 10 + [50.0] * 5 + [40.0, 60.0]
    cci = _series(values)

    result = zlr_entry_bars(cci)

    assert result.dtype == bool
    assert not bool(result.iloc[:30].any())
    assert bool(result.iloc[-1]) is True


def _touch_pullback_series(touch_pos: int) -> list[float]:
    """+100 터치 뒤 50 유지, 40 눌림, 60 후크로 끝나는 41봉 수열."""
    values = [0.0] * 41
    values[touch_pos] = 120.0
    for i in range(touch_pos + 1, 39):
        values[i] = 50.0
    values[39] = 40.0
    values[40] = 60.0
    return values


def test_zlr_entry_requires_trend_touch() -> None:
    # +100 터치가 20봉 창 밖(마지막 봉 기준 20번째 이전)이면 신호가 없어야 한다.
    outside = _touch_pullback_series(20)
    assert bool(zlr_entry_bars(_series(outside)).any()) is False

    # 동일 수열에서 터치가 창 안으로 들어오면 마지막 봉에서 신호가 나야 한다.
    inside = _touch_pullback_series(21)
    result = zlr_entry_bars(_series(inside))
    assert bool(result.iloc[-1]) is True


def test_zlr_entry_requires_sustained_positive() -> None:
    # T2 유지 조건 위반: 최근 6봉 중 하나가 0 이하이면 False.
    values = [0.0] * 25 + [120.0] * 9 + [50.0, 50.0, 0.0, 50.0, 40.0, 60.0]
    cci = _series(values)

    result = zlr_entry_bars(cci)

    assert bool(result.iloc[-1]) is False


def test_zlr_entry_rejects_too_hot_hook() -> None:
    # T4: 후크 봉이 150 이상이면 False.
    values = [0.0] * 25 + [120.0] * 9 + [50.0, 50.0, 50.0, 50.0, 40.0, 160.0]
    cci = _series(values)

    result = zlr_entry_bars(cci)

    assert bool(result.iloc[-1]) is False


def test_zlr_entry_empty_series_is_bool() -> None:
    result = zlr_entry_bars(pd.Series([], dtype=float))

    assert result.dtype == bool
    assert len(result) == 0


def test_zlr_entry_min_position_boundary() -> None:
    # 위치 24는 워밍업 직전, 위치 25는 첫 허용 봉이다. 두 봉 모두 T1~T4를 충족한다.
    values = [0.0] * 5 + [120.0] * 16 + [50.0, 50.0, 40.0, 60.0, 70.0]
    assert len(values) == MIN_POSITION_CASE_LEN
    result = zlr_entry_bars(_series(values))

    assert bool(result.iloc[24]) is False
    assert bool(result.iloc[25]) is True


def _sustain_boundary_series(zero_pos: int) -> list[float]:
    """최근 6봉 창 경계에 0을 하나 심은 41봉 수열(i=40이 평가 대상)."""
    values = [0.0] * 25 + [120.0] * 9 + [50.0] * 5 + [40.0, 60.0]
    values[zero_pos] = 0.0
    return values


def test_zlr_entry_sustain_window_boundary() -> None:
    # i-5(창 안)의 0은 T2 위반, i-6(창 밖)의 0은 T2에 영향 없음.
    inside = _sustain_boundary_series(35)
    assert bool(zlr_entry_bars(_series(inside)).iloc[-1]) is False

    outside = _sustain_boundary_series(34)
    assert bool(zlr_entry_bars(_series(outside)).iloc[-1]) is True


def test_zlr_entry_pullback_upper_bound_exclusive() -> None:
    # T3은 배타적이다: 직전 봉 CCI가 정확히 100이면 신호가 없어야 한다.
    values = [50.0] * 39 + [100.0, 110.0]
    result = zlr_entry_bars(_series(values))

    assert bool(result.iloc[39]) is True
    assert bool(result.iloc[-1]) is False


def test_zlr_entry_hook_upper_bound() -> None:
    # T4 상한: 후크 봉 100은 허용, 정확히 150은 배타적으로 거부.
    at_level = [50.0] * 40 + [100.0]
    assert bool(zlr_entry_bars(_series(at_level)).iloc[-1]) is True

    at_limit = [50.0] * 40 + [150.0]
    assert bool(zlr_entry_bars(_series(at_limit)).iloc[-1]) is False
