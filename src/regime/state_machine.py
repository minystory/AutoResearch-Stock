"""레짐 상태 기계: 2일 확인(2-day confirmation)과 최소 체류(minimum stay).

밴드(MA ± 버퍼) 이탈이 확인(confirm)될 때까지 전이를 보류하고,
확인된 전이 후에도 최소 체류 기간이 지나기 전에는 빠르게 되돌아가지 않는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

import pandas as pd

from src.regime.detector import compute_metrics


class RegimePhase(StrEnum):
    """상태 기계가 표현하는 시장 국면."""

    BULLISH_STRONG = "BULLISH_STRONG"
    BULLISH_WEAK = "BULLISH_WEAK"
    TRANSITION = "TRANSITION"
    RANGE = "RANGE"
    BEARISH = "BEARISH"


@dataclass(frozen=True, slots=True)
class RegimeState:
    """한 시점의 레짐 상태 스냅샷."""

    phase: RegimePhase
    since: date
    trend_strength: float


class RegimeStateMachine:
    """MA 대비 가격 위치와 추세 강도로 국면 전이를 판정한다.

    전이 판정은 확인 대기(pending)와 최소 체류 규칙을 거치므로, 하루짜리
    스파이크로 국면이 뒤집히지 않는다.
    """

    def __init__(
        self,
        ma_window: int = 200,
        buffer: float = 0.02,
        confirm: int = 2,
        min_stay: int = 5,
        strong_threshold: float = 0.5,
    ) -> None:
        self.ma_window = ma_window
        self.buffer = buffer
        self.confirm = confirm
        self.min_stay = min_stay
        self.strong_threshold = strong_threshold
        self.reset()

    def reset(self) -> None:
        """RANGE/inside/date.min 초기 상태로 되돌린다."""
        self._confirmed_zone = "inside"
        self._pending_zone: str | None = None
        self._pending_days = 0
        self._phase = RegimePhase.RANGE
        self._since = date.min
        self._strength = 0.0

    def evaluate(self, history: pd.DataFrame, asof: date) -> RegimeState:
        """asof까지의 히스토리로 평가하고 내부 상태를 갱신한다.

        빈/짧은 윈도우에서는 현재 상태를 그대로 반환하고 진행하지 않는다.
        """
        window = history.loc[: pd.Timestamp(asof)]
        if len(window) == 0:
            return RegimeState(self._phase, self._since, self._strength)
        if self._since == date.min:
            self._since = window.index[0].date()
        if len(window) < self.ma_window + 1:
            return RegimeState(self._phase, self._since, self._strength)

        close = float(window["close"].iloc[-1])
        ma = float(window["close"].rolling(self.ma_window).mean().iloc[-1])
        if close > ma * (1.0 + self.buffer):
            zone = "above"
        elif close < ma * (1.0 - self.buffer):
            zone = "below"
        else:
            zone = "inside"

        if zone == self._confirmed_zone:
            self._pending_zone = None
            self._pending_days = 0
            return RegimeState(self._phase, self._since, self._strength)

        if zone != self._pending_zone:
            self._pending_zone = zone
            self._pending_days = 1
        else:
            self._pending_days += 1

        bars_since = int((window.index > pd.Timestamp(self._since)).sum())
        if bars_since < self.min_stay:
            # 최소 체류 전에는 이전 확정 국면 대신 TRANSITION으로 위험을 축소한다.
            return RegimeState(RegimePhase.TRANSITION, self._since, self._strength)

        if self._pending_days >= self.confirm:
            self._confirmed_zone = zone
            self._pending_zone = None
            self._pending_days = 0
            self._since = asof
            self._strength = float(compute_metrics(window).get("trend_strength", 0.0))
            self._phase = self._phase_for(zone, self._strength)
            return RegimeState(self._phase, self._since, self._strength)

        return RegimeState(RegimePhase.TRANSITION, self._since, self._strength)

    def _phase_for(self, zone: str, strength: float) -> RegimePhase:
        if zone == "above":
            return (
                RegimePhase.BULLISH_STRONG
                if strength >= self.strong_threshold
                else RegimePhase.BULLISH_WEAK
            )
        if zone == "below":
            return RegimePhase.BEARISH
        return RegimePhase.RANGE


def scan_regimes(
    index: pd.DataFrame,
    dates: Sequence[date],
    machine: RegimeStateMachine | None = None,
) -> dict[date, RegimeState]:
    """요청 구간 이전 시장 데이터로 예열해 창 시작 시점 레짐을 맞춘다.

    `dates`에 포함된 날짜만 반환하지만, 상태기계는 시장 지수의 첫 봉부터
    마지막 요청일까지 순서대로 평가한다(룩어헤드 없음). 이렇게 해야 폴드가
    RANGE에서 콜드 스타트하지 않는다.
    """
    runner = machine or RegimeStateMachine()
    runner.reset()
    wanted = set(dates)
    if not wanted:
        return {}
    last = max(wanted)
    out: dict[date, RegimeState] = {}
    for ts in index.index:
        day = ts.date()
        if day > last:
            break
        state = runner.evaluate(index, day)
        if day in wanted:
            out[day] = state
    return out
