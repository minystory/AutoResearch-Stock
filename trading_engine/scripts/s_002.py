"""S-002: Relative Strength Rotation — S-002.0 to S-002.5."""

from collections import defaultdict
import pandas as pd
import numpy as np

SYMBOLS = ["005930", "000660", "005380", "000270", "035420"]


def load_all():
    data = {}
    for sym in SYMBOLS:
        df = pd.read_csv(f"data/processed/{sym}.csv", parse_dates=["timestamp"])
        data[sym] = df
    return data


def compute_rs(data):
    """Compute RS = symbol_return - benchmark_return for each symbol."""
    results = {}
    # benchmark = equal-weight average close
    closes = np.column_stack([np.array(d["close"]) for d in data.values()])
    bench = np.mean(closes, axis=1)
    for i, sym in enumerate(SYMBOLS):
        close = np.array(data[sym]["close"])
        n = len(close)
        ret20 = np.full(n, np.nan)
        ret5 = np.full(n, np.nan)
        ret60 = np.full(n, np.nan)
        bench_ret60 = np.full(n, np.nan)
        for t in range(60, n):
            ret60[t] = (close[t] / close[t - 60] - 1)
            bench_ret60[t] = (bench[t] / bench[t - 60] - 1)
        for t in range(20, n):
            ret20[t] = (close[t] / close[t - 20] - 1)
        for t in range(5, n):
            ret5[t] = (close[t] / close[t - 5] - 1)
        rs60 = ret60 - bench_ret60
        results[sym] = {
            "ret20": ret20, "ret5": ret5, "rs60": rs60,
            "close": close, "bench_ret20": np.full(n, np.nan),
        }
        # market regime from benchmark
        for t in range(20, n):
            results[sym]["bench_ret20"][t] = (bench[t] / bench[t - 20] - 1)
    return results


def candidate_analysis(rs_data, rs_threshold, pb_min):
    all_cand = []
    for sym in SYMBOLS:
        d = rs_data[sym]
        close = d["close"]
        n = len(close)
        for t in range(60, n - 21):
            if pd.isna(d["rs60"][t]):
                continue
            pullback = d["ret20"][t] > 0 and d["ret5"][t] < 0 and d["ret5"][t] > pb_min
            if not pullback:
                continue
            rs_ok = d["rs60"][t] > rs_threshold
            ep = d["close"][t]
            fut_10d = (close[min(t + 10, n - 1)] - ep) / ep * 100
            fut_20d = (close[min(t + 20, n - 1)] - ep) / ep * 100
            ph = np.max(close[t: min(t + 21, n)])
            pl = np.min(close[t: min(t + 21, n)])
            mfe = (ph - ep) / ep * 100
            mae = (pl - ep) / ep * 100
            regime = "BULL" if d["bench_ret20"][t] > 0.05 else ("BEAR" if d["bench_ret20"][t] < -0.05 else "NEUTRAL")
            all_cand.append({
                "sym": sym, "rs60": d["rs60"][t], "ret5": d["ret5"][t],
                "fut_10d": fut_10d, "fut_20d": fut_20d,
                "mfe": mfe, "mae": mae, "regime": regime,
                "year": pd.Timestamp(data[sym]["timestamp"].iloc[t]).year,
            })
    return all_cand


def metrics_from_fut(candidates, key="fut_10d", price=70000):
    gross = [c[key] / 100 * price * 10 for c in candidates]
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
    rs = compute_rs(data)

    # ─── S-002.0: RS 존재 여부 ───
    print(f"\n{'='*70}")
    print(f"  S-002.0: RS Existence (Pullback fix: 20d>0, 5d<0, -10% floor)")
    print(f"{'='*70}")
    all_pb = candidate_analysis(rs, -99, -0.10)  # all pullbacks
    rs_pos = candidate_analysis(rs, 0, -0.10)
    rs_neg = [c for c in all_pb if c["rs60"] <= 0]
    for label, group in [("RS60>0", rs_pos), ("RS60<=0", rs_neg), ("All Pullback", all_pb)]:
        exp, pnl, ex1, nt = metrics_from_fut(group)
        avg_r = np.mean([c["fut_10d"] for c in group]) if group else 0
        print(f"  {label:<15} N={nt:>4} Ret10d={avg_r:>+6.2f}% Exp={exp:>+10.0f} P&L={pnl:>+12,.0f} ExTop1={ex1:>+10,.0f}")

    # ─── S-002.1: RS Threshold Grid ───
    print(f"\n{'='*70}")
    print(f"  S-002.1: RS Threshold Grid")
    print(f"{'='*70}")
    for th in [-0.10, 0, 0.05, 0.10]:
        group = candidate_analysis(rs, th, -0.10)
        exp, pnl, ex1, nt = metrics_from_fut(group)
        ok = "OK" if exp > 0 else "FAIL"
        print(f"  RS>{th:+.0%}: N={nt:>4} Exp={exp:>+10.0f} P&L={pnl:>+12,.0f} ExTop1={ex1:>+10,.0f} {ok}")

    # ─── S-002.2: Pullback Depth Grid ───
    print(f"\n{'='*70}")
    print(f"  S-002.2: Pullback Depth (RS60>0)")
    print(f"{'='*70}")
    for pb_min in [-0.02, -0.05, -0.10, -0.15]:
        group = candidate_analysis(rs, 0, pb_min)
        exp, pnl, ex1, nt = metrics_from_fut(group)
        print(f"  5d>{pb_min:.0%}: N={nt:>4} Exp={exp:>+10.0f} P&L={pnl:>+12,.0f} ExTop1={ex1:>+10,.0f}")

    # ─── S-002.3: Market Regime ───
    print(f"\n{'='*70}")
    print(f"  S-002.3: Market Regime (RS60>0, 5d>-10%)")
    print(f"{'='*70}")
    base = candidate_analysis(rs, 0, -0.10)
    for regime in ["BULL", "NEUTRAL", "BEAR"]:
        group = [c for c in base if c["regime"] == regime]
        exp, pnl, ex1, nt = metrics_from_fut(group)
        avg_r = np.mean([c["fut_10d"] for c in group]) if group else 0
        print(f"  {regime:<10} N={nt:>4} Ret10d={avg_r:>+6.2f}% Exp={exp:>+10.0f} P&L={pnl:>+12,.0f}")

    # ─── S-002.4: Cross-Symbol ───
    print(f"\n{'='*70}")
    print(f"  S-002.4: Cross-Symbol (RS60>0, 5d>-10%)")
    print(f"{'='*70}")
    all_sym = []
    for sym in SYMBOLS:
        group = [c for c in base if c["sym"] == sym]
        exp, pnl, ex1, nt = metrics_from_fut(group)
        all_sym.extend(group)
        ok = "OK" if exp > 0 else "FAIL"
        print(f"  {sym:<8} N={nt:>4} Exp={exp:>+10.0f} P&L={pnl:>+12,.0f} {ok}")
    def _sym_ok(sym, cands):
        g = [c for c in cands if c["sym"] == sym]
        e, _, _, _ = metrics_from_fut(g)
        return e

    pos_syms = sum(1 for sym in SYMBOLS if _sym_ok(sym, base) > 0)
    exp_all, pnl_all, ex1_all, nt_all = metrics_from_fut(all_sym)
    print(f"  {'ALL':<8} N={nt_all:>4} Exp={exp_all:>+10.0f} ExTop1={ex1_all:>+10,.0f} Pos={pos_syms}/{len(SYMBOLS)}")

    # ─── S-002.5: Walk-Forward ───
    print(f"\n{'='*70}")
    print(f"  S-002.5: Walk-Forward (RS60>0, 5d>-10%)")
    print(f"{'='*70}")
    for label, start, end in [("2020-22", 2020, 2022), ("2023-24", 2023, 2024)]:
        group = [c for c in base if start <= c["year"] <= end]
        exp, pnl, ex1, nt = metrics_from_fut(group)
        ok = "PASS" if exp > 0 and ex1 > 0 else "FAIL"
        print(f"  {label}: N={nt:>4} Exp={exp:>+10.0f} P&L={pnl:>+12,.0f} ExTop1={ex1:>+10,.0f} {ok}")

    # ─── Verdict ───
    by_year = defaultdict(list)
    for c in base:
        by_year[c["year"]].append(c["fut_10d"] / 100 * 70000 * 10)
    yrs_ok = sum(1 for v in by_year.values() if sum(v) > 0)
    exp, pnl, ex1, nt = metrics_from_fut(base)
    print(f"\n{'='*70}")
    print(f"  S-002 VERDICT (RS60>0, 5d>-10%)")
    print(f"{'='*70}")
    checks = [
        ("GrossExp > 0", exp > 0),
        ("ExTop1 > 0", ex1 > 0),
        (f"Trades >= 30 ({nt})", nt >= 30),
        (f"Years >= 3/5 ({yrs_ok})", yrs_ok >= 3),
        (f"Symbols >= 3/5 ({pos_syms})", pos_syms >= 3),
    ]
    for label, ok in checks:
        print(f"  [{('PASS' if ok else 'FAIL')}] {label}")
    all_ok = all(v for _, v in checks)
    print(f"\n  S-002: {'STRATEGY VALIDATED' if all_ok else 'HYPOTHESIS FAILED'}")
