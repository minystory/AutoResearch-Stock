"""기본 BacktestEngine 정기 리밸런싱 및 수익 추세주 보호 단위 테스트."""

# ruff: noqa: DTZ001

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from trading_engine.backtest.engine import BacktestConfig, BacktestEngine
from trading_engine.backtest.rebalance import (
    RebalanceConfig,
    RebalanceRequest,
    plan_rebalance_orders,
)
from trading_engine.execution.cost_model import CostModel
from trading_engine.execution.execution_models import ExecutionBar
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.portfolio.portfolio_snapshot import PortfolioSnapshot
from trading_engine.risk.risk_manager import RiskManager
from trading_engine.risk.risk_models import RiskConfig
from trading_engine.strategy.models import Signal, SignalAction


def _bar(sym: str, ts: datetime, price: int) -> ExecutionBar:
    px = Decimal(str(price))
    return ExecutionBar(
        symbol=sym,
        timestamp=ts,
        open=px,
        high=px,
        low=px,
        close=px,
        volume=Decimal("100000"),
    )


def _zero_cost_sim() -> ExecutionSimulator:
    return ExecutionSimulator(CostModel(fee_rate=Decimal("0"), slippage_rate=Decimal("0")))


def test_rebalance_two_pass_sell_before_buy_rotates_full_portfolio() -> None:
    """전액 투자 상태에서 종목 교체 시 D+1 시가 SELL 먼저 체결 후 BUY가 성공해야 한다."""
    t0 = datetime(2023, 1, 2)
    t1 = datetime(2023, 1, 3)
    t2 = datetime(2023, 1, 4)
    t3 = datetime(2023, 1, 5)
    timeline = [t0, t1, t2, t3]
    prices = {
        "AAA": {t0: 10000, t1: 10000, t2: 10000, t3: 10000},
        "BBB": {t0: 10000, t1: 10000, t2: 10000, t3: 10000},
    }

    pm = PortfolioManager(Decimal("1000000"))
    engine = BacktestEngine(
        BacktestConfig(initial_capital=Decimal("1000000"), start_date=t0, end_date=t3),
        pm,
        _zero_cost_sim(),
        RiskManager(
            RiskConfig(
                max_positions=1,
                max_position_pct=Decimal("1.0"),
                max_total_invested_pct=Decimal("1.0"),
                min_cash_pct=Decimal("0.0"),
                max_order_pct=Decimal("1.0"),
            )
        ),
    )

    def get_weights(ts: datetime, _snap: object, _reg: object) -> dict[str, Decimal]:
        if ts == t0:
            return {"AAA": Decimal("1.0")}
        if ts == t2:
            return {"BBB": Decimal("1.0")}
        return {}

    res = engine.run(
        timeline=timeline,
        get_bar=lambda s, t: _bar(s, t, prices[s][t]),
        get_target_weights=get_weights,
        rebalance_config=RebalanceConfig(
            cadence_bars=None,
            no_trade_band=Decimal("0.02"),
            cost_buffer_pct=Decimal("0.003"),
        ),
        is_rebalance_day=lambda ts, _idx: ts in (t0, t2),
    )

    assert pm.get_position("AAA") is None
    pos_b = pm.get_position("BBB")
    assert pos_b is not None and pos_b.quantity == Decimal("99")
    assert len(res.trades) == 1
    assert res.trades[0].exit_reason == "rebalance_exit"


def test_rebalance_no_trade_band_skips_minor_drift_and_exits_dropped() -> None:
    """no_trade_band 이내 변동은 매매하지 않고, 목표비중 0 종목은 밴드 무관 전량 매도한다."""
    t0 = datetime(2023, 1, 2)
    t1 = datetime(2023, 1, 3)
    t2 = datetime(2023, 1, 4)
    t3 = datetime(2023, 1, 5)
    timeline = [t0, t1, t2, t3]
    # t2에서 AAA 52.4%, BBB 47.6% -> 목표 50/50 대비 2.4%p <= band(5%p)
    prices = {
        "AAA": {t0: 10000, t1: 10000, t2: 11000, t3: 11000},
        "BBB": {t0: 10000, t1: 10000, t2: 10000, t3: 10000},
    }

    pm = PortfolioManager(Decimal("1000000"))
    engine = BacktestEngine(
        BacktestConfig(initial_capital=Decimal("1000000"), start_date=t0, end_date=t3),
        pm,
        _zero_cost_sim(),
        RiskManager(
            RiskConfig(
                max_positions=2,
                max_position_pct=Decimal("0.8"),
                max_total_invested_pct=Decimal("1.0"),
                min_cash_pct=Decimal("0.0"),
                max_order_pct=Decimal("0.8"),
            )
        ),
    )
    res = engine.run(
        timeline=timeline,
        get_bar=lambda s, t: _bar(s, t, prices[s][t]),
        get_target_weights=lambda _ts, _s, _r: {"AAA": Decimal("0.5"), "BBB": Decimal("0.5")},
        rebalance_config=RebalanceConfig(
            cadence_bars=2,
            no_trade_band=Decimal("0.05"),
            cost_buffer_pct=Decimal("0"),
        ),
    )
    pos_a = pm.get_position("AAA")
    pos_b = pm.get_position("BBB")
    assert pos_a is not None and pos_a.quantity == Decimal("50")
    assert pos_b is not None and pos_b.quantity == Decimal("50")
    assert len(res.trades) == 0


def test_rebalance_protects_profitable_uptrend_and_sells_trend_broken_profit() -> None:
    """수익+추세유지(AAA)는 보호·잔여자본 배분, 수익이어도 추세이탈(BBB)은 매도한다."""
    t0 = datetime(2023, 1, 2)
    t1 = datetime(2023, 1, 3)
    t2 = datetime(2023, 1, 4)
    t3 = datetime(2023, 1, 5)
    timeline = [t0, t1, t2, t3]
    # t1: AAA 50주, BBB 50주 진입.
    # t2: AAA=12K(+20%, 추세유지), BBB=11K(+10%, 추세이탈), CCC=10K(신규 목표 100%).
    # max_pos=0.60이면 AAA는 전량 보호(600K), BBB 매도금으로 CCC 54주 매수(세후 버퍼 반영).
    prices = {
        "AAA": {t0: 10000, t1: 10000, t2: 12000, t3: 12000},
        "BBB": {t0: 10000, t1: 10000, t2: 11000, t3: 11000},
        "CCC": {t0: 10000, t1: 10000, t2: 10000, t3: 10000},
    }

    pm = PortfolioManager(Decimal("1000000"))
    engine = BacktestEngine(
        BacktestConfig(initial_capital=Decimal("1000000"), start_date=t0, end_date=t3),
        pm,
        _zero_cost_sim(),
        RiskManager(
            RiskConfig(
                max_positions=3,
                max_position_pct=Decimal("0.60"),
                max_total_invested_pct=Decimal("1.0"),
                min_cash_pct=Decimal("0.0"),
                max_order_pct=Decimal("0.60"),
            )
        ),
    )

    def get_weights(ts: datetime, _s: object, _r: object) -> dict[str, Decimal]:
        if ts == t0:
            return {"AAA": Decimal("0.5"), "BBB": Decimal("0.5")}
        return {"CCC": Decimal("1.0")}

    res = engine.run(
        timeline=timeline,
        get_bar=lambda s, t: _bar(s, t, prices[s][t]),
        get_target_weights=get_weights,
        rebalance_config=RebalanceConfig(
            cadence_bars=2,
            no_trade_band=Decimal("0.02"),
            cost_buffer_pct=Decimal("0.003"),
            protect_profitable_uptrend=True,
            trim_protected_above_max_pct=True,
        ),
        get_uptrend_symbols=lambda _ts: {"AAA", "CCC"},
    )

    pos_a = pm.get_position("AAA")
    pos_b = pm.get_position("BBB")
    pos_c = pm.get_position("CCC")
    # cost_buffer(0.3%) 적용 -> t0 AAA/BBB 각 49주 진입 -> t2 AAA 보호, BBB 매도금으로 CCC 55주 매수
    assert pos_a is not None and pos_a.quantity == Decimal("49")
    assert pos_b is None
    assert pos_c is not None and pos_c.quantity == Decimal("55")
    assert len(res.trades) == 1
    assert res.trades[0].symbol == "BBB"
    assert res.trades[0].exit_reason == "rebalance_exit"


def test_rebalance_protected_winner_trims_only_above_max_position_pct() -> None:
    """보호 종목이라도 max_position_pct를 초과하면 상한 초과분만 부분 축소해야 한다."""
    t0 = datetime(2023, 1, 2)
    t1 = datetime(2023, 1, 3)
    t2 = datetime(2023, 1, 4)
    t3 = datetime(2023, 1, 5)
    timeline = [t0, t1, t2, t3]
    # t1: AAA 50주@10K -> t2: AAA 30K(총자산 500K + 1,500K = 2,000K, AAA 비중 75% > cap 50%)
    prices = {
        "AAA": {t0: 10000, t1: 10000, t2: 30000, t3: 30000},
        "BBB": {t0: 10000, t1: 10000, t2: 10000, t3: 10000},
    }
    pm = PortfolioManager(Decimal("1000000"))
    engine = BacktestEngine(
        BacktestConfig(initial_capital=Decimal("1000000"), start_date=t0, end_date=t3),
        pm,
        _zero_cost_sim(),
        RiskManager(
            RiskConfig(
                max_positions=2,
                max_position_pct=Decimal("0.50"),
                max_total_invested_pct=Decimal("1.0"),
                min_cash_pct=Decimal("0.0"),
                max_order_pct=Decimal("0.50"),
            )
        ),
    )
    res = engine.run(
        timeline=timeline,
        get_bar=lambda s, t: _bar(s, t, prices[s][t]),
        get_target_weights=lambda ts, _s, _r: (
            {"AAA": Decimal("0.5")} if ts == t0 else {"BBB": Decimal("1.0")}
        ),
        rebalance_config=RebalanceConfig(
            cadence_bars=2,
            no_trade_band=Decimal("0.02"),
            cost_buffer_pct=Decimal("0.003"),
            protect_profitable_uptrend=True,
            trim_protected_above_max_pct=True,
        ),
        get_uptrend_symbols=lambda _ts: {"AAA", "BBB"},
    )
    pos_a = pm.get_position("AAA")
    pos_b = pm.get_position("BBB")
    # 2,000K * 50% / 30K = 33주 유지(17주 상한 축소), 남은 현금으로 BBB 매수
    assert pos_a is not None and pos_a.quantity == Decimal("33")
    assert pos_b is not None and pos_b.quantity > Decimal("0")
    assert res.trades[0].exit_reason == "rebalance_cap_trim"


def test_rebalance_partial_trim_roundtrip_accounting_and_crisis_guard() -> None:
    """부분 축소 + 최종 전량 청산 시 손익 합계 정합성과 CRISIS 전량청산 연동을 검증한다."""
    t0 = datetime(2023, 1, 2)
    t1 = datetime(2023, 1, 3)
    t2 = datetime(2023, 1, 4)
    t3 = datetime(2023, 1, 5)
    t4 = datetime(2023, 1, 6)
    t5 = datetime(2023, 1, 9)
    timeline = [t0, t1, t2, t3, t4, t5]
    # t0: AAA 80% 매수 -> t2: 40%로 부분 축소 -> t4: CRISIS 전량 청산
    prices = {t0: 10000, t1: 10000, t2: 12000, t3: 12000, t4: 11000, t5: 11000}

    pm = PortfolioManager(Decimal("1000000"))
    sim = ExecutionSimulator(CostModel(fee_rate=Decimal("0.00015"), slippage_rate=Decimal("0")))
    engine = BacktestEngine(
        BacktestConfig(initial_capital=Decimal("1000000"), start_date=t0, end_date=t5),
        pm,
        sim,
        RiskManager(
            RiskConfig(
                max_positions=2,
                max_position_pct=Decimal("0.9"),
                max_total_invested_pct=Decimal("0.9"),
                min_cash_pct=Decimal("0.1"),
                max_order_pct=Decimal("0.9"),
            )
        ),
    )

    def get_weights(ts: datetime, _s: object, _r: object) -> dict[str, Decimal]:
        if ts == t0:
            return {"AAA": Decimal("0.8")}
        return {"AAA": Decimal("0.4")}

    def get_regime(ts: datetime) -> SimpleNamespace:
        if ts == t4:
            return SimpleNamespace(
                allow_new_entry=False, max_gross_exposure=0.0, forced_reduce_pct=1.0
            )
        return SimpleNamespace(
            allow_new_entry=True, max_gross_exposure=1.0, forced_reduce_pct=0.0
        )

    res = engine.run(
        timeline=timeline,
        get_bar=lambda s, t: _bar(s, t, prices[t]),
        get_regime=get_regime,
        get_target_weights=get_weights,
        rebalance_config=RebalanceConfig(
            cadence_bars=2,
            no_trade_band=Decimal("0.05"),
            cost_buffer_pct=Decimal("0.002"),
        ),
    )

    assert pm.get_position("AAA") is None
    assert len(res.trades) == 2
    assert res.trades[0].exit_reason == "rebalance_trim"
    assert res.trades[0].roundtrip_net_pnl is None
    assert res.trades[1].exit_reason == "crisis_liquidation"
    assert res.trades[1].roundtrip_net_pnl is not None
    total_pnl = sum((t.net_pnl for t in res.trades), Decimal("0"))
    assert total_pnl == pytest.approx(res.trades[1].roundtrip_net_pnl)
    assert res.final_equity - Decimal("1000000") == pytest.approx(total_pnl, abs=Decimal("1"))


def test_rebalance_fail_closed_when_required_callbacks_missing() -> None:
    """보호 옵션·수동 일정 사용 시 필수 콜백이 누락되면 ValueError로 즉시 차단해야 한다."""
    t0 = datetime(2023, 1, 2)
    t1 = datetime(2023, 1, 3)
    pm = PortfolioManager(Decimal("1000000"))
    engine = BacktestEngine(
        BacktestConfig(initial_capital=Decimal("1000000"), start_date=t0, end_date=t1),
        pm,
        _zero_cost_sim(),
    )

    with pytest.raises(ValueError, match="get_uptrend_symbols"):
        engine.run(
            timeline=[t0, t1],
            get_bar=lambda s, t: _bar(s, t, 10000),
            get_target_weights=lambda _ts, _s, _r: {"AAA": Decimal("0.5")},
            rebalance_config=RebalanceConfig(
                cadence_bars=1,
                protect_profitable_uptrend=True,
            ),
        )

    with pytest.raises(ValueError, match="is_rebalance_day"):
        engine.run(
            timeline=[t0, t1],
            get_bar=lambda s, t: _bar(s, t, 10000),
            get_target_weights=lambda _ts, _s, _r: {"AAA": Decimal("0.5")},
            rebalance_config=RebalanceConfig(cadence_bars=None),
        )


def test_rebalance_skips_halted_position_without_phantom_cash() -> None:
    """거래정지(close=0 또는 volume=0) 종목은 매도 예약 및 유령 현금·슬롯 회수를 막아야 한다."""
    t0 = datetime(2023, 1, 2)
    t1 = datetime(2023, 1, 3)
    t2 = datetime(2023, 1, 4)
    t3 = datetime(2023, 1, 5)
    timeline = [t0, t1, t2, t3]
    pm = PortfolioManager(Decimal("1000000"))
    engine = BacktestEngine(
        BacktestConfig(initial_capital=Decimal("1000000"), start_date=t0, end_date=t3),
        pm,
        _zero_cost_sim(),
        RiskManager(
            RiskConfig(
                max_positions=1,
                max_position_pct=Decimal("1.0"),
                max_total_invested_pct=Decimal("1.0"),
                min_cash_pct=Decimal("0.0"),
                max_order_pct=Decimal("1.0"),
            )
        ),
    )

    def get_bar(sym: str, ts: datetime) -> ExecutionBar:
        if sym == "AAA" and ts in (t2, t3):
            return ExecutionBar(
                symbol=sym,
                timestamp=ts,
                open=Decimal("0"),
                high=Decimal("0"),
                low=Decimal("0"),
                close=Decimal("0"),
                volume=Decimal("0"),
            )
        return _bar(sym, ts, 10000)

    def get_weights(ts: datetime, _s: object, _r: object) -> dict[str, Decimal]:
        # t0: AAA 50% 매수(현금 ~510K 잔여), t2: AAA 정지 상태에서 BBB 40% 매수 시도
        return {"AAA": Decimal("0.5")} if ts == t0 else {"BBB": Decimal("0.4")}

    res = engine.run(
        timeline=timeline,
        get_bar=get_bar,
        get_target_weights=get_weights,
        rebalance_config=RebalanceConfig(
            cadence_bars=2,
            no_trade_band=Decimal("0.02"),
            cost_buffer_pct=Decimal("0.003"),
        ),
    )

    pos_a = pm.get_position("AAA")
    assert pos_a is not None and pos_a.quantity == Decimal("49")
    # AAA가 정지되어 실제 매도 불가하므로 max_positions=1 슬롯이 비지 않아 BBB 매수도 차단돼야 함
    assert pm.get_position("BBB") is None
    assert len(res.trades) == 0


def test_rebalance_sector_and_participation_caps_accumulate_across_buys() -> None:
    """동일 리밸런싱 BUY 패스에서 섹터 누적 노출과 ADTV 참여율(결측 차단)을 함께 강제한다."""
    t0 = datetime(2023, 2, 1)
    rm = RiskManager(
        RiskConfig(
            max_positions=5,
            max_position_pct=Decimal("0.40"),
            max_order_pct=Decimal("0.40"),
            max_total_invested_pct=Decimal("1.0"),
            min_cash_pct=Decimal("0.0"),
            max_sector_pct=Decimal("0.35"),
            max_sector_positions=2,
            max_participation_pct=Decimal("0.01"),
            fail_closed_on_missing_adtv=True,
        )
    )
    snap = PortfolioSnapshot(
        timestamp=t0,
        cash=Decimal("10000000"),
        equity=Decimal("10000000"),
        realized_pnl=Decimal("0"),
        unrealized_pnl=Decimal("0"),
        total_exposure=Decimal("0"),
        position_count=0,
        peak_equity=Decimal("10000000"),
        drawdown=Decimal("0"),
    )
    # AAA(30%), BBB(30%) 모두 IT 섹터 -> BBB는 잔여 섹터 한도 5%(=500K=49~50주)만 승인
    # CCC는 ADTV=None이라 옵션 B Fail-Closed로 0주 차단
    plan = plan_rebalance_orders(
        RebalanceRequest(
            ts=t0,
            snapshot=snap,
            positions=[],
            target_weights={
                "AAA": Decimal("0.30"),
                "BBB": Decimal("0.30"),
                "CCC": Decimal("0.20"),
            },
            get_bar=lambda sym, ts: _bar(sym, ts, 10000),
            risk_manager=rm,
            config=RebalanceConfig(
                cadence_bars=1,
                no_trade_band=Decimal("0.01"),
                cost_buffer_pct=Decimal("0.0"),
            ),
            sector_map={"AAA": "IT", "BBB": "IT", "CCC": "AUTO"},
            get_adtv_20=lambda sym, _ts: (
                Decimal("500000000") if sym in ("AAA", "BBB") else None
            ),
        )
    )
    by_sym = {o.symbol: o.quantity for o in plan.buy_orders}
    assert by_sym["AAA"] == Decimal("300")
    assert by_sym["BBB"] == Decimal("50")
    assert "CCC" not in by_sym


def test_backtest_limit_down_sell_skips_rebalance_and_retries_next_day() -> None:
    """점하한가 매도 거절 시 유령 현금 없이 이월되며 익일 해제 시 청산·통계 집계를 검증한다."""
    t0 = datetime(2023, 3, 2)
    t1 = datetime(2023, 3, 3)
    t2 = datetime(2023, 3, 6)
    t3 = datetime(2023, 3, 7)
    t4 = datetime(2023, 3, 8)
    timeline = [t0, t1, t2, t3, t4]

    pm = PortfolioManager(Decimal("1000000"))
    engine = BacktestEngine(
        BacktestConfig(initial_capital=Decimal("1000000"), start_date=t0, end_date=t4),
        pm,
        _zero_cost_sim(),
        RiskManager(
            RiskConfig(
                max_positions=2,
                max_position_pct=Decimal("1.0"),
                max_total_invested_pct=Decimal("1.0"),
                min_cash_pct=Decimal("0.0"),
                max_order_pct=Decimal("1.0"),
            )
        ),
    )

    def get_bar(sym: str, ts: datetime) -> ExecutionBar:
        if sym == "AAA" and ts == t2:
            # t2 시가 점하한가 (-30%, open==high==low==close)
            return ExecutionBar(
                symbol="AAA",
                timestamp=ts,
                open=Decimal("7000"),
                high=Decimal("7000"),
                low=Decimal("7000"),
                close=Decimal("7000"),
                volume=Decimal("1000"),
            )
        if sym == "AAA" and ts in (t3, t4):
            # t3 이후 하한가 해제 (high > open)
            return ExecutionBar(
                symbol="AAA",
                timestamp=ts,
                open=Decimal("7200"),
                high=Decimal("7500"),
                low=Decimal("7100"),
                close=Decimal("7400"),
                volume=Decimal("100000"),
            )
        return _bar(sym, ts, 10000)

    def get_prev_close(sym: str, ts: datetime) -> Decimal | None:
        if ts == t0:
            return None
        prev_ts = timeline[timeline.index(ts) - 1]
        return get_bar(sym, prev_ts).close

    def get_weights(ts: datetime, _s: object, _r: object) -> dict[str, Decimal]:
        # t0: AAA 100% 매수, t1~t3: BBB로 교체 지시
        return {"AAA": Decimal("0.99")} if ts == t0 else {"BBB": Decimal("0.99")}

    res = engine.run(
        timeline=timeline,
        get_bar=get_bar,
        get_prev_close=get_prev_close,
        get_target_weights=get_weights,
        rebalance_config=RebalanceConfig(
            cadence_bars=1,
            no_trade_band=Decimal("0.01"),
            cost_buffer_pct=Decimal("0.003"),
        ),
        block_limit_down_sell=True,
        block_zero_volume=True,
    )

    assert res.universe_stats["limit_down_skipped_count"] == 1
    assert pm.get_position("AAA") is None
    assert pm.get_position("BBB") is not None
    # t2 점하한가 거절 후 t3 시가(7,200)에 AAA 매도 완료
    sell_trades = [tr for tr in res.trades if tr.symbol == "AAA"]
    assert len(sell_trades) == 1
    assert sell_trades[0].exit_timestamp == t3
    assert sell_trades[0].exit_price == Decimal("7200")


def test_rebalance_day_also_runs_non_rebalance_exits_without_duplicate_sell() -> None:
    """리밸런싱 당일 보호종목(AAA)도 allow_non_rebalance_exits 시 당일 손절 신호를 놓치지 않는다."""
    t0 = datetime(2023, 1, 2)
    t1 = datetime(2023, 1, 3)
    t2 = datetime(2023, 1, 4)
    t3 = datetime(2023, 1, 5)
    timeline = [t0, t1, t2, t3]
    prices = {
        "AAA": {t0: 10000, t1: 10000, t2: 11000, t3: 10800},
        "BBB": {t0: 10000, t1: 10000, t2: 11000, t3: 11000},
        "CCC": {t0: 10000, t1: 10000, t2: 10000, t3: 10000},
    }
    pm = PortfolioManager(Decimal("1000000"))
    engine = BacktestEngine(
        BacktestConfig(initial_capital=Decimal("1000000"), start_date=t0, end_date=t3),
        pm,
        _zero_cost_sim(),
        RiskManager(
            RiskConfig(
                max_positions=3,
                max_position_pct=Decimal("0.60"),
                max_total_invested_pct=Decimal("1.0"),
                min_cash_pct=Decimal("0.0"),
                max_order_pct=Decimal("0.60"),
            )
        ),
    )

    def get_weights(ts: datetime, _s: object, _r: object) -> dict[str, Decimal]:
        if ts == t0:
            return {"AAA": Decimal("0.5"), "BBB": Decimal("0.5")}
        return {"CCC": Decimal("1.0")}

    def get_signal(sym: str, ts: datetime) -> Signal | None:
        # t2는 리밸런싱 당일(reb_due=True): AAA는 리밸런싱 보호, BBB는 리밸런싱 매도 대상
        if ts == t2 and sym in ("AAA", "BBB"):
            return Signal(sym, ts, SignalAction.SELL, "dist_day_stop: body=-3.0%")
        return None

    res = engine.run(
        timeline=timeline,
        get_bar=lambda s, t: _bar(s, t, prices[s][t]),
        get_target_weights=get_weights,
        get_signal=get_signal,
        rebalance_config=RebalanceConfig(
            cadence_bars=2,
            no_trade_band=Decimal("0.02"),
            cost_buffer_pct=Decimal("0"),
            protect_profitable_uptrend=True,
            allow_non_rebalance_exits=True,
        ),
        get_uptrend_symbols=lambda _ts: {"AAA", "CCC"},
    )
    aaa_sells = [tr for tr in res.trades if tr.symbol == "AAA"]
    bbb_sells = [tr for tr in res.trades if tr.symbol == "BBB"]
    # AAA는 t2 당일 get_signal 손절로 t3 시가 청산, BBB는 리밸런싱 매도와 중복 없이 1건만 체결
    assert len(aaa_sells) == 1
    assert aaa_sells[0].exit_timestamp == t3
    assert aaa_sells[0].exit_reason == "dist_day_stop: body=-3.0%"
    assert len(bbb_sells) == 1
    assert bbb_sells[0].exit_reason == "rebalance_exit"

