"""H-004 Step 0 OpenDART 분기 재무 및 KIS 수급 백필 CLI(`scripts/collect_h004_step0.py`) 테스트."""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.collect_h004_step0 import (
    FilingEventKey,
    _enrich_annual_prev_from_backups,
    collect_quarterly_batches,
    compute_dart_quarterly_coverage,
    plan_h004_flow_backfill,
    save_dart_quarterly_export,
)
from src.collector.dart_quarterly_pit import QuarterlyPitRecord
from src.dart.collector import DartQuotaApiError

OVER_ONE_BATCH_CORPS = 105
EXPECTED_TWO_BATCHES = 2
TEST_YEAR = 2022
LOW_COVERAGE_THRESHOLD = 0.95
EXPECTED_HALF_COVERAGE = 0.50
EXPECTED_TWO_CODES = 2


def _sample_record(
    code: str,
    year: int,
    reprt_code: str,
    avail: date,
    *,
    equity: float = 1_000.0,
) -> QuarterlyPitRecord:
    """테스트용 분기 PIT 레코드를 생성한다."""
    return QuarterlyPitRecord(
        code=code,
        bsns_year=year,
        reprt_code=reprt_code,
        fs_div="CFS",
        rcept_no=avail.strftime("%Y%m%d") + "000001",
        available_date=avail,
        operating_income=100.0,
        operating_income_prev=80.0,
        operating_income_add=100.0,
        operating_income_prev_add=80.0,
        equity=equity,
        liabilities=500.0,
        debt_ratio=50.0,
    )


def test_collect_quarterly_batches_splits_100_and_enforces_as_of_cutoff() -> None:
    """100개사 청크 분할, ``as_of`` 인과 절단, 013 스킵, 020 쿼터 중단을 검증한다."""
    corp_codes = [f"{idx:08d}" for idx in range(1, OVER_ONE_BATCH_CORPS + 1)]
    seen_chunks: list[int] = []

    async def _fake_fetch(
        chunk: list[str], year: int, reprt_code: str
    ) -> dict[str, object]:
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
                    "sj_div": "IS",
                    "account_nm": "영업이익",
                    "thstrm_amount": "1000",
                },
                {
                    "rcept_no": "20240516000002",
                    "bsns_year": str(year),
                    "reprt_code": reprt_code,
                    "stock_code": "000660",
                    "fs_div": "CFS",
                    "sj_div": "IS",
                    "account_nm": "영업이익",
                    "thstrm_amount": "2000",
                },
            ],
        }

    recs = asyncio.run(
        collect_quarterly_batches(
            corp_codes=corp_codes,
            years=[TEST_YEAR],
            reprt_codes=["11013", "11014"],
            as_of=date(2023, 12, 31),
            fetch_batch=_fake_fetch,
        )
    )
    # 105개사 * 2종 보고서 -> (100, 5) * 2 = [100, 5, 100, 5]
    assert seen_chunks[:EXPECTED_TWO_BATCHES] == [100, 5]
    assert len(seen_chunks) == EXPECTED_TWO_BATCHES * 2
    assert all(rec.available_date <= date(2023, 12, 31) for rec in recs)
    assert {rec.code for rec in recs} == {"005930"}

    async def _quota_fetch(
        _chunk: list[str], _year: int, _reprt_code: str
    ) -> dict[str, object]:
        return {"status": "020", "message": "요청 제한 초과"}

    with pytest.raises(DartQuotaApiError):
        asyncio.run(
            collect_quarterly_batches(
                corp_codes=["00126380"],
                years=[TEST_YEAR],
                reprt_codes=["11013"],
                as_of=date(2023, 12, 31),
                fetch_batch=_quota_fetch,
            )
        )


def test_compute_dart_quarterly_coverage_measures_against_filing_events(
    tmp_path: Path,
) -> None:
    """PIT 상위군 공시 대비 커버리지 계산 및 95% 미만 시 매니페스트 전 중단을 검증한다."""
    events = [
        FilingEventKey("005930", TEST_YEAR, "11013"),
        FilingEventKey("005930", TEST_YEAR, "11012"),
        FilingEventKey("000660", TEST_YEAR, "11013"),
        FilingEventKey("000660", TEST_YEAR, "11012"),
        FilingEventKey("000990", TEST_YEAR, "11013"),  # Top 목록 외 종목은 모수에서 제외
    ]
    records = [
        _sample_record("005930", TEST_YEAR, "11013", date(2022, 5, 16)),
        _sample_record("000660", TEST_YEAR, "11013", date(2022, 5, 16)),
        # 2024년 이후 접수된 정정본은 as_of=2023-12-31 커버리지에 불포함
        _sample_record("005930", TEST_YEAR, "11012", date(2024, 2, 1)),
    ]
    coverage = compute_dart_quarterly_coverage(
        records,
        events,
        pit_top_codes={"005930", "000660"},
        as_of=date(2023, 12, 31),
    )
    assert coverage == pytest.approx(EXPECTED_HALF_COVERAGE)

    out_json = tmp_path / "dart_q.json"
    with pytest.raises(SystemExit, match="coverage"):
        save_dart_quarterly_export(
            records,
            out_path=out_json,
            as_of=date(2023, 12, 31),
            coverage=coverage,
            min_coverage=LOW_COVERAGE_THRESHOLD,
        )
    assert not out_json.with_suffix(".manifest.json").exists()


def test_plan_h004_flow_backfill_targets_causal_pit_equity_top_n_only(
    tmp_path: Path,
) -> None:
    """Step 0-B가 인과적 PIT 자본총계 상위 N 리밸런싱 일자 대상만 수급 누락 구간을 산출한다."""
    idx = pd.bdate_range("2022-03-01", "2022-06-30")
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
    records = [
        _sample_record("005930", TEST_YEAR, "11013", date(2022, 5, 13), equity=5_000.0),
        _sample_record("000660", TEST_YEAR, "11013", date(2022, 5, 13), equity=3_000.0),
        _sample_record("000100", TEST_YEAR, "11013", date(2022, 5, 13), equity=1_000.0),
        # 000100의 미래 공시는 05-16 시점 Top-2 편입에 영향을 주면 안 된다.
        _sample_record("000100", TEST_YEAR, "11012", date(2022, 6, 1), equity=99_000.0),
    ]
    flow_dir = tmp_path / "flows"
    flow_dir.mkdir()
    pd.DataFrame(
        {
            "foreign_net": np.full(len(idx), 10.0),
            "inst_net": np.full(len(idx), 10.0),
            "net_sum": np.full(len(idx), 20.0),
        },
        index=idx,
    ).to_pickle(flow_dir / "005930_20220301_20220630.pkl")

    plan = plan_h004_flow_backfill(
        prices=prices,
        records=records,
        rebalance_days=[rebal_day],
        flow_cache_dir=flow_dir,
        pit_equity_top_n=2,
    )
    assert plan.unique_pit_codes == EXPECTED_TWO_CODES
    assert set(plan.missing_spans) == {"000660"}
    assert "000100" not in plan.missing_spans


def test_enrich_annual_prev_from_backups_enforces_causal_available_date() -> None:
    """직전 연도 ``11011`` 공시일이 이후라면 ``operating_income_prev``에 복사하지 않아야 한다."""
    future_prev = QuarterlyPitRecord(
        code="005930",
        bsns_year=2018,
        reprt_code="11011",
        fs_div="CFS",
        rcept_no="20210210000001",
        available_date=date(2021, 2, 10),
        operating_income=999.0,
        operating_income_prev=None,
        operating_income_add=None,
        operating_income_prev_add=None,
        equity=5_000.0,
        liabilities=1_000.0,
        debt_ratio=20.0,
    )
    target = QuarterlyPitRecord(
        code="005930",
        bsns_year=2019,
        reprt_code="11011",
        fs_div="CFS",
        rcept_no="20200330000001",
        available_date=date(2020, 3, 30),
        operating_income=500.0,
        operating_income_prev=None,
        operating_income_add=None,
        operating_income_prev_add=None,
        equity=5_200.0,
        liabilities=1_000.0,
        debt_ratio=19.23,
    )
    enriched = _enrich_annual_prev_from_backups([future_prev, target])
    by_year = {rec.bsns_year: rec for rec in enriched}
    assert by_year[2019].operating_income_prev is None
