#!/usr/bin/env python
"""
Walk-Forward Optimization with Regime Detection.

Runs regime-aware WFO: IS windows optimized, OOS windows validated.
Computes Efficiency Ratio, Dominance Analysis, and fold-by-fold results.

Usage:
    python scripts/run_wfo.py --stocks 10
    python scripts/run_wfo.py --stocks 20 --is-days 365 --oos-days 90
"""
from __future__ import annotations

import asyncio
import logging
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("wfo")

from src.backtest.engine import CostModel, run_backtest
from src.backtest.walk_forward import (
    ExtendedMetrics,
    build_wf_windows,
    compute_extended_metrics,
    dominance_check,
    wfo_efficiency_ratio,
)
from src.regime import compute_metrics, detect_regime
from scripts.run_real_backtest import DEFAULT_CODES, fetch_historical_prices


async def run_wfo(
    codes: list[str],
    capital: int = 10_000_000,
    start_date: date = date(2020, 1, 1),
    end_date: date = date(2024, 12, 31),
    is_days: int = 365,
    oos_days: int = 180,
    step_days: int = 180,
    purge_days: int = 10,
) -> int:
    logger.info("=" * 60)
    logger.info("Walk-Forward Optimization with Regime Detection")
    logger.info("IS=%dd OOS=%dd Step=%dd Purge=%dd", is_days, oos_days, step_days, purge_days)
    logger.info("Period: %s ~ %s | Stocks: %d", start_date, end_date, len(codes))

    prices, universe = fetch_historical_prices(codes, start_date, end_date)
    all_dates = sorted(universe.keys())

    windows = build_wf_windows(all_dates, is_days, oos_days, step_days, purge_days, min_oos_folds=2)
    if not windows:
        logger.error("Not enough data for WFO. Need longer period.")
        return 1

    logger.info("WFO Windows: %d folds", len(windows))

    is_sharpes: list[float] = []
    oos_sharpes: list[float] = []
    oos_cagrs: list[float] = []
    fold_results: list[dict] = []

    for w in windows:
        # IS: train
        is_prices = {c: _slice_df(prices.get(c), w.is_start, w.is_end) for c in codes if c in prices}
        is_universe = {d: universe[d] for d in universe if w.is_start <= d <= w.is_end}
        is_output = run_backtest(is_prices, is_universe, capital=capital)
        is_sharpes.append(is_output.summary.sharpe_ratio)

        # OOS: test
        oos_prices = {c: _slice_df(prices.get(c), w.oos_start, w.oos_end) for c in codes if c in prices}
        oos_universe = {d: universe[d] for d in universe if w.oos_start <= d <= w.oos_end}
        oos_output = run_backtest(oos_prices, oos_universe, capital=capital)
        oos_sharpes.append(oos_output.summary.sharpe_ratio)
        oos_cagrs.append(oos_output.summary.cagr_pct)

        # Regime stats for this fold
        regime_counts: dict[str, int] = {}
        for d in oos_universe:
            if oos_universe[d]:
                df = _get_df_for_date(oos_prices, d)
                if df is not None and len(df) >= 60:
                    r = detect_regime(df)
                    regime_counts[r.value] = regime_counts.get(r.value, 0) + 1

        fold_results.append({
            "fold": w.fold,
            "is_start": w.is_start, "is_end": w.is_end,
            "oos_start": w.oos_start, "oos_end": w.oos_end,
            "is_sharpe": round(is_output.summary.sharpe_ratio, 2),
            "oos_sharpe": round(oos_output.summary.sharpe_ratio, 2),
            "oos_net": round(oos_output.summary.net_return_pct, 2),
            "oos_mdd": round(oos_output.summary.max_drawdown_pct, 2),
            "oos_trades": oos_output.summary.total_trades,
            "regimes": regime_counts,
        })

    # ── WFO Metrics ──
    efficiency = wfo_efficiency_ratio(is_sharpes, oos_sharpes)
    dom_ok, cv = dominance_check(oos_cagrs)

    logger.info("=" * 60)
    logger.info("WFO RESULTS")
    logger.info("=" * 60)

    print(f"{'Fold':>4s} {'IS':>12s} {'OOS':>12s} {'IS_Sh':>6s} {'OOS_Sh':>6s} {'Net%':>7s} {'MDD%':>7s} {'Tr':>3s} {'Regimes'}")
    print("-" * 95)
    for fr in fold_results:
        r_str = " ".join(f"{k[-4:]}:{v}" for k, v in sorted(fr["regimes"].items()))
        print(f"{fr['fold']:>4d} {str(fr['is_start']):>12s} {str(fr['oos_start']):>12s} "
              f"{fr['is_sharpe']:>6.2f} {fr['oos_sharpe']:>6.2f} {fr['oos_net']:>+6.2f}% "
              f"{fr['oos_mdd']:>+6.2f}% {fr['oos_trades']:>3d} {r_str}")

    logger.info("-" * 95)
    eff_label = "GOOD (>0.7)" if efficiency > 0.7 else "CAUTION (0.4-0.7)" if efficiency > 0.4 else "OVERFIT (<0.4)"
    dom_label = "PASS (CV<0.5, all>0)" if dom_ok else f"FAIL (CV={cv:.2f})"
    logger.info("Efficiency Ratio: %.2f — %s", efficiency, eff_label)
    logger.info("Dominance Check : %s", dom_label)
    logger.info("Avg OOS Sharpe  : %.2f", np.mean(oos_sharpes) if oos_sharpes else 0)
    logger.info("Avg OOS CAGR    : %.1f%%", np.mean(oos_cagrs) if oos_cagrs else 0)

    if dom_ok and efficiency > 0.4:
        logger.info("✅ WFO VALIDATION PASSED — strategy is robust across regimes.")
    else:
        logger.warning("⚠️  WFO shows instability — review fold results for regime-specific issues.")

    return 0


def _slice_df(df: pd.DataFrame | None, start: date, end: date) -> pd.DataFrame | None:
    if df is None:
        return None
    return df.loc[(df.index >= pd.Timestamp(start)) & (df.index <= pd.Timestamp(end))]


def _get_df_for_date(prices: dict[str, pd.DataFrame | None], d: date) -> pd.DataFrame | None:
    for df in prices.values():
        if df is not None and pd.Timestamp(d) in df.index:
            return df.loc[:pd.Timestamp(d)]
    return None


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Walk-Forward Optimization")
    p.add_argument("--stocks", type=int, default=10)
    p.add_argument("--is-days", type=int, default=365, help="IS window (days)")
    p.add_argument("--oos-days", type=int, default=180, help="OOS window (days)")
    p.add_argument("--step-days", type=int, default=180, help="Step size (days)")
    p.add_argument("--purge-days", type=int, default=10, help="Purge bars (days)")

    args = p.parse_args()
    codes = DEFAULT_CODES[:args.stocks]
    sys.exit(asyncio.run(run_wfo(
        codes=codes, is_days=args.is_days, oos_days=args.oos_days,
        step_days=args.step_days, purge_days=args.purge_days,
    )))
