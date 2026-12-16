"""H-016 후보(Track E/S) Step0 PIT 정제·수급 신호·OOS 봉인 단위 테스트."""

from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from scripts.step0_h016_flow_tiers import main
from src.collector.dart_qmj_pit import QmjPitRecord, ShareCountPitRecord
from src.research.flow_tier_signals import (
    ADTV_FLOOR,
    FlowTierConfig,
    build_tier12_baskets,
    compute_basket_flow_regime,
    compute_stock_entry_candidates,
    etf_flow_entry_bars,
    index_qmj_by_code,
    qmj_health_ok,
    sanitize_share_records_causal,
)

EXPECTED_TIER1_LEN = 50
EXPECTED_TIER2_LEN = 10
EXPECTED_RAW_CANDIDATES = 5
EXPECTED_CAPPED_CANDIDATES = 4


def _make_pullback_rebound_frame(
    dates: pd.DatetimeIndex,
    *,
    base_price: float = 10_000.0,
    volume: float = 1_000_000.0,
) -> pd.DataFrame:
    """MA60 상승 추세 끝부분에 5일 눌림 후 반등 패턴이 나오는 합성 일봉."""
    n = len(dates)
    closes = [base_price + i * 20.0 for i in range(n)]
    # 마지막 5봉: [D-4, D-3, D-2, D-1, D] -> 눌림 후 D에 반등 & > MA5
    closes[-5] = closes[-6] + 100.0
    closes[-4] = closes[-5] - 120.0
    closes[-3] = closes[-4] - 120.0
    closes[-2] = closes[-3] - 120.0
    closes[-1] = closes[-5] + 200.0
    return pd.DataFrame(
        {
            "open": [c - 10.0 for c in closes],
            "high": [c + 50.0 for c in closes],
            "low": [c - 50.0 for c in closes],
            "close": closes,
            "volume": [volume] * n,
        },
        index=dates,
    )


def test_sanitize_keeps_real_split_and_drops_unit_error() -> None:
    """50:1 액면분할은 시총이 연속이므로 보존하고 1,000배 단위 오류 공시는 제거한다."""
    recs = [
        ShareCountPitRecord("005930", 2017, "11011", "r1", date(2017, 3, 31), 100_000_000.0),
        ShareCountPitRecord("005930", 2018, "11012", "r2", date(2018, 8, 14), 5_000_000_000.0),
        ShareCountPitRecord("006490", 2023, "11012", "r3", date(2023, 11, 8), 100_000_000.0),
        ShareCountPitRecord("006490", 2023, "11014", "r4", date(2023, 11, 14), 100_000_000_000.0),
    ]
    unadj = {
        "005930": {date(2017, 3, 31): 2_500_000.0, date(2018, 8, 14): 50_000.0},
        "006490": {date(2023, 11, 8): 1_200.0, date(2023, 11, 14): 1_200.0},
    }
    cleaned, dropped = sanitize_share_records_causal(recs, unadj)
    assert dropped == 1
    assert [(r.code, r.available_date) for r in cleaned] == [
        ("005930", date(2017, 3, 31)),
        ("005930", date(2018, 8, 14)),
        ("006490", date(2023, 11, 8)),
    ]


def test_build_tier12_baskets_splits_top50_and_next50() -> None:
    """PIT 시총 순위대로 Tier 1과 Tier 2가 비중첩 분할된다."""
    recs = [
        ShareCountPitRecord(
            f"{100000 + i:06d}", 2020, "11011", f"r{i}", date(2020, 3, 31), 1_000_000.0
        )
        for i in range(60)
    ]
    unadj = {f"{100000 + i:06d}": {date(2020, 4, 1): float(100_000 - i * 100)} for i in range(60)}
    baskets, dropped = build_tier12_baskets(
        recs, unadj, [date(2020, 4, 1)], tier1_size=50, tier2_size=100
    )
    assert dropped == 0
    t1, t2 = baskets[date(2020, 4, 1)]
    assert len(t1) == EXPECTED_TIER1_LEN
    assert len(t2) == EXPECTED_TIER2_LEN
    assert t1[0] == "100000"
    assert t2[0] == "100050"
    assert set(t1).isdisjoint(set(t2))


def test_basket_flow_regime_is_causal_and_checks_breadth() -> None:
    """수급 레짐은 미래 절단 시 앞부분 결과가 비트 동일해야 하며 Breadth 하한을 지킨다."""
    dates = pd.bdate_range("2020-01-02", periods=30)
    baskets = {date(2020, 1, 2): (["000001", "000002"], ["000003"])}
    flows = {
        "000001": pd.DataFrame({"net_sum": [100.0] * 30}, index=dates),
        "000002": pd.DataFrame({"net_sum": [50.0] * 30}, index=dates),
        "000003": pd.DataFrame({"net_sum": [-10.0] * 30}, index=dates),
    }
    full = compute_basket_flow_regime(flows, baskets, dates)
    prefix = compute_basket_flow_regime(
        {k: v.iloc[:22] for k, v in flows.items()}, baskets, dates[:22]
    )
    pd.testing.assert_frame_equal(full.iloc[:22], prefix)
    assert bool(full["regime_ok"].iloc[-1]) is True
    assert math.isclose(float(full["flow_breadth_20"].iloc[-1]), 2.0 / 3.0)


def test_etf_flow_entry_bars_requires_regime_and_pullback_rebound() -> None:
    """Track E는 수급 레짐이 False이면 가격 조건이 맞아도 진입을 차단한다."""
    dates = pd.bdate_range("2020-01-02", periods=80)
    df = _make_pullback_rebound_frame(dates)
    regime_on = pd.DataFrame({"regime_ok": [True] * len(dates)}, index=dates)
    regime_off = pd.DataFrame({"regime_ok": [False] * len(dates)}, index=dates)

    sig_on = etf_flow_entry_bars(df, regime_on)
    sig_off = etf_flow_entry_bars(df, regime_off)
    assert bool(sig_on.iloc[-1]) is True
    assert not bool(sig_off.any())


def test_qmj_freshness_150_days_covers_q3_to_annual_gap() -> None:
    """11월 14일 3분기 공시가 익년 3월 20일(126일 경과)에도 유효하게 통과한다."""
    recs = [
        QmjPitRecord(
            code="005930",
            bsns_year=2022,
            reprt_code="11014",
            fs_div="CFS",
            rcept_no="202211140001",
            available_date=date(2022, 11, 14),
            assets=100.0,
            liabilities=40.0,
            equity=60.0,
            debt_ratio=66.7,
            revenue=100.0,
            revenue_prev=90.0,
            revenue_add=None,
            revenue_prev_add=None,
            operating_income=20.0,
            operating_income_prev=15.0,
            operating_income_add=None,
            operating_income_prev_add=None,
            net_income=15.0,
            net_income_prev=10.0,
            net_income_add=None,
            net_income_prev_add=None,
        )
    ]
    indexed = index_qmj_by_code(recs)
    assert qmj_health_ok(indexed, "005930", date(2023, 3, 20)) is True
    assert qmj_health_ok(indexed, "005930", date(2023, 5, 1)) is False


def test_track_s_ranks_tier1_above_tier2_and_caps_4_slots() -> None:
    """Track S는 Tier 1을 Tier 2보다 우선하고 최대 4슬롯까지만 선정한다."""
    dates = pd.bdate_range("2020-01-02", periods=80)
    baskets = {date(2020, 1, 2): (["000010", "000020"], ["000030", "000040", "000050"])}
    stock_frames = {
        c: _make_pullback_rebound_frame(dates)
        for c in ("000010", "000020", "000030", "000040", "000050")
    }
    flow_frames = {
        "000010": pd.DataFrame({"net_sum": [10.0] * 80}, index=dates),
        "000020": pd.DataFrame({"net_sum": [20.0] * 80}, index=dates),
        "000030": pd.DataFrame({"net_sum": [999.0] * 80}, index=dates),
        "000040": pd.DataFrame({"net_sum": [500.0] * 80}, index=dates),
        "000050": pd.DataFrame({"net_sum": [100.0] * 80}, index=dates),
    }
    qmj = index_qmj_by_code(
        [
            QmjPitRecord(
                code=c,
                bsns_year=2020,
                reprt_code="11011",
                fs_div="CFS",
                rcept_no="202003300001",
                available_date=date(2020, 3, 30),
                assets=100.0,
                liabilities=50.0,
                equity=50.0,
                debt_ratio=100.0,
                revenue=100.0,
                revenue_prev=80.0,
                revenue_add=None,
                revenue_prev_add=None,
                operating_income=10.0,
                operating_income_prev=8.0,
                operating_income_add=None,
                operating_income_prev_add=None,
                net_income=8.0,
                net_income_prev=6.0,
                net_income_add=None,
                net_income_prev_add=None,
            )
            for c in stock_frames
        ]
    )
    by_day, counts = compute_stock_entry_candidates(
        stock_frames,
        flow_frames,
        baskets,
        qmj,
        dates,
        start=dates[-1],
        end=dates[-1],
        cfg=FlowTierConfig(max_slots=EXPECTED_CAPPED_CANDIDATES),
    )
    selected = [c.code for c in by_day[dates[-1]]]
    assert selected == ["000020", "000010", "000030", "000040"]
    assert counts["raw_candidates"] == EXPECTED_RAW_CANDIDATES
    assert counts["capped_candidates"] == EXPECTED_CAPPED_CANDIDATES


def test_step0_runner_fail_closed_on_oos_data(tmp_path: Path) -> None:
    """IS_END(2023-12-31) 이후 봉이 포함된 ETF 피클은 리포트 미생성 + SystemExit로 중단한다."""
    oos_dates = pd.bdate_range("2015-10-01", "2024-01-05")
    frame = _make_pullback_rebound_frame(oos_dates, volume=ADTV_FLOOR)
    p0 = tmp_path / "069500.pkl"
    p1 = tmp_path / "229200.pkl"
    pb = tmp_path / "102110.pkl"
    frame.to_pickle(p0)
    frame.to_pickle(p1)
    frame.to_pickle(pb)
    pit_path = tmp_path / "pit.json"
    pit_path.write_text(
        json.dumps({"share_records": [], "unadjusted_closes": {}}), encoding="utf-8"
    )
    qmj_path = tmp_path / "qmj.json"
    qmj_path.write_text(json.dumps({"records": []}), encoding="utf-8")
    out_md = tmp_path / "report.md"

    with pytest.raises(SystemExit):
        main(
            [
                "--etf-069500",
                str(p0),
                "--etf-229200",
                str(p1),
                "--bench-file",
                str(pb),
                "--stocks-dir",
                str(tmp_path),
                "--flow-cache",
                str(tmp_path),
                "--pit-mcap",
                str(pit_path),
                "--dart-qmj",
                str(qmj_path),
                "--out",
                str(out_md),
            ]
        )
    assert not out_md.exists()
