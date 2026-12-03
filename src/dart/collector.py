"""OpenDART HTTP 클라이언트와 `fnlttSinglAcntAll` financial 수집기.

HTTP 계층은 재시도·쿼터 상태(`status=020`)를 담당하고, 파싱 어댑터는
`src.collector.dart_pit`의 검증된 파서를 재사용한다. 수집 오케스트레이터는
CFS → OFS 폴백, `collection_state` 재개, 일일 쿼터를 관리한다.
API 키는 요청에만 사용하며 로그·예외·`source_url`에는 남기지 않는다.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import random
import re
import zipfile
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from types import TracebackType
from typing import Any, Self
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from xml.etree import ElementTree

import httpx

from src.collector.dart_pit import (
    EQUITY_IDS,
    EQUITY_NAMES,
    LIABILITY_IDS,
    LIABILITY_NAMES,
    _find_amount,
    parse_fnltt_rows,
)
from src.dart.rate_limit import (
    DEFAULT_RETRY_AFTER,
    AsyncRateLimiter,
    DartRateLimitError,
)
from src.dart.store import (
    DEFAULT_MAX_REQUESTS_PER_DAY,
    CorpCodeInput,
    DartStore,
    FilingInput,
    MetricInput,
    QuotaExceededError,
)

logger = logging.getLogger("autoresearchstock.dart")

OPENDART_BASE_URL = "https://opendart.fss.or.kr/api"

_STATUS_SUCCESS = "success"
_STATUS_NO_DATA = "no_data"
_STATUS_ERROR = "error"
_STATUS_NO_CORP_CODE = "no_corp_code"
_STATUS_QUOTA_EXHAUSTED = "quota_exhausted"

_RCEPT_NO_RE = re.compile(r"[0-9]{14}")
_DATE_TOKEN_LENGTH = 8
_KST = timezone(timedelta(hours=9))

_HTTP_BAD_REQUEST = 400
_HTTP_TOO_MANY_REQUESTS = 429
_HTTP_SERVER_ERROR_MIN = 500
_HTTP_SERVER_ERROR_MAX = 600

FnlttFetcher = Callable[[str, int, str, str], Awaitable[tuple[Mapping[str, Any], str, str]]]


def _retry_after_seconds(value: str | None) -> float:
    """`Retry-After` 헤더의 초 값을 읽고, 없거나 형식이 다르면 기본값을 쓴다."""
    if not value:
        return DEFAULT_RETRY_AFTER
    try:
        return max(0.0, float(value.strip()))
    except ValueError:
        return DEFAULT_RETRY_AFTER


class DartApiError(RuntimeError):
    """OpenDART 응답이 정상 계약을 벗어났을 때 발생한다."""

    def __init__(self, status: str, message: str) -> None:
        """상태 코드와 사용자용 메시지를 보존한다."""
        super().__init__(message)
        self.status = status
        self.message = message


class DartQuotaApiError(DartApiError):
    """OpenDART가 `status=020`(요청 제한 초과)을 반환했을 때 발생한다."""


class DartNoDataError(DartApiError):
    """OpenDART가 `status=013`(자료 없음)을 반환했을 때 발생한다."""


@dataclass(frozen=True, slots=True)
class FinancialStats:
    """financial 수집 실행 요약."""

    requested: int
    success: int
    no_data: int
    no_corp_code: int
    errors: int
    records: int
    quota_used: int
    quota_exhausted: bool


def sanitize_url(url: str) -> str:
    """URL 쿼리에서 `crtfc_key`를 제거해 로그·저장용으로 돌려준다."""
    parts = urlsplit(url)
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key != "crtfc_key"
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def canonical_json_sha256(payload: object) -> str:
    """JSON payload의 canonical 직렬화 SHA-256을 돌려준다."""
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_rcept_no(raw_rcept_no: object) -> tuple[str, date]:
    """14자리 접수번호와 앞 8자리 달력 날짜를 검증해 돌려준다.

    `list.json` 등 다른 응답으로 접수일을 추정하지 않는다.
    """
    text = "" if raw_rcept_no is None else str(raw_rcept_no).strip()
    if _RCEPT_NO_RE.fullmatch(text) is None:
        raise ValueError(f"invalid rcept_no: {raw_rcept_no!r}")
    try:
        rcept_dt = date(int(text[0:4]), int(text[4:6]), int(text[6:8]))
    except ValueError as exc:
        raise ValueError(f"invalid rcept_no date: {text!r}") from exc
    return text, rcept_dt


def _parse_yyyymmdd(raw_value: object) -> date | None:
    """`YYYYMMDD` 문자열을 date로 파싱하고, 형식이 아니면 None을 돌려준다."""
    text = "" if raw_value is None else str(raw_value).strip()
    if len(text) != _DATE_TOKEN_LENGTH or not (text.isascii() and text.isdigit()):
        return None
    try:
        return date(int(text[0:4]), int(text[4:6]), int(text[6:8]))
    except ValueError:
        return None


def _document_error_status(content: bytes) -> str | None:
    """`document.xml` 오류 응답(JSON/XML)에서 상태 코드를 읽는다."""
    try:
        payload: object = json.loads(content.decode("utf-8", errors="replace"))
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        status = str(payload.get("status") or "").strip()
        if status:
            return status
    try:
        root = ElementTree.fromstring(content)
    except ElementTree.ParseError:
        return None
    for tag in ("status", "result", "code"):
        node = root.find(f".//{tag}")
        text = "" if node is None or node.text is None else node.text.strip()
        if text:
            return text
    return None


def _extract_corp_code_xml(xml_bytes_or_zip: bytes) -> bytes:
    """원시 XML 또는 `CORPCODE.xml`을 담은 zip 바이트에서 XML을 꺼낸다."""
    if not zipfile.is_zipfile(io.BytesIO(xml_bytes_or_zip)):
        return xml_bytes_or_zip
    with zipfile.ZipFile(io.BytesIO(xml_bytes_or_zip)) as archive:
        for name in archive.namelist():
            if name.rsplit("/", 1)[-1].upper() == "CORPCODE.XML":
                return archive.read(name)
    raise ValueError("zip does not contain CORPCODE.xml")


def parse_corp_code_records(xml_bytes_or_zip: bytes) -> list[CorpCodeInput]:
    """`CORPCODE.xml`(zip 포함)을 `CorpCodeInput` 목록으로 파싱한다.

    비상장 기업처럼 `stock_code`가 비어 있으면 `None`으로 두고,
    `modify_date`는 유효한 `YYYYMMDD`만 date로 변환한다.
    """
    root = ElementTree.fromstring(_extract_corp_code_xml(xml_bytes_or_zip))
    records: list[CorpCodeInput] = []
    for item in root.iter("list"):
        corp_code = (item.findtext("corp_code") or "").strip()
        if not corp_code:
            continue
        stock_code = (item.findtext("stock_code") or "").strip() or None
        corp_name = (item.findtext("corp_name") or "").strip()
        modified_date = _parse_yyyymmdd(item.findtext("modify_date"))
        records.append(
            CorpCodeInput(
                corp_code=corp_code,
                stock_code=stock_code,
                corp_name=corp_name,
                modified_date=modified_date,
            )
        )
    if not records:
        raise ValueError("CORPCODE.xml contains no records")
    return records


def _to_bigint(value: float | None) -> int | None:
    """float 금액을 `BigInteger` 컬럼용 정수로 반올림한다."""
    if value is None:
        return None
    return round(value)


def extract_fnltt_payload(  # noqa: PLR0913 — 스펙 고정 인자 묶음
    rows: Sequence[Mapping[str, Any]],
    *,
    stock_code: str,
    corp_code: str,
    bsns_year: int,
    reprt_code: str,
    fs_div: str,
    raw_sha256: str,
    source_url: str,
) -> tuple[FilingInput, MetricInput] | None:
    """`fnlttSinglAcntAll` 행을 filing·metric 입력으로 변환한다.

    행에 `fs_div`가 있으면 요청한 구분만 사용하고, 없으면 요청 파라미터가
    구분을 결정하므로 전체 행을 사용한다. 첫 유효 `rcept_no`를 접수일
    원천으로 삼는다. 행이 없으면 `None`, 행은 있지만 유효 접수번호가 없으면
    `ValueError`로 호출자가 오류 상태를 기록하게 한다.
    """
    # 실제 `fnlttSinglAcntAll` 응답 행에는 `fs_div`가 없는 경우가 많다.
    # 요청 파라미터가 재무제표 구분을 결정하므로, 행에 값이 있을 때만 필터링한다.
    has_fs_div = any(str(row.get("fs_div") or "").strip() for row in rows)
    if has_fs_div:
        statement_rows = [row for row in rows if str(row.get("fs_div") or "").strip() == fs_div]
    else:
        statement_rows = list(rows)
    if not statement_rows:
        return None

    selected_rcept_no: str | None = None
    selected_rcept_dt: date | None = None
    for row in statement_rows:
        try:
            rcept_no, rcept_dt = validate_rcept_no(row.get("rcept_no"))
        except ValueError:
            continue
        selected_rcept_no = rcept_no
        selected_rcept_dt = rcept_dt
        break
    if selected_rcept_no is None or selected_rcept_dt is None:
        raise ValueError("financial payload contains no valid rcept_no")

    filing_rows = [
        row for row in statement_rows if str(row.get("rcept_no") or "").strip() == selected_rcept_no
    ]
    record = parse_fnltt_rows(
        filing_rows,
        code=stock_code,
        rcept_dt=selected_rcept_no[:8],
        fs_div=fs_div,
    )
    if record is None:
        return None

    liabilities = _find_amount(
        filing_rows,
        names=LIABILITY_NAMES,
        account_ids=LIABILITY_IDS,
    )
    equity = _find_amount(
        filing_rows,
        names=EQUITY_NAMES,
        account_ids=EQUITY_IDS,
    )
    filing_in = FilingInput(
        rcept_no=selected_rcept_no,
        corp_code=corp_code,
        stock_code=stock_code,
        rcept_dt=selected_rcept_dt,
        bsns_year=bsns_year,
        reprt_code=reprt_code,
        fs_div=fs_div,
        report_nm=None,
        raw_sha256=raw_sha256,
        source_url=source_url,
    )
    metric_in = MetricInput(
        operating_income=_to_bigint(record.operating_income),
        liabilities=_to_bigint(liabilities),
        equity=_to_bigint(equity),
        debt_ratio=record.debt_ratio,
    )
    return filing_in, metric_in


def _quiet_http_client_loggers() -> None:
    """httpx/httpcore 요청 로그가 URL의 `crtfc_key`를 남기지 않도록 경고 이상만 남긴다."""
    # 두 라이브러리는 INFO/DEBUG에서 쿼리 문자열을 포함한 전체 URL을 로깅한다.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


class OpenDartClient:
    """OpenDART HTTP 클라이언트(재시도·쿼터 상태·URL 마스킹)."""

    def __init__(  # noqa: PLR0913 — 전송·재시도·속도 제한 설정 묶음
        self,
        api_key: str,
        *,
        client: httpx.AsyncClient | None = None,
        base_url: str = OPENDART_BASE_URL,
        max_retries: int = 3,
        backoff_base: float = 0.5,
        rate_limiter: AsyncRateLimiter | None = None,
    ) -> None:
        """키·전송 클라이언트·재시도·속도 제한 정책을 고정한다."""
        _quiet_http_client_loggers()
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._max_retries = max(0, max_retries)
        self._backoff_base = max(0.0, backoff_base)
        self._rate_limiter = rate_limiter
        self._owns_client = client is None
        self._client = client if client is not None else httpx.AsyncClient(timeout=30.0)

    async def __aenter__(self) -> Self:
        """컨텍스트 진입 시 자신을 돌려준다."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """직접 만든 전송 클라이언트만 닫는다."""
        del exc_type, exc, tb
        if self._owns_client:
            await self._client.aclose()

    async def _sleep_backoff(self, attempt: int) -> None:
        """지수 백오프 대기(attempt는 0부터 시작)."""
        await asyncio.sleep(self._backoff_base * (2**attempt))

    async def _request(
        self,
        path: str,
        params: Mapping[str, str | int],
    ) -> httpx.Response:
        """재시도 정책을 적용해 GET 요청을 보낸다.

        5xx·전송 타임아웃은 지수 백오프로 재시도하지만, 429(분당 요청 초과)는
        즉시 `DartRateLimitError`로 중단한다. 그 밖의 4xx는 `DartApiError`다.
        모든 메시지의 URL은 마스킹한다.
        """
        url = f"{self._base_url}/{path}"
        request_params: dict[str, str | int] = {
            "crtfc_key": self._api_key,
            **params,
        }
        safe_url = sanitize_url(str(httpx.URL(url, params=request_params)))
        last_status: str | None = None
        for attempt in range(self._max_retries + 1):
            if self._rate_limiter is not None:
                await self._rate_limiter.wait()
            try:
                response = await self._client.get(url, params=request_params)
            except httpx.TransportError as exc:
                last_status = "transport_error"
                if attempt >= self._max_retries:
                    raise DartApiError(
                        last_status,
                        f"OpenDART request failed: {safe_url}",
                    ) from exc
                logger.warning(
                    "opendart transport retry attempt=%d url=%s type=%s",
                    attempt + 1,
                    safe_url,
                    type(exc).__name__,
                )
                await self._sleep_backoff(attempt)
                continue

            if response.status_code == _HTTP_TOO_MANY_REQUESTS:
                retry_after = _retry_after_seconds(response.headers.get("Retry-After"))
                logger.warning(
                    "opendart rate limited status=429 retry_after=%.0fs url=%s",
                    retry_after,
                    safe_url,
                )
                raise DartRateLimitError(retry_after)

            if _HTTP_SERVER_ERROR_MIN <= response.status_code < _HTTP_SERVER_ERROR_MAX:
                last_status = str(response.status_code)
                logger.warning(
                    "opendart retryable status=%d attempt=%d url=%s",
                    response.status_code,
                    attempt + 1,
                    safe_url,
                )
                if attempt >= self._max_retries:
                    raise DartApiError(
                        last_status,
                        f"OpenDART HTTP {response.status_code}: {safe_url}",
                    )
                await self._sleep_backoff(attempt)
                continue

            if response.status_code >= _HTTP_BAD_REQUEST:
                raise DartApiError(
                    str(response.status_code),
                    f"OpenDART HTTP {response.status_code}: {safe_url}",
                )
            return response

        raise DartApiError(
            last_status or "transport_error",
            f"OpenDART request failed: {safe_url}",
        )

    async def _get_json(
        self,
        path: str,
        params: Mapping[str, str | int],
    ) -> tuple[dict[str, Any], str, str]:
        """JSON 응답을 파싱하고 `(payload, raw_sha256, source_url)`을 돌려준다.

        `status=020`은 재시도 없이 `DartQuotaApiError`로 즉시 중단한다.
        """
        response = await self._request(path, params)
        source_url = sanitize_url(str(response.request.url))
        try:
            raw_payload: object = response.json()
        except ValueError as exc:
            raise DartApiError(
                "invalid_json",
                f"OpenDART returned invalid JSON: {source_url}",
            ) from exc
        if not isinstance(raw_payload, dict):
            raise DartApiError(
                "invalid_json",
                f"OpenDART returned a non-object payload: {source_url}",
            )
        payload: dict[str, Any] = dict(raw_payload)
        status = str(payload.get("status") or "")
        if status == "020":
            raise DartQuotaApiError(
                status,
                f"OpenDART quota exceeded: {source_url}",
            )
        return payload, canonical_json_sha256(payload), source_url

    async def fetch_corp_code_zip(self) -> bytes:
        """`corpCode.xml` ZIP 원본 바이트를 가져온다."""
        response = await self._request("corpCode.xml", {})
        return response.content

    async def _fetch_zip(
        self,
        path: str,
        params: Mapping[str, str | int],
    ) -> tuple[bytes, str]:
        """ZIP 응답과 마스킹된 출처 URL을 돌려준다.

        ZIP이 아니면 오류 payload의 상태 코드를 읽어 `013`은
        `DartNoDataError`, `020`은 `DartQuotaApiError`로 구분한다.
        """
        response = await self._request(path, params)
        source_url = sanitize_url(str(response.request.url))
        content = response.content
        if zipfile.is_zipfile(io.BytesIO(content)):
            return content, source_url
        status = _document_error_status(content)
        if status in {"013", "014"}:
            raise DartNoDataError(status, f"OpenDART no data: {source_url}")
        if status == "020":
            raise DartQuotaApiError(status, f"OpenDART quota exceeded: {source_url}")
        raise DartApiError(
            status or "invalid_document",
            f"OpenDART document invalid: {source_url}",
        )

    async def fetch_document_zip(self, rcept_no: str) -> tuple[bytes, str]:
        """`document.xml` 원문 ZIP과 마스킹된 출처 URL을 돌려준다."""
        validated, _ = validate_rcept_no(rcept_no)
        return await self._fetch_zip("document.xml", {"rcept_no": validated})

    async def fetch_xbrl_zip(
        self,
        rcept_no: str,
        reprt_code: str,
    ) -> tuple[bytes, str]:
        """`fnlttXbrl.xml` XBRL ZIP과 마스킹된 출처 URL을 돌려준다."""
        validated, _ = validate_rcept_no(rcept_no)
        return await self._fetch_zip(
            "fnlttXbrl.xml",
            {"rcept_no": validated, "reprt_code": reprt_code},
        )

    async def fetch_list_page(
        self,
        corp_code: str,
        bgn_de: str,
        end_de: str,
        page_no: int,
        *,
        page_count: int = 100,
    ) -> tuple[dict[str, Any], str, str]:
        """`list.json` 정기공시 페이지를 조회한다."""
        return await self._get_json(
            "list.json",
            {
                "corp_code": corp_code,
                "bgn_de": bgn_de,
                "end_de": end_de,
                "pblntf_ty": "A",
                "page_no": page_no,
                "page_count": page_count,
            },
        )

    async def fetch_fnltt_all(
        self,
        corp_code: str,
        bsns_year: int,
        reprt_code: str,
        fs_div: str,
    ) -> tuple[dict[str, Any], str, str]:
        """`fnlttSinglAcntAll.json` 단일 기업 재무제표 전체를 조회한다."""
        return await self._get_json(
            "fnlttSinglAcntAll.json",
            {
                "corp_code": corp_code,
                "bsns_year": bsns_year,
                "reprt_code": reprt_code,
                "fs_div": fs_div,
            },
        )


async def sync_corp_codes(
    store: DartStore,
    client: OpenDartClient,
    *,
    dry_run: bool = False,
) -> dict[str, str]:
    """`corpCode.xml`을 내려받아 기업코드 매핑을 저장하고 돌려준다."""
    records = parse_corp_code_records(await client.fetch_corp_code_zip())
    mapping = {
        record.stock_code: record.corp_code for record in records if record.stock_code is not None
    }
    if not dry_run:
        await store.upsert_corp_codes(records)
    logger.info(
        "dart corp codes synced records=%d listed=%d dry_run=%s",
        len(records),
        len(mapping),
        dry_run,
    )
    return mapping


def _today_kst() -> date:
    """한국 시간 기준 오늘 날짜를 돌려준다(쿼터 기준일)."""
    return datetime.now(tz=_KST).date()


def _payload_rows(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """payload의 `list`를 검증된 행 목록으로 변환한다."""
    raw_rows = payload.get("list")
    if raw_rows is None:
        return []
    if not isinstance(raw_rows, list):
        raise ValueError("financial payload list is not an array")
    rows: list[Mapping[str, Any]] = []
    for row in raw_rows:
        if not isinstance(row, Mapping):
            raise ValueError("financial payload row is not an object")
        rows.append(row)
    return rows


def _error_text(message: str) -> str:
    """`collection_state.last_error` 길이를 제한한다."""
    return message[:500]


async def _record_collection_state(  # noqa: PLR0913 — 스펙 고정 컬럼 묶음
    store: DartStore,
    *,
    stock_code: str,
    corp_code: str | None,
    bsns_year: int,
    reprt_code: str,
    fs_div: str,
    status: str,
    dry_run: bool,
    last_rcept_no: str | None = None,
    last_error: str | None = None,
) -> None:
    """`dry_run`이 아닐 때만 collection_state를 갱신한다."""
    if dry_run:
        return
    await store.upsert_collection_state(
        stock_code=stock_code,
        corp_code=corp_code,
        bsns_year=bsns_year,
        reprt_code=reprt_code,
        fs_div=fs_div,
        status=status,
        last_rcept_no=last_rcept_no,
        last_error=last_error,
    )


async def _fail_financial(  # noqa: PLR0913 — 오류 상태 기록 인자 묶음
    store: DartStore,
    *,
    stock_code: str,
    corp_code: str,
    bsns_year: int,
    reprt_code: str,
    fs_div: str,
    dry_run: bool,
    message: str,
    log_message: str,
) -> str:
    """오류 상태를 기록하고 `_collect_financial_one`의 오류 결과를 만든다."""
    await _record_collection_state(
        store,
        stock_code=stock_code,
        corp_code=corp_code,
        bsns_year=bsns_year,
        reprt_code=reprt_code,
        fs_div=fs_div,
        status=_STATUS_ERROR,
        dry_run=dry_run,
        last_error=_error_text(message),
    )
    logger.warning(
        "%s stock=%s year=%d report=%s fs=%s",
        log_message,
        stock_code,
        bsns_year,
        reprt_code,
        fs_div,
    )
    return _STATUS_ERROR


def task_is_complete(
    state_by_fs: Mapping[str, str],
    *,
    refresh: bool,
    refresh_no_data: bool,
) -> bool:
    """기존 `collection_state`만으로 재수집을 건너뛸 수 있는지 판정한다."""
    statuses = set(state_by_fs.values())
    if not statuses:
        return False
    if _STATUS_SUCCESS in statuses:
        return not refresh
    if _STATUS_NO_CORP_CODE in statuses:
        return not refresh
    # CFS만 no_data이고 OFS가 쿼터 중단으로 기록되지 않은 경우, 재개 시
    # OFS 폴백을 반드시 다시 시도해야 한다.
    if state_by_fs.get("CFS") == _STATUS_NO_DATA and state_by_fs.get("OFS") == _STATUS_NO_DATA:
        return not refresh_no_data
    return False


async def _collect_financial_one(  # noqa: PLR0911, PLR0912, PLR0913
    store: DartStore,
    *,
    stock_code: str,
    corp_code: str,
    bsns_year: int,
    reprt_code: str,
    fetch_fnltt: FnlttFetcher,
    quota_date: date,
    max_requests: int,
    dry_run: bool,
    stop_event: asyncio.Event,
    dry_run_counter: dict[str, int] | None = None,
) -> str:
    """한 (종목, 연도, 보고서)의 CFS → OFS 폴백 수집을 수행한다."""
    for fs_div in ("CFS", "OFS"):
        if stop_event.is_set():
            return _STATUS_QUOTA_EXHAUSTED
        if not dry_run:
            try:
                await store.consume_quota(quota_date, max_requests=max_requests)
            except QuotaExceededError:
                logger.warning(
                    "financial quota exhausted before stock=%s year=%d report=%s fs=%s",
                    stock_code,
                    bsns_year,
                    reprt_code,
                    fs_div,
                )
                return _STATUS_QUOTA_EXHAUSTED
        elif dry_run_counter is not None:
            if dry_run_counter["count"] >= max_requests:
                logger.warning(
                    "financial dry-run request cap reached stock=%s year=%d report=%s fs=%s",
                    stock_code,
                    bsns_year,
                    reprt_code,
                    fs_div,
                )
                return _STATUS_QUOTA_EXHAUSTED
            dry_run_counter["count"] += 1

        try:
            payload, raw_sha256, source_url = await fetch_fnltt(
                corp_code,
                bsns_year,
                reprt_code,
                fs_div,
            )
        except DartRateLimitError:
            raise
        except DartQuotaApiError:
            logger.warning(
                "financial OpenDART quota status stock=%s year=%d report=%s fs=%s",
                stock_code,
                bsns_year,
                reprt_code,
                fs_div,
            )
            return _STATUS_QUOTA_EXHAUSTED
        except QuotaExceededError:
            logger.warning(
                "financial quota exhausted at stock=%s year=%d report=%s fs=%s",
                stock_code,
                bsns_year,
                reprt_code,
                fs_div,
            )
            return _STATUS_QUOTA_EXHAUSTED
        except Exception as exc:  # 오류 유형만 남기고 상태 기록
            return await _fail_financial(
                store,
                stock_code=stock_code,
                corp_code=corp_code,
                bsns_year=bsns_year,
                reprt_code=reprt_code,
                fs_div=fs_div,
                dry_run=dry_run,
                message=f"{type(exc).__name__} while fetching {fs_div}",
                log_message=f"financial fetch failed type={type(exc).__name__}",
            )

        status = str(payload.get("status") or "")
        if status == "020":
            logger.warning(
                "financial OpenDART quota status stock=%s year=%d report=%s fs=%s",
                stock_code,
                bsns_year,
                reprt_code,
                fs_div,
            )
            return _STATUS_QUOTA_EXHAUSTED
        if status == "013":
            await _record_collection_state(
                store,
                stock_code=stock_code,
                corp_code=corp_code,
                bsns_year=bsns_year,
                reprt_code=reprt_code,
                fs_div=fs_div,
                status=_STATUS_NO_DATA,
                dry_run=dry_run,
            )
            continue
        if status != "000":
            return await _fail_financial(
                store,
                stock_code=stock_code,
                corp_code=corp_code,
                bsns_year=bsns_year,
                reprt_code=reprt_code,
                fs_div=fs_div,
                dry_run=dry_run,
                message=f"OpenDART status {status or 'unknown'}",
                log_message=f"financial OpenDART error status={status or 'unknown'}",
            )

        try:
            rows = _payload_rows(payload)
            extracted = extract_fnltt_payload(
                rows,
                stock_code=stock_code,
                corp_code=corp_code,
                bsns_year=bsns_year,
                reprt_code=reprt_code,
                fs_div=fs_div,
                raw_sha256=raw_sha256,
                source_url=source_url,
            )
        except ValueError as exc:
            return await _fail_financial(
                store,
                stock_code=stock_code,
                corp_code=corp_code,
                bsns_year=bsns_year,
                reprt_code=reprt_code,
                fs_div=fs_div,
                dry_run=dry_run,
                message=str(exc),
                log_message="financial payload invalid",
            )

        if extracted is None:
            await _record_collection_state(
                store,
                stock_code=stock_code,
                corp_code=corp_code,
                bsns_year=bsns_year,
                reprt_code=reprt_code,
                fs_div=fs_div,
                status=_STATUS_NO_DATA,
                dry_run=dry_run,
            )
            continue

        filing_in, metric_in = extracted
        if not dry_run:
            try:
                await store.record_filing_and_metric(filing_in, metric_in)
            except Exception as exc:  # 오류 유형만 남기고 상태 기록
                return await _fail_financial(
                    store,
                    stock_code=stock_code,
                    corp_code=corp_code,
                    bsns_year=bsns_year,
                    reprt_code=reprt_code,
                    fs_div=fs_div,
                    dry_run=dry_run,
                    message=f"{type(exc).__name__} while writing",
                    log_message=f"financial write failed type={type(exc).__name__}",
                )
        return _STATUS_SUCCESS

    return _STATUS_NO_DATA


async def run_financial_collection(  # noqa: PLR0912, PLR0913, PLR0915
    store: DartStore,
    *,
    stock_codes: Sequence[str],
    corp_code_map: Mapping[str, str],
    years: Sequence[int],
    report_codes: Sequence[str],
    fetch_fnltt: FnlttFetcher,
    concurrency: int = 4,
    max_requests: int = DEFAULT_MAX_REQUESTS_PER_DAY,
    refresh: bool = False,
    refresh_no_data: bool = False,
    limit: int | None = None,
    dry_run: bool = False,
    dry_run_counter: dict[str, int] | None = None,
    jitter_range: tuple[float, float] = (0.15, 0.30),
) -> FinancialStats:
    """여러 종목의 financial 데이터를 동시성·일일 쿼터 한도 안에서 수집한다.

    기존 `collection_state`가 `success`면 `refresh=True`일 때만, `no_data`면
    `refresh_no_data=True`일 때만, `no_corp_code`면 `refresh=True`일 때만
    재수집한다. `dry_run`은 HTTP 호출은 하되 쿼터 소비와 모든 DB 쓰기를
    생략한다.
    """
    unique_stocks = list(dict.fromkeys(stock_codes))
    unique_years = list(dict.fromkeys(years))
    unique_reports = list(dict.fromkeys(report_codes))
    quota_date = _today_kst()

    existing = await store.get_collection_states(unique_stocks)
    states_by_key: dict[tuple[str, int, str], dict[str, str]] = {}
    for (stock_code, bsns_year, reprt_code, fs_div), status in existing.items():
        states_by_key.setdefault((stock_code, bsns_year, reprt_code), {})[fs_div] = status

    selected: list[tuple[str, str | None, int, str]] = []
    for stock_code in unique_stocks:
        for bsns_year in unique_years:
            for reprt_code in unique_reports:
                state_by_fs = states_by_key.get((stock_code, bsns_year, reprt_code), {})
                if task_is_complete(
                    state_by_fs,
                    refresh=refresh,
                    refresh_no_data=refresh_no_data,
                ):
                    continue
                selected.append((stock_code, corp_code_map.get(stock_code), bsns_year, reprt_code))
    if limit is not None:
        selected = selected[: max(limit, 0)]

    requested = len(selected)
    if requested == 0:
        quota_used = 0 if dry_run else await store.get_quota_used(quota_date)
        return FinancialStats(
            requested=0,
            success=0,
            no_data=0,
            no_corp_code=0,
            errors=0,
            records=0,
            quota_used=quota_used,
            quota_exhausted=False,
        )

    semaphore = asyncio.Semaphore(max(1, concurrency))
    stop_event = asyncio.Event()
    jitter_low, jitter_high = jitter_range
    # dry_run은 DB 쿼터 테이블을 쓰지 않으므로 일일 한도를 메모리로 강제한다.
    # CLI가 census 단계와 공유하는 예산을 주지 않으면 로컬 예산을 만든다.
    dry_run_budget = dry_run_counter if dry_run_counter is not None else {"count": 0}

    async def _run_one(
        task: tuple[str, str | None, int, str],
    ) -> str | None:
        stock_code, corp_code, bsns_year, reprt_code = task
        async with semaphore:
            if stop_event.is_set():
                return None
            if jitter_high > 0:
                await asyncio.sleep(random.uniform(max(0.0, jitter_low), jitter_high))
            if stop_event.is_set():
                return None
            if corp_code is None:
                await _record_collection_state(
                    store,
                    stock_code=stock_code,
                    corp_code=None,
                    bsns_year=bsns_year,
                    reprt_code=reprt_code,
                    fs_div="ALL",
                    status=_STATUS_NO_CORP_CODE,
                    dry_run=dry_run,
                )
                return _STATUS_NO_CORP_CODE
            try:
                outcome = await _collect_financial_one(
                    store,
                    stock_code=stock_code,
                    corp_code=corp_code,
                    bsns_year=bsns_year,
                    reprt_code=reprt_code,
                    fetch_fnltt=fetch_fnltt,
                    quota_date=quota_date,
                    max_requests=max_requests,
                    dry_run=dry_run,
                    stop_event=stop_event,
                    dry_run_counter=dry_run_budget if dry_run else None,
                )
            except DartRateLimitError:
                raise
            except QuotaExceededError:
                outcome = _STATUS_QUOTA_EXHAUSTED
            except Exception as exc:  # 오류 유형만 남기고 상태 기록
                await _record_collection_state(
                    store,
                    stock_code=stock_code,
                    corp_code=corp_code,
                    bsns_year=bsns_year,
                    reprt_code=reprt_code,
                    fs_div="CFS",
                    status=_STATUS_ERROR,
                    dry_run=dry_run,
                    last_error=_error_text(f"{type(exc).__name__} during collection"),
                )
                logger.warning(
                    "financial stock failed stock=%s year=%d report=%s type=%s",
                    stock_code,
                    bsns_year,
                    reprt_code,
                    type(exc).__name__,
                )
                outcome = _STATUS_ERROR
            if outcome == _STATUS_QUOTA_EXHAUSTED:
                stop_event.set()
            return outcome

    results = await asyncio.gather(*(_run_one(task) for task in selected))

    success = 0
    no_data = 0
    no_corp_code = 0
    errors = 0
    records = 0
    quota_exhausted = False
    for outcome in results:
        if outcome is None:
            continue
        if outcome == _STATUS_SUCCESS:
            success += 1
            records += 1
        elif outcome == _STATUS_NO_DATA:
            no_data += 1
        elif outcome == _STATUS_NO_CORP_CODE:
            no_corp_code += 1
        elif outcome == _STATUS_QUOTA_EXHAUSTED:
            quota_exhausted = True
        else:
            errors += 1

    quota_used = 0 if dry_run else await store.get_quota_used(quota_date)
    return FinancialStats(
        requested=requested,
        success=success,
        no_data=no_data,
        no_corp_code=no_corp_code,
        errors=errors,
        records=records,
        quota_used=quota_used,
        quota_exhausted=quota_exhausted,
    )
