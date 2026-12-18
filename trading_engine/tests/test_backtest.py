"""Backtest Engine 테스트.

06_BACKTEST_ENGINE.md §41 근거.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from trading_engine.backtest.engine import BacktestConfig, BacktestEngine
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.portfolio.portfolio_manager import PortfolioManager

NOW = datetime(2024, 1, 15, 9, 0)


def test_backtest_no_trades() -> None:
    """§41 Test 1: 빈 데이터 — 정상 종료, 거래 0건."""
    engine = BacktestEngine(
        config=BacktestConfig(
            initial_capital=Decimal("10000000"),
            start_date=NOW,
            end_date=NOW,
            symbols=[],
        ),
        portfolio=PortfolioManager(Decimal("10000000")),
        execution=ExecutionSimulator(),
    )

    def _bar(symbol, ts):
        from trading_engine.execution.execution_models import ExecutionBar
        return ExecutionBar(symbol=symbol, timestamp=ts, open=Decimal("0"),
                           high=Decimal("0"), low=Decimal("0"), close=Decimal("0"), volume=Decimal("0"))

    result = engine.run(timeline=[], get_bar=_bar)
    assert result.trades == []


def test_backtest_initial_capital() -> None:
    """§41 Test 2: Initial Capital = 10M → Initial Equity = 10M."""
    engine = BacktestEngine(
        config=BacktestConfig(
            initial_capital=Decimal("10000000"),
            start_date=NOW,
            end_date=NOW,
            symbols=[],
        ),
        portfolio=PortfolioManager(Decimal("10000000")),
        execution=ExecutionSimulator(),
    )

    def _bar(symbol, ts):
        from trading_engine.execution.execution_models import ExecutionBar
        return ExecutionBar(symbol=symbol, timestamp=ts, open=Decimal("0"),
                           high=Decimal("0"), low=Decimal("0"), close=Decimal("0"), volume=Decimal("0"))

    result = engine.run(timeline=[NOW], get_bar=_bar)
    assert result.initial_capital == Decimal("10000000")


def test_config_frozen() -> None:
    cfg = BacktestConfig(
        initial_capital=Decimal("10000000"),
        start_date=NOW,
        end_date=NOW,
    )
    assert cfg.initial_capital == Decimal("10000000")


def test_backtest_skip_on_insufficient_cash(caplog) -> None:
    """동시 2종목 BUY → 두 번째 체결 시 현금부족 → skip + 경고 로그, 크래시 없음."""
    import logging
    from types import SimpleNamespace

    from trading_engine.execution.execution_models import ExecutionBar

    capital = Decimal("750000")
    engine = BacktestEngine(
        config=BacktestConfig(
            initial_capital=capital,
            start_date=NOW,
            end_date=NOW,
            symbols=["A", "B"],
        ),
        portfolio=PortfolioManager(capital),
        execution=ExecutionSimulator(),
    )
    timeline = [NOW, datetime(2024, 1, 16, 9, 0)]

    def _bar(symbol, ts):
        return ExecutionBar(symbol=symbol, timestamp=ts,
                            open=Decimal("70000"), high=Decimal("71000"),
                            low=Decimal("69000"), close=Decimal("70000"),
                            volume=Decimal("100000"))

    buy = SimpleNamespace(action=SimpleNamespace(value="BUY"))

    def _signal(symbol, ts):
        return buy if ts == NOW else None

    with caplog.at_level(logging.WARNING, logger="trading_engine.backtest.engine"):
        result = engine.run(timeline=timeline, get_bar=_bar, get_signal=_signal)

    assert result.final_equity > 0
    assert any("order skipped" in r.message for r in caplog.records)


def test_backtest_core_regime_gate_blocks_scales_and_liquidates() -> None:
    """get_regime 게이트가 진입 차단, 노출 축소(0.5), CRISIS 강제 청산을 수행한다."""
    from datetime import timedelta
    from types import SimpleNamespace

    from trading_engine.execution.execution_models import ExecutionBar

    t0 = NOW
    t1 = NOW + timedelta(days=1)
    t2 = NOW + timedelta(days=2)
    t3 = NOW + timedelta(days=3)
    timeline = [t0, t1, t2, t3]

    capital = Decimal("10000000")
    engine = BacktestEngine(
        config=BacktestConfig(
            initial_capital=capital,
            start_date=t0,
            end_date=t3,
            symbols=["005930"],
        ),
        portfolio=PortfolioManager(capital),
        execution=ExecutionSimulator(),
    )

    def _bar(symbol, ts):
        return ExecutionBar(
            symbol=symbol,
            timestamp=ts,
            open=Decimal("70000"),
            high=Decimal("71000"),
            low=Decimal("69000"),
            close=Decimal("70000"),
            volume=Decimal("100000"),
        )

    buy = SimpleNamespace(action=SimpleNamespace(value="BUY"))

    def _signal(symbol, ts):
        return buy if ts in (t0, t1) else None

    regimes = {
        t0: SimpleNamespace(allow_new_entry=False, max_gross_exposure=0.0, forced_reduce_pct=0.0),
        t1: SimpleNamespace(allow_new_entry=True, max_gross_exposure=0.5, forced_reduce_pct=0.0),
        t2: SimpleNamespace(allow_new_entry=False, max_gross_exposure=0.0, forced_reduce_pct=1.0),
        t3: SimpleNamespace(allow_new_entry=False, max_gross_exposure=0.0, forced_reduce_pct=0.0),
    }

    result = engine.run(
        timeline=timeline,
        get_bar=_bar,
        get_signal=_signal,
        get_regime=regimes.get,
    )
    # t0은 차단, t1은 10 * 0.5 = 5주 매수(t2 체결), t2 CRISIS로 전량 매도 예약(t3 체결)
    assert result.equity_curve[-1].invested_value == Decimal("0")
    assert result.final_equity < capital  # 왕복 거래비용 차감 확인
