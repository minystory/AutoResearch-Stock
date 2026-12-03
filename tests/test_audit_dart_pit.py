"""`scripts.audit_dart_pit` 순수 집계 함수 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

from datetime import UTC, datetime

from scripts.audit_dart_pit import (
    AuditResult,
    CoverageRow,
    _verdict,
    build_coverage,
    build_plan,
    render_markdown,
)


def test_build_coverage_rolls_up_fs_div_states() -> None:
    rows = build_coverage(
        years=[2020],
        universe_by_year={2020: {"000001", "000002", "000003", "000004"}},
        mapped_codes={"000001", "000002", "000003", "000004"},
        state_rows=[
            (2020, "000001", "success"),
            (2020, "000001", "no_data"),
            (2020, "000002", "no_data"),
            (2020, "000002", "no_data"),
            (2020, "000003", "no_corp_code"),
        ],
    )

    assert len(rows) == 1
    row = rows[0]
    assert (row.success, row.no_data, row.no_corp_code, row.error) == (1, 1, 1, 0)
    assert row.pending == 1
    assert row.universe == 4
    assert row.coverage_of_mapped == 0.25


def test_build_coverage_uses_mapped_codes_without_universe() -> None:
    rows = build_coverage(
        years=[2021],
        universe_by_year={},
        mapped_codes={"000001", "000002"},
        state_rows=[(2021, "000001", "success")],
    )

    assert rows[0].mapped == 2
    assert rows[0].pending == 1
    assert rows[0].unmapped == 0


def test_build_plan_matches_collector_completion_rules() -> None:
    plan = build_plan(
        codes=["000001", "000002", "000003", "000004"],
        years=[2020],
        collection_rows=[
            ("000001", 2020, "11011", "CFS", "success"),
            ("000002", 2020, "11011", "CFS", "no_data"),
            ("000002", 2020, "11011", "OFS", "no_data"),
            ("000003", 2020, "11011", "CFS", "no_corp_code"),
            ("000004", 2020, "11011", "CFS", "no_data"),
        ],
    )

    assert plan["tasks_total"] == 4
    assert plan["tasks_remaining"] == 1
    assert plan["remaining_by_year"] == {"2020": 1}


def test_coverage_ratio_uses_success_over_universe() -> None:
    row = CoverageRow(
        year=2020,
        universe=4,
        mapped=2,
        unmapped=2,
        success=1,
        no_data=1,
        no_corp_code=0,
        error=0,
        pending=0,
    )

    assert row.coverage_of_universe == 0.25
    assert row.coverage_of_mapped == 0.5


def test_render_markdown_contains_key_sections() -> None:
    coverage = (
        CoverageRow(
            year=2020,
            universe=10,
            mapped=9,
            unmapped=1,
            success=5,
            no_data=2,
            no_corp_code=1,
            error=0,
            pending=1,
        ),
    )
    plan = {
        "scope_codes": 10,
        "tasks_total": 10,
        "tasks_complete": 10,
        "tasks_remaining": 0,
        "remaining_by_year": {"2020": 0},
    }
    integrity = {
        "filing_oos_years": 0,
        "filing_date_mismatch": 0,
        "event_date_mismatch": 0,
        "filing_late_receipts": 0,
        "event_late_receipts": 0,
        "event_fiscal_2024": 0,
        "event_pre_rows": 0,
        "filing_pre_rows": 0,
    }
    result = AuditResult(
        generated_at=datetime(2026, 12, 1, tzinfo=UTC),
        years=(2020,),
        corpus={"total": 1, "mapped": 1},
        census={"success": 1},
        filings={
            "rows": 5,
            "stocks": 5,
            "stock_years": 5,
            "cfs": 4,
            "ofs": 1,
        },
        metrics={"rows": 5, "empty_rows": 0},
        coverage=coverage,
        plan=plan,
        corrections={
            "events_total": 10,
            "events_original": 5,
            "events_correction": 5,
            "event_correction_rate": 0.5,
            "gijae": 4,
            "cheombu_fix": 1,
            "cheombu_add": 0,
            "corp_year_report_groups": 4,
            "corp_year_report_gijae": 1,
            "corp_year_report_rate": 0.25,
            "corp_year_groups": 2,
            "corp_year_corrected": 1,
            "corp_year_chained": 1,
        },
        integrity=integrity,
        cross_source={"matched": 3, "date_mismatch": 0, "year_mismatch": 0, "report_mismatch": 0},
        quota={"by_date": {"2026-12-01": 10}, "total": 10, "max": 10},
        verdict={
            "ready": True,
            "collection_complete": True,
            "coverage_threshold_met": False,
            "oos_clean": True,
            "threshold": 0.95,
            "weakest_year": 2020,
            "weakest_coverage_of_mapped": 5 / 9,
            "remaining_pending": 0,
            "remaining_error": 0,
            "success_total": 5,
        },
    )

    markdown = render_markdown(result)

    assert "# DART PIT 수집 감사" in markdown
    assert "## 2. 연도별 커버리지" in markdown
    assert "## 3. 수집 계획" in markdown
    assert "## 5. 무결성" in markdown
    assert "READY" in markdown
    assert "NOT READY" not in markdown


def test_verdict_requires_zero_remaining_and_no_errors() -> None:
    coverage = (
        CoverageRow(
            year=2020,
            universe=10,
            mapped=9,
            unmapped=1,
            success=5,
            no_data=3,
            no_corp_code=1,
            error=0,
            pending=0,
        ),
    )
    plan = {"tasks_remaining": 0}
    integrity = {"filing_oos_years": 0}

    verdict = _verdict(coverage, plan, integrity)

    assert verdict["ready"] is True
    assert verdict["collection_complete"] is True
    assert verdict["coverage_threshold_met"] is False

    pending = _verdict(coverage, {"tasks_remaining": 2}, integrity)
    assert pending["ready"] is False
    assert pending["collection_complete"] is False
