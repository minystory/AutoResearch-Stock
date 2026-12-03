"""`dart` PIT 수집 현황 감사(읽기 전용).

OpenDART API를 호출하지 않고 DB만 조회해 다음을 집계한다.

- 연도별 financial 수집 커버리지(OHLCV 유니버스 대비)
- Census 정정 비율(`filing_event`)
- PIT 날짜 무결성(`rcept_dt` vs `rcept_no[:8]`)과 OOS 유입 여부
- 일별 API 호출 쿼터 사용량

PostgreSQL 전용이며, `ohlcv` DB는 읽기만 한다. 종료 코드는 정상 `0`,
설정·DB 오류 `4`다.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from scripts.collect_dart_pit import load_codes_input
from src.dart.collector import task_is_complete
from src.dart.store import normalize_async_db_url

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

logger = logging.getLogger("autoresearchstock.dart.audit")

FINANCIAL_YEARS = tuple(range(2015, 2024))
OOS_START = date(2024, 1, 1)
ANNUAL_REPORT_CODE = "11011"
FS_DIVISIONS = ("CFS", "OFS")
READY_COVERAGE = 0.95
EXIT_OK = 0
EXIT_CONFIG_ERROR = 4


@dataclass(frozen=True, slots=True)
class CoverageRow:
    """사업연도별 financial 커버리지 한 행."""

    year: int
    universe: int
    mapped: int
    unmapped: int
    success: int
    no_data: int
    no_corp_code: int
    error: int
    pending: int

    @property
    def coverage_of_universe(self) -> float:
        """OHLCV 유니버스 대비 성공 비율."""
        return 0.0 if self.universe == 0 else self.success / self.universe

    @property
    def coverage_of_mapped(self) -> float:
        """`corp_code`가 매핑된 유니버스 대비 성공 비율."""
        return 0.0 if self.mapped == 0 else self.success / self.mapped

    def as_dict(self) -> dict[str, Any]:
        """JSON 직렬화용 dict."""
        payload = asdict(self)
        payload["coverage_of_universe"] = round(self.coverage_of_universe, 4)
        payload["coverage_of_mapped"] = round(self.coverage_of_mapped, 4)
        return payload


@dataclass(frozen=True, slots=True)
class AuditResult:
    """감사 전체 결과."""

    generated_at: datetime
    years: tuple[int, ...]
    corpus: dict[str, Any]
    census: dict[str, int]
    filings: dict[str, Any]
    metrics: dict[str, int]
    coverage: tuple[CoverageRow, ...]
    plan: dict[str, Any]
    corrections: dict[str, Any]
    integrity: dict[str, Any]
    cross_source: dict[str, Any]
    quota: dict[str, Any]
    verdict: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        """JSON 직렬화용 dict."""
        return {
            "generated_at": self.generated_at.isoformat(),
            "years": list(self.years),
            "corpus": self.corpus,
            "census": self.census,
            "filings": self.filings,
            "metrics": self.metrics,
            "coverage": [row.as_dict() for row in self.coverage],
            "plan": self.plan,
            "corrections": self.corrections,
            "integrity": self.integrity,
            "cross_source": self.cross_source,
            "quota": self.quota,
            "verdict": self.verdict,
        }


def _build_parser() -> argparse.ArgumentParser:
    """CLI 파서를 만든다."""
    parser = argparse.ArgumentParser(description="DART PIT 수집 커버리지 감사(읽기 전용)")
    parser.add_argument("--db-url", help="DART DB URL(기본: DART_DB_URL, DB_URL)")
    parser.add_argument(
        "--universe-db-url",
        help="유니버스 조회용 OHLCV DB URL(기본: DART DB URL에서 DB명만 ohlcv로 교체)",
    )
    parser.add_argument(
        "--no-universe",
        action="store_true",
        help="OHLCV 유니버스 조회를 건너뛴다(수집 상태 기준만 집계)",
    )
    parser.add_argument(
        "--codes-from-cache",
        type=Path,
        default=Path("data/shared_cache/krx_stocks_v3"),
        help="수집 계획 산정용 pkl 캐시 디렉터리",
    )
    parser.add_argument("--out", type=Path, help="Markdown 리포트 경로")
    parser.add_argument("--json-out", type=Path, help="JSON 리포트 경로")
    return parser


def _resolve_db_url(db_url: str | None) -> str:
    """인자 → `DART_DB_URL` → `DB_URL` 순서로 DB URL을 결정한다."""
    resolved = db_url or os.environ.get("DART_DB_URL") or os.environ.get("DB_URL")
    if not resolved:
        raise ValueError("db_url, DART_DB_URL or DB_URL is required")
    return resolved


def _resolve_universe_db_url(db_url: str, override: str | None) -> str | None:
    """유니버스 DB URL을 결정한다. DB명만 바꾼 기본값을 쓴다."""
    if override:
        return override
    normalized = normalize_async_db_url(db_url)
    base, separator, query = normalized.partition("?")
    prefix, slash, _ = base.rpartition("/")
    if not slash:
        return None
    return f"{prefix}/ohlcv{separator}{query}"


def _make_engine(db_url: str) -> AsyncEngine:
    """정규화된 URL로 비동기 엔진을 만든다."""
    return create_async_engine(normalize_async_db_url(db_url), pool_pre_ping=True)


def _rollup_status(statuses: Sequence[str]) -> str:
    """한 (종목, 연도)의 fs_div별 상태를 대표 상태 하나로 접는다.

    수집기와 같이 `no_data`는 CFS/OFS 양쪽이 모두 없을 때만 완료로 본다.
    """
    found = list(statuses)
    if "success" in found:
        return "success"
    if "error" in found:
        return "error"
    if "no_corp_code" in found:
        return "no_corp_code"
    if found.count("no_data") >= len(FS_DIVISIONS):
        return "no_data"
    return "pending"


def build_coverage(
    *,
    years: Sequence[int],
    universe_by_year: dict[int, set[str]],
    mapped_codes: set[str],
    state_rows: Sequence[tuple[int, str, str]],
) -> tuple[CoverageRow, ...]:
    """연도별 커버리지 행을 계산한다.

    Args:
        years: 대상 사업연도.
        universe_by_year: 연도별 OHLCV 유니버스 종목코드. 비어 있으면 매핑 종목 전체를 쓴다.
        mapped_codes: `dart.corp_code`에 매핑된 종목코드.
        state_rows: `(bsns_year, stock_code, status)` 목록.
    """
    statuses: dict[int, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for year, stock_code, status in state_rows:
        statuses[int(year)][str(stock_code)].append(str(status))

    rows: list[CoverageRow] = []
    for year in years:
        universe = universe_by_year.get(year)
        if universe is None:
            universe = set(mapped_codes)
        mapped_universe = {code for code in universe if code in mapped_codes}
        year_status = statuses.get(year, {})
        counts = {"success": 0, "no_data": 0, "no_corp_code": 0, "error": 0}
        for code in mapped_universe:
            representative = _rollup_status(year_status.get(code, []))
            if representative in counts:
                counts[representative] += 1
        classified = sum(counts.values())
        rows.append(
            CoverageRow(
                year=year,
                universe=len(universe),
                mapped=len(mapped_universe),
                unmapped=len(universe) - len(mapped_universe),
                success=counts["success"],
                no_data=counts["no_data"],
                no_corp_code=counts["no_corp_code"],
                error=counts["error"],
                pending=len(mapped_universe) - classified,
            )
        )
    return tuple(rows)


def build_plan(
    *,
    codes: Sequence[str],
    years: Sequence[int],
    collection_rows: Sequence[tuple[str, int, str, str, str]],
) -> dict[str, Any]:
    """수집기와 같은 완료 규칙으로 남은 과제 수를 계산한다.

    Args:
        codes: 수집 대상 종목코드(캐시 기준).
        years: 대상 사업연도.
        collection_rows: `(stock_code, bsns_year, reprt_code, fs_div, status)`.
    """
    states: dict[tuple[str, int, str], dict[str, str]] = defaultdict(dict)
    for stock_code, year, reprt_code, fs_div, status in collection_rows:
        key = (str(stock_code), int(year), str(reprt_code))
        states[key][str(fs_div)] = str(status)

    remaining_by_year: dict[int, int] = {}
    total_tasks = 0
    remaining = 0
    for year in years:
        year_remaining = 0
        for code in codes:
            total_tasks += 1
            state_by_fs = states.get((code, int(year), ANNUAL_REPORT_CODE), {})
            if task_is_complete(state_by_fs, refresh=False, refresh_no_data=False):
                continue
            year_remaining += 1
        remaining_by_year[int(year)] = year_remaining
        remaining += year_remaining
    return {
        "scope_codes": len(codes),
        "tasks_total": total_tasks,
        "tasks_remaining": remaining,
        "tasks_complete": total_tasks - remaining,
        "remaining_by_year": {str(year): count for year, count in remaining_by_year.items()},
    }


async def _fetch_universe(engine: AsyncEngine, years: Sequence[int]) -> dict[int, set[str]]:
    """OHLCV DB에서 연도별 상장 주식 종목코드를 읽는다(ETF 제외)."""
    start = date(min(years), 1, 1)
    end = date(max(years) + 1, 1, 1)
    statement = sa.text(
        """
        SELECT date_part('year', o.ts)::int AS yr, o.symbol AS symbol
        FROM ohlcv o
        JOIN symbols s ON s.symbol = o.symbol
        WHERE s.instrument_type <> 'etf'
          AND o.timeframe = '1d'
          AND o.ts >= :start
          AND o.ts < :end
        GROUP BY 1, 2
        """
    )
    async with engine.connect() as connection:
        rows = (await connection.execute(statement, {"start": start, "end": end})).all()
    universe: dict[int, set[str]] = defaultdict(set)
    for year, symbol in rows:
        universe[int(year)].add(str(symbol).rsplit(":", 1)[-1].split("@", 1)[0])
    return dict(universe)


async def _fetch_counts(engine: AsyncEngine) -> dict[str, list[dict[str, Any]]]:
    """본문 집계 SQL을 실행한다."""
    statements = {
        "corpus": """
            SELECT count(*) AS total, count(stock_code) AS mapped
            FROM dart.corp_code
        """,
        "filings": """
            SELECT count(*) AS rows,
                   count(DISTINCT stock_code) AS stocks,
                   count(DISTINCT (stock_code, bsns_year)) AS stock_years,
                   count(*) FILTER (WHERE fs_div = 'CFS') AS cfs,
                   count(*) FILTER (WHERE fs_div = 'OFS') AS ofs,
                   min(bsns_year) AS min_year,
                   max(bsns_year) AS max_year
            FROM dart.filing
        """,
        "metrics": """
            SELECT count(*) AS rows,
                   count(*) FILTER (
                       WHERE operating_income IS NULL AND liabilities IS NULL AND equity IS NULL
                   ) AS empty_rows
            FROM dart.pit_metric
        """,
        "census": "SELECT status, count(*) AS rows FROM dart.census_state GROUP BY 1",
        "events": """
            SELECT count(*) AS total,
                   count(*) FILTER (WHERE is_correction) AS corrections,
                   count(*) FILTER (
                       WHERE is_correction AND supersedes_rcept_no IS NOT NULL
                   ) AS chained,
                   count(*) FILTER (WHERE report_nm LIKE '%기재정정%') AS gijae,
                   count(*) FILTER (WHERE report_nm LIKE '%첨부정정%') AS cheombu_fix,
                   count(*) FILTER (WHERE report_nm LIKE '%첨부추가%') AS cheombu_add,
                   count(*) FILTER (
                       WHERE report_nm IS NULL
                          OR (report_nm NOT LIKE '%정정%' AND report_nm NOT LIKE '%추가%')
                   ) AS original
            FROM dart.filing_event
        """,
        "corp_years": """
            SELECT count(*) AS groups,
                   count(*) FILTER (WHERE has_correction) AS corrected,
                   count(*) FILTER (WHERE has_chained) AS chained
            FROM (
                SELECT corp_code,
                       bsns_year,
                       bool_or(is_correction) AS has_correction,
                       bool_or(is_correction AND supersedes_rcept_no IS NOT NULL) AS has_chained
                FROM dart.filing_event
                WHERE bsns_year IS NOT NULL
                GROUP BY 1, 2
            ) grouped
        """,
        "corp_year_reports": """
            SELECT count(*) AS groups,
                   count(*) FILTER (WHERE has_gijae) AS gijae_groups,
                   count(*) FILTER (WHERE has_correction) AS corrected
            FROM (
                SELECT corp_code,
                       bsns_year,
                       reprt_code,
                       bool_or(report_nm LIKE '[기재정정]%') AS has_gijae,
                       bool_or(is_correction) AS has_correction
                FROM dart.filing_event
                WHERE bsns_year IS NOT NULL AND reprt_code IS NOT NULL
                GROUP BY 1, 2, 3
            ) grouped
        """,
        "cross_source": """
            WITH filings AS (
                SELECT DISTINCT rcept_no, rcept_dt, bsns_year, reprt_code
                FROM dart.filing
            )
            SELECT count(*) AS matched,
                   count(*) FILTER (WHERE filings.rcept_dt <> events.rcept_dt)
                       AS date_mismatch,
                   count(*) FILTER (
                       WHERE events.bsns_year IS NOT NULL
                         AND filings.bsns_year <> events.bsns_year
                   ) AS year_mismatch,
                   count(*) FILTER (
                       WHERE events.reprt_code IS NOT NULL
                         AND filings.reprt_code <> events.reprt_code
                   ) AS report_mismatch
            FROM filings
            JOIN dart.filing_event events ON events.rcept_no = filings.rcept_no
        """,
        "integrity": """
            SELECT
                (SELECT count(*) FROM dart.filing
                 WHERE rcept_dt <> to_date(left(rcept_no, 8), 'YYYYMMDD')) AS filing_date_mismatch,
                (SELECT count(*) FROM dart.filing_event
                 WHERE rcept_dt <> to_date(left(rcept_no, 8), 'YYYYMMDD')) AS event_date_mismatch,
                (SELECT count(*) FROM dart.filing WHERE rcept_dt >= :oos) AS filing_late_receipts,
                (SELECT count(*) FROM dart.filing WHERE bsns_year > :max_year) AS filing_oos_years,
                (SELECT count(*) FROM dart.filing WHERE bsns_year < :min_year) AS filing_pre_rows,
                (SELECT count(*) FROM dart.filing_event
                 WHERE rcept_dt >= :oos) AS event_late_receipts,
                (SELECT count(*) FROM dart.filing_event
                 WHERE bsns_year = 2024) AS event_fiscal_2024,
                (SELECT count(*) FROM dart.filing_event
                 WHERE bsns_year < :min_year) AS event_pre_rows
        """,
    }
    results: dict[str, list[dict[str, Any]]] = {}
    async with engine.connect() as connection:
        for name, sql in statements.items():
            parameters: dict[str, Any] = {}
            if name == "integrity":
                parameters = {
                    "oos": OOS_START,
                    "min_year": min(FINANCIAL_YEARS),
                    "max_year": max(FINANCIAL_YEARS),
                }
            rows = (await connection.execute(sa.text(sql), parameters)).mappings().all()
            results[name] = [dict(row) for row in rows]
    return results


def _coerce(name: str, payload: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """SQL 결과 숫자를 int로 정규화한다."""
    if name == "census":
        return {str(row["status"]): int(row["rows"]) for row in payload["census"]}
    rows = payload[name]
    first = rows[0] if rows else {}
    return {key: (None if value is None else int(value)) for key, value in first.items()}


def _corrections(
    events: dict[str, Any],
    corp_years: dict[str, Any],
    corp_year_reports: dict[str, Any],
) -> dict[str, Any]:
    """정정 이벤트·기업-연도-보고서 정정률을 계산한다."""
    total = int(events.get("total") or 0)
    original = int(events.get("original") or 0)
    correction_events = total - original
    groups = int(corp_year_reports.get("groups") or 0)
    gijae_groups = int(corp_year_reports.get("gijae_groups") or 0)
    return {
        "events_total": total,
        "events_original": original,
        "events_correction": correction_events,
        "event_correction_rate": round(correction_events / total, 4) if total else 0.0,
        "gijae": int(events.get("gijae") or 0),
        "cheombu_fix": int(events.get("cheombu_fix") or 0),
        "cheombu_add": int(events.get("cheombu_add") or 0),
        "corp_year_report_groups": groups,
        "corp_year_report_gijae": gijae_groups,
        "corp_year_report_rate": round(gijae_groups / groups, 4) if groups else 0.0,
        "corp_year_groups": int(corp_years.get("groups") or 0),
        "corp_year_corrected": int(corp_years.get("corrected") or 0),
        "corp_year_chained": int(corp_years.get("chained") or 0),
    }


def _verdict(
    coverage: Sequence[CoverageRow], plan: dict[str, Any], integrity: dict[str, Any]
) -> dict[str, Any]:
    """수집 완료 여부와 참고용 커버리지를 판정한다.

    수집 완료 기준은 남은 과제 0·오류 0·OOS 사업연도 0이다. OpenDART가
    `no_data`로 응답한 종목-연도는 미수집이 아니므로 완료 조건에서 제외한다.
    """
    weakest = min(coverage, key=lambda row: row.coverage_of_mapped, default=None)
    remaining = int(plan.get("tasks_remaining") or 0)
    errors = sum(row.error for row in coverage)
    collection_complete = remaining == 0 and errors == 0
    oos_clean = not (integrity.get("filing_oos_years") or 0)
    coverage_threshold_met = bool(coverage) and all(
        row.coverage_of_mapped >= READY_COVERAGE for row in coverage
    )
    return {
        "ready": collection_complete and oos_clean,
        "collection_complete": collection_complete,
        "coverage_threshold_met": coverage_threshold_met,
        "oos_clean": oos_clean,
        "threshold": READY_COVERAGE,
        "weakest_year": None if weakest is None else weakest.year,
        "weakest_coverage_of_mapped": (
            0.0 if weakest is None else round(weakest.coverage_of_mapped, 4)
        ),
        "remaining_pending": remaining,
        "remaining_error": errors,
        "success_total": sum(row.success for row in coverage),
    }


def _fmt_pct(value: float) -> str:
    """비율을 퍼센트 문자열로 만든다."""
    return f"{value * 100:.1f}%"


def render_markdown(result: AuditResult) -> str:
    """감사 결과를 Markdown 보고서로 만든다."""
    corpus = result.corpus
    filings = result.filings
    corrections = result.corrections
    integrity = result.integrity
    cross_source = result.cross_source
    plan = result.plan
    verdict = result.verdict
    lines = [
        "# DART PIT 수집 감사",
        "",
        f"- 생성 시각: `{result.generated_at.isoformat()}`",
        f"- 대상 사업연도: `{min(result.years)}~{max(result.years)}` "
        f"(보고서 코드 `{ANNUAL_REPORT_CODE}`)",
        f"- 준비 상태: **{'READY' if verdict['ready'] else 'NOT READY'}** "
        f"(남은 과제 {plan['tasks_remaining']:,}, 오류 {verdict['remaining_error']:,}, "
        f"OOS 사업연도 {'0' if verdict['oos_clean'] else 'CHECK'})",
        f"- 수집 계획: **{plan['tasks_complete']:,} / {plan['tasks_total']:,} 완료**, "
        f"남은 과제 **{plan['tasks_remaining']:,}**",
        f"- 매핑 커버리지(참고): 최약 **{verdict['weakest_year']}** "
        f"{_fmt_pct(verdict['weakest_coverage_of_mapped'])} — 나머지는 OpenDART `no_data`",
        "",
        "## 1. 코퍼스",
        "",
        "| 항목 | 값 |",
        "|---|---:|",
        f"| `corp_code` 전체 | {corpus.get('total') or 0:,} |",
        f"| 종목코드 매핑 | {corpus.get('mapped') or 0:,} |",
        f"| `filing` 행 | {filings.get('rows') or 0:,} |",
        f"| `filing` 종목 수 | {filings.get('stocks') or 0:,} |",
        f"| `filing` 종목-연도 수 | {filings.get('stock_years') or 0:,} |",
        f"| CFS / OFS | {filings.get('cfs') or 0:,} / {filings.get('ofs') or 0:,} |",
        f"| `pit_metric` 행 | {result.metrics.get('rows') or 0:,} |",
        f"| 지표 전부 NULL | {result.metrics.get('empty_rows') or 0:,} |",
        "",
        "## 2. 연도별 커버리지",
        "",
        "| 사업연도 | 유니버스 | 매핑 | 미매핑 | 성공 | no_data | 미시도 | 오류 "
        "| 매핑 커버리지 | 유니버스 커버리지 |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in result.coverage:
        lines.append(
            f"| {row.year} | {row.universe:,} | {row.mapped:,} | {row.unmapped:,} "
            f"| {row.success:,} | {row.no_data:,} | {row.pending:,} | {row.error:,} "
            f"| {_fmt_pct(row.coverage_of_mapped)} | {_fmt_pct(row.coverage_of_universe)} |"
        )
    lines += [
        "",
        "- `미시도`는 해당 연도에 `collection_state` 행이 없는 매핑 종목 수다.",
        "- 남은 과제는 수집기와 같은 완료 규칙(`success`/`no_corp_code`/양쪽 `no_data`)을 쓴다.",
        f"- 남은 오류: **{verdict['remaining_error']:,}**",
        f"- 성공 누계(유니버스 기준): **{verdict['success_total']:,}**",
        f"- 최약 연도: **{verdict['weakest_year']}** "
        f"({_fmt_pct(verdict['weakest_coverage_of_mapped'])})",
        "",
        "## 3. 수집 계획",
        "",
        f"- 캐시 종목 수: **{plan['scope_codes']:,}**",
        f"- 과제 수(종목 x 연도): **{plan['tasks_total']:,}**",
        f"- 완료: **{plan['tasks_complete']:,}** / 남음: **{plan['tasks_remaining']:,}**",
        "",
        "| 사업연도 | 남은 과제 |",
        "|---:|---:|",
    ]
    for year, remaining in plan["remaining_by_year"].items():
        lines.append(f"| {year} | {remaining:,} |")
    lines += [
        "",
        "## 4. 정정(Census)",
        "",
        "| 항목 | 값 |",
        "|---|---:|",
        f"| 공시 이벤트 전체 | {corrections['events_total']:,} |",
        f"| 원공시 | {corrections['events_original']:,} |",
        f"| 정정/추가 이벤트 | {corrections['events_correction']:,} "
        f"({_fmt_pct(corrections['event_correction_rate'])}) |",
        f"| `[기재정정]` | {corrections['gijae']:,} |",
        f"| `[첨부정정]` | {corrections['cheombu_fix']:,} |",
        f"| `[첨부추가]` | {corrections['cheombu_add']:,} |",
        f"| 기업-연도-보고서 그룹 | {corrections['corp_year_report_groups']:,} |",
        f"| `[기재정정]` 발생 그룹 | {corrections['corp_year_report_gijae']:,} "
        f"({_fmt_pct(corrections['corp_year_report_rate'])}) |",
        f"| 기업-연도 그룹(전체 정정) | {corrections['corp_year_groups']:,} / "
        f"{corrections['corp_year_corrected']:,} |",
        f"| 체인 연결(`supersedes_rcept_no`) | {corrections['corp_year_chained']:,} |",
        "",
        "## 5. 무결성",
        "",
        "| 점검 | 값 | 판정 |",
        "|---|---:|---|",
        f"| `rcept_dt` ≠ `rcept_no[:8]` (`filing`) | "
        f"{integrity.get('filing_date_mismatch') or 0:,} | "
        f"{'OK' if not integrity.get('filing_date_mismatch') else 'CHECK'} |",
        f"| `rcept_dt` ≠ `rcept_no[:8]` (`filing_event`) | "
        f"{integrity.get('event_date_mismatch') or 0:,} | "
        f"{'OK' if not integrity.get('event_date_mismatch') else 'CHECK'} |",
        f"| `filing`↔`filing_event` 접수일 불일치 "
        f"(교차 {cross_source.get('matched') or 0:,}건) | "
        f"{cross_source.get('date_mismatch') or 0:,} | "
        f"{'OK' if not cross_source.get('date_mismatch') else 'CHECK'} |",
        f"| `filing`↔`filing_event` 사업연도 불일치 | "
        f"{cross_source.get('year_mismatch') or 0:,} | "
        f"{'OK' if not cross_source.get('year_mismatch') else 'CHECK'} |",
        f"| `filing`↔`filing_event` 보고서코드 불일치 | "
        f"{cross_source.get('report_mismatch') or 0:,} | "
        f"{'OK' if not cross_source.get('report_mismatch') else 'CHECK'} |",
        f"| OOS 사업연도(> {max(result.years)}) `filing` | "
        f"{integrity.get('filing_oos_years') or 0:,} | "
        f"{'OK' if not integrity.get('filing_oos_years') else 'FAIL'} |",
        f"| 범위 이전 사업연도(< {min(result.years)}) `filing` | "
        f"{integrity.get('filing_pre_rows') or 0:,} | "
        f"{'OK' if not integrity.get('filing_pre_rows') else 'CHECK'} |",
        f"| 2024+ 접수 `filing`(FY2023 정정 포함) | "
        f"{integrity.get('filing_late_receipts') or 0:,} | INFO |",
        f"| 2024+ 접수 `filing_event` | {integrity.get('event_late_receipts') or 0:,} | INFO |",
        f"| FY2024 `filing_event`(Census 범위) | "
        f"{integrity.get('event_fiscal_2024') or 0:,} | "
        f"{'CHECK' if integrity.get('event_fiscal_2024') else 'OK'} |",
        f"| 2015년 이전 사업연도 `filing_event` | "
        f"{integrity.get('event_pre_rows') or 0:,} | INFO |",
        "",
        "> `filing_event`의 2024+ 접수·FY2024 이벤트는 수집기가 "
        "`end_de = end_year + 1`로 조회해 생긴다. PIT 피처는 `filing`/`pit_metric`"
        "(FY2015~2023)만 사용하므로 유출은 없지만, as-filed Phase 1.5에서 "
        "`bsns_year BETWEEN 2015 AND 2023` 필터가 필요하다.",
        "",
        "## 6. 쿼터",
        "",
        "| 호출일 | 요청 수 |",
        "|---|---:|",
    ]
    for call_date, count in result.quota.get("by_date", {}).items():
        lines.append(f"| {call_date} | {count:,} |")
    lines += [
        "",
        f"- 누적 호출: **{result.quota.get('total', 0):,}**",
        f"- 일 최대 호출: **{result.quota.get('max', 0):,}**",
        "",
        "## 7. 다음 단계",
        "",
        "- Census `end_de`가 2024-12-31이라 2025~2026년 정정 이벤트가 빠져 있다. "
        "as-filed Phase 1.5 전에 `--end-year 2025`로 재Census(약 2,962 calls)가 필요하다.",
        "- `pending`/`error`가 남아 있으면 financial 재수집을 먼저 완료한다.",
        "- 커버리지가 기준에 도달하면 `scripts/export_dart_pit.py --as-of 2023-12-31`로 "
        "스냅샷을 고정한다.",
        "- export 후 `run_hybrid_v3.py --pit-file`로 `pit_quality`를 확인한다.",
        "",
    ]
    return "\n".join(lines)


async def run_audit(args: argparse.Namespace) -> AuditResult:
    """감사를 실행한다."""
    db_url = _resolve_db_url(args.db_url)
    engine = _make_engine(db_url)
    universe_engine: AsyncEngine | None = None
    try:
        payloads = await _fetch_counts(engine)
        corpus = _coerce("corpus", payloads)
        filings = _coerce("filings", payloads)
        metrics = _coerce("metrics", payloads)
        events = _coerce("events", payloads)
        corp_years = _coerce("corp_years", payloads)
        corp_year_reports = _coerce("corp_year_reports", payloads)
        integrity = _coerce("integrity", payloads)
        cross_source = _coerce("cross_source", payloads)
        census_rows = _coerce("census", payloads)

        async with engine.connect() as connection:
            mapped_rows = (
                await connection.execute(
                    sa.text("SELECT stock_code FROM dart.corp_code WHERE stock_code IS NOT NULL")
                )
            ).all()
            detail_rows = (
                await connection.execute(
                    sa.text(
                        "SELECT stock_code, bsns_year, reprt_code, fs_div, status "
                        "FROM dart.collection_state WHERE reprt_code = :reprt_code"
                    ),
                    {"reprt_code": ANNUAL_REPORT_CODE},
                )
            ).all()
            quota_rows = (
                await connection.execute(
                    sa.text("SELECT call_date, request_count FROM dart.api_call_log ORDER BY 1")
                )
            ).all()

        mapped_codes = {str(row[0]) for row in mapped_rows}
        collection_rows = [
            (str(row[0]), int(row[1]), str(row[2]), str(row[3]), str(row[4])) for row in detail_rows
        ]
        states = [(year, code, status) for code, year, _, _, status in collection_rows]

        universe_by_year: dict[int, set[str]] = {}
        if not args.no_universe:
            universe_url = _resolve_universe_db_url(db_url, args.universe_db_url)
            if universe_url is not None:
                universe_engine = _make_engine(universe_url)
                try:
                    universe_by_year = await _fetch_universe(universe_engine, FINANCIAL_YEARS)
                except Exception as exc:  # 유니버스 DB 부재·권한 오류는 감사를 막지 않는다
                    logger.warning("ohlcv universe skipped type=%s", type(exc).__name__)
                    universe_by_year = {}
                finally:
                    await universe_engine.dispose()

        coverage = build_coverage(
            years=FINANCIAL_YEARS,
            universe_by_year=universe_by_year,
            mapped_codes=mapped_codes,
            state_rows=states,
        )

        try:
            plan_codes = load_codes_input(None, args.codes_from_cache)
        except ValueError as exc:
            logger.warning("collection plan skipped: %s", exc)
            plan_codes = sorted(mapped_codes)
        plan = build_plan(codes=plan_codes, years=FINANCIAL_YEARS, collection_rows=collection_rows)

        quota_by_date = {str(row[0]): int(row[1]) for row in quota_rows if row[0] is not None}
        quota = {
            "by_date": quota_by_date,
            "total": sum(quota_by_date.values()),
            "max": max(quota_by_date.values(), default=0),
        }

        corrections = _corrections(events, corp_years, corp_year_reports)
        return AuditResult(
            generated_at=datetime.now(tz=UTC),
            years=FINANCIAL_YEARS,
            corpus=corpus,
            census=census_rows,
            filings=filings,
            metrics=metrics,
            coverage=coverage,
            plan=plan,
            corrections=corrections,
            integrity=integrity,
            cross_source=cross_source,
            quota=quota,
            verdict=_verdict(coverage, plan, integrity),
        )
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> None:
    """스크립트 진입점."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    args = _build_parser().parse_args(argv)
    try:
        result = asyncio.run(run_audit(args))
    except Exception as exc:
        logger.error("dart audit failed type=%s", type(exc).__name__)
        raise SystemExit(EXIT_CONFIG_ERROR) from exc

    markdown = render_markdown(result)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(markdown + "\n", encoding="utf-8")
    else:
        sys.stdout.write(markdown + "\n")
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(result.as_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    if args.out is not None or args.json_out is not None:
        summary = {
            "ready": result.verdict["ready"],
            "remaining_pending": result.verdict["remaining_pending"],
            "success_total": result.verdict["success_total"],
            "out": str(args.out) if args.out is not None else None,
        }
        sys.stdout.write(json.dumps(summary, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
