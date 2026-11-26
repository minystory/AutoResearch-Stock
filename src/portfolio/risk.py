"""포트폴리오 수준 리스크 결정: 일일 손실, 낙폭 래치, 레짐 게이트.

일일 손실과 포트폴리오 드로다운, 레짐 국면에 따라 신규 진입 중단
(``STOP_NEW_ENTRIES``) 또는 감축(``REDUCE``) 여부를 결정한다.

``equity``는 오래된 값에서 최신 값 순의 종가 순자산 시퀀스이며,
호출자가 as-of 시점까지의 올바른 슬라이스를 넘긴다(룩어헤드 없음).
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from src.regime.state_machine import RegimePhase, RegimeState

BULLISH = (RegimePhase.BULLISH_STRONG, RegimePhase.BULLISH_WEAK)


class RiskAction(StrEnum):
    """리스크 레이어가 내릴 수 있는 액션."""

    ENTER = "ENTER"
    HOLD = "HOLD"
    REDUCE = "REDUCE"
    STOP_NEW_ENTRIES = "STOP_NEW_ENTRIES"


@dataclass(frozen=True, slots=True)
class RiskDecision:
    """단일 평가의 리스크 결정."""

    action: RiskAction
    reduction_pct: float = 0.0


class PortfolioRiskManager:
    """일일 손실, 드로다운 래치, 레짐 게이트를 결합한 리스크 관리자.

    드로다운 래치는 래치 이후 처음으로 비-불 국면에서
    불 국면(BULLISH_STRONG/BULLISH_WEAK)으로 전이할 때만 해제된다.
    이미 래치된 상태에서 불 국면이 유지되면 ``REDUCE``가 유지된다.
    ``dd_recovery_cooldown_days``를 지정하면 동일 불 국면 안에서도
    쿨다운 경과 + ``recovery_ready`` 충족 시 2차 해제가 가능하다.
    """

    def __init__(
        self,
        max_daily_loss_pct: float = 0.03,
        portfolio_dd_stop: float = 0.12,
        dd_recovery_cooldown_days: int | None = None,
    ) -> None:
        if dd_recovery_cooldown_days is not None and (
            isinstance(dd_recovery_cooldown_days, bool)
            or not isinstance(dd_recovery_cooldown_days, int)
            or dd_recovery_cooldown_days < 1
        ):
            raise ValueError("dd_recovery_cooldown_days must be None or an integer >= 1")
        self.max_daily_loss_pct = max_daily_loss_pct
        self.portfolio_dd_stop = portfolio_dd_stop
        self.dd_recovery_cooldown_days = dd_recovery_cooldown_days
        self._dd_latched = False
        self._latch_bars = 0
        self._last_phase: RegimePhase | None = None

    def evaluate(
        self, state: RegimeState, equity: Sequence[float], *, recovery_ready: bool = False
    ) -> RiskDecision:
        """주어진 국면과 순자산 시계열에 대한 리스크 결정을 반환한다.

        양수 값만 유효 표본으로 사용하며, 전부 비어 있으면 ``ENTER``다.
        마지막 순자산이 0 이하(전액 손실)면 ``REDUCE``로 fail-closed 처리한다.
        드로다운은 마지막 N개 종가의 러닝 피크 대비로 계산한다.
        """
        if len(equity) > 0 and float(equity[-1]) <= 0:
            self._dd_latched = True
            return RiskDecision(RiskAction.REDUCE, 1.0)

        values = [float(v) for v in equity if v > 0]
        if not values:
            return RiskDecision(RiskAction.ENTER)

        if self._dd_latched:
            self._latch_bars += 1
        else:
            self._latch_bars = 0

        peak = max(values)
        drawdown = values[-1] / peak - 1.0
        was_latched = self._dd_latched
        if drawdown <= -self.portfolio_dd_stop:
            self._dd_latched = True

        was_non_bullish = self._last_phase is not None and self._last_phase not in BULLISH
        self._last_phase = state.phase
        if was_latched and was_non_bullish and state.phase in BULLISH:
            self._dd_latched = False
            self._latch_bars = 0
        if (
            self._dd_latched
            and self.dd_recovery_cooldown_days is not None
            and state.phase in BULLISH
            and recovery_ready
            and self._latch_bars >= self.dd_recovery_cooldown_days
        ):
            self._dd_latched = False
            self._latch_bars = 0

        if self._dd_latched:
            return RiskDecision(RiskAction.REDUCE, 1.0)

        if len(values) > 1 and values[-1] / values[-2] - 1.0 <= -self.max_daily_loss_pct:
            return RiskDecision(RiskAction.STOP_NEW_ENTRIES)
        if state.phase is RegimePhase.BEARISH:
            return RiskDecision(RiskAction.STOP_NEW_ENTRIES)
        return RiskDecision(RiskAction.ENTER)
