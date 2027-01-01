"""KIS API 호출 게이트.

KIS는 초당 거래건수 제한(`EGW00201`)과 토큰 발급 1분당 1회
(`EGW00133`) 제한이 있다. 이 게이트는 데이터 호출 간격·지터·일일 상한·
스로틀/차단 쿨다운을 적용하고 상태를 JSON에 저장한다.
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

logger = logging.getLogger("autoresearchstock.kis")

KST = timezone(timedelta(hours=9))
DEFAULT_STATE_PATH = Path("data/kis_call_state.json")
DEFAULT_MIN_INTERVAL = 0.35
DEFAULT_JITTER = 0.15
DEFAULT_DAILY_CAP = 20_000
DEFAULT_THROTTLE_COOLDOWN = 5.0
DEFAULT_BLOCK_COOLDOWN = 300.0


class KisBlockedError(RuntimeError):
    """KIS 차단·쿨다운 중일 때 발생한다."""


class KisDailyCapError(RuntimeError):
    """KIS 일일 호출 상한을 넘었을 때 발생한다."""


class KisCallGate:
    """전역 KIS 데이터 호출 게이트."""

    def __init__(  # noqa: PLR0913 — 게이트 정책 입력 묶음
        self,
        *,
        state_path: Path = DEFAULT_STATE_PATH,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        jitter: float = DEFAULT_JITTER,
        daily_cap: int = DEFAULT_DAILY_CAP,
        throttle_cooldown: float = DEFAULT_THROTTLE_COOLDOWN,
        block_cooldown: float = DEFAULT_BLOCK_COOLDOWN,
        enabled: bool = True,
        clock: Callable[[], float] = time.time,
        sleeper: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        """게이트 정책과 상태 저장 경로를 고정한다."""
        self.state_path = state_path
        self.min_interval = max(0.0, min_interval)
        self.jitter = max(0.0, jitter)
        self.daily_cap = max(1, daily_cap)
        self.throttle_cooldown = max(0.0, throttle_cooldown)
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
                "last_call": float(raw.get("last_call", -1.0)),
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
        """호출 허가를 얻는다. 쿨다운·상한이면 예외를 던진다."""
        if not self.enabled:
            return
        async with self._lock:
            now = self._clock()
            state = self._load()
            if state["blocked_until"] > now:
                remaining = int(state["blocked_until"] - now)
                raise KisBlockedError(f"KIS blocked; cooldown {remaining}s remaining")
            if state["calls"] >= self.daily_cap:
                raise KisDailyCapError(f"KIS daily cap reached: {self.daily_cap}")
            wait = 0.0
            if state["last_call"] >= 0:
                wait = (
                    state["last_call"] + self.min_interval + random.uniform(0.0, self.jitter) - now
                )
            if wait > 0:
                await self._sleeper(wait)
                now = self._clock()
                # 대기 중 기록된 차단/스로틀 쿨다운 덮어쓰기 방지
                state = self._load()
                if state["blocked_until"] > now:
                    remaining = int(state["blocked_until"] - now)
                    raise KisBlockedError(f"KIS blocked; cooldown {remaining}s remaining")
                if state["calls"] >= self.daily_cap:
                    raise KisDailyCapError(f"KIS daily cap reached: {self.daily_cap}")
            state["calls"] += 1
            state["last_call"] = now
            self._save(state)

    def record_throttle(self, seconds: float | None = None) -> None:
        """초당 호출 제한을 받았을 때 짧은 쿨다운을 기록한다."""
        if not self.enabled:
            return
        now = self._clock()
        state = self._load()
        cooldown = self.throttle_cooldown if seconds is None else max(0.0, seconds)
        state["blocked_until"] = max(state["blocked_until"], now + cooldown)
        self._save(state)
        logger.warning("KIS throttle; cooldown %.0fs", cooldown)

    def record_block(self, seconds: float | None = None) -> None:
        """인증·차단 오류를 받았을 때 긴 쿨다운을 기록한다."""
        if not self.enabled:
            return
        now = self._clock()
        state = self._load()
        cooldown = self.block_cooldown if seconds is None else max(0.0, seconds)
        state["blocked_until"] = max(state["blocked_until"], now + cooldown)
        self._save(state)
        logger.error("KIS block; cooldown %.0fs", cooldown)
