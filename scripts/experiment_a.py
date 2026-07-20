"""실험A: BEARISH 차단만 적용 - 단일 변경 순수 효과 측정"""
from __future__ import annotations
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import logging
logging.basicConfig(level=logging.WARNING, force=True)

from datetime import date
from collections import defaultdict
import numpy as np
import pandas as pd

from src.backtest.engine import run_backtest
from src.rule_engine.regime_entry import classify_regime
from src.regime.state import MarketState
from scripts.run_real_backtest import fetch_historical_prices, DEFAULT_CODES

CODES = DEFAULT_CODES[:10]
START, END = date(2023, 1, 1), date(2024, 12, 31)

def diagnose_output(out, label):
    """Post-hoc analysis matching diagnose_trades.py."""
    rows = []
    for t in out.trades:
        df = out.equity_curve  # not needed
        code_df = fetch_historical_prices([t.code], START, END)[0].get(t.code) if False else None
        rows.append({
            "code": t.code, "regime": "?", "return_pct": t.return_pct,
            "mfe_pct": t.mfe_pct, "mae_pct": t.mae_pct,
            "profit_krw": t.profit_krw, "exit_reason": t.exit_reason.value,
            "hold_days": (t.exit_date - t.entry_date).days,
        })
    return rows

t0 = time.time()
print(f"Fetching {len(CODES)} stocks...", flush=True)
prices, universe = fetch_historical_prices(CODES, START, END)
print(f"Fetched in {time.time()-t0:.1f}s", flush=True)

# ── Run baseline & variant ──
print("\n=== Baseline: REG+SL=2% (current) ===", flush=True)
t1 = time.time()
base = run_backtest(prices, universe, use_regime_entry=True, sl_override=0.02)
bs = base.summary
print(f"  Trades={bs.total_trades} Net={bs.net_return_pct:+.2f}% Sharpe={bs.sharpe_ratio:.2f} "
      f"MDD={bs.max_drawdown_pct:+.2f}% Hit={bs.hit_ratio_pct:.0f}% Profit={bs.total_profit_krw:+,d} "
      f"[{time.time()-t1:.0f}s]", flush=True)

print("\n=== Variant: REG+SL=2% + strict BEARISH block ===", flush=True)
t2 = time.time()
var = run_backtest(prices, universe, use_regime_entry=True, sl_override=0.02,
                   block_bearish_strict=True)
vs = var.summary
print(f"  Trades={vs.total_trades} Net={vs.net_return_pct:+.2f}% Sharpe={vs.sharpe_ratio:.2f} "
      f"MDD={vs.max_drawdown_pct:+.2f}% Hit={vs.hit_ratio_pct:.0f}% Profit={vs.total_profit_krw:+,d} "
      f"[{time.time()-t2:.0f}s]", flush=True)

# ── Post-hoc diagnosis on both ──
def get_regime_at_entry(code: str, entry_date: date) -> str:
    df = prices.get(code)
    if df is None: return "?"
    cutoff = df.loc[df.index <= pd.Timestamp(entry_date)]
    if len(cutoff) < 60: return "N/A"
    return classify_regime(MarketState(cutoff))

def diagnose(out, label):
    rows = []
    for t in out.trades:
        regime = get_regime_at_entry(t.code, t.entry_date)
        rows.append({
            "code": t.code, "entry_date": str(t.entry_date), "regime": regime,
            "return_pct": t.return_pct, "mfe_pct": t.mfe_pct, "mae_pct": t.mae_pct,
            "profit_krw": t.profit_krw, "exit_reason": t.exit_reason.value,
            "hold_days": (t.exit_date - t.entry_date).days,
        })
    
    # MFE/MAE quadrants
    valid = [r for r in rows if r["mfe_pct"] != 0 and r["mae_pct"] != 0]
    mfe_med = np.median([r["mfe_pct"] for r in valid]) if valid else 0
    mae_med = np.median([abs(r["mae_pct"]) for r in valid]) if valid else 0
    
    a_grp, d_grp = [], []
    for r in rows:
        if r["mfe_pct"] == 0 or r["mae_pct"] == 0: continue
        mfe_hi = r["mfe_pct"] > mfe_med
        mae_hi = abs(r["mae_pct"]) > mae_med
        if mfe_hi and not mae_hi: a_grp.append(r)
        if not mfe_hi and mae_hi: d_grp.append(r)
    
    # Regime counts
    regime_counts = defaultdict(int)
    regime_pnl = defaultdict(int)
    for r in rows:
        regime_counts[r["regime"]] += 1
        regime_pnl[r["regime"]] += r["profit_krw"]
    
    # Exit breakdown
    exit_sl = sum(1 for r in rows if r["exit_reason"] == "stop_loss")
    exit_tp = sum(1 for r in rows if r["exit_reason"] == "take_profit")
    exit_te = sum(1 for r in rows if r["exit_reason"] == "trend_exhaust")
    
    avg_hold = np.mean([r["hold_days"] for r in rows]) if rows else 0
    wins = sum(1 for r in rows if r["profit_krw"] > 0)
    n = len(rows)
    
    print(f"\n--- {label} Post-hoc Diagnosis ---")
    print(f"  Regime: RANGE={regime_counts.get('RANGE',0)} BULLISH={regime_counts.get('BULLISH',0)} "
          f"TRANSITION={regime_counts.get('TRANSITION',0)} BEARISH={regime_counts.get('BEARISH',0)}")
    print(f"  Exit: SL={exit_sl} TP={exit_tp} TE={exit_te}  |  Win={wins}/{n} ({wins/n*100:.0f}%)  AvgHold={avg_hold:.1f}d")
    print(f"  Quadrants: A={len(a_grp)} D={len(d_grp)}")
    if a_grp:
        print(f"    A: Win={sum(1 for r in a_grp if r['profit_krw']>0)}/{len(a_grp)} "
              f"Ret={np.mean([r['return_pct'] for r in a_grp]):+.2f}%")
    if d_grp:
        print(f"    D: Win={sum(1 for r in d_grp if r['profit_krw']>0)}/{len(d_grp)} "
              f"Ret={np.mean([r['return_pct'] for r in d_grp]):+.2f}%")
    print(f"  Regime P&L: RANGE={regime_pnl.get('RANGE',0):+,d} BULLISH={regime_pnl.get('BULLISH',0):+,d} "
          f"BEARISH={regime_pnl.get('BEARISH',0):+,d}")

    # BEARISH trade detail
    bearish = [r for r in rows if r["regime"] == "BEARISH"]
    if bearish:
        print(f"  BEARISH trades ({len(bearish)}):")
        for r in bearish:
            print(f"    {r['code']} {r['entry_date']} Ret={r['return_pct']:+.1f}% MFE={r['mfe_pct']:+.1f}% "
                  f"Exit={r['exit_reason']} Profit={r['profit_krw']:+,d}")
    
    return rows, a_grp, d_grp

base_rows, base_a, base_d = diagnose(base, "Baseline")
var_rows, var_a, var_d = diagnose(var, "Variant (strict BEARISH block)")

# ── Comparison ──
print("\n" + "=" * 80)
print("SUMMARY COMPARISON")
print("=" * 80)
print(f"{'Metric':>25s} {'Baseline':>12s} {'Variant':>12s} {'Delta':>10s}")
print("-" * 80)
metrics = [
    ("Trades", bs.total_trades, vs.total_trades),
    ("Net Return %", f"{bs.net_return_pct:+.2f}", f"{vs.net_return_pct:+.2f}", 
     f"{vs.net_return_pct - bs.net_return_pct:+.2f}"),
    ("Sharpe", f"{bs.sharpe_ratio:.2f}", f"{vs.sharpe_ratio:.2f}", 
     f"{vs.sharpe_ratio - bs.sharpe_ratio:+.2f}"),
    ("MDD %", f"{bs.max_drawdown_pct:+.2f}", f"{vs.max_drawdown_pct:+.2f}", 
     f"{vs.max_drawdown_pct - bs.max_drawdown_pct:+.2f}"),
    ("Hit Rate %", f"{bs.hit_ratio_pct:.0f}", f"{vs.hit_ratio_pct:.0f}", 
     f"{vs.hit_ratio_pct - bs.hit_ratio_pct:+.0f}"),
    ("Profit KRW", f"{bs.total_profit_krw:+,d}", f"{vs.total_profit_krw:+,d}", 
     f"{vs.total_profit_krw - bs.total_profit_krw:+,d}"),
    ("A count", len(base_a), len(var_a), len(var_a) - len(base_a)),
    ("D count", len(base_d), len(var_d), len(var_d) - len(base_d)),
    ("D/A ratio", f"{len(base_d)/len(base_a):.2f}" if base_a else "N/A",
     f"{len(var_d)/len(var_a):.2f}" if var_a else "N/A", ""),
]
for name, b, v, d in metrics:
    print(f"  {name:>23s}  {str(b):>12s}  {str(v):>12s}  {str(d):>10s}")

# BEARISH P&L comparison
base_bearish_pnl = sum(r["profit_krw"] for r in base_rows if r["regime"] == "BEARISH")
var_bearish_pnl = sum(r["profit_krw"] for r in var_rows if r["regime"] == "BEARISH")
print(f"\n  BEARISH post-hoc P&L: Baseline={base_bearish_pnl:+,d}  Variant={var_bearish_pnl:+,d}")

print(f"\nTotal: {time.time()-t0:.0f}s")
