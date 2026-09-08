"""S-003: Deep Pullback Recovery — Market!=BEAR + 20d>0 + 5d<=-5%."""

from collections import defaultdict
import pandas as pd
import numpy as np

SYMBOLS = ["005930", "000660", "005380", "000270", "035420"]


def load_all():
    return {sym: pd.read_csv(f"data/processed/{sym}.csv", parse_dates=["timestamp"]) for sym in SYMBOLS}


def compute_features(data):
    closes = np.column_stack([np.array(d["close"]) for d in data.values()])
    bench = np.mean(closes, axis=1)
    results = {}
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
        results[sym] = {"ret20": r20, "ret5": r5, "close": c, "bench_ret20": br20, "ts": data[sym]["timestamp"]}
    return results


def analyze(pb_max=-0.05):
    feats = compute_features(load_all())
    cands = []
    for sym in SYMBOLS:
        f = feats[sym]
        for t in range(60, len(f["close"]) - 21):
            if pd.isna(f["ret20"][t]) or pd.isna(f["ret5"][t]):
                continue
            if f["bench_ret20"][t] <= -0.05:
                continue
            if f["ret20"][t] <= 0:
                continue
            if f["ret5"][t] > pb_max:
                continue
            ep = f["close"][t]
            fut = (f["close"][min(t + 10, len(f["close"]) - 1)] - ep) / ep * 100
            mfe = (np.max(f["close"][t: min(t + 21, len(f["close"]))]) - ep) / ep * 100
            reg = "BULL" if f["bench_ret20"][t] > 0.05 else "NEUTRAL"
            cands.append({"sym": sym, "ret5": f["ret5"][t], "fut_10d": fut, "mfe": mfe, "regime": reg, "year": pd.Timestamp(f["ts"].iloc[t]).year})
    return cands


def metric(cands):
    gross = [c["fut_10d"] / 100 * 70000 * 10 for c in cands]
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
    ex1 = total - max(gross)
    return round(exp, 2), round(total, 0), round(ex1, 0), nt


if __name__ == "__main__":
    cands = analyze()
    exp, pnl, ex1, nt = metric(cands)
    avg_r = np.mean([c["fut_10d"] for c in cands]) if cands else 0
    print(f"\n{'='*70}")
    print(f"  S-003: Deep Pullback Recovery (Non-Bear + 20d>0 + 5d<=-5%)")
    print(f"{'='*70}")
    print(f"  Base: N={nt} Ret10d={avg_r:+.2f}% Exp={exp:+,.0f} P&L={pnl:+,.0f} ExTop1={ex1:+,.0f}")

    for reg in ["BULL", "NEUTRAL"]:
        g = [c for c in cands if c["regime"] == reg]
        e, p, ex, n = metric(g)
        print(f"  {reg:<10} N={n:>4} Exp={e:>+10,.0f} P&L={p:>+12,.0f} ExTop1={ex:>+10,.0f}")

    print(f"\n  [Cross-Symbol]")
    for sym in SYMBOLS:
        g = [c for c in cands if c["sym"] == sym]
        e, p, ex, n = metric(g)
        print(f"  {sym:<8} N={n:>4} Exp={e:>+10,.0f} {'OK' if e>0 else 'FAIL'}")
    pos = sum(1 for sym in SYMBOLS if metric([c for c in cands if c["sym"] == sym])[0] > 0)

    print(f"\n  [Walk-Forward]")
    for label, s, e in [("2020-22", 2020, 2022), ("2023-24", 2023, 2024)]:
        g = [c for c in cands if s <= c["year"] <= e]
        e, p, ex, n = metric(g)
        print(f"  {label}: N={n:>4} Exp={e:>+10,.0f} P&L={p:>+12,.0f} ExTop1={ex:>+10,.0f} {'PASS' if e>0 and ex>0 else 'FAIL'}")

    # Depth bins
    for lo, hi in [(-0.15, -0.10), (-0.10, -0.05)]:
        g = [c for c in cands if lo <= c["ret5"] < hi]
        e, p, ex, n = metric(g)
        r = np.mean([c["fut_10d"] for c in g]) if g else 0
        print(f"  Depth {lo:.0%}~{hi:.0%}: N={n:>4} Ret10d={r:>+6.2f}% Exp={e:>+10,.0f}")

    by_year = defaultdict(list)
    for c in cands:
        by_year[c["year"]].append(c["fut_10d"] / 100 * 70000 * 10)
    yrs_ok = sum(1 for v in by_year.values() if sum(v) > 0)
    wfo24 = metric([c for c in cands if c["year"] >= 2023])

    print(f"\n{'='*70}")
    print(f"  VERDICT")
    checks = [
        ("GrossExp > 0", exp > 0),
        ("ExTop1 > 0", ex1 > 0),
        (f"Trades >= 30 ({nt})", nt >= 30),
        (f"Years >= 3/5 ({yrs_ok})", yrs_ok >= 3),
        (f"Symbols >= 3/5 ({pos})", pos >= 3),
        ("WFO 2023-24 PASS", wfo24[0] > 0 and wfo24[2] > 0),
    ]
    for label, ok in checks:
        print(f"  [{('PASS' if ok else 'FAIL')}] {label}")
    print(f"\n  S-003: {'STRATEGY VALIDATED' if all(v for _,v in checks) else 'HYPOTHESIS FAILED'}")
