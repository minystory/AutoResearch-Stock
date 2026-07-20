"""실험B: D 예측 필터 - A vs D 진입 시점 feature 비교 분석"""
from __future__ import annotations
import sys, time, csv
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
from src.regime.state import MarketState, adapt_parameters
from src.indicators.technical import adx, cci, rsi, atr, ma
from scripts.run_real_backtest import fetch_historical_prices, DEFAULT_CODES

CODES = DEFAULT_CODES[:10]
START, END = date(2023, 1, 1), date(2024, 12, 31)

# ── Data ──
t0 = time.time()
prices, universe = fetch_historical_prices(CODES, START, END)
print(f"Fetched in {time.time()-t0:.1f}s", flush=True)

t1 = time.time()
out = run_backtest(prices, universe, use_regime_entry=True, sl_override=0.02)
print(f"Backtest: {out.summary.total_trades} trades [{time.time()-t1:.0f}s]", flush=True)

# ── Quadrant classification ──
def classify_quadrant(mfe: float, mae: float, mfe_med: float, mae_med: float) -> str:
    if mfe == 0 or mae == 0: return "?"
    mfe_hi = mfe > mfe_med
    mae_hi = abs(mae) > mae_med
    if mfe_hi and not mae_hi: return "A"
    if mfe_hi and mae_hi: return "B"
    if not mfe_hi and not mae_hi: return "C"
    return "D"

# Compute quadrant medians
valid_mfe = [t.mfe_pct for t in out.trades if t.mfe_pct != 0]
valid_mae = [abs(t.mae_pct) for t in out.trades if t.mae_pct != 0]
mfe_med = np.median(valid_mfe) if valid_mfe else 0
mae_med = np.median(valid_mae) if valid_mae else 0

# ── Extract entry-point features (from prev_df = day BEFORE entry) ──
def extract_features(code: str, entry_date: date) -> dict:
    """Extract features from prev_df (day before entry) - no lookahead."""
    df = prices.get(code)
    if df is None: return {}
    ts = pd.Timestamp(entry_date)
    if ts not in df.index: return {}
    idx = df.index.get_loc(ts)
    if idx < 60: return {}  # need at least 60 bars
    
    prev_df = df.iloc[:idx]  # data up to day BEFORE entry (exclusive)
    if len(prev_df) < 60: return {}
    
    close = prev_df["close"]
    
    # Technical indicators
    adx_vals = adx(prev_df, period=14)
    cci_vals = cci(prev_df, period=9)
    rsi_vals = rsi(prev_df, period=14)
    atr_vals = atr(prev_df, period=14)
    ma20_vals = ma(prev_df, period=20)
    ma60_vals = ma(prev_df, period=60)
    
    latest_adx = float(adx_vals.iloc[-1]) if not pd.isna(adx_vals.iloc[-1]) else np.nan
    prev_adx = float(adx_vals.iloc[-6]) if len(adx_vals) >= 6 and not pd.isna(adx_vals.iloc[-6]) else np.nan
    latest_cci = float(cci_vals.iloc[-1]) if not pd.isna(cci_vals.iloc[-1]) else np.nan
    latest_rsi = float(rsi_vals.iloc[-1]) if not pd.isna(rsi_vals.iloc[-1]) else np.nan
    latest_atr = float(atr_vals.iloc[-1]) if not pd.isna(atr_vals.iloc[-1]) else np.nan
    latest_close = float(close.iloc[-1])
    latest_ma20 = float(ma20_vals.iloc[-1]) if not pd.isna(ma20_vals.iloc[-1]) else np.nan
    prev_ma20 = float(ma20_vals.iloc[-6]) if len(ma20_vals) >= 6 and not pd.isna(ma20_vals.iloc[-6]) else np.nan
    latest_ma60 = float(ma60_vals.iloc[-1]) if not pd.isna(ma60_vals.iloc[-1]) else np.nan
    
    # Volume
    vol_ma20 = prev_df["volume"].rolling(20).mean()
    latest_vol = float(prev_df["volume"].iloc[-1])
    avg_vol = float(vol_ma20.iloc[-1]) if not pd.isna(vol_ma20.iloc[-1]) else 1.0
    vol_ratio = latest_vol / avg_vol if avg_vol > 0 else 1.0
    
    # Market state
    state = MarketState(prev_df)
    ms = state.to_dict()
    
    return {
        "code": code, "entry_date": str(entry_date),
        "adx": round(latest_adx, 1) if not np.isnan(latest_adx) else None,
        "adx_slope": round(latest_adx - prev_adx, 1) if not np.isnan(latest_adx) and not np.isnan(prev_adx) else None,
        "cci": round(latest_cci, 1) if not np.isnan(latest_cci) else None,
        "rsi": round(latest_rsi, 1) if not np.isnan(latest_rsi) else None,
        "atr_pct": round(latest_atr / latest_close * 100, 2) if not np.isnan(latest_atr) else None,
        "vol_ratio": round(vol_ratio, 2),
        "close_ma20_ratio": round(latest_close / latest_ma20, 3) if not np.isnan(latest_ma20) else None,
        "close_ma60_ratio": round(latest_close / latest_ma60, 3) if not np.isnan(latest_ma60) else None,
        "ma20_slope": round((latest_ma20 - prev_ma20) / prev_ma20 * 100, 3) if not np.isnan(latest_ma20) and not np.isnan(prev_ma20) and prev_ma20 > 0 else None,
        "trend_direction": ms.get("trend_direction"),
        "trend_strength": ms.get("trend_strength"),
        "momentum": ms.get("momentum"),
        "volatility": ms.get("volatility"),
        "participation": ms.get("participation"),
        "rsi_state": ms.get("rsi"),
        # Outcome
        "quadrant": classify_quadrant(t.mfe_pct, t.mae_pct, mfe_med, mae_med) if False else "?",
        "return_pct": 0.0, "mfe_pct": 0.0, "mae_pct": 0.0,
        "exit_reason": "", "profit_krw": 0,
    }

# ── Build feature table ──
features = []
for t in out.trades:
    feat = extract_features(t.code, t.entry_date)
    if not feat: continue
    feat["quadrant"] = classify_quadrant(t.mfe_pct, t.mae_pct, mfe_med, mae_med)
    feat["return_pct"] = t.return_pct
    feat["mfe_pct"] = t.mfe_pct
    feat["mae_pct"] = t.mae_pct
    feat["exit_reason"] = t.exit_reason.value
    feat["profit_krw"] = t.profit_krw
    features.append(feat)

print(f"\nFeatures extracted: {len(features)} trades")

# Separate A and D
a_group = [f for f in features if f["quadrant"] == "A"]
d_group = [f for f in features if f["quadrant"] == "D"]
print(f"A: {len(a_group)}  D: {len(d_group)}")

# ── Feature comparison ──
feature_names = [
    "adx", "adx_slope", "cci", "rsi", "atr_pct", "vol_ratio",
    "close_ma20_ratio", "close_ma60_ratio", "ma20_slope",
    "trend_direction", "trend_strength", "momentum", "volatility",
    "participation", "rsi_state",
]

print("\n" + "=" * 120)
print("Phase 1: Feature Distribution Comparison (A vs D)")
print("=" * 120)
print(f"{'Feature':>20s} {'| A_avg':>8s} {'A_med':>7s} {'A_std':>7s} "
      f"{'| D_avg':>8s} {'D_med':>7s} {'D_std':>7s} "
      f"{'| Diff':>8s} {'| Separable?':>12s}")
print("-" * 120)

best_features = []
for fname in feature_names:
    a_vals = [f[fname] for f in a_group if f[fname] is not None]
    d_vals = [f[fname] for f in d_group if f[fname] is not None]
    if len(a_vals) < 5 or len(d_vals) < 5: continue
    
    a_avg = np.mean(a_vals); a_med = np.median(a_vals); a_std = np.std(a_vals)
    d_avg = np.mean(d_vals); d_med = np.median(d_vals); d_std = np.std(d_vals)
    diff = a_avg - d_avg
    pooled_std = np.sqrt((a_std**2 + d_std**2) / 2)
    cohens_d = abs(diff) / pooled_std if pooled_std > 0 else 0
    
    separable = "***" if cohens_d > 0.8 else ("**" if cohens_d > 0.5 else ("*" if cohens_d > 0.3 else "-"))
    
    print(f"  {fname:>18s} {a_avg:>+8.3f} {a_med:>+7.3f} {a_std:>7.3f} "
          f"{d_avg:>+8.3f} {d_med:>+7.3f} {d_std:>7.3f} "
          f"{diff:>+8.3f} {separable:>12s} (d={cohens_d:.2f})")
    
    if cohens_d > 0.3:
        best_features.append((fname, cohens_d, diff, a_avg, d_avg))

# ── Filter Evaluation ──
print("\n" + "=" * 120)
print("Phase 2: Filter Evaluation (D-removal vs A-retention)")
print("=" * 120)

def evaluate_filter(features, filter_fn, label):
    """Apply filter_fn to each trade, return D-removal and A-retention rates."""
    remaining_a = [f for f in a_group if filter_fn(f)]
    remaining_d = [f for f in d_group if filter_fn(f)]
    removed_d = len(d_group) - len(remaining_d)
    kept_a = len(remaining_a)
    
    d_removal_pct = removed_d / len(d_group) * 100 if d_group else 0
    a_retention_pct = kept_a / len(a_group) * 100 if a_group else 0
    ratio = d_removal_pct / (100 - a_retention_pct) if a_retention_pct < 100 else float('inf')
    
    # Simulated P&L: remove D trades that would be blocked
    all_remaining = [f for f in features if filter_fn(f)]
    new_pnl = sum(f["profit_krw"] for f in all_remaining)
    base_pnl = sum(f["profit_krw"] for f in features)
    pnl_improvement = new_pnl - base_pnl
    
    return {
        "label": label, "d_removal": f"{d_removal_pct:.0f}%", "a_retention": f"{a_retention_pct:.0f}%",
        "ratio": f"{ratio:.1f}", "pnl_delta": f"{pnl_improvement:+,d}",
        "removed_d": removed_d, "kept_a": kept_a,
    }

filters = []

# Filter candidates based on best features and domain knowledge
# 1. ADX threshold
for threshold in [15, 18, 20, 22, 25]:
    filters.append(evaluate_filter(features,
        lambda f, t=threshold: f.get("adx") is not None and f["adx"] > t,
        f"ADX > {threshold}"))

# 2. CCI threshold
for threshold in [-150, -120, -100, -80]:
    filters.append(evaluate_filter(features,
        lambda f, t=threshold: f.get("cci") is not None and f["cci"] > t,
        f"CCI > {threshold}"))

# 3. ATR% threshold (lower ATR = better)
for threshold in [2.0, 2.5, 3.0, 3.5, 4.0]:
    filters.append(evaluate_filter(features,
        lambda f, t=threshold: f.get("atr_pct") is not None and f["atr_pct"] < t,
        f"ATR% < {threshold}%"))

# 4. Close vs MA20
for threshold in [0.95, 0.97, 1.00, 1.03]:
    filters.append(evaluate_filter(features,
        lambda f, t=threshold: f.get("close_ma20_ratio") is not None and f["close_ma20_ratio"] > t,
        f"Close/MA20 > {threshold:.2f}"))

# 5. Trend direction
for threshold in [0.45, 0.50, 0.55]:
    filters.append(evaluate_filter(features,
        lambda f, t=threshold: f.get("trend_direction") is not None and f["trend_direction"] > t,
        f"TrendDir > {threshold:.2f}"))

# 6. Trend strength
for threshold in [0.2, 0.3, 0.4]:
    filters.append(evaluate_filter(features,
        lambda f, t=threshold: f.get("trend_strength") is not None and f["trend_strength"] > t,
        f"TrendStr > {threshold:.2f}"))

# 7. Vol ratio
for threshold in [0.5, 0.8, 1.0, 1.2]:
    filters.append(evaluate_filter(features,
        lambda f, t=threshold: f.get("vol_ratio") is not None and f["vol_ratio"] > t,
        f"VolRatio > {threshold:.1f}"))

# 8. Combined filters
# ADX > 20 AND ATR% < 3%
filters.append(evaluate_filter(features,
    lambda f: (f.get("adx") is not None and f["adx"] > 20) and
              (f.get("atr_pct") is not None and f["atr_pct"] < 3.0),
    "ADX>20 & ATR<3%"))

# CCI > -120 AND TrendDir > 0.50
filters.append(evaluate_filter(features,
    lambda f: (f.get("cci") is not None and f["cci"] > -120) and
              (f.get("trend_direction") is not None and f["trend_direction"] > 0.50),
    "CCI>-120 & TrendDir>0.5"))

# Close/MA20 > 0.97 AND VolRatio > 0.8
filters.append(evaluate_filter(features,
    lambda f: (f.get("close_ma20_ratio") is not None and f["close_ma20_ratio"] > 0.97) and
              (f.get("vol_ratio") is not None and f["vol_ratio"] > 0.8),
    "Cl/MA20>0.97 & VolR>0.8"))

# ADX > 18 AND CCI > -120 AND ATR% < 3.5%
filters.append(evaluate_filter(features,
    lambda f: (f.get("adx") is not None and f["adx"] > 18) and
              (f.get("cci") is not None and f["cci"] > -120) and
              (f.get("atr_pct") is not None and f["atr_pct"] < 3.5),
    "ADX>18,CCI>-120,ATR<3.5%"))

# Sort by ratio (higher = better discrimination)
filters.sort(key=lambda x: float(x["ratio"]) if x["ratio"] != "inf" else 999, reverse=True)

print(f"{'Filter':>30s} {'D_removed':>10s} {'A_kept':>10s} {'Ratio':>7s} {'PNL_improve':>12s} {'RemovedD':>8s} {'KeptA':>5s}")
print("-" * 120)
for flt in filters[:15]:
    print(f"  {flt['label']:>28s} {flt['d_removal']:>10s} {flt['a_retention']:>10s} "
          f"{flt['ratio']:>7s} {flt['pnl_delta']:>12s} {flt['removed_d']:>8d} {flt['kept_a']:>5d}")

# ── Best filter detail ──
best = filters[0]
print(f"\n--- Best Filter: {best['label']} ---")
print(f"  D removed: {best['removed_d']}/{len(d_group)} (D->{len(d_group)-best['removed_d']})")
print(f"  A kept: {best['kept_a']}/{len(a_group)}")
print(f"  Simulated P&L improvement: {best['pnl_delta']}")

# Save features CSV
csv_path = Path("reports/entry_features.csv")
csv_path.parent.mkdir(exist_ok=True)
with open(csv_path, "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(features[0].keys()))
    w.writeheader()
    w.writerows(features)
print(f"\nFeatures saved: {csv_path}")

print(f"\nTotal: {time.time()-t0:.0f}s")
