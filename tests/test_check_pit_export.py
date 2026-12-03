"""`scripts.check_pit_export` 검증 함수 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

import pytest

from scripts.check_pit_export import validate_export


def _record(
    code: str = "000001",
    available: str = "2021-03-31",
    year: int = 2020,
    *,
    debt: float | None = 100.0,
    income: float | None = 1000.0,
) -> dict[str, object]:
    return {
        "code": code,
        "available_date": available,
        "bsns_year": year,
        "operating_income": income,
        "debt_ratio": debt,
        "rcept_no": "20210331000001",
        "reprt_code": "11011",
        "fs_div": "CFS",
        "is_correction": False,
    }


def test_validate_export_counts_duplicates_and_nulls() -> None:
    raw = [
        _record(),
        _record(debt=None, income=None),
        _record(code="000002"),
    ]

    summary = validate_export(raw)

    assert summary["record_count"] == 3
    assert summary["code_count"] == 2
    assert summary["duplicate_keys"] == 1
    assert summary["null_debt_ratio"] == 1
    assert summary["null_operating_income"] == 1
    assert summary["ok"] is False


def test_validate_export_flags_pre_fiscal_year_end_dates() -> None:
    summary = validate_export([_record(available="2020-09-30", year=2020)])

    assert summary["available_before_dec31"] == 1
    assert summary["available_date_min"] == "2020-09-30"


def test_validate_export_rejects_empty_or_bad_shapes() -> None:
    with pytest.raises(ValueError, match="empty"):
        validate_export([])
    with pytest.raises(ValueError, match="JSON list"):
        validate_export({"code": "000001"})
    with pytest.raises(ValueError, match="missing code"):
        validate_export([_record(code="")])
