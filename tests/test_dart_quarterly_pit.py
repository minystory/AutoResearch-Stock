"""OpenDART 분기 PIT 재무 파싱 · SUE_OP 서프라이즈 · H-004 패널 빌더 단위 테스트."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.collector.dart_quarterly_pit import (
    CAPITAL_IMPAIRED_DEBT_RATIO,
    QuarterlyPitRecord,
    build_h004_panels,
    compute_pit_equity_top_n_universe,
    compute_sue_op_snapshot,
    parse_multi_acnt_rows,
    resolve_quarterly_rebalance_dates,
)

BASE_PRICE_KRW = 50_000.0
DEFAULT_VOLUME = 100_000.0  # 50,000 * 100,000 = 50억 KRW (>= 20억)
LOW_VOLUME = 10_000.0  # 50,000 * 10,000 = 5억 KRW (< 20억)
FLOW_SCALE_TO_KRW = 1_000_000.0
EXPECTED_ZERO_IMPAIRED = CAPITAL_IMPAIRED_DEBT_RATIO
EXPECTED_SINGLE_ROW = 1
EXPECTED_TWO_ROWS = 2
EXPECTED_TEN_MILLION = 10_000_000.0
EXPECTED_FIVE_MILLION = 5_000_000.0
EXPECTED_HUNDRED_MILLION = 100_000_000.0
EXPECTED_DEBT_RATIO = 50.0


def test_parse_multi_acnt_rows_extracts_cfs_ofs_and_debt_ratio() -> None:
    """``fnlttMultiAcnt`` 행에서 CFS/OFS, 분기 금액, 부채비율, 공시일 및 오류 행 필터를 검증한다."""
    raw_rows = [
        {
            "rcept_no": "20220516001751",
            "bsns_year": "2022",
            "reprt_code": "11013",
            "stock_code": "005930",
            "fs_div": "CFS",
            "sj_div": "IS",
            "account_nm": "영업이익",
            "thstrm_amount": "14,121,409",
            "frmtrm_amount": "9,382,868",
            "thstrm_add_amount": "14,121,409",
            "frmtrm_add_amount": "9,382,868",
            "currency": "KRW",
        },
        {
            "rcept_no": "20220516001751",
            "bsns_year": "2022",
            "reprt_code": "11013",
            "stock_code": "005930",
            "fs_div": "CFS",
            "sj_div": "BS",
            "account_nm": "자본총계",
            "thstrm_amount": "100,000,000",
            "frmtrm_amount": "90,000,000",
            "currency": "KRW",
        },
        {
            "rcept_no": "20220516001751",
            "bsns_year": "2022",
            "reprt_code": "11013",
            "stock_code": "005930",
            "fs_div": "CFS",
            "sj_div": "BS",
            "account_nm": "부채총계",
            "thstrm_amount": "50,000,000",
            "frmtrm_amount": "45,000,000",
            "currency": "KRW",
        },
        # 자본잠식(자본총계 <= 0) OFS 케이스 + △ 음수 파싱
        {
            "rcept_no": "20220816001000",
            "bsns_year": "2022",
            "reprt_code": "11012",
            "stock_code": "000100",
            "fs_div": "OFS",
            "sj_div": "IS",
            "account_nm": "영업이익(손실)",
            "thstrm_amount": "(5,000,000)",
            "frmtrm_amount": "△10,000,000",
            "thstrm_add_amount": "(3,000,000)",
            "frmtrm_add_amount": "△8,000,000",
            "currency": "KRW",
        },
        {
            "rcept_no": "20220816001000",
            "bsns_year": "2022",
            "reprt_code": "11012",
            "stock_code": "000100",
            "fs_div": "OFS",
            "sj_div": "BS",
            "account_nm": "자본총계",
            "thstrm_amount": "-1,000,000",
            "currency": "KRW",
        },
        # 잘못된 접수번호 -> 무시되어야 한다.
        {
            "rcept_no": "BAD_RCEPT",
            "bsns_year": "2022",
            "reprt_code": "11013",
            "stock_code": "999990",
            "fs_div": "CFS",
            "sj_div": "IS",
            "account_nm": "영업이익",
            "thstrm_amount": "100",
        },
    ]
    parsed = parse_multi_acnt_rows(raw_rows)
    assert len(parsed) == EXPECTED_TWO_ROWS

    by_code = {rec.code: rec for rec in parsed}
    samsung = by_code["005930"]
    assert samsung.available_date == date(2022, 5, 16)
    assert samsung.equity == pytest.approx(EXPECTED_HUNDRED_MILLION)
    assert samsung.debt_ratio == pytest.approx(EXPECTED_DEBT_RATIO)

    impaired = by_code["000100"]
    assert impaired.operating_income == pytest.approx(-EXPECTED_FIVE_MILLION)
    assert impaired.operating_income_prev == pytest.approx(-EXPECTED_TEN_MILLION)
    assert impaired.debt_ratio == pytest.approx(EXPECTED_ZERO_IMPAIRED)


def test_resolve_quarterly_rebalance_dates_maps_deadlines_to_first_trading_day() -> None:
    """주말·공휴일 공시 마감을 당해 직후 첫 영업일로 매핑하고 최종 봉은 제외한다."""
    # 2017-04-01은 토요일(-> 2017-04-03 월), 2017-08-15는 화, 2017-11-16은 목
    days = [ts.date() for ts in pd.bdate_range("2017-03-30", "2017-12-28")]
    rebal = resolve_quarterly_rebalance_dates(days)
    assert date(2017, 4, 3) in rebal
    assert date(2017, 5, 16) in rebal
    assert date(2017, 8, 16) in rebal
    assert date(2017, 11, 16) in rebal
    assert days[-1] not in rebal
    # 마지막 거래일이 11-16 자체라면 실행 불가(D+1 없음)이므로 제외되어야 한다.
    truncated = [d for d in days if d <= date(2017, 11, 16)]
    rebal_trunc = resolve_quarterly_rebalance_dates(truncated)
    assert date(2017, 11, 16) not in rebal_trunc


def _rec(  # noqa: PLR0913 — 테스트 픽스처 필드 조합 편의
    code: str,
    year: int,
    reprt_code: str,
    avail: date,
    *,
    fs_div: str = "CFS",
    oi: float | None = 200.0,
    oi_prev: float | None = 100.0,
    oi_add: float | None = None,
    oi_prev_add: float | None = None,
    equity: float = 1_000.0,
    debt_ratio: float = 50.0,
) -> QuarterlyPitRecord:
    """테스트용 QuarterlyPitRecord를 생성한다."""
    return QuarterlyPitRecord(
        code=code,
        bsns_year=year,
        reprt_code=reprt_code,
        fs_div=fs_div,
        rcept_no=avail.strftime("%Y%m%d") + "000001",
        available_date=avail,
        operating_income=oi,
        operating_income_prev=oi_prev,
        operating_income_add=oi_add,
        operating_income_prev_add=oi_prev_add,
        equity=equity,
        liabilities=equity * (debt_ratio / 100.0),
        debt_ratio=debt_ratio,
    )


def test_compute_sue_op_snapshot_enforces_causality_freshness_standalone_quarters_and_fs_div() -> (
    None
):
    """분기 단독 영업이익 산출, 동일 fs_div 강제, 흑자전환, 인과성 및 65거래일 신선도를 검증한다."""
    cal = [ts.date() for ts in pd.bdate_range("2022-01-03", "2023-06-01")]
    # Case A: 2Q(11012) 단독값이 None인 경우 누적(H1) - Q1 역산
    # Case B: 4Q(11011) FY - Q3 누적 역산 + 흑자전환(oi_prev < 0 < oi)
    # Case C: Q3 누락된 4Q(11011) -> 4Q 단독 산출 불가로 배제
    # Case D: FY는 CFS인데 Q3는 OFS뿐 -> fs_div 불일치로 배제
    # Case E: 미래 공시(available_date > signal_day) -> 인과 배제
    # Case F: 65거래일 초과 오래된 공시 -> 배제
    # Case G: 부채비율 > 250% 또는 OI_q <= 0 -> 배제
    records = [
        # 사례 A (2Q 2022 누적 차분 폴백)
        _rec("000010", 2022, "11013", date(2022, 5, 16), oi=100.0, oi_prev=80.0),
        _rec(
            "000010",
            2022,
            "11012",
            date(2022, 8, 12),
            oi=None,
            oi_prev=None,
            oi_add=260.0,
            oi_prev_add=180.0,
            equity=1_000.0,
        ),
        # 사례 B (4Q 2022 흑자전환: FY oi=400 vs 200, Q3 누적=300 vs 250 -> 4Q=100 vs -50)
        _rec(
            "000020",
            2022,
            "11014",
            date(2022, 11, 14),
            oi=120.0,
            oi_prev=100.0,
            oi_add=300.0,
            oi_prev_add=250.0,
        ),
        _rec(
            "000020",
            2022,
            "11011",
            date(2023, 3, 20),
            oi=400.0,
            oi_prev=200.0,
            equity=1_000.0,
        ),
        # 사례 C (Q3 누락된 4Q 단독 불가)
        _rec("000030", 2022, "11011", date(2023, 3, 20), oi=400.0, oi_prev=200.0),
        # 사례 D (4Q CFS와 Q3 OFS 간 연결구분 불일치)
        _rec(
            "000040",
            2022,
            "11014",
            date(2022, 11, 14),
            fs_div="OFS",
            oi=50.0,
            oi_prev=40.0,
            oi_add=150.0,
            oi_prev_add=120.0,
        ),
        _rec(
            "000040",
            2022,
            "11011",
            date(2023, 3, 20),
            fs_div="CFS",
            oi=400.0,
            oi_prev=200.0,
        ),
        # 사례 E (기준일 이후 미래 공시 인과 배제)
        _rec("000050", 2023, "11013", date(2023, 5, 15), oi=500.0, oi_prev=100.0),
        # 사례 F (65거래일 초과 지연 공시 배제)
        _rec("000060", 2022, "11013", date(2022, 5, 16), oi=500.0, oi_prev=100.0),
        # 사례 G (부채비율 250% 초과 배제)
        _rec(
            "000070",
            2022,
            "11014",
            date(2022, 11, 14),
            oi=100.0,
            oi_prev=80.0,
            oi_add=200.0,
            oi_prev_add=150.0,
        ),
        _rec(
            "000070",
            2022,
            "11011",
            date(2023, 3, 20),
            oi=400.0,
            oi_prev=200.0,
            debt_ratio=260.0,
        ),
    ]

    snap_aug = compute_sue_op_snapshot(
        records,
        date(2022, 8, 16),
        candidate_codes=["000010"],
        trading_calendar=cal,
    )
    # 2Q 단독: (260 - 100) - (180 - 80) = 160 - 100 = 60 -> 60 / 1000 = 0.06
    assert snap_aug["000010"] == pytest.approx(0.06)

    snap_apr = compute_sue_op_snapshot(
        records,
        date(2023, 4, 3),
        candidate_codes=["000020", "000030", "000040", "000050", "000060", "000070"],
        trading_calendar=cal,
    )
    # 4Q 단독: (400 - 300) - (200 - 250) = 100 - (-50) = 150 -> 150 / 1000 = 0.15
    assert list(snap_apr) == ["000020"]
    assert snap_apr["000020"] == pytest.approx(0.15)


def test_build_h004_panels_applies_pit_equity_top_n_adtv_floor_and_q1_flow_exclusion() -> None:
    """PIT 자본총계 상위 N, ADTV20 하한, Q1 투매 배제, 수급 결측 배제 및 커버리지를 검증한다."""
    idx = pd.bdate_range("2022-02-01", "2022-06-30")
    rebal_day = date(2022, 5, 16)
    days = [ts.date() for ts in idx]

    codes = ["000010", "000020", "000030", "000040", "000050", "000060", "000070"]
    prices: dict[str, pd.DataFrame] = {}
    flows: dict[str, pd.DataFrame] = {}

    for code in codes:
        vol = LOW_VOLUME if code == "000060" else DEFAULT_VOLUME
        prices[code] = pd.DataFrame(
            {
                "open": np.full(len(idx), BASE_PRICE_KRW),
                "high": np.full(len(idx), BASE_PRICE_KRW * 1.01),
                "low": np.full(len(idx), BASE_PRICE_KRW * 0.99),
                "close": np.full(len(idx), BASE_PRICE_KRW),
                "volume": np.full(len(idx), vol),
            },
            index=idx,
        )

    # 000070은 자본총계 순위 탈락(Top-5 밖), 000050은 수급 캐시 누락, 000040은 최하위 Q1 투매
    net_map = {
        "000010": 50.0,
        "000020": 30.0,
        "000030": 10.0,
        "000040": -200.0,
        "000060": 100.0,
        "000070": 100.0,
    }
    for code, daily_net in net_map.items():
        flows[code] = pd.DataFrame(
            {
                "foreign_net": np.full(len(idx), daily_net * 0.5),
                "inst_net": np.full(len(idx), daily_net * 0.5),
                "net_sum": np.full(len(idx), daily_net),
            },
            index=idx,
        )

    equity_map = {
        "000010": 600.0,
        "000020": 500.0,
        "000030": 400.0,
        "000040": 300.0,
        "000050": 250.0,
        "000060": 200.0,  # 저유동성으로 ADTV 탈락(PIT Top-5 밖 또는 ADTV 제외 확인)
        "000070": 100.0,
    }
    records = [
        _rec(
            code,
            2022,
            "11013",
            date(2022, 5, 13),
            oi=200.0,
            oi_prev=100.0,
            equity=eq,
        )
        for code, eq in equity_map.items()
    ]
    # 000070이 미래(2022-06-01)에 자본총계 9999를 공시해도 05-16 시점에는 무시되어야 한다.
    records.append(_rec("000070", 2022, "11012", date(2022, 6, 1), oi=900.0, equity=9_999.0))

    pit_top5 = compute_pit_equity_top_n_universe(records, [rebal_day], top_n=5)
    assert set(pit_top5[rebal_day]) == {"000010", "000020", "000030", "000040", "000050"}

    panels = build_h004_panels(
        prices=prices,
        days=days,
        rebalance_days=[rebal_day],
        records=records,
        flows=flows,
        pit_equity_top_n=6,  # 000010~000060 포함 -> 000060은 ADTV 필터 탈락 검증
        min_adtv20=2_000_000_000.0,
        flow_unit_scale=FLOW_SCALE_TO_KRW,
    )
    assert "000070" not in panels.pit_equity_universe[rebal_day]
    assert set(panels.pure_pead_universe[rebal_day]) == {
        "000010",
        "000020",
        "000030",
        "000040",
        "000050",
    }
    # 000050(수급 누락 fail-closed) + 000040(하위 20% Q1 투매) 배제 -> {000010, 000020, 000030}
    assert set(panels.eligible_universe[rebal_day]) == {"000010", "000020", "000030"}
    assert panels.sue_op_panel.loc[pd.Timestamp(rebal_day), "000010"] > 0.0
    assert np.isnan(panels.sue_op_panel.loc[pd.Timestamp(rebal_day), "000040"])
    # pit_equity_top_n=6 중 000050만 수급 누락 -> 5/6
    assert panels.flow_coverage == pytest.approx(5.0 / 6.0)


def test_filing_freshness_rejects_stale_filing_before_calendar_start() -> None:
    """달력 시작일 이전의 오래된 공시(>65거래일)가 짧은 달력으로 인해 신선 오판되지 않아야 한다."""
    cal = [ts.date() for ts in pd.bdate_range("2016-05-16", "2016-08-16")]
    signal_day = date(2016, 5, 16)
    records = [
        # 11013(1Q)이므로 4Q처럼 Q3 부족으로 탈락하지 않고 순수하게 65거래일 신선도로만 판정된다.
        _rec("000010", 2015, "11013", date(2015, 5, 15), oi=200.0, oi_prev=100.0),
        _rec("000020", 2016, "11013", date(2016, 5, 13), oi=200.0, oi_prev=100.0),
    ]
    snap = compute_sue_op_snapshot(
        records,
        signal_day,
        candidate_codes=["000010", "000020"],
        trading_calendar=cal,
    )
    assert "000010" not in snap
    assert "000020" in snap


def test_build_h004_panels_rejects_dropped_missing_bar_in_20d_window() -> None:
    """최근 20거래일 시장 달력 내 결측 봉이 있는 종목(행 누락 거래정지)은 배제되어야 한다."""
    idx = pd.bdate_range("2022-02-01", "2022-06-30")
    rebal_day = date(2022, 5, 16)
    days = [ts.date() for ts in idx]
    pos_rebal = days.index(rebal_day)
    drop_ts = pd.Timestamp(days[pos_rebal - 3])

    full_px = pd.DataFrame(
        {
            "open": np.full(len(idx), BASE_PRICE_KRW),
            "high": np.full(len(idx), BASE_PRICE_KRW * 1.01),
            "low": np.full(len(idx), BASE_PRICE_KRW * 0.99),
            "close": np.full(len(idx), BASE_PRICE_KRW),
            "volume": np.full(len(idx), DEFAULT_VOLUME),
        },
        index=idx,
    )
    prices = {
        "000010": full_px,
        "000020": full_px,
        # 000030은 최근 20거래일 중 하루 봉이 완전히 누락(행 삭제 정지 모델)
        "000030": full_px.drop(index=[drop_ts]),
    }
    flows = {
        code: pd.DataFrame(
            {
                "foreign_net": np.full(len(idx), 50.0 + idx_c * 10.0),
                "inst_net": np.full(len(idx), 50.0 + idx_c * 10.0),
                "net_sum": np.full(len(idx), 100.0 + idx_c * 20.0),
            },
            index=idx,
        )
        for idx_c, code in enumerate(("000010", "000020", "000030"))
    }
    records = [
        _rec(code, 2022, "11013", date(2022, 5, 13), oi=200.0, oi_prev=100.0, equity=500.0)
        for code in ("000010", "000020", "000030")
    ]
    panels = build_h004_panels(
        prices=prices,
        days=days,
        rebalance_days=[rebal_day],
        records=records,
        flows=flows,
        pit_equity_top_n=3,
        min_adtv20=2_000_000_000.0,
        flow_unit_scale=FLOW_SCALE_TO_KRW,
    )
    assert "000030" not in panels.pure_pead_universe[rebal_day]
    assert "000030" not in panels.eligible_universe[rebal_day]
    assert set(panels.pure_pead_universe[rebal_day]) == {"000010", "000020"}
