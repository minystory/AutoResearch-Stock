"""KIS 호출 게이트 테스트."""


from __future__ import annotations

from pathlib import Path

import pytest

from src.collector.kis_gate import KisBlockedError, KisCallGate, KisDailyCapError


async def test_kis_gate_enforces_interval(tmp_path: Path) -> None:
    now = [0.0]
    sleeps: list[float] = []

    async def sleeper(delay: float) -> None:
        sleeps.append(delay)
        now[0] += delay

    gate = KisCallGate(
        state_path=tmp_path / "state.json",
        min_interval=0.35,
        jitter=0.0,
        daily_cap=10,
        clock=lambda: now[0],
        sleeper=sleeper,
    )
    await gate.acquire()
    await gate.acquire()

    assert sleeps == [0.35]


async def test_kis_gate_daily_cap(tmp_path: Path) -> None:
    now = [0.0]
    sleeps: list[float] = []

    async def sleeper(delay: float) -> None:
        sleeps.append(delay)
        now[0] += delay

    gate = KisCallGate(
        state_path=tmp_path / "state.json",
        min_interval=0.0,
        jitter=0.0,
        daily_cap=2,
        clock=lambda: now[0],
        sleeper=sleeper,
    )
    await gate.acquire()
    await gate.acquire()
    with pytest.raises(KisDailyCapError):
        await gate.acquire()


async def test_kis_gate_throttle_and_block(tmp_path: Path) -> None:
    now = [0.0]

    async def sleeper(delay: float) -> None:
        now[0] += delay

    gate = KisCallGate(
        state_path=tmp_path / "state.json",
        min_interval=0.0,
        jitter=0.0,
        daily_cap=10,
        throttle_cooldown=5.0,
        block_cooldown=300.0,
        clock=lambda: now[0],
        sleeper=sleeper,
    )
    gate.record_throttle()
    with pytest.raises(KisBlockedError):
        await gate.acquire()
    now[0] = 6.0
    gate.record_block()
    with pytest.raises(KisBlockedError):
        await gate.acquire()
    now[0] = 307.0
    await gate.acquire()


async def test_kis_gate_disabled(tmp_path: Path) -> None:
    async def sleeper(_delay: float) -> None:
        raise AssertionError("must not sleep")

    gate = KisCallGate(
        state_path=tmp_path / "state.json",
        enabled=False,
        sleeper=sleeper,
    )
    await gate.acquire()
    gate.record_throttle()
    gate.record_block()
