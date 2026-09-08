"""S-004.1~S-004.2: Hold Period Grid + Stop Loss Grid."""

import pandas as pd
import numpy as np
from collections import defaultdict

SYMBOLS = ["005930", "000660", "005380", "000270", "035420"]


def load_all():
    return {sym: pd.read_csv(f"data/processed/{sym}.csv", parse_dates=["timestamp"]) for sym in SYMBOLS}


def simulate_entry(data):
    closes_arr = np.column_stack([np.array(d["close"]) for d in data.values()])
    bench = np.mean(closes_arr, axis=1)
    entries = []
    for sym in SYMBOLS:
        c = np.array(data[sym]["close"])
        n = len(c)
        r20 = np.full(n, np.nan)
        r5 = np.full(n, np.nan)
        br20 = np.full(n, np.nan)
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
            era = "2020-22" if pd.Timestamp(data[sym]["timestamp"].iloc[t]).year <= 2022 else "2023-24"
            entries.append({"sym": sym, "era": era, "t": t, "entry_price": c[t], "close": c})
    return entries


def metric(gross):
    nt = len(gross)
    if nt == 0:
        return 0, 0, 0, 0
    wins = [g for g in gross if g > 0]
    losses = [g for g in gross if g < 0]
    wr = len(wins) / nt
    avg_w = sum(wins) / len(wins) if wins else 0
    avg_l = sum(losses) / len(losses) if losses else 0
    exp = wr * avg_w - (1 - wr) * abs(avg_l)
    total = sum(gross)
    ex1 = total - max(gross) if gross else 0
    return round(exp, 2), round(total, 0), round(ex1, 0), nt


if __name__ == "__main__":
    data = load_all()
    entries = simulate_entry(data)

    # S-004.1: Hold Period Grid
    print(f"\n{'='*85}")
    print(f"  S-004.1: Hold Period Grid")
    print(f"{'='*85}")
    print(f"  {'Hold':<6} {'Era':<10} {'N':>4} {'WR':>6} {'MeanRet':>8} {'Exp':>10} {'GrossP&L':>12} {'ExTop1':>10}")
    print(f"  {'-'*80}")
    for hold in [3, 5, 7, 10, 15, 20]:
        for era in ["2020-22", "2023-24", "ALL"]:
            gross = []
            for e in entries:
                if era != "ALL" and e["era"] != era:
                    continue
                t = e["t"]
                c = e["close"]
                n = len(c)
                if t + hold >= n:
                    continue
                exit_p = c[t + hold]
                gross.append((exit_p - e["entry_price"]) * 10)
            exp, pnl, ex1, nt = metric(gross)
            wr = len([g for g in gross if g > 0]) / max(1, nt) * 100
            avg_r = np.mean([g / (e["entry_price"] * 10) * 100 for g, e in zip(gross, [e for e in entries if era == "ALL" or e["era"] == era])]) if gross else 0
            print(f"  {hold:<6} {era:<10} {nt:>4} {wr:>5.1f}% {avg_r:>+7.2f}% {exp:>+10,.0f} {pnl:>+14,.0f} {ex1:>+10,.0f}")

    # Best era comparison
    print(f"\n  [Best Hold]")
    for era in ["2020-22", "2023-24"]:
        best_h, best_e = 0, -99999
        for hold in [3, 5, 7, 10, 15, 20]:
            gross = []
            for e in entries:
                if e["era"] != era:
                    continue
                t, c = e["t"], e["close"]
                if t + hold >= len(c):
                    continue
                gross.append((c[t + hold] - e["entry_price"]) * 10)
            exp, _, _, _ = metric(gross)
            if exp > best_e:
                best_e, best_h = exp, hold
        print(f"  {era}: Best hold={best_h}d Exp={best_e:+,.0f}")

    # S-004.2: Stop Loss Grid (hold=15d, best compromise)
    print(f"\n{'='*85}")
    print(f"  S-004.2: Stop Loss Grid (Hold=15d)")
    print(f"{'='*85}")
    print(f"  {'SL':<10} {'Era':<10} {'N':>4} {'WR':>6} {'Exp':>10} {'GrossP&L':>12} {'ExTop1':>10}")
    print(f"  {'-'*80}")
    for sl in [None, -0.03, -0.04, -0.05, -0.06]:
        sl_label = "No SL" if sl is None else f"{sl:.0%}"
        for era in ["2020-22", "2023-24"]:
            gross = []
            for e in entries:
                if e["era"] != era:
                    continue
                t, ep, c = e["t"], e["entry_price"], e["close"]
                exit_idx = min(t + 15, len(c) - 1)
                for x in range(t + 1, exit_idx + 1):
                    if sl is not None and (c[x] - ep) / ep <= sl:
                        exit_idx = x
                        break
                gross.append((c[exit_idx] - ep) * 10)
            exp, pnl, ex1, nt = metric(gross)
            wr = len([g for g in gross if g > 0]) / max(1, nt) * 100
            print(f"  {sl_label:<10} {era:<10} {nt:>4} {wr:>5.1f}% {exp:>+10,.0f} {pnl:>+14,.0f} {ex1:>+10,.0f}")

    # Cross-symbol check for best combo
    best_hold = 15
    print(f"\n  [Cross-Symbol at Hold={best_hold}d]")
    for sym in SYMBOLS:
        for era in ["2020-22", "2023-24"]:
            gross = []
            for e in entries:
                if e["sym"] != sym or e["era"] != era:
                    continue
                t, c = e["t"], e["close"]
                if t + best_hold < len(c):
                    gross.append((c[t + best_hold] - e["entry_price"]) * 10)
            exp, _, _, nt = metric(gross)
            if nt > 0:
                print(f"  {sym:<8} {era}: N={nt:>3} Exp={exp:>+8,.0f}")
