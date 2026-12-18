"""CCI9 A2 눌림목 매수 전략 — KOSPI 개별주용 (Trading Engine V2).

진입: Lambert CCI(9)가 -100 이하로 진입한 뒤 -100을 상향 돌파(A2)
      AND 당일 거래량 >= 20일 평균 거래량(volume_ratio_20 >= 1.0).
      CoreRegime v2/BacktestEngine RegimeGate와 MarketState로 시장 레짐을 통제한다.
청산: ATR 기반 손절(-2.0 * atr_pct), MA20 이탈, CCI9 > 100, 20영업일 시간손절.
포지션: 1회 단일 BUY(분할 매수 없음, allow_pyramiding=False).
"""

from __future__ import annotations

import math

from trading_engine.strategy.candidate import CandidateDetector
from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.engine import StrategyEngine
from trading_engine.strategy.entry_policy import EntryPolicy
from trading_engine.strategy.exit_policy import ExitPolicy
from trading_engine.strategy.models import (
    Candidate,
    EntryDecision,
    ExitDecision,
    MarketState,
    StrategyConfig,
)


class Cci9PullbackCandidate(CandidateDetector):
    """CCI9 A2: 전일 <= -100 AND 당일 > -100 → 후보."""

    def __init__(self, cci_entry: float = -100.0, volume_ratio_min: float = 1.0) -> None:
        self._cci_entry = cci_entry
        self._volume_ratio_min = volume_ratio_min

    def detect(self, context: StrategyContext) -> Candidate | None:  # noqa: PLR0911
        if not context.has_sufficient_history or context.position_held:
            return None
        f = context.features or {}
        cur = f.get("cci_9")
        prev = f.get("cci_9_prev")
        if cur is None or prev is None:
            return None
        try:
            cur_v = float(cur)
            prev_v = float(prev)
        except (TypeError, ValueError):
            return None
        if not (math.isfinite(cur_v) and math.isfinite(prev_v)):
            return None
        if not (prev_v <= self._cci_entry < cur_v):
            return None
        # 거래량 동반: 당일 거래량/20일 평균 거래량 >= volume_ratio_min (결측 fail-closed)
        vol_raw = f.get("volume_ratio_20")
        if vol_raw is None:
            return None
        try:
            vol_ratio = float(vol_raw)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(vol_ratio) or vol_ratio < self._volume_ratio_min:
            return None
        return Candidate(
            symbol=context.symbol,
            timestamp=context.timestamp,
            reason=(
                f"cci9_a2: prev={prev_v:.1f} -> cur={cur_v:.1f}, "
                f"vol_ratio={vol_ratio:.2f}"
            ),
            market_state=context.market_state,
        )


class Cci9PullbackEntryPolicy(EntryPolicy):
    """시장 레짐 가드: TREND_DOWN/HIGH_VOLATILITY 진입 차단."""

    def __init__(
        self,
        blocked_states: tuple[MarketState, ...] = (
            MarketState.TREND_DOWN,
            MarketState.HIGH_VOLATILITY,
        ),
    ) -> None:
        self._blocked = blocked_states

    def evaluate(self, context: StrategyContext, candidate: Candidate) -> EntryDecision:
        if context.market_state in self._blocked:
            return EntryDecision(
                approved=False,
                reason=f"regime_blocked: {context.market_state.value}",
            )
        return EntryDecision(approved=True, reason=candidate.reason, confidence=0.6)


class Cci9PullbackExitPolicy(ExitPolicy):
    """ATR 손절 + MA20 추세 이탈 + CCI9 과열 + 시간손절 청산 정책."""

    def __init__(
        self,
        atr_stop_mult: float = 2.0,
        cci_exit: float = 100.0,
        time_stop_bars: int = 20,
    ) -> None:
        self._atr_stop_mult = atr_stop_mult
        self._cci_exit = cci_exit
        self._time_stop_bars = time_stop_bars

    def evaluate(self, context: StrategyContext) -> ExitDecision:
        f = context.features or {}
        # 1) ATR 기반 손절
        if context.entry_price > 0.0 and context.current_price > 0.0:
            pnl_pct = (context.current_price - context.entry_price) / context.entry_price
            atr_pct_raw = f.get("atr_pct")
            try:
                atr_pct = float(atr_pct_raw) if atr_pct_raw is not None else None
            except (TypeError, ValueError):
                atr_pct = None
            if (
                atr_pct is not None
                and math.isfinite(atr_pct)
                and atr_pct > 0.0
                and pnl_pct <= -self._atr_stop_mult * atr_pct
            ):
                return ExitDecision(
                    should_exit=True,
                    reason=f"atr_stop: pnl={pnl_pct:.2%}, atr={atr_pct:.2%}",
                )
        # 2) MA20 추세 이탈
        close_ma20_raw = f.get("close_ma20")
        try:
            close_ma20 = (
                float(close_ma20_raw) if close_ma20_raw is not None else None
            )
        except (TypeError, ValueError):
            close_ma20 = None
        if close_ma20 is not None and math.isfinite(close_ma20) and close_ma20 < 0.0:
            return ExitDecision(
                should_exit=True, reason=f"trend_break: close_ma20={close_ma20:.3f}"
            )
        # 3) CCI9 과열(평균회귀 완료)
        cci_raw = f.get("cci_9")
        try:
            cci_val = float(cci_raw) if cci_raw is not None else None
        except (TypeError, ValueError):
            cci_val = None
        if cci_val is not None and math.isfinite(cci_val) and cci_val > self._cci_exit:
            return ExitDecision(
                should_exit=True, reason=f"cci_overbought: {cci_val:.1f}"
            )
        # 4) 시간손절
        if context.bars_since_entry >= self._time_stop_bars:
            return ExitDecision(
                should_exit=True,
                reason=f"time_stop: bars={context.bars_since_entry}",
            )
        return ExitDecision(should_exit=False, reason="holding")


def create_cci9_pullback(
    *,
    cci_entry: float = -100.0,
    volume_ratio_min: float = 1.0,
    atr_stop_mult: float = 2.0,
    cci_exit: float = 100.0,
    time_stop_bars: int = 20,
) -> StrategyEngine:
    """CCI9 A2 눌림목 전략 팩토리 (Baseline과 독립)."""
    return StrategyEngine(
        candidate_detector=Cci9PullbackCandidate(
            cci_entry=cci_entry, volume_ratio_min=volume_ratio_min
        ),
        entry_policy=Cci9PullbackEntryPolicy(),
        exit_policy=Cci9PullbackExitPolicy(
            atr_stop_mult=atr_stop_mult,
            cci_exit=cci_exit,
            time_stop_bars=time_stop_bars,
        ),
        config=StrategyConfig(
            min_history_bars=120,
            allow_short=False,
            allow_pyramiding=False,
            cooldown_bars=1,
            min_confidence=0.5,
        ),
    )
