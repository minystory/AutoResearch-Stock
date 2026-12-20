"""H-021 OOS 확장 데이터 병합·IS 보존 단위 테스트 (합성 데이터)."""

# ruff: noqa: PLR2004

from __future__ import annotations

from datetime import date

from scripts.collect_h021_oos_step0 import merge_mcap_exports, merge_qmj_records


def _qmj(code: str, year: int, available: str, oi: float) -> dict[str, object]:
    return {
        "code": code,
        "bsns_year": year,
        "reprt_code": "11011",
        "fs_div": "CFS",
        "rcept_no": f"{year}0331{code}",
        "available_date": available,
        "assets": 200.0,
        "liabilities": 50.0,
        "equity": 150.0,
        "debt_ratio": 33.3,
        "revenue": None,
        "revenue_prev": None,
        "revenue_add": None,
        "revenue_prev_add": None,
        "operating_income": oi,
        "operating_income_prev": None,
        "operating_income_add": None,
        "operating_income_prev_add": None,
        "net_income": oi * 0.8,
        "net_income_prev": None,
        "net_income_add": None,
        "net_income_prev_add": None,
        "currency": "KRW",
    }


def _share(code: str, year: int, available: str, shares: float) -> dict[str, object]:
    return {
        "code": code,
        "bsns_year": year,
        "reprt_code": "11011",
        "rcept_no": f"{year}0331{code}",
        "available_date": available,
        "common_shares": shares,
        "distb_shares": shares,
        "treasury_shares": 0.0,
    }


def test_merge_qmj_preserves_is_and_adds_only_post_is_records() -> None:
    is_records = [_qmj("000001", 2022, "2023-03-31", 10.0)]
    raw_records = [
        _qmj("000001", 2022, "2023-03-31", 10.0),
        _qmj("000001", 2022, "2023-03-31", 99.0),  # 동일 키 중복(IS 우선)
        _qmj("000001", 2023, "2024-03-31", 12.0),
        _qmj("000002", 2024, "2025-03-31", 20.0),
    ]
    merged, audit = merge_qmj_records(
        is_records, raw_records, is_end=date(2023, 12, 31)
    )
    assert audit["is_records_preserved"] is True
    assert audit["is_record_count"] == 1
    assert audit["raw_extension_added"] == 2
    assert audit["merged_record_count"] == 3
    by_key = {(r["code"], r["bsns_year"], r["available_date"]): r for r in merged}
    assert by_key[("000001", 2022, "2023-03-31")]["operating_income"] == 10.0
    assert ("000001", 2023, "2024-03-31") in by_key
    assert audit["years_2024_plus_record_counts"] == {"2024": 1}


def test_merge_mcap_preserves_is_snapshots_and_adds_oos_only_prices() -> None:
    is_payload = {
        "seed_codes": ["000001"],
        "coverage": 0.99,
        "share_records": [
            _share("000001", 2022, "2023-03-31", 100.0),
            _share("000001", 2023, "2024-03-31", 100.0),
        ],
        "unadjusted_closes": {
            "000001": {"2023-05-16": 1000.0},
        },
    }
    raw_payload = {
        "seed_codes": ["000001", "000002"],
        "coverage": 0.98,
        "share_records": [
            _share("000001", 2022, "2023-03-31", 100.0),
            _share("000001", 2022, "2023-11-14", 999.0),  # 기존 코드 IS 기간 신규 레코드(제외)
            _share("000001", 2023, "2024-03-31", 100.0),
            _share("000002", 2021, "2022-03-31", 500.0),  # 신규 코드 IS 기간 레코드(허용)
            _share("000002", 2023, "2024-03-31", 500.0),
            _share("000002", 2024, "2025-03-31", 500.0),
        ],
        "unadjusted_closes": {
            "000001": {"2023-05-16": 9999.0, "2024-05-16": 1200.0},
            # 신규 코드의 IS 날짜 가격은 병합 시 제거돼 IS 유니버스를 보존해야 한다.
            "000002": {"2023-05-16": 5000.0, "2024-05-16": 6000.0},
        },
    }
    merged, audit = merge_mcap_exports(
        is_payload,
        raw_payload,
        snapshot_boundary=date(2023, 11, 16),
        end=date(2026, 12, 2),
    )
    assert audit["is_snapshot_universe_equal"] is True
    assert audit["is_snapshot_mcap_equal"] is True
    assert audit["is_snapshot_count"] == 1
    assert audit["oos_snapshot_count"] == 1
    assert audit["dropped_raw_is_window_old_code_records"] == 2
    merged_share_years = {
        (r["code"], r["bsns_year"], r["available_date"]) for r in merged["share_records"]
    }
    assert ("000001", 2022, "2023-11-14") not in merged_share_years
    assert ("000002", 2021, "2022-03-31") in merged_share_years
    assert merged["unadjusted_closes"]["000001"] == {
        "2023-05-16": 1000.0,
        "2024-05-16": 1200.0,
    }
    assert merged["unadjusted_closes"]["000002"] == {"2024-05-16": 6000.0}
    assert merged["seed_codes"] == ["000001", "000002"]
