"""S-001.3~S-001.5: Edge Decomposition + Candidate Universe + Pullback Normalization."""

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


def metrics(gross_list):
    nt = len(gross_list)
    if nt == 0:
        return 0, 0, 0
    wins = [g for g in gross_list if g > 0]
    losses = [g for g in gross_list if g < 0]
    wr = len(wins) / nt
    avg_w = sum(wins) / len(wins) if wins else 0
    avg_l = sum(losses) / len(losses) if losses else 0
    gross_exp = wr * avg_w - (1 - wr) * abs(avg_l)
    total = sum(gross_list)
    ex1 = total - max(gross_list) if gross_list else 0
    return round(gross_exp, 2), round(total, 0), round(ex1, 0)


def simulate_all_candidates(df):
    """S-001.4: 모든 후보 기록 (진입/미진입, future returns)."""
    close = df["close"].values
    high = df["high"].values
    n = len(df)
    ma50 = sma(close, 50)
    ma200 = sma(close, 200)
    hh20 = rolling_max(high, 20)
    candidates = []
    in_trade = False
    entry_idx = 0

    for i in range(200, n - 1):
        if pd.isna(ma200[i]) or pd.isna(hh20[i]):
            continue
        trend = close[i] > ma200[i] and ma50[i] > ma200[i]
        dd = (close[i] - hh20[i]) / hh20[i] if hh20[i] > 0 else 0
        pullback = -0.10 <= dd <= -0.03
        trigger = close[i] > close[i - 1]
        is_candidate = trend and pullback and trigger

        if is_candidate:
            ep = df["open"].iloc[i + 1] if i + 1 < n else close[i]
            fut_5d = (close[min(i + 5, n - 1)] - ep) / ep * 100 if i + 5 < n else None
            fut_10d = (close[min(i + 10, n - 1)] - ep) / ep * 100 if i + 10 < n else None
            fut_20d = (close[min(i + 20, n - 1)] - ep) / ep * 100 if i + 20 < n else None
            period_high = np.max(high[i: min(i + 21, n)])
            period_low = np.min(close[i: min(i + 21, n)])
            mfe_20d = (period_high - ep) / ep * 100
            mae_20d = (period_low - ep) / ep * 100
            candidates.append({
                "i": i, "date": df["timestamp"].iloc[i],
                "trend": trend, "pullback_pct": round(dd * 100, 2),
                "close": close[i], "ma50": ma50[i], "ma200": ma200[i],
                "trigger": trigger, "entered": not in_trade,
                "fut_5d": fut_5d, "fut_10d": fut_10d, "fut_20d": fut_20d,
                "mfe_20d": mfe_20d, "mae_20d": mae_20d,
                "close_ma50": (close[i] / ma50[i] - 1) * 100,
                "close_ma200": (close[i] / ma200[i] - 1) * 100,
            })

        if not trend and in_trade:
            in_trade = False
        if not in_trade and is_candidate:
            in_trade = True
            entry_idx = i
        if in_trade:
            ep = df["open"].iloc[entry_idx + 1] if entry_idx + 1 < n else close[entry_idx]
            if ep > 0 and (close[i] - ep) / ep <= SL:
                in_trade = False

    return candidates


if __name__ == "__main__":
    df = pd.read_csv(CSV, parse_dates=["timestamp"])
    close = df["close"].values
    high = df["high"].values
    n = len(df)
    ma50 = sma(close, 50)
    ma200 = sma(close, 200)
    hh20 = rolling_max(high, 20)

    # =================================================================
    # S-001.3-A: Condition Removal
    # =================================================================
    print(f"\n{'='*75}")
    print(f"  S-001.3-A: Condition Removal (Edge contribution)")
    print(f"{'='*75}")
    print(f"  {'Variant':<30} {'Trades':>6} {'GrossExp':>9} {'GrossP&L':>10} {'ExTop1':>10}")
    print(f"  {'-'*65}")

    # Base: all conditions
    def run_partial(use_ma200, use_ma50, use_pullback, use_trigger):
        trades = []
        in_trade = False
        entry_idx = 0
        for i in range(200, n - 1):
            if pd.isna(ma200[i]) or pd.isna(hh20[i]):
                continue
            trend = True
            if use_ma200:
                trend = trend and close[i] > ma200[i]
            if use_ma50:
                trend = trend and ma50[i] > ma200[i]
            dd = (close[i] - hh20[i]) / hh20[i] if hh20[i] > 0 else 0
            pb = True
            if use_pullback:
                pb = (-0.10 <= dd <= -0.03)
            trig = True
            if use_trigger:
                trig = close[i] > close[i - 1]
            is_entry = trend and pb and trig

            if not trend and in_trade:
                ep = df["open"].iloc[entry_idx + 1] if entry_idx + 1 < n else close[entry_idx]
                trades.append((close[i] - ep) * 10)
                in_trade = False
                continue

            if not in_trade and is_entry:
                in_trade = True
                entry_idx = i
                continue

            if in_trade:
                ep = df["open"].iloc[entry_idx + 1] if entry_idx + 1 < n else close[entry_idx]
                if ep > 0 and (close[i] - ep) / ep <= SL:
                    trades.append((close[i] - ep) * 10)
                    in_trade = False
        return trades

    configs = [
        ("Full (Base)", True, True, True, True),
        ("-Pullback", True, True, False, True),
        ("-Trigger", True, True, True, False),
        ("-MA50>MA200", True, False, True, True),
        ("-Pullback -Trigger", True, True, False, False),
        ("MA200 + Pullback only", True, False, True, False),
        ("Pullback + Trigger only", False, False, True, True),
        ("MA200 only (trend)", True, False, False, False),
    ]
    for label, *flags in configs:
        trades = run_partial(*flags)
        exp, pnl, ex1 = metrics(trades)
        print(f"  {label:<30} {len(trades):>6} {exp:>+8.0f} {pnl:>+10,.0f} {ex1:>+10,.0f}")

    # =================================================================
    # S-001.3-B: Pullback Standard Comparison
    # =================================================================
    print(f"\n{'='*75}")
    print(f"  S-001.3-B: Pullback Standard Comparison")
    print(f"{'='*75}")

    def run_pb_std(pb_mode):
        trades = []
        in_trade = False
        entry_idx = 0
        for i in range(200, n - 1):
            if pd.isna(ma200[i]) or pd.isna(ma50[i]):
                continue
            trend = close[i] > ma200[i] and ma50[i] > ma200[i]
            if pb_mode == "high":
                dd = (close[i] - hh20[i]) / hh20[i] if hh20[i] > 0 else 0
                pb = -0.10 <= dd <= -0.03
            elif pb_mode == "ma50":
                dd = (close[i] - ma50[i]) / ma50[i]
                pb = -0.10 <= dd <= -0.03
            else:
                dd = (close[i] - hh20[i]) / hh20[i] if hh20[i] > 0 else 0
                pb = -0.10 <= dd <= -0.03
            trigger = close[i] > close[i - 1]
            is_entry = trend and pb and trigger

            if not trend and in_trade:
                ep = df["open"].iloc[entry_idx + 1] if entry_idx + 1 < n else close[entry_idx]
                trades.append((close[i] - ep) * 10)
                in_trade = False
                continue
            if not in_trade and is_entry:
                in_trade = True
                entry_idx = i
                continue
            if in_trade:
                ep = df["open"].iloc[entry_idx + 1] if entry_idx + 1 < n else close[entry_idx]
                if ep > 0 and (close[i] - ep) / ep <= SL:
                    trades.append((close[i] - ep) * 10)
                    in_trade = False
        return trades

    for mode in ["high", "ma50"]:
        trades = run_pb_std(mode)
        exp, pnl, ex1 = metrics(trades)
        print(f"  PB={mode:<8} Trades={len(trades)} GrossExp={exp:>+8.0f} P&L={pnl:>+10,.0f} ExTop1={ex1:>+10,.0f}")

    # =================================================================
    # S-001.4: Candidate Universe
    # =================================================================
    candidates = simulate_all_candidates(df)
    entered = [c for c in candidates if c["entered"]]
    not_entered = [c for c in candidates if not c["entered"]]

    print(f"\n{'='*75}")
    print(f"  S-001.4: Candidate Universe")
    print(f"{'='*75}")
    print(f"  Total candidates: {len(candidates)}")
    print(f"  Entered: {len(entered)} | Not entered: {len(not_entered)}")
    for label, group in [("Entered", entered), ("Not Entered", not_entered)]:
        if group:
            fut5 = [c["fut_5d"] for c in group if c["fut_5d"] is not None]
            fut10 = [c["fut_10d"] for c in group if c["fut_10d"] is not None]
            fut20 = [c["fut_20d"] for c in group if c["fut_20d"] is not None]
            mfe = [c["mfe_20d"] for c in group if c["mfe_20d"] != 0]
            mae = [c["mae_20d"] for c in group if c["mae_20d"] != 0]
            print(f"  {label:<14} {len(group):>4} candidates: "
                  f"Ret5d={np.mean(fut5):>+6.2f}% Ret10d={np.mean(fut10):>+6.2f}% Ret20d={np.mean(fut20):>+6.2f}% "
                  f"MFE={np.mean(mfe):>+6.2f}% MAE={np.mean(mae):>+6.2f}%")

    # S-001.5: Pullback Normalization
    print(f"\n{'='*75}")
    print(f"  S-001.5: Pullback Normalization")
    print(f"{'='*75}")
    for label, group in [("Entered", entered), ("All Candidates", candidates)]:
        pb = [c["pullback_pct"] for c in group]
        c50 = [c["close_ma50"] for c in group]
        c200 = [c["close_ma200"] for c in group]
        print(f"  {label:<16} Pullback={np.mean(pb):>+6.2f}% MA50dist={np.mean(c50):>+6.2f}% MA200dist={np.mean(c200):>+6.2f}%")

    # Candidate details
    print(f"\n  [Entered Candidates Detail]")
    for c in entered:
        print(f"    {c['date'].date()} PB={c['pullback_pct']:>+6.2f}% MA50={c['close_ma50']:>+6.2f}% "
              f"MA200={c['close_ma200']:>+6.2f}% Fut10d={c['fut_10d']:>+6.2f}% MFE={c['mfe_20d']:>+6.2f}%")
