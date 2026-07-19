"""
Post-SL Long-Term Performance Analysis — Task 4

Measures what happens AFTER a stop-loss exit:
  1. Recovery from EXIT price (did the stock bounce after I sold?)
  2. Opportunity cost from ENTRY price (was SL protecting vs holding?)
  3. MFE classification (did the trade ever have profit potential?)
  4. Aggregated statistics by stock and overall

Usage:
    python scripts/analyze_post_sl.py [--stocks N]
"""
from __future__ import annotations

import sys
import logging
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
logging.basicConfig(level=logging.WARNING, format="%(message)s")

from src.backtest.engine import run_backtest
from scripts.run_real_backtest import fetch_historical_prices, DEFAULT_CODES


# ── Config ──────────────────────────────────────────────────────────────

HORIZONS = [1, 5, 10, 20, 30]  # trading days after exit to check


# ── Analysis ────────────────────────────────────────────────────────────


def analyze_post_sl(
    codes: list[str],
    start: date = date(2023, 1, 1),
    end: date = date(2024, 12, 31),
    sl_override: float | None = None,
) -> None:
    print("=" * 80)
    print(f"POST-SL LONG-TERM PERFORMANCE ANALYSIS")
    print(f"Stocks: {len(codes)} | Period: {start} ~ {end}")
    if sl_override:
        print(f"SL override: {sl_override*100:.1f}%")
    print("=" * 80)

    # 1. Fetch data
    print("\n▶ Fetching data...")
    prices, universe = fetch_historical_prices(codes, start, end)
    print(f"   Loaded {len(prices)}/{len(codes)} stocks")

    # 2. Run backtest
    print("▶ Running backtest...")
    kwargs = {}
    if sl_override is not None:
        kwargs["sl_override"] = sl_override
    output = run_backtest(prices, universe, **kwargs)
    s = output.summary
    print(f"   Trades: {s.total_trades} | Net: {s.net_return_pct:+.2f}% | "
          f"Hit: {s.hit_ratio_pct:.0f}% | Hold: {s.avg_hold_days:.1f}d\n")

    sl_trades = [t for t in output.trades if t.exit_reason.value == "stop_loss"]
    te_trades = [t for t in output.trades if t.exit_reason.value != "stop_loss"]

    print(f"  SL trades: {len(sl_trades)}  |  Non-SL (TE): {len(te_trades)}")
    print()

    if not sl_trades:
        print("  No SL trades to analyze.")
        return

    # 3. For each SL trade, compute post-exit returns
    rows: list[dict] = []
    for t in sl_trades:
        df = prices.get(t.code)
        if df is None:
            continue
        exit_ts = pd.Timestamp(t.exit_date)
        post = df.loc[df.index > exit_ts]
        if len(post) == 0:
            continue

        row: dict = {
            "code": t.code,
            "entry_date": t.entry_date,
            "exit_date": t.exit_date,
            "entry_price": t.entry_price,
            "exit_price": t.exit_price,
            "hold_days": (t.exit_date - t.entry_date).days,
            "mfe_pct": t.mfe_pct,
            "mae_pct": t.mae_pct,
            "return_pct": t.return_pct,
        }

        # Returns from EXIT price (did stock recover after I sold?)
        for n in HORIZONS:
            idx = min(n - 1, len(post) - 1)
            px = float(post["close"].iloc[idx])
            row[f"exit_ret_{n}d"] = round((px / t.exit_price - 1.0) * 100, 2)

        # Returns from ENTRY price (opportunity cost of SL vs hold)
        for n in HORIZONS:
            idx = min(n - 1, len(post) - 1)
            px = float(post["close"].iloc[idx])
            row[f"entry_ret_{n}d"] = round((px / t.entry_price - 1.0) * 100, 2)

        rows.append(row)

    df_result = pd.DataFrame(rows)

    # 4. MFE Classification
    print("-" * 80)
    print("MFE CLASSIFICATION FOR SL TRADES")
    print("-" * 80)
    mfes = df_result["mfe_pct"].values
    failed = sum(1 for m in mfes if m < 2.0)
    marginal = sum(1 for m in mfes if 2.0 <= m < 5.0)
    good = sum(1 for m in mfes if m >= 5.0)
    print(f"  Entry Failed (MFE < 2%):  {failed:>3d}/{len(mfes)} ({failed/len(mfes)*100:.0f}%) "
          f"→ SL won't help, entry is the problem")
    print(f"  Marginal   (2-5%):        {marginal:>3d}/{len(mfes)} ({marginal/len(mfes)*100:.0f}%) "
          f"→ timing + SL tuning")
    print(f"  Had Profit (>5%):         {good:>3d}/{len(mfes)} ({good/len(mfes)*100:.0f}%) "
          f"→ exit/trail issue, SL may be too tight")
    print()

    # 5. Post-SL Recovery from EXIT price
    print("-" * 80)
    print("POST-SL RECOVERY FROM EXIT PRICE (did the stock bounce back?)")
    print("-" * 80)
    print(f"  {'Horizon':>10s} {'Avg':>8s} {'Median':>8s} {'Min':>8s} {'Max':>8s} "
          f"{'Win%':>6s} {'Worst Code':>10s}")
    print(f"  {'-'*58}")
    for n in HORIZONS:
        col = f"exit_ret_{n}d"
        vals = df_result[col].values
        worst_idx = int(np.argmin(vals))
        worst_code = df_result.iloc[worst_idx]["code"]
        print(f"  {f'+{n}d':>10s} {np.mean(vals):>+7.2f}% {np.median(vals):>+7.2f}% "
              f"{np.min(vals):>+7.2f}% {np.max(vals):>+7.2f}% "
              f"{np.mean(vals > 0)*100:>5.0f}% {worst_code:>10s}")
    print()

    # 6. Opportunity Cost from ENTRY price
    print("-" * 80)
    print("OPPORTUNITY COST FROM ENTRY PRICE (was SL vs hold justified?)")
    print("-" * 80)
    print(f"  {'Horizon':>10s} {'Avg':>8s} {'Median':>8s} {'Min':>8s} {'Max':>8s} "
          f"{'Win%':>6s} {'Note':>20s}")
    print(f"  {'-'*60}")
    for n in HORIZONS:
        col = f"entry_ret_{n}d"
        vals = df_result[col].values
        note = ""
        if n == 1:
            win_rate = np.mean(vals > df_result["return_pct"].values) * 100
            note = f"better than SL: {win_rate:.0f}%"
        print(f"  {f'+{n}d':>10s} {np.mean(vals):>+7.2f}% {np.median(vals):>+7.2f}% "
              f"{np.min(vals):>+7.2f}% {np.max(vals):>+7.2f}% "
              f"{np.mean(vals > 0)*100:>5.0f}% {note:>20s}")
    print()

    # 7. Per-stock summary
    print("-" * 80)
    print("PER-STOCK POST-SL SUMMARY")
    print("-" * 80)
    for code in df_result["code"].unique():
        sub = df_result[df_result["code"] == code]
        avg_ret = sub["return_pct"].mean()
        avg_mfe = sub["mfe_pct"].mean()
        avg_10d = sub["exit_ret_10d"].mean()
        avg_20d = sub["exit_ret_20d"].mean()
        print(f"  {code:>8s}: {len(sub):>2d} SL trades | "
              f"Ret: {avg_ret:+.1f}% | MFE: {avg_mfe:+.1f}% | "
              f"Exit→+10d: {avg_10d:+.1f}% | Exit→+20d: {avg_20d:+.1f}%")
    print()

    # 8. Trade-level detail (top 10 worst SL)
    print("-" * 80)
    print(f"TRADE-LEVEL DETAIL (Top 10 worst by return_pct)")
    print("-" * 80)
    worst = df_result.nsmallest(10, "return_pct")
    print(f"  {'Code':>8s} {'Entry':>10s} {'Exit':>10s} {'Hold':>4s}d "
          f"{'MFE':>7s} {'Ret':>7s} {'Exit→+5d':>9s} {'Exit→+10d':>9s} {'Exit→+20d':>9s}")
    print(f"  {'-'*75}")
    for _, r in worst.iterrows():
        print(f"  {r['code']:>8s} {str(r['entry_date']):>10s} {str(r['exit_date']):>10s} "
              f"{int(r['hold_days']):>4d} {r['mfe_pct']:>+6.2f}% {r['return_pct']:>+6.2f}% "
              f"{r['exit_ret_5d']:>+8.2f}% {r['exit_ret_10d']:>+8.2f}% {r['exit_ret_20d']:>+8.2f}%")
    print()

    # 9. Conclusion
    print("=" * 80)
    print("CONCLUSION")
    print("=" * 80)

    # Recovery rate
    recovered_10d = np.mean(df_result["exit_ret_10d"].values > 0) * 100
    recovered_20d = np.mean(df_result["exit_ret_20d"].values > 0) * 100
    avg_recovery_10d = df_result["exit_ret_10d"].mean()
    avg_recovery_20d = df_result["exit_ret_20d"].mean()

    print(f"  SL trades where price recovered within +10d: {recovered_10d:.0f}% "
          f"(avg {avg_recovery_10d:+.2f}%)")
    print(f"  SL trades where price recovered within +20d: {recovered_20d:.0f}% "
          f"(avg {avg_recovery_20d:+.2f}%)")

    if failed / len(mfes) > 0.5:
        print(f"\n  [WARN] ENTRY QUALITY ISSUE: {failed}/{len(mfes)} ({failed/len(mfes)*100:.0f}%) "
              f"SL trades never had meaningful profit (MFE < 2%).")
        print(f"         -> Focus on entry signal quality, not SL tuning.")
    else:
        print(f"\n  [OK] ENTRY OK: Only {failed}/{len(mfes)} ({failed/len(mfes)*100:.0f}%) "
              f"trades had MFE < 2%.")
        print(f"       -> SL/exit tuning can improve results.")

    if avg_recovery_10d > 2.0:
        print(f"\n  [WARN] SL MAY BE TOO TIGHT: Post-SL avg +10d recovery is {avg_recovery_10d:+.2f}%.")
        print(f"         -> Consider wider SL or trailing stop improvement.")
    elif avg_recovery_10d < -2.0:
        print(f"\n  [OK] SL PROTECTING WELL: Post-SL avg +10d return is {avg_recovery_10d:+.2f}%.")
        print(f"       -> Stock continues falling after SL exit.")

    print()
    print(f"  Raw data saved to: output/post_sl_analysis.csv")
    print()

    # Save
    out_dir = Path("output")
    out_dir.mkdir(exist_ok=True)
    df_result.to_csv(out_dir / "post_sl_analysis.csv", index=False)


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Post-SL long-term performance analysis")
    p.add_argument("--stocks", type=int, default=5, help="Number of stocks (max 30)")
    p.add_argument("--sl", type=float, default=None, help="SL override (e.g. 0.07)")
    args = p.parse_args()

    codes = DEFAULT_CODES[: args.stocks]
    analyze_post_sl(codes, sl_override=args.sl)
