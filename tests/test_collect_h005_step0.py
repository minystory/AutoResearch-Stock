"""H-005 Step 0 데이터 수집기(`scripts/collect_h005_step0.py`) TDD 단위 테스트."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import pytest

from scripts import collect_h005_step0
from scripts.backfill_pit_flow import _KisFetchContext
from scripts.collect_h004_step0 import FilingEventKey
from scripts.collect_h005_step0 import (
    _DART_CONCURRENCY,
    _DART_JITTER_MAX_S,
    _DART_RATE_PER_SEC,
    _fallback_qmj_single_accounts,
    _fetch_kis_unadjusted_for_stocks,
    _load_or_collect_qmj_batches,
    _parse_args,
    _request_h005_opendart_json,
    _run_flow_stage,
    _run_mcap_stage,
    _run_qmj_stage,
    collect_qmj_batches,
    collect_share_counts_two_pass,
    compute_dart_qmj_coverage,
    enrich_qmj_annual_prev_causal,
    has_unadjusted_split_risk,
    main,
    plan_h005_flow_backfill,
    resolve_unadjusted_rebalance_closes,
    save_pit_mcap_export,
    save_qmj_export,
    select_h005_seed_codes,
)
from src.collector.dart_qmj_pit import QmjPitRecord, ShareCountPitRecord
from src.collector.kis_gate import KisCallGate
from src.dart.collector import DartApiError, DartQuotaApiError
from src.dart.rate_limit import AsyncRateLimiter, DartRateLimitError

OVER_ONE_BATCH_CORPS = 105
EXPECTED_TWO_BATCHES = 2
EXPECTED_TWO = 2
EXPECTED_THREE = 3
EXPECTED_FOUR = 4
EXPECTED_FIVE = 5
TEST_YEAR = 2022
LOW_COVERAGE_THRESHOLD = 0.95
EXPECTED_HALF_COVERAGE = 0.50
EXPECTED_FLOW_BARS_ACCEPTED = 60
EXPECTED_FLOW_BARS_REJECTED = 59
PRE_SPLIT_RATIO = 50.0
POST_SPLIT_RATIO = 1.0
PRE_SPLIT_CLOSE = 2_500_000.0
POST_SPLIT_CLOSE = 50_000.0
EXACT_DAILY_MAY_CLOSE = 49_850.0
EXPECTED_EQ_TOP_N = 400
EXPECTED_ADTV_TOP_N = 100
EXPECTED_MIN_ADTV_QUARTERS = 2


def _make_qmj_record(  # noqa: PLR0913 — 테스트 픽스처 필드 조합 편의
    code: str,
    year: int,
    reprt_code: str,
    avail: date,
    *,
    fs_div: str = "CFS",
    assets: float | None = 2_000.0,
    equity: float | None = 1_000.0,
    oi: float | None = 200.0,
    oi_prev: float | None = 100.0,
    ni: float | None = 150.0,
    ni_prev: float | None = 80.0,
    rev: float | None = 1_200.0,
    rev_prev: float | None = 1_000.0,
) -> QmjPitRecord:
    """테스트용 QMJ PIT 레코드를 생성한다."""
    liabilities = (assets - equity) if (assets is not None and equity is not None) else None
    debt_ratio = (
        (liabilities / equity) * 100.0
        if (liabilities is not None and equity is not None and equity > 0.0)
        else None
    )
    return QmjPitRecord(
        code=code,
        bsns_year=year,
        reprt_code=reprt_code,
        fs_div=fs_div,
        rcept_no=avail.strftime("%Y%m%d") + "000001",
        available_date=avail,
        assets=assets,
        liabilities=liabilities,
        equity=equity,
        debt_ratio=debt_ratio,
        revenue=rev,
        revenue_prev=rev_prev,
        revenue_add=None,
        revenue_prev_add=None,
        operating_income=oi,
        operating_income_prev=oi_prev,
        operating_income_add=None,
        operating_income_prev_add=None,
        net_income=ni,
        net_income_prev=ni_prev,
        net_income_add=None,
        net_income_prev_add=None,
    )


def _make_share_record(
    code: str,
    year: int,
    reprt_code: str,
    avail: date,
    common_shares: float,
) -> ShareCountPitRecord:
    """테스트용 보통주 주식총수 PIT 레코드를 생성한다."""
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


def test_collect_qmj_batches_causal_enrich_and_coverage_abort(tmp_path: Path) -> None:
    """100개사 배치 분할·인과 절단·013/020 처리·전년 보강·95% 미만 중단을 검증한다."""
    corp_codes = [f"{idx:08d}" for idx in range(1, OVER_ONE_BATCH_CORPS + 1)]
    seen_chunks: list[int] = []

    async def _fake_fetch(chunk: list[str], year: int, reprt_code: str) -> dict[str, object]:
        seen_chunks.append(len(chunk))
        if reprt_code == "11014":
            return {"status": "013", "message": "조회된 데이타가 없습니다."}
        return {
            "status": "000",
            "list": [
                {
                    "rcept_no": "20220516000001",
                    "bsns_year": str(year),
                    "reprt_code": reprt_code,
                    "stock_code": "005930",
                    "fs_div": "CFS",
                    "sj_div": "BS",
                    "account_nm": "자산총계",
                    "thstrm_amount": "5000",
                },
                {
                    "rcept_no": "20220516000001",
                    "bsns_year": str(year),
                    "reprt_code": reprt_code,
                    "stock_code": "005930",
                    "fs_div": "CFS",
                    "sj_div": "BS",
                    "account_nm": "자본총계",
                    "thstrm_amount": "3000",
                },
                {
                    "rcept_no": "20220516000001",
                    "bsns_year": str(year),
                    "reprt_code": reprt_code,
                    "stock_code": "005930",
                    "fs_div": "CFS",
                    "sj_div": "IS",
                    "account_nm": "영업이익",
                    "thstrm_amount": "800",
                },
                {
                    "rcept_no": "20220516000001",
                    "bsns_year": str(year),
                    "reprt_code": reprt_code,
                    "stock_code": "005930",
                    "fs_div": "CFS",
                    "sj_div": "IS",
                    "account_nm": "당기순이익",
                    "thstrm_amount": "600",
                },
                # 2024년 이후 접수분은 as_of=2023-12-31 인과 절단으로 제외되어야 한다.
                {
                    "rcept_no": "20240401000002",
                    "bsns_year": str(year),
                    "reprt_code": reprt_code,
                    "stock_code": "000660",
                    "fs_div": "CFS",
                    "sj_div": "IS",
                    "account_nm": "영업이익",
                    "thstrm_amount": "900",
                },
            ],
        }

    recs = asyncio.run(
        collect_qmj_batches(
            corp_codes=corp_codes,
            years=[TEST_YEAR],
            reprt_codes=["11013", "11014"],
            as_of=date(2023, 12, 31),
            fetch_batch=_fake_fetch,
        )
    )
    assert seen_chunks[:EXPECTED_TWO_BATCHES] == [100, 5]
    assert len(seen_chunks) == EXPECTED_TWO_BATCHES * 2
    assert {rec.code for rec in recs} == {"005930"}
    assert all(rec.available_date <= date(2023, 12, 31) for rec in recs)

    async def _quota_fetch(_chunk: list[str], _year: int, _reprt_code: str) -> dict[str, object]:
        return {"status": "020", "message": "요청 제한 초과"}

    with pytest.raises(DartQuotaApiError):
        asyncio.run(
            collect_qmj_batches(
                corp_codes=["00126380"],
                years=[TEST_YEAR],
                reprt_codes=["11013"],
                as_of=date(2023, 12, 31),
                fetch_batch=_quota_fetch,
            )
        )

    async def _error_fetch(_chunk: list[str], _year: int, _reprt_code: str) -> dict[str, object]:
        return {"status": "900", "message": "API 장애"}

    with pytest.raises(DartApiError):
        asyncio.run(
            collect_qmj_batches(
                corp_codes=["00126380"],
                years=[TEST_YEAR],
                reprt_codes=["11013"],
                as_of=date(2023, 12, 31),
                fetch_batch=_error_fetch,
            )
        )

    # 직전 연도(2018) 11011 보강 시 미래 정정(2021-02-10)은 차단하고 과거 인과분만 복사한다.
    causal_prev = _make_qmj_record(
        "005930",
        2018,
        "11011",
        date(2019, 3, 29),
        oi=400.0,
        ni=300.0,
        rev=2_000.0,
    )
    future_prev = _make_qmj_record(
        "005930",
        2018,
        "11011",
        date(2021, 2, 10),
        oi=999.0,
        ni=999.0,
        rev=9_999.0,
    )
    target_missing_prev = _make_qmj_record(
        "005930",
        2019,
        "11011",
        date(2020, 3, 30),
        oi=500.0,
        oi_prev=None,
        ni=350.0,
        ni_prev=None,
        rev=2_500.0,
        rev_prev=None,
    )
    only_future_target = _make_qmj_record(
        "000660",
        2019,
        "11011",
        date(2020, 3, 30),
        oi=500.0,
        oi_prev=None,
        ni=350.0,
        ni_prev=None,
        rev=2_500.0,
        rev_prev=None,
    )
    only_future_prev = _make_qmj_record(
        "000660",
        2018,
        "11011",
        date(2021, 5, 1),
        oi=888.0,
        ni=777.0,
        rev=8_888.0,
    )
    enriched = enrich_qmj_annual_prev_causal(
        [causal_prev, future_prev, target_missing_prev, only_future_target, only_future_prev]
    )
    by_code_year = {(r.code, r.bsns_year, r.available_date): r for r in enriched}
    samsung_2019 = by_code_year[("005930", 2019, date(2020, 3, 30))]
    assert samsung_2019.operating_income_prev == pytest.approx(400.0)
    assert samsung_2019.net_income_prev == pytest.approx(300.0)
    assert samsung_2019.revenue_prev == pytest.approx(2_000.0)

    sk_2019 = by_code_year[("000660", 2019, date(2020, 3, 30))]
    assert sk_2019.operating_income_prev is None
    assert sk_2019.net_income_prev is None
    assert sk_2019.revenue_prev is None

    # 커버리지 계산 및 95% 미만 시 매니페스트 미작성 중단 검증
    events = [
        FilingEventKey("005930", TEST_YEAR, "11013"),
        FilingEventKey("005930", TEST_YEAR, "11012"),
        FilingEventKey("000660", TEST_YEAR, "11013"),
        FilingEventKey("000660", TEST_YEAR, "11012"),
        FilingEventKey("000990", TEST_YEAR, "11013"),
    ]
    cov_records = [
        _make_qmj_record("005930", TEST_YEAR, "11013", date(2022, 5, 16)),
        # net_income이 None이면 QMJ 유효 커버리지에서 제외되어야 한다.
        _make_qmj_record("005930", TEST_YEAR, "11012", date(2022, 8, 16), ni=None),
        _make_qmj_record("000660", TEST_YEAR, "11013", date(2022, 5, 16)),
        # as_of 이후 공시도 제외
        _make_qmj_record("000660", TEST_YEAR, "11012", date(2024, 2, 1)),
    ]
    coverage = compute_dart_qmj_coverage(
        cov_records,
        events,
        target_codes={"005930", "000660"},
        as_of=date(2023, 12, 31),
    )
    assert coverage == pytest.approx(EXPECTED_HALF_COVERAGE)

    out_json = tmp_path / "dart_pit_qmj_h005_is.json"
    with pytest.raises(SystemExit, match="coverage"):
        save_qmj_export(
            cov_records,
            out_path=out_json,
            as_of=date(2023, 12, 31),
            coverage=coverage,
            min_coverage=LOW_COVERAGE_THRESHOLD,
        )
    assert not out_json.exists()
    assert not out_json.with_suffix(".manifest.json").exists()


def test_resolve_unadjusted_rebalance_closes_skips_stable_months_and_flags_split_months() -> None:
    """50:1 액면분할 월만 일별 보충 대상으로 표시하고 안정 월은 월간 비율로 원주가를 복원한다."""
    idx = pd.bdate_range("2018-03-01", "2018-11-30")
    adj_closes = np.full(len(idx), POST_SPLIT_CLOSE, dtype=float)
    adj_df = pd.DataFrame({"close": adj_closes}, index=idx)

    # 2018-05-04 50:1 액면분할 가정: 3~4월 원주가 2,500,000(비율 50), 5~11월 원주가 50,000(비율 1)
    monthly_rows = [
        {"stck_bsop_date": "20180330", "stck_clpr": f"{int(PRE_SPLIT_CLOSE)}"},
        {"stck_bsop_date": "20180430", "stck_clpr": f"{int(PRE_SPLIT_CLOSE)}"},
        {"stck_bsop_date": "20180531", "stck_clpr": f"{int(POST_SPLIT_CLOSE)}"},
        {"stck_bsop_date": "20180731", "stck_clpr": f"{int(POST_SPLIT_CLOSE)}"},
        {"stck_bsop_date": "20180831", "stck_clpr": f"{int(POST_SPLIT_CLOSE)}"},
        {"stck_bsop_date": "20181031", "stck_clpr": f"{int(POST_SPLIT_CLOSE)}"},
        {"stck_bsop_date": "20181130", "stck_clpr": f"{int(POST_SPLIT_CLOSE)}"},
    ]
    rebal_days = [
        date(2018, 4, 2),
        date(2018, 5, 16),
        date(2018, 8, 16),
        date(2018, 11, 16),
    ]

    resolved, needs_daily = resolve_unadjusted_rebalance_closes(
        adj_df,
        monthly_rows,
        {},
        rebal_days,
    )
    assert needs_daily == {"201805"}
    assert resolved[date(2018, 4, 2)] == pytest.approx(POST_SPLIT_CLOSE * PRE_SPLIT_RATIO)
    assert resolved[date(2018, 8, 16)] == pytest.approx(POST_SPLIT_CLOSE * POST_SPLIT_RATIO)
    assert resolved[date(2018, 11, 16)] == pytest.approx(POST_SPLIT_CLOSE * POST_SPLIT_RATIO)
    assert date(2018, 5, 16) not in resolved

    resolved_after, needs_daily_after = resolve_unadjusted_rebalance_closes(
        adj_df,
        monthly_rows,
        {
            "201805": [
                {"stck_bsop_date": "20180515", "stck_clpr": "50,100"},
                {"stck_bsop_date": "20180516", "stck_clpr": "49,850"},
            ]
        },
        rebal_days,
    )
    assert needs_daily_after == set()
    assert resolved_after[date(2018, 5, 16)] == pytest.approx(EXACT_DAILY_MAY_CLOSE)
    assert resolved_after[date(2018, 4, 2)] == pytest.approx(PRE_SPLIT_CLOSE)


def test_collect_share_counts_two_pass_provisional_top_n_and_checkpoint_resume(
    tmp_path: Path,
) -> None:
    """2패스 주식총수(11011 -> 잠정 Top-N 분기), 체크포인트 재개, 분할 위험 감지를 검증한다."""
    seed_events = [
        FilingEventKey("005930", 2021, "11011"),
        FilingEventKey("005930", 2022, "11013"),
        FilingEventKey("005930", 2022, "11012"),
        FilingEventKey("000660", 2021, "11011"),
        FilingEventKey("000660", 2022, "11013"),
        FilingEventKey("000660", 2022, "11012"),
        # 000990은 잠정 시가총액 3위이므로 Pass 2 분기(11013/11012)에서 제외되어야 한다.
        FilingEventKey("000990", 2021, "11011"),
        FilingEventKey("000990", 2022, "11013"),
        FilingEventKey("000990", 2022, "11012"),
    ]
    corp_by_stock = {
        "005930": "00126380",
        "000660": "00164779",
        "000990": "00999990",
    }
    stock_by_corp = {v: k for k, v in corp_by_stock.items()}
    rebal_day = date(2022, 5, 16)
    unadjusted_closes = {
        "005930": {rebal_day: 60_000.0},
        "000660": {rebal_day: 100_000.0},
        "000990": {rebal_day: 10_000.0},
    }
    share_by_code = {
        "005930": "5,000,000",  # 300B
        "000660": "2,000,000",  # 200B
        "000990": "1,000,000",  # 10B (Top-2 탈락)
    }

    calls_run1: list[tuple[str, int, str]] = []
    checkpoint_path = tmp_path / "totqy_checkpoint.json"

    async def _fetch_interrupt_on_fifth(
        corp_code: str, year: int, reprt_code: str
    ) -> dict[str, object]:
        code = stock_by_corp[corp_code]
        calls_run1.append((corp_code, year, reprt_code))
        if len(calls_run1) == EXPECTED_FIVE:
            return {"status": "020", "message": "요청 제한 초과"}
        avail = "20220330" if reprt_code == "11011" else "20220513"
        return {
            "status": "000",
            "list": [
                {
                    "rcept_no": f"{avail}000001",
                    "se": "보통주",
                    "istc_totqy": share_by_code[code],
                }
            ],
        }

    with pytest.raises(DartQuotaApiError):
        asyncio.run(
            collect_share_counts_two_pass(
                seed_events=seed_events,
                corp_by_stock=corp_by_stock,
                unadjusted_closes=unadjusted_closes,
                rebalance_days=[rebal_day],
                as_of=date(2023, 12, 31),
                checkpoint_path=checkpoint_path,
                fetch_totqy=_fetch_interrupt_on_fifth,
                provisional_top_n=2,
                checkpoint_interval=1,
            )
        )
    assert checkpoint_path.exists()
    ckpt_payload = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert len(ckpt_payload["completed_keys"]) == EXPECTED_FOUR
    # 1차 실행: Pass 1 3건 완료 + Pass 2 1건 완료 + 5번째 호출에서 020 중단
    assert len(calls_run1) == EXPECTED_FIVE

    calls_run2: list[tuple[str, int, str]] = []

    async def _fetch_resume(corp_code: str, year: int, reprt_code: str) -> dict[str, object]:
        code = stock_by_corp[corp_code]
        calls_run2.append((corp_code, year, reprt_code))
        avail = "20220330" if reprt_code == "11011" else "20220513"
        return {
            "status": "000",
            "list": [
                {
                    "rcept_no": f"{avail}000001",
                    "se": "보통주",
                    "istc_totqy": share_by_code[code],
                }
            ],
        }

    resumed_records = asyncio.run(
        collect_share_counts_two_pass(
            seed_events=seed_events,
            corp_by_stock=corp_by_stock,
            unadjusted_closes=unadjusted_closes,
            rebalance_days=[rebal_day],
            as_of=date(2023, 12, 31),
            checkpoint_path=checkpoint_path,
            fetch_totqy=_fetch_resume,
            provisional_top_n=2,
            checkpoint_interval=1,
        )
    )
    # Pass 1 3건 + Pass 2 (Top-2: 005930 2건 + 000660 2건) = 총 7건, 이미 완료된 4건은 재호출 금지
    assert len(calls_run2) == EXPECTED_THREE
    called_pairs = {(stock_by_corp[cc], rc) for cc, _, rc in calls_run1[:4] + calls_run2}
    assert ("000990", "11013") not in called_pairs
    assert ("000990", "11012") not in called_pairs
    assert {(r.code, r.reprt_code) for r in resumed_records} == {
        ("005930", "11011"),
        ("005930", "11013"),
        ("005930", "11012"),
        ("000660", "11011"),
        ("000660", "11013"),
        ("000660", "11012"),
        ("000990", "11011"),
    }

    # has_unadjusted_split_risk 검증: 1.5x 이상 점프 시 True, (0.67, 1.5) 이내면 False
    safe_shares = [
        _make_share_record("000100", 2020, "11011", date(2021, 3, 30), 1_000_000.0),
        _make_share_record("000100", 2021, "11011", date(2022, 3, 30), 1_200_000.0),
    ]
    jump_shares = [
        _make_share_record("005930", 2017, "11011", date(2018, 3, 30), 1_000_000.0),
        _make_share_record("005930", 2018, "11013", date(2018, 5, 15), 50_000_000.0),
    ]
    borderline_jump = [
        _make_share_record("000200", 2020, "11011", date(2021, 3, 30), 1_000_000.0),
        _make_share_record("000200", 2021, "11011", date(2022, 3, 30), 1_500_000.0),
    ]
    assert has_unadjusted_split_risk(safe_shares) is False
    assert has_unadjusted_split_risk(jump_shares) is True
    assert has_unadjusted_split_risk(borderline_jump) is True


def test_plan_h005_flow_backfill_targets_causal_pit_mcap_top_n_and_60_bars(
    tmp_path: Path,
) -> None:
    """PIT 시가총액 상위 N(무수정 원주가*보통주)과 60거래일 수급 기준·미래 누수 차단을 검증한다."""
    idx = pd.bdate_range("2022-02-01", "2022-06-30")
    rebal_day = date(2022, 5, 16)
    prices = {
        code: pd.DataFrame(
            {
                "open": np.full(len(idx), 10_000.0),
                "high": np.full(len(idx), 10_100.0),
                "low": np.full(len(idx), 9_900.0),
                "close": np.full(len(idx), 10_000.0),
                "volume": np.full(len(idx), 100_000.0),
            },
            index=idx,
        )
        for code in ("005930", "000660", "000100")
    }
    unadjusted_closes = {
        "005930": {rebal_day: 50_000.0},
        "000660": {rebal_day: 30_000.0},
        "000100": {rebal_day: 10_000.0},
    }
    share_records = [
        _make_share_record("005930", 2022, "11013", date(2022, 5, 13), 10_000_000.0),  # 500B
        _make_share_record("000660", 2022, "11013", date(2022, 5, 13), 10_000_000.0),  # 300B
        _make_share_record("000100", 2022, "11013", date(2022, 5, 13), 10_000_000.0),  # 100B
        # 미래 공시(2022-06-01)는 2022-05-16 PIT_MCap Top-2 선정에 누수되면 안 된다.
        _make_share_record("000100", 2022, "11012", date(2022, 6, 1), 99_000_000.0),
    ]

    flow_dir = tmp_path / "flows"
    flow_dir.mkdir()
    pos = int(idx.searchsorted(pd.Timestamp(rebal_day), side="right"))
    trailing_60 = idx[pos - EXPECTED_FLOW_BARS_ACCEPTED : pos]
    trailing_59 = idx[pos - EXPECTED_FLOW_BARS_REJECTED : pos]

    # 000660: 정확히 60거래일 수급 보유 -> 커버됨
    pd.DataFrame(
        {
            "foreign_net": np.full(len(trailing_60), 10.0),
            "inst_net": np.full(len(trailing_60), 10.0),
            "net_sum": np.full(len(trailing_60), 20.0),
        },
        index=trailing_60,
    ).to_pickle(flow_dir / "000660_20220201_20220630.pkl")

    # 005930: 59거래일 수급만 보유 -> 60거래일 미충족으로 누락 구간에 포함
    pd.DataFrame(
        {
            "foreign_net": np.full(len(trailing_59), 10.0),
            "inst_net": np.full(len(trailing_59), 10.0),
            "net_sum": np.full(len(trailing_59), 20.0),
        },
        index=trailing_59,
    ).to_pickle(flow_dir / "005930_20220201_20220630.pkl")

    plan = plan_h005_flow_backfill(
        prices=prices,
        share_records=share_records,
        unadjusted_closes=unadjusted_closes,
        rebalance_days=[rebal_day],
        flow_cache_dir=flow_dir,
        pit_mcap_top_n=EXPECTED_TWO,
    )
    assert plan.unique_pit_codes == EXPECTED_TWO
    assert set(plan.missing_spans) == {"005930"}
    assert "000660" not in plan.missing_spans
    assert "000100" not in plan.missing_spans
    assert plan.avg_daily_coverage == pytest.approx(EXPECTED_HALF_COVERAGE)


def test_seed_selection_cli_defaults_and_mcap_export_guard(tmp_path: Path) -> None:
    """시드 합집합 선정, CLI 기본값, 95% 미만 PIT MCap 저장 중단을 검증한다."""
    idx = pd.bdate_range("2022-01-03", "2022-06-30")
    rebal_day1 = date(2022, 4, 1)
    rebal_day2 = date(2022, 5, 16)
    prices = {
        # 005930: 자본 1위
        "005930": pd.DataFrame(
            {"close": np.full(len(idx), 50_000.0), "volume": np.full(len(idx), 10_000.0)},
            index=idx,
        ),
        # 000660: 자본은 없지만 ADTV20 2회 이상 상위
        "000660": pd.DataFrame(
            {"close": np.full(len(idx), 50_000.0), "volume": np.full(len(idx), 100_000.0)},
            index=idx,
        ),
        # 000100: ADTV20 >= 20억이지만 1회만 충족 (min_adtv_quarters=2 탈락)
        "000100": pd.DataFrame(
            {
                "close": np.full(len(idx), 50_000.0),
                "volume": np.where(idx <= pd.Timestamp(rebal_day1), 100_000.0, 1_000.0),
            },
            index=idx,
        ),
    }
    seed_codes = select_h005_seed_codes(
        annual_equity_by_year={2021: {"005930": 1_000.0}},
        prices=prices,
        rebalance_days=[rebal_day1, rebal_day2],
        common_codes={"005930", "000660", "000100"},
        corp_codes={"005930", "000660", "000100"},
        eq_top_n=1,
        adtv_top_n=2,
        min_adtv_quarters=EXPECTED_MIN_ADTV_QUARTERS,
    )
    assert seed_codes == ["000660", "005930"]

    args = _parse_args([])
    assert args.stage == "all"
    assert args.eq_top_n == EXPECTED_EQ_TOP_N
    assert args.adtv_top_n == EXPECTED_ADTV_TOP_N
    assert args.min_adtv_quarters == EXPECTED_MIN_ADTV_QUARTERS
    assert args.out_qmj == Path("data/exports/dart_pit_qmj_h005_is.json")
    assert args.out_mcap == Path("data/exports/pit_mcap_h005_is.json")
    assert args.out_flow_manifest == Path("data/exports/flow_cache_h005_is_manifest.json")

    out_mcap = tmp_path / "pit_mcap_h005_is.json"
    with pytest.raises(SystemExit, match="coverage"):
        save_pit_mcap_export(
            share_records=[_make_share_record("005930", 2022, "11013", date(2022, 5, 13), 1_000.0)],
            unadjusted_closes={"005930": {rebal_day2: 50_000.0}},
            seed_codes=["005930"],
            rebalance_days=[rebal_day2],
            out_path=out_mcap,
            as_of=date(2023, 12, 31),
            coverage=0.90,
            delisted_fallback_codes=0,
        )
    assert not out_mcap.exists()
    assert not out_mcap.with_suffix(".manifest.json").exists()

    # 정상 커버리지 저장 시 JSON·매니페스트 생성 검증
    digest, manifest_path = save_pit_mcap_export(
        share_records=[_make_share_record("005930", 2022, "11013", date(2022, 5, 13), 1_000.0)],
        unadjusted_closes={"005930": {rebal_day2: 50_000.0}},
        seed_codes=["005930"],
        rebalance_days=[rebal_day2],
        out_path=out_mcap,
        as_of=date(2023, 12, 31),
        coverage=1.0,
        delisted_fallback_codes=0,
    )
    assert out_mcap.exists()
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest_data["sha256"] == digest


def test_qmj_fallback_checkpoint_resume_and_logger_silencing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """QMJ 단건 폴백 체크포인트 재개·저장 성공 및 전 스테이지 HTTP 로거 침묵을 검증한다."""
    qmj_ckpt = tmp_path / ".h005_qmj_fallback_cache.json"
    fb_calls: list[tuple[str, str, str]] = []

    async def _fb_quota_second(
        corp_code: str, _year: int, reprt_code: str, fs_div: str
    ) -> dict[str, object]:
        fb_calls.append((corp_code, reprt_code, fs_div))
        if len(fb_calls) == EXPECTED_TWO:
            return {"status": "020", "message": "한도 초과"}
        return {
            "status": "000",
            "list": [
                {
                    "rcept_no": "20220516000001",
                    "sj_div": "BS",
                    "account_nm": "자산총계",
                    "thstrm_amount": "5000",
                },
                {
                    "rcept_no": "20220516000001",
                    "sj_div": "BS",
                    "account_nm": "자본총계",
                    "thstrm_amount": "3000",
                },
                {
                    "rcept_no": "20220516000001",
                    "sj_div": "IS",
                    "account_nm": "영업이익",
                    "thstrm_amount": "800",
                },
                {
                    "rcept_no": "20220516000001",
                    "sj_div": "IS",
                    "account_nm": "당기순이익",
                    "thstrm_amount": "600",
                },
            ],
        }

    missing_ev = [
        FilingEventKey("005930", TEST_YEAR, "11013"),
        FilingEventKey("000660", TEST_YEAR, "11013"),
    ]
    with pytest.raises(DartQuotaApiError):
        asyncio.run(
            _fallback_qmj_single_accounts(
                missing_keys=missing_ev,
                corp_by_stock={"005930": "00126380", "000660": "00164779"},
                as_of=date(2023, 12, 31),
                checkpoint_path=qmj_ckpt,
                fetch_single=_fb_quota_second,
                checkpoint_interval=1,
            )
        )
    assert qmj_ckpt.exists()

    resumed_fb_calls: list[tuple[str, str, str]] = []

    async def _fb_resume(
        corp_code: str, _year: int, reprt_code: str, fs_div: str
    ) -> dict[str, object]:
        resumed_fb_calls.append((corp_code, reprt_code, fs_div))
        return await _fb_quota_second(corp_code, TEST_YEAR, reprt_code, fs_div)

    fb_out = asyncio.run(
        _fallback_qmj_single_accounts(
            missing_keys=missing_ev,
            corp_by_stock={"005930": "00126380", "000660": "00164779"},
            as_of=date(2023, 12, 31),
            checkpoint_path=qmj_ckpt,
            fetch_single=_fb_resume,
            checkpoint_interval=1,
        )
    )
    assert len(resumed_fb_calls) == 1
    assert {r.code for r in fb_out} == {"005930", "000660"}

    qmj_out = tmp_path / "dart_pit_qmj_h005_is.json"
    qmj_digest, qmj_manifest = save_qmj_export(
        fb_out,
        out_path=qmj_out,
        as_of=date(2023, 12, 31),
        coverage=1.0,
    )
    assert qmj_out.exists()
    qmj_meta = json.loads(qmj_manifest.read_text(encoding="utf-8"))
    assert qmj_meta["sha256"] == qmj_digest
    assert qmj_meta["source"] == "opendart_fnlttMultiAcnt_qmj"

    # 모든 스테이지 진입 시 httpx/httpcore 로거가 WARNING으로 낮춰지는지 검증 (DB/캐시 미접근)
    monkeypatch.delenv("DART_DB_URL", raising=False)
    monkeypatch.delenv("DB_URL", raising=False)
    isolated_args = _parse_args(
        [
            "--stock-data",
            str(tmp_path / "stocks"),
            "--market-file",
            str(tmp_path / "missing_102110.pkl"),
            "--out-qmj",
            str(tmp_path / "qmj.json"),
            "--out-mcap",
            str(tmp_path / "missing_mcap.json"),
        ]
    )

    logging.getLogger("httpx").setLevel(logging.INFO)
    logging.getLogger("httpcore").setLevel(logging.INFO)
    with pytest.raises(SystemExit):
        asyncio.run(_run_qmj_stage(isolated_args, date(2023, 12, 31)))
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING

    logging.getLogger("httpx").setLevel(logging.INFO)
    logging.getLogger("httpcore").setLevel(logging.INFO)
    with pytest.raises(SystemExit):
        asyncio.run(_run_mcap_stage(isolated_args, date(2016, 5, 16), date(2023, 12, 31)))
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING

    logging.getLogger("httpx").setLevel(logging.INFO)
    logging.getLogger("httpcore").setLevel(logging.INFO)
    with pytest.raises(SystemExit):
        _run_flow_stage(isolated_args, date(2016, 5, 16), date(2023, 12, 31))
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING


def test_kis_transient_and_api_errors_do_not_poison_raw_price_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """KIS HTTP 재시도 소진 및 rt_cd!=0 오류가 원주가 JSON 캐시를 오염시키지 않음을 검증한다."""

    async def _fast_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

    idx = pd.bdate_range("2018-03-01", "2018-06-30")
    prices = {
        "005930": pd.DataFrame({"close": np.full(len(idx), 50_000.0)}, index=idx),
        "000660": pd.DataFrame({"close": np.full(len(idx), 50_000.0)}, index=idx),
    }
    rebal_days = [date(2018, 5, 16)]
    gate = KisCallGate(enabled=False)

    # 1) 월봉 조회 중 httpx.ConnectError 반복 시 RuntimeError 발생 및 {code}_m.json 미생성
    def _transport_http_fail(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("transient network failure")

    async def _run_http_fail() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_transport_http_fail)) as client:
            ctx = _KisFetchContext(
                client=client,
                gate=gate,
                base_url="https://example.test",
                token="t",
                appkey="k",
                appsecret="s",
            )
            await _fetch_kis_unadjusted_for_stocks(
                ctx=ctx,
                codes=["005930"],
                prices=prices,
                rebalance_days=rebal_days,
                raw_price_cache=tmp_path / "raw_http_fail",
                monthly_start=date(2018, 1, 1),
                end=date(2018, 6, 30),
            )

    with pytest.raises(RuntimeError):
        asyncio.run(_run_http_fail())
    assert not (tmp_path / "raw_http_fail" / "005930_m.json").exists()

    # 2) 월봉은 rt_cd="0" 성공 후 일봉에서 rt_cd="1" 실패 시 {code}_d_201805.json 미생성
    def _transport_daily_api_fail(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        if params.get("FID_PERIOD_DIV_CODE") == "M":
            return httpx.Response(
                200,
                json={
                    "rt_cd": "0",
                    "output2": [
                        {"stck_bsop_date": "20180430", "stck_clpr": "2500000"},
                        {"stck_bsop_date": "20180531", "stck_clpr": "50000"},
                    ],
                },
            )
        return httpx.Response(200, json={"rt_cd": "1", "msg_cd": "EGW99999"})

    async def _run_daily_fail() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_transport_daily_api_fail)
        ) as client:
            ctx = _KisFetchContext(
                client=client,
                gate=gate,
                base_url="https://example.test",
                token="t",
                appkey="k",
                appsecret="s",
            )
            await _fetch_kis_unadjusted_for_stocks(
                ctx=ctx,
                codes=["005930"],
                prices=prices,
                rebalance_days=rebal_days,
                raw_price_cache=tmp_path / "raw_daily_fail",
                monthly_start=date(2018, 1, 1),
                end=date(2018, 6, 30),
            )

    with pytest.raises(RuntimeError):
        asyncio.run(_run_daily_fail())
    assert (tmp_path / "raw_daily_fail" / "005930_m.json").exists()
    assert not (tmp_path / "raw_daily_fail" / "005930_d_201805.json").exists()

    # 3) 정상 rt_cd="0" 빈 output2(상장폐지)는 안전하게 캐시되고 kis_empty_codes로 분류
    def _transport_empty_delisted(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"rt_cd": "0", "output2": []})

    async def _run_delisted() -> tuple[dict[str, dict[date, float]], set[str]]:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_transport_empty_delisted)
        ) as client:
            ctx = _KisFetchContext(
                client=client,
                gate=gate,
                base_url="https://example.test",
                token="t",
                appkey="k",
                appsecret="s",
            )
            return await _fetch_kis_unadjusted_for_stocks(
                ctx=ctx,
                codes=["000660"],
                prices=prices,
                rebalance_days=rebal_days,
                raw_price_cache=tmp_path / "raw_delisted",
                monthly_start=date(2018, 1, 1),
                end=date(2018, 6, 30),
            )

    unadj, empty_codes = asyncio.run(_run_delisted())
    assert unadj == {}
    assert empty_codes == {"000660"}
    assert (tmp_path / "raw_delisted" / "000660_m.json").exists()


def test_qmj_fallback_error_statuses_stay_pending_and_empty_fs_div_falls_back(
    tmp_path: Path,
) -> None:
    """단건 QMJ 폴백의 999/800 오류 시 완료 오염 차단 및 빈 fs_div 폴백을 검증한다."""
    ckpt_path = tmp_path / ".h005_qmj_fallback_cache.json"
    missing_ev = [
        FilingEventKey("005930", TEST_YEAR, "11013"),
        FilingEventKey("000660", TEST_YEAR, "11013"),
    ]
    corp_by_stock = {"005930": "00126380", "000660": "00164779"}
    calls_phase1: list[tuple[str, str]] = []

    def _valid_rows_with_blank_keys() -> list[dict[str, Any]]:
        return [
            {
                "rcept_no": "20220516000001",
                "bsns_year": "",
                "reprt_code": None,
                "fs_div": "",
                "sj_div": "BS",
                "account_nm": "자산총계",
                "thstrm_amount": "5000",
            },
            {
                "rcept_no": "20220516000001",
                "fs_div": "",
                "sj_div": "BS",
                "account_nm": "자본총계",
                "thstrm_amount": "3000",
            },
            {
                "rcept_no": "20220516000001",
                "fs_div": "  ",
                "sj_div": "IS",
                "account_nm": "영업이익",
                "thstrm_amount": "800",
            },
            {
                "rcept_no": "20220516000001",
                "fs_div": "",
                "sj_div": "IS",
                "account_nm": "당기순이익",
                "thstrm_amount": "600",
            },
        ]

    async def _fetch_with_999(
        corp_code: str, _year: int, reprt_code: str, _fs_div: str
    ) -> dict[str, object]:
        calls_phase1.append((corp_code, reprt_code))
        if corp_code == "00126380":
            return {"status": "000", "list": _valid_rows_with_blank_keys()}
        return {"status": "999", "message": "HTTP retry exhausted"}

    with pytest.raises(DartApiError):
        asyncio.run(
            _fallback_qmj_single_accounts(
                missing_keys=missing_ev,
                corp_by_stock=corp_by_stock,
                as_of=date(2023, 12, 31),
                checkpoint_path=ckpt_path,
                fetch_single=_fetch_with_999,
                checkpoint_interval=1,
            )
        )

    ckpt_data = json.loads(ckpt_path.read_text(encoding="utf-8"))
    assert ckpt_data["completed_keys"] == ["005930|2022|11013"]
    assert len(ckpt_data["records"]) == 1
    assert ckpt_data["records"][0]["fs_div"] == "CFS"

    calls_phase2: list[tuple[str, str]] = []

    async def _fetch_with_800(
        corp_code: str, _year: int, reprt_code: str, _fs_div: str
    ) -> dict[str, object]:
        calls_phase2.append((corp_code, reprt_code))
        return {"status": "800", "message": "시스템 점검"}

    with pytest.raises(DartApiError):
        asyncio.run(
            _fallback_qmj_single_accounts(
                missing_keys=missing_ev,
                corp_by_stock=corp_by_stock,
                as_of=date(2023, 12, 31),
                checkpoint_path=ckpt_path,
                fetch_single=_fetch_with_800,
                checkpoint_interval=1,
            )
        )
    assert calls_phase2 == [("00164779", "11013")]

    calls_phase3: list[tuple[str, str]] = []

    async def _fetch_resume_fixed(
        corp_code: str, _year: int, reprt_code: str, _fs_div: str
    ) -> dict[str, object]:
        calls_phase3.append((corp_code, reprt_code))
        return {"status": "000", "list": _valid_rows_with_blank_keys()}

    resumed = asyncio.run(
        _fallback_qmj_single_accounts(
            missing_keys=missing_ev,
            corp_by_stock=corp_by_stock,
            as_of=date(2023, 12, 31),
            checkpoint_path=ckpt_path,
            fetch_single=_fetch_resume_fixed,
            checkpoint_interval=1,
        )
    )
    assert calls_phase3 == [("00164779", "11013")]
    assert {r.code for r in resumed} == {"005930", "000660"}


def test_empty_flow_plan_and_flow_stage_fail_closed_and_main_date_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """빈 수급 계획 0.0 반환, 빈/저커버리지 수급 매니페스트 중단, 역전 날짜 차단을 검증한다."""
    idx = pd.bdate_range("2022-02-01", "2022-06-30")
    rebal_day = date(2022, 5, 16)
    prices = {
        "005930": pd.DataFrame(
            {"close": np.full(len(idx), 10_000.0), "volume": np.full(len(idx), 100_000.0)},
            index=idx,
        )
    }

    plan_no_rebal = plan_h005_flow_backfill(
        prices=prices,
        share_records=[],
        unadjusted_closes={},
        rebalance_days=[],
        flow_cache_dir=tmp_path / "flows",
    )
    assert plan_no_rebal.avg_daily_coverage == 0.0
    assert plan_no_rebal.min_daily_coverage == 0.0

    plan_no_prices = plan_h005_flow_backfill(
        prices={},
        share_records=[],
        unadjusted_closes={},
        rebalance_days=[rebal_day],
        flow_cache_dir=tmp_path / "flows",
    )
    assert plan_no_prices.avg_daily_coverage == 0.0
    assert plan_no_prices.min_daily_coverage == 0.0

    plan_no_shares = plan_h005_flow_backfill(
        prices=prices,
        share_records=[],
        unadjusted_closes={"005930": {rebal_day: 50_000.0}},
        rebalance_days=[rebal_day],
        flow_cache_dir=tmp_path / "flows",
    )
    assert plan_no_shares.unique_pit_codes == 0
    assert plan_no_shares.avg_daily_coverage == 0.0
    assert plan_no_shares.min_daily_coverage == 0.0

    # 빈 PIT 시총 내보내기 파일로 _run_flow_stage 실행 시 매니페스트 미작성 중단 검증
    stock_dir = tmp_path / "stocks"
    stock_dir.mkdir()
    prices["005930"].to_pickle(stock_dir / "005930.pkl")
    empty_mcap = tmp_path / "pit_mcap_empty.json"
    empty_mcap.write_text(
        json.dumps(
            {
                "schema_version": "1",
                "as_of": "2022-06-30",
                "seed_codes": ["005930"],
                "coverage": 1.0,
                "share_records": [],
                "unadjusted_closes": {"005930": {rebal_day.isoformat(): 50_000.0}},
            }
        ),
        encoding="utf-8",
    )
    out_manifest = tmp_path / "flow_manifest.json"
    flow_args = _parse_args(
        [
            "--stage",
            "flow",
            "--stock-data",
            str(stock_dir),
            "--market-file",
            str(tmp_path / "missing_102110.pkl"),
            "--flow-cache",
            str(tmp_path / "flows"),
            "--out-mcap",
            str(empty_mcap),
            "--out-flow-manifest",
            str(out_manifest),
            "--start",
            "2022-02-01",
            "--end",
            "2022-06-30",
        ]
    )
    with pytest.raises(SystemExit):
        _run_flow_stage(flow_args, date(2022, 2, 1), date(2022, 6, 30))
    assert not out_manifest.exists()

    # 저커버리지(< 0.98) 시에도 매니페스트 미작성 중단 검증
    low_mcap = tmp_path / "pit_mcap_low_cov.json"
    low_mcap.write_text(
        json.dumps(
            {
                "schema_version": "1",
                "as_of": "2022-06-30",
                "seed_codes": ["005930"],
                "coverage": 1.0,
                "share_records": [
                    _make_share_record(
                        "005930", 2022, "11013", date(2022, 5, 13), 1_000.0
                    ).to_dict()
                ],
                "unadjusted_closes": {"005930": {rebal_day.isoformat(): 50_000.0}},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "scripts.collect_h005_step0._resolve_kis_token",
        lambda _base: ("tok", "key", "sec"),
    )

    async def _noop_backfill(*_a: object, **_kw: object) -> dict[str, object]:
        return {"saved_files": 0, "stopped_reason": "empty"}

    monkeypatch.setattr("scripts.collect_h005_step0.backfill_missing_spans", _noop_backfill)
    low_args = _parse_args(
        [
            "--stage",
            "flow",
            "--stock-data",
            str(stock_dir),
            "--market-file",
            str(tmp_path / "missing_102110.pkl"),
            "--flow-cache",
            str(tmp_path / "flows"),
            "--out-mcap",
            str(low_mcap),
            "--out-flow-manifest",
            str(out_manifest),
            "--start",
            "2022-02-01",
            "--end",
            "2022-06-30",
        ]
    )
    with pytest.raises(SystemExit, match="coverage"):
        _run_flow_stage(low_args, date(2022, 2, 1), date(2022, 6, 30))
    assert not out_manifest.exists()

    with pytest.raises(SystemExit):
        main(["--start", "2023-12-31", "--end", "2023-01-01"])


def test_request_h005_opendart_json_retries_quota_and_masks_secret(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OpenDART HTTP 재시도 복구·소진 예외·020 즉시 중단 및 비밀키 마스킹을 검증한다."""
    secret_key = "SECRET_DART_KEY_12345"
    caplog.set_level(logging.WARNING)
    attempts = 0
    sleep_delays: list[float] = []

    async def _record_sleep(delay: float) -> None:
        sleep_delays.append(delay)

    def _transport_recover(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts <= EXPECTED_TWO:
            raise httpx.ReadError("peer closed connection")
        if attempts == EXPECTED_THREE:
            return httpx.Response(503, json={"message": "unavailable"})
        return httpx.Response(200, json={"status": "000", "list": [{"ok": 1}]})

    async def _call_recover() -> dict[str, Any]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_transport_recover)) as client:
            return await _request_h005_opendart_json(
                client,
                "fnlttSinglAcntAll.json",
                {"crtfc_key": secret_key, "corp_code": "00126380"},
                max_retries=6,
                sleep_fn=_record_sleep,
            )

    payload = asyncio.run(_call_recover())
    assert payload == {"status": "000", "list": [{"ok": 1}]}
    assert sleep_delays == [2.0, 4.0, 8.0]
    assert secret_key not in caplog.text
    assert "crtfc_key" not in caplog.text
    assert "ReadError" in caplog.text
    assert "HTTPStatusError" in caplog.text

    # max_retries 소진 시 DartApiError("HTTP", ...) 발생 및 비밀키 미노출 검증
    caplog.clear()
    exhaust_delays: list[float] = []

    async def _exhaust_sleep(delay: float) -> None:
        exhaust_delays.append(delay)

    def _transport_always_read_err(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadError("reset by peer")

    async def _call_exhaust() -> dict[str, Any]:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_transport_always_read_err)
        ) as client:
            return await _request_h005_opendart_json(
                client,
                "fnlttMultiAcnt.json",
                {"crtfc_key": secret_key, "corp_code": "00126380"},
                max_retries=3,
                sleep_fn=_exhaust_sleep,
            )

    with pytest.raises(DartApiError) as exc_info:
        asyncio.run(_call_exhaust())
    assert exc_info.value.status == "HTTP"
    assert exhaust_delays == [2.0, 4.0]
    assert secret_key not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    assert secret_key not in caplog.text
    assert "crtfc_key" not in caplog.text


def test_request_h005_opendart_json_quota_aborts_without_retry() -> None:
    """OpenDART ``020`` 쿼터 응답 시 재시도 없이 즉시 ``DartQuotaApiError``를 발생시킨다."""
    secret_key = "SECRET_DART_KEY_12345"
    quota_calls = 0
    quota_delays: list[float] = []

    async def _quota_sleep(delay: float) -> None:
        quota_delays.append(delay)

    def _transport_quota(_request: httpx.Request) -> httpx.Response:
        nonlocal quota_calls
        quota_calls += 1
        return httpx.Response(200, json={"status": "020", "message": "한도 초과"})

    async def _call_quota() -> dict[str, Any]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_transport_quota)) as client:
            return await _request_h005_opendart_json(
                client,
                "fnlttMultiAcnt.json",
                {"crtfc_key": secret_key, "corp_code": "00126380"},
                max_retries=6,
                sleep_fn=_quota_sleep,
            )

    with pytest.raises(DartQuotaApiError):
        asyncio.run(_call_quota())
    assert quota_calls == 1
    assert quota_delays == []


def test_load_or_collect_qmj_batches_cache_hit_and_invalidation(tmp_path: Path) -> None:
    """``fnlttMultiAcnt`` 배치 캐시 적중(0건 재호출) 및 지문 변경 무효화를 검증한다."""
    cache_path = tmp_path / ".h005_qmj_batch_cache.json"
    batch_calls: list[tuple[tuple[str, ...], int, str]] = []

    async def _fake_batch(chunk: list[str], year: int, reprt_code: str) -> dict[str, object]:
        batch_calls.append((tuple(chunk), year, reprt_code))
        avail_day = f"{year}0516" if reprt_code != "11011" else f"{year + 1}0330"
        return {
            "status": "000",
            "list": [
                {
                    "rcept_no": f"{avail_day}000001",
                    "bsns_year": str(year),
                    "reprt_code": reprt_code,
                    "stock_code": "005930",
                    "fs_div": "CFS",
                    "sj_div": "BS",
                    "account_nm": "자산총계",
                    "thstrm_amount": "5000",
                },
                {
                    "rcept_no": f"{avail_day}000001",
                    "bsns_year": str(year),
                    "reprt_code": reprt_code,
                    "stock_code": "005930",
                    "fs_div": "CFS",
                    "sj_div": "BS",
                    "account_nm": "자본총계",
                    "thstrm_amount": "3000",
                },
                {
                    "rcept_no": f"{avail_day}000001",
                    "bsns_year": str(year),
                    "reprt_code": reprt_code,
                    "stock_code": "005930",
                    "fs_div": "CFS",
                    "sj_div": "IS",
                    "account_nm": "영업이익",
                    "thstrm_amount": "800",
                },
                {
                    "rcept_no": f"{avail_day}000001",
                    "bsns_year": str(year),
                    "reprt_code": reprt_code,
                    "stock_code": "005930",
                    "fs_div": "CFS",
                    "sj_div": "IS",
                    "account_nm": "당기순이익",
                    "thstrm_amount": "600",
                },
            ],
        }

    first = asyncio.run(
        _load_or_collect_qmj_batches(
            cache_path=cache_path,
            corp_codes=["00126380"],
            start_year=2015,
            end_year=2016,
            as_of=date(2023, 12, 31),
            fetch_batch=_fake_batch,
        )
    )
    assert cache_path.exists()
    # 2015(11011 1건) + 2016(4종) = 5건
    assert len(batch_calls) == EXPECTED_FIVE
    assert len(first) == EXPECTED_FIVE

    # 동일 지문 재실행 시 fetch_batch 호출 0건
    hit_calls: list[tuple[tuple[str, ...], int, str]] = []

    async def _fail_if_called(chunk: list[str], year: int, reprt_code: str) -> dict[str, object]:
        hit_calls.append((tuple(chunk), year, reprt_code))
        raise AssertionError("cache hit must not call fetch_batch")

    cached = asyncio.run(
        _load_or_collect_qmj_batches(
            cache_path=cache_path,
            corp_codes=["00126380"],
            start_year=2015,
            end_year=2016,
            as_of=date(2023, 12, 31),
            fetch_batch=_fail_if_called,
        )
    )
    assert hit_calls == []
    assert cached == first

    # 다른 corp_codes 시 캐시 무효화 및 재수집
    batch_calls.clear()
    asyncio.run(
        _load_or_collect_qmj_batches(
            cache_path=cache_path,
            corp_codes=["00126380", "00164779"],
            start_year=2015,
            end_year=2016,
            as_of=date(2023, 12, 31),
            fetch_batch=_fake_batch,
        )
    )
    assert len(batch_calls) == EXPECTED_FIVE

    # 다른 end_year 시 캐시 무효화 및 재수집
    batch_calls.clear()
    asyncio.run(
        _load_or_collect_qmj_batches(
            cache_path=cache_path,
            corp_codes=["00126380", "00164779"],
            start_year=2015,
            end_year=2017,
            as_of=date(2023, 12, 31),
            fetch_batch=_fake_batch,
        )
    )
    # 2015(1) + 2016(4) + 2017(4) = 9건
    expected_nine = 9
    assert len(batch_calls) == expected_nine


def test_blank_bsns_year_fallback_and_two_pass_provisional_uses_11011_only(
    tmp_path: Path,
) -> None:
    """공백 ``bsns_year`` 폴백과 2패스 재개 시 ``11011`` 전용 잠정 시총 산정을 검증한다."""
    blank_rows = [
        {
            "rcept_no": "20220516000001",
            "bsns_year": "   ",
            "reprt_code": "11013",
            "stock_code": "005930",
            "fs_div": "CFS",
            "sj_div": "BS",
            "account_nm": "자산총계",
            "thstrm_amount": "5000",
        },
        {
            "rcept_no": "20220516000001",
            "bsns_year": "   ",
            "reprt_code": "11013",
            "stock_code": "005930",
            "fs_div": "CFS",
            "sj_div": "BS",
            "account_nm": "자본총계",
            "thstrm_amount": "3000",
        },
        {
            "rcept_no": "20220516000001",
            "bsns_year": "   ",
            "reprt_code": "11013",
            "stock_code": "005930",
            "fs_div": "CFS",
            "sj_div": "IS",
            "account_nm": "영업이익",
            "thstrm_amount": "800",
        },
        {
            "rcept_no": "20220516000001",
            "bsns_year": "   ",
            "reprt_code": "11013",
            "stock_code": "005930",
            "fs_div": "CFS",
            "sj_div": "IS",
            "account_nm": "당기순이익",
            "thstrm_amount": "600",
        },
    ]

    async def _batch_blank(_chunk: list[str], _yr: int, _rc: str) -> dict[str, object]:
        return {"status": "000", "list": blank_rows}

    batch_recs = asyncio.run(
        collect_qmj_batches(
            corp_codes=["00126380"],
            years=[TEST_YEAR],
            reprt_codes=["11013"],
            as_of=date(2023, 12, 31),
            fetch_batch=_batch_blank,
        )
    )
    assert len(batch_recs) == 1
    assert batch_recs[0].bsns_year == TEST_YEAR

    async def _single_blank(_cc: str, _yr: int, _rc: str, _fs: str) -> dict[str, object]:
        return {"status": "000", "list": blank_rows}

    single_recs = asyncio.run(
        _fallback_qmj_single_accounts(
            missing_keys=[FilingEventKey("005930", TEST_YEAR, "11013")],
            corp_by_stock={"005930": "00126380"},
            as_of=date(2023, 12, 31),
            checkpoint_path=tmp_path / "single_blank_ckpt.json",
            fetch_single=_single_blank,
        )
    )
    assert len(single_recs) == 1
    assert single_recs[0].bsns_year == TEST_YEAR

    # 재개 체크포인트에 000990의 11013(과대 주식수)가 남아있어도 잠정 Top-N은 11011만 사용해야 한다.
    rebal_day = date(2022, 5, 16)
    ckpt_path = tmp_path / "share_resume_11011_only.json"
    ckpt_path.write_text(
        json.dumps(
            {
                "completed_keys": [
                    "005930|2021|11011",
                    "000660|2021|11011",
                    "000990|2021|11011",
                    "000990|2022|11013",
                ],
                "records": [
                    _make_share_record(
                        "005930", 2021, "11011", date(2022, 3, 30), 5_000_000.0
                    ).to_dict(),
                    _make_share_record(
                        "000660", 2021, "11011", date(2022, 3, 30), 2_000_000.0
                    ).to_dict(),
                    _make_share_record(
                        "000990", 2021, "11011", date(2022, 3, 30), 1_000_000.0
                    ).to_dict(),
                    _make_share_record(
                        "000990", 2022, "11013", date(2022, 5, 13), 999_000_000.0
                    ).to_dict(),
                ],
            }
        ),
        encoding="utf-8",
    )
    seed_events = [
        FilingEventKey("005930", 2021, "11011"),
        FilingEventKey("000660", 2021, "11011"),
        FilingEventKey("000990", 2021, "11011"),
        FilingEventKey("005930", 2022, "11012"),
        FilingEventKey("000660", 2022, "11012"),
        FilingEventKey("000990", 2022, "11012"),
    ]
    called: list[tuple[str, int, str]] = []

    async def _fetch_pass2(corp_code: str, year: int, reprt_code: str) -> dict[str, object]:
        called.append((corp_code, year, reprt_code))
        return {
            "status": "000",
            "list": [{"rcept_no": "20220816000001", "se": "보통주", "istc_totqy": "1,000"}],
        }

    asyncio.run(
        collect_share_counts_two_pass(
            seed_events=seed_events,
            corp_by_stock={"005930": "00126380", "000660": "00164779", "000990": "00999990"},
            unadjusted_closes={
                "005930": {rebal_day: 60_000.0},
                "000660": {rebal_day: 100_000.0},
                "000990": {rebal_day: 10_000.0},
            },
            rebalance_days=[rebal_day],
            as_of=date(2023, 12, 31),
            checkpoint_path=ckpt_path,
            fetch_totqy=_fetch_pass2,
            provisional_top_n=2,
        )
    )
    assert ("00999990", 2022, "11012") not in called
    assert set(called) == {("00126380", 2022, "11012"), ("00164779", 2022, "11012")}


def test_request_h005_opendart_json_429_aborts_immediately_without_retry() -> None:
    """OpenDART HTTP 429 응답 시 재시도·슬립 없이 즉시 ``DartRateLimitError``가 발생한다."""
    calls = 0
    sleep_delays: list[float] = []

    async def _sleep(delay: float) -> None:
        sleep_delays.append(delay)

    def _transport_429(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, json={"status": "429", "message": "rate limited"})

    async def _call() -> dict[str, Any]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_transport_429)) as client:
            return await _request_h005_opendart_json(
                client,
                "fnlttMultiAcnt.json",
                {"crtfc_key": "SECRET_KEY", "corp_code": "00126380"},
                max_retries=6,
                sleep_fn=_sleep,
            )

    with pytest.raises(DartRateLimitError):
        asyncio.run(_call())
    assert calls == 1
    assert sleep_delays == []


def test_request_h005_opendart_json_non_mapping_json_retries_without_type_error() -> None:
    """JSON 객체가 아닌(``null``·``[]``) 응답 시 ``TypeError`` 없이 재시도·예외 전환한다."""
    exhaust_calls = 0
    exhaust_delays: list[float] = []

    async def _exhaust_sleep(delay: float) -> None:
        exhaust_delays.append(delay)

    def _transport_non_mapping(_request: httpx.Request) -> httpx.Response:
        nonlocal exhaust_calls
        exhaust_calls += 1
        body = None if exhaust_calls == 1 else [1, 2, 3]
        return httpx.Response(200, json=body)

    async def _call_exhaust() -> dict[str, Any]:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_transport_non_mapping)
        ) as client:
            return await _request_h005_opendart_json(
                client,
                "fnlttSinglAcntAll.json",
                {"crtfc_key": "SECRET_KEY", "corp_code": "00126380"},
                max_retries=2,
                sleep_fn=_exhaust_sleep,
            )

    with pytest.raises(DartApiError) as exc_info:
        asyncio.run(_call_exhaust())
    assert exc_info.value.status == "HTTP"
    assert exhaust_calls == EXPECTED_TWO
    assert exhaust_delays == [2.0]

    # 일시적 JSON null 이후 정상 JSON 객체 응답 시 복구 확인
    recover_calls = 0
    recover_delays: list[float] = []

    async def _recover_sleep(delay: float) -> None:
        recover_delays.append(delay)

    def _transport_recover(_request: httpx.Request) -> httpx.Response:
        nonlocal recover_calls
        recover_calls += 1
        if recover_calls == 1:
            return httpx.Response(200, json=None)
        return httpx.Response(200, json={"status": "000", "list": []})

    async def _call_recover() -> dict[str, Any]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_transport_recover)) as client:
            return await _request_h005_opendart_json(
                client,
                "fnlttSinglAcntAll.json",
                {"crtfc_key": "SECRET_KEY", "corp_code": "00126380"},
                max_retries=3,
                sleep_fn=_recover_sleep,
            )

    assert asyncio.run(_call_recover()) == {"status": "000", "list": []}
    assert recover_calls == EXPECTED_TWO
    assert recover_delays == [2.0]


def test_dart_rate_limit_constants_and_shared_limiter_contract() -> None:
    """OpenDART 전역 속도 제한 상수 및 ``AsyncRateLimiter`` 계약을 검증한다."""
    assert _DART_CONCURRENCY == 1
    assert float(_DART_RATE_PER_SEC) == pytest.approx(2.0)
    assert float(_DART_JITTER_MAX_S) == pytest.approx(0.15)
    assert not hasattr(collect_h005_step0, "_DART_PACE_S")

    # 공유 AsyncRateLimiter 연속 호출 시 1/rate 간격(0.5s) + 지터 슬립 발생 검증
    now = 100.0
    slept: list[float] = []

    async def _fake_sleep(sec: float) -> None:
        nonlocal now
        slept.append(sec)
        now += sec

    limiter = AsyncRateLimiter(
        rate_per_sec=_DART_RATE_PER_SEC,
        jitter_max=_DART_JITTER_MAX_S,
        clock=lambda: now,
        sleeper=_fake_sleep,
    )

    async def _run_two() -> None:
        await limiter.wait()
        await limiter.wait()

    asyncio.run(_run_two())
    # 첫 호출 지터 1회, 두 번째 호출 토큰 간격(<= 0.5s) + 지터 1회 => 총 슬립 2~3회, 간격 >= 0.5s
    assert sum(slept) >= 1.0 / _DART_RATE_PER_SEC
