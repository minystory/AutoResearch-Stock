"""EXP-008~011: Compression Edge Decomposition → Exit → Cross-Symbol → Walk-Forward."""

from collections import defaultdict
import pandas as pd
import numpy as np

CSV = "data/processed/005930.csv"
SYMBOLS = ["005930", "000660", "005380", "000270", "035420"]
HOLD = 10
ROLL = 60
PCT = 30


def compression_mask(df, atr_pct, pct=PCT, roll=ROLL):
    n = len(df)
    roll_arr = np.array([np.percentile(atr_pct[max(0, i - roll + 1): i + 1], pct)
                         if i >= roll else np.nan for i in range(n)])
    return np.array([not np.isnan(roll_arr[i]) and atr_pct[i] <= roll_arr[i] for i in range(n)])


def simulate(df, mask, hold_days=HOLD):
    close = df["close"].values
    n = len(df)
    results = []
    in_trade, entry_idx = False, 0
    for i in range(ROLL, n - hold_days - 1):
        if not in_trade and mask[i]:
            in_trade = True
            entry_idx = i
            continue
        if in_trade and i - entry_idx >= hold_days:
            ep = df["open"].iloc[entry_idx + 1] if entry_idx + 1 < n else close[entry_idx]
            gross = (close[i] - ep) * 10
            results.append({"gross": gross, "year": df["timestamp"].iloc[entry_idx].year,
                           "entry_i": entry_idx, "exit_i": i})
            in_trade = False
    return results


def compute_metrics(gross_list):
    nt = len(gross_list)
    if nt == 0:
        return {"trades": 0, "wr": 0, "gross_exp": 0, "gross_pnl": 0, "ex_top1": 0, "ex_top3": 0}
    wins = [g for g in gross_list if g > 0]
    losses = [g for g in gross_list if g < 0]
    wr = len(wins) / nt
    avg_w = sum(wins) / len(wins) if wins else 0
    avg_l = sum(losses) / len(losses) if losses else 0
    gross_exp = wr * avg_w - (1 - wr) * abs(avg_l)
    total = sum(gross_list)
    sorted_g = sorted(gross_list, reverse=True)
    ex_top1 = total - sorted_g[0]
    ex_top3 = total - sum(sorted_g[:3])
    return {"trades": nt, "wr": round(wr * 100, 1), "gross_exp": round(gross_exp, 2),
            "gross_pnl": round(total, 0), "ex_top1": round(ex_top1, 0), "ex_top3": round(ex_top3, 0)}


if __name__ == "__main__":
    df = pd.read_csv(CSV, parse_dates=["timestamp"])
    from trading_engine.features.engine import FeatureEngine
    fe = FeatureEngine()
    f = fe.compute(df)
    atr_pct = f["atr_pct"].values
    mask = compression_mask(df, atr_pct)
    close = df["close"].values
    high = df["high"].values
    n = len(df)

    # ===================================================================
    # EXP-008: Edge Decomposition (UP/DOWN/FLAT + Top1/3/10%)
    # ===================================================================
    print(f"\n{'='*70}")
    print(f"  EXP-008: Edge Decomposition")
    print(f"{'='*70}")
    results = simulate(df, mask)

    up_mask = np.full(n, False, dtype=bool)
    dn_mask = np.full(n, False, dtype=bool)
    flat_mask = np.full(n, False, dtype=bool)

    for r in results:
        entry_i, exit_i = r["entry_i"], r["exit_i"]
        period_high = np.max(high[entry_i:exit_i + 1])
        period_low = np.min(df["low"].values[entry_i:exit_i + 1])
        ep = df["open"].iloc[entry_i + 1] if entry_i + 1 < n else close[entry_i]
        mfe = (period_high - ep) / ep * 100
        mae = (period_low - ep) / ep * 100
        if mfe >= 5:
            up_mask[entry_i] = True
        elif mae <= -5:
            dn_mask[entry_i] = True
        else:
            flat_mask[entry_i] = True

    up_results = [r for r in results if up_mask[r["entry_i"]]]
    dn_results = [r for r in results if dn_mask[r["entry_i"]]]
    flat_results = [r for r in results if flat_mask[r["entry_i"]]]

    for label, res in [("UP (MFE>=5%)", up_results), ("DOWN (MAE<=-5%)", dn_results),
                        ("FLAT", flat_results), ("ALL", results)]:
        m = compute_metrics([r["gross"] for r in res])
        print(f"  {label:<20} N={m['trades']:>3} WR={m['wr']:>5.1f}% GrossExp={m['gross_exp']:>+8.0f} "
              f"P&L={m['gross_pnl']:>+10,.0f} ExTop1={m['ex_top1']:>+10,.0f} ExTop3={m['ex_top3']:>+10,.0f}")

    all_gross = sorted([r["gross"] for r in results], reverse=True)
    total = sum(all_gross)
    ex_10pct = total - sum(all_gross[: max(1, len(all_gross) // 10)])
    print(f"  Top 10% excluded P&L: {ex_10pct:>+10,.0f}")

    # ===================================================================
    # EXP-009: Exit Independence
    # ===================================================================
    print(f"\n{'='*70}")
    print(f"  EXP-009: Exit Independence")
    print(f"{'='*70}")
    for h in [5, 10, 20]:
        res = simulate(df, mask, hold_days=h)
        m = compute_metrics([r["gross"] for r in res])
        print(f"  Hold {h:>2}d: N={m['trades']:>3} WR={m['wr']:>5.1f}% GrossExp={m['gross_exp']:>+8.0f} "
              f"P&L={m['gross_pnl']:>+10,.0f} ExTop1={m['ex_top1']:>+10,.0f} ExTop3={m['ex_top3']:>+10,.0f}")

    # ===================================================================
    # EXP-010: Cross-Symbol
    # ===================================================================
    print(f"\n{'='*70}")
    print(f"  EXP-010: Cross-Symbol Validation")
    print(f"{'='*70}")
    all_symbol_gross = []
    for sym in SYMBOLS:
        sdf = pd.read_csv(f"data/processed/{sym}.csv", parse_dates=["timestamp"])
        sf = fe.compute(sdf)
        sa = sf["atr_pct"].values
        sm = compression_mask(sdf, sa)
        sr = simulate(sdf, sm)
        sg = [r["gross"] for r in sr]
        all_symbol_gross.extend(sg)
        m = compute_metrics(sg)
        ok = "OK" if m["gross_exp"] > 0 else "FAIL"
        print(f"  {sym:<8} N={m['trades']:>3} WR={m['wr']:>5.1f}% Exp={m['gross_exp']:>+8.0f} "
              f"P&L={m['gross_pnl']:>+10,.0f} ExTop1={m['ex_top1']:>+10,.0f} {ok}")
    m_all = compute_metrics(all_symbol_gross)
    print(f"  {'ALL':<8} N={m_all['trades']:>3} WR={m_all['wr']:>5.1f}% Exp={m_all['gross_exp']:>+8.0f} "
          f"P&L={m_all['gross_pnl']:>+10,.0f} ExTop1={m_all['ex_top1']:>+10,.0f}")

    # ===================================================================
    # EXP-011: Walk-Forward
    # ===================================================================
    print(f"\n{'='*70}")
    print(f"  EXP-011: Walk-Forward (Train 2020-22 / Test 2023-24)")
    print(f"{'='*70}")
    for period_label, start, end in [("Train 2020-22", "2020-01-01", "2022-12-31"),
                                      ("Test  2023-24", "2023-01-01", "2024-12-31")]:
        tdf = df[(df["timestamp"] >= start) & (df["timestamp"] <= end)].reset_index(drop=True)
        tf = fe.compute(tdf)
        ta = tf["atr_pct"].values
        tm = compression_mask(tdf, ta)
        tr = simulate(tdf, tm)
        m = compute_metrics([r["gross"] for r in tr])
        ok = "PASS" if m["gross_exp"] > 0 and m["ex_top1"] > 0 else "FAIL"
        print(f"  {period_label}: N={m['trades']:>3} WR={m['wr']:>5.1f}% Exp={m['gross_exp']:>+8.0f} "
              f"P&L={m['gross_pnl']:>+10,.0f} ExTop1={m['ex_top1']:>+10,.0f} {ok}")

    # ===================================================================
    # VERDICT
    # ===================================================================
    print(f"\n{'='*70}")
    print(f"  FINAL VERDICT")
    print(f"{'='*70}")
    exp008_ok = compute_metrics([r["gross"] for r in results])["ex_top3"] > 0
    exp009_ok = all(compute_metrics([r["gross"] for r in simulate(df, mask, h)])["gross_exp"] > 0
                    for h in [5, 10, 20])
    def _ck(sym, fe):
        sdf = pd.read_csv(f"data/processed/{sym}.csv", parse_dates=["timestamp"])
        sf = fe.compute(sdf)
        sm = compression_mask(sdf, sf["atr_pct"].values)
        sr = simulate(sdf, sm)
        return compute_metrics([r["gross"] for r in sr])["gross_exp"]

    exp010_pos = sum(1 for sym in SYMBOLS if _ck(sym, fe) > 0)
    print(f"  EXP-008 (ExTop3>0):    {'PASS' if exp008_ok else 'FAIL'}")
    print(f"  EXP-009 (All Exit>0):  {'PASS' if exp009_ok else 'FAIL'}")
    print(f"  EXP-010 (Pos symbols): {exp010_pos}/{len(SYMBOLS)}")
    print(f"  EXP-011 (WFO):         see above")

    def _ck(sym, fe):
        sdf = pd.read_csv(f"data/processed/{sym}.csv", parse_dates=["timestamp"])
        sf = fe.compute(sdf)
        sm = compression_mask(sdf, sf["atr_pct"].values)
        sr = simulate(sdf, sm)
        return compute_metrics([r["gross"] for r in sr])["gross_exp"]
