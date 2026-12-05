"""
AutoResearchStock — Data collector package.

Modules:
  - price:    pykrx-based daily OHLCV price data collector
  - universe: KRX delisting / historical universe collector
  - news:     Naver news article crawler
  - fundamental: DART API fundamental data collector
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path

import anyio
from dotenv import load_dotenv

from src.collector.krx_gate import (
    KrxBlockedError,
    KrxCallGate,
    KrxDailyCapError,
    is_block_error,
)

# .env → os.environ: pykrx(auth.py)가 os.getenv("KRX_ID")로 직접 읽으므로 사전 로드 필요
load_dotenv(Path(__file__).resolve().parent.parent.parent / ".env")

logger = logging.getLogger("autoresearchstock.collector")

# pykrx KRX API 재시도 설정
PYKRX_MAX_RETRIES = 3
PYKRX_BASE_DELAY = 1.0  # 초기 대기 시간(초)
PYKRX_BACKOFF = 2.0  # 지수 백오프 승수

# 전역 호출 게이트: 1.5s 간격 + 0~0.5s 지터, 일 3,000회, 차단 시 30분 쿨다운
KRX_GATE = KrxCallGate()


async def retry_pykrx_call[T](
    fn: Callable[..., T],
    *args: object,
    label: str = "",
    max_retries: int = PYKRX_MAX_RETRIES,
) -> T:
    """pykrx KRX API 호출을 재시도하는 래퍼.

    KRX 공개 API는 rate limiting과 일시적 장애가 빈번하므로
    지수 백오프(exponential backoff)로 재시도한다.

    Args:
        fn: pykrx 동기 함수 (anyio.to_thread.run_sync로 실행됨)
        *args: fn에 전달할 인자
        label: 로그 식별자 (보통 ticker)
        max_retries: 최대 재시도 횟수

    Returns:
        fn의 반환값

    Raises:
        마지막 재시도까지 실패하면 발생한 예외를 그대로 전파
    """
    last_exc: Exception | None = None
    for attempt in range(max_retries):
        await KRX_GATE.acquire()
        try:
            return await anyio.to_thread.run_sync(fn, *args)
        except (KrxBlockedError, KrxDailyCapError):
            raise
        except Exception as exc:
            last_exc = exc
            if is_block_error(exc):
                KRX_GATE.record_block()
                raise KrxBlockedError(str(exc)) from exc
            if attempt < max_retries - 1:
                wait = PYKRX_BASE_DELAY * (PYKRX_BACKOFF**attempt)
                tag = f" {label}" if label else ""
                logger.warning(
                    "pykrx call failed%s (attempt %d/%d, retry in %.1fs): %s",
                    tag,
                    attempt + 1,
                    max_retries,
                    wait,
                    exc,
                )
                await asyncio.sleep(wait)
            else:
                tag = f" {label}" if label else ""
                logger.warning(
                    "pykrx call failed%s (attempt %d/%d, giving up): %s",
                    tag,
                    attempt + 1,
                    max_retries,
                    exc,
                )
    raise last_exc  # type: ignore[misc]  # 마지막 예외를 그대로 전파
