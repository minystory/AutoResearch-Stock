"""OpenDART QMJ 재무 파싱 · PIT 시가총액 · H-005 패널 빌더 단위 테스트."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd
import pytest

from src.collector.dart_qmj_pit import (
    CAPITAL_IMPAIRED_DEBT_RATIO,
    H005PreparedPanels,
    PitMcapSnapshot,
    QmjPitRecord,
    ShareCountPitRecord,
    build_h005_panels,
    compute_cross_sectional_qmj_scores,
    compute_pit_mcap_universe,
    compute_ttm_metrics,
    load_qmj_pit_records,
    load_share_count_records,
    parse_qmj_multi_acnt_rows,
    parse_stock_totqy_rows,
)

BASE_PRICE_KRW = 50_000.0
DEFAULT_VOLUME = 100_000.0  # 50,000 * 100,000 = 50억 원 (>= 20억)
LOW_VOLUME = 10_000.0  # 50,000 * 10,000 = 5억 원 (< 20억)
FLOW_SCALE_TO_KRW = 1_000_000.0

EXPECTED_SINGLE = 1
EXPECTED_TWO = 2
EXPECTED_THREE = 3
EXPECTED_FIVE = 5
EXPECTED_ASSETS = 500_000_000.0
EXPECTED_REVENUE = 300_000_000.0
EXPECTED_NET_INCOME_LOSS = -12_000_000.0
EXPECTED_DEBT_RATIO = 50.0
EXPECTED_COMMON_SHARES = 5_969_782_550.0
EXPECTED_DISTB_SHARES = 5_000_000_000.0
EXPECTED_TREASURY_SHARES = 10_000.0
EXPECTED_MCAP_250M = 250_000_000.0
EXPECTED_MCAP_300M = 300_000_000.0
EXPECTED_MCAP_5M = 5_000_000.0
EXPECTED_MCAP_100M = 100_000_000.0
EXPECTED_ROE_CASE1 = 300.0 / 2_000.0
EXPECTED_ROA_OP_CASE1 = 420.0 / 4_000.0
EXPECTED_D_ROA_OP_FALLBACK = 20.0 / 4_000.0
EXPECTED_D_ROA_OP_TTM = 80.0 / 4_000.0
EXPECTED_ROA_H1 = 330.0 / 2_000.0
EXPECTED_ROE_H1 = -10.0 / 1_000.0
EXPECTED_D_ROA_H1 = 110.0 / 2_000.0
EXPECTED_NEG_LEV = -40.0
EXPECTED_HALF = 0.5
EXPECTED_ONE = 1.0
EXPECTED_COV_THREE_FOURTHS = 0.75
EXPECTED_SIX_FLOAT = 6.0
EXPECTED_ZERO = 0.0


def _qmj_rec(  # noqa: PLR0913 — 테스트 픽스처 필드 조합 편의
    code: str,
    year: int,
    reprt_code: str,
    avail: date,
    *,
    fs_div: str = "CFS",
    assets: float | None = 2_000.0,
    liabilities: float | None = 800.0,
    equity: float | None = 1_000.0,
    debt_ratio: float | None = 80.0,
    revenue: float | None = 1_200.0,
    revenue_prev: float | None = 1_000.0,
    revenue_add: float | None = None,
    revenue_prev_add: float | None = None,
    oi: float | None = 200.0,
    oi_prev: float | None = 100.0,
    oi_add: float | None = None,
    oi_prev_add: float | None = None,
    ni: float | None = 150.0,
    ni_prev: float | None = 80.0,
    ni_add: float | None = None,
    ni_prev_add: float | None = None,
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
        liabilities=liabilities,
        equity=equity,
        debt_ratio=debt_ratio,
        revenue=revenue,
        revenue_prev=revenue_prev,
        revenue_add=revenue_add,
        revenue_prev_add=revenue_prev_add,
        operating_income=oi,
        operating_income_prev=oi_prev,
        operating_income_add=oi_add,
        operating_income_prev_add=oi_prev_add,
        net_income=ni,
        net_income_prev=ni_prev,
        net_income_add=ni_add,
        net_income_prev_add=ni_prev_add,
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
        distb_shares=common_shares,
        treasury_shares=0.0,
    )


def test_parse_qmj_multi_acnt_rows_and_stock_totqy_rows_extract_common_shares_and_ni_loss(
    tmp_path: Path,
) -> None:
    """QMJ 다중계정(순손실·매출·자산·잘못된 접수번호·CFS/OFS)과 보통주 주식총수 파서를 검증한다."""
    raw_qmj_rows = [
        # 정상 CFS (정정공시 20220518이 최신이며 잘못된 접수번호 99999999는 무시)
        {
            "rcept_no": "20220516001000",
            "bsns_year": "2022",
            "reprt_code": "11013",
            "stock_code": "005930",
            "fs_div": "CFS",
            "sj_div": "BS",
            "account_nm": "자산총계",
            "thstrm_amount": "100,000,000",
            "currency": "KRW",
        },
        {
            "rcept_no": "99999999000001",  # 사전순으로는 크지만 월/일이 무효한 접수번호
            "bsns_year": "2022",
            "reprt_code": "11013",
            "stock_code": "005930",
            "fs_div": "CFS",
            "sj_div": "BS",
            "account_nm": "자산총계",
            "thstrm_amount": "999,999,999",
            "currency": "KRW",
        },
        {
            "rcept_no": "20220518002000",
            "bsns_year": "2022",
            "reprt_code": "11013",
            "stock_code": "005930",
            "fs_div": "CFS",
            "sj_div": "BS",
            "account_nm": "자산총계",
            "thstrm_amount": "500,000,000",
            "currency": "KRW",
        },
        {
            "rcept_no": "20220518002000",
            "bsns_year": "2022",
            "reprt_code": "11013",
            "stock_code": "005930",
            "fs_div": "CFS",
            "sj_div": "BS",
            "account_nm": "자본총계",
            "thstrm_amount": "200,000,000",
            "currency": "KRW",
        },
        {
            "rcept_no": "20220518002000",
            "bsns_year": "2022",
            "reprt_code": "11013",
            "stock_code": "005930",
            "fs_div": "CFS",
            "sj_div": "BS",
            "account_nm": "부채총계",
            "thstrm_amount": "100,000,000",
            "currency": "KRW",
        },
        {
            "rcept_no": "20220518002000",
            "bsns_year": "2022",
            "reprt_code": "11013",
            "stock_code": "005930",
            "fs_div": "CFS",
            "sj_div": "IS",
            "account_nm": "매출액",
            "thstrm_amount": "300,000,000",
            "frmtrm_amount": "250,000,000",
            "thstrm_add_amount": "300,000,000",
            "frmtrm_add_amount": "250,000,000",
            "currency": "KRW",
        },
        {
            "rcept_no": "20220518002000",
            "bsns_year": "2022",
            "reprt_code": "11013",
            "stock_code": "005930",
            "fs_div": "CFS",
            "sj_div": "IS",
            "account_nm": "영업이익",
            "thstrm_amount": "40,000,000",
            "frmtrm_amount": "30,000,000",
            "currency": "KRW",
        },
        {
            "rcept_no": "20220518002000",
            "bsns_year": "2022",
            "reprt_code": "11013",
            "stock_code": "005930",
            "fs_div": "CFS",
            "sj_div": "CIS",
            "account_nm": "당기순이익(손실)",
            "thstrm_amount": "(12,000,000)",
            "frmtrm_amount": "20,000,000",
            "thstrm_add_amount": "△12,000,000",
            "frmtrm_add_amount": "20,000,000",
            "currency": "KRW",
        },
        # OFS 자본잠식 케이스
        {
            "rcept_no": "20220816000500",
            "bsns_year": "2022",
            "reprt_code": "11012",
            "stock_code": "000100",
            "fs_div": "OFS",
            "sj_div": "BS",
            "account_nm": "자본총계",
            "thstrm_amount": "-5,000,000",
            "currency": "KRW",
        },
        # 잘못된 접수번호만 있는 종목 + 비 KRW 통화 -> 제외
        {
            "rcept_no": "BAD_RCEPT",
            "bsns_year": "2022",
            "reprt_code": "11013",
            "stock_code": "999990",
            "fs_div": "CFS",
            "sj_div": "BS",
            "account_nm": "자산총계",
            "thstrm_amount": "100",
        },
        {
            "rcept_no": "20220516000010",
            "bsns_year": "2022",
            "reprt_code": "11013",
            "stock_code": "888880",
            "fs_div": "CFS",
            "sj_div": "BS",
            "account_nm": "자산총계",
            "thstrm_amount": "100",
            "currency": "USD",
        },
    ]

    parsed = parse_qmj_multi_acnt_rows(raw_qmj_rows)
    assert len(parsed) == EXPECTED_TWO
    by_code = {rec.code: rec for rec in parsed}

    samsung = by_code["005930"]
    assert samsung.fs_div == "CFS"
    assert samsung.available_date == date(2022, 5, 18)
    assert samsung.rcept_no == "20220518002000"
    assert samsung.assets == pytest.approx(EXPECTED_ASSETS)
    assert samsung.revenue == pytest.approx(EXPECTED_REVENUE)
    assert samsung.net_income == pytest.approx(EXPECTED_NET_INCOME_LOSS)
    assert samsung.net_income_add == pytest.approx(EXPECTED_NET_INCOME_LOSS)
    assert samsung.debt_ratio == pytest.approx(EXPECTED_DEBT_RATIO)

    impaired = by_code["000100"]
    assert impaired.fs_div == "OFS"
    assert impaired.debt_ratio == pytest.approx(CAPITAL_IMPAIRED_DEBT_RATIO)

    # stockTotqySttus 파싱: 보통주만 채택, 우선주/합계/비고/잘못된 접수번호 무시, 최신 접수일 선택
    raw_share_rows = [
        {
            "rcept_no": "20220516000001",
            "se": "보통주",
            "istc_totqy": "5,000,000,000",
            "distb_stock_co": "4,500,000,000",
            "tesstk_co": "5,000",
        },
        {
            "rcept_no": "20220518000002",
            "se": "보통주",
            "istc_totqy": "5,969,782,550",
            "distb_stock_co": "5,000,000,000",
            "tesstk_co": "10,000",
        },
        {
            "rcept_no": "20220518000003",
            "se": "우선주",
            "istc_totqy": "822,886,700",
        },
        {
            "rcept_no": "20220518000003",
            "se": "합계",
            "istc_totqy": "6,792,669,250",
        },
        {
            "rcept_no": "20220518000003",
            "se": "비고",
            "istc_totqy": "-",
        },
        {
            "rcept_no": "99999999000001",
            "se": "보통주",
            "istc_totqy": "9,999,999,999",
        },
    ]
    share_recs = parse_stock_totqy_rows(
        raw_share_rows, stock_code="005930", bsns_year=2022, reprt_code="11013"
    )
    assert len(share_recs) == EXPECTED_SINGLE
    s_rec = share_recs[0]
    assert s_rec.available_date == date(2022, 5, 18)
    assert s_rec.common_shares == pytest.approx(EXPECTED_COMMON_SHARES)
    assert s_rec.distb_shares == pytest.approx(EXPECTED_DISTB_SHARES)
    assert s_rec.treasury_shares == pytest.approx(EXPECTED_TREASURY_SHARES)

    # JSON 저장 및 end 엄격 인과 절단 로더 검증
    qmj_path = tmp_path / "qmj.json"
    qmj_path.write_text(
        json.dumps({"records": [rec.to_dict() for rec in parsed]}),
        encoding="utf-8",
    )
    loaded_qmj = load_qmj_pit_records(qmj_path, end=date(2022, 5, 20))
    assert [r.code for r in loaded_qmj] == ["005930"]

    share_path = tmp_path / "shares.json"
    future_share = _share_rec("005930", 2022, "11012", date(2022, 8, 16), 6_000_000_000.0)
    share_path.write_text(
        json.dumps({"share_records": [s_rec.to_dict(), future_share.to_dict()]}),
        encoding="utf-8",
    )
    loaded_shares = load_share_count_records(share_path, end=date(2022, 5, 31))
    assert len(loaded_shares) == EXPECTED_SINGLE
    assert loaded_shares[0].common_shares == pytest.approx(EXPECTED_COMMON_SHARES)


VARIANT_COMMON_SHARES = 1_234_567.0
COMMON_SE_VARIANTS: tuple[str, ...] = (
    "보통주",
    "보통주식",
    "의결권이 있는\n주식(보통주)",
    "의결권 있는 주식(보통주)",
    "의결권이 있는주식(보통주)",
    "의결권 있는 주식",
    "의결권있는주식",
)
NON_COMMON_SE_VARIANTS: tuple[str | None, ...] = (
    "우선주",
    "의결권이 없는\n주식(우선주)",
    "의결권 없는 주식",
    "배당우선 전환주식(1,2종 종류주식)",
    "기타주식",
    "종류주식",
    "합계",
    "총계",
    "계",
    "비고",
    "",
    None,
)


@pytest.mark.parametrize("se_label", COMMON_SE_VARIANTS)
def test_parse_stock_totqy_rows_accepts_common_stock_se_variants(se_label: str) -> None:
    """OpenDART ``stockTotqySttus``의 다양한 보통주(의결권 있는 주식) ``se`` 라벨을 허용한다."""
    rows = [
        {
            "rcept_no": "20220518000001",
            "se": se_label,
            "istc_totqy": "1,234,567",
            "distb_stock_co": "1,200,000",
            "tesstk_co": "34,567",
        }
    ]
    recs = parse_stock_totqy_rows(rows, stock_code="005930", bsns_year=2022, reprt_code="11013")
    assert len(recs) == EXPECTED_SINGLE
    assert recs[0].common_shares == pytest.approx(VARIANT_COMMON_SHARES)


@pytest.mark.parametrize("se_label", NON_COMMON_SE_VARIANTS)
def test_parse_stock_totqy_rows_rejects_non_common_se_variants(se_label: str | None) -> None:
    """우선주·종류주·합계·비고·결측 등 비보통주 ``se`` 라벨은 발행주식수가 양수여도 배제한다."""
    rejected_only = [
        {
            "rcept_no": "20220518000002",
            "se": se_label,
            "istc_totqy": "9,999,999",
        }
    ]
    assert (
        parse_stock_totqy_rows(
            rejected_only, stock_code="005930", bsns_year=2022, reprt_code="11013"
        )
        == []
    )

    # 동일/후속 접수번호에 비보통주 행이 섞여 있어도 보통주 행만 선택되어야 한다.
    mixed_rows = [
        {
            "rcept_no": "20220516000001",
            "se": "보통주",
            "istc_totqy": "1,234,567",
        },
        *rejected_only,
    ]
    recs = parse_stock_totqy_rows(
        mixed_rows, stock_code="005930", bsns_year=2022, reprt_code="11013"
    )
    assert len(recs) == EXPECTED_SINGLE
    assert recs[0].rcept_no == "20220516000001"
    assert recs[0].common_shares == pytest.approx(VARIANT_COMMON_SHARES)


def test_compute_pit_mcap_universe_eliminates_split_distortion_and_enforces_causality() -> None:
    """50:1 액면분할 종목(005930)의 무수정 원주가 시가총액 연속성과 주식총수 인과성을 검증한다."""
    pre_split_day = date(2018, 4, 2)
    post_split_pre_filing_day = date(2018, 5, 16)
    post_filing_day = date(2018, 8, 16)

    # 005930: 수정주가는 50,000원 일정, 무수정 원주가는 2,500,000 -> 50,000원(50:1 분할)
    # 분할 전 보통주 100주(2018-03-30 공시) -> 시총 250M
    # 분할 후 보통주 5,000주(2018-08-14 공시) -> 2018-08-16 시점 시총 250M 유지
    # 000660: 3,000주 * 100,000원 = 300M (항상 1위)
    # 000020: 1,000주 * 100,000원 = 100M (항상 3위 -> top_n=2 탈락)
    share_records = [
        _share_rec("005930", 2017, "11011", date(2018, 3, 30), 100.0),
        _share_rec("005930", 2018, "11012", date(2018, 8, 14), 5_000.0),
        _share_rec("000660", 2017, "11011", date(2018, 3, 30), 3_000.0),
        _share_rec("000020", 2017, "11011", date(2018, 3, 30), 1_000.0),
    ]
    unadjusted_prices = {
        "005930": {
            pre_split_day: 2_500_000.0,
            post_split_pre_filing_day: 50_000.0,
            post_filing_day: 50_000.0,
        },
        "000660": {
            pre_split_day: 100_000.0,
            post_split_pre_filing_day: 100_000.0,
            post_filing_day: 100_000.0,
        },
        "000020": {
            pre_split_day: 100_000.0,
            post_split_pre_filing_day: 100_000.0,
            post_filing_day: 100_000.0,
        },
    }

    snap: PitMcapSnapshot = compute_pit_mcap_universe(
        share_records,
        unadjusted_prices,
        [pre_split_day, post_filing_day],
        top_n=EXPECTED_TWO,
    )
    assert isinstance(snap, PitMcapSnapshot)
    assert snap.coverage == pytest.approx(EXPECTED_ONE)
    # 분할 전: 000660(300M) > 005930(250M) > 000020(100M)
    assert snap.mcap_by_day[pre_split_day]["000660"] == pytest.approx(EXPECTED_MCAP_300M)
    assert snap.mcap_by_day[pre_split_day]["005930"] == pytest.approx(EXPECTED_MCAP_250M)
    assert snap.mcap_by_day[pre_split_day]["000020"] == pytest.approx(EXPECTED_MCAP_100M)
    assert snap.top_n_universe[pre_split_day] == ["000660", "005930"]
    # 분할 + 2Q 공시 후: 005930도 여전히 250M (미래 누출 없이 정합 복원)
    assert snap.mcap_by_day[post_filing_day]["005930"] == pytest.approx(EXPECTED_MCAP_250M)
    assert snap.top_n_universe[post_filing_day] == ["000660", "005930"]

    # 인과성 검증: 2018-05-16 시점에는 2018-08-14 공시(5,000주)가 미래 정보이므로 사용 불가(100주)
    causal_snap = compute_pit_mcap_universe(
        share_records,
        unadjusted_prices,
        [post_split_pre_filing_day],
        top_n=EXPECTED_TWO,
        active_codes_by_day={post_split_pre_filing_day: {"005930", "000660", "000020", "000990"}},
    )
    assert causal_snap.mcap_by_day[post_split_pre_filing_day]["005930"] == pytest.approx(
        EXPECTED_MCAP_5M
    )
    # 활성 4종목 중 000990 결측 -> 커버리지 3/4 = 0.75
    assert causal_snap.coverage == pytest.approx(EXPECTED_COV_THREE_FOURTHS)


def test_compute_ttm_metrics_enforces_same_fs_div_accounting_identity_freshness_and_earn_vol() -> (
    None
):
    """1Q TTM 회계 항등식, 동일 fs_div, 인과성, 65거래일 신선도 및 earn_vol을 검증한다."""
    cal = [ts.date() for ts in pd.bdate_range("2016-05-16", "2016-08-16")]
    signal_day = date(2016, 5, 16)

    # Case 1 (000010): 2016 1Q CFS + 2015 FY CFS + 2015 1Q CFS + 과거 4분기(earn_vol 활성)
    # TTM OI = 400 + 120 - 100 = 420 -> > 0
    # TTM NI = 280 + 90 - 70 = 300 -> ROE = 300 / 2000 = 0.15
    # 직전 4분기(2015 1Q..4Q) + 2016 1Q 존재 -> 5분기 >= 4 -> neg_earn_vol 포함
    # 단, 2014 FY는 없으므로 d_roa_op는 1Q 단독 YoY fallback = (120 - 100) / 4000 = 0.005
    rec_000010 = [
        _qmj_rec(
            "000010",
            2015,
            "11013",
            date(2015, 5, 15),
            assets=3_500.0,
            equity=1_600.0,
            oi=100.0,
            oi_prev=80.0,
            oi_add=100.0,
            oi_prev_add=80.0,
            ni=70.0,
            ni_prev=60.0,
            ni_add=70.0,
            ni_prev_add=60.0,
        ),
        _qmj_rec(
            "000010",
            2015,
            "11012",
            date(2015, 8, 14),
            assets=3_600.0,
            equity=1_700.0,
            oi=110.0,
            oi_prev=90.0,
            oi_add=210.0,
            oi_prev_add=170.0,
            ni=80.0,
            ni_prev=65.0,
            ni_add=150.0,
            ni_prev_add=125.0,
        ),
        _qmj_rec(
            "000010",
            2015,
            "11014",
            date(2015, 11, 16),
            assets=3_700.0,
            equity=1_800.0,
            oi=90.0,
            oi_prev=80.0,
            oi_add=300.0,
            oi_prev_add=250.0,
            ni=60.0,
            ni_prev=55.0,
            ni_add=210.0,
            ni_prev_add=180.0,
        ),
        _qmj_rec(
            "000010",
            2015,
            "11011",
            date(2016, 3, 30),
            assets=3_800.0,
            equity=1_900.0,
            oi=400.0,
            oi_prev=320.0,
            ni=280.0,
            ni_prev=220.0,
        ),
        _qmj_rec(
            "000010",
            2016,
            "11013",
            date(2016, 5, 13),
            assets=4_000.0,
            equity=2_000.0,
            debt_ratio=40.0,
            oi=120.0,
            oi_prev=100.0,
            oi_add=120.0,
            oi_prev_add=100.0,
            ni=90.0,
            ni_prev=70.0,
            ni_add=90.0,
            ni_prev_add=70.0,
        ),
    ]
    res_1 = compute_ttm_metrics(rec_000010, signal_day, sorted_calendar=cal)
    assert res_1 is not None
    assert res_1["roe"] == pytest.approx(EXPECTED_ROE_CASE1)
    assert res_1["roa_op"] == pytest.approx(EXPECTED_ROA_OP_CASE1)
    assert res_1["neg_lev"] == pytest.approx(EXPECTED_NEG_LEV)
    assert res_1["d_roa_op"] == pytest.approx(EXPECTED_D_ROA_OP_FALLBACK)
    assert "neg_earn_vol" in res_1
    assert res_1["neg_earn_vol"] < EXPECTED_ZERO

    # Case 2 (000020): 2014 FY 포함 2년치 -> 전년 TTM 기반 d_roa_op, <4분기 시 earn_vol 생략
    # 2016 1Q TTM=420, 2015 1Q TTM=340 -> d_roa_op = (420 - 340) / 4000 = 0.02
    rec_000020 = [
        _qmj_rec(
            "000020",
            2014,
            "11011",
            date(2015, 3, 30),
            assets=3_200.0,
            equity=1_500.0,
            oi=320.0,
            oi_prev=280.0,
            ni=220.0,
            ni_prev=190.0,
        ),
        _qmj_rec(
            "000020",
            2015,
            "11013",
            date(2015, 5, 15),
            assets=3_500.0,
            equity=1_600.0,
            oi=100.0,
            oi_prev=80.0,
            oi_add=100.0,
            oi_prev_add=80.0,
            ni=70.0,
            ni_prev=60.0,
            ni_add=70.0,
            ni_prev_add=60.0,
        ),
        _qmj_rec(
            "000020",
            2015,
            "11011",
            date(2016, 3, 30),
            assets=3_800.0,
            equity=1_900.0,
            oi=400.0,
            oi_prev=320.0,
            ni=280.0,
            ni_prev=220.0,
        ),
        _qmj_rec(
            "000020",
            2016,
            "11013",
            date(2016, 5, 13),
            assets=4_000.0,
            equity=2_000.0,
            debt_ratio=60.0,
            oi=120.0,
            oi_prev=100.0,
            oi_add=120.0,
            oi_prev_add=100.0,
            ni=90.0,
            ni_prev=70.0,
            ni_add=90.0,
            ni_prev_add=70.0,
        ),
    ]
    res_2 = compute_ttm_metrics(rec_000020, signal_day, sorted_calendar=cal)
    assert res_2 is not None
    assert res_2["d_roa_op"] == pytest.approx(EXPECTED_D_ROA_OP_TTM)
    # 2014 FY는 Q3 누락으로 단독 분기 미산출 -> 유효 분기가 2개뿐(< 4) -> neg_earn_vol 생략
    assert "neg_earn_vol" not in res_2

    # Case 3 (000030): 2016 1Q는 CFS인데 2015 FY는 OFS뿐 -> fs_div 불일치 배제
    rec_fs_mismatch = [
        _qmj_rec("000030", 2015, "11011", date(2016, 3, 30), fs_div="OFS", oi=400.0, ni=280.0),
        _qmj_rec(
            "000030",
            2016,
            "11013",
            date(2016, 5, 13),
            fs_div="CFS",
            oi=120.0,
            oi_prev=100.0,
            ni=90.0,
            ni_prev=70.0,
        ),
    ]
    assert compute_ttm_metrics(rec_fs_mismatch, signal_day, sorted_calendar=cal) is None

    # Case 4 (000040): 미래 공시(2016-05-17) 제외 -> 직전 공시(2015-05-15)는 65거래일 초과로 배제
    rec_future_and_stale = [
        _qmj_rec(
            "000040",
            2015,
            "11013",
            date(2015, 5, 15),
            oi=100.0,
            oi_prev=80.0,
            ni=70.0,
            ni_prev=60.0,
        ),
        _qmj_rec(
            "000040",
            2016,
            "11013",
            date(2016, 5, 17),
            oi=500.0,
            oi_prev=100.0,
            ni=300.0,
            ni_prev=50.0,
        ),
    ]
    assert compute_ttm_metrics(rec_future_and_stale, signal_day, sorted_calendar=cal) is None


def test_build_h005_panels_qmj_scores_60d_flow_q1_exclusion_and_missing_bar_rejection() -> None:
    """PIT MCap Top-N, 60일 결측봉 배제, QMJ, 60일 수급 Q1 배제 및 pure_qmj 보존을 검증한다."""
    idx = pd.bdate_range("2022-02-01", "2022-06-30")
    rebal_day = date(2022, 5, 16)
    days = [ts.date() for ts in idx]
    pos_rebal = days.index(rebal_day)
    drop_ts = pd.Timestamp(days[pos_rebal - 10])

    # 7개 종목:
    # 000010, 000020, 000030: 정상 대형주 (수급 양호 -> eligible_universe 생존)
    # 000040: 정상 대형주이지만 60일 수급 최하위(Q1 투매) -> pure_qmj에는 남고 eligible에서 제외
    # 000050: 정상 대형주이지만 60일 수급 결측(fail-closed) -> pure_qmj에는 남고 eligible에서 제외
    # 000060: PIT MCap 상위이지만 최근 60거래일 중 1봉 누락(dropped bar) -> 배제
    # 000070: PIT MCap Top-6 밖(7위) -> pit_mcap_universe에서 제외
    codes = ["000010", "000020", "000030", "000040", "000050", "000060", "000070"]
    prices: dict[str, pd.DataFrame] = {}
    unadjusted_prices: dict[str, dict[date, float]] = {}

    for idx_c, code in enumerate(codes):
        # 종목별 변동성이 조금씩 다르도록 종가 패턴 부여(안전성 neg_vol60 차별화)
        amp = 0.002 * (idx_c + 1)
        close_arr = BASE_PRICE_KRW * (1.0 + amp * np.sin(np.arange(len(idx), dtype=float)))
        frame = pd.DataFrame(
            {
                "open": close_arr,
                "high": close_arr * 1.01,
                "low": close_arr * 0.99,
                "close": close_arr,
                "volume": np.full(len(idx), DEFAULT_VOLUME),
            },
            index=idx,
        )
        prices[code] = frame.drop(index=[drop_ts]) if code == "000060" else frame
        unadjusted_prices[code] = {rebal_day: BASE_PRICE_KRW}

    # PIT 시가총액 순위: 000010(700M) > ... > 000060(200M) > 000070(100M)
    shares_map = {
        "000010": 14_000.0,
        "000020": 12_000.0,
        "000030": 10_000.0,
        "000040": 8_000.0,
        "000050": 6_000.0,
        "000060": 4_000.0,
        "000070": 2_000.0,
    }
    share_records = [
        _share_rec(code, 2022, "11013", date(2022, 5, 13), sh) for code, sh in shares_map.items()
    ]

    # 수급: 000050은 미제공(결측), 000040은 최하위 투매(-500), 000010~000030/000060/000070 양호
    net_map = {
        "000010": 60.0,
        "000020": 40.0,
        "000030": 20.0,
        "000040": -500.0,
        "000060": 100.0,
        "000070": 100.0,
    }
    flows: dict[str, pd.DataFrame] = {}
    for code, daily_net in net_map.items():
        flows[code] = pd.DataFrame(
            {
                "foreign_net": np.full(len(idx), daily_net * EXPECTED_HALF),
                "inst_net": np.full(len(idx), daily_net * EXPECTED_HALF),
                "net_sum": np.full(len(idx), daily_net),
            },
            index=idx,
        )

    # QMJ 재무: 2021 FY + 2022 1Q + 2021 1Q (종목별 수익성/부채 차별화)
    qmj_records: list[QmjPitRecord] = []
    for idx_c, code in enumerate(codes):
        quality_scale = float(len(codes) - idx_c)
        qmj_records.extend(
            [
                _qmj_rec(
                    code,
                    2021,
                    "11013",
                    date(2021, 5, 14),
                    assets=1_000.0,
                    equity=500.0,
                    oi=50.0,
                    oi_prev=40.0,
                    oi_add=50.0,
                    oi_prev_add=40.0,
                    ni=30.0,
                    ni_prev=25.0,
                    ni_add=30.0,
                    ni_prev_add=25.0,
                ),
                _qmj_rec(
                    code,
                    2021,
                    "11011",
                    date(2022, 3, 30),
                    assets=1_000.0,
                    equity=500.0,
                    oi=200.0 + 10.0 * quality_scale,
                    oi_prev=180.0,
                    ni=140.0 + 5.0 * quality_scale,
                    ni_prev=120.0,
                ),
                _qmj_rec(
                    code,
                    2022,
                    "11013",
                    date(2022, 5, 13),
                    assets=1_000.0,
                    equity=500.0,
                    debt_ratio=30.0 + 5.0 * idx_c,
                    oi=60.0 + 5.0 * quality_scale,
                    oi_prev=50.0,
                    oi_add=60.0 + 5.0 * quality_scale,
                    oi_prev_add=50.0,
                    ni=40.0 + 3.0 * quality_scale,
                    ni_prev=30.0,
                    ni_add=40.0 + 3.0 * quality_scale,
                    ni_prev_add=30.0,
                ),
            ]
        )

    # 횡단면 QMJ Z-Score 수식 자체의 직접 검증
    direct_qmj = compute_cross_sectional_qmj_scores(
        {
            "A": {
                "roe": 0.20,
                "roa_op": 0.12,
                "neg_lev": -20.0,
                "neg_vol60": -0.01,
                "d_roa_op": 0.04,
                "neg_earn_vol": -0.005,
            },
            "B": {
                "roe": 0.05,
                "roa_op": 0.03,
                "neg_lev": -120.0,
                "neg_vol60": -0.04,
                "d_roa_op": -0.02,
            },
        }
    )
    assert direct_qmj["A"] > direct_qmj["B"]
    assert NormalDist().inv_cdf(EXPECTED_HALF) == pytest.approx(EXPECTED_ZERO)

    panels: H005PreparedPanels = build_h005_panels(
        prices=prices,
        unadjusted_prices=unadjusted_prices,
        days=days,
        rebalance_days=[rebal_day],
        qmj_records=qmj_records,
        share_records=share_records,
        flows=flows,
        pit_mcap_top_n=6,  # 000010~000060 포함 -> 000070 제외, 000060은 60일 결측봉 탈락
        min_adtv20=2_000_000_000.0,
        flow_unit_scale=FLOW_SCALE_TO_KRW,
    )
    assert isinstance(panels, H005PreparedPanels)
    assert "000070" not in panels.pit_mcap_universe[rebal_day]
    assert panels.mcap_coverage == pytest.approx(EXPECTED_ONE)
    # 000060은 60거래일 중 1봉 누락으로 pure_qmj와 eligible 모두에서 배제
    assert "000060" not in panels.pure_qmj_universe[rebal_day]
    assert "000060" not in panels.eligible_universe[rebal_day]
    # pure_qmj에는 Q1 투매 종목(000040)과 수급 결측(000050)이 모두 보존됨
    assert set(panels.pure_qmj_universe[rebal_day]) == {
        "000010",
        "000020",
        "000030",
        "000040",
        "000050",
    }
    # eligible에는 000050(수급 결측) + 000040(하위 25% Q1 투매) 배제 -> 000010~000030만 남음
    assert set(panels.eligible_universe[rebal_day]) == {"000010", "000020", "000030"}

    ts = pd.Timestamp(rebal_day)
    assert np.isfinite(panels.pure_qmj_panel.loc[ts, "000040"])
    assert np.isnan(panels.qmj_panel.loc[ts, "000040"])
    assert panels.qmj_panel.loc[ts, "000010"] == pytest.approx(
        panels.pure_qmj_panel.loc[ts, "000010"]
    )
    # pit_mcap_top_n=6 중 000050만 60일 수급 결측 -> 5/6
    assert panels.flow_coverage == pytest.approx(EXPECTED_FIVE / EXPECTED_SIX_FLOAT)


def test_ttm_2q_4q_edge_cases_adtv20_floor_and_qmj_score_degenerate_cases() -> None:
    """2Q/4Q TTM, 적자 순이익 허용(영업흑자), 고부채 배제, ADTV20 하한 및 퇴화 횡단면을 검증한다."""
    cal = [ts.date() for ts in pd.bdate_range("2022-01-03", "2023-06-01")]

    # 2Q(11012) TTM 및 영업이익 흑자 + 당기순손실 허용 검증
    h1_records = [
        _qmj_rec("000100", 2020, "11011", date(2021, 3, 30), oi=200.0, ni=100.0),
        _qmj_rec(
            "000100",
            2021,
            "11012",
            date(2021, 8, 13),
            oi=None,
            oi_prev=None,
            oi_add=120.0,
            oi_prev_add=100.0,
            ni=None,
            ni_prev=None,
            ni_add=60.0,
            ni_prev_add=50.0,
        ),
        _qmj_rec("000100", 2021, "11011", date(2022, 3, 30), oi=300.0, oi_prev=200.0, ni=150.0),
        _qmj_rec(
            "000100",
            2022,
            "11012",
            date(2022, 8, 12),
            assets=2_000.0,
            equity=1_000.0,
            debt_ratio=120.0,
            oi=None,
            oi_prev=None,
            oi_add=150.0,
            oi_prev_add=120.0,
            ni=None,
            ni_prev=None,
            ni_add=-100.0,
            ni_prev_add=60.0,
        ),
    ]
    res_h1 = compute_ttm_metrics(h1_records, date(2022, 8, 16), sorted_calendar=cal)
    assert res_h1 is not None
    # TTM OI = 300 + 150 - 120 = 330, prev TTM OI = 200 + 120 - 100 = 220 -> d_roa_op = 110 / 2000
    # TTM NI = 150 + (-100) - 60 = -10 -> ROE = -10 / 1000 = -0.01 (유한 음수 허용)
    assert res_h1["roa_op"] == pytest.approx(EXPECTED_ROA_H1)
    assert res_h1["roe"] == pytest.approx(EXPECTED_ROE_H1)
    assert res_h1["d_roa_op"] == pytest.approx(EXPECTED_D_ROA_H1)

    # 4Q(11011) 고부채(> 250%) 및 영업손실(oi_ttm <= 0) 배제 검증
    high_debt = [_qmj_rec("000200", 2022, "11011", date(2023, 3, 30), debt_ratio=260.0)]
    assert compute_ttm_metrics(high_debt, date(2023, 4, 3), sorted_calendar=cal) is None
    neg_oi = [_qmj_rec("000300", 2022, "11011", date(2023, 3, 30), oi=-10.0, oi_prev=50.0)]
    assert compute_ttm_metrics(neg_oi, date(2023, 4, 3), sorted_calendar=cal) is None

    # 횡단면 퇴화 케이스: 빈 입력, 1종목 -> 0.0
    assert compute_cross_sectional_qmj_scores({}) == {}
    single_qmj = compute_cross_sectional_qmj_scores(
        {
            "000100": {
                "roe": 0.1,
                "roa_op": 0.1,
                "neg_lev": -50.0,
                "neg_vol60": -0.02,
                "d_roa_op": 0.01,
            }
        }
    )
    assert single_qmj["000100"] == pytest.approx(EXPECTED_ZERO)

    # ADTV20 < min_adtv20 종목 배제 및 단일종목 수급 음수 배제 검증
    idx = pd.bdate_range("2022-02-01", "2022-06-30")
    rebal_day = date(2022, 5, 16)
    days = [ts.date() for ts in idx]
    low_liq_px = pd.DataFrame(
        {
            "open": np.full(len(idx), BASE_PRICE_KRW),
            "high": np.full(len(idx), BASE_PRICE_KRW * 1.01),
            "low": np.full(len(idx), BASE_PRICE_KRW * 0.99),
            "close": np.full(len(idx), BASE_PRICE_KRW),
            "volume": np.full(len(idx), LOW_VOLUME),
        },
        index=idx,
    )
    high_liq_px = low_liq_px.assign(volume=np.full(len(idx), DEFAULT_VOLUME))
    neg_flow = pd.DataFrame({"net_sum": np.full(len(idx), -10.0)}, index=idx)
    panels = build_h005_panels(
        prices={"000010": high_liq_px, "000020": low_liq_px},
        unadjusted_prices={
            "000010": {rebal_day: BASE_PRICE_KRW},
            "000020": {rebal_day: BASE_PRICE_KRW},
        },
        days=days,
        rebalance_days=[rebal_day],
        qmj_records=[
            _qmj_rec("000010", 2021, "11011", date(2022, 3, 30), oi=300.0, ni=150.0),
            _qmj_rec("000010", 2022, "11013", date(2022, 5, 13), oi=200.0, oi_prev=100.0),
            _qmj_rec("000020", 2021, "11011", date(2022, 3, 30), oi=300.0, ni=150.0),
            _qmj_rec("000020", 2022, "11013", date(2022, 5, 13), oi=200.0, oi_prev=100.0),
        ],
        share_records=[
            _share_rec("000010", 2022, "11013", date(2022, 5, 13), 1_000.0),
            _share_rec("000020", 2022, "11013", date(2022, 5, 13), 1_000.0),
        ],
        flows={"000010": neg_flow, "000020": neg_flow},
        pit_mcap_top_n=EXPECTED_TWO,
        min_adtv20=2_000_000_000.0,
        flow_unit_scale=FLOW_SCALE_TO_KRW,
    )
    assert panels.pure_qmj_universe[rebal_day] == ["000010"]
    assert panels.eligible_universe[rebal_day] == []
