#!/usr/bin/env python
"""
Parameter grid optimization for CCI(9) Swing strategy.
Uses configurable run_backtest parameters directly — no monkey-patching.

Usage:
    python scripts/optimize_params.py --stocks 10 --top 5
"""
from __future__ import annotations

import asyncio, logging, sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("opt")

from src.backtest.engine import CostModel, run_backtest
from src.backtest.walk_forward import compute_extended_metrics
from scripts.run_real_backtest import DEFAULT_CODES, fetch_historical_prices

PARAM_GRID = {
    "cci_period": [5, 9, 14, 20],
    "sl_pct": [0.03, 0.05, 0.07, 0.10],
    "tp_pct": [0.05, 0.07, 0.10, 0.15],
    "hold_limit": [10, 15, 20, 30],
}


async def main(
    codes: list[str],
    capital: int = 10_000_000,
    start_date: date = date(2023, 1, 1),
    end_date: date = date(2024, 12, 31),
    top_n: int = 10,
) -> int:
    logger.info("Fetching data...")
    prices, universe = fetch_historical_prices(codes, start_date, end_date)

    total = 1
    for v in PARAM_GRID.values():
        total *= len(v)
    logger.info("Grid: %d combinations", total)

    results = []
    count = 0
    for cci in PARAM_GRID["cci_period"]:
        for sl in PARAM_GRID["sl_pct"]:
            for tp in PARAM_GRID["tp_pct"]:
                for hd in PARAM_GRID["hold_limit"]:
                    count += 1
                    output = run_backtest(prices, universe, capital=capital,
                                          cci_period=cci, sl_pct=sl, tp_pct=tp, hold_limit=hd)
                    s = output.summary
                    ext = compute_extended_metrics(
                        [float(v) for v in output.equity_curve["equity"].values],
                        output.trades,
                    )
                    results.append({
                        "cci_period": cci, "sl_pct": sl, "tp_pct": tp, "hold_limit": hd,
                        "net_return": s.net_return_pct, "sharpe": s.sharpe_ratio,
                        "sortino": ext.sortino_ratio, "mdd": s.max_drawdown_pct,
                        "trades": s.total_trades, "hit_ratio": s.hit_ratio_pct,
                    })
                    if count % 16 == 0:
                        logger.info("Progress: %d/%d", count, total)

    df = pd.DataFrame(results).sort_values("sortino", ascending=False)
    logger.info("=" * 60)
    logger.info("TOP %d (by Sortino)", top_n)
    logger.info("=" * 60)
    print(df.head(top_n).to_string(index=False))

    best = df.iloc[0]
    logger.info("BEST: CCI=%d SL=%.0f%% TP=%.0f%% Hold=%dd | Net=%+.2f%% Sortino=%.2f",
                int(best["cci_period"]), best["sl_pct"]*100, best["tp_pct"]*100,
                int(best["hold_limit"]), best["net_return"], best["sortino"])
    return 0


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--stocks", type=int, default=10)
    p.add_argument("--top", type=int, default=10)
    p.add_argument("--start", type=str, default="2023-01-01")
    p.add_argument("--end", type=str, default="2024-12-31")
    args = p.parse_args()
    sys.exit(asyncio.run(main(
        codes=DEFAULT_CODES[:args.stocks],
        start_date=date.fromisoformat(args.start),
        end_date=date.fromisoformat(args.end),
        top_n=args.top,
    )))
