"""005930 KRX 실제 데이터 → RSI+CCI Baseline → Full Backtest."""

from datetime import datetime
from decimal import Decimal

import pandas as pd

from trading_engine.backtest.engine import BacktestConfig, BacktestEngine
from trading_engine.common import Side
from trading_engine.evaluation.analyzer import PerformanceAnalyzer
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.features.engine import FeatureEngine
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.strategy.baseline import create_baseline
from trading_engine.strategy.context import StrategyContext

INITIAL_CAPITAL = Decimal("10000000")
CSV_PATH = "data/processed/005930.csv"


def run():
    df = pd.read_csv(CSV_PATH, parse_dates=["timestamp"])
    print(f"  Data: {len(df)} rows, {df['timestamp'].min().date()} ~ {df['timestamp'].max().date()}")
    print(f"  Price: {df['close'].min():.0f} ~ {df['close'].max():.0f}")
    timeline = [t.to_pydatetime() for t in df["timestamp"]]

    portfolio = PortfolioManager(INITIAL_CAPITAL)
    execution = ExecutionSimulator()
    fe = FeatureEngine()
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
            return ExecutionBar(symbol=symbol, timestamp=ts, open=Decimal("0"),
                               high=Decimal("0"), low=Decimal("0"),
                               close=Decimal("0"), volume=Decimal("0"))
        r = row.iloc[0]
        return ExecutionBar(symbol=symbol, timestamp=ts, open=Decimal(str(r["open"])),
                           high=Decimal(str(r["high"])), low=Decimal(str(r["low"])),
                           close=Decimal(str(r["close"])), volume=Decimal(str(r["volume"])))

    def get_signal(symbol: str, ts: datetime):
        idx = df[df["timestamp"] == pd.Timestamp(ts)].index
        if len(idx) == 0:
            return None
        i = idx[0]
        snap = fe.compute_latest(df.iloc[: i + 1], symbol)
        if snap.rsi_14 is None or snap.cci_20 is None:
            return None
        pos = portfolio.get_position(symbol)
        ctx = StrategyContext(
            timestamp=ts, symbol=symbol,
            position_held=pos is not None,
            has_sufficient_history=True,
            features={"rsi_14": snap.rsi_14, "cci_20": snap.cci_20},
            entry_price=float(pos.average_entry_price) if pos else 0.0,
            current_price=float(Decimal(str(df["close"].iloc[i]))),
        )
        return strategy.on_bar(ctx)

    result = engine.run(timeline=timeline, get_bar=get_bar, get_signal=get_signal)
    snap = portfolio.snapshot()
    prices_map = {p.symbol: p.current_price for p in portfolio.get_positions()}
    equity = float(portfolio.get_equity(prices_map))
    cash = float(snap.cash)
    eq_curve = [float(e.total_equity) for e in result.equity_curve]

    analyzer = PerformanceAnalyzer()
    report = analyzer.analyze(eq_curve, [])
    total_return = (equity / 10000000 - 1) * 100
    total_profit = equity - 10000000
    buy_count = len([e for e in strategy.events if e.event_type == "BUY"])
    sell_count = len([e for e in strategy.events if e.event_type in ("SELL", "EXIT")])
    trades = min(buy_count, sell_count)

    print(f"\n{'='*50}")
    print(f"  BASELINE v1 - RSI(35) + CCI(-100) Mean Reversion")
    print(f"  Symbol: 005930 | Period: 2020-2024 | 5 years")
    print(f"{'='*50}")
    print(f"  Initial Capital:    {10000000:>12,}")
    print(f"  Final Equity:       {equity:>12,.0f}")
    print(f"  Total Profit:       {total_profit:>+12,.0f}")
    print(f"  Total Return:       {total_return:>+11.2f}%")
    print(f"  Max Drawdown:       {report.max_drawdown_pct:>11.2f}%")
    print(f"  Sharpe Ratio:       {report.sharpe_ratio:>11.2f}")
    print(f"  Round-trip Trades:  {trades:>12}")
    violations = portfolio.verify_invariants(prices_map)
    print(f"  Invariants:         {'PASS' if not violations else violations}")
    print(f"{'='*50}")


if __name__ == "__main__":
    run()
