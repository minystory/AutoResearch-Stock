"""실험 1~3, 6: Regime Entry 거래 전건 분석 + SL 경로 비교 + 회복 분석 + 시간 감쇠.

사용법:
    python scripts/analyze_trades.py [--stocks 2]
"""
from __future__ import annotations
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import logging
logging.basicConfig(level=logging.WARNING, force=True)
for name in list(logging.root.manager.loggerDict):
    logging.getLogger(name).setLevel(logging.WARNING)

from datetime import date
import numpy as np
import pandas as pd

from src.backtest.engine import run_backtest
from src.backtest.summary import ExitReason
from src.rule_engine.regime_entry import classify_regime
from src.regime.state import MarketState
from scripts.run_real_backtest import fetch_historical_prices, DEFAULT_CODES

STOCKS = 2
CODES = DEFAULT_CODES[:STOCKS]
START, END = date(2023, 1, 1), date(2024, 12, 31)

print("=" * 90)
print(f"실험 1-3,6: Regime Entry 종합 분석 ({STOCKS} stocks)")
print("=" * 90)

# ── Fetch once ──
t0 = time.time()
print(f"\nFetching data for {CODES}...", flush=True)
prices, universe = fetch_historical_prices(CODES, START, END)
print(f"Fetched in {time.time()-t0:.1f}s", flush=True)

# ── Run backtests for all SL levels (for experiment 2) ──
SL_LEVELS = [0.02, 0.03, 0.05, 0.07, 0.10]
all_results = {}
for sl in SL_LEVELS:
    t1 = time.time()
    print(f"  SL={sl*100:.0f}% ...", end=" ", flush=True)
    out = run_backtest(prices, universe, use_regime_entry=True, sl_override=sl)
    all_results[sl] = out
    print(f"{out.summary.total_trades} trades [{time.time()-t1:.0f}s]", flush=True)

# ── 공통 데이터 준비 ──
ref = all_results[0.02]  # reference SL for analysis
ref_trades = ref.trades

# ── Helper: get regime label for entry ──
def get_regime(code: str, entry_date: date) -> str:
    df = prices.get(code)
    if df is None:
        return "?"
    cutoff = df.loc[df.index <= pd.Timestamp(entry_date)]
    if len(cutoff) < 60:
        return "N/A"
    state = MarketState(cutoff)
    return classify_regime(state)

# ── Helper: price at offset from entry ──
def price_at(code: str, entry_date: date, offset_days: int) -> float | None:
    df = prices.get(code)
    if df is None:
        return None
    ts = pd.Timestamp(entry_date)
    if ts not in df.index:
        return None
    idx = df.index.get_loc(ts)
    target = idx + offset_days
    if 0 <= target < len(df):
        return float(df["close"].iloc[target])
    return None

# ── Helper: MFE up to day N after entry ──
def mfe_up_to(code: str, entry_date: date, entry_price: int, max_days: int) -> float:
    df = prices.get(code)
    if df is None:
        return 0.0
    ts = pd.Timestamp(entry_date)
    if ts not in df.index:
        return 0.0
    idx = df.index.get_loc(ts)
    end_idx = min(idx + max_days, len(df) - 1)
    if end_idx <= idx:
        return 0.0
    post = df.iloc[idx:end_idx+1]
    if len(post) == 0:
        return 0.0
    highest = float(post["high"].max())
    return round((highest / entry_price - 1.0) * 100, 2)

# ══════════════════════════════════════════════════════════════════════
# 실험 1: Regime Entry 22건 전체 분석
# ══════════════════════════════════════════════════════════════════════
print("\n" + "=" * 90)
print("실험 1: Regime Entry 거래 전건 분석 (SL=2%)")
print("=" * 90)
print(f"{'#':>3s} {'Code':>8s} {'Entry':>10s} {'Regime':>10s} {'Type':>10s} "
      f"{'Entry':>7s} {'MFE%':>6s} {'MAE%':>6s} {'Ret%':>6s} "
      f"{'Exit':>12s} {'Days':>4s} {'Profit':>9s}")
print("-" * 90)

sl_trades = []
te_trades = []
for i, t in enumerate(ref_trades, 1):
    regime = get_regime(t.code, t.entry_date)
    is_sl = t.exit_reason == ExitReason.STOP_LOSS
    bucket = sl_trades if is_sl else te_trades
    bucket.append((i, t, regime))
    print(f"{i:>3d} {t.code:>8s} {t.entry_date} {regime:>10s} {'SL' if is_sl else 'TE':>10s} "
          f"{t.entry_price:>7,d} {t.mfe_pct:>+5.1f}% {t.mae_pct:>+5.1f}% "
          f"{t.return_pct:>+5.1f}% "
          f"{t.exit_reason.value:>12s} {(t.exit_date - t.entry_date).days:>4d} "
          f"{t.profit_krw:>+9,d}")

# ── 집계 ──
print(f"\n--- 요약 ---")
print(f"전체: {len(ref_trades)} trades, 승률 {ref.summary.hit_ratio_pct:.0f}%, "
      f"Net {ref.summary.net_return_pct:+.2f}%, Sharpe {ref.summary.sharpe_ratio:.2f}")
print(f"SL:    {len(sl_trades)} trades, "
      f"avg Ret={np.mean([t.return_pct for _,t,_ in sl_trades]):+.2f}%, "
      f"avg MFE={np.mean([t.mfe_pct for _,t,_ in sl_trades]):+.2f}%")
print(f"TE:    {len(te_trades)} trades, "
      f"avg Ret={np.mean([t.return_pct for _,t,_ in te_trades]):+.2f}%, "
      f"avg MFE={np.mean([t.mfe_pct for _,t,_ in te_trades]):+.2f}%")

# Regime별 분류
from collections import Counter
regime_counts: dict[str, int] = {}
regime_returns: dict[str, list[float]] = {}
for t in ref_trades:
    r = get_regime(t.code, t.entry_date)
    regime_counts[r] = regime_counts.get(r, 0) + 1
    regime_returns.setdefault(r, []).append(t.return_pct)

print(f"\n--- Regime별 ---")
for r in sorted(regime_counts):
    rets = regime_returns[r]
    print(f"  {r:>12s}: {regime_counts[r]:>3d} trades, "
          f"avg Ret={np.mean(rets):+.2f}%, hit={sum(1 for x in rets if x>0)/len(rets)*100:.0f}%")

# ══════════════════════════════════════════════════════════════════════
# 실험 2: SL별 동일 거래 ID 비교
# ══════════════════════════════════════════════════════════════════════
print("\n" + "=" * 90)
print("실험 2: SL별 동일 거래 경로 비교")
print("=" * 90)

# Build lookup: (code, entry_date) → (trade, regime) for each SL
entry_map: dict[tuple[str, date], dict[float, float]] = {}  # (code, date) → {sl: return_pct}
exit_map: dict[tuple[str, date], dict[float, str]] = {}
for sl in SL_LEVELS:
    for t in all_results[sl].trades:
        key = (t.code, t.entry_date)
        entry_map.setdefault(key, {})[sl] = t.return_pct
        exit_map.setdefault(key, {})[sl] = t.exit_reason.value

# Focus on trades that existed in SL=2% (reference)
print(f"\n{'#':>3s} {'Code':>8s} {'Entry':>10s} {'SL2%':>8s} {'SL3%':>8s} {'SL5%':>8s} {'SL7%':>8s} {'SL10%':>8s}  {'Verdict':>10s}")
print("-" * 90)

case_a = 0  # wider SL also loses (SL=2% good)
case_b = 0  # wider SL recovers (SL=2% too tight)
for i, t in enumerate(ref_trades, 1):
    key = (t.code, t.entry_date)
    rets = entry_map.get(key, {})
    exits = exit_map.get(key, {})
    
    ret2 = t.return_pct
    ret5 = rets.get(0.05)
    ret7 = rets.get(0.07)
    
    # Determine case
    label = ""
    if t.exit_reason == ExitReason.STOP_LOSS:
        if ret5 is not None:
            if ret5 <= ret2:  # wider SL loses more → case A
                case_a += 1
                label = "CASE A"  # OK (wider SL loses more)
            else:  # wider SL recovers → case B
                case_b += 1
                label = "CASE B"  # BAD (SL=2% too tight)
    
    vals = [f"{rets.get(sl, float('nan')):+6.2f}%" for sl in SL_LEVELS]
    print(f"{i:>3d} {t.code:>8s} {t.entry_date} " + " ".join(vals) + f"  {label}")

print(f"\n케이스 A (지속하락, SL=2% 유리): {case_a}건")
print(f"케이스 B (반등,     SL=2% 불리): {case_b}건")

# ══════════════════════════════════════════════════════════════════════
# 실험 3: SL 후 +30일 회복 분석
# ══════════════════════════════════════════════════════════════════════
print("\n" + "=" * 90)
print("실험 3: SL 후 가격 회복 분석 (SL=2%에서 손절된 거래)")
print("=" * 90)

offsets = [1, 3, 5, 10, 20, 30]
header = f"{'#':>3s} {'Code':>8s} {'Entry':>10s} {'Entry':>7s} {'Exit':>8s}"
for d in offsets:
    header += f" {'+'+str(d)+'d':>7s}"
print(header)
print("-" * 90)

recovery_count = 0
for i, t, regime in sl_trades:
    entry_p = t.entry_price
    exit_p = t.exit_price
    vals = []
    recovered = False
    for d in offsets:
        p = price_at(t.code, t.entry_date, d)
        if p is not None:
            vals.append(f"{int(p):>+7,d}")
            if not recovered and p >= entry_p:
                recovered = True
        else:
            vals.append(f"{'N/A':>7s}")
    if recovered:
        recovery_count += 1
    print(f"{i:>3d} {t.code:>8s} {t.entry_date} {entry_p:>7,d} {exit_p:>8,d} " + " ".join(vals))

print(f"\nEntry price 회복: {recovery_count}/{len(sl_trades)}건")

# ══════════════════════════════════════════════════════════════════════
# 실험 6: 시간 기반 실패 조건 가설 검증
# ══════════════════════════════════════════════════════════════════════
print("\n" + "=" * 90)
print("실험 6: 진입 후 일차별 MFE 분포 -- 시간 감쇠 가설 검증")
print("=" * 90)

days_list = [1, 2, 3, 5, 10]
print(f"{'#':>3s} {'Code':>8s} {'Entry':>10s} {'Win?':>5s} {'Ret%':>6s} "
      + " ".join(f"{'MFE@'+str(d)+'d':>8s}" for d in days_list))
print("-" * 90)

# Track MFE by win/loss
win_mfes = {d: [] for d in days_list}
loss_mfes = {d: [] for d in days_list}

for i, t in enumerate(ref_trades, 1):
    is_win = t.profit_krw > 0
    vals = []
    for d in days_list:
        m = mfe_up_to(t.code, t.entry_date, t.entry_price, d)
        vals.append(f"{m:>+7.2f}%")
        if is_win:
            win_mfes[d].append(m)
        else:
            loss_mfes[d].append(m)
    print(f"{i:>3d} {t.code:>8s} {t.entry_date} {'WIN' if is_win else 'LOSS':>5s} "
          f"{t.return_pct:>+5.1f}% " + " ".join(vals))

print(f"\n--- 승/패별 평균 MFE ---")
print(f"{'Day':>6s} {'Win avg MFE':>11s} {'Loss avg MFE':>11s} {'Delta':>8s}")
for d in days_list:
    w_avg = np.mean(win_mfes[d]) if win_mfes[d] else 0
    l_avg = np.mean(loss_mfes[d]) if loss_mfes[d] else 0
    print(f"  +{d:>2d}d  {w_avg:>+9.2f}%  {l_avg:>+9.2f}%  {w_avg-l_avg:>+7.2f}%")

# Early divergence check: at what day does Win vs Loss MFE clearly separate?
print(f"--- 진입 후 3일 이내 MFE < +1% -> Exit 가설 검증 ---")
for i, t in enumerate(ref_trades, 1):
    is_win = t.profit_krw > 0
    mfe3 = mfe_up_to(t.code, t.entry_date, t.entry_price, 3)
    would_exit = mfe3 < 1.0
    correct = (would_exit and not is_win) or (not would_exit and is_win)
    if would_exit and is_win:
        print(f"  [FP] #{i} {t.code} {t.entry_date} WIN but MFE@3d={mfe3:+.2f}% -> wrong exit")
    elif not would_exit and not is_win:
        print(f"  [FN] #{i} {t.code} {t.entry_date} LOSS but MFE@3d={mfe3:+.2f}% -> should hold")

print(f"\n총 실행 시간: {time.time()-t0:.0f}s")
print("완료.")
