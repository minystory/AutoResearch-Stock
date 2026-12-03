"""as-filed Phase 1.5 원문 문서 수집·대상 산정.

Phase 1 Census의 `filing_event`에서 **실질 정정(`[기재정정]`)이 발생한
연간 공시 그룹**만 골라, 그 그룹의 최초 접수번호(원공시)를 as-filed
대상으로 삼는다. 원문 ZIP은 `document.xml`로 내려받아 해시와 상태를
`dart.asfiled_document`에 남긴다. 파싱(`asfiled_metric`)은 다음 단계다.
"""

from __future__ import annotations

import hashlib
import logging
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

from src.dart.collector import (
    DartApiError,
    DartNoDataError,
    DartQuotaApiError,
    OpenDartClient,
)
from src.dart.dart_xml import parse_dart_document_zip, scale_with_reference
from src.dart.rate_limit import DartRateLimitError
from src.dart.store import (
    AnnualFilingEvent,
    AsFiledDocumentInput,
    DartStore,
    QuotaExceededError,
)
from src.dart.xbrl import parse_xbrl_zip

logger = logging.getLogger("autoresearchstock.dart")

SUBSTANTIVE_PREFIX = "[기재정정]"


@dataclass(frozen=True, slots=True)
class AsFiledTarget:
    """as-filed 원문을 받아야 할 원공시 한 건."""

    rcept_no: str
    corp_code: str
    stock_code: str | None
    bsns_year: int
    reprt_code: str
    rcept_dt: date
    correction_count: int


@dataclass(frozen=True, slots=True)
class AsFiledStats:
    """as-filed 문서 수집 실행 요약."""

    requested: int
    success: int
    no_data: int
    errors: int
    skipped: int
    quota_used: int
    bytes_saved: int
    quota_exhausted: bool


def build_asfiled_targets(events: Sequence[AnnualFilingEvent]) -> list[AsFiledTarget]:
    """실질 정정이 있는 연간 그룹의 원공시를 as-filed 대상으로 뽑는다.

    그룹 키는 `(corp_code, bsns_year, reprt_code)`이며, 원공시는
    `(rcept_dt, rcept_no)`가 가장 이른 이벤트다.
    """
    grouped: dict[tuple[str, int, str], list[AnnualFilingEvent]] = defaultdict(list)
    for event in events:
        grouped[(event.corp_code, event.bsns_year, event.reprt_code)].append(event)

    targets: list[AsFiledTarget] = []
    for (corp_code, bsns_year, reprt_code), group in grouped.items():
        has_substantive = any(
            (event.report_nm or "").startswith(SUBSTANTIVE_PREFIX) for event in group
        )
        if not has_substantive:
            continue
        ordered = sorted(group, key=lambda event: (event.rcept_dt, event.rcept_no))
        original = ordered[0]
        stock_code = next(
            (event.stock_code for event in ordered if event.stock_code is not None),
            None,
        )
        targets.append(
            AsFiledTarget(
                rcept_no=original.rcept_no,
                corp_code=corp_code,
                stock_code=stock_code,
                bsns_year=bsns_year,
                reprt_code=reprt_code,
                rcept_dt=original.rcept_dt,
                correction_count=sum(1 for event in ordered if event.is_correction),
            )
        )
    return sorted(targets, key=lambda target: (target.rcept_dt, target.rcept_no))


async def load_asfiled_targets(
    store: DartStore,
    *,
    start_year: int,
    end_year: int,
    reprt_code: str,
) -> list[AsFiledTarget]:
    """DB 이벤트에서 as-filed 대상 목록을 만든다."""
    events = await store.get_annual_filing_events(
        start_year=start_year,
        end_year=end_year,
        reprt_code=reprt_code,
    )
    return build_asfiled_targets(events)


def _document_input(
    target: AsFiledTarget,
    status: str,
    *,
    zip_bytes: bytes | None = None,
    source_url: str | None = None,
    last_error: str | None = None,
) -> AsFiledDocumentInput:
    """대상과 상태로 `asfiled_document` 입력을 만든다."""
    return AsFiledDocumentInput(
        rcept_no=target.rcept_no,
        corp_code=target.corp_code,
        stock_code=target.stock_code,
        bsns_year=target.bsns_year,
        reprt_code=target.reprt_code,
        rcept_dt=target.rcept_dt,
        correction_count=target.correction_count,
        status=status,
        zip_sha256=None if zip_bytes is None else hashlib.sha256(zip_bytes).hexdigest(),
        zip_bytes=None if zip_bytes is None else len(zip_bytes),
        source_url=source_url,
        last_error=last_error,
    )


async def _scale_doc_metrics(
    store: DartStore,
    target: AsFiledTarget,
    metrics: Sequence[Any],
) -> list[Any]:
    """문서 폴백 지표를 restated 자릿수에 맞춰 보정한다."""
    scaled: list[Any] = []
    for metric in metrics:
        reference = None
        if target.stock_code is not None:
            reference = await store.get_restated_metric(
                target.stock_code,
                target.bsns_year,
                target.reprt_code,
                metric.fs_div,
            )
        scaled.append(scale_with_reference(metric, reference) if reference else metric)
    return scaled


async def _store_success(  # noqa: PLR0913 — 저장 입력 묶음
    store: DartStore,
    target: AsFiledTarget,
    zip_bytes: bytes,
    source_url: str,
    metrics: Sequence[Any],
    raw_dir: Path | None,
) -> int:
    """성공 문서·지표를 저장하고 보관한 원문 바이트 수를 돌려준다."""
    if raw_dir is not None:
        raw_dir.mkdir(parents=True, exist_ok=True)
        (raw_dir / f"{target.rcept_no}.zip").write_bytes(zip_bytes)
    await store.upsert_asfiled_document(
        _document_input(target, "success", zip_bytes=zip_bytes, source_url=source_url)
    )
    for metric in metrics:
        await store.upsert_asfiled_metric(replace(metric, rcept_no=target.rcept_no))
    return len(zip_bytes) if raw_dir is not None else 0


async def collect_asfiled_documents(  # noqa: PLR0913, PLR0915 — 수집 정책 입력 묶음
    store: DartStore,
    client: OpenDartClient,
    targets: Sequence[AsFiledTarget],
    *,
    call_date: date,
    max_requests: int,
    limit: int | None = None,
    refresh: bool = False,
    dry_run: bool = False,
    raw_dir: Path | None = None,
) -> AsFiledStats:
    """원공시 `fnlttXbrl.xml` ZIP을 내려받아 파싱·저장한다.

    `raw_dir`이 주어지면 ZIP 원본도 그 경로에 보관한다. `dry_run`은
    쿼터를 쓰지 않고 대상 수만 센다.
    """
    statuses = await store.get_asfiled_document_statuses([target.rcept_no for target in targets])
    selected = [
        target
        for target in targets
        if refresh or statuses.get(target.rcept_no) not in {"success", "no_data"}
    ]
    if limit is not None:
        selected = selected[: max(limit, 0)]

    success = 0
    no_data = 0
    errors = 0
    skipped = 0
    bytes_saved = 0
    quota_exhausted = False

    for target in selected:
        if dry_run:
            skipped += 1
            continue
        try:
            await store.consume_quota(call_date, max_requests=max_requests)
        except QuotaExceededError:
            quota_exhausted = True
            break
        zip_bytes = b""
        source_url = ""
        metrics: list[Any] = []
        try:
            zip_bytes, source_url = await client.fetch_xbrl_zip(target.rcept_no, target.reprt_code)
            metrics = list(parse_xbrl_zip(zip_bytes))
        except DartNoDataError:
            # XBRL이 없으면 원문 XML 요약재무정보 표로 폴백한다.
            try:
                zip_bytes, source_url = await client.fetch_document_zip(target.rcept_no)
                metrics = await _scale_doc_metrics(
                    store,
                    target,
                    parse_dart_document_zip(zip_bytes, rcept_no=target.rcept_no),
                )
            except DartNoDataError:
                no_data += 1
                await store.upsert_asfiled_document(_document_input(target, "no_data"))
                continue
            except DartApiError as exc:
                errors += 1
                logger.warning(
                    "as-filed document failed rcept_no=%s type=%s",
                    target.rcept_no,
                    exc.status,
                )
                await store.upsert_asfiled_document(
                    _document_input(target, "error", last_error=exc.status)
                )
                continue
            except ValueError:
                no_data += 1
                await store.upsert_asfiled_document(_document_input(target, "no_data"))
                continue
        except DartQuotaApiError:
            quota_exhausted = True
            break
        except DartRateLimitError:
            raise
        except DartApiError as exc:
            errors += 1
            logger.warning(
                "as-filed document failed rcept_no=%s type=%s",
                target.rcept_no,
                exc.status,
            )
            await store.upsert_asfiled_document(
                _document_input(target, "error", last_error=exc.status)
            )
            continue
        except ValueError:
            errors += 1
            logger.warning("as-filed xbrl parse failed rcept_no=%s", target.rcept_no)
            await store.upsert_asfiled_document(
                _document_input(target, "error", last_error="parse_error")
            )
            continue

        bytes_saved += await _store_success(
            store,
            target,
            zip_bytes,
            source_url,
            metrics,
            raw_dir,
        )
        success += 1

    return AsFiledStats(
        requested=len(selected),
        success=success,
        no_data=no_data,
        errors=errors,
        skipped=skipped,
        quota_used=await store.get_quota_used(call_date),
        bytes_saved=bytes_saved,
        quota_exhausted=quota_exhausted,
    )
