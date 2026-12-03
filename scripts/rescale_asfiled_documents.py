"""문서 폴백 as-filed 지표의 단위를 restated 값 기준으로 보정한다.

`parse_method`가 `dart_xml...`인 지표를 읽어, 같은 (종목, 연도, 보고서, FS)의
restated 값과 자릿수 비율을 비교해 1/1,000/1,000,000 배수를 적용한다.
API 호출은 없다.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from dotenv import load_dotenv

from src.dart.dart_xml import scale_with_reference
from src.dart.store import AsFiledMetricInput, DartStore, infer_schema, make_dart_engine

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

logger = logging.getLogger("autoresearchstock.dart")

EXIT_OK = 0
EXIT_ERROR = 4


async def _run(db_url: str) -> dict[str, int]:
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=infer_schema(db_url))
    counts = {"candidates": 0, "scaled": 0, "unchanged": 0, "no_reference": 0}
    try:
        async with engine.connect() as connection:
            rows = (
                (
                    await connection.execute(
                        sa.text(
                            """
                        SELECT d.stock_code, d.bsns_year, d.reprt_code,
                               m.rcept_no, m.fs_div, m.operating_income,
                               m.liabilities, m.equity, m.debt_ratio, m.parse_method
                        FROM dart.asfiled_document d
                        JOIN dart.asfiled_metric m ON m.rcept_no = d.rcept_no
                        WHERE m.parse_method LIKE 'dart_xml%'
                          AND m.parse_method NOT LIKE 'dart_xml_scaled%'
                        ORDER BY d.bsns_year, d.rcept_no, m.fs_div
                        """
                        )
                    )
                )
                .mappings()
                .all()
            )

        for row in rows:
            counts["candidates"] += 1
            metric = AsFiledMetricInput(
                rcept_no=str(row["rcept_no"]),
                fs_div=str(row["fs_div"]),
                operating_income=row["operating_income"],
                liabilities=row["liabilities"],
                equity=row["equity"],
                debt_ratio=row["debt_ratio"],
                parse_method=str(row["parse_method"]),
            )
            reference = None
            if row["stock_code"] is not None:
                reference = await store.get_restated_metric(
                    str(row["stock_code"]),
                    int(row["bsns_year"]),
                    str(row["reprt_code"]),
                    str(row["fs_div"]),
                )
                if reference is None:
                    # 자릿수 보정용으로 반대 FS(연결/별도) 값을 참고한다.
                    other_fs = "OFS" if row["fs_div"] == "CFS" else "CFS"
                    reference = await store.get_restated_metric(
                        str(row["stock_code"]),
                        int(row["bsns_year"]),
                        str(row["reprt_code"]),
                        other_fs,
                    )
            if reference is None:
                counts["no_reference"] += 1
                continue
            scaled = scale_with_reference(metric, reference)
            if scaled == metric:
                counts["unchanged"] += 1
                continue
            await store.upsert_asfiled_metric(scaled)
            counts["scaled"] += 1
    finally:
        await engine.dispose()
    return counts


async def _main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="as-filed 문서 폴백 단위 보정")
    parser.add_argument("--db-url", default=None)
    args = parser.parse_args(argv)
    db_url = args.db_url or os.environ.get("DART_DB_URL") or os.environ.get("DB_URL")
    if not db_url:
        logger.error("db_url, DART_DB_URL or DB_URL is required")
        return EXIT_ERROR
    counts = await _run(db_url)
    sys.stdout.write(json.dumps(counts, ensure_ascii=False) + "\n")
    return EXIT_OK


def main() -> None:
    """스크립트 진입점."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    raise SystemExit(asyncio.run(_main()))


if __name__ == "__main__":
    main()
