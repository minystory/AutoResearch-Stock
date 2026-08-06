"""S-001.6~S-001.10: Proximity Grid → Trend State → Cross-Symbol → Walk-Forward → Verdict."""

from collections import defaultdict
import pandas as pd
import numpy as np

CSV = "data/processed/005930.csv"
SYMBOLS = ["005930", "000660", "005380", "000270", "035420"]


def sma(arr, p):
    out = np.full(len(arr), np.nan)
    if len(arr) >= p:
        out[p - 1:] = pd.Series(arr).rolling(p).mean().values[p - 1:]
    return out


def all_candidates(df):
    close = df["close"].values
    high = df["high"].values
    n = len(df)
    ma50 = sma(close, 50)
    ma200 = sma(close, 200)
    candidates = []
    for i in range(200, n - 21):
        if pd.isna(ma200[i]):
            continue
        if close[i] <= ma200[i]:
            continue
        ep = df["open"].iloc[i + 1] if i + 1 < n else close[i]
        ma50_dist = (close[i] / ma50[i] - 1) * 100
        ma200_dist = (close[i] / ma200[i] - 1) * 100
        ma200_slope = (ma200[i] / ma200[i - 20] - 1) * 100 if i >= 20 else 0
        fut_5d = (close[min(i + 5, n - 1)] - ep) / ep * 100
        fut_10d = (close[min(i + 10, n - 1)] - ep) / ep * 100
        fut_20d = (close[min(i + 20, n - 1)] - ep) / ep * 100
        ph = np.max(high[i: min(i + 21, n)])
        pl = np.min(close[i: min(i + 21, n)])
        mfe_20d = (ph - ep) / ep * 100
        mae_20d = (pl - ep) / ep * 100
        candidates.append({
            "ma50_dist": ma50_dist, "ma200_dist": ma200_dist,
            "ma200_slope": ma200_slope,
            "fut_5d": fut_5d, "fut_10d": fut_10d, "fut_20d": fut_20d,
            "mfe_20d": mfe_20d, "mae_20d": mae_20d, "year": df["timestamp"].iloc[i].year,
        })
    return candidates


def analyze_bins(candidates, key, bins, label_fn):
    print(f"  {'Bin':<14} {'N':>5} {'Ret5d':>8} {'Ret10d':>8} {'Ret20d':>8} {'MFE':>8} {'MAE':>8}")
    print(f"  {'-'*60}")
    for lo, hi in bins:
        group = [c for c in candidates if lo <= c[key] < hi]
        if not group:
            continue
        n = len(group)
        r5 = np.mean([c["fut_5d"] for c in group])
        r10 = np.mean([c["fut_10d"] for c in group])
        r20 = np.mean([c["fut_20d"] for c in group])
        mfe = np.mean([c["mfe_20d"] for c in group])
        mae = np.mean([c["mae_20d"] for c in group])
        print(f"  {label_fn(lo,hi):<14} {n:>5} {r5:>+7.2f}% {r10:>+7.2f}% {r20:>+7.2f}% {mfe:>+7.2f}% {mae:>+7.2f}%")


def metrics_from_candidates(candidates):
    gross = [(c["fut_10d"] / 100) * 70000 * 10 for c in candidates]  # ~70000 avg price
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
    df = pd.read_csv(CSV, parse_dates=["timestamp"])
    cand = all_candidates(df)
    print(f"\n{'='*70}")
    print(f"  S-001.6: MA200 x MA50 Proximity Grid ({len(cand)} candidates)")
    print(f"{'='*70}")

    # ─── S-001.6: MA50 Proximity Grid ───
    bins = [(-100, -5), (-5, -2), (-2, 0), (0, 2), (2, 5), (5, 100)]
    analyze_bins(cand, "ma50_dist", bins, lambda lo, hi: f"{lo}~{hi}%")

    # ─── S-001.6b: Best bin simulation ───
    best_exp, best_lo, best_hi = -999, 0, 0
    for lo, hi in bins:
        group = [c for c in cand if lo <= c["ma50_dist"] < hi]
        exp, pnl, ex1, nt = metrics_from_candidates(group)
        if exp > best_exp:
            best_exp, best_lo, best_hi = exp, lo, hi
    print(f"\n  Best bin: MA50 dist {best_lo}~{best_hi}% GrossExp={best_exp:+.0f}")

    # ─── S-001.7: MA200 Trend State × MA50 Proximity 2D ───
    print(f"\n{'='*70}")
    print(f"  S-001.7: MA200 Trend State x MA50 Proximity")
    print(f"{'='*70}")
    up = [c for c in cand if c["ma200_slope"] > 0.1]
    flat = [c for c in cand if -0.1 <= c["ma200_slope"] <= 0.1]
    down = [c for c in cand if c["ma200_slope"] < -0.1]
    for label, group in [("MA200 UP", up), ("MA200 FLAT", flat), ("MA200 DOWN", down)]:
        exp, pnl, ex1, nt = metrics_from_candidates(group)
        avg_ret = np.mean([c["fut_10d"] for c in group]) if group else 0
        print(f"  {label:<15} N={nt:>4} AvgRet10d={avg_ret:>+6.2f}% Exp={exp:>+8.0f} P&L={pnl:>+10,.0f}")

    print(f"\n  [2D Matrix: MA200 slope x MA50 distance bins]")
    for slope_label, slope_group in [("UP", up), ("FLAT", flat), ("DOWN", down)]:
        for lo, hi in [(-5, 0), (0, 5)]:
            sub = [c for c in slope_group if lo <= c["ma50_dist"] < hi]
            if sub:
                avg_r = np.mean([c["fut_10d"] for c in sub])
                print(f"  {slope_label:<6} MA50{lo}~{hi}% N={len(sub):>4} Ret10d={avg_r:>+6.2f}%")

    # ─── S-001.8: Cross-Symbol ───
    print(f"\n{'='*70}")
    print(f"  S-001.8: Cross-Symbol (Close>MA200, MA50 dist -5~0%)")
    print(f"{'='*70}")
    all_sym_cand = []
    for sym in SYMBOLS:
        sdf = pd.read_csv(f"data/processed/{sym}.csv", parse_dates=["timestamp"])
        sc = all_candidates(sdf)
        filtered = [c for c in sc if -5 <= c["ma50_dist"] <= 0]
        exp, pnl, ex1, nt = metrics_from_candidates(filtered)
        ok = "OK" if exp > 0 else "FAIL"
        print(f"  {sym:<8} N={nt:>4} Exp={exp:>+8.0f} P&L={pnl:>+10,.0f} {ok}")
        all_sym_cand.extend(filtered)
    exp_all, pnl_all, ex1_all, nt_all = metrics_from_candidates(all_sym_cand)
    print(f"  {'ALL':<8} N={nt_all:>4} Exp={exp_all:>+8.0f} P&L={pnl_all:>+10,.0f} ExTop1={ex1_all:>+10,.0f}")

    # ─── S-001.9: Walk-Forward ───
    print(f"\n{'='*70}")
    print(f"  S-001.9: Walk-Forward (Close>MA200, MA50 dist -5~0%)")
    print(f"{'='*70}")
    for label, start, end in [("2020-22", "2020", "2022"), ("2023-24", "2023", "2024")]:
        wf = [c for c in cand if c["year"] >= int(start) and c["year"] <= int(end) and -5 <= c["ma50_dist"] <= 0]
        exp, pnl, ex1, nt = metrics_from_candidates(wf)
        ok = "PASS" if exp > 0 and ex1 > 0 else "FAIL"
        print(f"  {label}: N={nt} Exp={exp:>+8.0f} P&L={pnl:>+10,.0f} ExTop1={ex1:>+10,.0f} {ok}")

    # ─── S-001.10: Verdict ───
    full_filtered = [c for c in cand if -5 <= c["ma50_dist"] <= 0]
    exp, pnl, ex1, nt = metrics_from_candidates(full_filtered)
    def _ck_sym(sym):
        sdf = pd.read_csv(f"data/processed/{sym}.csv", parse_dates=["timestamp"])
        sc = all_candidates(sdf)
        fc = [c for c in sc if -5 <= c["ma50_dist"] <= 0]
        e, _, _, _ = metrics_from_candidates(fc)
        return e

    pos_syms = sum(1 for sym in SYMBOLS if _ck_sym(sym) > 0)
    by_year = defaultdict(list)
    for c in full_filtered:
        by_year[c["year"]].append((c["fut_10d"] / 100) * 70000 * 10)
    yrs_ok = sum(1 for v in by_year.values() if sum(v) > 0)

    print(f"\n{'='*70}")
    print(f"  S-001.10: FINAL VERDICT (Close>MA200, MA50 dist -5~0%)")
    print(f"{'='*70}")
    checks = {
        "GrossExp > 0": exp > 0,
        "ExTop1 > 0": ex1 > 0,
        f"Trades >= 30 ({nt})": nt >= 30,
        f"Years >= 3/5 ({yrs_ok})": yrs_ok >= 3,
        f"Symbols >= 3/5 ({pos_syms})": pos_syms >= 3,
    }
    for label, ok in checks.items():
        print(f"  [{('PASS' if ok else 'FAIL')}] {label}")
    all_ok = all(checks.values())
    print(f"\n  S-001: {'STRATEGY VALIDATED' if all_ok else 'HYPOTHESIS FAILED - needs more work'}")
