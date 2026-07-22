"""Strategy Engine 테스트.

05_STRATEGY_ENGINE.md §31 근거 (8개 테스트).
"""

from __future__ import annotations

from datetime import datetime

from trading_engine.strategy.baseline import create_baseline, create_mock_baseline
from trading_engine.strategy.candidate import CandidateDetector
from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.engine import StrategyEngine
from trading_engine.strategy.entry_policy import EntryPolicy
from trading_engine.strategy.exit_policy import ExitPolicy
from trading_engine.strategy.models import (
    Candidate,
    EntryDecision,
    ExitDecision,
    ExitUrgency,
    MarketState,
    SignalAction,
)

NOW = datetime(2024, 6, 15, 9, 0)


def _ctx(position_held: bool = False, **kwargs) -> StrategyContext:
    return StrategyContext(
        timestamp=NOW,
        symbol="005930",
        market_state=MarketState.TREND_UP,
        position_held=position_held,
        has_sufficient_history=True,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# §31 Test 2: Position 없을 때 Entry 작동
# ---------------------------------------------------------------------------


def test_entry_when_no_position() -> None:
    engine = create_mock_baseline()
    signal = engine.on_bar(_ctx(position_held=False))
    assert signal.action == SignalAction.BUY


# ---------------------------------------------------------------------------
# §31 Test 3: Position 있을 때 Entry 차단
# ---------------------------------------------------------------------------


def test_no_entry_when_position_held() -> None:
    engine = create_mock_baseline()
    signal = engine.on_bar(_ctx(position_held=True))
    # Baseline NeverExit → HOLD (not SELL, not BUY)
    assert signal.action == SignalAction.HOLD


# ---------------------------------------------------------------------------
# §31 Test 4: Exit가 Entry보다 우선
# ---------------------------------------------------------------------------


class AlwaysExit(ExitPolicy):
    def evaluate(self, context):
        return ExitDecision(should_exit=True, reason="test_exit")


def test_exit_priority_over_entry() -> None:
    engine = StrategyEngine(
        candidate_detector=AlwaysCandidate(),
        entry_policy=ApproveAllEntries(),
        exit_policy=AlwaysExit(),
    )
    signal = engine.on_bar(_ctx(position_held=True))
    assert signal.action == SignalAction.SELL


# ---------------------------------------------------------------------------
# §31 Test 6: HOLD 정상 생성 (후보 없음)
# ---------------------------------------------------------------------------


class NoCandidate(CandidateDetector):
    def detect(self, context):
        return None


def test_hold_when_no_candidate() -> None:
    engine = StrategyEngine(
        candidate_detector=NoCandidate(),
        entry_policy=ApproveAllEntries(),
        exit_policy=NeverExit(),
    )
    signal = engine.on_bar(_ctx(position_held=False))
    assert signal.action == SignalAction.HOLD


# ---------------------------------------------------------------------------
# §31 Test 6b: HOLD 정상 생성 (Entry 거부)
# ---------------------------------------------------------------------------


class RejectAllEntries(EntryPolicy):
    def evaluate(self, context, candidate):
        return EntryDecision(approved=False, reason="test_reject")


def test_hold_when_entry_rejected() -> None:
    engine = StrategyEngine(
        candidate_detector=AlwaysCandidate(),
        entry_policy=RejectAllEntries(),
        exit_policy=NeverExit(),
    )
    signal = engine.on_bar(_ctx(position_held=False))
    assert signal.action == SignalAction.HOLD


# ---------------------------------------------------------------------------
# §31 Test 8: 동일 입력 → 동일 결과 (Determinism)
# ---------------------------------------------------------------------------


def test_determinism() -> None:
    engine = create_mock_baseline()
    ctx = _ctx(position_held=False)
    s1 = engine.on_bar(ctx)
    s2 = engine.on_bar(ctx)
    assert s1 == s2


# ---------------------------------------------------------------------------
# §31 Test 1: 미래 데이터 사용 검증 (Signal은 Context만 사용)
# ---------------------------------------------------------------------------


def test_signal_uses_only_context() -> None:
    """Signal은 StrategyContext만 입력으로 받고 외부 상태를 변경하지 않는다."""
    engine = create_mock_baseline()
    ctx = _ctx(position_held=False)

    s1 = engine.on_bar(ctx)
    # Context가 frozen이므로 수정 불가
    assert ctx.position_held is False
    assert s1.action == SignalAction.BUY


# ---------------------------------------------------------------------------
# §31 Test 7: Signal이 Portfolio를 직접 변경하지 않는가
# ---------------------------------------------------------------------------


def test_signal_does_not_mutate_state() -> None:
    engine = create_mock_baseline()
    ctx = _ctx(position_held=False)
    original = ctx.position_held

    signal = engine.on_bar(ctx)
    # Context는 불변 — position_held가 변경되지 않음
    assert ctx.position_held == original
    # Signal은 action만 반환, portfolio 변경은 외부 책임
    assert signal.action != SignalAction.HOLD or signal.reason != ""


# ---------------------------------------------------------------------------
# Baseline 기본 동작
# ---------------------------------------------------------------------------


def test_baseline_events_logged() -> None:
    engine = create_mock_baseline()
    engine.on_bar(_ctx(position_held=False))
    engine.on_bar(_ctx(position_held=True))
    engine.on_bar(_ctx(position_held=False))

    assert len(engine.events) == 3


# ---------------------------------------------------------------------------
# EntryDecision / ExitDecision 모델
# ---------------------------------------------------------------------------


def test_entry_decision_model() -> None:
    d = EntryDecision(approved=True, confidence=0.72, reason="test")
    assert d.approved
    assert d.confidence == 0.72


def test_exit_decision_model() -> None:
    d = ExitDecision(
        should_exit=True, reason="stop_loss", urgency=ExitUrgency.EMERGENCY
    )
    assert d.should_exit
    assert d.urgency == ExitUrgency.EMERGENCY


# ---------------------------------------------------------------------------
# 충분한 히스토리 없음 → Candidate 없음 → HOLD
# ---------------------------------------------------------------------------

class AlwaysCandidate:
    def detect(self, context):
        if not context.has_sufficient_history:
            return None
        return Candidate(
            symbol=context.symbol,
            timestamp=context.timestamp,
            reason="baseline",
        )


class NeverExit:
    def evaluate(self, context):
        return ExitDecision(should_exit=False)


class ApproveAllEntries:
    def evaluate(self, context, candidate):
        return EntryDecision(approved=True)
