from datetime import date

import pytest

from src.portfolio.risk import PortfolioRiskManager, RiskAction
from src.regime.state_machine import RegimePhase, RegimeState


def _state(phase: RegimePhase) -> RegimeState:
    return RegimeState(phase, date(2024, 1, 1), 0.5)


def test_bearish_blocks_new_entries_without_forced_selling() -> None:
    decision = PortfolioRiskManager().evaluate(_state(RegimePhase.BEARISH), [1_000_000.0])
    assert decision.action is RiskAction.STOP_NEW_ENTRIES
    assert decision.reduction_pct == 0.0


def test_daily_loss_stops_entries_without_liquidating() -> None:
    manager = PortfolioRiskManager()
    decision = manager.evaluate(_state(RegimePhase.BULLISH_STRONG), [1_000_000.0, 970_000.0])
    assert decision.action is RiskAction.STOP_NEW_ENTRIES
    assert decision.reduction_pct == 0.0


def test_zero_equity_fails_closed() -> None:
    decision = PortfolioRiskManager().evaluate(
        _state(RegimePhase.BULLISH_STRONG), [1_000_000.0, 0.0]
    )
    assert decision.action is RiskAction.REDUCE


def test_drawdown_liquidates_until_new_bullish_transition() -> None:
    manager = PortfolioRiskManager()
    assert manager.evaluate(_state(RegimePhase.RANGE), [1_000_000.0]).action is RiskAction.ENTER

    drawdown = manager.evaluate(_state(RegimePhase.RANGE), [1_000_000.0, 870_000.0])
    assert drawdown.action is RiskAction.REDUCE
    assert drawdown.reduction_pct == pytest.approx(1.0)

    still_latched = manager.evaluate(_state(RegimePhase.RANGE), [870_000.0, 880_000.0])
    assert still_latched.action is RiskAction.REDUCE

    returned = manager.evaluate(
        _state(RegimePhase.BULLISH_STRONG), [880_000.0, 890_000.0]
    )
    assert returned.action is RiskAction.ENTER


def test_drawdown_latch_holds_when_already_bullish() -> None:
    manager = PortfolioRiskManager()
    manager.evaluate(_state(RegimePhase.BULLISH_STRONG), [1_000_000.0])
    manager.evaluate(_state(RegimePhase.BULLISH_STRONG), [1_000_000.0, 870_000.0])

    decision = manager.evaluate(
        _state(RegimePhase.BULLISH_STRONG), [870_000.0, 880_000.0]
    )
    assert decision.action is RiskAction.REDUCE
