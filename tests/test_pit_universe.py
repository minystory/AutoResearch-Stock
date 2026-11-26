"""Point-in-Time 유니버스 테스트 (생존편향 방지·탈락 보유 정상 청산)."""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from scripts.build_pit_universe import build_pit_snapshots
from scripts.compare_kmomentum_s003 import make_universe_pit
from src.backtest import engine
from src.backtest.engine import run_backtest
from src.portfolio.allocation import AllocationTarget, AllocatorConfig
from src.portfolio.risk import RiskAction, RiskDecision
from src.regime.state_machine import RegimePhase, RegimeStateMachine


def _frame(days: int = 90) -> pd.DataFrame:
    idx = pd.bdate_range("2024-01-01", periods=days)
    close = [10000.0] * days
    return pd.DataFrame(
        {
            "open": close,
            "high": [c * 1.01 for c in close],
            "low": [c * 0.99 for c in close],
            "close": close,
            "volume": [1_000_000] * days,
        },
        index=idx,
    )


def _market(days: int = 90) -> pd.DataFrame:
    idx = pd.bdate_range("2024-01-01", periods=days)
    close = [100.0] * days
    return pd.DataFrame(
        {"open": close, "high": close, "low": close, "close": close, "volume": 1000},
        index=idx,
    )


def test_pit_universe_excludes_future_constituents_and_prevents_survivorship_bias() -> None:
    prices = {"005930": _frame(), "000660": _frame()}
    days = sorted({ts.date() for df in prices.values() for ts in df.index})
    snapshots = {days[0]: ["005930"], days[45]: ["005930", "000660"]}
    universe = make_universe_pit(prices, snapshots, days, days[0], days[-1])
    assert universe[days[10]] == ["005930"]
    assert sorted(universe[days[60]]) == ["000660", "005930"]
    assert days[0] not in make_universe_pit(prices, {days[45]: ["000660"]}, days, days[0], days[-1])


def test_pit_universe_exits_dropped_holding_via_normal_exit_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(engine, "kmomentum_dispatch", lambda _df, _s: "BUY")
    holding = {name: (lambda *_: "HOLD") for name in engine._KM_EXIT}  # noqa: SLF001
    monkeypatch.setattr(engine, "_KM_EXIT", holding)

    prices = {"005930": _frame(), "000660": _frame()}
    days = sorted({ts.date() for df in prices.values() for ts in df.index})
    # Day 1~75일은 005930만, Day 76부터는 000660만 남는다.
    snapshots = {days[0]: ["005930"], days[75]: ["000660"]}
    universe = make_universe_pit(prices, snapshots, days, days[0], days[-1])

    class _Policy:
        def target(self, _phase: RegimePhase) -> AllocationTarget:
            return AllocationTarget(0.70, {"growth": 0.70})

    class _EnterAlways:
        def evaluate(
            self, _state: object, _equity: object, *, recovery_ready: bool = False  # noqa: ARG002
        ) -> RiskDecision:
            return RiskDecision(RiskAction.ENTER)

    config = AllocatorConfig(
        market=_market(),
        policy=_Policy(),
        machine=RegimeStateMachine(ma_window=5, buffer=0.02, confirm=2, min_stay=1),
        risk_factory=_EnterAlways,
        slots_per_leg=2,
    )
    out = run_backtest(prices, universe, strategy="allocator", use_kmomentum=True, allocator=config)

    traded = {trade.code for trade in out.trades}
    assert traded == {"005930", "000660"}
    dropped = next(t for t in out.trades if t.code == "005930")
    # 탈락 직후 강제 청산이 아니라 최종일까지 보유 후 정상 종료된다.
    assert dropped.exit_date == days[-1]
    for trade in out.trades:
        assert trade.code in snapshots[max(s for s in snapshots if s <= trade.entry_date)]


PIT_TOP_N = 2
PIT_CAP_HIGH = 3.0
PIT_CAP_MID = 2.0
PIT_CAP_LOW = 1.0


def test_build_pit_snapshots_filters_to_common_stocks_by_cap() -> None:
    frame = pd.DataFrame(
        {"시가총액": [PIT_CAP_HIGH, PIT_CAP_LOW, PIT_CAP_MID]},
        index=["005930", "005935", "000660"],
    )
    out = build_pit_snapshots(
        date(2024, 1, 1), date(2024, 3, 31), top_n=PIT_TOP_N, freq="ME",
        fetch_market_cap=lambda _ymd: frame,
    )
    # 우선주(005935)는 제외, 시총 상위 보통주 2개만 남는다.
    assert out == {
        "2024-01-31": ["005930", "000660"],
        "2024-02-29": ["005930", "000660"],
        "2024-03-31": ["005930", "000660"],
    }
    assert build_pit_snapshots(
        date(2024, 1, 1), date(2024, 1, 31),
        fetch_market_cap=lambda _ymd: pd.DataFrame(),
    ) == {}
