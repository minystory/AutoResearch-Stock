"""OpenDART PIT 수집 CLI.

`--plan`은 API 키·HTTP 호출 없이 DB 상태만 읽어 예상 호출 수를 출력하고,
`--dry-run`은 HTTP 호출과 파싱은 수행하되 쿼터 차감과 모든 `dart.*` 쓰기를
생략한다. 종료 코드는 정상 `0`, 일부 오류 `2`, 쿼터 소진 `3`, 설정 오류
`4`다.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NoReturn

from src.collector.dart_pit import require_dart_api_key
from src.dart.census import CensusStats, run_census
from src.dart.collector import (
    FinancialStats,
    OpenDartClient,
    run_financial_collection,
    sync_corp_codes,
    task_is_complete,
)
from src.dart.rate_limit import (
    DEFAULT_JITTER_MAX,
    DEFAULT_RATE_PER_SECOND,
    DEFAULT_RETRY_AFTER,
    AsyncRateLimiter,
    DartRateLimitError,
)
from src.dart.store import (
    DEFAULT_MAX_REQUESTS_PER_DAY,
    DartStore,
    infer_schema,
    make_dart_engine,
)

logger = logging.getLogger("autoresearchstock.dart")

EXIT_OK = 0
EXIT_PARTIAL_ERROR = 2
EXIT_QUOTA_EXCEEDED = 3
EXIT_CONFIG_ERROR = 4

_STAGE_CENSUS = "census"
_STAGE_FINANCIAL = "financial"
_STAGE_ALL = "all"
_STAGES = (_STAGE_CENSUS, _STAGE_FINANCIAL, _STAGE_ALL)

_STATUS_SUCCESS = "success"
_STATUS_NO_DATA = "no_data"
_STATUS_NO_CORP_CODE = "no_corp_code"

_DEFAULT_START_YEAR = 2015
_DEFAULT_END_YEAR = 2023
_DEFAULT_REPORT_CODES = "11011"
_DEFAULT_CONCURRENCY = 4
_DEFAULT_COOLDOWN_SECONDS = int(DEFAULT_RETRY_AFTER)
_MIN_YEAR = 1900
_MAX_YEAR = 2100
_REPORT_CODE_LENGTH = 5
_STOCK_CODE_LENGTH = 6


class _CliArgumentParser(argparse.ArgumentParser):
    """잘못된 인자를 `SystemExit` 대신 `ValueError`로 바꾸는 파서."""

    def error(self, message: str) -> NoReturn:
        """인자 오류를 설정 오류로 처리할 수 있게 예외를 던진다."""
        raise ValueError(message)


def _build_parser() -> argparse.ArgumentParser:
    """CLI 인자 파서를 만든다."""
    parser = _CliArgumentParser(description="OpenDART PIT 재무 데이터 수집")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--codes-file", type=Path, help="6자리 종목코드 JSON 배열 파일")
    source.add_argument(
        "--codes-from-cache",
        type=Path,
        help="pkl 캐시 디렉터리(파일명이 종목코드)",
    )
    parser.add_argument("--stage", choices=_STAGES, default=_STAGE_ALL)
    parser.add_argument(
        "--start-year",
        type=int,
        default=_DEFAULT_START_YEAR,
        help=(
            "시작 사업연도(기본 2015). OpenDART 재무정보는 2015년 이후만 "
            "제공하므로 2014년 이전 값은 조회되지 않는다"
        ),
    )
    parser.add_argument("--end-year", type=int, default=_DEFAULT_END_YEAR)
    parser.add_argument("--report-codes", default=_DEFAULT_REPORT_CODES)
    parser.add_argument("--db-url")
    parser.add_argument(
        "--max-requests-per-day",
        type=int,
        default=DEFAULT_MAX_REQUESTS_PER_DAY,
    )
    parser.add_argument("--concurrency", type=int, default=_DEFAULT_CONCURRENCY)
    parser.add_argument(
        "--requests-per-second",
        type=float,
        default=DEFAULT_RATE_PER_SECOND,
        help="전역 요청 속도 상한(기본 1.0 req/s)",
    )
    parser.add_argument(
        "--jitter-max",
        type=float,
        default=DEFAULT_JITTER_MAX,
        help="호출 간 무작위 지터 최대 초(기본 0.3)",
    )
    parser.add_argument(
        "--rate-limit-cooldown",
        type=int,
        default=_DEFAULT_COOLDOWN_SECONDS,
        help="HTTP 429 이후 재개 대기 초(기본 1800)",
    )
    parser.add_argument("--limit", type=int)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--refresh-no-data", action="store_true")
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def _validate_stock_code(raw_value: object) -> str:
    """6자리 숫자 종목코드인지 검증해 문자열로 돌려준다."""
    code = str(raw_value).strip()
    if len(code) != _STOCK_CODE_LENGTH or not (code.isascii() and code.isdigit()):
        raise ValueError(f"invalid stock code: {raw_value!r}")
    return code


def load_codes_input(codes_file: Path | None, codes_from_cache: Path | None) -> list[str]:
    """JSON 파일 또는 pkl 캐시 디렉터리에서 종목코드를 읽어 정렬·중복 제거한다.

    Args:
        codes_file: 6자리 종목코드 JSON 배열 파일.
        codes_from_cache: `*.pkl` 파일명을 종목코드로 사용할 디렉터리.

    Returns:
        중복이 제거된 오름차순 종목코드 목록.

    Raises:
        ValueError: 입력이 없거나 잘못된 경우.
    """
    if (codes_file is None) == (codes_from_cache is None):
        raise ValueError("exactly one of codes_file or codes_from_cache is required")

    if codes_file is not None:
        try:
            payload: object = json.loads(codes_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"failed to read codes file: {codes_file}") from exc
        if not isinstance(payload, list):
            raise ValueError("codes file must contain a JSON array")
        codes = [_validate_stock_code(item) for item in payload]
    else:
        cache_dir = codes_from_cache
        if cache_dir is None or not cache_dir.is_dir():
            raise ValueError(f"codes cache directory not found: {cache_dir}")
        codes = [_validate_stock_code(path.stem) for path in cache_dir.glob("*.pkl")]

    unique_codes = sorted(set(codes))
    if not unique_codes:
        raise ValueError("no stock codes found in input")
    return unique_codes


def _parse_report_codes(raw_value: str) -> list[str]:
    """콤마 구분 보고서 코드를 검증해 중복 제거한 목록으로 만든다."""
    report_codes = [item.strip() for item in raw_value.split(",") if item.strip()]
    if not report_codes:
        raise ValueError("at least one report code is required")
    for code in report_codes:
        if len(code) != _REPORT_CODE_LENGTH or not (code.isascii() and code.isdigit()):
            raise ValueError(f"invalid report code: {code!r}")
    return list(dict.fromkeys(report_codes))


def _resolve_db_url(db_url: str | None) -> str:
    """인자·`DART_DB_URL`·`DB_URL` 순으로 DB URL을 결정한다."""
    resolved = db_url or os.environ.get("DART_DB_URL") or os.environ.get("DB_URL")
    if not resolved:
        raise ValueError("db_url, DART_DB_URL or DB_URL is required")
    return resolved


def _validate_options(args: argparse.Namespace) -> None:
    """연도 범위·동시성·쿼터·limit 값이 유효한지 검사한다."""
    if not (_MIN_YEAR <= args.start_year <= args.end_year <= _MAX_YEAR):
        raise ValueError("invalid year range")
    if args.concurrency < 1:
        raise ValueError("concurrency must be at least 1")
    if args.requests_per_second <= 0.0:
        raise ValueError("requests_per_second must be positive")
    if args.jitter_max < 0.0:
        raise ValueError("jitter_max must not be negative")
    if args.rate_limit_cooldown < 0:
        raise ValueError("rate_limit_cooldown must not be negative")
    if args.max_requests_per_day < 0:
        raise ValueError("max_requests_per_day must not be negative")
    if args.limit is not None and args.limit < 0:
        raise ValueError("limit must not be negative")


def _collection_states_by_key(
    collection_states: Mapping[tuple[str, int, str, str], str],
) -> dict[tuple[str, int, str], dict[str, str]]:
    """`(종목, 연도, 보고서, FS)` 상태를 `(종목, 연도, 보고서)`별로 묶는다."""
    states_by_key: dict[tuple[str, int, str], dict[str, str]] = {}
    for (stock_code, bsns_year, reprt_code, fs_div), status in collection_states.items():
        states_by_key.setdefault((stock_code, bsns_year, reprt_code), {})[fs_div] = status
    return states_by_key


def _unfinished_financial_stocks(  # noqa: PLR0913 — 상태 판정 입력 묶음
    codes: Sequence[str],
    collection_states: Mapping[tuple[str, int, str, str], str],
    *,
    years: Sequence[int],
    report_codes: Sequence[str],
    refresh: bool,
    refresh_no_data: bool,
) -> list[str]:
    """미완료 `(종목, 연도, 보고서)` 과제가 하나라도 있는 종목을 순서대로 돌려준다."""
    states_by_key = _collection_states_by_key(collection_states)
    unique_years = list(dict.fromkeys(years))
    unique_reports = list(dict.fromkeys(report_codes))
    selected: list[str] = []
    for code in dict.fromkeys(codes):
        unfinished = any(
            not task_is_complete(
                states_by_key.get((code, bsns_year, reprt_code), {}),
                refresh=refresh,
                refresh_no_data=refresh_no_data,
            )
            for bsns_year in unique_years
            for reprt_code in unique_reports
        )
        if unfinished:
            selected.append(code)
    return selected


def build_collection_plan(  # noqa: PLR0913 — 플랜 계산 입력 묶음
    *,
    codes: Sequence[str],
    corp_code_map: Mapping[str, str],
    census_states: Mapping[str, str],
    collection_states: Mapping[tuple[str, int, str, str], str],
    years: Sequence[int],
    report_codes: Sequence[str],
    stage: str,
    refresh: bool = False,
    refresh_no_data: bool = False,
    limit: int | None = None,
) -> dict[str, int]:
    """HTTP 호출 없이 단계별 예상 요청 수를 계산한다.

    `financial_requests_est`는 미완료 `(종목, 연도, 보고서)` 당 기본 1회다.
    런타임에 CFS가 비어 OFS로 폴백하면 최대 2배까지 늘어날 수 있다.
    """
    selected = list(dict.fromkeys(codes))

    census_requests = 0
    if stage in (_STAGE_CENSUS, _STAGE_ALL):
        for code in selected:
            corp_code = corp_code_map.get(code)
            state = None if corp_code is None else census_states.get(corp_code)
            if state == _STATUS_SUCCESS and not refresh:
                continue
            if state == _STATUS_NO_DATA and not refresh_no_data:
                continue
            census_requests += 1

    financial_requests = 0
    if stage in (_STAGE_FINANCIAL, _STAGE_ALL):
        candidate_codes = selected
        if limit is not None:
            candidate_codes = _unfinished_financial_stocks(
                selected,
                collection_states,
                years=years,
                report_codes=report_codes,
                refresh=refresh,
                refresh_no_data=refresh_no_data,
            )[: max(limit, 0)]
        states_by_key = _collection_states_by_key(collection_states)
        for code in candidate_codes:
            for bsns_year in dict.fromkeys(years):
                for reprt_code in dict.fromkeys(report_codes):
                    state_by_fs = states_by_key.get((code, bsns_year, reprt_code), {})
                    if task_is_complete(
                        state_by_fs,
                        refresh=refresh,
                        refresh_no_data=refresh_no_data,
                    ):
                        continue
                    financial_requests += 1

    capped_census = census_requests
    if limit is not None:
        capped_census = min(census_requests, max(limit, 0))
    return {
        "code_count": len(selected),
        "census_requests_est": capped_census,
        "financial_requests_est": financial_requests,
        "total_requests_est": capped_census + financial_requests,
    }


def _write_summary(summary: Mapping[str, object]) -> None:
    """요약 JSON 한 줄을 표준출력에 쓴다."""
    sys.stdout.write(json.dumps(summary, ensure_ascii=False) + "\n")


def _empty_summary(elapsed: float) -> dict[str, object]:
    """플랜·수집 공통 요약 필드의 기본값을 만든다."""
    return {
        "requested": 0,
        "success": 0,
        "no_data": 0,
        "errors": 0,
        "records": 0,
        "quota_used": 0,
        "elapsed": round(elapsed, 3),
    }


async def _run_plan(
    store: DartStore,
    args: argparse.Namespace,
    codes: Sequence[str],
    report_codes: Sequence[str],
    started: float,
) -> int:
    """DB 상태만 읽어 플랜을 계산하고 출력한다."""
    try:
        corp_code_map = await store.get_corp_code_map(codes)
        census_states = (
            await store.get_census_states(list(corp_code_map.values())) if corp_code_map else {}
        )
        collection_states = await store.get_collection_states(codes)
    except Exception as exc:  # DB 접속·스키마 오류를 설정 오류로 보고
        logger.error("dart plan state read failed type=%s", type(exc).__name__)
        return EXIT_CONFIG_ERROR

    plan = build_collection_plan(
        codes=codes,
        corp_code_map=corp_code_map,
        census_states=census_states,
        collection_states=collection_states,
        years=range(args.start_year, args.end_year + 1),
        report_codes=report_codes,
        stage=args.stage,
        refresh=args.refresh,
        refresh_no_data=args.refresh_no_data,
        limit=args.limit,
    )
    summary = _empty_summary(time.monotonic() - started)
    summary.update(plan)
    _write_summary(summary)
    return EXIT_OK


async def _run_collection(  # noqa: PLR0912, PLR0913 — 수집 실행 입력 묶음
    store: DartStore,
    args: argparse.Namespace,
    codes: Sequence[str],
    report_codes: Sequence[str],
    client: OpenDartClient,
    started: float,
) -> int:
    """Census와 financial 수집을 순서대로 실행하고 종료 코드를 돌려준다."""
    census_stats = CensusStats(0, 0, 0, 0, 0, 0, False)
    financial_stats = FinancialStats(0, 0, 0, 0, 0, 0, 0, False)
    sync_error = False
    financial_ran = False

    try:
        corp_code_map = await store.get_corp_code_map(codes)
    except Exception as exc:  # 초기 DB 접속·스키마 오류는 설정 오류
        logger.error("dart initial state read failed type=%s", type(exc).__name__)
        return EXIT_CONFIG_ERROR
    needs_sync = args.refresh or any(code not in corp_code_map for code in codes)
    if needs_sync:
        try:
            synced = await sync_corp_codes(store, client, dry_run=args.dry_run)
        except DartRateLimitError:
            raise
        except Exception as exc:  # 네트워크·파싱 오류는 기존 매핑으로 계속 진행
            sync_error = True
            logger.warning("dart corp code sync failed type=%s", type(exc).__name__)
        else:
            corp_code_map = {code: synced[code] for code in codes if code in synced}

    collect_codes = list(codes)
    if sync_error:
        # 동기화 실패 시 미매핑 종목을 financial 단계에 넘기면 영구
        # `no_corp_code` 상태가 기록되므로, 매핑된 종목만 수집한다.
        collect_codes = [code for code in collect_codes if code in corp_code_map]
        if len(collect_codes) != len(codes):
            logger.warning(
                "dart sync failed; collecting mapped codes only mapped=%d requested=%d",
                len(collect_codes),
                len(codes),
            )

    # dry_run 일일 쿼터는 DB 대신 단일 메모리 예산으로 census·financial이 공유한다.
    dry_run_budget: dict[str, int] = {"count": 0}

    if args.stage in (_STAGE_CENSUS, _STAGE_ALL):
        corp_codes = list(
            dict.fromkeys(corp_code_map[code] for code in collect_codes if code in corp_code_map)
        )
        census_stats = await run_census(
            store,
            corp_codes=corp_codes,
            start_year=args.start_year,
            end_year=args.end_year,
            fetch_page=client.fetch_list_page,
            concurrency=args.concurrency,
            max_requests=args.max_requests_per_day,
            refresh=args.refresh,
            refresh_no_data=args.refresh_no_data,
            limit=args.limit,
            dry_run=args.dry_run,
            dry_run_counter=dry_run_budget if args.dry_run else None,
        )

    skip_financial = args.stage == _STAGE_ALL and census_stats.quota_exhausted
    if skip_financial:
        logger.warning("dart financial stage skipped because census exhausted quota")

    if args.stage in (_STAGE_FINANCIAL, _STAGE_ALL) and not skip_financial:
        financial_codes = collect_codes
        if args.limit is not None:
            collection_states = await store.get_collection_states(collect_codes)
            financial_codes = _unfinished_financial_stocks(
                collect_codes,
                collection_states,
                years=range(args.start_year, args.end_year + 1),
                report_codes=report_codes,
                refresh=args.refresh,
                refresh_no_data=args.refresh_no_data,
            )[: max(args.limit, 0)]
        financial_stats = await run_financial_collection(
            store,
            stock_codes=financial_codes,
            corp_code_map=corp_code_map,
            years=range(args.start_year, args.end_year + 1),
            report_codes=report_codes,
            fetch_fnltt=client.fetch_fnltt_all,
            concurrency=args.concurrency,
            max_requests=args.max_requests_per_day,
            refresh=args.refresh,
            refresh_no_data=args.refresh_no_data,
            limit=None,
            dry_run=args.dry_run,
            dry_run_counter=dry_run_budget if args.dry_run else None,
        )
        financial_ran = True

    errors = (
        census_stats.errors
        + financial_stats.errors
        + financial_stats.no_corp_code
        + (1 if sync_error else 0)
    )
    quota_used = financial_stats.quota_used if financial_ran else census_stats.quota_used
    summary = _empty_summary(time.monotonic() - started)
    summary.update(
        {
            "requested": census_stats.requested + financial_stats.requested,
            "success": census_stats.success + financial_stats.success,
            "no_data": census_stats.no_data + financial_stats.no_data,
            "errors": errors,
            "records": census_stats.events_upserted + financial_stats.records,
            "quota_used": quota_used,
        }
    )
    _write_summary(summary)

    if census_stats.quota_exhausted or financial_stats.quota_exhausted:
        return EXIT_QUOTA_EXCEEDED
    if errors > 0:
        return EXIT_PARTIAL_ERROR
    return EXIT_OK


async def run_collect_cli(  # noqa: PLR0911, PLR0912, PLR0915 — 종료 코드 경로
    argv: Sequence[str] | None = None,
    *,
    client_factory: Callable[[str], OpenDartClient] | None = None,
) -> int:
    """CLI 인자를 해석해 수집을 실행하고 종료 코드를 돌려준다.

    Args:
        argv: `argparse` 인자 목록. `None`이면 `sys.argv[1:]`을 사용한다.
        client_factory: API 키로 클라이언트를 만드는 팩토리(테스트 주입용).
    """
    started = time.monotonic()
    try:
        args = _build_parser().parse_args(argv)
        codes = load_codes_input(args.codes_file, args.codes_from_cache)
        report_codes = _parse_report_codes(args.report_codes)
        _validate_options(args)
        db_url = _resolve_db_url(args.db_url)
    except ValueError as exc:
        logger.error("dart cli config error: %s", exc)
        return EXIT_CONFIG_ERROR

    api_key: str | None = None
    if not args.plan:
        try:
            api_key = require_dart_api_key()
        except RuntimeError as exc:
            logger.error("dart cli config error: %s", exc)
            return EXIT_CONFIG_ERROR

    try:
        engine = make_dart_engine(db_url)
        store = DartStore(engine, schema=infer_schema(db_url))
    except Exception as exc:  # 잘못된 DB URL·미지원 방언 등 초기화 실패
        logger.error("dart collect engine init failed type=%s", type(exc).__name__)
        return EXIT_CONFIG_ERROR

    try:
        if args.plan:
            return await _run_plan(store, args, codes, report_codes, started)
        if api_key is None:
            logger.error("dart cli config error: DART_API_KEY is required")
            return EXIT_CONFIG_ERROR

        try:
            cooldown_until = await store.get_cooldown_until()
        except Exception as exc:  # DB/schema error while reading cooldown
            logger.error("dart cooldown read failed type=%s", type(exc).__name__)
            return EXIT_CONFIG_ERROR
        now = datetime.now(UTC)
        if cooldown_until is not None and cooldown_until > now:
            summary = _empty_summary(time.monotonic() - started)
            summary["cooldown_until"] = cooldown_until.isoformat()
            _write_summary(summary)
            logger.warning("dart cooldown active until=%s", cooldown_until.isoformat())
            return EXIT_QUOTA_EXCEEDED

        if client_factory is not None:
            client = client_factory(api_key)
        else:
            limiter = AsyncRateLimiter(
                rate_per_sec=args.requests_per_second,
                jitter_max=args.jitter_max,
            )
            client = OpenDartClient(api_key, rate_limiter=limiter)
        async with client as active_client:
            return await _run_collection(
                store,
                args,
                codes,
                report_codes,
                active_client,
                started,
            )
    except DartRateLimitError as exc:
        wait_seconds = exc.retry_after if exc.retry_after > 0 else args.rate_limit_cooldown
        until = datetime.now(UTC) + timedelta(seconds=wait_seconds)
        try:
            await store.set_cooldown_until(until)
        except Exception as save_exc:
            logger.error("dart cooldown save failed type=%s", type(save_exc).__name__)
        summary = _empty_summary(time.monotonic() - started)
        summary["errors"] = 1
        summary["cooldown_until"] = until.isoformat()
        _write_summary(summary)
        logger.warning(
            "dart rate limited; cooldown_until=%s wait=%.0fs",
            until.isoformat(),
            wait_seconds,
        )
        return EXIT_QUOTA_EXCEEDED
    except Exception as exc:  # DB·네트워크 예외를 요약 종료 코드로 변환
        logger.error("dart collection failed type=%s", type(exc).__name__)
        summary = _empty_summary(time.monotonic() - started)
        summary["errors"] = 1
        _write_summary(summary)
        return EXIT_PARTIAL_ERROR
    finally:
        await engine.dispose()


def main() -> None:
    """스크립트 진입점."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    raise SystemExit(asyncio.run(run_collect_cli()))


if __name__ == "__main__":
    main()
