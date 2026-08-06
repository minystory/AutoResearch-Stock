"""EXP-005: Volatility Compression Breakout.

Phase 1+2: Compression (ATR% <= rolling pct) + Breakout (Close > HH20)
Phase 3: Exit via fixed holding period (5/10/20 days)
No RSI/CCI/ADX/MACD — clean Entry Edge measurement only.
"""

import pandas as pd
import numpy as np

CSV = "data/processed/005930.csv"
ROLLING_WINDOW = 60
HH_PERIOD = 20


def run_grid() -> list[dict]:
    df = pd.read_csv(CSV, parse_dates=["timestamp"])
    close = df["close"].values
    high = df["high"].values
    low = df["low"].values
    n = len(df)

    # ATR% = ATR(14) / close (이미 계산된 FeatureEngine 값 또는 직접 계산)
    from trading_engine.features.engine import FeatureEngine
    fe = FeatureEngine()
    features = fe.compute(df)
    atr_pct = features["atr_pct"].values

    # HighestHigh(N) — 이전 N봉 high (현재봉 미포함, OHLCV 불변식)
    hh20 = np.full(n, np.nan)
    for i in range(HH_PERIOD, n):
        hh20[i] = np.max(high[i - HH_PERIOD:i])

    # Entry price = next day open (실제 체결)
    entry_prices = df["open"].values.copy()

    rows = []
    for pct in [20, 30, 40]:
        for hold_days in [5, 10, 20]:
            results = _run(df, close, atr_pct, hh20, entry_prices, pct, hold_days)
            gross_returns = [r["gross_pnl"] for r in results]
            wins = [g for g in gross_returns if g > 0]
            losses = [g for g in gross_returns if g < 0]
            nt = len(gross_returns)
            if nt == 0:
                rows.append({"pct": pct, "hold": hold_days, "trades": 0, "wr": 0, "gross_exp": 0,
                            "gross_pnl": 0, "avg_win": 0, "avg_loss": 0, "top_win_pct": 0,
                            "years_ok": 0, "verdict": "NO TRADES"})
                continue

            avg_w = sum(wins) / len(wins) if wins else 0
            avg_l = sum(losses) / len(losses) if losses else 0
            wr = len(wins) / nt
            gross_exp = wr * avg_w - (1 - wr) * abs(avg_l)
            total_gross = sum(gross_returns)
            top_win = max(gross_returns) if gross_returns else 0
            top_pct = top_win / total_gross * 100 if total_gross != 0 else 0
            gross_ex_top = total_gross - top_win

            # 연도별 분석
            by_year = {}
            for r in results:
                y = r["entry_year"]
                by_year.setdefault(y, []).append(r["gross_pnl"])
            years_ok = sum(1 for v in by_year.values() if sum(v) > 0)

            checks = {
                "GrossExp > 0": gross_exp > 0,
                "TopWin < 50%": top_pct < 50 if total_gross > 0 else True,
                "Gross ex TopWin > 0": gross_ex_top > 0,
                "Trades >= 30": nt >= 30,
                f"Years ok >= 60% ({years_ok}/{len(by_year)})": years_ok / max(1, len(by_year)) >= 0.6,
            }
            all_pass = all(checks.values())

            rows.append({
                "pct": pct, "hold": hold_days, "trades": nt, "wr": round(wr * 100, 1),
                "gross_exp": round(gross_exp, 2), "gross_pnl": round(total_gross, 0),
                "avg_win": round(avg_w, 2), "avg_loss": round(avg_l, 2),
                "top_win_pct": round(top_pct, 0),
                "years_ok": f"{years_ok}/{len(by_year)}",
                "verdict": "PASS" if all_pass else "FAIL",
            })
    return rows


def _run(df, close, atr_pct, hh20, entry_prices, pct, hold_days):
    n = len(df)
    # Rolling percentile of ATR%
    roll_pct = np.array([np.percentile(atr_pct[max(0, i - ROLLING_WINDOW + 1): i + 1], pct)
                         if i >= ROLLING_WINDOW else np.nan for i in range(n)])
    results = []
    in_trade = False
    entry_idx = 0

    for i in range(ROLLING_WINDOW, n - hold_days - 1):
        if not in_trade and not np.isnan(roll_pct[i]):
            compression = atr_pct[i] <= roll_pct[i]
            breakout = close[i] > hh20[i]
            if compression and breakout:
                in_trade = True
                entry_idx = i
                continue

        if in_trade and i - entry_idx >= hold_days:
            entry_price = entry_prices[entry_idx]
            exit_price = close[i]
            gross = (exit_price - entry_price) * 10
            results.append({
                "gross_pnl": gross,
                "entry_year": df["timestamp"].iloc[entry_idx].year,
            })
            in_trade = False

    return results


if __name__ == "__main__":
    rows = run_grid()
    print(f"\n{'='*85}")
    print(f"  EXP-005: Volatility Compression Breakout")
    print(f"  Entry: ATR% <= Rolling Pct(p) AND Close > HH20")
    print(f"  Exit: Fixed Holding Period")
    print(f"{'='*85}")
    print(f"  {'Pct':<5} {'Hold':>5} {'Trades':>6} {'Win%':>6} {'GrossExp':>9} {'GrossP&L':>10} {'AvgWin':>8} {'AvgLoss':>8} {'TopWin%':>7} {'Yrs':>5} {'Verdict'}")
    print(f"  {'-'*83}")
    for r in rows:
        print(f"  {r['pct']:<5} {r['hold']:>5} {r['trades']:>6} {r['wr']:>5.1f}% {r['gross_exp']:>+8.0f} {r['gross_pnl']:>+10,.0f} {r['avg_win']:>+8.0f} {r['avg_loss']:>+8.0f} {r['top_win_pct']:>6.0f}% {r['years_ok']:>5} {r['verdict']}")

    passing = [r for r in rows if r["verdict"] == "PASS"]
    print(f"\n  {'='*85}")
    if passing:
        print(f"  PASS: {len(passing)}/{len(rows)} combinations passed all criteria")
        for r in passing:
            print(f"    pct={r['pct']} hold={r['hold']} trades={r['trades']} GrossExp={r['gross_exp']:+.0f}")
    else:
        print(f"  ALL FAIL: 0/{len(rows)} combinations passed")
        print(f"  New hypothesis FAILED — consider next strategy direction")
