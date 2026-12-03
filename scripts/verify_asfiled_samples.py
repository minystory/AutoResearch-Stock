"""as-filed 표본 검증: XBRL 파서 vs 원문 XML 요약재무정보.

연도별 표본을 뽑아 `document.xml` 원문을 받아 요약재무정보 표를 파싱하고,
`dart.asfiled_metric`(XBRL 파서 결과)과 비교한다. 값 차이는 천원 단위
반올림을 허용한다.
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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import create_async_engine

from src.collector.dart_pit import require_dart_api_key
from src.dart.collector import DartApiError, OpenDartClient
from src.dart.dart_xml import parse_dart_document_zip
from src.dart.store import normalize_async_db_url

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

logger = logging.getLogger("autoresearchstock.dart")

EXIT_OK = 0
EXIT_ERROR = 4
_TOLERANCE = 0.001
_FIELDS = ("operating_income", "liabilities", "equity", "debt_ratio")


@dataclass(frozen=True, slots=True)
class SampleRow:
    """검증 표본 한 건."""

    rcept_no: str
    stock_code: str
    bsns_year: int
    fs_div: str
    operating_income: int | None
    liabilities: int | None
    equity: int | None
    debt_ratio: float | None


def _select_samples(rows: Sequence[dict[str, Any]], samples: int) -> list[SampleRow]:
    """연도 전체에 고르게 퍼지도록 `samples`건을 뽑는다(공시 단위)."""
    ordered = sorted(
        rows,
        key=lambda row: (int(row["bsns_year"]), str(row["rcept_no"]), str(row["fs_div"])),
    )
    unique: dict[str, dict[str, Any]] = {}
    for row in ordered:
        unique.setdefault(str(row["rcept_no"]), row)
    items = list(unique.values())
    if len(items) <= samples:
        selected = items
    else:
        step = (len(items) - 1) / (samples - 1)
        selected = [items[round(index * step)] for index in range(samples)]
    return [
        SampleRow(
            rcept_no=str(row["rcept_no"]),
            stock_code=str(row["stock_code"]),
            bsns_year=int(row["bsns_year"]),
            fs_div=str(row["fs_div"]),
            operating_income=row["operating_income"],
            liabilities=row["liabilities"],
            equity=row["equity"],
            debt_ratio=row["debt_ratio"],
        )
        for row in selected
    ]


def _matches(xbrl: float | None, doc: float | None) -> bool | None:
    """두 값이 허용 오차 안에서 일치하는지 판정한다."""
    if xbrl is None or doc is None:
        return None
    scale = max(1.0, abs(float(xbrl)))
    return abs(float(xbrl) - float(doc)) <= max(1.0, scale * _TOLERANCE)


async def _verify(
    db_url: str,
    *,
    samples: int,
) -> dict[str, Any]:
    engine = create_async_engine(normalize_async_db_url(db_url), pool_pre_ping=True)
    try:
        async with engine.connect() as connection:
            rows = (
                (
                    await connection.execute(
                        sa.text(
                            """
                        SELECT d.rcept_no, d.stock_code, d.bsns_year, m.fs_div,
                               m.operating_income, m.liabilities, m.equity, m.debt_ratio
                        FROM dart.asfiled_document d
                        JOIN dart.asfiled_metric m ON m.rcept_no = d.rcept_no
                        WHERE d.status = 'success' AND m.parse_method = 'xbrl'
                        ORDER BY d.bsns_year, d.rcept_no, m.fs_div
                        """
                        )
                    )
                )
                .mappings()
                .all()
            )
    finally:
        await engine.dispose()

    selected = _select_samples([dict(row) for row in rows], samples)
    checks: list[dict[str, Any]] = []
    async with OpenDartClient(require_dart_api_key()) as client:
        for sample in selected:
            try:
                payload, _ = await client.fetch_document_zip(sample.rcept_no)
                doc_metrics = parse_dart_document_zip(payload, rcept_no=sample.rcept_no)
            except (DartApiError, ValueError) as exc:
                checks.append(
                    {
                        "rcept_no": sample.rcept_no,
                        "bsns_year": sample.bsns_year,
                        "fs_div": sample.fs_div,
                        "result": "parse_failed",
                        "error": type(exc).__name__,
                    }
                )
                continue
            doc = next(
                (metric for metric in doc_metrics if metric.fs_div == sample.fs_div),
                None,
            )
            if doc is None:
                checks.append(
                    {
                        "rcept_no": sample.rcept_no,
                        "bsns_year": sample.bsns_year,
                        "fs_div": sample.fs_div,
                        "result": "fs_missing",
                    }
                )
                continue
            field_results = {
                field: _matches(getattr(sample, field), getattr(doc, field)) for field in _FIELDS
            }
            considered = [value for value in field_results.values() if value is not None]
            checks.append(
                {
                    "rcept_no": sample.rcept_no,
                    "bsns_year": sample.bsns_year,
                    "fs_div": sample.fs_div,
                    "result": "match" if considered and all(considered) else "mismatch",
                    "fields": field_results,
                    "xbrl": {
                        "operating_income": sample.operating_income,
                        "liabilities": sample.liabilities,
                        "equity": sample.equity,
                        "debt_ratio": sample.debt_ratio,
                    },
                    "document": {
                        "operating_income": doc.operating_income,
                        "liabilities": doc.liabilities,
                        "equity": doc.equity,
                        "debt_ratio": doc.debt_ratio,
                    },
                }
            )

    counts: dict[str, int] = defaultdict(int)
    for check in checks:
        counts[str(check["result"])] += 1
    return {
        "samples": len(selected),
        "counts": dict(counts),
        "checks": checks,
    }


def render_markdown(result: dict[str, Any]) -> str:
    """표본 검증 결과를 Markdown으로 만든다."""
    lines = [
        "# as-filed 표본 검증 (XBRL vs 원문 XML)",
        "",
        f"- 표본: {result['samples']}건",
        f"- 결과: {json.dumps(result['counts'], ensure_ascii=False)}",
        "",
        "| 접수번호 | 연도 | FS | 결과 | 비고 |",
        "|---|---:|---|---|---|",
    ]
    for check in result["checks"]:
        detail = ""
        if check["result"] == "mismatch":
            fields = check.get("fields", {})
            detail = ", ".join(name for name, ok in fields.items() if ok is False)
        elif check["result"] == "parse_failed":
            detail = check.get("error", "")
        lines.append(
            f"| {check['rcept_no']} | {check['bsns_year']} | {check['fs_div']} "
            f"| {check['result']} | {detail} |"
        )
    lines += [
        "",
        "> 값 차이는 천원 단위 반올림을 허용(0.1%)했다. `parse_failed`는 원문",
        "> 표가 병합 셀/비정형 구조라 폴백 파서가 읽지 못한 경우다.",
        "",
    ]
    return "\n".join(lines)


async def _main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="as-filed 표본 검증")
    parser.add_argument("--db-url", default=None)
    parser.add_argument("--samples", type=int, default=20)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    db_url = args.db_url or os.environ.get("DART_DB_URL") or os.environ.get("DB_URL")
    if not db_url:
        logger.error("db_url, DART_DB_URL or DB_URL is required")
        return EXIT_ERROR
    result = await _verify(db_url, samples=args.samples)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render_markdown(result) + "\n", encoding="utf-8")
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    sys.stdout.write(json.dumps({"samples": result["samples"], "counts": result["counts"]}) + "\n")
    return EXIT_OK


def main() -> None:
    """스크립트 진입점."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    raise SystemExit(asyncio.run(_main()))


if __name__ == "__main__":
    main()
