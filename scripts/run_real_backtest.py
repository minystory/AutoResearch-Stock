#!/usr/bin/env python
"""
Real-data backtest: fetch KOSPI data via pykrx and run CCI(9) backtest.

Usage:
    python scripts/run_real_backtest.py
    python scripts/run_real_backtest.py --stocks 30 --start 2023-01-01
    python scripts/run_real_backtest.py --dynamic-universe --top-n 50 --min-cap 500
"""
from __future__ import annotations

import asyncio
import logging
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
load_dotenv(Path(__file__).resolve().parent.parent / ".env")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("real_bt")

from src.backtest.engine import CostModel, run_backtest  # noqa: E402
from src.backtest.report import save_report  # noqa: E402

# Top KOSPI stocks by market cap (representative sample)
DEFAULT_CODES = [
    "005930", "000660", "373220", "207940", "005380",
    "068270", "035420", "051910", "000270", "012330",
    "005490", "028260", "096770", "035720", "018260",
    "105560", "032830", "055550", "086790", "017670",
    "251270", "034730", "066570", "036570", "009150",
    "011170", "000100", "293490", "302440", "003550",
]


def fetch_historical_prices(
    codes: list[str],
    start: date,
    end: date,
) -> tuple[dict[str, pd.DataFrame], dict[date, list[str]]]:
    """Fetch real OHLCV data via pykrx."""
    from pykrx import stock

    dates = pd.date_range(start=start, end=end, freq="B")
    prices: dict[str, pd.DataFrame] = {}
    universe: dict[date, list[str]] = {d.date(): [] for d in dates}
    failed: list[str] = []

    for i, code in enumerate(codes):
        try:
            df = stock.get_market_ohlcv_by_date(
                start.strftime("%Y%m%d"),
                end.strftime("%Y%m%d"),
                code,
            )
            if df is None or df.empty:
                failed.append(code)
                continue

            df.columns = ["open", "high", "low", "close", "volume", "change"]
            df = df[["open", "high", "low", "close", "volume"]]
            df.index = pd.to_datetime(df.index)
            prices[code] = df

            for d in dates:
                if d in df.index:
                    universe[d.date()].append(code)

            logger.info("[%d/%d] %s: %d rows", i + 1, len(codes), code, len(df))
        except Exception as e:
            logger.warning("[%d/%d] %s: failed - %s", i + 1, len(codes), code, e)
            failed.append(code)

    if failed:
        logger.warning("Failed to fetch: %s", failed)
    return prices, universe


async def main(
    codes: list[str],
    capital: int = 10_000_000,
    start_date: date = date(2023, 1, 1),
    end_date: date = date(2024, 12, 31),
    use_dynamic_universe: bool = False,
    top_n: int = 50,
    min_cap: float = 0,
) -> int:
    logger.info("=" * 50)
    logger.info("Real Data Backtest — CCI(9) Swing Strategy")
    logger.info("=" * 50)
    logger.info("Period: %s ~ %s | Stocks: %d | Capital: %s won",
                start_date, end_date, len(codes), f"{capital:,}")

    if use_dynamic_universe:
        from src.collector.universe_manager import UniverseManager
        mgr = UniverseManager()
        logger.info("Building dynamic universe (top=%d, min_cap=%d billion)...", top_n, min_cap)
        codes = await mgr.get_universe(start_date, market="ALL", top_n=top_n)
        logger.info("Dynamic universe: %d stocks selected", len(codes))
        if not codes:
            logger.error("No stocks matched universe criteria")
            return 1

    logger.info("Fetching real market data via pykrx...")
    prices, universe = fetch_historical_prices(codes, start_date, end_date)

    valid = len(prices)
    logger.info("Fetched %d/%d stocks successfully", valid, len(codes))
    if valid == 0:
        logger.error("No data fetched. Check pykrx installation and network.")
        return 1

    logger.info("Running backtest...")
    cost = CostModel()
    output = run_backtest(
        prices=prices, universe=universe, capital=capital,
        max_positions=5, position_size_pct=0.2, cost=cost,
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
    logger.info("Total Fees : %d won", s.total_fees_krw)

    if s.total_trades > 0:
        path = save_report(output, cost, start_date, end_date,
                          output_dir="output", strategy_name="CCI(9) Real KOSPI")
        logger.info("Report saved: %s", path)
    else:
        logger.warning("No trades executed — check entry conditions.")

    return 0


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Real-data KOSPI backtest")
    p.add_argument("--stocks", type=int, default=10, help="Number of stocks (max 30)")
    p.add_argument("--dynamic-universe", action="store_true", help="Auto-select by market cap")
    p.add_argument("--top-n", type=int, default=50, help="Top N by market cap")
    p.add_argument("--min-cap", type=float, default=0, help="Min market cap (billion KRW)")
    p.add_argument("--capital", type=int, default=10_000_000)
    p.add_argument("--start", type=str, default="2023-01-01")
    p.add_argument("--end", type=str, default="2024-12-31")

    args = p.parse_args()
    codes = DEFAULT_CODES[:args.stocks]
    exit_code = asyncio.run(main(
        codes=codes, capital=args.capital,
        start_date=date.fromisoformat(args.start),
        end_date=date.fromisoformat(args.end),
        use_dynamic_universe=args.dynamic_universe,
        top_n=args.top_n,
        min_cap=args.min_cap,
    ))
    sys.exit(exit_code)
