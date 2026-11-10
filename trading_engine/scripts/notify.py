"""텔레그램 실패 알림 (RT-11).

Telegram API 호출은 이 모듈의 `notify()` 단일 함수에서만 수행한다.
스케줄러는 `notify(...)` 호출만 한다. 토큰·chat id를 로그에 남기지 않는다.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
from collections.abc import Mapping
from urllib.request import Request, urlopen

TELEGRAM_API_TIMEOUT_SECONDS = 10
MAX_MESSAGE_LENGTH = 4000
HTTP_SUCCESS_MIN = 200
HTTP_SUCCESS_MAX = 300


def _credentials(env: Mapping[str, str]) -> tuple[str, str] | None:
    token = env.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = env.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return None
    return token, chat_id


def notify(message: str, *, env: Mapping[str, str] | None = None) -> bool:
    """텔레그램 알림을 전송한다. 2xx면 참, 그 외는 거짓을 반환한다.

    `TELEGRAM_BOT_TOKEN`·`TELEGRAM_CHAT_ID`가 비어 있으면
    네트워크 호출 없이 거짓을 반환한다. 실패 원인은 표준오류에만
    남기고, 비밀정보는 절대 포함하지 않는다.
    """
    source: Mapping[str, str] = os.environ if env is None else env
    creds = _credentials(source)
    if creds is None:
        return False
    token, chat_id = creds
    text = message[:MAX_MESSAGE_LENGTH]
    payload = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
    request = Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=TELEGRAM_API_TIMEOUT_SECONDS) as response:
            if HTTP_SUCCESS_MIN <= response.status < HTTP_SUCCESS_MAX:
                return True
            print(f"notify failed: HTTP {response.status}", file=sys.stderr)  # noqa: T201
            return False
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print(f"notify failed: {type(e).__name__}", file=sys.stderr)  # noqa: T201
        return False
