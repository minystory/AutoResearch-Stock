"""JSON PIT를 `dart` 스키마로 멱등 이관하는 CLI.

기존 JSON export만 보관한 환경에서 `rcept_no` 기준으로 DB에 적재한다.
`stock_code -> corp_code` 매핑은 DB의 `dart.corp_code` 또는
`--corp-map-file`에서만 가져오며, 매핑이 없거나 기존 매핑과 상충하면
가짜 `corp_code`를 합성하지 않고 오류로 집계한 뒤 해당 레코드를
건너뛴다. `available_date`는 `rcept_no` 앞 8자리 접수일과 같아야 하며,
다르면 레코드 오류로 건너뛴다. 종료 코드는 정상 `0`, 레코드 오류 `2`,
설정 오류 `4`다.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import sys
import time
from collections.abc import Collection, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import sqlalchemy as sa

from src.dart.collector import canonical_json_sha256, validate_rcept_no
from src.dart.store import (
    CorpCodeInput,
    DartStore,
    FilingInput,
    MetricInput,
    infer_schema,
    make_dart_engine,
)

logger = logging.getLogger("autoresearchstock.dart")

EXIT_OK = 0
EXIT_PARTIAL_ERROR = 2
EXIT_CONFIG_ERROR = 4

_IMPORT_SOURCE_URL = "import://json"
_VALID_FS_DIVS = frozenset({"CFS", "OFS"})
_STOCK_CODE_LENGTH = 6
_REPRT_CODE_LENGTH = 5


def _build_parser() -> argparse.ArgumentParser:
    """CLI 인자 파서를 만든다."""
    parser = argparse.ArgumentParser(description="JSON PIT를 dart 스키마로 멱등 이관")
    parser.add_argument(
        "--in",
        dest="in_path",
        type=Path,
        required=True,
        help="입력 PIT JSON 리스트 파일(available_date는 rcept_no 앞 8자리와 일치해야 함)",
    )
    parser.add_argument("--db-url", help="DB URL(미지정 시 DART_DB_URL, DB_URL)")
    parser.add_argument(
        "--corp-map-file",
        type=Path,
        help="선택 JSON {stock_code: corp_code} 매핑 파일",
    )
    parser.add_argument("--dry-run", action="store_true", help="DB 쓰기 없이 결과만 집계")
    return parser


def _resolve_db_url(db_url: str | None) -> str:
    """인자·`DART_DB_URL`·`DB_URL` 순으로 DB URL을 결정한다."""
    resolved = db_url or os.environ.get("DART_DB_URL") or os.environ.get("DB_URL")
    if not resolved:
        raise ValueError("db_url, DART_DB_URL or DB_URL is required")
    return resolved


def _load_json(path: Path) -> object:
    """UTF-8 JSON 파일을 읽는다."""
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _load_corp_map(path: Path) -> dict[str, str]:
    """`{stock_code: corp_code}` 매핑 파일을 읽는다."""
    payload = _load_json(path)
    if not isinstance(payload, dict):
        raise ValueError("corp map file must contain a JSON object")
    corp_map: dict[str, str] = {}
    for raw_code, raw_corp_code in payload.items():
        if (
            not isinstance(raw_code, str)
            or not raw_code.strip()
            or not isinstance(raw_corp_code, str)
            or not raw_corp_code.strip()
        ):
            raise ValueError("corp map entries must be non-empty strings")
        corp_map[raw_code.strip()] = raw_corp_code.strip()
    return corp_map


def _load_records(path: Path) -> list[dict[str, Any]]:
    """PIT JSON 리스트를 레코드 목록으로 읽는다."""
    payload = _load_json(path)
    if not isinstance(payload, list):
        raise ValueError("PIT JSON must contain a list")
    records: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            raise ValueError("PIT JSON records must be objects")
        records.append(item)
    return records


async def _load_existing_corp_rows(
    store: DartStore, corp_codes: Sequence[str]
) -> dict[str, tuple[str | None, str, date | None]]:
    """override 대상 `corp_code`의 기존 종목·이름·수정일을 읽는다."""
    if not corp_codes:
        return {}
    table = store.tables.corp_code
    statement = sa.select(
        table.c.corp_code,
        table.c.stock_code,
        table.c.corp_name,
        table.c.modified_date,
    ).where(table.c.corp_code.in_(corp_codes))
    async with store.session_factory() as session:
        rows = (await session.execute(statement)).all()
    return {
        str(row.corp_code): (
            None if row.stock_code is None else str(row.stock_code),
            str(row.corp_name),
            row.modified_date,
        )
        for row in rows
    }


async def _apply_corp_map_override(
    store: DartStore,
    existing_map: Mapping[str, str],
    corp_map_override: Mapping[str, str],
    *,
    dry_run: bool,
) -> tuple[dict[str, str], set[str]]:
    """기존 매핑·메타데이터를 보존하며 override를 반영한다.

    이미 같은 매핑이면 upsert를 생략해 `corp_name`·`modified_date`를
    보존한다. `stock_code`가 다른 `corp_code`로 이미 매핑됐거나
    `corp_code`가 다른 종목에 속하면 충돌로 기록하고, 해당 종목
    레코드는 호출부에서 오류로 건너뛴다.

    Returns:
        (유효 매핑, 충돌 종목코드 집합)
    """
    resolved = dict(existing_map)
    existing_rows = await _load_existing_corp_rows(store, list(corp_map_override.values()))
    pending: list[CorpCodeInput] = []
    conflicts: set[str] = set()
    claimed_corp_codes: set[str] = set()
    for stock_code, corp_code in corp_map_override.items():
        current = existing_map.get(stock_code)
        if current is not None:
            if current != corp_code:
                conflicts.add(stock_code)
            continue
        if corp_code in claimed_corp_codes:
            conflicts.add(stock_code)
            continue
        existing_row = existing_rows.get(corp_code)
        if existing_row is not None and existing_row[0] is not None:
            conflicts.add(stock_code)
            continue
        corp_name = stock_code if existing_row is None else existing_row[1]
        modified_date = None if existing_row is None else existing_row[2]
        pending.append(
            CorpCodeInput(
                corp_code=corp_code,
                stock_code=stock_code,
                corp_name=corp_name,
                modified_date=modified_date,
            )
        )
        claimed_corp_codes.add(corp_code)
        resolved[stock_code] = corp_code
    if conflicts:
        logger.warning("dart import corp map conflicts skipped: %s", ", ".join(sorted(conflicts)))
    if pending and not dry_run:
        await store.upsert_corp_codes(pending)
    return resolved, conflicts


def _require_text(item: Mapping[str, Any], key: str) -> str:
    """필수 문자열 필드를 검증해 돌려준다."""
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string")
    return value.strip()


def _parse_available_date(raw_value: object) -> date:
    """`YYYY-MM-DD` 가용일을 date로 파싱한다."""
    if not isinstance(raw_value, str):
        raise ValueError("available_date must be YYYY-MM-DD")
    return date.fromisoformat(raw_value)


def _parse_optional_int(raw_value: object, field: str) -> int | None:
    """정수 또는 정수값 float를 int로 변환하고 None은 그대로 둔다."""
    if raw_value is None:
        return None
    if isinstance(raw_value, bool):
        raise ValueError(f"{field} must be an integer")
    if isinstance(raw_value, int):
        return raw_value
    if isinstance(raw_value, float) and raw_value.is_integer():
        return int(raw_value)
    raise ValueError(f"{field} must be an integer")


def _parse_optional_float(raw_value: object, field: str) -> float | None:
    """숫자를 float로 변환하고 None은 그대로 둔다."""
    if raw_value is None:
        return None
    if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
        raise ValueError(f"{field} must be a number")
    value = float(raw_value)
    if not math.isfinite(value):
        raise ValueError(f"{field} must be finite")
    return value


def _build_inputs(
    item: Mapping[str, Any],
    corp_map: Mapping[str, str],
    *,
    conflicting_stock_codes: Collection[str] = (),
) -> tuple[FilingInput, MetricInput]:
    """JSON 레코드를 `FilingInput`·`MetricInput`으로 변환한다."""
    code = _require_text(item, "code")
    if len(code) != _STOCK_CODE_LENGTH:
        raise ValueError("code must be 6 characters")
    if code in conflicting_stock_codes:
        raise ValueError(f"corp_code mapping conflict for stock_code {code}")
    corp_code = corp_map.get(code)
    if not corp_code:
        raise ValueError(f"no corp_code mapping for stock_code {code}")

    rcept_no, rcept_dt = validate_rcept_no(item.get("rcept_no"))
    available_date = _parse_available_date(item.get("available_date"))
    if available_date != rcept_dt:
        raise ValueError("available_date does not match rcept_no date")

    bsns_year = _parse_optional_int(item.get("bsns_year"), "bsns_year")
    if bsns_year is None:
        raise ValueError("bsns_year is required")

    fs_div = _require_text(item, "fs_div")
    if fs_div not in _VALID_FS_DIVS:
        raise ValueError(f"fs_div must be one of {sorted(_VALID_FS_DIVS)}")

    reprt_code = _require_text(item, "reprt_code")
    if len(reprt_code) != _REPRT_CODE_LENGTH:
        raise ValueError("reprt_code must be 5 characters")

    filing_in = FilingInput(
        rcept_no=rcept_no,
        corp_code=corp_code,
        stock_code=code,
        rcept_dt=rcept_dt,
        bsns_year=bsns_year,
        reprt_code=reprt_code,
        fs_div=fs_div,
        report_nm=None,
        raw_sha256=canonical_json_sha256(item),
        source_url=_IMPORT_SOURCE_URL,
    )
    metric_in = MetricInput(
        operating_income=_parse_optional_int(item.get("operating_income"), "operating_income"),
        liabilities=None,
        equity=None,
        debt_ratio=_parse_optional_float(item.get("debt_ratio"), "debt_ratio"),
    )
    return filing_in, metric_in


async def _filing_exists(store: DartStore, rcept_no: str, fs_div: str) -> bool:
    """`(rcept_no, fs_div)` filing이 이미 있는지 확인한다(dry-run 전용)."""
    table = store.tables.filing
    statement = (
        sa.select(table.c.filing_id)
        .where(table.c.rcept_no == rcept_no, table.c.fs_div == fs_div)
        .limit(1)
    )
    async with store.session_factory() as session:
        return await session.scalar(statement) is not None


async def import_pit_json_to_store(
    store: DartStore,
    json_path: Path,
    *,
    corp_map_override: Mapping[str, str] | None = None,
    dry_run: bool = False,
) -> dict[str, int]:
    """JSON PIT를 `(rcept_no, fs_div)` 기준으로 멱등 적재한다.

    `corp_map_override`는 기존 매핑·메타데이터를 보존하는 방식으로
    반영한다(같은 매핑은 upsert 생략, 상충 매핑은 충돌로 건너뜀).
    `dry_run`이면 upsert 없이 메모리 매핑만 사용하며 어떤 DB 쓰기도
    수행하지 않는다. 매핑이 없는 레코드는 가짜 `corp_code`를 만들지
    않고 `errors`로 집계한 뒤 건너뛴다.

    Returns:
        `total`, `inserted`, `updated_or_existing`, `errors` 집계.
    """
    records = _load_records(json_path)
    corp_map = await store.get_corp_code_map()
    conflicting_stock_codes: set[str] = set()
    if corp_map_override:
        corp_map, conflicting_stock_codes = await _apply_corp_map_override(
            store, corp_map, corp_map_override, dry_run=dry_run
        )

    stats = {"total": 0, "inserted": 0, "updated_or_existing": 0, "errors": 0}
    dry_run_seen: set[tuple[str, str]] = set()
    for item in records:
        stats["total"] += 1
        try:
            filing_in, metric_in = _build_inputs(
                item, corp_map, conflicting_stock_codes=conflicting_stock_codes
            )
        except (TypeError, ValueError) as exc:
            logger.warning("dart import record skipped: %s", exc)
            stats["errors"] += 1
            continue

        filing_key = (filing_in.rcept_no, filing_in.fs_div)
        if dry_run:
            exists = filing_key in dry_run_seen or await _filing_exists(
                store, filing_in.rcept_no, filing_in.fs_div
            )
            dry_run_seen.add(filing_key)
        else:
            result = await store.record_filing_and_metric(filing_in, metric_in)
            exists = not result.inserted

        if exists:
            stats["updated_or_existing"] += 1
        else:
            stats["inserted"] += 1
    return stats


def _write_summary(summary: Mapping[str, object]) -> None:
    """요약 JSON 한 줄을 표준출력에 쓴다."""
    sys.stdout.write(json.dumps(dict(summary), ensure_ascii=False) + "\n")


async def run_import_cli(argv: Sequence[str] | None = None) -> int:
    """CLI 인자를 해석해 이관을 실행하고 종료 코드를 돌려준다.

    Args:
        argv: `argparse` 인자 목록. `None`이면 `sys.argv[1:]`을 사용한다.
    """
    started = time.monotonic()
    args = _build_parser().parse_args(argv)
    try:
        db_url = _resolve_db_url(args.db_url)
        corp_map = _load_corp_map(args.corp_map_file) if args.corp_map_file is not None else None
    except (OSError, ValueError) as exc:
        logger.error("dart import config error: %s", exc)
        return EXIT_CONFIG_ERROR

    engine = None
    try:
        engine = make_dart_engine(db_url)
        store = DartStore(engine, schema=infer_schema(db_url))
        stats = await import_pit_json_to_store(
            store,
            args.in_path,
            corp_map_override=corp_map,
            dry_run=args.dry_run,
        )
    except Exception as exc:  # 파일·DB 오류를 설정 오류 종료 코드로 변환
        logger.error("dart import failed type=%s", type(exc).__name__)
        return EXIT_CONFIG_ERROR
    finally:
        if engine is not None:
            await engine.dispose()

    _write_summary(
        {
            "total": stats["total"],
            "inserted": stats["inserted"],
            "updated_or_existing": stats["updated_or_existing"],
            "errors": stats["errors"],
            "dry_run": args.dry_run,
            "elapsed": round(time.monotonic() - started, 3),
        }
    )
    return EXIT_OK if stats["errors"] == 0 else EXIT_PARTIAL_ERROR


def main() -> None:
    """스크립트 진입점."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    raise SystemExit(asyncio.run(run_import_cli()))


if __name__ == "__main__":
    main()
