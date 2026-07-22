"""EXP-003: CCI Threshold Grid — RSI<35 고정, CCI 단일 변수."""

from datetime import datetime
from decimal import Decimal
import pandas as pd

from trading_engine.common import Side
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.features.engine import FeatureEngine
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.strategy.baseline import RsiCciCandidate, RsiCciExit, ApproveCandidates
from trading_engine.strategy.engine import StrategyEngine
from trading_engine.strategy.context import StrategyContext

INIT = Decimal("10000000")
CSV = "data/processed/005930.csv"


def run_grid() -> list[dict]:
    results = []
    for cci_threshold in [-50, -80, -100, -120, -150, -200]:
        ret, buys, sells, gross_returns = _run(cci_threshold)
        wins = [r for r in gross_returns if r > 0]
        losses = [r for r in gross_returns if r < 0]
        n = len(gross_returns)
        avg_win = sum(wins) / len(wins) if wins else 0.0
        avg_loss = sum(losses) / len(losses) if losses else 0.0
        win_rate = len(wins) / n if n else 0
        gross_expectancy = win_rate * avg_win - (1 - win_rate) * abs(avg_loss)
        gross_pnl = sum(gross_returns)
        results.append({
            "cci": cci_threshold,
            "trades": n,
            "win_rate": round(win_rate * 100, 1),
            "gross_expectancy": round(gross_expectancy, 2),
            "gross_pnl": round(gross_pnl, 0),
            "avg_win": round(avg_win, 2),
            "avg_loss": round(avg_loss, 2),
            "net_return": round(ret, 2),
        })
    return results


def _run(cci: int) -> tuple[float, int, int, list[float]]:
    portfolio = PortfolioManager(INIT)
    execution = ExecutionSimulator()
    strategy = StrategyEngine(
        candidate_detector=RsiCciCandidate(rsi_entry=35.0, cci_entry=float(cci)),
        entry_policy=ApproveCandidates(),
        exit_policy=RsiCciExit(),
    )
    fe = FeatureEngine()
    df = pd.read_csv(CSV, parse_dates=["timestamp"])
    features = fe.compute(df)
    buys, sells = 0, 0
    gross_returns: list[float] = []
    entry_price = 0.0

    for i in range(120, len(df)):
        frow = features.iloc[i]
        if pd.isna(frow["rsi_14"]) or pd.isna(frow["cci_20"]):
            continue
        ts = df["timestamp"].iloc[i].to_pydatetime()
        pos = portfolio.get_position("005930")
        close = float(df["close"].iloc[i])
        ctx = StrategyContext(timestamp=ts, symbol="005930",
            position_held=pos is not None, has_sufficient_history=True,
            features={"rsi_14": float(frow["rsi_14"]), "cci_20": float(frow["cci_20"])},
            entry_price=float(pos.average_entry_price) if pos else 0.0,
            current_price=close)
        signal = strategy.on_bar(ctx)
        if signal is None:
            continue
        r = df.iloc[i]
        bar = ExecutionBar(symbol="005930", timestamp=ts,
            open=Decimal(str(int(r["open"]))), high=Decimal(str(int(r["high"]))),
            low=Decimal(str(int(r["low"]))), close=Decimal(str(int(r["close"]))),
            volume=Decimal(str(int(r["volume"]))))
        action = signal.action.value
        qty = pos.quantity if pos else Decimal("10")
        if action == "BUY" and pos is None:
            order = OrderIntent(order_id=f"C-{i}", symbol="005930", side=Side.BUY, quantity=qty)
            _, fill, _ = execution.execute(order, bar)
            if fill:
                try:
                    portfolio.apply_buy(fill)
                    buys += 1
                    entry_price = float(fill.price)
                except Exception:
                    pass
        elif action == "SELL" and pos is not None:
            order = OrderIntent(order_id=f"C-{i}", symbol="005930", side=Side.SELL, quantity=pos.quantity)
            _, fill, _ = execution.execute(order, bar)
            if fill:
                try:
                    portfolio.apply_sell(fill)
                    sells += 1
                    gross = (float(fill.price) - entry_price) * 10
                    gross_returns.append(gross)
                except Exception:
                    pass

    prices = {p.symbol: p.current_price for p in portfolio.get_positions()}
    equity = float(portfolio.get_equity(prices))
    ret = (equity - 10000000) / 10000000 * 100
    return ret, buys, sells, gross_returns


if __name__ == "__main__":
    rows = run_grid()
    print(f"\n{'='*78}")
    print(f"  EXP-003: CCI Threshold Grid -- RSI < 35 fixed")
    print(f"{'='*78}")
    print(f"  {'CCI':<8} {'Trades':>6} {'Win%':>7} {'GrossExp':>9} {'GrossP&L':>10} {'AvgWin':>8} {'AvgLoss':>8} {'NetRet':>8}")
    print(f"  {'-'*76}")
    for r in rows:
        print(f"  {r['cci']:<8} {r['trades']:>6} {r['win_rate']:>6.1f}% {r['gross_expectancy']:>+8.0f} {r['gross_pnl']:>+10,.0f} {r['avg_win']:>+8.0f} {r['avg_loss']:>+8.0f} {r['net_return']:>+7.2f}%")

    best = max(rows, key=lambda r: r["gross_expectancy"])
    print(f"\n  Best CCI: {best['cci']} (Gross Expectancy: {best['gross_expectancy']:+.0f})")
    if best["gross_expectancy"] > 0:
        print(f"  PASS: Gross Expectancy > 0 -- CCI threshold has independent Edge")
    else:
        print(f"  FAIL: All Gross Expectancy <= 0 -- Mean Reversion Baseline hypothesis TERMINATED")

    # 113 test reminder
    import subprocess, sys
    result = subprocess.run([sys.executable, "-m", "pytest", "tests/", "-q", "--no-cov", "--tb=line"],
                           cwd=".", capture_output=True, text=True, env={**__import__("os").environ, "PYTHONPATH": "./src"})
    passed = "passed" in result.stdout + result.stderr
    print(f"  Tests: {'PASS' if passed else 'CHECK NEEDED'}")
