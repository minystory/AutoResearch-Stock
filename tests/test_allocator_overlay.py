"""CoreOverlay 유휴 익스포저 ETF 경로 테스트."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

import numpy as np
import pandas as pd
import pytest

from src.backtest import engine
from src.backtest.engine import run_backtest
from src.portfolio.allocation import AllocationTarget, AllocatorConfig
from src.portfolio.risk import PortfolioRiskManager, RiskAction, RiskDecision
from src.regime.state_machine import (
    RegimePhase,
    RegimeState,
    RegimeStateMachine,
)


class _Policy:
    """국면과 무관하게 고정 목표를 돌려주는 테스트 정책."""

    def __init__(self, target: AllocationTarget) -> None:
        self._target = target

    def target(self, _phase: RegimePhase) -> AllocationTarget:
        return self._target


REDUCE_AFTER_CALLS = 65
TARGET_EXPOSURE_LOWER = 68.0
TARGET_EXPOSURE_UPPER = 72.0


class _EnterAlways:
    """항상 진입을 허용하는 테스트 리스크 매니저."""

    def evaluate(
        self, _state: object, _equity: object, *, recovery_ready: bool = False  # noqa: ARG002
    ) -> RiskDecision:
        return RiskDecision(RiskAction.ENTER)


class _EnterThenReduce:
    """일정 호출 뒤부터 REDUCE를 돌려주는 테스트 리스크 매니저."""

    def __init__(self) -> None:
        self.calls = 0

    def evaluate(
        self, _state: object, _equity: object, *, recovery_ready: bool = False  # noqa: ARG002
    ) -> RiskDecision:
        self.calls += 1
        if self.calls > REDUCE_AFTER_CALLS:
            return RiskDecision(RiskAction.REDUCE, 1.0)
        return RiskDecision(RiskAction.ENTER)


def _market(closes: list[float]) -> pd.DataFrame:
    idx = pd.date_range("2024-01-01", periods=len(closes), freq="D")
    return pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1000},
        index=idx,
    )


def _prices(codes: tuple[str, ...] = ("005930",), days: int = 90) -> dict[str, pd.DataFrame]:
    out: dict[str, pd.DataFrame] = {}
    for code in codes:
        idx = pd.date_range("2024-01-01", periods=days, freq="D")
        close = [10000.0] * days
        out[code] = pd.DataFrame(
            {
                "open": close,
                "high": [c * 1.01 for c in close],
                "low": [c * 0.99 for c in close],
                "close": close,
                "volume": [1_000_000] * days,
            },
            index=idx,
        )
    return out


def _run(
    monkeypatch: pytest.MonkeyPatch,
    target: AllocationTarget,
    risk_factory: Any,
    dispatch: Any,
    *,
    overlay_tax_exempt: bool = True,
) -> Any:
    monkeypatch.setattr(engine, "kmomentum_dispatch", dispatch)
    holding = {name: (lambda *_: "HOLD") for name in engine._KM_EXIT}  # noqa: SLF001
    monkeypatch.setattr(engine, "_KM_EXIT", holding)
    market = _market([100.0] * 90)
    prices = _prices()
    universe = {d.date(): ["005930"] for d in prices["005930"].index}
    config = AllocatorConfig(
        market=market,
        policy=_Policy(target),
        machine=RegimeStateMachine(ma_window=5, buffer=0.02, confirm=2, min_stay=1),
        risk_factory=risk_factory,
        slots_per_leg=2,
        overlay_ratio=1.0,
        overlay_tax_exempt=overlay_tax_exempt,
    )
    return run_backtest(
        prices, universe, strategy="allocator", use_kmomentum=True, allocator=config
    )


def test_core_overlay_deploys_idle_exposure_to_etf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = _run(
        monkeypatch,
        AllocationTarget(0.70, {}),
        _EnterAlways,
        lambda _df, _s: "HOLD",
    )
    assert out.summary.total_trades == 0
    assert any(v > 0 for v in out.invested)


def test_core_overlay_redeems_etf_for_stock_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = _run(
        monkeypatch,
        AllocationTarget(0.70, {"growth": 0.70}),
        _EnterAlways,
        lambda _df, _s: "BUY",
    )
    assert out.summary.total_trades >= 1
    assert out.equity_curve["equity"].iloc[-1] > 0


def test_core_overlay_liquidates_etf_on_bearish_and_portfolio_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = _run(
        monkeypatch,
        AllocationTarget(0.70, {}),
        _EnterThenReduce,
        lambda _df, _s: "HOLD",
    )
    assert out.invested[-1] == 0.0
    assert out.summary.total_fees_krw > 0


def test_core_overlay_replaces_stock_amount_one_to_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # F2 회귀: 주식 진입일에 합산 노출이 목표(70%)에 묶여야 한다(100% 초과 금지).
    out = _run(
        monkeypatch,
        AllocationTarget(0.70, {"growth": 0.70}),
        _EnterAlways,
        lambda _df, _s: "BUY",
    )
    assert out.summary.total_trades >= 1
    equity = out.equity_curve["equity"].to_numpy()
    invested = np.array(out.invested)
    ratio = invested / equity * 100.0
    # 첫 진입일(60봉 이후 첫 거래일) 합산 노출은 목표 근방이다.
    assert TARGET_EXPOSURE_LOWER < ratio[60] < TARGET_EXPOSURE_UPPER


def test_core_overlay_liquidates_etf_on_bearish_transition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # BEARISH 전이(목표 0) 경로의 전량 청산을 검증한다(REDUCE 경로와 분리).
    real_scan = engine.scan_regimes

    def _fake_scan(
        market: pd.DataFrame, dates: Sequence[date], machine: RegimeStateMachine | None
    ) -> dict[date, RegimeState]:
        states = real_scan(market, dates, machine)
        for day in list(dates)[40:]:
            states[day] = RegimeState(RegimePhase.BEARISH, day, 0.0)
        return states

    monkeypatch.setattr(engine, "scan_regimes", _fake_scan)
    out = _run(
        monkeypatch,
        AllocationTarget(0.70, {}),
        PortfolioRiskManager,
        lambda _df, _s: "HOLD",
    )
    invested = np.array(out.invested)
    assert bool((invested[:40] > 0).any())
    assert out.invested[-1] == 0.0
    assert out.summary.total_fees_krw > 0


def test_core_overlay_applies_sell_tax_when_not_exempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 세율 차이가 수수료에 반영되는지 동일 조건 2회 실행으로 비교한다.
    monkeypatch.setattr(engine, "kmomentum_dispatch", lambda _df, _s: "HOLD")
    holding = {name: (lambda *_: "HOLD") for name in engine._KM_EXIT}  # noqa: SLF001
    monkeypatch.setattr(engine, "_KM_EXIT", holding)
    market = _market([30000.0] * 90)
    prices = _prices()
    universe = {d.date(): ["005930"] for d in prices["005930"].index}

    def _run_with(exempt: bool) -> object:
        config = AllocatorConfig(
            market=market,
            policy=_Policy(AllocationTarget(0.70, {})),
            machine=RegimeStateMachine(ma_window=5, buffer=0.02, confirm=2, min_stay=1),
            risk_factory=_EnterAlways,
            slots_per_leg=2,
            overlay_ratio=1.0,
            overlay_tax_exempt=exempt,
        )
        return run_backtest(
            prices, universe, strategy="allocator", use_kmomentum=True, allocator=config
        )

    out_exempt = _run_with(True)
    out_taxed = _run_with(False)
    assert out_taxed.summary.total_fees_krw > out_exempt.summary.total_fees_krw > 0
