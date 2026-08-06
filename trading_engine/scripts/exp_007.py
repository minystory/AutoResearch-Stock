"""EXP-007: Compression Robustness Validation.

Phase 1: ATR percentile sensitivity (20/30/40/50)
Phase 2: Compression window sensitivity (20/30/60/120)
Phase 3: Post-compression price behavior (direction vs magnitude)
"""

from collections import defaultdict
import pandas as pd
import numpy as np

CSV = "data/processed/005930.csv"
HOLD_DAYS = 10
ROLL_WIN = 60


def _run(df, mask, hold_days=HOLD_DAYS) -> dict:
    close = df["close"].values
    n = len(df)
    results = []
    in_trade = False
    entry_idx = 0
    entry_price = 0.0

    for i in range(ROLL_WIN, n - hold_days - 1):
        if not in_trade and mask[i]:
            in_trade = True
            entry_idx = i
            entry_price = df["open"].iloc[i + 1] if i + 1 < n else close[i]
            continue
        if in_trade and i - entry_idx >= hold_days:
            exit_price = close[i]
            gross = (exit_price - entry_price) * 10
            results.append({"gross_pnl": gross, "entry_year": df["timestamp"].iloc[entry_idx].year})
            in_trade = False

    gross = [r["gross_pnl"] for r in results]
    nt = len(gross)
    if nt == 0:
        return {"trades": 0, "wr": 0, "gross_exp": 0, "gross_pnl": 0, "ex_top": 0, "years_ok": "0/0"}
    wins = [g for g in gross if g > 0]
    losses = [g for g in gross if g < 0]
    avg_w = sum(wins) / len(wins) if wins else 0
    avg_l = sum(losses) / len(losses) if losses else 0
    wr = len(wins) / nt
    gross_exp = wr * avg_w - (1 - wr) * abs(avg_l)
    total = sum(gross)
    ex_top = total - max(gross)
    by_year = defaultdict(list)
    for r in results:
        by_year[r["entry_year"]].append(r["gross_pnl"])
    years_ok = sum(1 for v in by_year.values() if sum(v) > 0)
    return {"trades": nt, "wr": round(wr * 100, 1), "gross_exp": round(gross_exp, 2),
            "gross_pnl": round(total, 0), "ex_top": round(ex_top, 0),
            "years_ok": f"{years_ok}/{len(by_year)}"}


def phase1(df, atr_pct):
    print(f"\n  [Phase 1] ATR Percentile Sensitivity (window={ROLL_WIN}, hold={HOLD_DAYS}d)")
    print(f"  {'Pct':<5} {'Trades':>6} {'Win%':>6} {'GrossExp':>9} {'GrossP&L':>10} {'ExTop':>10} {'Yrs':>5} {'Pass?'}")
    print(f"  {'-'*68}")
    results = []
    for pct in [20, 30, 40, 50]:
        roll = np.array([np.percentile(atr_pct[max(0, i - ROLL_WIN + 1): i + 1], pct)
                         if i >= ROLL_WIN else np.nan for i in range(len(df))])
        mask = np.array([not np.isnan(roll[i]) and atr_pct[i] <= roll[i] for i in range(len(df))])
        r = _run(df, mask)
        ok = r["gross_exp"] > 0 and r["ex_top"] > 0
        results.append({**r, "pct": pct, "ok": ok})
        print(f"  {pct:<5} {r['trades']:>6} {r['wr']:>5.1f}% {r['gross_exp']:>+8.0f} {r['gross_pnl']:>+10,.0f} {r['ex_top']:>+10,.0f} {r['years_ok']:>5} {'PASS' if ok else 'FAIL'}")
    adj_ok = sum(1 for i in range(len(results) - 1) if results[i]["ok"] and results[i + 1]["ok"])
    print(f"  Adjacent positive: {adj_ok} (need >=1)")
    return adj_ok >= 1, results


def phase2(df, atr_pct, best_pct=30):
    print(f"\n  [Phase 2] Window Sensitivity (pct={best_pct}, hold={HOLD_DAYS}d)")
    print(f"  {'Win':<5} {'Trades':>6} {'Win%':>6} {'GrossExp':>9} {'GrossP&L':>10} {'ExTop':>10} {'Yrs':>5}")
    print(f"  {'-'*68}")
    for w in [20, 30, 60, 120]:
        roll = np.array([np.percentile(atr_pct[max(0, i - w + 1): i + 1], best_pct)
                         if i >= w else np.nan for i in range(len(df))])
        mask = np.array([not np.isnan(roll[i]) and atr_pct[i] <= roll[i] for i in range(len(df))])
        r = _run(df, mask)
        ok = r["gross_exp"] > 0
        print(f"  {w:<5} {r['trades']:>6} {r['wr']:>5.1f}% {r['gross_exp']:>+8.0f} {r['gross_pnl']:>+10,.0f} {r['ex_top']:>+10,.0f} {r['years_ok']:>5} {'PASS' if ok else 'FAIL'}")


def phase3(df, atr_pct, pct=30):
    print(f"\n  [Phase 3] Post-Compression Price Behavior (pct={pct}, window={ROLL_WIN})")
    roll = np.array([np.percentile(atr_pct[max(0, i - ROLL_WIN + 1): i + 1], pct)
                     if i >= ROLL_WIN else np.nan for i in range(len(df))])
    mask = np.array([not np.isnan(roll[i]) and atr_pct[i] <= roll[i] for i in range(len(df))])
    close = df["close"].values
    n = len(df)
    entries = [i for i in range(ROLL_WIN, n) if mask[i]]
    print(f"  Compression events: {len(entries)}")
    for horizon in [1, 3, 5, 10, 20]:
        returns = []
        for i in entries:
            if i + horizon < n:
                ret = (close[i + horizon] / close[i] - 1) * 100
                returns.append(ret)
        if returns:
            up = sum(1 for r in returns if r > 0)
            print(f"  +{horizon:>2}d: N={len(returns):>4}  Up={up/len(returns)*100:>5.1f}%  Mean={np.mean(returns):>+6.2f}%  Med={np.median(returns):>+6.2f}%  Std={np.std(returns):>.2f}%")


if __name__ == "__main__":
    df = pd.read_csv(CSV, parse_dates=["timestamp"])
    close = df["close"].values
    n = len(df)
    from trading_engine.features.engine import FeatureEngine
    fe = FeatureEngine()
    f = fe.compute(df)
    atr_pct = f["atr_pct"].values

    print(f"\n{'='*70}")
    print(f"  EXP-007: Compression Robustness Validation")
    print(f"{'='*70}")

    adj_ok, _ = phase1(df, atr_pct)
    phase2(df, atr_pct)
    phase3(df, atr_pct)

    print(f"\n  [VERDICT]")
    print(f"  Phase 1 (Adjacent Pos): {'PASS' if adj_ok else 'FAIL'}")
    if adj_ok:
        print(f"  Compression hypothesis SURVIVES robustness test")
        print(f"  Next: Multi-symbol + Walk-Forward")
    else:
        print(f"  Compression hypothesis FAILED robustness")
        print(f"  Next: Abandon Compression, seek new hypothesis")
