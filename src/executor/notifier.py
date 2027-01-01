"""실전/모의 운용 Telegram 알림 어댑터 (Phase L3, P0-A 시크릿 비노출)."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable, Mapping

import httpx

logger = logging.getLogger("autoresearchstock.executor.notifier")

TELEGRAM_API_TIMEOUT_SECONDS = 5.0
MAX_MESSAGE_LENGTH = 4000
HTTP_SUCCESS_MIN = 200
HTTP_SUCCESS_MAX = 300

PostFn = Callable[[str, dict[str, object], float], int]


def _default_post(url: str, payload: dict[str, object], timeout: float) -> int:
    response = httpx.post(url, json=payload, timeout=timeout)
    return int(response.status_code)


class TelegramNotifier:
    """`TELEGRAM_BOT_TOKEN`·`TELEGRAM_CHAT_ID(_CHECKER)` 기반 단방향 알림 전송기."""

    def __init__(
        self,
        *,
        env: Mapping[str, str] | None = None,
        timeout: float = TELEGRAM_API_TIMEOUT_SECONDS,
        post_fn: PostFn | None = None,
    ) -> None:
        self._env = env
        self._timeout = timeout
        self._post_fn = post_fn if post_fn is not None else _default_post
        self._warned_missing_creds = False

    def _credentials(self) -> tuple[str, str] | None:
        source: Mapping[str, str] = os.environ if self._env is None else self._env
        token = source.get("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = (
            source.get("TELEGRAM_CHAT_ID_CHECKER", "").strip()
            or source.get("TELEGRAM_CHAT_ID", "").strip()
        )
        if not token or not chat_id:
            if not self._warned_missing_creds:
                self._warned_missing_creds = True
                logger.warning(
                    "Telegram credentials missing (TELEGRAM_BOT_TOKEN/CHAT_ID); alerts suppressed"
                )
            return None
        return token, chat_id

    def send(self, message: str) -> bool:
        """텔레그램 메시지를 전송하고 성공 시 True, 누락/실패 시 False를 반환한다."""
        creds = self._credentials()
        if creds is None:
            return False
        token, chat_id = creds
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload: dict[str, object] = {
            "chat_id": chat_id,
            "text": message[:MAX_MESSAGE_LENGTH],
        }
        try:
            status_code = self._post_fn(url, payload, self._timeout)
        except Exception as exc:
            # 토큰·URL·응답 원문이 예외 문자열에 포함될 수 있어 타입명만 기록한다.
            logger.warning("Telegram notify failed: %s", type(exc).__name__)
            return False
        if HTTP_SUCCESS_MIN <= status_code < HTTP_SUCCESS_MAX:
            return True
        logger.warning("Telegram notify failed: HTTP %d", status_code)
        return False

    async def send_async(self, message: str) -> bool:
        """비동기 컨텍스트에서 이벤트 루프 블로킹 없이 알림을 전송한다."""
        return await asyncio.to_thread(self.send, message)

    def __call__(self, message: str) -> bool:
        return self.send(message)
