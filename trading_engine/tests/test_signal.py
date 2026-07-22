"""Signal Engine 테스트.

10_SIGNAL_ENGINE.md §20 근거.
"""

from __future__ import annotations

from datetime import datetime

from trading_engine.signal.engine import SignalEngine
from trading_engine.signal.entry_signal import EntrySignalDetector
from trading_engine.signal.exit_signal import ExitSignalDetector
from trading_engine.signal.models import SignalReason, SignalType
from trading_engine.signal.resolver import SignalResolver

NOW = datetime(2024, 6, 15, 9, 0)


def _features(**kwargs) -> dict:
    """기본 상승 추세 Feature."""
    base = {
        "close": 75000,
        "ma200": 65000,
        "ma50": 72000,
        "pullback_pct": -0.08,
        "trigger": True,
    }
    base.update(kwargs)
    return base


# ---------------------------------------------------------------------------
# §20.1 Trend Test: 가격 > MA200 + MA50 > MA200 → Trend OK
# ---------------------------------------------------------------------------


def test_trend_ok() -> None:
    detector = EntrySignalDetector()
    f = _features(close=75000, ma200=65000, ma50=72000)
    sig = detector.evaluate(f, "005930", NOW)
    assert sig is not None
    assert sig.signal_type == SignalType.ENTRY


# ---------------------------------------------------------------------------
# §20.4 No Entry: Trend FAIL → NO SIGNAL
# ---------------------------------------------------------------------------


def test_no_entry_trend_fail() -> None:
    detector = EntrySignalDetector()
    f = _features(close=60000, ma200=65000)
    sig = detector.evaluate(f, "005930", NOW)
    assert sig is None


# ---------------------------------------------------------------------------
# Pullback 범위 초과 → No Entry
# ---------------------------------------------------------------------------


def test_no_entry_pullback_too_deep() -> None:
    detector = EntrySignalDetector()
    f = _features(pullback_pct=-0.20)  # -20% → min=-15% 초과
    sig = detector.evaluate(f, "005930", NOW)
    assert sig is None


# ---------------------------------------------------------------------------
# Trigger 없음 → No Entry
# ---------------------------------------------------------------------------


def test_no_entry_no_trigger() -> None:
    detector = EntrySignalDetector()
    f = _features(trigger=False)
    sig = detector.evaluate(f, "005930", NOW)
    assert sig is None


# ---------------------------------------------------------------------------
# Exit: Trend Failure → EXIT
# ---------------------------------------------------------------------------


def test_exit_trend_failure() -> None:
    detector = ExitSignalDetector()
    f = {"close": 60000, "ma200": 65000}
    sig = detector.evaluate(f, "005930", NOW)
    assert sig is not None
    assert sig.signal_type == SignalType.EXIT
    assert sig.reason == SignalReason.EXIT_SIGNAL


# ---------------------------------------------------------------------------
# Exit: Time Exit
# ---------------------------------------------------------------------------


def test_exit_time_exit() -> None:
    detector = ExitSignalDetector(max_holding_days=30)
    sig = detector.evaluate({"close": 75000, "ma200": 65000}, "005930", NOW, holding_days=35)
    assert sig is not None
    assert sig.reason == SignalReason.TIME_EXIT


def test_no_time_exit_within_limit() -> None:
    detector = ExitSignalDetector(max_holding_days=60)
    sig = detector.evaluate({"close": 75000, "ma200": 65000}, "005930", NOW, holding_days=20)
    assert sig is None


# ---------------------------------------------------------------------------
# SignalResolver: 우선순위
# ---------------------------------------------------------------------------


def test_resolver_entry_only() -> None:
    resolver = SignalResolver()
    sig = SignalEngine().evaluate(_features(), "005930", NOW)
    assert sig.signal_type == SignalType.ENTRY


def test_resolver_no_signals() -> None:
    engine = SignalEngine()
    sig = engine.evaluate({"close": 70000, "ma200": 65000, "trigger": False}, "005930", NOW)
    assert sig.signal_type == SignalType.HOLD


# ---------------------------------------------------------------------------
# §20.5 Look-ahead: 동일 입력 → 동일 결과
# ---------------------------------------------------------------------------


def test_determinism() -> None:
    engine = SignalEngine()
    f = _features()
    s1 = engine.evaluate(f, "005930", NOW)
    s2 = engine.evaluate(f, "005930", NOW)
    assert s1 == s2
