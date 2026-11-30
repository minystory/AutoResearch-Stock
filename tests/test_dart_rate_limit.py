"""OpenDART 전역 rate limiter 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

import pytest

from src.dart.rate_limit import AsyncRateLimiter, DartRateLimitError


async def test_rate_limiter_enforces_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [0.0]
    sleeps: list[float] = []

    async def sleeper(delay: float) -> None:
        sleeps.append(delay)
        now[0] += delay

    monkeypatch.setattr("src.dart.rate_limit.random.uniform", lambda _a, _b: 0.0)
    limiter = AsyncRateLimiter(
        rate_per_sec=2.0,
        jitter_max=0.0,
        clock=lambda: now[0],
        sleeper=sleeper,
    )
    await limiter.wait()
    await limiter.wait()
    assert sleeps == [0.5]
    assert now[0] == pytest.approx(0.5)


async def test_rate_limiter_applies_jitter(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [0.0]
    sleeps: list[float] = []

    async def sleeper(delay: float) -> None:
        sleeps.append(delay)
        now[0] += delay

    monkeypatch.setattr("src.dart.rate_limit.random.uniform", lambda _a, _b: 0.05)
    limiter = AsyncRateLimiter(
        rate_per_sec=1.0,
        jitter_max=0.05,
        clock=lambda: now[0],
        sleeper=sleeper,
    )
    await limiter.wait()
    assert sleeps == [0.05]
    await limiter.wait()
    assert sleeps == [0.05, 0.95, 0.05]


def test_rate_limiter_rejects_invalid_values() -> None:
    with pytest.raises(ValueError):
        AsyncRateLimiter(0.0)
    with pytest.raises(ValueError):
        AsyncRateLimiter(1.0, jitter_max=-0.1)


def test_rate_limit_error_defaults_and_retry_after() -> None:
    assert DartRateLimitError().retry_after == 1800.0
    assert DartRateLimitError(120).retry_after == 120.0
