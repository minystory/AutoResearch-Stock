"""OpenDART 요청 속도 제한과 429(분당 요청 초과) 신호.

OpenDART는 1분 내 요청이 과다하면 약 30분간 서비스를 제한한다.
호출 사이의 랜덤 지터만으로는 평균 속도를 보장할 수 없으므로,
전역 토큰버킷으로 상한을 강제하고 지터로 버스트를 흩뿌린다.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable

DEFAULT_RATE_PER_SECOND = 1.0
DEFAULT_JITTER_MAX = 0.3
DEFAULT_RETRY_AFTER = 1800.0

Sleeper = Callable[[float], Awaitable[None]]
Clock = Callable[[], float]


class DartRateLimitError(RuntimeError):
    """OpenDART가 HTTP 429(분당 요청 초과)를 반환했을 때 발생한다."""

    def __init__(self, retry_after: float = DEFAULT_RETRY_AFTER) -> None:
        """재시도 가능 시각까지의 대기 초를 보존한다."""
        super().__init__(f"OpenDART rate limited; retry_after={retry_after:.0f}s")
        self.retry_after = max(0.0, float(retry_after))


class AsyncRateLimiter:
    """전역 토큰버킷 + 지터.

    여러 worker가 하나의 인스턴스를 공유하면 모든 호출의 평균 속도가
    `rate_per_sec` 이하로 제한된다. `jitter_max`는 호출 간격에 무작위
    지연을 더해 동기화 버스트를 줄인다.
    """

    def __init__(
        self,
        rate_per_sec: float = DEFAULT_RATE_PER_SECOND,
        jitter_max: float = DEFAULT_JITTER_MAX,
        *,
        clock: Clock | None = None,
        sleeper: Sleeper | None = None,
    ) -> None:
        """속도·지터와 테스트용 시계/슬리퍼를 고정한다."""
        if rate_per_sec <= 0.0:
            raise ValueError("rate_per_sec must be positive")
        if jitter_max < 0.0:
            raise ValueError("jitter_max must be non-negative")
        self._interval = 1.0 / float(rate_per_sec)
        self._jitter_max = float(jitter_max)
        self._clock = clock or time.monotonic
        self._sleeper = sleeper or asyncio.sleep
        self._lock = asyncio.Lock()
        self._next_at = 0.0

    async def wait(self) -> None:
        """다음 호출 슬롯까지 대기하고 지터를 적용한다."""
        async with self._lock:
            now = self._clock()
            delay = max(0.0, self._next_at - now)
            self._next_at = max(now, self._next_at) + self._interval
        if delay > 0.0:
            await self._sleeper(delay)
        if self._jitter_max > 0.0:
            await self._sleeper(random.uniform(0.0, self._jitter_max))
