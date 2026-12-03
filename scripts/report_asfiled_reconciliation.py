"""as-filed vs restated 지표 대사 리포트.

`dart.asfiled_metric`과 Phase 1 `dart.filing`/`dart.pit_metric`을
`(stock_code, bsns_year, reprt_code, fs_div)`로 연결해 값 차이를 집계한다.
같은 FS 구분끼리만 비교하며, Phase 1에 해당 FS가 없으면 unmatched로 둔다.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import statistics
import sys
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import create_async_engine

from src.dart.store import normalize_async_db_url

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

logger = logging.getLogger("autoresearchstock.dart")

EXIT_OK = 0
EXIT_ERROR = 4
FIELDS = ("operating_income", "liabilities", "equity", "debt_ratio")

_QUERY = sa.text(
    """
    SELECT d.rcept_no AS af_rcept_no,
           d.stock_code,
           d.bsns_year,
           d.reprt_code,
           m.fs_div,
           m.operating_income AS af_operating_income,
           m.liabilities AS af_liabilities,
           m.equity AS af_equity,
           m.debt_ratio AS af_debt_ratio,
           f.rcept_no AS rs_rcept_no,
           p.operating_income AS rs_operating_income,
           p.liabilities AS rs_liabilities,
           p.equity AS rs_equity,
           p.debt_ratio AS rs_debt_ratio
    FROM dart.asfiled_document d
    JOIN dart.asfiled_metric m ON m.rcept_no = d.rcept_no
    LEFT JOIN LATERAL (
        SELECT f2.filing_id, f2.rcept_no
        FROM dart.filing f2
        WHERE f2.stock_code = d.stock_code
          AND f2.bsns_year = d.bsns_year
          AND f2.reprt_code = d.reprt_code
          AND f2.fs_div = m.fs_div
        ORDER BY f2.rcept_dt DESC, f2.rcept_no DESC
        LIMIT 1
    ) f ON true
    LEFT JOIN dart.pit_metric p ON p.filing_id = f.filing_id
    WHERE d.stock_code IS NOT NULL
      AND m.parse_method = 'xbrl'
    """
)


def _relative_gap(af_value: float, rs_value: float) -> float:
    """restated 대비 절대 상대 차이(분모 0은 별도 처리)."""
    if rs_value == 0:
        return 0.0 if af_value == 0 else float("inf")
    return abs(af_value - rs_value) / abs(rs_value)


def _field_stats(rows: Sequence[dict[str, Any]], field: str, threshold: float) -> dict[str, Any]:
    """한 지표의 비교 가능·변경·material 건수와 차이 분포를 계산한다."""
    comparable = 0
    changed = 0
    material = 0
    sign_flip = 0
    gaps: list[float] = []
    for row in rows:
        af_value = row.get(f"af_{field}")
        rs_value = row.get(f"rs_{field}")
        if af_value is None or rs_value is None:
            continue
        comparable += 1
        if af_value != rs_value:
            changed += 1
        gap = _relative_gap(float(af_value), float(rs_value))
        if gap > 0:
            gaps.append(gap)
        if gap >= threshold:
            material += 1
        if af_value * rs_value < 0:
            sign_flip += 1
    return {
        "comparable": comparable,
        "changed": changed,
        "material": material,
        "material_rate": round(material / comparable, 4) if comparable else 0.0,
        "sign_flip": sign_flip,
        "median_gap": round(statistics.median(gaps), 6) if gaps else 0.0,
        "max_gap": round(max(gaps), 6) if gaps else 0.0,
    }


def summarize(rows: Sequence[dict[str, Any]], *, threshold: float) -> dict[str, Any]:
    """전체·FS구분·연도별 대사 요약을 만든다."""
    matched = [row for row in rows if row.get("rs_rcept_no") is not None]
    summary: dict[str, Any] = {
        "asfiled_metrics": len(rows),
        "matched": len(matched),
        "unmatched": len(rows) - len(matched),
        "threshold": threshold,
        "overall": {field: _field_stats(matched, field, threshold) for field in FIELDS},
        "by_fs_div": {},
        "by_year_cfs": {},
    }
    for fs_div in ("CFS", "OFS"):
        subset = [row for row in matched if row["fs_div"] == fs_div]
        summary["by_fs_div"][fs_div] = {
            "rows": len(subset),
            "fields": {field: _field_stats(subset, field, threshold) for field in FIELDS},
        }
    by_year: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in matched:
        if row["fs_div"] == "CFS":
            by_year[int(row["bsns_year"])].append(row)
    summary["by_year_cfs"] = {
        str(year): {field: _field_stats(subset, field, threshold) for field in FIELDS}
        for year, subset in sorted(by_year.items())
    }
    return summary


def render_markdown(summary: dict[str, Any]) -> str:
    """대사 요약을 Markdown으로 만든다."""
    lines = [
        "# as-filed vs restated 대사 리포트",
        "",
        f"- as-filed 지표: **{summary['asfiled_metrics']:,}**",
        f"- 동일 FS 매칭: **{summary['matched']:,}**, 미매칭: {summary['unmatched']:,}",
        f"- material 기준: 상대 차이 **{summary['threshold'] * 100:.1f}%** 이상 또는 부호 반전",
        "",
        "## 1. 전체",
        "",
        "| 지표 | 비교가능 | 변경 | material | material율 | 부호반전 | 중앙 상대차 | 최대 상대차 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    labels = {
        "operating_income": "영업이익",
        "liabilities": "부채총계",
        "equity": "자본총계",
        "debt_ratio": "부채비율",
    }
    for field in FIELDS:
        stats = summary["overall"][field]
        lines.append(
            f"| {labels[field]} | {stats['comparable']:,} | {stats['changed']:,} "
            f"| {stats['material']:,} | {stats['material_rate'] * 100:.1f}% "
            f"| {stats['sign_flip']:,} | {stats['median_gap'] * 100:.2f}% "
            f"| {stats['max_gap'] * 100:.1f}% |"
        )
    lines += [
        "",
        "## 2. FS 구분",
        "",
        "| FS | 행 | 영업이익 material | 부채 material | 자본 material | 부채비율 material |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for fs_div in ("CFS", "OFS"):
        block = summary["by_fs_div"][fs_div]
        fields = block["fields"]
        lines.append(
            f"| {fs_div} | {block['rows']:,} "
            f"| {fields['operating_income']['material']:,} "
            f"| {fields['liabilities']['material']:,} "
            f"| {fields['equity']['material']:,} "
            f"| {fields['debt_ratio']['material']:,} |"
        )
    lines += [
        "",
        "## 3. CFS 연도별 material",
        "",
        "| 사업연도 | 비교가능 | 영업이익 | 부채 | 자본 | 부채비율 |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for year, fields in summary["by_year_cfs"].items():
        comparable = fields["equity"]["comparable"]
        lines.append(
            f"| {year} | {comparable:,} "
            f"| {fields['operating_income']['material']:,} "
            f"| {fields['liabilities']['material']:,} "
            f"| {fields['equity']['material']:,} "
            f"| {fields['debt_ratio']['material']:,} |"
        )
    lines += [
        "",
        "## 4. 해석 주의",
        "",
        "- 비교는 **동일 FS 구분**끼리만 수행했다. Phase 1이 CFS만 저장한 기업의",
        "  as-filed OFS는 unmatched로 남는다.",
        "- restated 값은 Phase 1 수집 시점의 최신 공시이고, as-filed 값은 원공시",
        "  XBRL이다. 차이는 정정 반영 폭을 의미한다.",
        "- `debt_ratio`는 as-filed의 경우 `부채/자본*100`으로 계산했고, restated는",
        "  OpenDART 응답의 부채비율을 우선 사용하므로 계산 경로가 다를 수 있다.",
        "",
    ]
    return "\n".join(lines)


async def run(db_url: str, *, threshold: float) -> dict[str, Any]:
    """DB를 읽어 대사 요약을 만든다."""
    engine = create_async_engine(normalize_async_db_url(db_url), pool_pre_ping=True)
    try:
        async with engine.connect() as connection:
            rows = (await connection.execute(_QUERY)).mappings().all()
    finally:
        await engine.dispose()
    return summarize([dict(row) for row in rows], threshold=threshold)


def main(argv: Sequence[str] | None = None) -> None:
    """스크립트 진입점."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description="as-filed vs restated 대사")
    parser.add_argument("--db-url", default=None)
    parser.add_argument("--threshold", type=float, default=0.01)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    db_url = args.db_url or os.environ.get("DART_DB_URL") or os.environ.get("DB_URL")
    if not db_url:
        logger.error("db_url, DART_DB_URL or DB_URL is required")
        raise SystemExit(EXIT_ERROR)
    try:
        summary = asyncio.run(run(db_url, threshold=args.threshold))
    except Exception as exc:
        logger.error("as-filed reconciliation failed type=%s", type(exc).__name__)
        raise SystemExit(EXIT_ERROR) from exc

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render_markdown(summary) + "\n", encoding="utf-8")
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    sys.stdout.write(
        json.dumps(
            {
                "asfiled_metrics": summary["asfiled_metrics"],
                "matched": summary["matched"],
                "equity_material_rate": summary["overall"]["equity"]["material_rate"],
                "out": str(args.out),
            },
            ensure_ascii=False,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
