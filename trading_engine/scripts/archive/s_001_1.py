"""S-001.1: Pullback Depth Expansion + MFE/MAE."""

from collections import defaultdict
import pandas as pd
import numpy as np

CSV = "data/processed/005930.csv"
SL = -0.08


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


def simulate(df, dd_min, dd_max):
    close = df["close"].values
    high = df["high"].values
    low = df["low"].values
    n = len(df)
    ma50 = sma(close, 50)
    ma200 = sma(close, 200)
    hh20 = rolling_max(high, 20)
    trades = []
    in_trade = False
    entry_price = 0.0
    entry_idx = 0

    for i in range(200, n - 1):
        if pd.isna(ma50[i]) or pd.isna(ma200[i]) or pd.isna(hh20[i]):
            continue
        trend = close[i] > ma200[i] and ma50[i] > ma200[i]

        if not trend:
            if in_trade:
                ep = df["open"].iloc[entry_idx + 1] if entry_idx + 1 < n else close[entry_idx]
                gross = (close[i] - ep) * 10
                mfe, mae = _excursions(df, entry_idx, i, ep)
                trades.append({"gross": gross, "year": df["timestamp"].iloc[entry_idx].year,
                              "exit": "trend_fail", "entry_i": entry_idx, "exit_i": i,
                              "mfe": mfe, "mae": mae, "pullback": (dd_min, dd_max)})
                in_trade = False
            continue

        if not in_trade:
            dd = (close[i] - hh20[i]) / hh20[i] if hh20[i] > 0 else 0
            if dd_min <= dd <= dd_max and close[i] > close[i - 1]:
                in_trade = True
                entry_idx = i
            continue

        if in_trade:
            ep = df["open"].iloc[entry_idx + 1] if entry_idx + 1 < n else close[entry_idx]
            if ep > 0 and (close[i] - ep) / ep <= SL:
                gross = (close[i] - ep) * 10
                mfe, mae = _excursions(df, entry_idx, i, ep)
                trades.append({"gross": gross, "year": df["timestamp"].iloc[entry_idx].year,
                              "exit": "stop_loss", "entry_i": entry_idx, "exit_i": i,
                              "mfe": mfe, "mae": mae, "pullback": (dd_min, dd_max)})
                in_trade = False

    return trades


def _excursions(df, entry_i, exit_i, entry_price):
    period_high = df["high"].values[entry_i:exit_i + 1]
    period_low = df["low"].values[entry_i:exit_i + 1]
    mfe = (np.max(period_high) - entry_price) / entry_price * 100
    mae = (np.min(period_low) - entry_price) / entry_price * 100
    return round(mfe, 2), round(mae, 2)


def metrics(gross_list):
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
    s = sorted(gross_list, reverse=True)
    return {"trades": nt, "wr": round(wr * 100, 1), "gross_exp": round(gross_exp, 2),
            "gross_pnl": round(total, 0), "ex_top1": round(total - s[0], 0),
            "ex_top3": round(total - sum(s[:3]), 0)}


if __name__ == "__main__":
    df = pd.read_csv(CSV, parse_dates=["timestamp"])
    depths = [(-0.10, -0.03), (-0.15, -0.03), (-0.15, -0.05), (-0.20, -0.05)]

    print(f"\n{'='*80}")
    print(f"  S-001.1: Pullback Depth Expansion (MA200+MA50 trend, Close>PrevClose entry)")
    print(f"{'='*80}")
    print(f"  {'Depth':<12} {'Trades':>6} {'Win%':>6} {'GrossExp':>9} {'GrossP&L':>10} {'ExTop1':>10} {'ExTop3':>10} {'AvgMFE':>7} {'AvgMAE':>7} {'Yrs':>5}")
    print(f"  {'-'*78}")

    for dd_min, dd_max in depths:
        trades = simulate(df, dd_min, dd_max)
        m = metrics([t["gross"] for t in trades])
        avg_mfe = np.mean([t["mfe"] for t in trades]) if trades else 0
        avg_mae = np.mean([t["mae"] for t in trades]) if trades else 0
        by_year = defaultdict(list)
        for t in trades:
            by_year[t["year"]].append(t["gross"])
        yrs = sum(1 for v in by_year.values() if sum(v) > 0)
        label = f"{dd_min:.0%}~{dd_max:.0%}"
        ok = "PASS" if m["trades"] >= 10 and m["gross_exp"] > 0 and m["ex_top1"] > 0 else "CHECK"
        print(f"  {label:<12} {m['trades']:>6} {m['wr']:>5.1f}% {m['gross_exp']:>+8.0f} {m['gross_pnl']:>+10,.0f} {m['ex_top1']:>+10,.0f} {m['ex_top3']:>+10,.0f} {avg_mfe:>+6.2f}% {avg_mae:>+6.2f}% {yrs:>4}/5 {ok}")

    # ─── MFE/MAE 상세 for best depth ───
    print(f"\n  [MFE/MAE Detail for -5%~-20%]")
    trades = simulate(df, -0.20, -0.05)
    for t in trades[:8]:
        print(f"    Trade: Gross={t['gross']:>+8,.0f} MFE={t['mfe']:>+6.2f}% MAE={t['mae']:>+6.2f}% Exit={t['exit']}")

    # ─── Exit reason breakdown for best depth ───
    exits = defaultdict(list)
    for t in trades:
        exits[t["exit"]].append(t["gross"])
    print(f"\n  [Exit breakdown]")
    for reason, g in exits.items():
        print(f"    {reason}: N={len(g)} Avg={np.mean(g):>+8,.0f}")

    # ─── Verdict ───
    best = max([(simulate(df, *d), d) for d in depths], key=lambda x: metrics([t["gross"] for t in x[0]])["gross_exp"])
    best_trades, best_d = best
    bm = metrics([t["gross"] for t in best_trades])
    print(f"\n  Best: {best_d[0]:.0%}~{best_d[1]:.0%} Trades={bm['trades']} GrossExp={bm['gross_exp']:+.0f}")
    print(f"  Edge maintained? {'YES - S-001.1 PASS' if bm['gross_exp'] > 0 and bm['trades'] >= 10 else 'NO - need further expansion'}")
