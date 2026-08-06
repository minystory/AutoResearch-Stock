"""S-004.3: Hold 20d x SL Grid — Final Exit Verification."""

import pandas as pd
import numpy as np
from collections import defaultdict

SYMBOLS = ["005930", "000660", "005380", "000270", "035420"]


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
            result.append({"sym": sym, "t": t, "ep": c[t], "close": c, "year": year, "era": "2020-22" if year <= 2022 else "2023-24"})
    return result


def simulate(ents, hold=20, sl=None):
    gross = []
    for e in ents:
        c, t, ep = e["close"], e["t"], e["ep"]
        exit_i = min(t + hold, len(c) - 1)
        for x in range(t + 1, exit_i + 1):
            if sl is not None and (c[x] - ep) / ep <= sl:
                exit_i = x
                break
        gross.append((c[exit_i] - ep) * 10)
    return gross


def metric(gross):
    nt = len(gross)
    if nt == 0:
        return 0, 0, 0, 0, 0
    wins = [g for g in gross if g > 0]
    losses = [g for g in gross if g < 0]
    wr = len(wins) / nt
    avg_w = sum(wins) / len(wins) if wins else 0
    avg_l = sum(losses) / len(losses) if losses else 0
    exp = wr * avg_w - (1 - wr) * abs(avg_l)
    total = sum(gross)
    srt = sorted(gross, reverse=True)
    ex1 = total - srt[0]
    ex3 = total - sum(srt[:3])
    return round(exp, 2), round(total, 0), round(ex1, 0), round(ex3, 0), nt


if __name__ == "__main__":
    ents = entries()
    print(f"\n{'='*85}")
    print(f"  S-004.3: Hold 20d x Stop Loss Grid — Final Exit Verification")
    print(f"{'='*85}")

    # Hold 20d x SL Grid by Era
    print(f"\n  [Hold 20d x SL Grid]")
    print(f"  {'SL':<8} {'Era':<10} {'N':>4} {'WR':>6} {'Exp':>12} {'GrossP&L':>14} {'ExTop1':>12} {'ExTop3':>12}")
    print(f"  {'-'*80}")
    for sl in [None, -0.03, -0.04, -0.05, -0.06]:
        for era in ["2020-22", "2023-24", "ALL"]:
            g = [e for e in ents if era == "ALL" or e["era"] == era]
            gross = simulate(g, 20, sl)
            exp, pnl, ex1, ex3, nt = metric(gross)
            wr = len([x for x in gross if x > 0]) / max(1, nt) * 100
            sl_label = "No SL" if sl is None else f"{sl:.0%}"
            print(f"  {sl_label:<8} {era:<10} {nt:>4} {wr:>5.1f}% {exp:>+12,.0f} {pnl:>+16,.0f} {ex1:>+12,.0f} {ex3:>+12,.0f}")

    # Cross-Symbol at best SL (No SL, Hold 20d)
    print(f"\n  [Cross-Symbol: Hold 20d, No SL]")
    for sym in SYMBOLS:
        for era in ["2020-22", "2023-24"]:
            g = [e for e in ents if e["sym"] == sym and e["era"] == era]
            gross = simulate(g, 20, None)
            exp, pnl, ex1, _, nt = metric(gross)
            ok = "OK" if exp > 0 else "FAIL"
            print(f"  {sym:<8} {era}: N={nt:>3} Exp={exp:>+12,.0f} P&L={pnl:>+14,.0f} ExTop1={ex1:>+12,.0f} {ok}")

    # Yearly breakdown
    print(f"\n  [Yearly: Hold 20d, No SL]")
    for y in range(2020, 2025):
        g = [e for e in ents if e["year"] == y]
        gross = simulate(g, 20, None)
        exp, pnl, ex1, _, nt = metric(gross)
        print(f"  {y}: N={nt:>3} Exp={exp:>+12,.0f} P&L={pnl:>+14,.0f} ExTop1={ex1:>+12,.0f}")

    # Verdict
    all_ents = ents
    gross20 = simulate(all_ents, 20, None)
    exp, pnl, ex1, ex3, nt = metric(gross20)
    g23 = [e for e in ents if e["era"] == "2023-24"]
    gross23 = simulate(g23, 20, None)
    e23, _, ex23, _, _ = metric(gross23)
    pos_syms = sum(1 for sym in SYMBOLS if metric(simulate([e for e in g23 if e["sym"] == sym], 20, None))[0] > 0)
    by_year = defaultdict(list)
    for e, g in zip(ents, gross20):
        by_year[e["year"]].append(g)
    yrs_ok = sum(1 for v in by_year.values() if sum(v) > 0)

    print(f"\n{'='*85}")
    print(f"  S-004.3 FINAL VERDICT — Hold 20d, No SL")
    checks = [
        ("GrossExp > 0", exp > 0),
        ("ExTop1 > 0", ex1 > 0),
        ("ExTop3 > 0", ex3 > 0),
        ("2023-24 Exp > 0", e23 > 0),
        ("2023-24 ExTop1 > 0", ex23 > 0),
        (f"Symbols >= 3/5 ({pos_syms})", pos_syms >= 3),
        (f"Years >= 3/5 ({yrs_ok})", yrs_ok >= 3),
        (f"Trades >= 30 ({nt})", nt >= 30),
    ]
    for label, ok in checks:
        print(f"  [{('PASS' if ok else 'FAIL')}] {label}")
    all_ok = all(v for _, v in checks)
    print(f"\n  Status: {'VALIDATED CANDIDATE' if all_ok else 'NEEDS WORK'}")
