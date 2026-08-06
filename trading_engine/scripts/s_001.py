"""S-001: Pullback Trend Following — Base + Control + 진단 + Cross-Symbol."""

from collections import defaultdict
import pandas as pd
import numpy as np

CSV = "data/processed/005930.csv"
SYMBOLS = ["005930", "000660", "005380", "000270", "035420"]
SL = -0.08
TREND_FAIL_MA = 50


def sma(arr, period):
    out = np.full(len(arr), np.nan)
    if len(arr) >= period:
        out[period - 1:] = pd.Series(arr).rolling(period).mean().values[period - 1:]
    return out


def rolling_max(arr, period):
    out = np.full(len(arr), np.nan)
    if len(arr) >= period:
        out[period - 1:] = pd.Series(arr).rolling(period).max().values[period - 1:]
    return out


def simulate_s001(df, seed=42):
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

    for i in range(200, n):
        if pd.isna(ma50[i]) or pd.isna(ma200[i]) or pd.isna(hh20[i]):
            continue

        # Trend: Close > MA200 AND MA50 > MA200
        trend = close[i] > ma200[i] and ma50[i] > ma200[i]
        if not trend:
            if in_trade:
                # Trend failure exit
                ep = df["open"].iloc[entry_idx + 1] if entry_idx + 1 < n else close[entry_idx]
                gross = (close[i] - ep) * 10
                trades.append({"gross": gross, "year": df["timestamp"].iloc[entry_idx].year,
                              "entry_i": entry_idx, "exit_i": i, "exit_reason": "trend_fail",
                              "pullback_pct": (close[entry_idx] - hh20[entry_idx]) / hh20[entry_idx] * 100})
                in_trade = False
            continue

        if not in_trade:
            # Pullback: 20d high 대비 -3% ~ -10%
            if not pd.isna(hh20[i]) and hh20[i] > 0:
                dd = (close[i] - hh20[i]) / hh20[i]
                pullback = -0.10 <= dd <= -0.03
            else:
                pullback = False
            # Entry trigger: Close > prev Close
            trigger = close[i] > close[i - 1]
            if pullback and trigger:
                in_trade = True
                entry_idx = i
                entry_price = df["open"].iloc[i + 1] if i + 1 < n else close[i]
            continue

        # In trade: check exit conditions
        if in_trade:
            ep = entry_price
            # Stop Loss
            if ep > 0 and (close[i] - ep) / ep <= SL:
                gross = (close[i] - ep) * 10
                trades.append({"gross": gross, "year": df["timestamp"].iloc[entry_idx].year,
                              "entry_i": entry_idx, "exit_i": i, "exit_reason": "stop_loss",
                              "pullback_pct": (close[entry_idx] - hh20[entry_idx]) / hh20[entry_idx] * 100})
                in_trade = False

    return trades


def simulate_control(df, seed=42):
    """Control: same trend condition, random entry timing."""
    close = df["close"].values
    n = len(df)
    ma50 = sma(close, 50)
    ma200 = sma(close, 200)
    trades = []
    in_trade = False
    entry_idx = 0
    hold_days = 20  # average holding period
    rng = np.random.default_rng(seed)
    entry_count = 0

    for i in range(200, n):
        if pd.isna(ma50[i]) or pd.isna(ma200[i]):
            continue
        trend = close[i] > ma200[i] and ma50[i] > ma200[i]

        if not in_trade and trend:
            # Random entry: ~30% chance per trend bar
            if rng.random() < 0.08 and entry_count < 80:
                in_trade = True
                entry_idx = i
                entry_count += 1
            continue

        if in_trade and i - entry_idx >= hold_days:
            ep = df["open"].iloc[entry_idx + 1] if entry_idx + 1 < n else close[entry_idx]
            gross = (close[i] - ep) * 10
            trades.append({"gross": gross, "year": df["timestamp"].iloc[entry_idx].year})
            in_trade = False

    return trades


def compute_metrics(gross_list):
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
    sorted_g = sorted(gross_list, reverse=True)
    ex_top1 = total - sorted_g[0]
    by_year = defaultdict(list)
    return {"trades": nt, "wr": round(wr * 100, 1), "gross_exp": round(gross_exp, 2),
            "gross_pnl": round(total, 0), "ex_top1": round(ex_top1, 0)}


if __name__ == "__main__":
    df = pd.read_csv(CSV, parse_dates=["timestamp"])
    print(f"\n{'='*70}")
    print(f"  S-001: Pullback Trend Following")
    print(f"{'='*70}")

    # ─── S-001 BASE ───
    trades = simulate_s001(df)
    gross = [t["gross"] for t in trades]
    m = compute_metrics(gross)
    by_year = defaultdict(list)
    for t in trades:
        by_year[t["entry_i"] // 252 + 2020].append(t["gross"])
    years_ok = sum(1 for v in by_year.values() if sum(v) > 0)

    exit_reasons = defaultdict(list)
    for t in trades:
        exit_reasons[t.get("exit_reason", "unknown")].append(t["gross"])

    print(f"\n  [S-001 Base]")
    print(f"  Trades: {m['trades']} | Win: {m['wr']}% | GrossExp: {m['gross_exp']:+.0f} | P&L: {m['gross_pnl']:+,.0f} | ExTop1: {m['ex_top1']:+,.0f}")
    for reason, g in exit_reasons.items():
        print(f"    {reason}: N={len(g)} Avg={np.mean(g):+,.0f}")
    print(f"  Years ok: {years_ok}/5")

    # ─── Walk-Forward ───
    for label, start, end in [("Train 20-22", "2020", "2022"), ("Test 23-24", "2023", "2024")]:
        tdf = df[(df["timestamp"] >= start) & (df["timestamp"] <= end)].reset_index(drop=True)
        tr = simulate_s001(tdf)
        tg = [t["gross"] for t in tr]
        tm = compute_metrics(tg)
        print(f"  WFO {label}: N={tm['trades']} Exp={tm['gross_exp']:+.0f} P&L={tm['gross_pnl']:+,.0f}")

    # ─── S-001 CONTROL ───
    ctrl = simulate_control(df)
    cg = [t["gross"] for t in ctrl]
    cm = compute_metrics(cg)
    print(f"\n  [S-001 Control (Random)]")
    print(f"  Trades: {cm['trades']} | GrossExp: {cm['gross_exp']:+.0f} | P&L: {cm['gross_pnl']:+,.0f}")
    print(f"  S-001 > Control: {'YES' if m['gross_exp'] > cm['gross_exp'] else 'NO'}")

    # ─── PULLBACK DEPTH 진단 ───
    print(f"\n  [Pullback Depth Analysis]")
    bins = [(-10, -7, "-10~-7%"), (-7, -5, "-7~-5%"), (-5, -3, "-5~-3%")]
    for lo, hi, label in bins:
        group = [t for t in trades if lo <= t.get("pullback_pct", 0) <= hi]
        if group:
            g = [t["gross"] for t in group]
            gm = compute_metrics(g)
            print(f"  {label:<12} N={gm['trades']:>3} WR={gm['wr']:>5.1f}% Exp={gm['gross_exp']:>+8.0f} P&L={gm['gross_pnl']:>+10,.0f}")

    # ─── CROSS-SYMBOL ───
    print(f"\n  [Cross-Symbol]")
    all_trades = []
    for sym in SYMBOLS:
        sdf = pd.read_csv(f"data/processed/{sym}.csv", parse_dates=["timestamp"])
        st = simulate_s001(sdf)
        sg = [t["gross"] for t in st]
        all_trades.extend(sg)
        sm = compute_metrics(sg)
        ok = "OK" if sm["gross_exp"] > 0 else "FAIL"
        print(f"  {sym:<8} N={sm['trades']:>3} Exp={sm['gross_exp']:>+8.0f} P&L={sm['gross_pnl']:>+10,.0f} {ok}")
    am = compute_metrics(all_trades)
    print(f"  {'ALL':<8} N={am['trades']:>3} Exp={am['gross_exp']:>+8.0f} P&L={am['gross_pnl']:>+10,.0f} ExTop1={am['ex_top1']:>+10,.0f}")

    # ─── VERDICT ───
    print(f"\n{'='*70}")
    print(f"  VERDICT")
    checks = {
        "Trades >= 50": m["trades"] >= 50,
        "GrossExp > 0": m["gross_exp"] > 0,
        "ExTop1 > 0": m["ex_top1"] > 0,
        "Years >= 3/5": years_ok >= 3,
        "S-001 > Control": m["gross_exp"] > cm["gross_exp"],
    }
    for label, ok in checks.items():
        print(f"  [{('PASS' if ok else 'FAIL')}] {label}")
    all_pass = all(checks.values())
    print(f"\n  FINAL: {'PULLBACK EDGE CONFIRMED' if all_pass else 'HYPOTHESIS FAILED'}")
