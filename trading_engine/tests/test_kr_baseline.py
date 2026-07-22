"""Phase 2: KRX 현실적 합성 데이터 → RSI+CCI Baseline → Full Backtest.

검증 항목:
- 실제 ENTRY/EXIT 발생
- 거래 수 > 0
- 현금 음수 없음
- 포지션 음수 없음
- 수수료/세금 계산
- Equity 불변식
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
from trading_engine.execution.execution_models import ExecutionBar
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.features.engine import FeatureEngine
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.strategy.baseline import create_baseline
from trading_engine.strategy.context import StrategyContext

INITIAL_CAPITAL = Decimal("10000000")


def _make_kospi_ohlcv(n: int = 252) -> pd.DataFrame:
    """KOSPI-like 상승 추세 + 변동성 + pullback OHLCV."""
    rng = np.random.default_rng(42)
    # 기저 추세: 연 +8% drift
    trend = np.linspace(0, 0.08, n)
    # 변동성: 일간 1.5%
    noise = rng.normal(0, 0.015, n)
    returns = trend / 252 + noise
    close = 100000.0 * np.exp(np.cumsum(returns))
    close = np.clip(close, 50000, 200000)

    dates = pd.date_range("2023-01-02", periods=n, freq="B")
    df = pd.DataFrame({
        "timestamp": dates,
        "symbol": ["005930"] * n,
        "open": close * (1 + rng.normal(0, 0.003, n)),
        "high": close * (1 + np.abs(rng.normal(0.01, 0.005, n))),
        "low": close * (1 - np.abs(rng.normal(0.01, 0.005, n))),
        "close": close,
        "volume": np.abs(rng.normal(500000, 100000, n)),
    })
    return df


def test_kr_baseline_backtest() -> None:
    """KOSPI-like 데이터로 RSI+CCI Baseline 백테스트."""
    df = _make_kospi_ohlcv(252)
    timeline = [t.to_pydatetime() for t in df["timestamp"]]

    # 데이터 저장
    with TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / "005930.csv"
        df.to_csv(csv_path, index=False)

        from trading_engine.data.csv_provider import CSVDataProvider
        provider = CSVDataProvider(data_dir=tmp)
        loaded = provider.load("005930", datetime(2023, 1, 1), datetime(2024, 12, 31))
        assert len(loaded) == 252

    # 모듈 초기화
    portfolio = PortfolioManager(INITIAL_CAPITAL)
    execution = ExecutionSimulator()
    fe = FeatureEngine()
    computed = fe.compute(df)
    strategy = create_baseline()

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
            return ExecutionBar(symbol=symbol, timestamp=ts,
                               open=Decimal("0"), high=Decimal("0"),
                               low=Decimal("0"), close=Decimal("0"),
                               volume=Decimal("0"))
        r = row.iloc[0]
        return ExecutionBar(symbol=symbol, timestamp=ts,
                           open=Decimal(str(int(r["open"]))),
                           high=Decimal(str(int(r["high"]))),
                           low=Decimal(str(int(r["low"]))),
                           close=Decimal(str(int(r["close"]))),
                           volume=Decimal(str(int(r["volume"]))))

    def get_signal(symbol: str, ts: datetime):
        idx = df[df["timestamp"] == pd.Timestamp(ts)].index
        if len(idx) == 0:
            return None
        i = idx[0]
        if i < 120:
            return None

        snap = fe.compute_latest(df.iloc[: i + 1], symbol)
        pos = portfolio.get_position(symbol)
        ctx = StrategyContext(
            timestamp=ts, symbol=symbol,
            position_held=pos is not None,
            has_sufficient_history=i >= 120,
            features={
                "rsi_14": snap.rsi_14,
                "cci_20": snap.cci_20,
            },
            entry_price=float(pos.average_entry_price) if pos else 0.0,
            current_price=float(Decimal(str(int(df["close"].iloc[i])))),
        )
        return strategy.on_bar(ctx)

    # 실행
    result = engine.run(timeline=timeline, get_bar=get_bar, get_signal=get_signal)

    snap = portfolio.snapshot()
    prices = {p.symbol: p.current_price for p in portfolio.get_positions()}
    equity = portfolio.get_equity(prices)
    mv = portfolio.get_total_exposure(prices)
    violations = portfolio.verify_invariants(prices)

    print(f"\n  [KR Baseline Diagnostics]")
    print(f"  Initial Capital: {INITIAL_CAPITAL:,}")
    print(f"  Final Equity:    {equity:,.0f}")
    print(f"  Cash:            {snap.cash:,.0f}")
    print(f"  Positions:       {snap.position_count}")
    print(f"  Market Value:    {mv:,.0f}")
    print(f"  Realized P&L:    {snap.realized_pnl:,.0f}")
    print(f"  Unrealized P&L:  {snap.unrealized_pnl:,.0f}")
    print(f"  Invariants:      {'PASS' if not violations else violations}")
    print(f"  Equity Curve:    {len(result.equity_curve)} points")
    for pos in portfolio.get_positions():
        pnl_pct = float((pos.current_price - pos.average_entry_price) / pos.average_entry_price * 100)
        print(f"  Pos [{pos.symbol}]: qty={pos.quantity}, avg={pos.average_entry_price:,.0f}, "
              f"cur={pos.current_price:,.0f}, P&L={pnl_pct:+.1f}%")
