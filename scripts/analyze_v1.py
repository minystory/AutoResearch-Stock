"""V1 정밀 재분석: BE 청산 누락 확인, 일반SL/BE-SL 분리, 4분면 재분류"""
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
from src.backtest.summary import ExitReason
from src.rule_engine.regime_entry import classify_regime
from src.regime.state import MarketState
from scripts.run_real_backtest import fetch_historical_prices, DEFAULT_CODES

CODES = DEFAULT_CODES[:10]
START, END = date(2023, 1, 1), date(2024, 12, 31)

t0 = time.time()
prices, universe = fetch_historical_prices(CODES, START, END)
print(f"Fetched in {time.time()-t0:.1f}s", flush=True)

# Run both
t1 = time.time()
base = run_backtest(prices, universe, use_regime_entry=True, sl_override=0.02)
print(f"Baseline: {base.summary.total_trades}t [{time.time()-t1:.0f}s]", flush=True)

t2 = time.time()
v1 = run_backtest(prices, universe, use_regime_entry=True, sl_override=0.02,
                  profit_protect_mfe=2.0, profit_protect_sl=0.0)
print(f"V1: {v1.summary.total_trades}t [{time.time()-t2:.0f}s]", flush=True)

# ── Match trades by (code, entry_date) ──
base_map = {}
for t in base.trades:
    key = (t.code, str(t.entry_date))
    base_map[key] = t

v1_map = {}
for t in v1.trades:
    key = (t.code, str(t.entry_date))
    v1_map[key] = t

# ── Classify V1 exits ──
def classify_v1_exit(t):
    if t.exit_reason == ExitReason.STOP_LOSS and t.return_pct >= -0.5:
        return "BE_STOP"
    return t.exit_reason.value

# ── Compare ──
print(f"\n{'='*100}")
print(f"V1 정밀 분석: Baseline({len(base.trades)}t) vs V1({len(v1.trades)}t)")
print(f"{'='*100}")

# 1. Trades that changed
changed = []
unchanged = []
new_trades = []

for key in set(list(base_map.keys()) + list(v1_map.keys())):
    bt = base_map.get(key)
    vt = v1_map.get(key)
    if bt and vt:
        if bt.exit_reason != vt.exit_reason or abs(bt.return_pct - vt.return_pct) > 0.01:
            changed.append((bt, vt))
        else:
            unchanged.append((bt, vt))
    elif vt and not bt:
        new_trades.append(vt)

print(f"\n--- Exit Reason 변화 ---")
print(f"  Unchanged: {len(unchanged)}")
print(f"  Changed exit: {len(changed)}")
print(f"  New trades (V1 only): {len(new_trades)}")

if changed:
    print(f"\n  Changed trades ({len(changed)}):")
    for bt, vt in changed:
        delta_ret = vt.return_pct - bt.return_pct
        delta_pnl = vt.profit_krw - bt.profit_krw
        print(f"  {bt.code} {bt.entry_date}: {bt.exit_reason.value}({bt.return_pct:+.1f}%) "
              f"-> {vt.exit_reason.value}({vt.return_pct:+.1f}%) "
              f"MFE={vt.mfe_pct:+.1f}% delta={delta_pnl:+,d}")

# 2. V1 exit breakdown with BE_STOP separation
print(f"\n--- V1 Exit Breakdown ---")
exit_counts = defaultdict(lambda: {"count": 0, "pnl": 0, "rets": []})
for t in v1.trades:
    etype = classify_v1_exit(t)
    exit_counts[etype]["count"] += 1
    exit_counts[etype]["pnl"] += t.profit_krw
    exit_counts[etype]["rets"].append(t.return_pct)

print(f"  {'Exit':>14s} {'Count':>5s} {'AvgRet':>7s} {'TotalPNL':>10s}")
for etype in ["take_profit", "BE_STOP", "stop_loss", "trend_exhaust", "early_fail"]:
    if etype not in exit_counts: continue
    d = exit_counts[etype]
    print(f"  {etype:>12s} {d['count']:>5d} {np.mean(d['rets']):>+6.2f}% {d['pnl']:>+10,d}")

# 3. MFE>=2% 달성했으나 BE 청산 안 된 거래 확인
print(f"\n--- MFE>=2% 달성 거래 중 BE 미보호 ---")
unprotected = []
for t in v1.trades:
    if t.mfe_pct >= 2.0 and t.exit_reason != ExitReason.STOP_LOSS:
        continue  # Not an SL, or already handled
    if t.mfe_pct >= 2.0 and t.return_pct < -0.5:  # Clearly lost money
        unprotected.append(t)

if unprotected:
    for t in unprotected:
        print(f"  {t.code} {t.entry_date} MFE={t.mfe_pct:+.1f}% Ret={t.return_pct:+.1f}% "
              f"Exit={t.exit_reason.value} Profit={t.profit_krw:+,d}")
    print(f"  Total unprotected loss: {sum(t.profit_krw for t in unprotected):+,d}")
else:
    print(f"  None! All MFE>=2% trades are either BE_STOP or positive returns.")

# 4. V1 적용 후 남은 손실 분류
print(f"\n--- V1 적용 후 남은 SL 거래 (일반 SL) ---")
sl_trades = [t for t in v1.trades if classify_v1_exit(t) == "stop_loss"]
print(f"  Count: {len(sl_trades)}")
if sl_trades:
    avg_mfe = np.mean([t.mfe_pct for t in sl_trades])
    avg_mae = np.mean([t.mae_pct for t in sl_trades])
    avg_ret = np.mean([t.return_pct for t in sl_trades])
    print(f"  Avg MFE={avg_mfe:+.1f}% Avg MAE={avg_mae:+.1f}% Avg Ret={avg_ret:+.1f}%")
    print(f"  Total loss: {sum(t.profit_krw for t in sl_trades):+,d}")
    
    # MFE breakdown
    low_mfe = [t for t in sl_trades if t.mfe_pct < 1.0]
    mid_mfe = [t for t in sl_trades if 1.0 <= t.mfe_pct < 2.0]
    print(f"  MFE<1%: {len(low_mfe)}건, MFE 1~2%: {len(mid_mfe)}건")

# 5. V1 이후 4분면 재분류
print(f"\n--- V1 적용 후 4분면 ---")
valid = [t for t in v1.trades if t.mfe_pct != 0 and t.mae_pct != 0]
mfe_med = np.median([t.mfe_pct for t in valid]) if valid else 0
mae_med = np.median([abs(t.mae_pct) for t in valid]) if valid else 0
print(f"  MFE median={mfe_med:+.2f}%  abs(MAE) median={mae_med:.2f}%")

quads = {"A": [], "B": [], "C": [], "D": []}
for t in v1.trades:
    if t.mfe_pct == 0 or t.mae_pct == 0: continue
    mfe_hi = t.mfe_pct > mfe_med
    mae_hi = abs(t.mae_pct) > mae_med
    if mfe_hi and not mae_hi: quads["A"].append(t)
    elif mfe_hi and mae_hi: quads["B"].append(t)
    elif not mfe_hi and not mae_hi: quads["C"].append(t)
    else: quads["D"].append(t)

for q in ["A", "B", "C", "D"]:
    grp = quads[q]
    if not grp: continue
    wins = sum(1 for t in grp if t.profit_krw > 0)
    rets = [t.return_pct for t in grp]
    print(f"  {q}: {len(grp):>3d}t Win={wins/len(grp)*100:.0f}% "
          f"Ret={np.mean(rets):+.2f}% MFE={np.mean([t.mfe_pct for t in grp]):+.1f}% "
          f"MAE={np.mean([t.mae_pct for t in grp]):+.1f}%")

# 6. Compare with baseline quadrants
print(f"\n--- Baseline vs V1 Quadrant 변화 ---")
base_valid = [t for t in base.trades if t.mfe_pct != 0 and t.mae_pct != 0]
bmfe = np.median([t.mfe_pct for t in base_valid])
bmae = np.median([abs(t.mae_pct) for t in base_valid])
bquads = {"A": [], "B": [], "C": [], "D": []}
for t in base.trades:
    if t.mfe_pct == 0 or t.mae_pct == 0: continue
    mfe_hi = t.mfe_pct > bmfe; mae_hi = abs(t.mae_pct) > bmae
    if mfe_hi and not mae_hi: bquads["A"].append(t)
    elif mfe_hi and mae_hi: bquads["B"].append(t)
    elif not mfe_hi and not mae_hi: bquads["C"].append(t)
    else: bquads["D"].append(t)

for q in ["A", "B", "C", "D"]:
    bn = len(bquads[q]); vn = len(quads[q])
    bwin = sum(1 for t in bquads[q] if t.profit_krw > 0) / bn * 100 if bn else 0
    vwin = sum(1 for t in quads[q] if t.profit_krw > 0) / vn * 100 if vn else 0
    print(f"  {q}: {bn}->{vn}t, Win: {bwin:.0f}%->{vwin:.0f}%")

print(f"\nTotal: {time.time()-t0:.0f}s")
