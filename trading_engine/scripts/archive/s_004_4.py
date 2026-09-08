"""S-004.4: Cost Model + Monte Carlo Final Verification."""

import pandas as pd
import numpy as np
from collections import defaultdict

SYMBOLS = ["005930", "000660", "005380", "000270", "035420"]
INITIAL = 10_000_000
FEE_RATE = 0.00015
TAX_RATE = 0.0018
SLIPPAGE = 0.0005


def load_all():
    return {sym: pd.read_csv(f"data/processed/{sym}.csv", parse_dates=["timestamp"]) for sym in SYMBOLS}


def entries():
    data = load_all()
    closes_arr = np.column_stack([np.array(d["close"]) for d in data.values()])
    bench = np.mean(closes_arr, axis=1)
    result = []
    for sym in SYMBOLS:
        c = np.array(data[sym]["close"])
        n = len(c)
        r20, r5, br20 = np.full(n, np.nan), np.full(n, np.nan), np.full(n, np.nan)
        for t in range(20, n):
            r20[t] = (c[t] / c[t - 20] - 1)
            br20[t] = (bench[t] / bench[t - 20] - 1)
        for t in range(5, n):
            r5[t] = (c[t] / c[t - 5] - 1)
        for t in range(60, n - 30):
            if pd.isna(r20[t]) or pd.isna(r5[t]):
                continue
            if br20[t] <= -0.05 or r20[t] <= 0 or r5[t] > -0.05:
                continue
            year = pd.Timestamp(data[sym]["timestamp"].iloc[t]).year
            result.append({"sym": sym, "t": t, "ep": c[t], "close": c, "year": year})
    return result


def simulate_trades(ents, hold=20):
    trades = []
    for e in ents:
        c, t, ep = e["close"], e["t"], e["ep"]
        exit_i = min(t + hold, len(c) - 1)
        exit_p = c[exit_i]
        qty = 10
        gross_val = ep * qty
        fee_buy = gross_val * FEE_RATE
        slippage_cost = gross_val * SLIPPAGE
        sell_val = exit_p * qty
        fee_sell = sell_val * FEE_RATE
        tax = sell_val * TAX_RATE
        total_cost = fee_buy + fee_sell + tax + slippage_cost
        entry_cost = ep * qty * (1 + SLIPPAGE) + fee_buy
        exit_net = exit_p * qty * (1 - SLIPPAGE) - fee_sell - tax
        net_pnl = exit_net - entry_cost
        gross_pnl = (exit_p - ep) * qty
        trades.append({"gross": gross_pnl, "net": net_pnl, "cost": total_cost, "year": e["year"], "sym": e["sym"]})
    return trades


def monte_carlo(trades, n_sims=1000):
    rng = np.random.default_rng(42)
    results = []
    for _ in range(n_sims):
        shuffled = rng.permutation(trades)
        equity = INITIAL
        peak = equity
        max_dd = 0.0
        for t in shuffled:
            equity += t["net"]
            peak = max(peak, equity)
            dd = (equity - peak) / peak
            max_dd = min(max_dd, dd)
        results.append({"final_equity": equity, "max_dd": abs(max_dd) * 100})
    return results


if __name__ == "__main__":
    ents = entries()
    trades = simulate_trades(ents)
    nt = len(trades)

    gross_total = sum(t["gross"] for t in trades)
    cost_total = sum(t["cost"] for t in trades)
    net_total = sum(t["net"] for t in trades)

    print(f"\n{'='*70}")
    print(f"  S-004.4: Cost + Monte Carlo Final Report")
    print(f"{'='*70}")

    print(f"\n  [Cost Decomposition]")
    print(f"  Trades:          {nt:>10}")
    print(f"  Gross P&L:       {gross_total:>+12,.0f}")
    print(f"  Total Cost:      {cost_total:>12,.0f}")
    print(f"  Net P&L:         {net_total:>+12,.0f}")
    print(f"  Net Return:      {net_total/INITIAL*100:>+10.2f}%")
    print(f"  Cost/Gross:      {cost_total/abs(gross_total)*100 if gross_total else 0:>10.1f}%")

    print(f"\n  [Per-Era Net P&L]")
    for era in ["2020-22", "2023-24"]:
        g = [t for t in trades if (t["year"] <= 2022) == (era == "2020-22")]
        gross = sum(t["gross"] for t in g)
        cost = sum(t["cost"] for t in g)
        net = sum(t["net"] for t in g)
        print(f"  {era}: Gross={gross:>+12,.0f} Cost={cost:>10,.0f} Net={net:>+12,.0f} ({net/INITIAL*100:+.2f}%)")

    # Monte Carlo
    mc = monte_carlo(trades, 2000)
    finals = [m["final_equity"] for m in mc]
    dd_list = [m["max_dd"] for m in mc]
    print(f"\n  [Monte Carlo (2000 shuffles)]")
    print(f"  Final Equity percentiles:")
    for p in [5, 25, 50, 75, 95]:
        val = np.percentile(finals, p)
        ret = (val - INITIAL) / INITIAL * 100
        print(f"    P{p:>2}: {val:>14,.0f} ({ret:+.1f}%)")
    print(f"  MDD percentiles:")
    for p in [50, 75, 90, 95]:
        print(f"    P{p:>2}: {np.percentile(dd_list, p):>6.1f}%")
    loss_prob = sum(1 for f in finals if f < INITIAL) / len(finals) * 100
    print(f"  Probability of Loss: {loss_prob:.1f}%")
    print(f"  Mean Net Return:    {(np.mean(finals)-INITIAL)/INITIAL*100:+.2f}%")
    print(f"  Median Net Return:  {(np.median(finals)-INITIAL)/INITIAL*100:+.2f}%")
