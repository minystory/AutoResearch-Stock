"""가격 돌파(Breakout) 매매 후보 검출기."""

from __future__ import annotations

import math
from dataclasses import dataclass

from trading_engine.strategy.candidate import CandidateDetector
from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.models import Candidate


def _to_finite(raw: object) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) else None
    return None


@dataclass(frozen=True)
class BreakoutParameters:
    """직전 N봉 고점 돌파 후보 검출 파라미터."""

    lookback_bars: int = 20
    min_rvol_med20: float = 1.2
    min_close_position: float = 0.6
    require_bullish_bar: bool = True
    max_extension_atr: float | None = None

    def __post_init__(self) -> None:
        if self.lookback_bars not in {20, 55}:
            raise ValueError(f"lookback_bars는 20 또는 55만 지원합니다: {self.lookback_bars}")
        if self.min_rvol_med20 < 0.0:
            raise ValueError(f"min_rvol_med20은 0 이상이어야 합니다: {self.min_rvol_med20}")
        if not (0.0 <= self.min_close_position <= 1.0):
            raise ValueError(
                f"min_close_position은 [0, 1] 범위여야 합니다: {self.min_close_position}"
            )
        if self.max_extension_atr is not None and self.max_extension_atr <= 0.0:
            raise ValueError(
                f"max_extension_atr는 양수여야 합니다: {self.max_extension_atr}"
            )


class BreakoutCandidate(CandidateDetector):
    """직전 N봉 최고가 돌파 + 거래량·마감강도 확인 후보 검출기."""

    def __init__(self, params: BreakoutParameters | None = None) -> None:
        self._p = params or BreakoutParameters()

    def _passes_bar_filters(
        self, features: dict[str, object], close: float, prev_high: float
    ) -> bool:
        if self._p.require_bullish_bar:
            body = _to_finite(features.get("body_pct"))
            if body is None or body <= 0.0:
                return False
        if self._p.max_extension_atr is not None:
            atr_14 = _to_finite(features.get("atr_14"))
            if atr_14 is None or atr_14 <= 0.0:
                return False
            if (close - prev_high) / atr_14 > self._p.max_extension_atr:
                return False
        return True

    def detect(self, context: StrategyContext) -> Candidate | None:
        if not context.has_sufficient_history or context.position_held:
            return None
        f = context.features or {}
        close = _to_finite(f.get("close"))
        prev_high = _to_finite(f.get(f"prev_high_{self._p.lookback_bars}"))
        rvol = _to_finite(f.get("rvol_med_20"))
        close_pos = _to_finite(f.get("close_position"))
        if close is None or prev_high is None or rvol is None or close_pos is None:
            return None
        if (
            close <= prev_high
            or rvol < self._p.min_rvol_med20
            or close_pos < self._p.min_close_position
        ):
            return None
        if not self._passes_bar_filters(f, close, prev_high):
            return None

        return Candidate(
            symbol=context.symbol,
            timestamp=context.timestamp,
            reason=(
                f"breakout_{self._p.lookback_bars}: "
                f"close={close:.0f}>prev_high={prev_high:.0f}, rvol={rvol:.2f}"
            ),
            market_state=context.market_state,
        )
