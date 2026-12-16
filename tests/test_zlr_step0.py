"""H-015 Step0 ZLR 진입 판정 순수 함수·러너 테스트."""

from __future__ import annotations

import math
import re
from pathlib import Path

import pandas as pd
import pytest

from scripts.step0_h015 import analyze, main
from src.research.zlr_signals import (
    HOOK_MAX,
    MIN_POSITION,
    SUSTAIN_WINDOW,
    TREND_LEVEL,
    TREND_WINDOW,
    classic_cci,
    zlr_entry_bars,
)

EXPECTED_LEN = 40
MIN_POSITION_CASE_LEN = 26
FIXTURE_BARS = 120
# IS 이전 예열 봉 34개를 확보해야 M5(fail-closed) 가드를 통과한다.
FIXTURE_START = "2016-02-15"
FIXTURE_FIRST_SIGNAL_POS = 38
FIXTURE_LOW_VOLUME_FIRST_POS = 19
FIXTURE_LOW_VOLUME = 1_000.0
FIXTURE_HIGH_VOLUME = 1_000_000.0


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
        # 클래식 MD: 현재 창의 SMA 하나를 기준으로 창 안 모든 봉의 절대편차 평균.
        if i < period - 1:
            return math.nan
        window_sma = sma[i]
        devs = [abs(values[j] - window_sma) for j in range(i - period + 1, i + 1)]
        return sum(devs) / period

    result = classic_cci(tp, period)

    assert isinstance(result, pd.Series)
    assert result.index.equals(tp.index)
    # MD가 당봉 SMA만 쓰므로 첫 유효 위치는 period - 1이다.
    warmup_end = period - 1
    assert result.iloc[:warmup_end].isna().all()
    for i in range(warmup_end, len(values)):
        expected = (values[i] - sma[i]) / (0.015 * manual_md(i))
        assert math.isclose(result.iloc[i], expected, rel_tol=1e-12, abs_tol=1e-12)


def test_classic_cci_constant_window_mad_zero_is_zero() -> None:
    # 창이 상수면 MD == 0이므로 CCI는 0.0이어야 한다(0 나누기 가드).
    values = [10.0] * 6 + [11.0]
    result = classic_cci(_series(values), 3)

    assert (result.iloc[2:6] == 0.0).all()
    # 상수 창을 벗어난 마지막 봉은 0이 아니어야 한다.
    assert math.isfinite(float(result.iloc[6]))
    assert float(result.iloc[6]) != 0.0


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


def test_zlr_entry_bar_trend_level_override() -> None:
    # 최고 터치가 105.0이므로 기본값(100.0)에서는 True, 110.0 오버라이드에서는 False.
    values = [0.0] * 25 + [105.0] * 9 + [50.0, 50.0, 50.0, 50.0, 40.0, 60.0]
    cci = _series(values)

    assert bool(zlr_entry_bars(cci).iloc[-1]) is True
    assert bool(zlr_entry_bars(cci, trend_level=110.0).iloc[-1]) is False


def test_zlr_entry_bar_sustain_window_override() -> None:
    # i-5 위치(35)에만 0이 있으므로 기본 유지창(6)에서는 False, sustain_window=5에서는 True.
    cci = _series(_sustain_boundary_series(35))

    assert bool(zlr_entry_bars(cci).iloc[-1]) is False
    assert bool(zlr_entry_bars(cci, sustain_window=5).iloc[-1]) is True


def test_zlr_entry_bar_defaults_match_previous_behavior() -> None:
    # 인자 생략 결과와 모듈 기본 상수를 명시 전달한 결과가 완전히 동일해야 한다.
    values = [0.0] * 25 + [120.0] * 9 + [50.0, 50.0, 50.0, 50.0, 40.0, 60.0]
    cci = _series(values)

    implicit = zlr_entry_bars(cci)
    explicit = zlr_entry_bars(
        cci,
        trend_level=TREND_LEVEL,
        hook_max=HOOK_MAX,
        trend_window=TREND_WINDOW,
        sustain_window=SUSTAIN_WINDOW,
        min_position=MIN_POSITION,
    )

    pd.testing.assert_series_equal(implicit, explicit)


def _zlr_fixture_frame() -> pd.DataFrame:
    """ZLR 신호 2회(위치 38·75)를 만들고 첫 신호만 ADTV 미달로 만드는 합성 일봉."""
    typical = [
        10_000.0 + 6.0 * i + 300.0 * math.sin(i / 7.0 + 1.5) + 100.0 * math.sin(i / 2.0 + 4.5)
        for i in range(FIXTURE_BARS)
    ]
    volume = [
        FIXTURE_LOW_VOLUME
        if FIXTURE_LOW_VOLUME_FIRST_POS <= i <= FIXTURE_FIRST_SIGNAL_POS
        else FIXTURE_HIGH_VOLUME
        for i in range(FIXTURE_BARS)
    ]
    index = pd.bdate_range(FIXTURE_START, periods=FIXTURE_BARS)
    return pd.DataFrame(
        {
            "open": typical,
            "high": typical,
            "low": typical,
            "close": typical,
            "volume": volume,
        },
        index=index,
    )


def _machine_row(report_text: str, label: str) -> list[int]:
    """러너 리포트의 기계 판독 표에서 두 종목 정수 값을 읽는다."""
    match = re.search(rf"^\| {label} \| (\d+) \| (\d+) \|$", report_text, re.MULTILINE)
    assert match is not None, f"리포트에 {label} 행이 없습니다"
    return [int(match.group(1)), int(match.group(2))]


def test_step0_runner_counts_full_combined_only(tmp_path: Path) -> None:
    etf_069500 = tmp_path / "069500.pkl"
    etf_229200 = tmp_path / "229200.pkl"
    _zlr_fixture_frame().to_pickle(etf_069500)
    _zlr_fixture_frame().to_pickle(etf_229200)
    out_path = tmp_path / "h015-step0.md"

    exit_code = main(
        [
            "--etf-069500",
            str(etf_069500),
            "--etf-229200",
            str(etf_229200),
            "--out",
            str(out_path),
        ]
    )

    assert exit_code == 0
    assert out_path.is_file()
    report_text = out_path.read_text(encoding="utf-8")
    # ADTV 미달 신호는 raw에서 제외되고 진단 카운트로만 남아야 한다.
    assert _machine_row(report_text, "raw_trigger_count") == [1, 1]
    assert _machine_row(report_text, "adtv_rejected_count") == [1, 1]
    # 양 종목이 같은 날 신호여도 종목별 effective에는 각각 1건씩 집계된다.
    assert _machine_row(report_text, "effective_entry_count") == [1, 1]
    assert "진단용 — GO 판정에 사용 금지" in report_text


def _union_effective_total(report_text: str) -> int:
    """리포트의 통합 effective_total(합집합) 값을 읽는다."""
    match = re.search(
        r"통합 effective_total\(두 종목 일자 합집합, 중복일 1회\): (\d+)", report_text
    )
    assert match is not None, "리포트에 통합 effective_total 행이 없습니다"
    return int(match.group(1))


def test_step0_runner_union_counts_duplicate_day_once(tmp_path: Path) -> None:
    base = _zlr_fixture_frame()
    # 두 번째 종목 캘린더에만 휴장일 2일을 둔다(신호일 이후 구간이라 신호일은 동일).
    other = base.drop(index=base.index[[100, 101]])
    assert not other.index.equals(base.index)
    etf_069500 = tmp_path / "069500.pkl"
    etf_229200 = tmp_path / "229200.pkl"
    base.to_pickle(etf_069500)
    other.to_pickle(etf_229200)
    out_path = tmp_path / "h015-step0.md"

    exit_code = main(
        [
            "--etf-069500",
            str(etf_069500),
            "--etf-229200",
            str(etf_229200),
            "--out",
            str(out_path),
        ]
    )

    assert exit_code == 0
    report_text = out_path.read_text(encoding="utf-8")
    # 같은 날 신호는 종목별로 각각 1건이지만 통합 union으로는 1건이다.
    assert _machine_row(report_text, "effective_entry_count") == [1, 1]
    assert _union_effective_total(report_text) == 1
    dup = re.search(r"합집합에서 제거된 건수: (\d+)", report_text)
    assert dup is not None and int(dup.group(1)) == 1


def test_step0_runner_rejects_oos_rows(tmp_path: Path) -> None:
    frame = _zlr_fixture_frame()
    oos_day = pd.DataFrame(
        {
            "open": [10_000.0],
            "high": [10_000.0],
            "low": [10_000.0],
            "close": [10_000.0],
            "volume": [FIXTURE_HIGH_VOLUME],
        },
        index=pd.DatetimeIndex([pd.Timestamp("2024-01-02")]),
    )
    etf_069500 = tmp_path / "069500.pkl"
    etf_229200 = tmp_path / "229200.pkl"
    pd.concat([frame, oos_day]).to_pickle(etf_069500)
    frame.to_pickle(etf_229200)
    out_path = tmp_path / "h015-step0.md"

    with pytest.raises(SystemExit) as excinfo:
        main(
            [
                "--etf-069500",
                str(etf_069500),
                "--etf-229200",
                str(etf_229200),
                "--out",
                str(out_path),
            ]
        )

    message = str(excinfo.value)
    assert "2024-01-02" in message
    assert str(etf_069500) in message
    # fail-closed: 리포트 파일이 생성되지 않아야 한다.
    assert not out_path.exists()


def test_step0_runner_rejects_insufficient_warmup(tmp_path: Path) -> None:
    # IS 이전 예열 14봉만 남긴 프레임은 WARMUP_BARS(30) 미만이므로 거부된다.
    short = _zlr_fixture_frame().iloc[20:]
    etf_069500 = tmp_path / "069500.pkl"
    etf_229200 = tmp_path / "229200.pkl"
    short.to_pickle(etf_069500)
    _zlr_fixture_frame().to_pickle(etf_229200)
    out_path = tmp_path / "h015-step0.md"

    with pytest.raises(SystemExit, match="예열 봉이 부족"):
        main(
            [
                "--etf-069500",
                str(etf_069500),
                "--etf-229200",
                str(etf_229200),
                "--out",
                str(out_path),
            ]
        )

    assert not out_path.exists()


def test_analyze_requires_exactly_two_codes() -> None:
    with pytest.raises(SystemExit, match="정확히 2종목 필요"):
        analyze(())
