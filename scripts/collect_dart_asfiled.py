"""as-filed Phase 1.5 원문 문서 수집 CLI.

`--stage targets`는 DB만 읽어 대상(실질 정정된 연간 원공시) 목록을 만들고,
`--stage documents`는 `document.xml` 원문 ZIP을 내려받아 해시·상태를
`dart.asfiled_document`에 저장한다. 종료 코드는 정상 `0`, 일부 오류 `2`,
쿼터·429 중단 `3`, 설정 오류 `4`다.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

from src.collector.dart_pit import require_dart_api_key
from src.dart.asfiled import collect_asfiled_documents, load_asfiled_targets
from src.dart.collector import OpenDartClient
from src.dart.rate_limit import DEFAULT_RETRY_AFTER, AsyncRateLimiter, DartRateLimitError
from src.dart.store import DEFAULT_MAX_REQUESTS_PER_DAY, DartStore, infer_schema, make_dart_engine

logger = logging.getLogger("autoresearchstock.dart")

EXIT_OK = 0
EXIT_PARTIAL = 2
EXIT_QUOTA = 3
EXIT_CONFIG = 4

_KST = timezone(timedelta(hours=9))
_MIN_YEAR = 2015
_MAX_YEAR = 2026
_DEFAULT_START_YEAR = 2015
_DEFAULT_END_YEAR = 2023
_DEFAULT_REPORT_CODE = "11011"
_REPORT_CODE_LENGTH = 5
_DEFAULT_RAW_DIR = Path("data/dart_docs")


def _today_kst() -> date:
    """한국 시간 기준 오늘 날짜."""
    return datetime.now(_KST).date()


def _build_parser() -> argparse.ArgumentParser:
    """CLI 파서를 만든다."""
    parser = argparse.ArgumentParser(description="DART as-filed 원문 수집")
    parser.add_argument("--stage", choices=("targets", "documents"), required=True)
    parser.add_argument("--start-year", type=int, default=_DEFAULT_START_YEAR)
    parser.add_argument("--end-year", type=int, default=_DEFAULT_END_YEAR)
    parser.add_argument("--report-code", default=_DEFAULT_REPORT_CODE)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--db-url", default=None)
    parser.add_argument("--raw-dir", type=Path, default=_DEFAULT_RAW_DIR)
    parser.add_argument("--no-keep-raw", action="store_true")
    parser.add_argument("--out", type=Path, default=None, help="targets 목록 JSON 경로")
    parser.add_argument("--requests-per-second", type=float, default=1.0)
    parser.add_argument("--jitter-max", type=float, default=0.3)
    parser.add_argument("--rate-limit-cooldown", type=int, default=int(DEFAULT_RETRY_AFTER))
    parser.add_argument("--max-requests-per-day", type=int, default=DEFAULT_MAX_REQUESTS_PER_DAY)
    return parser


def _resolve_db_url(db_url: str | None) -> str:
    """인자 → `DART_DB_URL` → `DB_URL` 순서로 DB URL을 결정한다."""
    resolved = db_url or os.environ.get("DART_DB_URL") or os.environ.get("DB_URL")
    if not resolved:
        raise ValueError("db_url, DART_DB_URL or DB_URL is required")
    return resolved


def _validate_options(args: argparse.Namespace) -> None:
    """연도·속도·쿼터 인자를 검증한다."""
    if not (_MIN_YEAR <= args.start_year <= args.end_year <= _MAX_YEAR):
        raise ValueError("invalid year range")
    if len(args.report_code) != _REPORT_CODE_LENGTH or not args.report_code.isdigit():
        raise ValueError("report code must be 5 digits")
    if args.requests_per_second <= 0.0:
        raise ValueError("requests_per_second must be positive")
    if args.jitter_max < 0.0:
        raise ValueError("jitter_max must not be negative")
    if args.limit is not None and args.limit < 0:
        raise ValueError("limit must not be negative")


def _write_summary(summary: dict[str, object]) -> None:
    """요약 JSON 한 줄을 표준출력에 쓴다."""
    sys.stdout.write(json.dumps(summary, ensure_ascii=False) + "\n")


async def _run_targets(store: DartStore, args: argparse.Namespace) -> int:
    """대상 목록을 만들고 요약(필요 시 JSON 파일)을 출력한다."""
    targets = await load_asfiled_targets(
        store,
        start_year=args.start_year,
        end_year=args.end_year,
        reprt_code=args.report_code,
    )
    by_year = Counter(target.bsns_year for target in targets)
    summary: dict[str, object] = {
        "stage": "targets",
        "start_year": args.start_year,
        "end_year": args.end_year,
        "report_code": args.report_code,
        "target_count": len(targets),
        "by_year": {str(year): count for year, count in sorted(by_year.items())},
        "first_rcept_no": targets[0].rcept_no if targets else None,
        "last_rcept_no": targets[-1].rcept_no if targets else None,
    }
    if args.out is not None:
        payload = [
            {
                "rcept_no": target.rcept_no,
                "corp_code": target.corp_code,
                "stock_code": target.stock_code,
                "bsns_year": target.bsns_year,
                "reprt_code": target.reprt_code,
                "rcept_dt": target.rcept_dt.isoformat(),
                "correction_count": target.correction_count,
            }
            for target in targets
        ]
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        summary["out"] = str(args.out)
    _write_summary(summary)
    return EXIT_OK


async def _run_documents(store: DartStore, args: argparse.Namespace) -> int:
    """원문 ZIP 다운로드를 실행한다."""
    cooldown = await store.get_cooldown_until()
    now = datetime.now(UTC)
    if cooldown is not None and cooldown > now:
        logger.error("dart cooldown active until %s", cooldown.isoformat())
        return EXIT_QUOTA
    api_key = require_dart_api_key()
    targets = await load_asfiled_targets(
        store,
        start_year=args.start_year,
        end_year=args.end_year,
        reprt_code=args.report_code,
    )
    raw_dir = None if args.no_keep_raw else args.raw_dir
    limiter = AsyncRateLimiter(
        rate_per_sec=args.requests_per_second,
        jitter_max=args.jitter_max,
    )
    async with OpenDartClient(api_key, rate_limiter=limiter) as client:
        try:
            stats = await collect_asfiled_documents(
                store,
                client,
                targets,
                call_date=_today_kst(),
                max_requests=args.max_requests_per_day,
                limit=args.limit,
                refresh=args.refresh,
                dry_run=args.dry_run,
                raw_dir=raw_dir,
            )
        except DartRateLimitError as exc:
            until = datetime.now(UTC) + timedelta(seconds=exc.retry_after)
            await store.set_cooldown_until(until)
            logger.error("dart rate limited; cooldown until %s", until.isoformat())
            return EXIT_QUOTA

    summary = {
        "stage": "documents",
        "requested": stats.requested,
        "success": stats.success,
        "no_data": stats.no_data,
        "errors": stats.errors,
        "skipped": stats.skipped,
        "quota_used": stats.quota_used,
        "bytes_saved": stats.bytes_saved,
        "quota_exhausted": stats.quota_exhausted,
        "raw_dir": None if raw_dir is None else str(raw_dir),
    }
    _write_summary(summary)
    if stats.quota_exhausted:
        return EXIT_QUOTA
    return EXIT_PARTIAL if stats.errors else EXIT_OK


async def run_cli(argv: Sequence[str] | None = None) -> int:
    """CLI 인자를 해석해 실행하고 종료 코드를 돌려준다."""
    args = _build_parser().parse_args(argv)
    try:
        _validate_options(args)
        db_url = _resolve_db_url(args.db_url)
    except ValueError as exc:
        logger.error("as-filed config error: %s", exc)
        return EXIT_CONFIG

    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=infer_schema(db_url))
    try:
        if args.stage == "targets":
            return await _run_targets(store, args)
        return await _run_documents(store, args)
    finally:
        await engine.dispose()


def main() -> None:
    """스크립트 진입점."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    raise SystemExit(asyncio.run(run_cli()))


if __name__ == "__main__":
    main()
