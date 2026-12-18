"""KRX 기본 엔진 레짐 필터 (`CoreRegimeEngine`) 및 Step0 가드 단위 테스트."""

from __future__ import annotations

import math
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts import audit_core_regime_alignment, step0_core_regime
from src.backtest.engine import run_backtest
from src.regime.core_regime import (
    DEFAULT_CORE_REGIME_CONFIG,
    CoreRegimeConfig,
    CoreRegimeState,
    EngineRegime,
    RegimeSnapshot,
    build_regime_exposure_map,
    compute_market_features,
    evaluate_series,
    step_core_regime,
)


def _make_bench(closes: list[float], start: str = "2020-01-01") -> pd.DataFrame:
    """테스트용 기준 지수 OHLCV DataFrame을 생성한다."""
    dates = pd.bdate_range(start=start, periods=len(closes))
    arr = np.asarray(closes, dtype=float)
    return pd.DataFrame(
        {
            "open": arr,
            "high": arr * 1.005,
            "low": arr * 0.995,
            "close": arr,
            "volume": np.full(len(closes), 1_000_000.0, dtype=float),
        },
        index=dates,
    )


def test_fail_closed_during_warmup_and_nan() -> None:
    """예열 봉(200봉) 부족 및 NaN 입력 시 UNKNOWN으로 fail-closed 처리해야 한다."""
    df = _make_bench([10_000.0 + i * 5.0 for i in range(150)])
    snaps = evaluate_series(df)
    assert all(s.state == EngineRegime.UNKNOWN for s in snaps)
    assert all(not s.allow_new_entry and not s.allow_scale_in for s in snaps)
    assert all(s.max_gross_exposure == 0.0 for s in snaps)

    bad_snap, _ = step_core_regime(
        df.index[-1].date(),
        {"close": float("nan")},
        CoreRegimeState(),
    )
    assert bad_snap.state == EngineRegime.UNKNOWN


def _snapshots_equal(a: list[RegimeSnapshot], b: list[RegimeSnapshot]) -> bool:
    """NaN을 포함해 두 스냅샷 시퀀스의 비트 일치를 검증한다."""
    if len(a) != len(b):
        return False
    for sa, sb in zip(a, b, strict=True):
        da, db = asdict(sa), asdict(sb)
        if da.keys() != db.keys():
            return False
        for k in da:
            va, vb = da[k], db[k]
            if isinstance(va, float) and isinstance(vb, float):
                if math.isnan(va) and math.isnan(vb):
                    continue
                if va != vb:
                    return False
            elif va != vb:
                return False
    return True


def test_prefix_invariance_and_future_10x_shock() -> None:
    """미래 봉 10배 교란 및 절단 재실행 시 기준일 D 이전 스냅샷이 비트 일치해야 한다."""
    closes = [10_000.0 + i * 12.0 + (40.0 if i % 2 == 0 else -20.0) for i in range(260)]
    df = _make_bench(closes)
    snaps_full = evaluate_series(df)

    cut = 240
    snaps_cut = evaluate_series(df.iloc[:cut])
    assert _snapshots_equal(snaps_full[:cut], snaps_cut)

    shocked = df.copy()
    shocked.iloc[cut:, shocked.columns.get_loc("close")] *= 10.0
    snaps_shock = evaluate_series(shocked)
    assert _snapshots_equal(snaps_full[:cut], snaps_shock[:cut])


def test_trend_hysteresis_crisis_and_stress_transitions() -> None:
    """MA200 2일 확인·최소체류, CRISIS -5% 서킷브레이커, STRESS 비대칭 히스테리시스를 검증한다."""
    cfg = CoreRegimeConfig(
        ma_window=20,
        mom_window=10,
        hv_short=5,
        hv_long=15,
        er_window=10,
        trend_min_stay=3,
        stress_min_stay=3,
    )
    closes = [10_000.0 + i * 30.0 for i in range(40)]
    df = _make_bench(closes)
    snaps = evaluate_series(df, cfg=cfg)
    assert snaps[-1].state in (EngineRegime.NORMAL_TREND, EngineRegime.NORMAL_RANGE)
    assert snaps[-1].allow_new_entry is True

    # CRISIS -5% 이상 일간 급락 즉시 발동
    crash_df = df.copy()
    crash_df.iloc[-1, crash_df.columns.get_loc("close")] = closes[-2] * 0.94
    crash_snaps = evaluate_series(crash_df, cfg=cfg)
    assert crash_snaps[-1].state == EngineRegime.CRISIS
    assert crash_snaps[-1].forced_reduce_pct == 1.0
    assert crash_snaps[-1].allow_new_entry is False

    # STRESS 진입 후 min_stay 이전에는 해제되지 않음
    st = CoreRegimeState(trend_is_bull=True, confirmed_zone="above", trend_stay_bars=10)
    base_row = {
        "close": 11_000.0,
        "ma200": 10_000.0,
        "mom120": 0.10,
        "ma60": 10_500.0,
        "mom60": 0.05,
        "daily_ret": 0.002,
        "hv20_ann": 0.25,
        "hv_ratio": 1.35,
        "vol_scalar": 0.60,
        "kaufman_er": 0.40,
    }
    s1, st = step_core_regime(df.index[-1].date(), base_row, st, cfg=cfg)
    assert s1.state == EngineRegime.STRESS and not s1.allow_scale_in
    calm_row = {**base_row, "hv_ratio": 0.95}
    s2, st = step_core_regime(df.index[-1].date(), calm_row, st, cfg=cfg)
    assert s2.state == EngineRegime.STRESS  # stress_min_stay=3 미달 유지


def test_v1_low_vol_stress_suppression_and_fast_reclaim() -> None:
    """v1/v2: 저변동 강세장 STRESS 억제, 기본 비활성화(v2), 및 조기 회복(옵션)을 검증한다."""
    expected_min_hv20 = 0.18
    assert DEFAULT_CORE_REGIME_CONFIG.stress_min_hv20 == expected_min_hv20
    assert DEFAULT_CORE_REGIME_CONFIG.enable_fast_reclaim is False
    cfg = CoreRegimeConfig(
        stress_min_hv20=expected_min_hv20,
        enable_fast_reclaim=True,
        reclaim_confirm_days=3,
        trend_min_stay=2,
    )
    day = pd.Timestamp("2020-05-01").date()

    # 1. hv20_ann=0.12 (<0.18)이면 hv_ratio=1.50이어도 STRESS가 켜지지 않아야 함
    st_bull = CoreRegimeState(trend_is_bull=True, confirmed_zone="above", trend_stay_bars=10)
    low_vol_row = {
        "close": 11_000.0,
        "ma200": 10_000.0,
        "mom120": 0.10,
        "ma60": 10_500.0,
        "mom60": 0.05,
        "daily_ret": 0.002,
        "hv20_ann": 0.12,
        "hv_ratio": 1.50,
        "vol_scalar": 1.0,
        "kaufman_er": 0.40,
    }
    snap_low, _ = step_core_regime(day, low_vol_row, st_bull, cfg=cfg)
    assert snap_low.state == EngineRegime.NORMAL_TREND

    # 2. BEAR(MA200 아래) 상태에서 MA60 + 1%, mom60 > 0, hv_ratio <= 1.10 3일 유지 시 조기 회복
    st_bear = CoreRegimeState(trend_is_bull=False, confirmed_zone="below", trend_stay_bars=10)
    reclaim_row = {
        "close": 9_300.0,
        "ma200": 10_000.0,
        "mom120": -0.05,
        "ma60": 9_000.0,
        "mom60": 0.04,
        "daily_ret": 0.005,
        "hv20_ann": 0.16,
        "hv_ratio": 1.05,
        "vol_scalar": 0.90,
        "kaufman_er": 0.25,
    }
    for _ in range(2):
        s_wait, st_bear = step_core_regime(day, reclaim_row, st_bear, cfg=cfg)
        assert s_wait.state == EngineRegime.BEAR
    s_rec, st_bear = step_core_regime(day, reclaim_row, st_bear, cfg=cfg)
    assert s_rec.state == EngineRegime.NORMAL_RANGE
    assert s_rec.allow_new_entry is True
    assert st_bear.confirmed_zone == "reclaimed"

    # 3. 조기 회복 후에도 MA60 위면 유지, MA60 - 1% 이탈 2일 확인 시 BEAR로 복귀
    s_hold, st_bear = step_core_regime(day, reclaim_row, st_bear, cfg=cfg)
    assert s_hold.state == EngineRegime.NORMAL_RANGE
    fail_row = {**reclaim_row, "close": 8_800.0, "mom60": -0.02}
    for _ in range(2):
        _, st_bear = step_core_regime(day, fail_row, st_bear, cfg=cfg)
    s_back, _ = step_core_regime(day, fail_row, st_bear, cfg=cfg)
    assert s_back.state == EngineRegime.BEAR


def test_graceful_degradation_when_breadth_none() -> None:
    """3축 breadth_60이 None이어도 1+2축만으로 정상 판정해야 한다."""
    closes = [10_000.0 + i * 15.0 for i in range(240)]
    df = _make_bench(closes)
    feats = compute_market_features(df)
    assert not feats.empty
    snaps = evaluate_series(df, breadth_60=None)
    assert snaps[-1].breadth_60 is None
    assert snaps[-1].state != EngineRegime.UNKNOWN


def test_step0_oos_pickle_fails_closed(tmp_path: Path) -> None:
    """OOS(2024-01-01+) 행이 포함된 피클 적재 시 즉시 SystemExit로 중단한다."""
    leaked = _make_bench([10_000.0] * 10, start="2023-12-25")
    p = tmp_path / "leaked.pkl"
    leaked.to_pickle(p)
    with pytest.raises(SystemExit, match="OOS 행 탐지"):
        step0_core_regime.main(["--bench", str(p), "--out", str(tmp_path / "out.md")])


def test_confusion_percentages_and_audit_oos_guard(tmp_path: Path) -> None:
    """혼동행렬(%) 산출 정확도 및 정합성 감사 스크립트 OOS fail-closed 가드를 검증한다."""
    cm = audit_core_regime_alignment.compute_confusion_percentages(
        actual_positive=[True, True, False, False],
        predicted_positive=[True, False, True, False],
    )
    expected_half = 50.0
    assert cm["accuracy_pct"] == expected_half
    assert cm["recall_pct"] == expected_half
    assert cm["precision_pct"] == expected_half
    assert cm["false_alarm_pct"] == expected_half

    leaked = _make_bench([10_000.0] * 10, start="2023-12-25")
    p = tmp_path / "leaked.pkl"
    leaked.to_pickle(p)
    with pytest.raises(SystemExit, match="OOS 행 탐지"):
        audit_core_regime_alignment.main(["--bench", str(p), "--out", str(tmp_path / "align.md")])

    # --kq150 OOS 누수 차단 + 정상 합성 IS 파일(2015~2023)로 고원/교차/반분 섹션 출력 검증
    valid_bench = _make_bench([10_000.0 + i * 2.0 for i in range(2300)], start="2015-03-02")
    valid_kq = _make_bench([10_000.0 + i * 1.5 for i in range(2300)], start="2015-03-02")
    pb = tmp_path / "bench_ok.pkl"
    pk = tmp_path / "kq_ok.pkl"
    valid_bench.to_pickle(pb)
    valid_kq.to_pickle(pk)
    with pytest.raises(SystemExit, match="OOS 행 탐지"):
        audit_core_regime_alignment.main(
            ["--bench", str(pb), "--kq150", str(p), "--out", str(tmp_path / "align2.md")]
        )

    out_md = tmp_path / "align_ok.md"
    audit_core_regime_alignment.main(
        ["--bench", str(pb), "--kq150", str(pk), "--out", str(out_md)]
    )
    text = out_md.read_text(encoding="utf-8")
    assert "고원(Plateau)" in text
    assert "교차 정합성" in text
    assert "반분 IS" in text


def test_build_regime_exposure_map_bounds() -> None:
    """build_regime_exposure_map은 [0.0, 1.0] 범위의 날짜별 노출 맵을 반환한다."""
    closes = [10_000.0 + i * 15.0 for i in range(230)]
    df = _make_bench(closes)
    exp_map = build_regime_exposure_map(df)
    assert len(exp_map) == len(df)
    assert all(0.0 <= v <= 1.0 for v in exp_map.values())
    first_day = df.index[0].date()
    last_day = df.index[-1].date()
    assert exp_map[first_day] == 0.0
    assert exp_map[last_day] > 0.0


def test_run_backtest_core_regime_gate_blocks_and_liquidates() -> None:
    """core_regime_market 연동 시 UNKNOWN 차단, 정상장 진입, CRISIS 다음날 시가 청산을 검증한다."""
    n_days = 260
    dates = pd.bdate_range(start="2020-01-01", periods=n_days)
    # 기준 지수: 225일까지 완만 상승 -> 226일 -7% 급락(CRISIS)
    bench_closes = [10_000.0 + i * 12.0 for i in range(n_days)]
    bench_closes[226] = bench_closes[225] * 0.93
    for j in range(227, n_days):
        bench_closes[j] = bench_closes[226] * 0.99
    bench = pd.DataFrame(
        {
            "open": bench_closes,
            "high": [c * 1.005 for c in bench_closes],
            "low": [c * 0.995 for c in bench_closes],
            "close": bench_closes,
            "volume": [1_000_000.0] * n_days,
        },
        index=dates,
    )

    # 개별주: 220일까지 완만 상승(> MA200 유지) 후 3일 급락(RSI2 < 15 & R5 < -3%) 유발
    stock_closes = [50_000.0 + i * 100.0 for i in range(n_days)]
    for k in range(221, 224):
        stock_closes[k] = stock_closes[k - 1] * 0.98
    for k in range(224, n_days):
        stock_closes[k] = stock_closes[k - 1] * 1.002
    stock_df = pd.DataFrame(
        {
            "open": stock_closes,
            "high": [c * 1.01 for c in stock_closes],
            "low": [c * 0.99 for c in stock_closes],
            "close": stock_closes,
            "volume": [500_000.0] * n_days,
        },
        index=dates,
    )
    universe = {ts.date(): ["005930"] for ts in dates[210:]}

    out_plain = run_backtest(
        {"005930": stock_df},
        universe,
        capital=20_000_000,
        use_kmomentum=True,
        strategy="short_reversion",
        core_regime_market=None,
    )
    out_gated = run_backtest(
        {"005930": stock_df},
        universe,
        capital=20_000_000,
        use_kmomentum=True,
        strategy="short_reversion",
        core_regime_market=bench,
        core_regime_config=DEFAULT_CORE_REGIME_CONFIG,
    )
    assert out_plain.summary.total_trades >= 1
    assert out_gated.summary.total_trades >= 1
    # CRISIS 발생일(dates[226]) 다음날 시가(dates[227])에 강제 청산(PORTFOLIO_STOP) 확인
    crisis_next_day = dates[227].date()
    assert any(
        t.exit_date == crisis_next_day and t.exit_reason.value == "portfolio_stop"
        for t in out_gated.trades
    )
    # 227일 이후(BEAR/CRISIS) 신규 진입 0건
    assert all(t.entry_date <= dates[226].date() for t in out_gated.trades)
