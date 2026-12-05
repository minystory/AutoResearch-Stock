"""KRX 호출 게이트 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

from pathlib import Path

import pytest

from src.collector.krx_gate import KrxBlockedError, KrxCallGate, KrxDailyCapError


async def test_gate_enforces_interval(tmp_path: Path) -> None:
    now = [0.0]
    sleeps: list[float] = []

    async def sleeper(delay: float) -> None:
        sleeps.append(delay)
        now[0] += delay

    gate = KrxCallGate(
        state_path=tmp_path / "state.json",
        min_interval=1.5,
        jitter=0.0,
        daily_cap=10,
        clock=lambda: now[0],
        sleeper=sleeper,
    )
    await gate.acquire()
    await gate.acquire()

    assert sleeps == [1.5]
    assert now[0] == 1.5


async def test_gate_daily_cap(tmp_path: Path) -> None:
    now = [0.0]

    async def sleeper(delay: float) -> None:
        now[0] += delay

    gate = KrxCallGate(
        state_path=tmp_path / "state.json",
        min_interval=0.0,
        jitter=0.0,
        daily_cap=2,
        clock=lambda: now[0],
        sleeper=sleeper,
    )
    await gate.acquire()
    await gate.acquire()
    with pytest.raises(KrxDailyCapError):
        await gate.acquire()


async def test_gate_block_cooldown(tmp_path: Path) -> None:
    now = [0.0]

    async def sleeper(delay: float) -> None:
        now[0] += delay

    gate = KrxCallGate(
        state_path=tmp_path / "state.json",
        min_interval=0.0,
        jitter=0.0,
        daily_cap=10,
        block_cooldown=60.0,
        clock=lambda: now[0],
        sleeper=sleeper,
    )
    gate.record_block()
    with pytest.raises(KrxBlockedError):
        await gate.acquire()
    now[0] = 61.0
    await gate.acquire()


async def test_gate_disabled_is_noop(tmp_path: Path) -> None:
    async def sleeper(_delay: float) -> None:
        raise AssertionError("must not sleep")

    gate = KrxCallGate(
        state_path=tmp_path / "state.json",
        enabled=False,
        sleeper=sleeper,
    )
    await gate.acquire()
    gate.record_block()
