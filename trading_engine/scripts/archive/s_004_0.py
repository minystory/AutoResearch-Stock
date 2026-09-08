"""S-004.0: Exit Oracle — S-003 trade timeline analysis."""

import pandas as pd
import numpy as np

SYMBOLS = ["005930", "000660", "005380", "000270", "035420"]


def load_all():
    return {sym: pd.read_csv(f"data/processed/{sym}.csv", parse_dates=["timestamp"]) for sym in SYMBOLS}


def oracle():
    data = load_all()
    closes_arr = np.column_stack([np.array(d["close"]) for d in data.values()])
    bench = np.mean(closes_arr, axis=1)
    trades = []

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
            rets = {}
            for d in [1, 3, 5, 7, 10, 15, 20]:
                if t + d < n:
                    rets[f"d{d}"] = (c[t + d] - ep) / ep * 100
                else:
                    rets[f"d{d}"] = np.nan
            ph = np.max(c[t: min(t + 21, n)])
            pl = np.min(c[t: min(t + 21, n)])
            mfe = (ph - ep) / ep * 100
            mae = (pl - ep) / ep * 100
            # Did it ever recover to >0?
            recovered = any(c[t + d] > ep for d in range(1, min(21, n - t)))
            era = "2020-22" if pd.Timestamp(data[sym]["timestamp"].iloc[t]).year <= 2022 else "2023-24"
            final_ret = (c[min(t + 10, n - 1)] - ep) / ep * 100
            trades.append({"sym": sym, "era": era, "final": final_ret, "mfe": mfe, "mae": mae,
                          "recovered": recovered, **rets})
    return trades


if __name__ == "__main__":
    trades = oracle()
    for era in ["2020-22", "2023-24"]:
        g = [t for t in trades if t["era"] == era]
        losers = [t for t in g if t["final"] <= 0]
        winners = [t for t in g if t["final"] > 0]
        n = len(g)
        nL = len(losers)
        print(f"\n{'='*70}")
        print(f"  S-004.0 Exit Oracle — {era} ({n} trades, {nL} losers)")
        print(f"{'='*70}")

        # Daily mean returns
        for d in [1, 3, 5, 7, 10, 15, 20]:
            vals = [t[f"d{d}"] for t in g if not np.isnan(t[f"d{d}"])]
            if vals:
                up = sum(1 for v in vals if v > 0)
                print(f"  Day {d:>2}: N={len(vals):>3} Up={up/len(vals)*100:>5.1f}% Mean={np.mean(vals):>+6.2f}%")

        # Losers: when did they fail?
        print(f"\n  [Loser Analysis]")
        recovered_losers = [t for t in losers if t["recovered"]]
        never_recovered = [t for t in losers if not t["recovered"]]
        print(f"  Recovered but ended negative: {len(recovered_losers)}/{nL} ({len(recovered_losers)/max(1,nL)*100:.0f}%)")
        print(f"  Never recovered (>0):        {len(never_recovered)}/{nL} ({len(never_recovered)/max(1,nL)*100:.0f}%)")

        # When did losers first go negative?
        fail_by_day = {}
        for t in losers:
            for d in [1, 3, 5, 7, 10]:
                if np.isnan(t.get(f"d{d}")):
                    continue
                if t[f"d{d}"] <= 0:
                    fail_by_day[d] = fail_by_day.get(d, 0) + 1
                    break
        print(f"  First negative by day: {fail_by_day}")

        # Winners vs Losers MFE/MAE
        w_mfe = np.mean([t["mfe"] for t in winners]) if winners else 0
        w_mae = np.mean([t["mae"] for t in winners]) if winners else 0
        l_mfe = np.mean([t["mfe"] for t in losers]) if losers else 0
        l_mae = np.mean([t["mae"] for t in losers]) if losers else 0
        print(f"\n  [Winners] MFE={w_mfe:+.2f}% MAE={w_mae:+.2f}%")
        print(f"  [Losers]  MFE={l_mfe:+.2f}% MAE={l_mae:+.2f}%")
