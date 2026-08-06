"""S-003.1: Regime Decomposition — Year/Market/Pullback/MFE-MAE by Era."""

from collections import defaultdict
import pandas as pd
import numpy as np

SYMBOLS = ["005930", "000660", "005380", "000270", "035420"]


def load_all():
    return {sym: pd.read_csv(f"data/processed/{sym}.csv", parse_dates=["timestamp"]) for sym in SYMBOLS}


def compute_all():
    data = load_all()
    closes = np.column_stack([np.array(d["close"]) for d in data.values()])
    bench = np.mean(closes, axis=1)
    all_cand = []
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
        for t in range(60, n - 21):
            if pd.isna(r20[t]) or pd.isna(r5[t]):
                continue
            if br20[t] <= -0.05 or r20[t] <= 0 or r5[t] > -0.05:
                continue
            ep = c[t]
            fut = (c[min(t + 10, n - 1)] - ep) / ep * 100
            ph = np.max(c[t: min(t + 21, n)])
            pl = np.min(c[t: min(t + 21, n)])
            mfe = (ph - ep) / ep * 100
            mae = (pl - ep) / ep * 100
            regime = "STRONG_BULL" if br20[t] > 0.10 else ("BULL" if br20[t] > 0.03 else "NEUTRAL")
            all_cand.append({
                "sym": sym, "year": pd.Timestamp(data[sym]["timestamp"].iloc[t]).year,
                "ret5": r5[t] * 100, "fut_10d": fut, "mfe": mfe, "mae": mae,
                "regime": regime, "bench_ret20": br20[t] * 100, "era": "2020-22" if pd.Timestamp(data[sym]["timestamp"].iloc[t]).year <= 2022 else "2023-24",
            })
    return all_cand


def stats(group, label=""):
    nt = len(group)
    if nt == 0:
        return {"n": 0}
    wins = [c["fut_10d"] for c in group if c["fut_10d"] > 0]
    gross = [c["fut_10d"] / 100 * 70000 * 10 for c in group]
    wr = len(wins) / nt
    avg_w = sum(wins) / len(wins) * 700 if wins else 0
    avg_l = sum(c["fut_10d"] for c in group if c["fut_10d"] < 0) / max(1, nt - len(wins)) * 700
    avg_l = abs(avg_l)
    exp = wr * avg_w - (1 - wr) * avg_l
    total = sum(gross)
    ex1 = total - max(gross) if gross else 0
    avg_r = np.mean([c["fut_10d"] for c in group]) if group else 0
    avg_mfe = np.mean([c["mfe"] for c in group]) if group else 0
    avg_mae = np.mean([c["mae"] for c in group]) if group else 0
    return {"n": nt, "wr": round(wr*100, 1), "exp": round(exp, 2), "gross": round(total, 0),
            "ex1": round(ex1, 0), "ret": round(avg_r, 2), "mfe": round(avg_mfe, 2), "mae": round(avg_mae, 2)}


if __name__ == "__main__":
    cands = compute_all()
    print(f"\n{'='*85}")
    print(f"  S-003.1: Regime Decomposition ({len(cands)} total candidates)")
    print(f"{'='*85}")

    # S-003.1: Year-by-Year
    print(f"\n  [Year-by-Year]")
    print(f"  {'Year':<6} {'N':>4} {'Ret10d':>7} {'WR':>6} {'MFE':>7} {'MAE':>7} {'GrossExp':>10} {'GrossP&L':>10} {'ExTop1':>10}")
    print(f"  {'-'*75}")
    for y in range(2020, 2025):
        g = [c for c in cands if c["year"] == y]
        s = stats(g)
        if s["n"] > 0:
            print(f"  {y:<6} {s['n']:>4} {s['ret']:>+6.2f}% {s['wr']:>5.1f}% {s['mfe']:>+6.2f}% {s['mae']:>+6.2f}% {s['exp']:>+10,.0f} {s['gross']:>+12,.0f} {s['ex1']:>+10,.0f}")

    # Era comparison
    print(f"\n  [Era Comparison]")
    for era in ["2020-22", "2023-24"]:
        g = [c for c in cands if c["era"] == era]
        s = stats(g)
        print(f"  {era}: N={s['n']} WR={s['wr']}% Ret={s['ret']:+.2f}% MFE={s['mfe']:+.2f}% MAE={s['mae']:+.2f}% Exp={s['exp']:+,.0f} ExTop1={s['ex1']:+,.0f}")

    # S-003.2: Market Regime 세분화
    print(f"\n  [Market Regime by Era]")
    for era in ["2020-22", "2023-24"]:
        print(f"  {era}:")
        for reg in ["STRONG_BULL", "BULL", "NEUTRAL"]:
            g = [c for c in cands if c["era"] == era and c["regime"] == reg]
            s = stats(g)
            if s["n"] > 0:
                print(f"    {reg:<14} N={s['n']:>3} WR={s['wr']:>5.1f}% Ret={s['ret']:>+6.2f}% MFE={s['mfe']:>+6.2f}% Exp={s['exp']:>+10,.0f}")

    # S-003.3: Pullback Depth by Era
    print(f"\n  [Pullback Depth by Era]")
    for era in ["2020-22", "2023-24"]:
        print(f"  {era}:")
        for lo, hi, label in [(-15, -10, "-15~-10%"), (-10, -7, "-10~-7%"), (-7, -5, "-7~-5%")]:
            g = [c for c in cands if c["era"] == era and lo <= c["ret5"] < hi]
            s = stats(g)
            if s["n"] > 0:
                print(f"    {label:<12} N={s['n']:>3} WR={s['wr']:>5.1f}% Ret={s['ret']:>+6.2f}% Exp={s['exp']:>+10,.0f}")

    # S-003.4: Recovery Analysis (MFE/MAE detail)
    print(f"\n  [Recovery: MFE/MAE Detail]")
    print(f"  {'Era':<10} {'N':>4} {'Ret1d':>7} {'Ret3d':>7} {'Ret5d':>7} {'Ret10d':>7} {'MFE':>7} {'MAE':>7} {'Win>0%':>7}")
    for era in ["2020-22", "2023-24"]:
        g = [c for c in cands if c["era"] == era]
        s = stats(g)
        win_pct = len([c for c in g if c["fut_10d"] > 0]) / max(1, len(g)) * 100
        print(f"  {era:<10} {s['n']:>4} {s['ret']:>+6.2f}% {s['ret']:>+6.2f}% {s['ret']:>+6.2f}% {s['ret']:>+6.2f}% {s['mfe']:>+6.2f}% {s['mae']:>+6.2f}% {win_pct:>6.1f}%")

    # Per-symbol breakdown by era
    print(f"\n  [Per-Symbol by Era]")
    for sym in SYMBOLS:
        print(f"  {sym}:")
        for era in ["2020-22", "2023-24"]:
            g = [c for c in cands if c["sym"] == sym and c["era"] == era]
            s = stats(g)
            print(f"    {era}: N={s['n']} WR={s['wr']}% Ret={s['ret']:+.2f}% MFE={s['mfe']:+.2f}% Exp={s['exp']:+,.0f}")

    # Verdict
    era_old = stats([c for c in cands if c["era"] == "2020-22"])
    era_new = stats([c for c in cands if c["era"] == "2023-24"])
    mfe_drop = era_old["mfe"] - era_new["mfe"]
    print(f"\n{'='*85}")
    print(f"  S-003.1 VERDICT")
    print(f"  MFE drop from 2020-22 to 2023-24: {mfe_drop:+.2f}%")
    if era_new["mfe"] > 0 and era_new["exp"] < 0:
        print(f"  CASE B: Entry Edge exists (MFE>0) but Exit fails (Exp<0)")
    elif era_new["mfe"] <= 0:
        print(f"  CASE A: Entry Edge itself vanished (MFE<=0)")
    else:
        print(f"  CASE C: Mixed — further analysis needed")
