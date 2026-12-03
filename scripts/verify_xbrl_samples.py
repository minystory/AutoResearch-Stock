"""XBRL 파서 독립 검증: 정정 없는 공시의 XBRL vs restated API 값.

`dart.filing`의 최신 공시 중 as-filed 대상이 아닌(=정정되지 않은) 표본을
뽑아 `fnlttXbrl.xml`을 파싱하고, Phase 1 `pit_metric`(같은 공시의 API 값)과
비교한다. 정정이 없으면 두 값은 같은 원공시 수치여야 한다.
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
from src.dart.store import normalize_async_db_url
from src.dart.xbrl import parse_xbrl_zip

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

logger = logging.getLogger("autoresearchstock.dart")

EXIT_OK = 0
EXIT_ERROR = 4
_TOLERANCE = 0.001
_FIELDS = ("operating_income", "liabilities", "equity")


@dataclass(frozen=True, slots=True)
class SampleRow:
    """검증 표본 한 건."""

    rcept_no: str
    stock_code: str
    bsns_year: int
    reprt_code: str
    fs_div: str
    operating_income: int | None
    liabilities: int | None
    equity: int | None


def _select(rows: Sequence[dict[str, Any]], samples: int) -> list[SampleRow]:
    """연도 전체에 고르게 `samples`건을 뽑는다."""
    ordered = sorted(rows, key=lambda row: (int(row["bsns_year"]), str(row["rcept_no"])))
    if len(ordered) <= samples:
        selected = ordered
    else:
        step = (len(ordered) - 1) / (samples - 1)
        selected = [ordered[round(index * step)] for index in range(samples)]
    return [
        SampleRow(
            rcept_no=str(row["rcept_no"]),
            stock_code=str(row["stock_code"]),
            bsns_year=int(row["bsns_year"]),
            reprt_code=str(row["reprt_code"]),
            fs_div=str(row["fs_div"]),
            operating_income=row["operating_income"],
            liabilities=row["liabilities"],
            equity=row["equity"],
        )
        for row in selected
    ]


def _matches(left: float | None, right: float | None) -> bool | None:
    """허용 오차(0.1%) 내 일치 여부."""
    if left is None or right is None:
        return None
    scale = max(1.0, abs(float(right)))
    return abs(float(left) - float(right)) <= max(1.0, scale * _TOLERANCE)


async def _run(db_url: str, *, samples: int) -> dict[str, Any]:
    engine = create_async_engine(normalize_async_db_url(db_url), pool_pre_ping=True)
    try:
        async with engine.connect() as connection:
            rows = (
                (
                    await connection.execute(
                        sa.text(
                            """
                        SELECT f.rcept_no, f.stock_code, f.bsns_year, f.reprt_code,
                               f.fs_div, p.operating_income, p.liabilities, p.equity
                        FROM dart.filing f
                        JOIN dart.pit_metric p ON p.filing_id = f.filing_id
                        WHERE f.stock_code IS NOT NULL
                          AND NOT EXISTS (
                              SELECT 1 FROM dart.asfiled_document d
                              WHERE d.rcept_no = f.rcept_no
                          )
                        ORDER BY f.bsns_year, f.rcept_no
                        """
                        )
                    )
                )
                .mappings()
                .all()
            )
    finally:
        await engine.dispose()

    selected = _select([dict(row) for row in rows], samples)
    checks: list[dict[str, Any]] = []
    async with OpenDartClient(require_dart_api_key()) as client:
        for sample in selected:
            try:
                payload, _ = await client.fetch_xbrl_zip(sample.rcept_no, sample.reprt_code)
                metrics = parse_xbrl_zip(payload)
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
            parsed = next((metric for metric in metrics if metric.fs_div == sample.fs_div), None)
            if parsed is None:
                checks.append(
                    {
                        "rcept_no": sample.rcept_no,
                        "bsns_year": sample.bsns_year,
                        "fs_div": sample.fs_div,
                        "result": "fs_missing",
                    }
                )
                continue
            fields = {
                field: _matches(getattr(parsed, field), getattr(sample, field)) for field in _FIELDS
            }
            considered = [value for value in fields.values() if value is not None]
            checks.append(
                {
                    "rcept_no": sample.rcept_no,
                    "bsns_year": sample.bsns_year,
                    "fs_div": sample.fs_div,
                    "result": "match" if considered and all(considered) else "mismatch",
                    "fields": fields,
                    "xbrl": {
                        "operating_income": parsed.operating_income,
                        "liabilities": parsed.liabilities,
                        "equity": parsed.equity,
                    },
                    "api": {
                        "operating_income": sample.operating_income,
                        "liabilities": sample.liabilities,
                        "equity": sample.equity,
                    },
                }
            )

    counts: dict[str, int] = defaultdict(int)
    for check in checks:
        counts[str(check["result"])] += 1
    return {"samples": len(selected), "counts": dict(counts), "checks": checks}


def _render(result: dict[str, Any]) -> str:
    lines = [
        "# XBRL 파서 독립 검증",
        "",
        f"- 표본: {result['samples']}건 (정정 없는 최신 공시)",
        f"- 결과: {json.dumps(result['counts'], ensure_ascii=False)}",
        "",
        "| 접수번호 | 연도 | FS | 결과 | 불일치 필드 |",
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
        "> 정정이 없는 공시는 XBRL 원공시 값과 `fnlttSinglAcntAll` 값이 같아야 한다.",
        "> 허용 오차는 0.1%다.",
        "",
    ]
    return "\n".join(lines)


async def _main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="XBRL 파서 독립 검증")
    parser.add_argument("--db-url", default=None)
    parser.add_argument("--samples", type=int, default=20)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    db_url = args.db_url or os.environ.get("DART_DB_URL") or os.environ.get("DB_URL")
    if not db_url:
        logger.error("db_url, DART_DB_URL or DB_URL is required")
        return EXIT_ERROR
    result = await _run(db_url, samples=args.samples)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(_render(result) + "\n", encoding="utf-8")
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
