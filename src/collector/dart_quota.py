"""OpenDART 데이터 수집 호출 거버넌스 공용 가드.

프로젝트 데이터 수집 규칙(`docs/research/data-collection-rule-20261220.md`,
`ADR-038`)을 코드로 강제한다.

- OpenDART 일일 안전 상한: 기본 `18,000`회(공식 `20,000`회 대비 안전 마진).
- 실제 OpenDART HTTP 시도마다 원자 저장 원장에 카운트하며, 상한 도달 시
  `DartQuotaApiError`로 즉시 중단한다(상태 020과 동일한 fail-closed).
- 키/토큰은 원장·로그에 기록하지 않는다.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import httpx
import structlog

from src.dart.collector import DartQuotaApiError

KST = timezone(timedelta(hours=9))
DEFAULT_OPEN_DART_DAILY_CAP = 18_000
DEFAULT_DART_CALL_LEDGER = Path("data/exports/dart_call_ledger.json")
OPENDART_HOST = "opendart.fss.or.kr"
logger = structlog.get_logger(__name__)


def today_kst() -> str:
    """KST 기준 오늘 날짜(ISO)를 반환한다."""
    return datetime.now(KST).date().isoformat()


def is_opendart_url(url: object) -> bool:
    """요청 URL이 OpenDART 호스트인지 판별한다."""
    return OPENDART_HOST in str(url)


class DailyCallLedger:
    """OpenDART 일일 호출 횟수를 파일 원자 저장으로 추적·상한 강제한다."""

    def __init__(
        self,
        path: Path = DEFAULT_DART_CALL_LEDGER,
        *,
        daily_cap: int = DEFAULT_OPEN_DART_DAILY_CAP,
        day: str | None = None,
        seed_calls: int = 0,
    ) -> None:
        if daily_cap <= 0:
            raise ValueError("daily_cap must be positive")
        if seed_calls < 0:
            raise ValueError("seed_calls must be non-negative")
        self.path = path
        self.daily_cap = int(daily_cap)
        self.day = day or today_kst()
        self.calls = 0
        self._load()
        if seed_calls > self.calls:
            self.calls = int(seed_calls)
            self._save()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("dart_call_ledger_load_failed", path=str(self.path), error=str(exc))
            return
        if not isinstance(raw, dict) or raw.get("date") != self.day:
            return
        try:
            self.calls = max(0, int(raw.get("calls", 0)))
        except (TypeError, ValueError):
            self.calls = 0

    def _save(self) -> None:
        payload = {
            "date": self.day,
            "calls": self.calls,
            "daily_cap": self.daily_cap,
            "updated_at": datetime.now(KST).isoformat(),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f"{self.path.name}.tmp")
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            logger.warning("dart_call_ledger_save_failed", path=str(self.path), error=str(exc))

    def reserve(self) -> int:
        """OpenDART 호출 1회를 예약하고 누적 횟수를 반환한다(상한 도달 시 중단)."""
        if self.calls >= self.daily_cap:
            raise DartQuotaApiError(
                "020",
                f"local OpenDART daily safety cap reached: {self.daily_cap}",
            )
        self.calls += 1
        self._save()
        return self.calls


@contextmanager
def opendart_guard(ledger: DailyCallLedger) -> Iterator[None]:
    """`httpx.AsyncClient.get`을 감싸 OpenDART 요청 시도마다 일일 상한을 강제한다."""
    original_get: Any = httpx.AsyncClient.get

    async def guarded_get(
        client: httpx.AsyncClient, url: Any, *args: Any, **kwargs: Any
    ) -> httpx.Response:
        if is_opendart_url(url):
            count = ledger.reserve()
            if count == ledger.daily_cap:
                logger.warning(
                    "dart_daily_cap_reached",
                    calls=count,
                    daily_cap=ledger.daily_cap,
                )
        result = await original_get(client, url, *args, **kwargs)
        return cast(httpx.Response, result)

    with patch.object(httpx.AsyncClient, "get", guarded_get):
        yield
