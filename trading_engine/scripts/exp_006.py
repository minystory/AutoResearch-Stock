"""EXP-006: Breakout Edge Decomposition -- A(Compression) vs B(Breakout) vs C(Combined)."""

from collections import defaultdict
import pandas as pd
import numpy as np

CSV = "data/processed/005930.csv"
HOLD_DAYS = 10
HH_PERIOD = 20
ROLL_WIN = 60
PCT = 30


def _run(mask: np.ndarray, label: str) -> dict:
    df = pd.read_csv(CSV, parse_dates=["timestamp"])
    close = df["close"].values
    n = len(df)
    results = []
    in_trade = False
    entry_idx = 0
    entry_price = 0.0

    for i in range(ROLL_WIN, n - HOLD_DAYS - 1):
        if not in_trade and mask[i]:
            in_trade = True
            entry_idx = i
            # Next-day open execution
            if i + 1 < n:
                entry_price = df["open"].iloc[i + 1]
            else:
                entry_price = close[i]
            continue

        if in_trade and i - entry_idx >= HOLD_DAYS:
            exit_price = close[i]
            gross = (exit_price - entry_price) * 10
            results.append({
                "gross_pnl": gross,
                "entry_year": df["timestamp"].iloc[entry_idx].year,
            })
            in_trade = False

    gross_returns = [r["gross_pnl"] for r in results]
    nt = len(gross_returns)
    if nt == 0:
        return {"label": label, "trades": 0, "wr": 0, "gross_exp": 0, "gross_pnl": 0,
                "avg_win": 0, "avg_loss": 0, "median": 0, "top_win_ex": 0, "top_pct": 0,
                "years_pos": "0/0", "verdict": "NO TRADES"}

    wins = [g for g in gross_returns if g > 0]
    losses = [g for g in gross_returns if g < 0]
    avg_w = sum(wins) / len(wins) if wins else 0
    avg_l = sum(losses) / len(losses) if losses else 0
    wr = len(wins) / nt
    gross_exp = wr * avg_w - (1 - wr) * abs(avg_l)
    total = sum(gross_returns)
    top_win = max(gross_returns)
    top_ex = total - top_win
    top_pct = top_win / total * 100 if total != 0 else 0
    median = sorted(gross_returns)[nt // 2] if nt > 0 else 0

    by_year = defaultdict(list)
    for r in results:
        by_year[r["entry_year"]].append(r["gross_pnl"])
    years_pos = sum(1 for v in by_year.values() if sum(v) > 0)
    years_total = len(by_year)

    criteria = {
        "GrossExp > 0": gross_exp > 0,
        "TopWin ex P&L > 0": top_ex > 0,
        "Median > 0": median > 0,
        f"TopWin < 50% ({top_pct:.0f}%)": top_pct < 50,
    }
    all_pass = all(criteria.values())

    return {
        "label": label, "trades": nt, "wr": round(wr * 100, 1),
        "gross_exp": round(gross_exp, 2), "gross_pnl": round(total, 0),
        "avg_win": round(avg_w, 2), "avg_loss": round(avg_l, 2),
        "median": round(median, 2), "top_win_ex": round(top_ex, 0),
        "top_pct": round(top_pct, 0),
        "years_pos": f"{years_pos}/{years_total}",
        "verdict": "PASS" if all_pass else "FAIL",
        "criteria": criteria,
    }


if __name__ == "__main__":
    df = pd.read_csv(CSV, parse_dates=["timestamp"])
    close = df["close"].values
    high = df["high"].values
    n = len(df)

    from trading_engine.features.engine import FeatureEngine
    fe = FeatureEngine()
    f = fe.compute(df)
    atr_pct = f["atr_pct"].values

    # HH20 (excl current)
    hh20 = np.full(n, np.nan)
    for i in range(HH_PERIOD, n):
        hh20[i] = np.max(high[i - HH_PERIOD:i])

    # Rolling percentile
    roll_pct = np.array([np.percentile(atr_pct[max(0, i - ROLL_WIN + 1): i + 1], PCT)
                         if i >= ROLL_WIN else np.nan for i in range(n)])

    # Masks
    mask_compression = np.array([not np.isnan(roll_pct[i]) and atr_pct[i] <= roll_pct[i]
                                  for i in range(n)])
    mask_breakout = np.array([not np.isnan(hh20[i]) and close[i] > hh20[i]
                               for i in range(n)])
    mask_combined = mask_compression & mask_breakout

    print(f"  Signal counts: Compression={mask_compression.sum()}, Breakout={mask_breakout.sum()}, Combined={mask_combined.sum()}")

    results = []
    for mask, label in [(mask_compression, "A: Compression only"),
                         (mask_breakout, "B: Breakout only"),
                         (mask_combined, "C: Compression+Breakout")]:
        r = _run(mask, label)
        results.append(r)

    print(f"\n{'='*85}")
    print(f"  EXP-006: Breakout Edge Decomposition (Hold {HOLD_DAYS}d, HH{HH_PERIOD}, PCT{PCT})")
    print(f"{'='*85}")
    print(f"  {'Cond':<22} {'Trd':>5} {'Win%':>6} {'GrossExp':>9} {'GrossP&L':>10} {'AvgWin':>8} {'AvgLoss':>8} {'Med':>8} {'ExTop':>10} {'Top%':>5} {'Yrs':>5} {'Verdict'}")
    print(f"  {'-'*83}")
    for r in results:
        print(f"  {r['label']:<22} {r['trades']:>5} {r['wr']:>5.1f}% {r['gross_exp']:>+8.0f} {r['gross_pnl']:>+10,.0f} {r['avg_win']:>+8.0f} {r['avg_loss']:>+8.0f} {r['median']:>+8.0f} {r['top_win_ex']:>+10,.0f} {r['top_pct']:>4.0f}% {r['years_pos']:>5} {r['verdict']}")

    print(f"\n  {'='*85}")
    print(f"  [Edge Source Analysis]")
    combined = results[2]
    if combined["verdict"] == "PASS":
        print(f"  Combined PASS -- Edge exists in Compression+Breakout")
        cmp_only = results[0]
        brk_only = results[1]
        if cmp_only["gross_exp"] > 0:
            print(f"  Compression alone has positive Edge ({cmp_only['gross_exp']:+.0f})")
        else:
            print(f"  Compression acts as quality FILTER (solo Exp={cmp_only['gross_exp']:+.0f})")
        if brk_only["gross_exp"] > 0:
            print(f"  Breakout alone has positive Edge ({brk_only['gross_exp']:+.0f})")
        else:
            print(f"  Breakout acts as direction CONFIRMATION (solo Exp={brk_only['gross_exp']:+.0f})")
    else:
        print(f"  Combined FAILED -- check failing criteria:")
        for k, v in combined["criteria"].items():
            print(f"    [{('PASS' if v else 'FAIL')}] {k}")
