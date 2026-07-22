"""End-to-End 통합 테스트 — 12개 모듈 전체 파이프라인.

Data → Feature → Signal → Strategy → Risk → Portfolio → Execution → Backtest → Analysis
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from trading_engine.backtest.engine import BacktestConfig, BacktestEngine
from trading_engine.common import Side
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.features.engine import FeatureEngine
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.signal.engine import SignalEngine
from trading_engine.strategy.baseline import create_mock_baseline

INITIAL_CAPITAL = Decimal("10000000")


# ---------------------------------------------------------------------------
# Synthetic OHLCV: 상승 추세 랜덤워크
# ---------------------------------------------------------------------------

def _make_ohlcv(n: int = 120) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    close = 70000.0 + np.cumsum(rng.normal(100, 2000, n))
    close = np.clip(close, 30000, 150000)
    dates = pd.date_range("2024-01-02", periods=n, freq="B")
    return pd.DataFrame({
        "timestamp": dates,
        "symbol": ["005930"] * n,
        "open": close + rng.normal(0, 500, n),
        "high": close + np.abs(rng.normal(2000, 1000, n)),
        "low": close - np.abs(rng.normal(2000, 1000, n)),
        "close": close,
        "volume": np.abs(rng.normal(50000, 10000, n)),
    })


# ---------------------------------------------------------------------------
# Test: Feature Engine reads from CSV → SignalEngine → Strategy → Backtest
# ---------------------------------------------------------------------------

def test_full_pipeline_with_csv() -> None:
    df = _make_ohlcv(120)

    # 1. Data Layer: save to temp CSV
    with TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / "005930.csv"
        df.to_csv(csv_path, index=False)

        from trading_engine.data.csv_provider import CSVDataProvider
        provider = CSVDataProvider(data_dir=tmp)
        loaded = provider.load("005930", datetime(2024, 1, 1), datetime(2024, 12, 31))
        assert len(loaded) == 120

    # 2. Feature Engine
    fe = FeatureEngine()
    features = fe.compute(df)
    assert "rsi_14" in features.columns

    # 3. Signal Engine
    se = SignalEngine()
    latest = fe.compute_latest(df, "005930")
    last_close = float(df["close"].iloc[-1])
    fdict = {
        "close": last_close,
        "ma200": latest.ma60 or 0,
        "ma50": latest.ma20 or 0,
        "pullback_pct": latest.return_5d or 0,
        "trigger": True,
    }
    signal = se.evaluate(fdict, "005930", datetime.now())
    assert signal is not None

    # 4. Strategy
    strategy = create_mock_baseline()
    from trading_engine.strategy.context import StrategyContext
    ctx = StrategyContext(
        timestamp=datetime.now(),
        symbol="005930",
        position_held=False,
        has_sufficient_history=True,
    )
    decision = strategy.on_bar(ctx)
    assert decision.action.value in ("BUY", "SELL", "HOLD")


# ---------------------------------------------------------------------------
# Test: Full Backtest — synthetic data, Baseline strategy
# ---------------------------------------------------------------------------

def test_backtest_pipeline() -> None:
    df = _make_ohlcv(120)
    timeline = [t.to_pydatetime() for t in df["timestamp"]]

    # Modules
    portfolio = PortfolioManager(INITIAL_CAPITAL)
    execution = ExecutionSimulator()
    fe = FeatureEngine()
    computed = fe.compute(df)
    strategy = create_mock_baseline()
    from trading_engine.strategy.context import StrategyContext

    engine = BacktestEngine(
        config=BacktestConfig(
            initial_capital=INITIAL_CAPITAL,
            start_date=timeline[0],
            end_date=timeline[-1],
            symbols=["005930"],
        ),
        portfolio=portfolio,
        execution=execution,
    )

    def get_bar(symbol: str, ts: datetime) -> ExecutionBar:
        row = df[df["timestamp"] == pd.Timestamp(ts)]
        if row.empty:
            price = Decimal("70000")
        else:
            price = Decimal(str(int(row["open"].iloc[0])))
        return ExecutionBar(
            symbol=symbol, timestamp=ts,
            open=price, high=price, low=price, close=price, volume=Decimal("0"),
        )

    def get_signal(symbol: str, ts: datetime):
        # Context-based signal using Strategy Engine
        idx = df[df["timestamp"] == pd.Timestamp(ts)].index
        if len(idx) == 0:
            return None
        i = idx[0]
        if i < 20:  # insufficient history
            return None
        latest = fe.compute_latest(df.iloc[: i + 1], symbol)
        ctx = StrategyContext(
            timestamp=ts,
            symbol=symbol,
            position_held=portfolio.get_position(symbol) is not None,
            has_sufficient_history=i >= 60,
        )
        return strategy.on_bar(ctx)

    result = engine.run(timeline=timeline, get_bar=get_bar, get_signal=get_signal)

    # 검증
    assert result.initial_capital == INITIAL_CAPITAL
    assert len(result.equity_curve) > 0
    # 초기 자본 기준 equity 추적
    first = result.equity_curve[0]
    assert first.total_equity == INITIAL_CAPITAL


# ---------------------------------------------------------------------------
# Test: Performance Analyzer on backtest result
# ---------------------------------------------------------------------------

def test_analyzer_on_backtest() -> None:
    df = _make_ohlcv(120)
    timeline = [t.to_pydatetime() for t in df["timestamp"]]

    portfolio = PortfolioManager(INITIAL_CAPITAL)
    execution = ExecutionSimulator()
    strategy = create_mock_baseline()
    from trading_engine.strategy.context import StrategyContext

    engine = BacktestEngine(
        config=BacktestConfig(
            initial_capital=INITIAL_CAPITAL,
            start_date=timeline[0],
            end_date=timeline[-1],
            symbols=["005930"],
        ),
        portfolio=portfolio,
        execution=execution,
    )

    def get_bar(symbol, ts):
        return ExecutionBar(symbol=symbol, timestamp=ts,
                           open=Decimal("70000"), high=Decimal("71000"),
                           low=Decimal("69000"), close=Decimal("70000"),
                           volume=Decimal("100000"))

    result = engine.run(timeline=timeline, get_bar=get_bar, get_signal=None)

    # Analyzer
    from trading_engine.evaluation.analyzer import PerformanceAnalyzer
    equity = [float(e.total_equity) for e in result.equity_curve]
    analyzer = PerformanceAnalyzer()
    report = analyzer.analyze(equity, [])

    assert report.total_return_pct == 0.0  # No trades → no return
    assert report.total_trades == 0
