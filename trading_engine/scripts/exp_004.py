"""EXP-004: CCI=-200 Verification -- yearly, top-win, RSI dependency."""

from collections import defaultdict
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


def _run(rsi_enabled: bool) -> tuple[float, list[dict], float, float]:
    portfolio = PortfolioManager(INIT)
    execution = ExecutionSimulator()
    rsi_val = 35.0 if rsi_enabled else 999.0  # 999 = effectively no RSI filter
    strategy = StrategyEngine(
        candidate_detector=RsiCciCandidate(rsi_entry=rsi_val, cci_entry=-200.0),
        entry_policy=ApproveCandidates(),
        exit_policy=RsiCciExit(),
    )
    fe = FeatureEngine()
    df = pd.read_csv(CSV, parse_dates=["timestamp"])
    features = fe.compute(df)
    trades: list[dict] = []
    entry_price = 0.0
    entry_date = None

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
            entry_price=float(pos.average_entry_price) if pos else 0.0, current_price=close)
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
            order = OrderIntent(order_id=f"V-{i}", symbol="005930", side=Side.BUY, quantity=qty)
            _, fill, _ = execution.execute(order, bar)
            if fill:
                try:
                    portfolio.apply_buy(fill)
                    entry_price = float(fill.price)
                    entry_date = ts.date()
                except Exception:
                    pass
        elif action == "SELL" and pos is not None:
            order = OrderIntent(order_id=f"V-{i}", symbol="005930", side=Side.SELL, quantity=pos.quantity)
            _, fill, _ = execution.execute(order, bar)
            if fill:
                try:
                    portfolio.apply_sell(fill)
                    gross = (float(fill.price) - entry_price) * 10
                    trades.append({"entry": str(entry_date), "gross": gross, "year": ts.year})
                except Exception:
                    pass

    prices = {p.symbol: p.current_price for p in portfolio.get_positions()}
    equity = float(portfolio.get_equity(prices))
    ret = (equity - 10000000) / 10000000 * 100
    total_gross = sum(t["gross"] for t in trades)
    top_win = max((t["gross"] for t in trades), default=0)
    gross_ex_top = total_gross - top_win if top_win > 0 else total_gross
    return ret, trades, total_gross, gross_ex_top


def yearly_breakdown(trades: list[dict]) -> dict[int, dict]:
    by_year = defaultdict(list)
    for t in trades:
        by_year[t["year"]].append(t["gross"])
    result = {}
    for y in sorted(by_year):
        g = by_year[y]
        wins = [v for v in g if v > 0]
        n = len(g)
        wr = len(wins) / n * 100 if n else 0
        avg_w = sum(wins) / len(wins) if wins else 0
        losses = [v for v in g if v < 0]
        avg_l = sum(losses) / len(losses) if losses else 0
        exp = (wr / 100 * avg_w - (1 - wr / 100) * abs(avg_l))
        result[y] = {"trades": n, "wr": round(wr, 1), "gross_pnl": sum(g),
                     "expectancy": round(exp, 2), "avg_win": round(avg_w, 2), "avg_loss": round(avg_l, 2)}
    return result


if __name__ == "__main__":
    print(f"\n{'='*75}")
    print(f"  EXP-004: CCI=-200 Verification")
    print(f"{'='*75}")

    # Test 1: CCI=-200 + RSI<35
    ret1, trades1, gross1, top_ex1 = _run(rsi_enabled=True)
    yr1 = yearly_breakdown(trades1)
    wins1 = [t["gross"] for t in trades1 if t["gross"] > 0]
    n1 = len(trades1)
    wr1 = len(wins1) / n1 * 100 if n1 else 0
    top_win1 = max(wins1) if wins1 else 0

    # Test 2: CCI=-200 only (no RSI)
    ret2, trades2, gross2, top_ex2 = _run(rsi_enabled=False)
    n2 = len(trades2)
    wins2 = [t["gross"] for t in trades2 if t["gross"] > 0]
    wr2 = len(wins2) / n2 * 100 if n2 else 0

    print(f"\n  [1] YEARLY BREAKDOWN (CCI=-200 + RSI<35)")
    print(f"  {'Year':<6} {'Trades':>6} {'Win%':>7} {'GrossExp':>9} {'GrossP&L':>10} {'AvgWin':>8} {'AvgLoss':>8}")
    print(f"  {'-'*68}")
    for y in sorted(yr1):
        d = yr1[y]
        print(f"  {y:<6} {d['trades']:>6} {d['wr']:>6.1f}% {d['expectancy']:>+8.0f} {d['gross_pnl']:>+10,.0f} {d['avg_win']:>+8.0f} {d['avg_loss']:>+8.0f}")
    print(f"  {'TOTAL':<6} {n1:>6} {wr1:>6.1f}% {gross1/n1:>+8.0f} {gross1:>+10,.0f}")

    print(f"\n  [2] TOP-WIN DEPENDENCY")
    print(f"  Total Gross P&L:        {gross1:>+10,.0f}")
    print(f"  Largest Win:            {top_win1:>+10,.0f}")
    print(f"  Gross P&L ex-Top Win:   {top_ex1:>+10,.0f}")
    top_pct = abs(top_win1 / gross1 * 100) if gross1 != 0 else 0
    print(f"  Top Win / Total:        {top_pct:>10.0f}%")
    print(f"  Top-Win Dependency:     {'HIGH' if top_ex1 <= 0 else 'LOW'}")

    print(f"\n  [3] RSI DEPENDENCY (CCI=-200)")
    print(f"  {'Condition':<20} {'Trades':>6} {'Win%':>7} {'GrossP&L':>10} {'NetRet':>8}")
    print(f"  {'-'*55}")
    print(f"  {'CCI<200 + RSI<35':<20} {n1:>6} {wr1:>6.1f}% {gross1:>+10,.0f} {ret1:>+7.2f}%")
    print(f"  {'CCI<200 only':<20} {n2:>6} {wr2:>6.1f}% {gross2:>+10,.0f} {ret2:>+7.2f}%")
    if n1 > 0 and n2 > 0:
        print(f"  RSI adds: {'EDGE' if gross1 > gross2 else 'NOISE' if abs(gross1-gross2) < 5000 else 'HARM'}")

    print(f"\n  [4] VERDICT")
    years_ok = all(d["expectancy"] > 0 for d in yr1.values())
    topwin_ok = top_ex1 > 0
    checks = [
        ("Yearly GrossExp all > 0", years_ok),
        ("Top-Win Dependency LOW", topwin_ok),
        ("RSI adds value (not harm)", gross1 >= gross2),
    ]
    all_pass = all(v for _, v in checks)
    for label, ok in checks:
        print(f"  [{('PASS' if ok else 'FAIL')}] {label}")
    print(f"\n  FINAL: {'HYPOTHESIS VERIFIED' if all_pass else 'HYPOTHESIS FAILED - Mean Reversion terminated'}")
