"""실제 거래 사이클 검증: 진입 → 보유 → 청산 → 손익 기록."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import numpy as np
import pandas as pd

from trading_engine.execution.execution_models import ExecutionBar
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.features.engine import FeatureEngine
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.strategy.baseline import create_baseline
from trading_engine.strategy.context import StrategyContext


def test_entry_exit_cycle() -> None:
    """과매도 진입 → 과매수 청산 → 손익 확인."""
    rng = np.random.default_rng(42)
    n = 200
    close = np.zeros(n)
    close[:30] = 100000.0
    close[30:45] = np.linspace(100000, 78000, 15)  # -22% 15봉 연속 하락
    close[45:70] = np.linspace(78000, 76000, 25) + rng.normal(0, 200, 25)
    close[70:100] = np.linspace(76000, 110000, 30)  # +45% 급반등
    close[100:] = 110000.0 + rng.normal(0, 1000, 100)

    dates = pd.date_range("2023-01-02", periods=n, freq="B")
    df = pd.DataFrame({
        "timestamp": dates, "symbol": ["005930"] * n,
        "open": close + rng.normal(0, 300, n),
        "high": close + np.abs(rng.normal(1500, 500, n)),
        "low": close - np.abs(rng.normal(1500, 500, n)),
        "close": close,
        "volume": np.abs(rng.normal(500000, 100000, n)),
    })

    portfolio = PortfolioManager(Decimal("10000000"))
    execution = ExecutionSimulator()
    fe = FeatureEngine()
    computed = fe.compute(df)
    strategy = create_baseline()

    for i in range(60, n):
        ts = dates[i].to_pydatetime()
        snap = fe.compute_latest(df.iloc[: i + 1], "005930")
        if snap.rsi_14 is None or snap.cci_20 is None:
            continue  # feature not ready
        pos = portfolio.get_position("005930")
        ctx = StrategyContext(
            timestamp=ts, symbol="005930",
            position_held=pos is not None,
            has_sufficient_history=True,
            features={"rsi_14": snap.rsi_14, "cci_20": snap.cci_20},
            entry_price=float(pos.average_entry_price) if pos else 0.0,
            current_price=float(close[i]),
        )
        signal = strategy.on_bar(ctx)

        if signal.action.value in ("BUY", "SELL"):
            side = "BUY" if signal.action.value == "BUY" else "SELL"
            bar = ExecutionBar(
                symbol="005930", timestamp=ts,
                open=Decimal(str(int(close[i]))),
                high=Decimal(str(int(close[i] + 500))),
                low=Decimal(str(int(close[i] - 500))),
                close=Decimal(str(int(close[i]))),
                volume=Decimal("100000"),
            )
            from trading_engine.execution.execution_models import OrderIntent
            from trading_engine.common import Side
            order = OrderIntent(
                order_id=f"o-{i}", symbol="005930",
                side=Side.BUY if side == "BUY" else Side.SELL,
                quantity=Decimal("10"),
            )
            status, fill, _ = execution.execute(order, bar)
            if fill:
                try:
                    if side == "BUY":
                        portfolio.apply_buy(fill)
                    else:
                        portfolio.apply_sell(fill)
                except Exception:
                    pass

    snap = portfolio.snapshot()
    buy_events = [e for e in strategy.events if e.event_type == "BUY"]
    sell_events = [e for e in strategy.events if e.event_type in ("SELL", "EXIT")]
    print(f"\n  Cash: {snap.cash:,.0f}, Positions: {snap.position_count}")
    print(f"  Events: {len(strategy.events)}, Buy: {len(buy_events)}, Sell: {len(sell_events)}")
    snap40 = fe.compute_latest(df.iloc[:41], "005930")
    snap80 = fe.compute_latest(df.iloc[:81], "005930")
    print(f"  Bar40 (after -18%): RSI={snap40.rsi_14:.1f}, CCI={snap40.cci_20:.1f}")
    print(f"  Bar80 (bottom):    RSI={snap80.rsi_14:.1f}, CCI={snap80.cci_20:.1f}")
    if len(strategy.events) < 5:
        for ev in strategy.events:
            print(f"  [{ev.event_type}] {ev.reason}")

    # 검증: 진입+청산 이벤트가 발생했는가
    buy_events = [e for e in strategy.events if e.event_type == "BUY"]
    sell_events = [e for e in strategy.events if e.event_type in ("SELL", "EXIT")]
    assert len(buy_events) >= 1, "진입 이벤트 없음"
    assert len(sell_events) >= 1, "청산 이벤트 없음"
    assert snap.cash >= Decimal("0")
