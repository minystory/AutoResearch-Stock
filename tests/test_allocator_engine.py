"""allocator 전략의 엔진 통합 테스트 (노출 상한·리스크 게이트·레짐 선택)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pandas as pd
import pytest

from src.backtest import engine
from src.backtest.engine import allocator_quantity, run_backtest
from src.backtest.summary import BacktestOutput
from src.portfolio.allocation import AllocationTarget, AllocatorConfig
from src.portfolio.risk import PortfolioRiskManager, RiskAction, RiskDecision
from src.regime.state_machine import RegimePhase, RegimeStateMachine, scan_regimes
from src.rule_engine.exit import ExitReason

REDUCE_AFTER_CALLS = 65
TWO_TRADES = 2
SLOT_SHARES_TWO = 200
SLOT_SHARES_ONE = 400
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


def _run(  # noqa: PLR0913 — 테스트 픽스처 인자
    monkeypatch: pytest.MonkeyPatch,
    policy: _Policy,
    risk_factory: Callable[[], Any],
    closes: list[float],
    codes: tuple[str, ...] = ("005930",),
    capital: int = 10_000_000,
    slots_per_leg: int = 2,
    prices: dict[str, pd.DataFrame] | None = None,
) -> BacktestOutput:
    monkeypatch.setattr(engine, "kmomentum_dispatch", lambda _df, _s: "BUY")
    if prices is None:
        prices = _prices(codes)
    universe = {d.date(): list(codes) for d in prices[codes[0]].index}
    config = AllocatorConfig(
        market=_market(closes),
        policy=policy,
        machine=RegimeStateMachine(
            ma_window=5, buffer=0.02, confirm=2, min_stay=1, strong_threshold=0.0
        ),
        risk_factory=risk_factory,
        slots_per_leg=slots_per_leg,
    )
    return run_backtest(
        prices,
        universe,
        strategy="allocator",
        use_kmomentum=True,
        allocator=config,
        capital=capital,
    )


def _hold_exits(monkeypatch: pytest.MonkeyPatch) -> None:
    """km 청산을 HOLD로 고정해 보유 포지션이 유지되게 한다."""
    holding = {name: (lambda *_: "HOLD") for name in engine._KM_EXIT}  # noqa: SLF001
    monkeypatch.setattr(engine, "_KM_EXIT", holding)


def _coded_prices(
    codes: tuple[str, ...] = ("005930", "000660"), days: int = 90
) -> dict[str, pd.DataFrame]:
    """코드별 독립 프레임. dispatch 식별용 attrs를 코드별로 분리한다."""
    out: dict[str, pd.DataFrame] = {}
    for code in codes:
        frame = _prices((code,), days)[code].copy()
        frame.attrs["code"] = code
        out[code] = frame
    return out


def test_multileg_falls_back_to_second_active_leg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_exits(monkeypatch)
    # growth는 모든 종목에 BUY지만 1슬롯 제한이 먼저 찬다.
    # 000660은 vcp도 BUY이므로 vcp 슬롯으로 폴백 진입해야 한다.
    calls: dict[str, set[str]] = {"growth": {"005930", "000660"}, "vcp": {"000660"}}
    monkeypatch.setattr(
        engine,
        "kmomentum_dispatch",
        lambda df, strat: "BUY"
        if str(df.attrs.get("code", "")) in calls.get(strat, set())
        else "HOLD",
    )
    prices = _coded_prices(("005930", "000660"))
    universe = {d.date(): ["005930", "000660"] for d in prices["005930"].index}
    config = AllocatorConfig(
        market=_market([100.0] * 90),
        policy=_Policy(AllocationTarget(0.80, {"growth": 0.40, "vcp": 0.40})),
        machine=RegimeStateMachine(
            ma_window=5, buffer=0.02, confirm=2, min_stay=1, strong_threshold=0.0
        ),
        risk_factory=_EnterAlways,
        slots_per_leg=1,
    )
    out = run_backtest(
        prices, universe, strategy="allocator", use_kmomentum=True, allocator=config
    )
    assert {t.code for t in out.trades} == {"005930", "000660"}


def test_multileg_stops_when_all_active_legs_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_exits(monkeypatch)
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.80, {"growth": 0.40, "vcp": 0.40})),
        _EnterAlways,
        [100.0] * 90,
        codes=("005930", "000660", "035420"),
        slots_per_leg=1,
    )
    assert out.summary.total_trades == TWO_TRADES
    assert out.diagnostics.get("all_legs_full_skips", 0) > 0


def test_price_exceeds_slot_recorded_in_diagnostics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_exits(monkeypatch)
    high_prices = _prices(("005930",))
    for col in ("open", "high", "low", "close"):
        high_prices["005930"][col] = 5_000_000.0
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.40, {"vcp": 0.40})),
        _EnterAlways,
        [100.0] * 90,
        codes=("005930",),
        capital=10_000_000,
        slots_per_leg=2,
        prices=high_prices,
    )
    assert out.summary.total_trades == 0
    assert out.diagnostics.get("price_exceeds_slot_skips", 0) > 0


class _ReduceLate:
    """진입이 가능해진 뒤 늦게 REDUCE를 돌려주는 테스트 리스크 매니저."""

    def __init__(self) -> None:
        self.calls = 0

    def evaluate(
        self, _state: object, _equity: object, *, recovery_ready: bool = False  # noqa: ARG002
    ) -> RiskDecision:
        self.calls += 1
        if self.calls >= REDUCE_LATE_CALL:
            return RiskDecision(RiskAction.REDUCE, 1.0)
        return RiskDecision(RiskAction.ENTER)


class _PhasePolicy:
    """국면에 따라 목표가 바뀌는 테스트 정책 (레짐 하향/상향 시나리오용)."""

    def target(self, phase: RegimePhase) -> AllocationTarget:
        if phase is RegimePhase.RANGE:
            return AllocationTarget(0.30, {"vcp": 0.30})
        if phase is RegimePhase.BULLISH_STRONG:
            # growth leg는 넉넉히 두어 노출 검사만이 유일한 차단자가 되게 한다.
            return AllocationTarget(0.40, {"growth": 0.60})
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


def test_small_target_still_fills_one_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    closes = [100.0] * 70 + [105.0] * 20
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.05, {"growth": 0.05})),
        PortfolioRiskManager,
        closes,
    )
    # 2슬롯 기준 0.025 x 10M = 25만원 = 25주. 목표 이내라 1포지션이 들어간다.
    assert out.summary.total_trades == 1


def test_reduce_liquidates_at_close_and_blocks_same_day_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _ReduceAfterThirdDay:
        """60봉 확보 후 일정 호출부터 REDUCE를 돌려주는 테스트 리스크 매니저."""

        def __init__(self) -> None:
            self.calls = 0

        def evaluate(
            self, _state: object, _equity: object, *, recovery_ready: bool = False  # noqa: ARG002
        ) -> RiskDecision:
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

        def evaluate(
            self, _state: object, _equity: object, *, recovery_ready: bool = False  # noqa: ARG002
        ) -> RiskDecision:
            self.calls += 1
            if self.calls >= REDUCE_AFTER_CALLS:
                return RiskDecision(RiskAction.REDUCE, 1.0)
            return RiskDecision(RiskAction.ENTER)

    closes = [100.0] * 70 + [105.0] * 20
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.30, {"growth": 0.30})),
        _ReduceAfterEntries,
        closes,
        codes=("005930", "000660", "035420"),
    )
    # 2슬롯 x 0.15 = 0.30을 두 종목으로 채우고 세 번째는 leg 상한에서 거절된다.
    assert out.summary.total_trades == TWO_TRADES


def test_exposure_cap_counts_carried_legs_after_regime_upgrade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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

    _hold_exits(monkeypatch)

    out = _run(
        monkeypatch,
        _PhasePolicy(),
        _ReduceLate,
        closes,
        codes=("005930", "000660", "035420"),
    )
    # RANGE vcp 2건(0.30) 보유 → BULLISH_STRONG growth 주문은 0.50 > 0.40이라
    # 노출 검사에서만 거절된다(growth leg 0.60에는 여유가 있다).
    traded = {trade.code for trade in out.trades}
    assert traded == {"005930", "000660"}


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


def test_allocator_quantity_splits_leg_into_slots() -> None:
    assert allocator_quantity(0.40, 10_000_000.0, 10_000, 2) == SLOT_SHARES_TWO
    assert allocator_quantity(0.40, 10_000_000.0, 10_000, 1) == SLOT_SHARES_ONE


def test_slot_sizing_fits_two_positions_per_leg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_exits(monkeypatch)
    closes = [100.0] * 70 + [105.0] * 20
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.40, {"growth": 0.40})),
        _ReduceLate,
        closes,
        codes=("005930", "000660"),
        slots_per_leg=2,
    )
    assert out.summary.total_trades == TWO_TRADES


def test_slot_sizing_one_slot_keeps_single_position(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_exits(monkeypatch)
    closes = [100.0] * 70 + [105.0] * 20
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.40, {"growth": 0.40})),
        _ReduceLate,
        closes,
        codes=("005930", "000660"),
        slots_per_leg=1,
    )
    assert out.summary.total_trades == 1


def test_cash_guard_blocks_third_buy_with_day_start_cash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_exits(monkeypatch)
    closes = [100.0] * 70 + [105.0] * 20
    out = _run(
        monkeypatch,
        # 목표 2.0/leg 2.0/4슬롯: 노출 상한(2M)은 3건(1.5M)을 허용하지만
        # 현금 1M은 2건(각 0.5M)만 허용한다. 가드 제거 시 3거래가 된다.
        _Policy(AllocationTarget(2.0, {"growth": 2.0})),
        _ReduceLate,
        closes,
        codes=("005930", "000660", "035420"),
        capital=1_000_000,
        slots_per_leg=4,
    )
    assert out.summary.total_trades == TWO_TRADES


class _EnterAlways:
    """항상 진입을 허용하는 테스트 리스크 매니저."""

    def evaluate(
        self, _state: object, _equity: object, *, recovery_ready: bool = False  # noqa: ARG002
    ) -> RiskDecision:
        return RiskDecision(RiskAction.ENTER)


def _drop_prices(codes: tuple[str, ...]) -> dict[str, pd.DataFrame]:
    """70일차에 10000원에서 100원으로 폭락하는 테스트 가격."""
    idx = pd.date_range("2024-01-01", periods=90, freq="D")
    close = [10000.0] * 70 + [100.0] * 20
    frame = pd.DataFrame(
        {
            "open": close,
            "high": [c * 1.01 for c in close],
            "low": [c * 0.99 for c in close],
            "close": close,
            "volume": [1_000_000] * len(close),
        },
        index=idx,
    )
    return dict.fromkeys(codes, frame)


def test_slot_count_blocks_third_entry_after_price_drop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_exits(monkeypatch)
    closes = [100.0] * 90
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.80, {"growth": 0.80})),
        _EnterAlways,
        closes,
        codes=("005930", "000660", "035420"),
        slots_per_leg=2,
        prices=_drop_prices(("005930", "000660", "035420")),
    )
    assert out.summary.total_trades == TWO_TRADES
    assert {trade.code for trade in out.trades} == {"005930", "000660"}


def test_final_liquidation_zeroes_invested_track(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_exits(monkeypatch)
    closes = [100.0] * 90
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.70, {"growth": 0.70})),
        _EnterAlways,
        closes,
        codes=("005930",),
    )
    # F1 회귀: 최종일까지 보유해도 강제 청산 후 투자 기록은 0이다.
    assert out.summary.total_trades >= 1
    assert out.invested[-1] == 0.0


def test_same_day_third_candidate_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_exits(monkeypatch)
    closes = [100.0] * 90
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.40, {"growth": 0.40})),
        _EnterAlways,
        closes,
        codes=("005930", "000660", "035420"),
        slots_per_leg=2,
    )
    assert out.summary.total_trades == TWO_TRADES
    assert "035420" not in {trade.code for trade in out.trades}
