"""KRX API 호출 게이트.

KRX 공개 엔드포인트는 과도한 호출 시 IP를 차단한다. 이 게이트는
프로세스 전역에서 최소 호출 간격·지터·일일 상한·차단 쿨다운을 적용해
재차단을 막는다. 상태는 JSON 파일에 저장해 재시작 후에도 유지한다.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import random
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger("autoresearchstock.krx")

KST = timezone(timedelta(hours=9))
DEFAULT_STATE_PATH = Path("data/krx_call_state.json")
DEFAULT_MIN_INTERVAL = 1.5
DEFAULT_JITTER = 0.5
DEFAULT_DAILY_CAP = 3_000
DEFAULT_BLOCK_COOLDOWN = 1_800.0

_BLOCK_MARKERS = (
    "403",
    "429",
    "forbidden",
    "too many requests",
    "access denied",
    "차단",
    "blocked",
)


class KrxBlockedError(RuntimeError):
    """KRX가 차단 상태이거나 쿨다운 중일 때 발생한다."""


class KrxDailyCapError(RuntimeError):
    """KRX 일일 호출 상한을 넘었을 때 발생한다."""


def is_block_error(exc: BaseException) -> bool:
    """예외 메시지가 KRX 차단 신호를 포함하는지 판정한다."""
    text = str(exc).lower()
    return any(marker in text for marker in _BLOCK_MARKERS)


class KrxCallGate:
    """전역 KRX 호출 속도·쿨다운 게이트."""

    def __init__(  # noqa: PLR0913 — 게이트 정책 입력 묶음
        self,
        *,
        state_path: Path | None = None,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        jitter: float = DEFAULT_JITTER,
        daily_cap: int = DEFAULT_DAILY_CAP,
        block_cooldown: float = DEFAULT_BLOCK_COOLDOWN,
        enabled: bool = True,
        clock: Callable[[], float] = time.time,
        sleeper: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        """게이트 정책과 상태 저장 경로를 고정한다(`KRX_GATE_STATE_PATH` 환경변수 지원)."""
        if state_path is None:
            state_path = Path(os.environ.get("KRX_GATE_STATE_PATH", str(DEFAULT_STATE_PATH)))
        self.state_path = state_path
        self.min_interval = max(0.0, min_interval)
        self.jitter = max(0.0, jitter)
        self.daily_cap = max(1, daily_cap)
        self.block_cooldown = max(0.0, block_cooldown)
        self.enabled = enabled
        self._clock = clock
        self._sleeper = sleeper
        self._lock = asyncio.Lock()

    def _today(self) -> str:
        return datetime.now(KST).date().isoformat()

    def _load(self) -> dict[str, Any]:
        """상태를 읽고 날짜가 바뀌었으면 호출 수를 초기화한다."""
        state: dict[str, Any] = {
            "day": self._today(),
            "calls": 0,
            "last_call": -1.0,
            "blocked_until": 0.0,
        }
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return state
        if raw.get("day") != state["day"]:
            return state
        state.update(
            {
                "calls": int(raw.get("calls", 0)),
                "last_call": float(raw.get("last_call", 0.0)),
                "blocked_until": float(raw.get("blocked_until", 0.0)),
            }
        )
        return state

    def _save(self, state: dict[str, Any]) -> None:
        """상태를 고유 임시 파일로 원자적 저장한다(멀티프로세스 충돌 방지)."""
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.state_path.with_name(
            f".{self.state_path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        )
        try:
            temp.write_text(json.dumps(state), encoding="utf-8")
            temp.replace(self.state_path)
        except Exception:
            with contextlib.suppress(OSError):
                temp.unlink(missing_ok=True)
            raise

    async def acquire(self) -> None:
        """호출 허가를 얻는다. 차단·상한이면 예외를 던진다."""
        if not self.enabled:
            return
        async with self._lock:
            now = self._clock()
            state = self._load()
            if state["blocked_until"] > now:
                remaining = int(state["blocked_until"] - now)
                raise KrxBlockedError(f"KRX blocked; cooldown {remaining}s remaining")
            if state["calls"] >= self.daily_cap:
                raise KrxDailyCapError(f"KRX daily cap reached: {self.daily_cap}")
            wait = 0.0
            if state["last_call"] >= 0:
                wait = (
                    state["last_call"] + self.min_interval + random.uniform(0.0, self.jitter) - now
                )
            if wait > 0:
                await self._sleeper(wait)
                now = self._clock()
                # 대기 중 다른 호출/프로세스가 차단·상한을 기록했을 수 있어 최신 상태를 재조회한다.
                state = self._load()
                if state["blocked_until"] > now:
                    remaining = int(state["blocked_until"] - now)
                    raise KrxBlockedError(f"KRX blocked; cooldown {remaining}s remaining")
                if state["calls"] >= self.daily_cap:
                    raise KrxDailyCapError(f"KRX daily cap reached: {self.daily_cap}")
            state["calls"] += 1
            state["last_call"] = now
            self._save(state)

    def record_block(self, seconds: float | None = None) -> None:
        """차단 신호를 받았을 때 기존 쿨다운을 단축하지 않고 연장 기록한다."""
        if not self.enabled:
            return
        now = self._clock()
        state = self._load()
        cooldown = self.block_cooldown if seconds is None else max(0.0, seconds)
        state["blocked_until"] = max(state["blocked_until"], now + cooldown)
        self._save(state)
        logger.error("KRX block detected; cooldown %.0fs", cooldown)
