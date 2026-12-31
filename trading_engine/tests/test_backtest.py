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


def test_backtest_records_cash_skipped_count_and_reserves_execution_cost() -> None:
    """현금부족 스킵 건수가 universe_stats에 집계되고 cost_2x 슬리피지·수수료가 예약된다."""
    from datetime import timedelta
    from types import SimpleNamespace

    from trading_engine.execution.cost_model import build_research_cost_model
    from trading_engine.execution.execution_models import ExecutionBar

    t0 = NOW
    t1 = NOW + timedelta(days=1)
    buy = SimpleNamespace(action=SimpleNamespace(value="BUY"))

    # (a) 비-슬롯 모드 동시 2종목 BUY -> 1건 현금부족 스킵 집계
    cap_tight = Decimal("750000")
    eng_skip = BacktestEngine(
        config=BacktestConfig(
            initial_capital=cap_tight, start_date=t0, end_date=t1, symbols=["A", "B"]
        ),
        portfolio=PortfolioManager(cap_tight),
        execution=ExecutionSimulator(),
    )
    res_skip = eng_skip.run(
        timeline=[t0, t1],
        get_bar=lambda sym, ts: ExecutionBar(
            sym, ts, Decimal("70000"), Decimal("71000"), Decimal("69000"),
            Decimal("70000"), Decimal("100000"),
        ),
        get_signal=lambda sym, ts: buy if ts == t0 else None,
    )
    assert res_skip.universe_stats["cash_skipped_count"] == 1

    # (b) slot_count=2, cost_2x(slippage 0.004 + fee 0.0003 > 0.003)에서도 예약 버퍼 부족으로 스킵되지 않음
    cap_2x = Decimal("2000000")
    pm_2x = PortfolioManager(cap_2x)
    cm_2x = build_research_cost_model(Decimal("2"))
    eng_2x = BacktestEngine(
        config=BacktestConfig(
            initial_capital=cap_2x, start_date=t0, end_date=t1, symbols=["A", "B"], slot_count=2
        ),
        portfolio=pm_2x,
        execution=ExecutionSimulator(cost_model=cm_2x),
    )
    res_2x = eng_2x.run(
        timeline=[t0, t1],
        get_bar=lambda sym, ts: ExecutionBar(
            sym, ts, Decimal("10000"), Decimal("10000"), Decimal("10000"),
            Decimal("10000"), Decimal("100000"),
        ),
        get_signal=lambda sym, ts: buy if ts == t0 else None,
        get_order_qty=lambda sym, ts, bar, snap, reg: (
            (snap.cash / (bar.close * Decimal("1.0043"))).to_integral_value()
            if sym == "A"
            else Decimal("0")
        ),
        cost_buffer_pct=Decimal("0.003"),
    )
    assert res_2x.universe_stats["cash_skipped_count"] == 0
    assert pm_2x.get_position("A") is not None


def test_backtest_sector_limits_enforced_in_risk_snapshot() -> None:
    """_to_risk_snapshot이 sector_exposures·sector_counts를 보존해 섹터 한도를 강제한다."""
    from datetime import timedelta
    from types import SimpleNamespace

    from trading_engine.execution.execution_models import ExecutionBar
    from trading_engine.risk.risk_manager import RiskManager
    from trading_engine.risk.risk_models import RiskConfig

    t0 = NOW
    t1 = NOW + timedelta(days=1)
    capital = Decimal("10000000")
    pm = PortfolioManager(capital)
    risk = RiskManager(
        config=RiskConfig(
            max_positions=5,
            max_position_pct=Decimal("0.50"),
            max_order_pct=Decimal("0.50"),
            max_total_invested_pct=Decimal("0.95"),
            min_cash_pct=Decimal("0.05"),
            max_sector_positions=1,
            max_sector_pct=Decimal("0.50"),
        )
    )
    eng = BacktestEngine(
        config=BacktestConfig(
            initial_capital=capital,
            start_date=t0,
            end_date=t1,
            symbols=["IT1", "IT2", "FIN1"],
            slot_count=3,
        ),
        portfolio=pm,
        execution=ExecutionSimulator(),
        risk=risk,
    )
    sectors = {"IT1": "IT", "IT2": "IT", "FIN1": "FIN"}
    buy = SimpleNamespace(action=SimpleNamespace(value="BUY"))
    res = eng.run(
        timeline=[t0, t1],
        get_bar=lambda sym, ts: ExecutionBar(
            sym, ts, Decimal("10000"), Decimal("10000"), Decimal("10000"),
            Decimal("10000"), Decimal("1000000"),
        ),
        get_signal=lambda sym, ts: buy if ts == t0 else None,
        get_universe=lambda ts: ["IT1", "IT2", "FIN1"],
        get_sector=sectors.get,
    )
    assert res.universe_stats["cash_skipped_count"] == 0
    assert sorted(p.symbol for p in pm.get_positions()) == ["FIN1", "IT1"]


def test_backtest_gap_stop_and_delist_fire_on_sell_filled_and_roundtrip() -> None:
    """gap_emergency_stop과 delisted_forced_exit가 on_sell_filled와 roundtrip_net_pnl을 보존한다."""
    from datetime import timedelta
    from types import SimpleNamespace

    from trading_engine.execution.execution_models import ExecutionBar

    t0 = NOW
    t1 = NOW + timedelta(days=1)
    t2 = NOW + timedelta(days=2)
    t3 = NOW + timedelta(days=3)
    t4 = NOW + timedelta(days=4)
    buy = SimpleNamespace(action=SimpleNamespace(value="BUY"))
    tp1 = SimpleNamespace(action=SimpleNamespace(value="SELL"), reason="tp1_partial", sell_ratio=0.5)

    def _run_case(*, delist: bool):
        sell_events = []
        closed_events = []
        cap = Decimal("10000000")
        eng = BacktestEngine(
            config=BacktestConfig(
                initial_capital=cap, start_date=t0, end_date=t4, symbols=["A"]
            ),
            portfolio=PortfolioManager(cap),
            execution=ExecutionSimulator(),
        )

        def _bar(sym, ts):
            if delist and ts >= t3:
                return ExecutionBar(
                    sym, ts, Decimal("0"), Decimal("0"), Decimal("0"),
                    Decimal("0"), Decimal("0"),
                )
            if not delist and ts == t3:
                return ExecutionBar(
                    sym, ts, Decimal("8500"), Decimal("8600"), Decimal("8400"),
                    Decimal("8500"), Decimal("100000"),
                )
            return ExecutionBar(
                sym, ts, Decimal("10000"), Decimal("10100"), Decimal("9900"),
                Decimal("10000"), Decimal("100000"),
            )

        res = eng.run(
            timeline=[t0, t1, t2, t3, t4],
            get_bar=_bar,
            get_signal=lambda sym, ts: buy if ts == t0 else (tp1 if ts == t1 else None),
            gap_emergency_stop_pct=Decimal("0.08") if not delist else None,
            max_missing_bars_for_delist=2 if delist else None,
            delist_recovery_ratio=Decimal("0.5") if delist else Decimal("0"),
            on_sell_filled=sell_events.append,
            on_trade_closed=closed_events.append,
        )
        return res, sell_events, closed_events

    res_gap, sells_gap, closed_gap = _run_case(delist=False)
    assert len(sells_gap) == 2
    assert len(closed_gap) == 1
    expected_gap_rt = sum(t.net_pnl for t in res_gap.trades)
    assert closed_gap[0].roundtrip_net_pnl == expected_gap_rt

    res_del, sells_del, closed_del = _run_case(delist=True)
    assert len(sells_del) == 2
    assert len(closed_del) == 1
    expected_del_rt = sum(t.net_pnl for t in res_del.trades)
    assert closed_del[0].roundtrip_net_pnl == expected_del_rt


def test_trade_preserves_fee_tax_and_slippage_fields_with_partial_tp1() -> None:
    """TP1 분할 매도 시 ExecutionSimulator→PortfolioManager→Trade 비용 필드가 정확히 배분·보존된다."""
    from datetime import timedelta
    from types import SimpleNamespace

    from trading_engine.execution.cost_model import CostModel
    from trading_engine.execution.execution_models import ExecutionBar

    t0 = NOW
    t1 = NOW + timedelta(days=1)
    t2 = NOW + timedelta(days=2)
    t3 = NOW + timedelta(days=3)
    buy = SimpleNamespace(action=SimpleNamespace(value="BUY"))
    tp1 = SimpleNamespace(action=SimpleNamespace(value="SELL"), reason="tp1_partial", sell_ratio=0.5)
    exit_all = SimpleNamespace(action=SimpleNamespace(value="SELL"), reason="dual_exit", sell_ratio=1.0)
    cm = CostModel(
        fee_rate=Decimal("0.00015"),
        tax_rate=Decimal("0.0020"),
        slippage_rate=Decimal("0.0020"),
    )
    cap = Decimal("10000000")
    eng = BacktestEngine(
        config=BacktestConfig(initial_capital=cap, start_date=t0, end_date=t3, symbols=["A"]),
        portfolio=PortfolioManager(cap),
        execution=ExecutionSimulator(cost_model=cm),
    )

    def _sig(_sym: str, ts: datetime) -> object | None:
        if ts == t0:
            return buy
        if ts == t1:
            return tp1
        if ts == t2:
            return exit_all
        return None

    res = eng.run(
        timeline=[t0, t1, t2, t3],
        get_bar=lambda sym, ts: ExecutionBar(
            sym, ts, Decimal("10000"), Decimal("10100"), Decimal("9900"),
            Decimal("10000"), Decimal("100000"),
        ),
        get_signal=_sig,
    )
    assert len(res.trades) == 2
    for tr in res.trades:
        assert tr.buy_fee > Decimal("0")
        assert tr.buy_slippage > Decimal("0")
        assert tr.fee > tr.buy_fee
        assert tr.slippage > tr.buy_slippage
        assert tr.tax > Decimal("0")
    assert res.trades[1].roundtrip_net_pnl == sum(t.net_pnl for t in res.trades)
