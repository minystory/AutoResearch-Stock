"""OpenDART `list.json` 정정 Census 수집기.

기업별 정기공시 목록을 페이지 단위로 조회해 `dart.filing_event`에 멱등
upsert하고, 동일 `(corp_code, bsns_year, reprt_code)` 체인의 직전
접수번호를 `supersedes_rcept_no`로 연결한다.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any

from src.dart.rate_limit import DartRateLimitError
from src.dart.store import (
    DEFAULT_MAX_REQUESTS_PER_DAY,
    DartStore,
    FilingEventInput,
    QuotaExceededError,
)

logger = logging.getLogger("autoresearchstock.dart")

_STATUS_SUCCESS = "success"
_STATUS_NO_DATA = "no_data"
_STATUS_ERROR = "error"
_STATUS_QUOTA_EXHAUSTED = "quota_exhausted"

_REPORT_CODE_ANNUAL = "11011"
_REPORT_CODE_HALF = "11012"
_REPORT_CODE_Q1 = "11013"
_REPORT_CODE_Q3 = "11014"

_REPORT_PERIOD_RE = re.compile(r"\((\d{4})\.(\d{2})\)")
_RCEPT_NO_RE = re.compile(r"\d{14}")

# OpenDART 일일 쿼터는 한국 시간 자정에 초기화된다.
_KST = timezone(timedelta(hours=9))

PageFetcher = Callable[[str, str, str, int], Awaitable[tuple[Mapping[str, Any], str, str]]]


@dataclass(frozen=True, slots=True)
class CensusStats:
    """Census 실행 요약."""

    requested: int
    success: int
    no_data: int
    errors: int
    events_upserted: int
    quota_used: int
    quota_exhausted: bool


def _today_kst() -> date:
    """한국 시간 기준 오늘 날짜를 돌려준다(쿼터 기준일)."""
    return datetime.now(tz=_KST).date()


def parse_report_meta(report_nm: str, rcept_dt: date) -> tuple[int | None, str | None]:
    """보고서명에서 사업연도와 `reprt_code`를 추출한다.

    Args:
        report_nm: OpenDART `report_nm` 값.
        rcept_dt: 접수일. 현재 보고서명 파싱에는 쓰지 않지만 호출 계약을 유지한다.

    Returns:
        `(bsns_year, reprt_code)`. 표준 보고서명이 아니면 `(None, None)`.
    """
    del rcept_dt
    match = _REPORT_PERIOD_RE.search(report_nm)
    if match is None:
        return None, None
    bsns_year = int(match.group(1))
    month = match.group(2)
    if "사업보고서" in report_nm:
        return bsns_year, _REPORT_CODE_ANNUAL
    if "반기보고서" in report_nm:
        return bsns_year, _REPORT_CODE_HALF
    if "분기보고서" in report_nm:
        if month == "03":
            return bsns_year, _REPORT_CODE_Q1
        if month == "09":
            return bsns_year, _REPORT_CODE_Q3
    return None, None


def parse_list_items(
    items: Sequence[Mapping[str, Any]], *, raw_sha256: str, source_url: str
) -> list[FilingEventInput]:
    """`list.json`의 `list` 항목을 검증해 `FilingEventInput`으로 변환한다.

    `rcept_no`가 14자리 숫자가 아니거나 접수일을 만들 수 없는 항목은
    조용히 제외한다. 호출자는 원본 항목 수와 변환 결과 수를 비교해 오류를
    판정한다.
    """
    events: list[FilingEventInput] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        rcept_no = str(item.get("rcept_no") or "").strip()
        if _RCEPT_NO_RE.fullmatch(rcept_no) is None:
            continue
        try:
            rcept_dt = date(int(rcept_no[0:4]), int(rcept_no[4:6]), int(rcept_no[6:8]))
        except ValueError:
            continue
        corp_code = str(item.get("corp_code") or "").strip()
        if not corp_code:
            continue
        stock_code: str | None = str(item.get("stock_code") or "").strip() or None
        report_nm: str | None = str(item.get("report_nm") or "").strip() or None
        bsns_year, reprt_code = parse_report_meta(report_nm or "", rcept_dt)
        events.append(
            FilingEventInput(
                rcept_no=rcept_no,
                corp_code=corp_code,
                stock_code=stock_code,
                rcept_dt=rcept_dt,
                bsns_year=bsns_year,
                reprt_code=reprt_code,
                report_nm=report_nm,
                is_correction=False,
                supersedes_rcept_no=None,
                raw_sha256=raw_sha256,
                source_url=source_url,
            )
        )
    return events


def link_event_corrections(events: Sequence[FilingEventInput]) -> list[FilingEventInput]:
    """동일 보고서 체인의 직전 이벤트를 `supersedes_rcept_no`로 연결한다.

    동일 `(corp_code, bsns_year, reprt_code)` 그룹을 `(rcept_dt, rcept_no)`
    순으로 정렬한다. 직전 이벤트가 있으면 정정으로 표시하고, 첫 이벤트는
    `report_nm`의 "정정" 표기를 보조 신호로 사용한다.
    """
    grouped: dict[tuple[str, int, str], list[int]] = {}
    for index, event in enumerate(events):
        if event.bsns_year is None or event.reprt_code is None:
            continue
        key = (event.corp_code, event.bsns_year, event.reprt_code)
        grouped.setdefault(key, []).append(index)

    linked = list(events)
    for indexes in grouped.values():
        ordered = sorted(
            indexes,
            key=lambda index: (events[index].rcept_dt, events[index].rcept_no),
        )
        previous_rcept_no: str | None = None
        for position, index in enumerate(ordered):
            event = events[index]
            if position > 0:
                linked[index] = replace(
                    event,
                    is_correction=True,
                    supersedes_rcept_no=previous_rcept_no,
                )
            elif "정정" in (event.report_nm or ""):
                linked[index] = replace(
                    event,
                    is_correction=True,
                    supersedes_rcept_no=None,
                )
            previous_rcept_no = event.rcept_no

    for index, event in enumerate(events):
        if (event.bsns_year is None or event.reprt_code is None) and "정정" in (
            event.report_nm or ""
        ):
            linked[index] = replace(
                event,
                is_correction=True,
                supersedes_rcept_no=None,
            )
    return linked


def _error_message(payload: Mapping[str, Any], status: str) -> str:
    """OpenDART 오류 응답에서 `last_error`용 메시지를 만든다."""
    message = str(payload.get("message") or "").strip()
    if message:
        return f"OpenDART status {status}: {message}"[:500]
    return f"OpenDART status {status}"[:500]


async def _record_state(  # noqa: PLR0913 — 내부 상태 기록 인자 묶음
    store: DartStore,
    corp_code: str,
    status: str,
    *,
    pages_fetched: int,
    dry_run: bool,
    last_error: str | None = None,
) -> None:
    """`dry_run`이 아닐 때만 `census_state`를 갱신한다."""
    if dry_run:
        return
    await store.upsert_census_state(
        corp_code,
        status,
        pages_fetched=pages_fetched,
        last_error=last_error,
    )


async def _fail(  # noqa: PLR0913 — 오류 상태 기록 인자 묶음
    store: DartStore,
    corp_code: str,
    *,
    pages_fetched: int,
    dry_run: bool,
    message: str,
    page_no: int,
    log_message: str,
) -> tuple[str, int, int]:
    """오류 상태를 기록하고 `collect_census_for_corp`의 오류 결과를 만든다."""
    await _record_state(
        store,
        corp_code,
        _STATUS_ERROR,
        pages_fetched=pages_fetched,
        dry_run=dry_run,
        last_error=message,
    )
    logger.warning("%s corp=%s page=%d", log_message, corp_code, page_no)
    return _STATUS_ERROR, pages_fetched, 0


async def collect_census_for_corp(  # noqa: PLR0911, PLR0912, PLR0913, PLR0915
    store: DartStore,
    *,
    corp_code: str,
    bgn_de: str,
    end_de: str,
    fetch_page: PageFetcher,
    max_requests: int = DEFAULT_MAX_REQUESTS_PER_DAY,
    call_date: date | None = None,
    dry_run: bool = False,
    dry_run_counter: dict[str, int] | None = None,
) -> tuple[str, int, int]:
    """한 기업의 `list.json` 전체 페이지를 수집한다.

    모든 페이지가 성공한 뒤에만 이벤트와 `census_state`를 기록하므로,
    중간 오류 시 부분 이벤트가 남지 않는다. `dry_run=True`이면 쿼터 소비와
    모든 DB 쓰기를 생략하고, `dry_run_counter`가 주어지면 페이지 호출마다
    메모리 카운터로 `max_requests`를 강제한다.

    Returns:
        `(status, pages_fetched, events_written)`. `status`는 `success`,
        `no_data`, `error`, `quota_exhausted` 중 하나다.
    """
    quota_date = call_date or _today_kst()
    pages_fetched = 0
    page_no = 1
    total_page = 1
    events: list[FilingEventInput] = []
    seen_rcept_nos: set[str] = set()

    while page_no <= total_page:
        if not dry_run:
            try:
                await store.consume_quota(quota_date, max_requests=max_requests)
            except QuotaExceededError:
                logger.warning("census quota exhausted before corp=%s page=%d", corp_code, page_no)
                return _STATUS_QUOTA_EXHAUSTED, pages_fetched, 0
        elif dry_run_counter is not None:
            if dry_run_counter["count"] >= max_requests:
                logger.warning(
                    "census dry-run request cap reached corp=%s page=%d",
                    corp_code,
                    page_no,
                )
                return _STATUS_QUOTA_EXHAUSTED, pages_fetched, 0
            dry_run_counter["count"] += 1

        try:
            payload, raw_sha256, source_url = await fetch_page(corp_code, bgn_de, end_de, page_no)
        except DartRateLimitError:
            raise
        except QuotaExceededError:
            logger.warning("census quota exhausted at corp=%s page=%d", corp_code, page_no)
            return _STATUS_QUOTA_EXHAUSTED, pages_fetched, 0
        except Exception as exc:
            message = f"{type(exc).__name__} while fetching page {page_no}"
            return await _fail(
                store,
                corp_code,
                pages_fetched=pages_fetched,
                dry_run=dry_run,
                message=message,
                page_no=page_no,
                log_message=f"census fetch failed type={type(exc).__name__}",
            )

        pages_fetched += 1
        payload_status = str(payload.get("status") or "")

        if payload_status == "020":
            logger.warning("census OpenDART quota status at corp=%s page=%d", corp_code, page_no)
            return _STATUS_QUOTA_EXHAUSTED, pages_fetched, 0

        if payload_status == "013":
            if page_no > 1:
                # 앞 페이지에서 데이터를 받았는데 다음 페이지가 013이면
                # 페이지 불일치다. no_data로 덮어쓰면 앞 페이지 이벤트가
                # 사라지므로 오류로 기록한다.
                return await _fail(
                    store,
                    corp_code,
                    pages_fetched=pages_fetched,
                    dry_run=dry_run,
                    message=f"status 013 on page {page_no} after earlier pages",
                    page_no=page_no,
                    log_message="census pagination inconsistency",
                )
            await _record_state(
                store,
                corp_code,
                _STATUS_NO_DATA,
                pages_fetched=pages_fetched,
                dry_run=dry_run,
            )
            return _STATUS_NO_DATA, pages_fetched, 0

        if payload_status != "000":
            message = _error_message(payload, payload_status or "unknown")
            return await _fail(
                store,
                corp_code,
                pages_fetched=pages_fetched,
                dry_run=dry_run,
                message=message,
                page_no=page_no,
                log_message=f"census OpenDART error status={payload_status or 'unknown'}",
            )

        raw_items = payload.get("list")
        if raw_items is None:
            raw_items = []
        if not isinstance(raw_items, list):
            return await _fail(
                store,
                corp_code,
                pages_fetched=pages_fetched,
                dry_run=dry_run,
                message=f"invalid list payload on page {page_no}",
                page_no=page_no,
                log_message="census invalid list payload",
            )

        if page_no == 1 and not raw_items:
            await _record_state(
                store,
                corp_code,
                _STATUS_NO_DATA,
                pages_fetched=pages_fetched,
                dry_run=dry_run,
            )
            return _STATUS_NO_DATA, pages_fetched, 0

        page_events = parse_list_items(raw_items, raw_sha256=raw_sha256, source_url=source_url)
        if len(page_events) != len(raw_items):
            return await _fail(
                store,
                corp_code,
                pages_fetched=pages_fetched,
                dry_run=dry_run,
                message=f"invalid filing event rows on page {page_no}",
                page_no=page_no,
                log_message="census invalid event rows",
            )

        for event in page_events:
            if event.rcept_no in seen_rcept_nos:
                continue
            seen_rcept_nos.add(event.rcept_no)
            events.append(event)

        try:
            total_page = int(payload.get("total_page", 1))
        except (TypeError, ValueError):
            total_page = 0
        if total_page < 1:
            return await _fail(
                store,
                corp_code,
                pages_fetched=pages_fetched,
                dry_run=dry_run,
                message=f"invalid total_page on page {page_no}",
                page_no=page_no,
                log_message="census invalid total_page",
            )

        page_no += 1

    linked = link_event_corrections(events)
    if dry_run:
        return _STATUS_SUCCESS, pages_fetched, len(linked)

    written = await store.upsert_filing_events(linked)
    await store.upsert_census_state(corp_code, _STATUS_SUCCESS, pages_fetched=pages_fetched)
    return _STATUS_SUCCESS, pages_fetched, written


async def run_census(  # noqa: PLR0913, PLR0915
    store: DartStore,
    *,
    corp_codes: Sequence[str],
    start_year: int,
    end_year: int,
    fetch_page: PageFetcher,
    concurrency: int = 4,
    max_requests: int = DEFAULT_MAX_REQUESTS_PER_DAY,
    refresh: bool = False,
    refresh_no_data: bool = False,
    limit: int | None = None,
    dry_run: bool = False,
    dry_run_counter: dict[str, int] | None = None,
    jitter_range: tuple[float, float] = (0.15, 0.30),
) -> CensusStats:
    """여러 기업의 정정 Census를 동시성·일일 쿼터 한도 안에서 수행한다."""
    bgn_de = f"{start_year}0101"
    end_de = f"{end_year + 1}1231"
    call_date = _today_kst()

    existing = await store.get_census_states(corp_codes)
    selected: list[str] = []
    for corp_code in dict.fromkeys(corp_codes):
        state = existing.get(corp_code)
        if state == _STATUS_SUCCESS and not refresh:
            continue
        if state == _STATUS_NO_DATA and not refresh_no_data:
            continue
        selected.append(corp_code)
    if limit is not None:
        selected = selected[: max(limit, 0)]

    requested = len(selected)
    if requested == 0:
        quota_used = 0 if dry_run else await store.get_quota_used(call_date)
        return CensusStats(
            requested=0,
            success=0,
            no_data=0,
            errors=0,
            events_upserted=0,
            quota_used=quota_used,
            quota_exhausted=False,
        )

    semaphore = asyncio.Semaphore(max(1, concurrency))
    stop_event = asyncio.Event()
    jitter_low, jitter_high = jitter_range
    # dry_run은 DB 쿼터 테이블을 쓰지 않으므로 일일 한도를 메모리로 강제한다.
    # CLI가 financial 단계와 공유하는 예산을 주지 않으면 로컬 예산을 만든다.
    dry_run_budget = dry_run_counter if dry_run_counter is not None else {"count": 0}

    async def _run_one(corp_code: str) -> tuple[str, int, int] | None:
        async with semaphore:
            if stop_event.is_set():
                return None
            if jitter_high > 0:
                await asyncio.sleep(random.uniform(max(0.0, jitter_low), jitter_high))
            if stop_event.is_set():
                return None
            try:
                result = await collect_census_for_corp(
                    store,
                    corp_code=corp_code,
                    bgn_de=bgn_de,
                    end_de=end_de,
                    fetch_page=fetch_page,
                    max_requests=max_requests,
                    call_date=call_date,
                    dry_run=dry_run,
                    dry_run_counter=dry_run_budget if dry_run else None,
                )
            except DartRateLimitError:
                raise
            except QuotaExceededError:
                stop_event.set()
                return _STATUS_QUOTA_EXHAUSTED, 0, 0
            except Exception as exc:
                logger.warning("census corp failed corp=%s type=%s", corp_code, type(exc).__name__)
                return _STATUS_ERROR, 0, 0
            if result[0] == _STATUS_QUOTA_EXHAUSTED:
                stop_event.set()
            return result

    results = await asyncio.gather(*(_run_one(corp_code) for corp_code in selected))

    success = 0
    no_data = 0
    errors = 0
    events_upserted = 0
    quota_exhausted = False
    for outcome in results:
        if outcome is None:
            continue
        status, _pages_fetched, events_written = outcome
        if status == _STATUS_SUCCESS:
            success += 1
            events_upserted += events_written
        elif status == _STATUS_NO_DATA:
            no_data += 1
        elif status == _STATUS_QUOTA_EXHAUSTED:
            quota_exhausted = True
        else:
            errors += 1

    quota_used = 0 if dry_run else await store.get_quota_used(call_date)
    return CensusStats(
        requested=requested,
        success=success,
        no_data=no_data,
        errors=errors,
        events_upserted=events_upserted,
        quota_used=quota_used,
        quota_exhausted=quota_exhausted,
    )
