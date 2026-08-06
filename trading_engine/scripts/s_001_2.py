"""S-001.2: Trend Filter Relaxation — T1(MA50제거) / T2(MA100) / T3(MA50slope)."""

from collections import defaultdict
import pandas as pd
import numpy as np

CSV = "data/processed/005930.csv"
SL = -0.08
DD_MIN, DD_MAX = -0.10, -0.03


def sma(arr, p):
    out = np.full(len(arr), np.nan)
    if len(arr) >= p:
        out[p - 1:] = pd.Series(arr).rolling(p).mean().values[p - 1:]
    return out


def rolling_max(arr, p):
    out = np.full(len(arr), np.nan)
    if len(arr) >= p:
        out[p - 1:] = pd.Series(arr).rolling(p).max().values[p - 1:]
    return out


def simulate(df, trend_mode="base"):
    close = df["close"].values
    high = df["high"].values
    n = len(df)
    ma50 = sma(close, 50)
    ma100 = sma(close, 100)
    ma200 = sma(close, 200)
    hh20 = rolling_max(high, 20)
    trades = []
    in_trade = False
    entry_idx = 0

    for i in range(200, n - 1):
        if pd.isna(ma200[i]) or pd.isna(hh20[i]):
            continue

        # Trend filter per mode
        if trend_mode == "base":
            trend = close[i] > ma200[i] and ma50[i] > ma200[i]
        elif trend_mode == "t1_no_ma50":
            trend = close[i] > ma200[i]
        elif trend_mode == "t2_ma100":
            ma100_ok = not pd.isna(ma100[i])
            trend = close[i] > ma100[i] if ma100_ok else close[i] > ma200[i]
        elif trend_mode == "t3_ma50_slope":
            ma50_ok = not pd.isna(ma50[i]) and i >= 5 and not pd.isna(ma50[i - 5])
            slope_ok = ma50[i] > ma50[i - 5] if ma50_ok else False
            trend = close[i] > ma200[i] and slope_ok
        else:
            trend = close[i] > ma200[i] and ma50[i] > ma200[i]

        # Exit on trend failure
        if not trend:
            if in_trade:
                ep = df["open"].iloc[entry_idx + 1] if entry_idx + 1 < n else close[entry_idx]
                gross = (close[i] - ep) * 10
                trades.append({"gross": gross, "year": df["timestamp"].iloc[entry_idx].year})
                in_trade = False
            continue

        # Entry
        if not in_trade:
            dd = (close[i] - hh20[i]) / hh20[i] if hh20[i] > 0 else 0
            if DD_MIN <= dd <= DD_MAX and close[i] > close[i - 1]:
                in_trade = True
                entry_idx = i
            continue

        # Stop loss
        ep = df["open"].iloc[entry_idx + 1] if entry_idx + 1 < n else close[entry_idx]
        if ep > 0 and (close[i] - ep) / ep <= SL:
            gross = (close[i] - ep) * 10
            trades.append({"gross": gross, "year": df["timestamp"].iloc[entry_idx].year})
            in_trade = False

    return trades


def metrics(gross_list):
    nt = len(gross_list)
    if nt == 0:
        return {"trades": 0, "wr": 0, "gross_exp": 0, "gross_pnl": 0, "ex_top1": 0}
    wins = [g for g in gross_list if g > 0]
    losses = [g for g in gross_list if g < 0]
    wr = len(wins) / nt
    avg_w = sum(wins) / len(wins) if wins else 0
    avg_l = sum(losses) / len(losses) if losses else 0
    gross_exp = wr * avg_w - (1 - wr) * abs(avg_l)
    total = sum(gross_list)
    s = sorted(gross_list, reverse=True)
    return {"trades": nt, "wr": round(wr * 100, 1), "gross_exp": round(gross_exp, 2),
            "gross_pnl": round(total, 0), "ex_top1": round(total - s[0], 0)}


if __name__ == "__main__":
    df = pd.read_csv(CSV, parse_dates=["timestamp"])
    modes = [("Base: MA50>MA200", "base"), ("T1: No MA50", "t1_no_ma50"),
             ("T2: MA100", "t2_ma100"), ("T3: MA50 Slope", "t3_ma50_slope")]

    print(f"\n{'='*80}")
    print(f"  S-001.2: Trend Filter Relaxation (Pullback {DD_MIN:.0%}~{DD_MAX:.0%})")
    print(f"{'='*80}")
    print(f"  {'Variant':<22} {'Trades':>6} {'Win%':>6} {'GrossExp':>9} {'GrossP&L':>10} {'ExTop1':>10} {'Yrs':>5} {'Pass?'}")
    print(f"  {'-'*78}")

    for label, mode in modes:
        trades = simulate(df, mode)
        m = metrics([t["gross"] for t in trades])
        by_year = defaultdict(list)
        for t in trades:
            by_year[t["year"]].append(t["gross"])
        yrs = sum(1 for v in by_year.values() if sum(v) > 0)
        ok = m["trades"] >= 5 and m["gross_exp"] > 0 and m["ex_top1"] > 0
        marker = ""
        if m["trades"] >= 15:
            marker = "PASS15+"
        elif m["trades"] > 5:
            marker = "MORE"
        print(f"  {label:<22} {m['trades']:>6} {m['wr']:>5.1f}% {m['gross_exp']:>+8.0f} {m['gross_pnl']:>+10,.0f} {m['ex_top1']:>+10,.0f} {yrs:>4}/5 {'OK' if ok else 'FAIL'} {marker}")

    print(f"\n  Edge maintained?")
    for label, mode in modes:
        if mode == "base":
            continue
        trades = simulate(df, mode)
        base_tr = simulate(df, "base")
        m = metrics([t["gross"] for t in trades])
        bm = metrics([t["gross"] for t in base_tr])
        delta_trades = m["trades"] - bm["trades"]
        delta_exp = m["gross_exp"] - bm["gross_exp"]
        print(f"  {label:<22} dTrades={delta_trades:>+3} dExp={delta_exp:>+8.0f}")
