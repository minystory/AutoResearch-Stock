"""allocator 전략의 엔진 통합 테스트 (노출 상한·리스크 게이트·레짐 선택)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pandas as pd
import pytest

from src.backtest import engine
from src.backtest.engine import run_backtest
from src.backtest.summary import BacktestOutput
from src.portfolio.allocation import AllocationTarget, AllocatorConfig
from src.portfolio.risk import PortfolioRiskManager, RiskAction, RiskDecision
from src.regime.state_machine import RegimePhase, RegimeStateMachine, scan_regimes
from src.rule_engine.exit import ExitReason

REDUCE_AFTER_CALLS = 65
REDUCE_LATE_CALL = 80


class _Policy:
    """국면과 무관하게 고정 목표를 돌려주는 테스트 정책."""

    def __init__(self, target: AllocationTarget) -> None:
        self._target = target

    def target(self, _phase: RegimePhase) -> AllocationTarget:
        return self._target


def _market(closes: list[float]) -> pd.DataFrame:
    idx = pd.date_range("2024-01-01", periods=len(closes), freq="D")
    return pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1000},
        index=idx,
    )


def _prices(
    codes: tuple[str, ...] = ("005930",), days: int = 90
) -> dict[str, pd.DataFrame]:
    idx = pd.date_range("2024-01-01", periods=days, freq="D")
    close = [10000.0] * days
    frame = pd.DataFrame(
        {
            "open": close,
            "high": [c * 1.01 for c in close],
            "low": [c * 0.99 for c in close],
            "close": close,
            "volume": [1_000_000] * days,
        },
        index=idx,
    )
    return dict.fromkeys(codes, frame)


def _run(
    monkeypatch: pytest.MonkeyPatch,
    policy: _Policy,
    risk_factory: Callable[[], Any],
    closes: list[float],
    codes: tuple[str, ...] = ("005930",),
) -> BacktestOutput:
    monkeypatch.setattr(engine, "kmomentum_dispatch", lambda _df, _s: "BUY")
    prices = _prices(codes)
    universe = {d.date(): list(codes) for d in prices[codes[0]].index}
    config = AllocatorConfig(
        market=_market(closes),
        policy=policy,
        machine=RegimeStateMachine(
            ma_window=5, buffer=0.02, confirm=2, min_stay=1, strong_threshold=0.0
        ),
        risk_factory=risk_factory,
    )
    return run_backtest(
        prices,
        universe,
        strategy="allocator",
        use_kmomentum=True,
        allocator=config,
    )


class _PhasePolicy:
    """국면에 따라 목표가 바뀌는 테스트 정책 (레짐 하향/상향 시나리오용)."""

    def target(self, phase: RegimePhase) -> AllocationTarget:
        if phase is RegimePhase.RANGE:
            return AllocationTarget(0.50, {"vcp": 0.50})
        if phase is RegimePhase.BULLISH_STRONG:
            return AllocationTarget(0.70, {"growth": 0.40, "vcp": 0.30})
        return AllocationTarget(0.0, {})


def test_zero_exposure_blocks_all_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    closes = [100.0] * 70 + [105.0] * 20
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.0, {})),
        PortfolioRiskManager,
        closes,
    )
    assert out.summary.total_trades == 0


def test_target_exposure_caps_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    closes = [100.0] * 70 + [105.0] * 20
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.05, {"growth": 0.05})),
        PortfolioRiskManager,
        closes,
    )
    assert out.summary.total_trades == 0


def test_reduce_liquidates_at_close_and_blocks_same_day_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _ReduceAfterThirdDay:
        """60봉 확보 후 일정 호출부터 REDUCE를 돌려주는 테스트 리스크 매니저."""

        def __init__(self) -> None:
            self.calls = 0

        def evaluate(self, _state: object, _equity: object) -> RiskDecision:
            self.calls += 1
            # 60봉이 쌓여야 진입이 가능하므로 그 이후부터 강제 청산을 건다.
            if self.calls >= REDUCE_AFTER_CALLS:
                return RiskDecision(RiskAction.REDUCE, 1.0)
            return RiskDecision(RiskAction.ENTER)

    closes = [100.0] * 70 + [105.0] * 20
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.70, {"growth": 0.70})),
        _ReduceAfterThirdDay,
        closes,
    )
    assert out.summary.total_trades == 1
    assert out.trades[0].exit_reason is ExitReason.PORTFOLIO_STOP


def test_leg_cap_counts_same_day_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    class _ReduceAfterEntries:
        """진입이 가능해진 뒤 일정 호출부터 REDUCE를 돌려주는 테스트 리스크 매니저."""

        def __init__(self) -> None:
            self.calls = 0

        def evaluate(self, _state: object, _equity: object) -> RiskDecision:
            self.calls += 1
            if self.calls >= REDUCE_AFTER_CALLS:
                return RiskDecision(RiskAction.REDUCE, 1.0)
            return RiskDecision(RiskAction.ENTER)

    closes = [100.0] * 70 + [105.0] * 20
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.40, {"growth": 0.40})),
        _ReduceAfterEntries,
        closes,
        codes=("005930", "000660"),
    )
    assert out.summary.total_trades == 1


def test_exposure_cap_counts_carried_legs_after_regime_upgrade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _ReduceLate:
        """예열·레짐 전환 뒤 늦게 REDUCE를 돌려주는 테스트 리스크 매니저."""

        def __init__(self) -> None:
            self.calls = 0

        def evaluate(self, _state: object, _equity: object) -> RiskDecision:
            self.calls += 1
            if self.calls >= REDUCE_LATE_CALL:
                return RiskDecision(RiskAction.REDUCE, 1.0)
            return RiskDecision(RiskAction.ENTER)

    closes = [100.0] * 70 + [100.0 * (1.02**i) for i in range(1, 21)]
    market = _market(closes)
    states = scan_regimes(
        market,
        list(market.index.date),
        RegimeStateMachine(
            ma_window=5, buffer=0.02, confirm=2, min_stay=1, strong_threshold=0.0
        ),
    )
    assert RegimePhase.BULLISH_STRONG in {state.phase for state in states.values()}

    out = _run(
        monkeypatch,
        _PhasePolicy(),
        _ReduceLate,
        closes,
        codes=("005930", "000660", "035420"),
    )
    # RANGE에서 vcp 2건(0.50)을 보유한 뒤 BULLISH_STRONG growth 주문은
    # 0.75 > 0.70이라 거절되어야 한다(레짐 상향 시 노출 상한).
    traded = {trade.code for trade in out.trades}
    assert "035420" not in traded
    assert traded <= {"005930", "000660"}


def test_allocator_rejects_scaled_entry() -> None:
    prices = _prices()
    universe = {d.date(): ["005930"] for d in prices["005930"].index}
    config = AllocatorConfig(
        market=_market([100.0] * 70),
        policy=_Policy(AllocationTarget(0.70, {"growth": 0.70})),
        machine=RegimeStateMachine(ma_window=5),
        risk_factory=PortfolioRiskManager,
    )
    with pytest.raises(ValueError):
        run_backtest(
            prices,
            universe,
            strategy="allocator",
            use_kmomentum=True,
            allocator=config,
            scaled_entry=True,
        )
