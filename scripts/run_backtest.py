#!/usr/bin/env python
"""
AutoResearchStock — Backtest Runner CLI.

Usage:
    python scripts/run_backtest.py                    # synthetic data demo
    python scripts/run_backtest.py --db               # from PostgreSQL
    python scripts/run_backtest.py --capital 5000000  # custom capital
    python scripts/run_backtest.py --start 2020-01-01 --end 2024-12-31
"""
from __future__ import annotations

import asyncio
import logging
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("run_backtest")

from src.backtest.engine import CostModel, run_backtest  # noqa: E402
from src.backtest.report import generate_report, save_report  # noqa: E402


def generate_synthetic_prices(
    codes: list[str],
    start: date,
    end: date,
    seed: int = 42,
) -> tuple[dict[str, pd.DataFrame], dict[date, list[str]]]:
    """Generate synthetic OHLCV data for testing the backtest pipeline."""
    np.random.seed(seed)
    dates = pd.date_range(start=start, end=end, freq="B")  # business days only
    prices: dict[str, pd.DataFrame] = {}
    universe: dict[date, list[str]] = {d.date(): [] for d in dates}

    for code in codes:
        base = np.random.randint(5000, 500000)
        close = base + np.cumsum(np.random.normal(0.5, 3, len(dates)))
        close = np.maximum(close, base * 0.5)
        high = close + np.abs(np.random.normal(0, close * 0.02, len(dates)))
        low = close - np.abs(np.random.normal(0, close * 0.02, len(dates)))
        volume = np.random.randint(10000, 1000000, len(dates))
        df = pd.DataFrame(
            {"open": close - 1, "high": high, "low": low, "close": close, "volume": volume},
            index=dates,
        )
        prices[code] = df
        for d in dates:
            universe[d.date()].append(code)

    return prices, universe


def select_stocks(n: int = 20) -> list[str]:
    """Return a representative set of Korean stock codes."""
    return [
        "005930", "000660", "035420", "051910", "207940",
        "068270", "035720", "000270", "012330", "018260",
        "028260", "096770", "251270", "036570", "293490",
        "000100", "032830", "086790", "066570", "017670",
    ][:n]


async def main(
    capital: int = 10_000_000,
    start_date: date = date(2023, 1, 1),
    end_date: date = date(2024, 12, 31),
    stocks: int = 20,
    use_db: bool = False,
) -> int:
    logger.info("AutoResearchStock Backtest Runner v0.1")
    logger.info("Capital: %s won | Period: %s ~ %s | Stocks: %d",
                f"{capital:,}", start_date, end_date, stocks)

    if use_db:
        logger.error("Database mode not yet implemented. Use --no-db for synthetic data.")
        return 1

    codes = select_stocks(stocks)
    logger.info("Generating synthetic data for %d stocks...", len(codes))
    prices, universe = generate_synthetic_prices(codes, start_date, end_date)

    logger.info("Running backtest...")
    cost = CostModel()
    output = run_backtest(
        prices=prices,
        universe=universe,
        capital=capital,
        max_positions=5,
        position_size_pct=0.2,
        cost=cost,
    )

    s = output.summary
    logger.info("=" * 50)
    logger.info("BACKTEST RESULTS")
    logger.info("=" * 50)
    logger.info("Net Return : %+.2f%%", s.net_return_pct)
    logger.info("CAGR       : %+.2f%%", s.cagr_pct)
    logger.info("Max DD     : %.2f%%", s.max_drawdown_pct)
    logger.info("Sharpe     : %.2f", s.sharpe_ratio)
    logger.info("Hit Ratio  : %.1f%% (%d trades)", s.hit_ratio_pct, s.total_trades)
    logger.info("Total P&L  : %+d won", s.total_profit_krw)

    if s.total_trades > 0:
        report_path = save_report(
            output, cost, start_date, end_date,
            output_dir="output", strategy_name="CCI(9) Swing Demo",
        )
        logger.info("Report saved: %s", report_path)

    return 0


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="AutoResearchStock Backtest Runner")
    p.add_argument("--capital", type=int, default=10_000_000, help="Starting capital (KRW)")
    p.add_argument("--start", type=str, default="2023-01-01", help="Start date (YYYY-MM-DD)")
    p.add_argument("--end", type=str, default="2024-12-31", help="End date (YYYY-MM-DD)")
    p.add_argument("--stocks", type=int, default=20, help="Number of stocks")
    p.add_argument("--db", action="store_true", help="Use database (default: synthetic data)")

    args = p.parse_args()
    start_d = date.fromisoformat(args.start)
    end_d = date.fromisoformat(args.end)

    exit_code = asyncio.run(main(
        capital=args.capital,
        start_date=start_d,
        end_date=end_d,
        stocks=args.stocks,
        use_db=args.db,
    ))
    sys.exit(exit_code)
