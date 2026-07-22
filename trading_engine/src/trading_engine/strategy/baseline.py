"""Baseline 전략 — RSI + CCI Mean Reversion.

사용자 명세 기반 (2026-07-21):
  ENTRY: RSI < 35 AND CCI < -100
  EXIT:  RSI > 55 OR CCI > 100
  STOP:  -2%
"""

from __future__ import annotations

from trading_engine.strategy.candidate import CandidateDetector
from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.engine import Strategy, StrategyEngine
from trading_engine.strategy.entry_policy import EntryPolicy
from trading_engine.strategy.exit_policy import ExitPolicy
from trading_engine.strategy.models import (
    Candidate,
    EntryDecision,
    ExitDecision,
    MarketState,
)


class RsiCciCandidate(CandidateDetector):
    """RSI < 35 AND CCI < -100 → 후보 (Mean Reversion)."""

    def __init__(
        self,
        rsi_entry: float = 35.0,
        cci_entry: float = -100.0,
    ) -> None:
        self._rsi_entry = rsi_entry
        self._cci_entry = cci_entry

    def detect(self, context: StrategyContext) -> Candidate | None:
        if not context.has_sufficient_history:
            return None
        if context.position_held:
            return None

        f = context.features or {}
        rsi = f.get("rsi_14")
        cci = f.get("cci_20")

        if rsi is None or cci is None:
            return None

        if rsi < self._rsi_entry and cci < self._cci_entry:
            return Candidate(
                symbol=context.symbol,
                timestamp=context.timestamp,
                reason=f"oversold: RSI={rsi:.1f}, CCI={cci:.1f}",
                market_state=context.market_state,
            )
        return None


class RsiCciExit(ExitPolicy):
    """RSI > 55 OR CCI > 100 OR -2% Stop → 청산."""

    def __init__(
        self,
        rsi_exit: float = 55.0,
        cci_exit: float = 100.0,
        stop_loss_pct: float = -0.02,
    ) -> None:
        self._rsi_exit = rsi_exit
        self._cci_exit = cci_exit
        self._stop_loss_pct = stop_loss_pct

    def evaluate(self, context: StrategyContext) -> ExitDecision:
        f = context.features or {}
        rsi = f.get("rsi_14")
        cci = f.get("cci_20")

        if context.entry_price > 0 and context.current_price > 0:
            pnl_pct = (context.current_price - context.entry_price) / context.entry_price
            if pnl_pct <= self._stop_loss_pct:
                return ExitDecision(
                    should_exit=True,
                    reason=f"stop_loss: {pnl_pct:.1%}",
                )

        if rsi is not None and rsi > self._rsi_exit:
            return ExitDecision(
                should_exit=True,
                reason=f"rsi_overbought: {rsi:.1f}",
            )

        if cci is not None and cci > self._cci_exit:
            return ExitDecision(
                should_exit=True,
                reason=f"cci_overbought: {cci:.1f}",
            )

        return ExitDecision(should_exit=False, reason="holding")


class ApproveCandidates(EntryPolicy):
    """후보 승인 (Baseline)."""

    def evaluate(self, context: StrategyContext, candidate: Candidate) -> EntryDecision:
        return EntryDecision(approved=True, reason=candidate.reason)


def create_baseline() -> StrategyEngine:
    """RSI+CCI Mean Reversion Baseline."""
    return StrategyEngine(
        candidate_detector=RsiCciCandidate(),
        entry_policy=ApproveCandidates(),
        exit_policy=RsiCciExit(),
    )


def create_mock_baseline() -> StrategyEngine:
    """엔진 검증용 Mock Baseline (AlwaysCandidate)."""

    class AlwaysCandidate(CandidateDetector):
        def detect(self, context: StrategyContext) -> Candidate | None:
            if not context.has_sufficient_history:
                return None
            return Candidate(
                symbol=context.symbol,
                timestamp=context.timestamp,
                reason="baseline",
                market_state=context.market_state,
            )

    class ApproveAllEntries(EntryPolicy):
        def evaluate(self, context, candidate):
            return EntryDecision(approved=True, reason="baseline")

    class NeverExit(ExitPolicy):
        def evaluate(self, context):
            return ExitDecision(should_exit=False, reason="baseline_hold")

    return StrategyEngine(
        candidate_detector=AlwaysCandidate(),
        entry_policy=ApproveAllEntries(),
        exit_policy=NeverExit(),
    )
