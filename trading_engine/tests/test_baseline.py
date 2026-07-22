"""RSI+CCI Baseline 전략 테스트.

테스트 계획: docs/plans/V2/BASELINE_TEST_PLAN.md
"""

from __future__ import annotations

from datetime import datetime

from trading_engine.strategy.baseline import create_baseline
from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.models import SignalAction

NOW = datetime(2024, 6, 15, 9, 0)


def _ctx(**kwargs) -> StrategyContext:
    defaults = {
        "timestamp": NOW,
        "symbol": "005930",
        "position_held": False,
        "has_sufficient_history": True,
    }
    defaults.update(kwargs)
    return StrategyContext(**defaults)


# ---------------------------------------------------------------------------
# T1: ENTRY — RSI<35 AND CCI<-100 → BUY
# ---------------------------------------------------------------------------


def test_entry_oversold() -> None:
    engine = create_baseline()
    ctx = _ctx(features={"rsi_14": 28.0, "cci_20": -145.0})
    signal = engine.on_bar(ctx)
    assert signal.action == SignalAction.BUY
    assert "oversold" in signal.reason


# ---------------------------------------------------------------------------
# T2: NO ENTRY — RSI >= 35 → HOLD
# ---------------------------------------------------------------------------


def test_no_entry_rsi_ok() -> None:
    engine = create_baseline()
    ctx = _ctx(features={"rsi_14": 40.0, "cci_20": -145.0})
    signal = engine.on_bar(ctx)
    assert signal.action == SignalAction.HOLD


# ---------------------------------------------------------------------------
# T3: NO ENTRY — CCI >= -100 → HOLD
# ---------------------------------------------------------------------------


def test_no_entry_cci_ok() -> None:
    engine = create_baseline()
    ctx = _ctx(features={"rsi_14": 28.0, "cci_20": -80.0})
    signal = engine.on_bar(ctx)
    assert signal.action == SignalAction.HOLD


# ---------------------------------------------------------------------------
# T4: NO ENTRY — position_held → HOLD (Exit가 아니라 Entry 차단)
# ---------------------------------------------------------------------------


def test_no_entry_while_holding() -> None:
    engine = create_baseline()
    ctx = _ctx(
        features={"rsi_14": 28.0, "cci_20": -145.0},
        position_held=True,
        entry_price=70000.0,
        current_price=71000.0,
    )
    signal = engine.on_bar(ctx)
    # RSI 45, CCI 0 → Exit 조건 아님 → HOLD
    assert signal.action == SignalAction.HOLD


# ---------------------------------------------------------------------------
# T5: EXIT — RSI > 55 → SELL
# ---------------------------------------------------------------------------


def test_exit_rsi_overbought() -> None:
    engine = create_baseline()
    ctx = _ctx(
        features={"rsi_14": 62.0, "cci_20": 50.0},
        position_held=True,
        entry_price=70000.0,
        current_price=73000.0,
    )
    signal = engine.on_bar(ctx)
    assert signal.action == SignalAction.SELL
    assert "rsi_overbought" in signal.reason


# ---------------------------------------------------------------------------
# T6: EXIT — CCI > 100 → SELL
# ---------------------------------------------------------------------------


def test_exit_cci_overbought() -> None:
    engine = create_baseline()
    ctx = _ctx(
        features={"rsi_14": 45.0, "cci_20": 120.0},
        position_held=True,
        entry_price=70000.0,
        current_price=72000.0,
    )
    signal = engine.on_bar(ctx)
    assert signal.action == SignalAction.SELL
    assert "cci_overbought" in signal.reason


# ---------------------------------------------------------------------------
# T7: STOP LOSS — -2% → SELL
# ---------------------------------------------------------------------------


def test_exit_stop_loss() -> None:
    engine = create_baseline()
    ctx = _ctx(
        features={"rsi_14": 45.0, "cci_20": 50.0},
        position_held=True,
        entry_price=70000.0,
        current_price=68500.0,  # -2.14%
    )
    signal = engine.on_bar(ctx)
    assert signal.action == SignalAction.SELL
    assert "stop_loss" in signal.reason


# ---------------------------------------------------------------------------
# T8: NO EXIT — 조건 미충족 → HOLD
# ---------------------------------------------------------------------------


def test_hold_normal() -> None:
    engine = create_baseline()
    ctx = _ctx(
        features={"rsi_14": 45.0, "cci_20": 0.0},
        position_held=True,
        entry_price=70000.0,
        current_price=71000.0,  # +1.4%
    )
    signal = engine.on_bar(ctx)
    assert signal.action == SignalAction.HOLD


# ---------------------------------------------------------------------------
# T9: Determinism
# ---------------------------------------------------------------------------


def test_determinism() -> None:
    engine = create_baseline()
    ctx = _ctx(features={"rsi_14": 28.0, "cci_20": -145.0})
    s1 = engine.on_bar(ctx)
    s2 = engine.on_bar(ctx)
    assert s1 == s2
