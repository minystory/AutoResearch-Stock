"""H-006 PIT 시총·재무 안전망 + 수급·저변동 알파 패널 빌더 단위 테스트."""

from __future__ import annotations

import math
from datetime import date
from statistics import NormalDist

import numpy as np
import pandas as pd
import pytest

from src.collector.dart_qmj_pit import DEFAULT_FLOW_UNIT_SCALE, QmjPitRecord, ShareCountPitRecord
from src.collector.h006_signal_pit import (
    DEFAULT_FLOW_WINDOW,
    DEFAULT_FRESHNESS_TRADING_DAYS,
    DEFAULT_MAX_DEBT_RATIO,
    DEFAULT_MIN_ADTV20,
    DEFAULT_MIN_FLOW_CONSISTENCY,
    DEFAULT_PIT_MCAP_TOP_N,
    DEFAULT_REBALANCE_MONTH_DAYS,
    DEFAULT_WINSOR_LIMITS,
    H006PreparedPanels,
    build_h006_panels,
    compute_flow_lowvol_scores,
)

BASE_PRICE_KRW = 50_000.0
DEFAULT_VOLUME = 100_000.0  # 50,000 * 100,000 = 50억 원 (>= 20억)
LOW_VOLUME = 10_000.0  # 50,000 * 10,000 = 5억 원 (< 20억)

EXPECTED_TOP_N = 150
EXPECTED_MIN_ADTV20 = 2_000_000_000.0
EXPECTED_MAX_DEBT_RATIO = 200.0
EXPECTED_FRESHNESS_DAYS = 65
EXPECTED_FLOW_WINDOW = 60
EXPECTED_MIN_CONSISTENCY = 0.50
EXPECTED_WINSOR_LOW = 0.01
EXPECTED_WINSOR_HIGH = 0.99
EXPECTED_FLOW_SCALE = 1_000_000.0

EXPECTED_ZERO = 0.0
EXPECTED_HALF = 0.5
EXPECTED_ONE = 1.0
EXPECTED_THREE_QUARTERS = 0.75
EXPECTED_TWO = 2
EXPECTED_THREE = 3
EXPECTED_FOUR = 4
EXPECTED_OUTLIER_COUNT = 105
CONSISTENCY_HIGH_DAYS = 36
CONSISTENCY_EXACT_DAYS = 30
CONSISTENCY_LOW_DAYS = 29
CONSISTENCY_NEG_DAYS = 35
FRESHNESS_EXACT_PASS_OFFSET = 65
FRESHNESS_EXACT_FAIL_OFFSET = 66
MISSING_BAR_OFFSET = 10
BAD_OPEN_OFFSET = 5
BAD_CLOSE_OFFSET = 4
BAD_VOLUME_OFFSET = 3
CUSTOM_SHORT_FLOW_WINDOW = 5


def _qmj_rec(  # noqa: PLR0913 — 테스트 픽스처 필드 조합 편의
    code: str,
    year: int,
    reprt_code: str,
    avail: date,
    *,
    fs_div: str = "CFS",
    assets: float | None = 2_000.0,
    equity: float | None = 1_000.0,
    debt_ratio: float | None = 80.0,
    oi: float | None = 200.0,
    oi_prev: float | None = 100.0,
    oi_add: float | None = None,
    oi_prev_add: float | None = None,
    ni: float | None = 150.0,
    ni_prev: float | None = 80.0,
    rcept_suffix: str = "000001",
) -> QmjPitRecord:
    """테스트용 QmjPitRecord를 생성한다."""
    return QmjPitRecord(
        code=code,
        bsns_year=year,
        reprt_code=reprt_code,
        fs_div=fs_div,
        rcept_no=avail.strftime("%Y%m%d") + rcept_suffix,
        available_date=avail,
        assets=assets,
        liabilities=None,
        equity=equity,
        debt_ratio=debt_ratio,
        revenue=None,
        revenue_prev=None,
        revenue_add=None,
        revenue_prev_add=None,
        operating_income=oi,
        operating_income_prev=oi_prev,
        operating_income_add=oi_add,
        operating_income_prev_add=oi_prev_add,
        net_income=ni,
        net_income_prev=ni_prev,
        net_income_add=None,
        net_income_prev_add=None,
    )


def _share_rec(
    code: str,
    year: int,
    reprt_code: str,
    avail: date,
    common_shares: float,
) -> ShareCountPitRecord:
    """테스트용 ShareCountPitRecord를 생성한다."""
    return ShareCountPitRecord(
        code=code,
        bsns_year=year,
        reprt_code=reprt_code,
        rcept_no=avail.strftime("%Y%m%d") + "000001",
        available_date=avail,
        common_shares=common_shares,
    )


def _make_price_frame(
    idx: pd.DatetimeIndex,
    *,
    amp: float = 0.005,
    volume: float = DEFAULT_VOLUME,
    flat: bool = False,
) -> pd.DataFrame:
    """변동성이 0이 아니거나 평탄한 일봉 DataFrame을 생성한다."""
    if flat:
        close_arr = np.full(len(idx), BASE_PRICE_KRW, dtype=float)
    else:
        close_arr = BASE_PRICE_KRW * (1.0 + amp * np.sin(np.arange(len(idx), dtype=float) + 0.3))
    return pd.DataFrame(
        {
            "open": close_arr.copy(),
            "high": close_arr * 1.01,
            "low": close_arr * 0.99,
            "close": close_arr,
            "volume": np.full(len(idx), volume, dtype=float),
        },
        index=idx,
    )


def _make_flow_frame(idx: pd.DatetimeIndex, values: np.ndarray | float) -> pd.DataFrame:
    """외국인·기관 합산 수급 DataFrame을 생성한다."""
    arr = np.full(len(idx), float(values)) if np.isscalar(values) else np.asarray(values, float)
    return pd.DataFrame(
        {
            "foreign_net": arr * EXPECTED_HALF,
            "inst_net": arr * EXPECTED_HALF,
            "net_sum": arr,
        },
        index=idx,
    )


def _manual_rank_z(
    values: dict[str, float],
    winsor_limits: tuple[float, float],
) -> dict[str, float]:
    """단일 지표의 Rank Z-Score를 독립적으로 수계산해 기대값 검증에 사용한다."""
    ordered = {k: values[k] for k in sorted(values)}
    n = len(ordered)
    if n < EXPECTED_TWO:
        return dict.fromkeys(ordered, EXPECTED_ZERO)
    series = pd.Series(ordered, dtype=float)
    low_q, high_q = winsor_limits
    clipped = series.clip(lower=float(series.quantile(low_q)), upper=float(series.quantile(high_q)))
    ranks = clipped.rank(method="average")
    norm = NormalDist()
    z_raw = np.array([norm.inv_cdf(float(r) / (n + 1.0)) for r in ranks], dtype=float)
    std = float(np.std(z_raw, ddof=0))
    if not math.isfinite(std) or std <= EXPECTED_ZERO:
        return dict.fromkeys(ordered, EXPECTED_ZERO)
    z_norm = (z_raw - float(np.mean(z_raw))) / std
    return {code: float(val) for code, val in zip(ordered, z_norm, strict=True)}


def test_h006_constants_and_causality_freshness_safety_net() -> None:
    """공개 상수 기본값·미래 공시 차단(인과성)·65거래일 공시 신선도 경계를 검증한다."""
    assert DEFAULT_REBALANCE_MONTH_DAYS == ("04-01", "05-16", "08-16", "11-16")
    assert DEFAULT_PIT_MCAP_TOP_N == EXPECTED_TOP_N
    assert DEFAULT_MIN_ADTV20 == EXPECTED_MIN_ADTV20
    assert DEFAULT_MAX_DEBT_RATIO == EXPECTED_MAX_DEBT_RATIO
    assert DEFAULT_FRESHNESS_TRADING_DAYS == EXPECTED_FRESHNESS_DAYS
    assert DEFAULT_FLOW_WINDOW == EXPECTED_FLOW_WINDOW
    assert DEFAULT_MIN_FLOW_CONSISTENCY == EXPECTED_MIN_CONSISTENCY
    assert DEFAULT_WINSOR_LIMITS == (EXPECTED_WINSOR_LOW, EXPECTED_WINSOR_HIGH)
    assert DEFAULT_FLOW_UNIT_SCALE == EXPECTED_FLOW_SCALE

    idx = pd.bdate_range("2022-01-03", "2022-06-30")
    days = [ts.date() for ts in idx]
    rebal_day = date(2022, 5, 16)
    pos_rebal = days.index(rebal_day)
    avail_65 = days[pos_rebal - FRESHNESS_EXACT_PASS_OFFSET]
    avail_66 = days[pos_rebal - FRESHNESS_EXACT_FAIL_OFFSET]

    # 000010: 미래 정정공시(available_date > rebal_day)는 적자지만 과거 흑자 공시만 사용
    # 000020: 직전 공시 65거래일 경과(통과) + 미래 공시 무시
    # 000030: 직전 공시 66거래일 경과(제외) + 미래 공시 무시
    # 000040: 기준일 이전 공시 없음(미래 공시만 존재 -> 제외)
    codes = ["000010", "000020", "000030", "000040"]
    prices = {c: _make_price_frame(idx, amp=0.004 * (i + 1)) for i, c in enumerate(codes)}
    unadjusted_prices = {c: {rebal_day: BASE_PRICE_KRW} for c in codes}
    flows = {c: _make_flow_frame(idx, 20.0) for c in codes}
    share_records = [_share_rec(c, 2022, "11013", date(2022, 5, 13), 1_000.0) for c in codes]

    qmj_records = [
        _qmj_rec("000010", 2021, "11011", date(2022, 3, 30), oi=300.0),
        _qmj_rec(
            "000010",
            2022,
            "11013",
            date(2022, 5, 13),
            oi=80.0,
            oi_prev=60.0,
            oi_add=80.0,
            oi_prev_add=60.0,
        ),
        _qmj_rec(
            "000010",
            2022,
            "11012",
            date(2022, 5, 17),
            debt_ratio=350.0,
            oi=-900.0,
            oi_add=-900.0,
            oi_prev_add=100.0,
        ),
        _qmj_rec("000020", 2021, "11011", avail_65, oi=250.0),
        _qmj_rec("000020", 2022, "11013", date(2022, 5, 17), oi=-500.0),
        _qmj_rec("000030", 2021, "11011", avail_66, oi=250.0),
        _qmj_rec("000030", 2022, "11013", date(2022, 5, 17), oi=400.0),
        _qmj_rec("000040", 2022, "11011", date(2022, 5, 17), oi=400.0),
    ]

    panels = build_h006_panels(
        prices=prices,
        unadjusted_prices=unadjusted_prices,
        days=days,
        rebalance_days=[rebal_day],
        qmj_records=qmj_records,
        share_records=share_records,
        flows=flows,
        pit_mcap_top_n=EXPECTED_FOUR,
    )
    assert isinstance(panels, H006PreparedPanels)
    assert panels.investable_universe[rebal_day] == ["000010", "000020"]
    assert panels.long_eligible_universe[rebal_day] == ["000010", "000020"]


def test_h006_financial_liquidity_and_contiguous_bar_filters() -> None:
    """부채비율·자본·TTM영업이익·fs_div불일치·60일결측/정지·ADTV20·평탄주가 제외를 검증한다."""
    idx = pd.bdate_range("2022-02-01", "2022-06-30")
    days = [ts.date() for ts in idx]
    rebal_day = date(2022, 5, 16)
    pos_rebal = days.index(rebal_day)
    drop_ts = pd.Timestamp(days[pos_rebal - MISSING_BAR_OFFSET])
    bad_open_ts = pd.Timestamp(days[pos_rebal - BAD_OPEN_OFFSET])
    bad_close_ts = pd.Timestamp(days[pos_rebal - BAD_CLOSE_OFFSET])
    bad_vol_ts = pd.Timestamp(days[pos_rebal - BAD_VOLUME_OFFSET])

    # 000010: 정상 1Q(11013), 000011: assets=None·ni=None 이어도 H-006 안전망(11012) 통과
    # 000012: 3Q(11014) TTM 영업이익 > 0 통과
    # 000020: debt_ratio=201.0 > 200.0 제외
    # 000030: equity=0.0 <= 0.0 제외
    # 000040: TTM 영업이익 <= 0 제외
    # 000050: 1Q CFS vs 전년 FY OFS (fs_div 불일치) 제외
    # 000060: 최근 60일 중 1봉 누락 제외
    # 000070/000071/000072: 최근 60일 중 open<=0 / close<=0 / volume<0 제외
    # 000080: ADTV20 < 20억 제외, 000090: 종가 평탄(vol60 == 0.0) 제외
    codes = [
        "000010",
        "000011",
        "000012",
        "000020",
        "000030",
        "000040",
        "000050",
        "000060",
        "000070",
        "000071",
        "000072",
        "000080",
        "000090",
    ]
    prices: dict[str, pd.DataFrame] = {}
    for i, code in enumerate(codes):
        if code == "000080":
            prices[code] = _make_price_frame(idx, amp=0.005, volume=LOW_VOLUME)
        elif code == "000090":
            prices[code] = _make_price_frame(idx, flat=True)
        else:
            frame = _make_price_frame(idx, amp=0.003 * (i + 1))
            if code == "000060":
                frame = frame.drop(index=[drop_ts])
            elif code == "000070":
                frame.loc[bad_open_ts, "open"] = EXPECTED_ZERO
            elif code == "000071":
                frame.loc[bad_close_ts, "close"] = -1.0
            elif code == "000072":
                frame.loc[bad_vol_ts, "volume"] = -10.0
            prices[code] = frame

    unadjusted_prices = {c: {rebal_day: BASE_PRICE_KRW} for c in codes}
    flows = {c: _make_flow_frame(idx, 15.0) for c in codes}
    share_records = [_share_rec(c, 2022, "11013", date(2022, 5, 13), 1_000.0) for c in codes]

    qmj_records: list[QmjPitRecord] = [
        _qmj_rec("000010", 2021, "11011", date(2022, 3, 30), oi=200.0),
        _qmj_rec(
            "000010",
            2022,
            "11013",
            date(2022, 5, 13),
            debt_ratio=200.0,
            oi=60.0,
            oi_prev=50.0,
        ),
        _qmj_rec("000011", 2021, "11011", date(2022, 3, 30), assets=None, oi=200.0, ni=None),
        _qmj_rec(
            "000011",
            2022,
            "11012",
            date(2022, 5, 13),
            assets=None,
            equity=500.0,
            debt_ratio=150.0,
            oi=None,
            oi_prev=None,
            oi_add=120.0,
            oi_prev_add=100.0,
            ni=None,
            ni_prev=None,
        ),
        _qmj_rec("000012", 2021, "11011", date(2022, 3, 30), oi=150.0),
        _qmj_rec(
            "000012",
            2022,
            "11014",
            date(2022, 5, 13),
            oi=None,
            oi_prev=None,
            oi_add=90.0,
            oi_prev_add=80.0,
        ),
        _qmj_rec("000020", 2021, "11011", date(2022, 3, 30), oi=200.0),
        _qmj_rec(
            "000020",
            2022,
            "11013",
            date(2022, 5, 13),
            debt_ratio=201.0,
            oi=60.0,
            oi_prev=50.0,
        ),
        _qmj_rec("000030", 2021, "11011", date(2022, 3, 30), oi=200.0),
        _qmj_rec(
            "000030",
            2022,
            "11013",
            date(2022, 5, 13),
            equity=0.0,
            debt_ratio=50.0,
            oi=60.0,
            oi_prev=50.0,
        ),
        _qmj_rec("000040", 2021, "11011", date(2022, 3, 30), oi=100.0),
        _qmj_rec(
            "000040",
            2022,
            "11013",
            date(2022, 5, 13),
            oi=20.0,
            oi_prev=150.0,
            oi_add=20.0,
            oi_prev_add=150.0,
        ),
        _qmj_rec("000050", 2021, "11011", date(2022, 3, 30), fs_div="OFS", oi=200.0),
        _qmj_rec(
            "000050",
            2022,
            "11013",
            date(2022, 5, 13),
            fs_div="CFS",
            oi=60.0,
            oi_prev=50.0,
        ),
    ]
    for c in ["000060", "000070", "000071", "000072", "000080", "000090"]:
        qmj_records.extend(
            [
                _qmj_rec(c, 2021, "11011", date(2022, 3, 30), oi=200.0),
                _qmj_rec(c, 2022, "11013", date(2022, 5, 13), oi=60.0, oi_prev=50.0),
            ]
        )

    panels = build_h006_panels(
        prices=prices,
        unadjusted_prices=unadjusted_prices,
        days=days,
        rebalance_days=[rebal_day],
        qmj_records=qmj_records,
        share_records=share_records,
        flows=flows,
        pit_mcap_top_n=len(codes),
    )
    assert panels.investable_universe[rebal_day] == ["000010", "000011", "000012"]


def test_compute_flow_lowvol_scores_rank_zscore_and_winsorization() -> None:
    """Rank Z-Score·동일가중 0.5 합산·극단값 (0.01, 0.99) 윈저화 및 퇴화 케이스를 검증한다."""
    raw = {
        "000040": (0.10, -0.04),
        "000010": (0.80, -0.01),
        "000020": (0.40, -0.02),
        "000030": (0.20, -0.03),
        "000099": (float("nan"), -0.01),
        "000098": (0.50, float("inf")),
    }
    scores = compute_flow_lowvol_scores(raw)
    assert list(scores.keys()) == ["000010", "000020", "000030", "000040"]

    valid_flow = {c: raw[c][0] for c in scores}
    valid_lowvol = {c: raw[c][1] for c in scores}
    exp_z_flow = _manual_rank_z(valid_flow, DEFAULT_WINSOR_LIMITS)
    exp_z_lowvol = _manual_rank_z(valid_lowvol, DEFAULT_WINSOR_LIMITS)
    for code in scores:
        expected = EXPECTED_HALF * exp_z_flow[code] + EXPECTED_HALF * exp_z_lowvol[code]
        assert scores[code] == pytest.approx(expected)
    assert scores["000010"] > scores["000020"] > scores["000030"] > scores["000040"]

    assert compute_flow_lowvol_scores({}) == {}
    assert compute_flow_lowvol_scores({"000010": (0.2, -0.01)}) == {"000010": EXPECTED_ZERO}
    assert compute_flow_lowvol_scores({"A": (1.0, -0.02), "B": (1.0, -0.02)}) == {
        "A": EXPECTED_ZERO,
        "B": EXPECTED_ZERO,
    }

    outlier_metrics: dict[str, tuple[float, float]] = {}
    for i in range(EXPECTED_OUTLIER_COUNT):
        code = f"{i:06d}"
        flow_val = float(i)
        if i == EXPECTED_OUTLIER_COUNT - 1:
            flow_val = 1.0e9
        elif i == EXPECTED_OUTLIER_COUNT - EXPECTED_TWO:
            flow_val = 1.0e6
        elif i == 0:
            flow_val = -1.0e9
        elif i == 1:
            flow_val = -1.0e6
        outlier_metrics[code] = (flow_val, -0.01 - 0.0001 * i)

    out_scores = compute_flow_lowvol_scores(outlier_metrics, winsor_limits=DEFAULT_WINSOR_LIMITS)
    flow_only = _manual_rank_z({c: v[0] for c, v in outlier_metrics.items()}, DEFAULT_WINSOR_LIMITS)
    lowvol_only = _manual_rank_z(
        {c: v[1] for c, v in outlier_metrics.items()}, DEFAULT_WINSOR_LIMITS
    )
    top1 = f"{EXPECTED_OUTLIER_COUNT - 1:06d}"
    top2 = f"{EXPECTED_OUTLIER_COUNT - EXPECTED_TWO:06d}"
    assert flow_only[top1] == pytest.approx(flow_only[top2])
    assert flow_only["000000"] == pytest.approx(flow_only["000001"])
    assert out_scores[top1] == pytest.approx(EXPECTED_HALF * (flow_only[top1] + lowvol_only[top1]))
    assert out_scores[top2] == pytest.approx(EXPECTED_HALF * (flow_only[top2] + lowvol_only[top2]))


def test_h006_panel_flow_accum60_and_lowvol60_formula() -> None:
    """build_h006_panels 내부 FlowAccum60 및 LowVol60 산식 정합성을 검증한다."""
    idx = pd.bdate_range("2022-02-01", "2022-06-30")
    days = [ts.date() for ts in idx]
    rebal_day = date(2022, 5, 16)
    pos_rebal = days.index(rebal_day)
    win_start = pos_rebal - DEFAULT_FLOW_WINDOW + 1
    win_idx = idx[win_start : pos_rebal + 1]

    codes_p = ["000010", "000020", "000030"]
    prices_p = {
        "000010": _make_price_frame(idx, amp=0.003),
        "000020": _make_price_frame(idx, amp=0.008),
        "000030": _make_price_frame(idx, amp=0.015),
    }
    daily_flows_p = {"000010": 50.0, "000020": 30.0, "000030": 10.0}
    flows_p = {c: _make_flow_frame(idx, v) for c, v in daily_flows_p.items()}
    shares_p = [_share_rec(c, 2022, "11013", date(2022, 5, 13), 1_000.0) for c in codes_p]
    qmj_p = [_qmj_rec(c, 2021, "11011", date(2022, 3, 30), oi=200.0) for c in codes_p] + [
        _qmj_rec(c, 2022, "11013", date(2022, 5, 13), oi=80.0, oi_prev=50.0) for c in codes_p
    ]
    unadj_p = {c: {rebal_day: BASE_PRICE_KRW} for c in codes_p}

    expected_raw: dict[str, tuple[float, float]] = {}
    for c in codes_p:
        df = prices_p[c]
        adtv60 = float((df.loc[win_idx, "close"] * df.loc[win_idx, "volume"]).mean())
        ret = df["close"].pct_change().loc[win_idx[1:]]
        vol60 = float(ret.std(ddof=1))
        flow_sum = daily_flows_p[c] * float(DEFAULT_FLOW_WINDOW)
        flow_accum60 = ((flow_sum * DEFAULT_FLOW_UNIT_SCALE) / adtv60) * EXPECTED_ONE
        expected_raw[c] = (flow_accum60, -vol60)
    expected_panel_scores = compute_flow_lowvol_scores(expected_raw)

    panels = build_h006_panels(
        prices=prices_p,
        unadjusted_prices=unadj_p,
        days=days,
        rebalance_days=[rebal_day],
        qmj_records=qmj_p,
        share_records=shares_p,
        flows=flows_p,
        pit_mcap_top_n=EXPECTED_THREE,
    )
    ts = pd.Timestamp(rebal_day)
    for c in codes_p:
        assert panels.ic_score_panel.loc[ts, c] == pytest.approx(expected_panel_scores[c])


def test_h006_positive_accumulation_gate_separates_ic_and_long_panels() -> None:
    """NetFlow60 <= 0 또는 Consistency < 0.50 종목의 IC 유지·Long 제외(NaN)를 검증한다."""
    idx = pd.bdate_range("2022-02-01", "2022-06-30")
    days = [ts.date() for ts in idx]
    rebal_day = date(2022, 5, 16)
    pos_rebal = days.index(rebal_day)
    win_start = pos_rebal - DEFAULT_FLOW_WINDOW + 1

    # 000010: NetFlow > 0, Consistency = 36/60 = 0.60 -> IC + Long
    # 000020: NetFlow > 0, Consistency = 30/60 = 0.50 (경계 통과) -> IC + Long
    # 000030: NetFlow < 0 (35일 +1, 25일 -10, 일관성 0.583) -> IC 유지, Long 제외(NaN)
    # 000040: NetFlow > 0 (1일 +500, 28일 +1, 31일 -1, 일관성 29/60) -> IC 유지, Long 제외
    # 000050: NetFlow == 0.0 (30일 +10, 30일 -10) -> IC 유지, Long 제외(NaN)
    codes = ["000010", "000020", "000030", "000040", "000050"]
    prices = {c: _make_price_frame(idx, amp=0.002 * (i + 1)) for i, c in enumerate(codes)}
    unadjusted_prices = {c: {rebal_day: BASE_PRICE_KRW} for c in codes}
    shares = [_share_rec(c, 2022, "11013", date(2022, 5, 13), 1_000.0) for c in codes]
    qmj = [_qmj_rec(c, 2021, "11011", date(2022, 3, 30), oi=200.0) for c in codes] + [
        _qmj_rec(c, 2022, "11013", date(2022, 5, 13), oi=80.0, oi_prev=50.0) for c in codes
    ]

    def _window_flow(
        pos_days: int,
        pos_val: float,
        neg_val: float,
        spike: float = 0.0,
    ) -> np.ndarray:
        arr = np.zeros(len(idx), dtype=float)
        win = np.full(DEFAULT_FLOW_WINDOW, neg_val, dtype=float)
        win[:pos_days] = pos_val
        if spike != EXPECTED_ZERO:
            win[0] = spike
        arr[win_start : pos_rebal + 1] = win
        return arr

    flows = {
        "000010": _make_flow_frame(idx, _window_flow(CONSISTENCY_HIGH_DAYS, 20.0, -5.0)),
        "000020": _make_flow_frame(idx, _window_flow(CONSISTENCY_EXACT_DAYS, 20.0, -5.0)),
        "000030": _make_flow_frame(idx, _window_flow(CONSISTENCY_NEG_DAYS, 1.0, -10.0)),
        "000040": _make_flow_frame(idx, _window_flow(CONSISTENCY_LOW_DAYS, 1.0, -1.0, spike=500.0)),
        "000050": _make_flow_frame(idx, _window_flow(CONSISTENCY_EXACT_DAYS, 10.0, -10.0)),
    }

    panels = build_h006_panels(
        prices=prices,
        unadjusted_prices=unadjusted_prices,
        days=days,
        rebalance_days=[rebal_day],
        qmj_records=qmj,
        share_records=shares,
        flows=flows,
        pit_mcap_top_n=len(codes),
    )

    assert panels.investable_universe[rebal_day] == codes
    assert panels.long_eligible_universe[rebal_day] == ["000010", "000020"]

    ts = pd.Timestamp(rebal_day)
    assert list(panels.ic_score_panel.index) == [ts]
    assert list(panels.ic_score_panel.columns) == codes
    assert list(panels.long_score_panel.columns) == codes
    assert panels.ic_score_panel.dtypes.eq(float).all()
    assert panels.long_score_panel.dtypes.eq(float).all()

    for code in codes:
        assert np.isfinite(panels.ic_score_panel.loc[ts, code])
    for code in ["000010", "000020"]:
        assert panels.long_score_panel.loc[ts, code] == pytest.approx(
            panels.ic_score_panel.loc[ts, code]
        )
    for excluded in ["000030", "000040", "000050"]:
        assert np.isnan(panels.long_score_panel.loc[ts, excluded])


def test_h006_flow_coverage_uses_pit_mcap_top_n_denominator_and_flow_columns() -> None:
    """flow_coverage 분모가 PIT_MCap Top-N 임을 검증하고 수급 컬럼 우선순위를 확인한다."""
    idx = pd.bdate_range("2022-02-01", "2022-08-31")
    days = [ts.date() for ts in idx]
    rebal_1 = date(2022, 5, 16)
    rebal_2 = date(2022, 8, 16)

    codes = ["000010", "000020", "000030"]
    prices = {c: _make_price_frame(idx, amp=0.004 * (i + 1)) for i, c in enumerate(codes)}
    unadjusted_prices = {c: {rebal_1: BASE_PRICE_KRW, rebal_2: BASE_PRICE_KRW} for c in codes}
    shares = [
        _share_rec("000010", 2022, "11013", date(2022, 5, 13), 3_000.0),
        _share_rec("000020", 2022, "11013", date(2022, 5, 13), 2_000.0),
        _share_rec("000030", 2022, "11013", date(2022, 5, 13), 1_000.0),
    ]
    qmj = (
        [_qmj_rec(c, 2021, "11011", date(2022, 3, 30), oi=200.0) for c in codes]
        + [_qmj_rec(c, 2022, "11013", date(2022, 5, 13), oi=80.0, oi_prev=50.0) for c in codes]
        + [
            _qmj_rec(
                c,
                2022,
                "11012",
                date(2022, 8, 12),
                oi_add=150.0,
                oi_prev_add=100.0,
            )
            for c in codes
        ]
    )

    flow_10 = pd.DataFrame(
        {
            "foreign_net": np.full(len(idx), 12.0),
            "inst_net": np.full(len(idx), 8.0),
            "net_sum": np.full(len(idx), -999.0),
        },
        index=idx,
    )
    flow_20 = pd.DataFrame({"net_sum": np.full(len(idx), 10.0)}, index=idx)

    panels_full = build_h006_panels(
        prices=prices,
        unadjusted_prices=unadjusted_prices,
        days=days,
        rebalance_days=[rebal_1],
        qmj_records=qmj,
        share_records=shares,
        flows={"000010": flow_10, "000020": flow_20},
        pit_mcap_top_n=EXPECTED_TWO,
    )
    assert panels_full.pit_mcap_universe[rebal_1] == ["000010", "000020"]
    assert panels_full.flow_coverage == pytest.approx(EXPECTED_ONE)
    assert panels_full.long_eligible_universe[rebal_1] == ["000010", "000020"]

    flow_20_gap = flow_20.drop(index=[pd.Timestamp(rebal_2)])
    panels_partial = build_h006_panels(
        prices=prices,
        unadjusted_prices=unadjusted_prices,
        days=days,
        rebalance_days=[rebal_1, rebal_2],
        qmj_records=qmj,
        share_records=shares,
        flows={"000010": flow_10, "000020": flow_20_gap},
        pit_mcap_top_n=EXPECTED_TWO,
    )
    assert panels_partial.flow_coverage == pytest.approx(EXPECTED_THREE_QUARTERS)


def test_h006_pre_calendar_freshness_and_empty_rebalance_edge_cases() -> None:
    """달력 시작일 이전 공시의 영업일 기반 신선도 계산 및 빈 입력 안전성을 검증한다."""
    idx = pd.bdate_range("2022-03-01", "2022-06-30")
    days = [ts.date() for ts in idx]
    rebal_day = date(2022, 5, 16)

    # 달력 시작일(2022-03-01) 이전 공시(2022-02-25)는 영업일 합산 <= 65 -> 신선도 통과
    # 아주 오래된 공시(2021-12-01)는 영업일 합산 > 65 -> 제외
    codes = ["000010", "000020"]
    prices = {c: _make_price_frame(idx, amp=0.004 * (i + 1)) for i, c in enumerate(codes)}
    unadj = {c: {rebal_day: BASE_PRICE_KRW} for c in codes}
    shares = [_share_rec(c, 2022, "11013", date(2022, 5, 13), 1_000.0) for c in codes]
    flows = {c: _make_flow_frame(idx, 10.0) for c in codes}
    qmj = [
        _qmj_rec("000010", 2021, "11011", date(2022, 2, 25), oi=200.0),
        _qmj_rec("000020", 2021, "11011", date(2021, 12, 1), oi=200.0),
    ]

    panels = build_h006_panels(
        prices=prices,
        unadjusted_prices=unadj,
        days=days,
        rebalance_days=[rebal_day],
        qmj_records=qmj,
        share_records=shares,
        flows=flows,
        pit_mcap_top_n=EXPECTED_TWO,
        flow_window=CUSTOM_SHORT_FLOW_WINDOW,
    )
    assert panels.investable_universe[rebal_day] == ["000010"]

    empty_panels = build_h006_panels(
        prices={},
        unadjusted_prices={},
        days=[],
        rebalance_days=[],
        qmj_records=[],
        share_records=[],
        flows={},
    )
    assert empty_panels.pit_mcap_universe == {}
    assert empty_panels.investable_universe == {}
    assert empty_panels.long_eligible_universe == {}
    assert empty_panels.ic_score_panel.empty
    assert empty_panels.long_score_panel.empty
    assert empty_panels.mcap_coverage == EXPECTED_ZERO
    assert empty_panels.flow_coverage == EXPECTED_ZERO
