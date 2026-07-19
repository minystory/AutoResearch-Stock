"""Phase 1-5: 78건 MFE/MAE 진단 + Exit별 MFE Capture + 손실 유형 분류"""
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

# ── Data ──
t0 = time.time()
print(f"Fetching {len(CODES)} stocks...", flush=True)
prices, universe = fetch_historical_prices(CODES, START, END)
print(f"Fetched in {time.time()-t0:.1f}s", flush=True)

t1 = time.time()
print("Running REG+SL=2%...", flush=True)
out = run_backtest(prices, universe, use_regime_entry=True, sl_override=0.02)
print(f"Backtest: {out.summary.total_trades} trades [{time.time()-t1:.0f}s]", flush=True)

trades = out.trades
N = len(trades)

# ── Helpers ──
def get_regime_at_entry(code: str, entry_date: date) -> str:
    df = prices.get(code)
    if df is None: return "?"
    cutoff = df.loc[df.index <= pd.Timestamp(entry_date)]
    if len(cutoff) < 60: return "N/A"
    return classify_regime(MarketState(cutoff))

def price_delta(code: str, entry_date: date, entry_price: int, offset_days: int) -> float | None:
    df = prices.get(code)
    if df is None: return None
    ts = pd.Timestamp(entry_date)
    if ts not in df.index: return None
    idx = df.index.get_loc(ts)
    target = idx + offset_days
    if target >= len(df): return None
    p = float(df["close"].iloc[target])
    return round((p / entry_price - 1.0) * 100, 2)

def mfe_at_day(code: str, entry_date: date, entry_price: int, day: int) -> float | None:
    df = prices.get(code)
    if df is None: return None
    ts = pd.Timestamp(entry_date)
    if ts not in df.index: return None
    idx = df.index.get_loc(ts)
    end = min(idx + day, len(df) - 1)
    if end <= idx: return None
    highest = float(df["high"].iloc[idx:end+1].max())
    return round((highest / entry_price - 1.0) * 100, 2)

# ── Enrich all trades ──
rows = []
for t in trades:
    regime = get_regime_at_entry(t.code, t.entry_date)
    mfe_abs = abs(t.mfe_pct) if t.mfe_pct != 0 else 0.0
    mae_abs = abs(t.mae_pct) if t.mae_pct != 0 else 0.0
    rows.append({
        "code": t.code,
        "entry_date": str(t.entry_date),
        "exit_date": str(t.exit_date),
        "regime": regime,
        "entry_price": t.entry_price,
        "exit_price": t.exit_price,
        "exit_reason": t.exit_reason.value,
        "return_pct": t.return_pct,
        "mfe_pct": t.mfe_pct,
        "mae_pct": t.mae_pct,
        "mae_abs": round(mae_abs, 2),
        "profit_krw": t.profit_krw,
        "hold_days": (t.exit_date - t.entry_date).days,
        "ret_1d": price_delta(t.code, t.entry_date, t.entry_price, 1),
        "ret_3d": price_delta(t.code, t.entry_date, t.entry_price, 3),
        "ret_5d": price_delta(t.code, t.entry_date, t.entry_price, 5),
        "ret_10d": price_delta(t.code, t.entry_date, t.entry_price, 10),
        "mfe_1d": mfe_at_day(t.code, t.entry_date, t.entry_price, 1),
        "mfe_3d": mfe_at_day(t.code, t.entry_date, t.entry_price, 3),
        "mfe_5d": mfe_at_day(t.code, t.entry_date, t.entry_price, 5),
    })

def fmt(x: float | None, width: int = 6) -> str:
    if x is None: return f"{'N/A':>{width}s}"
    return f"{x:>{width}.1f}%" if "MFE" in str(width) or width <= 6 else f"{x:>+{width-1}.1f}%"

# ══════════════════════════════════════════════════════════════════════
# Phase 1: 전체 거래 테이블 (출력 생략 - CSV로 저장)
# ══════════════════════════════════════════════════════════════════════
print(f"\nPhase 1: {N} trades enriched. Writing CSV...", flush=True)
import csv as _csv
csv_path = Path("reports/diagnose_trades.csv")
csv_path.parent.mkdir(exist_ok=True)
with open(csv_path, "w", newline="") as f:
    w = _csv.DictWriter(f, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
print(f"Saved: {csv_path}")

# ══════════════════════════════════════════════════════════════════════
# Phase 2: 국면별 성능 분리 (+ Median, StdDev)
# ══════════════════════════════════════════════════════════════════════
print("\n" + "=" * 120)
print("Phase 2: 국면별 성능 분리")
print("=" * 120)

regime_groups: dict[str, list[dict]] = defaultdict(list)
for r in rows:
    regime_groups[r["regime"]].append(r)

print(f"{'Regime':>12s} {'N':>4s} {'Win%':>5s} "
      f"{'RetAvg':>7s} {'RetMed':>7s} {'RetStd':>7s} "
      f"{'MFEAvg':>7s} {'MAEAvg':>7s} "
      f"{'SL':>3s} {'TP':>3s} {'TE':>3s} {'Expect':>7s} {'Hold':>5s} {'Profit':>10s}")
print("-" * 120)

for regime_name in ["RANGE", "BULLISH", "TRANSITION", "BEARISH"]:
    grp = regime_groups.get(regime_name, [])
    if not grp: continue
    n = len(grp)
    rets = [r["return_pct"] for r in grp]
    wins = sum(1 for r in grp if r["profit_krw"] > 0)
    win_pct = wins / n * 100
    win_rets = [r["return_pct"] for r in grp if r["profit_krw"] > 0]
    loss_rets = [r["return_pct"] for r in grp if r["profit_krw"] <= 0]
    avg_win = np.mean(win_rets) if win_rets else 0
    avg_loss = np.mean(loss_rets) if loss_rets else 0
    expect = (win_pct/100 * avg_win + (1-win_pct/100) * avg_loss)

    print(f"  {regime_name:>10s} {n:>4d} {win_pct:>4.0f}% "
          f"{np.mean(rets):>+6.2f}% {np.median(rets):>+6.2f}% {np.std(rets):>6.2f}% "
          f"{np.mean([r['mfe_pct'] for r in grp]):>+6.2f}% "
          f"{np.mean([r['mae_pct'] for r in grp]):>+6.2f}% "
          f"{sum(1 for r in grp if r['exit_reason']=='stop_loss'):>3d} "
          f"{sum(1 for r in grp if r['exit_reason']=='take_profit'):>3d} "
          f"{sum(1 for r in grp if r['exit_reason']=='trend_exhaust'):>3d} "
          f"{expect:>+6.2f}% "
          f"{np.mean([r['hold_days'] for r in grp]):>4.1f}d "
          f"{sum(r['profit_krw'] for r in grp):>+10,d}")

# ══════════════════════════════════════════════════════════════════════
# Phase 3: MFE/MAE 4분면 (abs(MAE) 사용)
# ══════════════════════════════════════════════════════════════════════
print("\n" + "=" * 120)
print("Phase 3: MFE/MAE 4분면 분류 (MFE vs abs(MAE))")
print("=" * 120)

valid = [r for r in rows if r["mfe_pct"] != 0 and r["mae_pct"] != 0]
mfe_med = np.median([r["mfe_pct"] for r in valid])
mae_abs_med = np.median([r["mae_abs"] for r in valid])
print(f"MFE median: {mfe_med:+.2f}%  |  abs(MAE) median: {mae_abs_med:.2f}%")
print(f"  -> MFE_high = MFE > {mfe_med:+.2f}%")
print(f"  -> MAE_high = abs(MAE) > {mae_abs_med:.2f}% (= worse MAE)")

quads = {"A (good entry)": [], "B (exit problem)": [], "C (no opportunity)": [], "D (bad entry)": []}
for r in rows:
    if r["mfe_pct"] == 0 or r["mae_pct"] == 0:
        quads["D (bad entry)"].append(r); continue
    mfe_hi = r["mfe_pct"] > mfe_med
    mae_hi = r["mae_abs"] > mae_abs_med  # worse adverse excursion
    if mfe_hi and not mae_hi:
        quads["A (good entry)"].append(r)
    elif mfe_hi and mae_hi:
        quads["B (exit problem)"].append(r)
    elif not mfe_hi and not mae_hi:
        quads["C (no opportunity)"].append(r)
    else:
        quads["D (bad entry)"].append(r)

print(f"\n{'Quadrant':>22s} {'N':>4s} {'Win%':>5s} "
      f"{'RetAvg':>7s} {'RetMed':>7s} {'MFEAvg':>7s} {'MAEAvg':>7s} {'Hold':>5s} "
      f"{'SL':>3s} {'TP':>3s} {'TE':>3s} {'Desc':>35s}")
print("-" * 120)

desc = {
    "A (good entry)": "MFE high, MAE low -> good entry, manage vol",
    "B (exit problem)": "MFE high, MAE high -> profit capture issue",
    "C (no opportunity)": "MFE low, MAE low -> entry filter problem",
    "D (bad entry)": "MFE low, MAE high -> wrong entry + vol",
}
for qname in ["A (good entry)", "B (exit problem)", "C (no opportunity)", "D (bad entry)"]:
    grp = quads[qname]
    if not grp: continue
    n = len(grp)
    rets = [r["return_pct"] for r in grp]
    wins = sum(1 for r in grp if r["profit_krw"] > 0)
    print(f"  {qname:>20s} {n:>4d} {wins/n*100:>4.0f}% "
          f"{np.mean(rets):>+6.2f}% {np.median(rets):>+6.2f}% "
          f"{np.mean([r['mfe_pct'] for r in grp]):>+6.2f}% "
          f"{np.mean([r['mae_pct'] for r in grp]):>+6.2f}% "
          f"{np.mean([r['hold_days'] for r in grp]):>4.1f}d "
          f"{sum(1 for r in grp if r['exit_reason']=='stop_loss'):>3d} "
          f"{sum(1 for r in grp if r['exit_reason']=='take_profit'):>3d} "
          f"{sum(1 for r in grp if r['exit_reason']=='trend_exhaust'):>3d} "
          f"{desc[qname]:>35s}")

# ── Quadrant C 내부 분석: Regime 분포 ──
c_grp = quads["C (no opportunity)"]
print(f"\n--- Quadrant C 상세: Regime 분포 ---")
c_regime = defaultdict(list)
for r in c_grp:
    c_regime[r["regime"]].append(r["return_pct"])
for reg in sorted(c_regime, key=lambda x: -len(c_regime[x])):
    rets = c_regime[reg]
    print(f"  {reg:>12s}: {len(rets):>3d} trades, RetAvg={np.mean(rets):+.2f}%, RetMed={np.median(rets):+.2f}%")

# ══════════════════════════════════════════════════════════════════════
# Phase 4: Exit Reason별 Expectancy + MFE Capture Ratio
# ══════════════════════════════════════════════════════════════════════
print("\n" + "=" * 120)
print("Phase 4: Exit Reason별 Expectancy + MFE Capture Ratio")
print("=" * 120)

exit_groups: dict[str, list[dict]] = defaultdict(list)
for r in rows:
    exit_groups[r["exit_reason"]].append(r)

print(f"{'Exit':>14s} {'N':>4s} {'Win%':>5s} "
      f"{'RetAvg':>7s} {'MFEAvg':>7s} {'MAEAvg':>7s} "
      f"{'Capture%':>8s} {'Hold':>5s} {'Profit':>10s}")
print("-" * 120)

for reason in ["take_profit", "stop_loss", "trend_exhaust", "time_stop"]:
    grp = exit_groups.get(reason, [])
    if not grp: continue
    n = len(grp)
    rets = [r["return_pct"] for r in grp]
    wins = sum(1 for r in grp if r["profit_krw"] > 0)
    avg_mfe = np.mean([r["mfe_pct"] for r in grp if r["mfe_pct"] != 0])

    # MFE Capture Ratio: realized / MFE (for TP and TE only)
    capture_vals = []
    for r in grp:
        if r["mfe_pct"] != 0 and r["mfe_pct"] > 0 and r["return_pct"] > 0:
            capture_vals.append(r["return_pct"] / r["mfe_pct"] * 100)
    cap_str = f"{np.mean(capture_vals):>7.1f}%" if capture_vals else f"{'N/A':>8s}"

    print(f"  {reason:>12s} {n:>4d} {wins/n*100:>4.0f}% "
          f"{np.mean(rets):>+6.2f}% {avg_mfe:>+6.2f}% "
          f"{np.mean([r['mae_pct'] for r in grp]):>+6.2f}% "
          f"{cap_str:>8s} "
          f"{np.mean([r['hold_days'] for r in grp]):>4.1f}d "
          f"{sum(r['profit_krw'] for r in grp):>+10,d}")

# ── SL 상세: MFE before failure ──
sl_grp = exit_groups.get("stop_loss", [])
print(f"\n--- SL 상세 ({len(sl_grp)}건) ---")
if sl_grp:
    sl_mfe_vals = [r["mfe_pct"] for r in sl_grp if r["mfe_pct"] != 0]
    print(f"  MFE before SL: avg={np.mean(sl_mfe_vals):+.2f}%, med={np.median(sl_mfe_vals):+.2f}%")
    sl_never_positive = [r for r in sl_grp if r["mfe_pct"] <= 0]
    print(f"  Never positive (MFE<=0): {len(sl_never_positive)}/{len(sl_grp)}")
    sl_had_upside = [r for r in sl_grp if r["mfe_pct"] >= 2.0]
    print(f"  Had MFE>=2% but still SL'd: {len(sl_had_upside)}건")
    if sl_had_upside:
        for r in sl_had_upside[:5]:
            print(f"    {r['code']} {r['entry_date']} MFE={r['mfe_pct']:+.1f}% -> SL Ret={r['return_pct']:+.1f}%")

# ══════════════════════════════════════════════════════════════════════
# Phase 5: 손실 유형 분류 (개선된 판정 기준)
# ══════════════════════════════════════════════════════════════════════
print("\n" + "=" * 120)
print("Phase 5: 손실 유형 분류")
print("=" * 120)

# 모든 거래를 4가지 유형으로 분류
type1_immediate_failure = []  # ret_1d<0 AND ret_3d<0 AND MFE<1% -> entry failure
type2_delayed_recovery = []   # ret_1d<0 AND ret_3d<0 AND MFE>=1% AND final return>0 -> survived
type3_early_winner_reversal = []  # MFE>=3% AND (ret_1d>0 or ret_3d>0) AND final return<0 -> exit failure
type4_winner_captured = []    # MFE>0 AND final return>0 -> normal win
type5_other = []               # doesn't fit above

for r in rows:
    ret1 = r["ret_1d"]
    ret3 = r["ret_3d"]
    mfe = r["mfe_pct"]
    final = r["return_pct"]
    is_win = r["profit_krw"] > 0

    if ret1 is not None and ret3 is not None and ret1 < 0 and ret3 < 0:
        if mfe < 1.0:
            type1_immediate_failure.append(r)
        elif is_win:
            type2_delayed_recovery.append(r)
        else:
            type5_other.append(r)
    elif mfe >= 3.0 and (ret1 is not None and ret1 > 0 or ret3 is not None and ret3 > 0) and not is_win:
        type3_early_winner_reversal.append(r)
    elif mfe > 0 and is_win:
        type4_winner_captured.append(r)
    else:
        type5_other.append(r)

types = [
    ("Type 1: Immediate Failure", type1_immediate_failure, "ret_1d<0, ret_3d<0, MFE<1% -> entry problem"),
    ("Type 2: Delayed Recovery", type2_delayed_recovery, "ret_1d<0, ret_3d<0, MFE>=1%, final win -> survived ok"),
    ("Type 3: Winner->Reversal", type3_early_winner_reversal, "MFE>=3%, early positive, final loss -> exit problem"),
    ("Type 4: Winner Captured", type4_winner_captured, "MFE>0, final win -> functioning normally"),
    ("Type 5: Other/Ungrouped", type5_other, "doesn't fit clean categories"),
]

print(f"{'Type':>30s} {'N':>4s} {'Win%':>5s} "
      f"{'RetAvg':>7s} {'MFEAvg':>7s} {'MAEAvg':>7s} {'Hold':>5s} {'Desc':>50s}")
print("-" * 120)
for tname, tgrp, tdesc in types:
    if not tgrp: continue
    n = len(tgrp)
    rets = [r["return_pct"] for r in tgrp]
    wins = sum(1 for r in tgrp if r["profit_krw"] > 0)
    print(f"  {tname:>28s} {n:>4d} {wins/n*100:>4.0f}% "
          f"{np.mean(rets):>+6.2f}% "
          f"{np.mean([r['mfe_pct'] for r in tgrp]):>+6.2f}% "
          f"{np.mean([r['mae_pct'] for r in tgrp]):>+6.2f}% "
          f"{np.mean([r['hold_days'] for r in tgrp]):>4.1f}d "
          f"{tdesc:>50s}")

# Type 1 내부 분석
if type1_immediate_failure:
    print(f"\n--- Type 1 상세: 즉시 실패 {len(type1_immediate_failure)}건 ---")
    t1_regime = defaultdict(list)
    for r in type1_immediate_failure:
        t1_regime[r["regime"]].append(r)
    for reg in sorted(t1_regime, key=lambda x: -len(t1_regime[x])):
        grp = t1_regime[reg]
        print(f"  {reg:>12s}: {len(grp):>3d} trades, RetAvg={np.mean([r['return_pct'] for r in grp]):+.2f}%, "
              f"MAE={np.mean([r['mae_pct'] for r in grp]):+.1f}%")

# Type 3 내부 분석
if type3_early_winner_reversal:
    print(f"\n--- Type 3 상세: 조기 수익 후 반전 {len(type3_early_winner_reversal)}건 ---")
    for r in type3_early_winner_reversal:
        print(f"  {r['code']} {r['entry_date']} MFE={r['mfe_pct']:+.1f}% -> Ret={r['return_pct']:+.1f}% "
              f"({r['exit_reason']}) 1d={r['ret_1d']}% 3d={r['ret_3d']}%")

# 종목별 성과
print(f"\n--- 종목별 성과 ---")
stock_pnl: dict[str, list] = defaultdict(list)
for r in rows:
    stock_pnl[r["code"]].append(r)
for code in sorted(stock_pnl):
    grp = stock_pnl[code]
    rets = [r["profit_krw"] for r in grp]
    print(f"  {code}: {len(grp):>3d}t, Profit={sum(rets):>+9,d}, Win={sum(1 for r in grp if r['profit_krw']>0)/len(grp)*100:.0f}%, "
          f"MFE={np.mean([r['mfe_pct'] for r in grp]):+.1f}%, MAE={np.mean([r['mae_pct'] for r in grp]):+.1f}%")

print(f"\nTotal: {time.time()-t0:.0f}s")
