"""고정 레짐 배분 정책(fixed allocation policy)과 실행 단위 allocator 설정.

스펙 §3.2 표를 그대로 쓰며 OOS 결과로 조정하지 않는다(frozen).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Protocol

import pandas as pd

from src.regime.state_machine import RegimePhase, RegimeStateMachine

if TYPE_CHECKING:
    from src.portfolio.risk import PortfolioRiskManager


@dataclass(frozen=True, slots=True)
class AllocationTarget:
    """한 국면에 대해 배분할 목표 익스포저와 레그별 비중."""

    exposure: float
    legs: dict[str, float]


class AllocationPolicy(Protocol):
    """국면(phase)을 배분 목표로 사상하는 정책 인터페이스."""

    def target(self, phase: RegimePhase) -> AllocationTarget: ...


class FixedAllocationPolicy:
    """스펙 §3.2 표. 동결(frozen): OOS 결과로 조정하지 않는다."""

    _TABLE: ClassVar[dict[RegimePhase, AllocationTarget]] = {
        RegimePhase.BULLISH_STRONG: AllocationTarget(0.70, {"growth": 0.40, "vcp": 0.30}),
        RegimePhase.BULLISH_WEAK: AllocationTarget(0.40, {"vcp": 0.40}),
        RegimePhase.TRANSITION: AllocationTarget(0.30, {"volume_momentum": 0.30}),
        RegimePhase.RANGE: AllocationTarget(0.40, {"vcp": 0.40}),
        RegimePhase.BEARISH: AllocationTarget(0.00, {}),
    }

    def target(self, phase: RegimePhase) -> AllocationTarget:
        """phase에 대한 동결 표의 배분 목표를 반환한다."""
        return self._TABLE[phase]


class PolicyV4PureEquity:
    """v4 순수 주식 다변화 정책. WEAK 분산·BULLISH 가중·RANGE 슬롯 확장은 러너에서."""

    _TABLE: ClassVar[dict[RegimePhase, AllocationTarget]] = {
        RegimePhase.BULLISH_STRONG: AllocationTarget(0.80, {"growth": 0.45, "vcp": 0.35}),
        RegimePhase.BULLISH_WEAK: AllocationTarget(0.50, {"growth": 0.25, "vcp": 0.25}),
        RegimePhase.TRANSITION: AllocationTarget(0.30, {"volume_momentum": 0.30}),
        RegimePhase.RANGE: AllocationTarget(0.40, {"vcp": 0.40}),
        RegimePhase.BEARISH: AllocationTarget(0.00, {}),
    }

    def target(self, phase: RegimePhase) -> AllocationTarget:
        """phase에 대한 v4 주식 배분 목표를 반환한다."""
        return self._TABLE[phase]


@dataclass(frozen=True, slots=True)
class AllocatorConfig:
    """한 실행(run)의 시장 데이터·정책·상태 기계·리스크 팩토리 묶음."""

    market: pd.DataFrame
    policy: AllocationPolicy
    machine: RegimeStateMachine
    risk_factory: Callable[[], PortfolioRiskManager]
    slots_per_leg: int = 2
    overlay_ratio: float = 0.0
    overlay_tax_exempt: bool = True

    def __post_init__(self) -> None:
        if self.slots_per_leg < 1:
            raise ValueError("slots_per_leg must be >= 1")
        if not 0.0 <= self.overlay_ratio <= 1.0:
            raise ValueError("overlay_ratio must be between 0.0 and 1.0")
