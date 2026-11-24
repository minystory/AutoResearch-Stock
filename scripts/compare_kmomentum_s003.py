"""
Head-to-head OOS comparison: 4 K-momentum strategies vs the S-003 proxy.

Same universe, period split, cost model, sizing and execution rules.
Run:
    python scripts/compare_kmomentum_s003.py --data DIR --tickers LIST.json \
        --out REPORT.md [--wfo-step 180]

The output is a Markdown report plus a JSON sidecar with raw metrics.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import time
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from src.backtest.engine import run_backtest
from src.backtest.summary import BacktestOutput
from src.backtest.walk_forward import build_wf_windows
from src.portfolio.allocation import AllocatorConfig, FixedAllocationPolicy
from src.portfolio.risk import PortfolioRiskManager
from src.regime.state_machine import RegimeStateMachine
from src.research.allocator_validation import count_active_days

DEFAULT_STRATEGIES = ("growth", "vcp", "avwap_pullback", "volume_momentum", "s003", "ensemble")
STRATEGIES = (*DEFAULT_STRATEGIES, "allocator")


def load_cache(cache_dir: str, tickers: list[str] | None) -> dict[str, pd.DataFrame]:
    prices: dict[str, pd.DataFrame] = {}
    for path in sorted(glob.glob(os.path.join(cache_dir, "*.pkl"))):
        code = os.path.splitext(os.path.basename(path))[0]
        if tickers is not None and code not in tickers:
            continue
        df = pd.read_pickle(path)
        # pykrx encodes suspension days as open=high=low=0 with a stale
        # close. They are not tradable bars and would corrupt TR/ATR,
        # RVOL and VCP contractions, so drop them entirely.
        valid = (df[["open", "high", "low"]] > 0).all(axis=1)
        df = df.loc[valid]
        if len(df) >= 60:
            prices[code] = df
    return prices


def trading_days(prices: dict[str, pd.DataFrame]) -> list[date]:
    return sorted({ts.date() for df in prices.values() for ts in df.index})


def equal_weight_buy_hold(
    prices: dict[str, pd.DataFrame], start: date, end: date
) -> tuple[float, int]:
    """Equal-weight buy-and-hold return (%) over the window's starting members.

    Only symbols with a bar on the first trading day of the window are
    included, so mid-window listings do not inflate the benchmark from
    their IPO price.
    """
    window_days = [d for d in trading_days(prices) if start <= d <= end]
    if not window_days:
        return 0.0, 0
    first = pd.Timestamp(window_days[0])
    returns: list[float] = []
    for df in prices.values():
        if first not in df.index:
            continue
        window = df.loc[str(start) : str(end)]
        if len(window) < 2:
            continue
        returns.append(float(window["close"].iloc[-1] / window["close"].iloc[0] - 1.0))
    if not returns:
        return 0.0, 0
    return round(sum(returns) / len(returns) * 100, 1), len(returns)


def make_universe(
    prices: dict[str, pd.DataFrame], days: list[date], start: date, end: date
) -> dict[date, list[str]]:
    """Date -> codes present that day, restricted to [start, end].

    Full price history is kept for every code so indicators are warm at
    the window's first day; only the tradable date range is restricted.
    """
    universe: dict[date, list[str]] = {}
    for day in days:
        if day < start or day > end:
            continue
        ts = pd.Timestamp(day)
        present = [code for code, df in prices.items() if ts in df.index]
        if present:
            universe[day] = present
    return universe


def exposure_pct(out: BacktestOutput, days: list[date], start: date, end: date) -> float:
    """Share of window trading days holding at least one open position."""
    window = [d for d in days if start <= d <= end]
    if not window:
        return 0.0
    held = set()
    for trade in out.trades:
        for day in window:
            if trade.entry_date <= day <= trade.exit_date:
                held.add(day)
    return round(100.0 * len(held) / len(window), 1)


def capital_exposure_pct(
    out: BacktestOutput, days: list[date], start: date, end: date
) -> float:
    """일별 총자산 대비 투자 평가액 비중(%) 평균. invested 기록이 없으면 0.0."""
    window = [d for d in days if start <= d <= end]
    if not window or not out.invested:
        return 0.0
    index_dates = [pd.Timestamp(d).date() for d in out.equity_curve.index]
    if len(index_dates) != len(out.invested):
        return 0.0
    equity_by_date = {
        day: float(value)
        for day, value in zip(index_dates, out.equity_curve["equity"], strict=True)
    }
    invested_by_date = {
        day: float(value) for day, value in zip(index_dates, out.invested, strict=True)
    }
    ratios = [
        invested_by_date[day] / equity_by_date[day] * 100.0
        for day in window
        if day in equity_by_date and equity_by_date[day] > 0
    ]
    return round(sum(ratios) / len(ratios), 2) if ratios else 0.0


def run_strategy(
    prices: dict[str, pd.DataFrame],
    universe: dict[date, list[str]],
    strategy: str,
    days: list[date],
    start: date,
    end: date,
    allocator: AllocatorConfig | None = None,
) -> dict[str, float | int]:
    started = time.time()
    out = run_backtest(
        prices,
        universe,
        strategy=strategy,
        use_kmomentum=True,
        year_tax_table=True,
        allocator=allocator,
    )
    s = out.summary
    elapsed = time.time() - started
    print(
        f"  {strategy:16s} {start}..{end} trades={s.total_trades:3d} "
        f"net={s.net_return_pct:7.2f}% sharpe={s.sharpe_ratio:5.2f} ({elapsed:.0f}s)",
        flush=True,
    )
    return {
        "strategy": strategy,
        "net_return_pct": s.net_return_pct,
        "cagr_pct": s.cagr_pct,
        "max_drawdown_pct": s.max_drawdown_pct,
        "sharpe_ratio": s.sharpe_ratio,
        "profit_factor": s.profit_factor,
        "hit_ratio_pct": s.hit_ratio_pct,
        "total_trades": s.total_trades,
        "avg_hold_days": s.avg_hold_days,
        "exposure_pct": exposure_pct(out, days, start, end),
        "capital_exposure_pct": capital_exposure_pct(out, days, start, end),
    }


def metric_row(label: str, m: dict[str, float | int]) -> str:
    return (
        f"| {label} | {m['net_return_pct']:.1f} | {m['cagr_pct']:.1f} | "
        f"{m['max_drawdown_pct']:.1f} | {m['sharpe_ratio']:.2f} | "
        f"{m['profit_factor']:.2f} | {m['hit_ratio_pct']:.1f} | "
        f"{m['exposure_pct']:.1f} | {m.get('capital_exposure_pct', 0.0):.1f} | "
        f"{m['total_trades']} |"
    )


TABLE_HEADER = [
    "| strategy | net% | CAGR% | MDD% | Sharpe | PF | win% | exposure% | capExpo% | trades |",
    "|---|---|---|---|---|---|---|---|---|---|",
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--tickers", default=None, help="JSON list of ticker codes")
    ap.add_argument("--out", required=True)
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--is-start", default="2021-01-01")
    ap.add_argument("--is-end", default="2023-12-31")
    ap.add_argument("--oos-start", default="2024-01-01")
    ap.add_argument("--oos-end", default="2026-10-31")
    ap.add_argument("--wfo-step", type=int, default=90, help="must not exceed the OOS window")
    ap.add_argument("--wfo-is-days", type=int, default=365)
    ap.add_argument("--wfo-oos-days", type=int, default=90)
    ap.add_argument("--wfo-only", action="store_true", help="skip IS/OOS (use cached rows)")
    ap.add_argument(
        "--strategies", default=",".join(DEFAULT_STRATEGIES), help="comma-separated subset"
    )
    ap.add_argument(
        "--market-file", default=None, help="TIGER 200 (102110) OHLCV pkl for the regime allocator"
    )
    args = ap.parse_args()

    tickers = None
    if args.tickers:
        with open(args.tickers, encoding="utf-8") as fh:
            tickers = json.load(fh)

    prices = load_cache(args.data, tickers)
    days = trading_days(prices)
    print(f"loaded {len(prices)} symbols, {len(days)} trading days", flush=True)

    is_start = date.fromisoformat(args.is_start)
    is_end = date.fromisoformat(args.is_end)
    oos_start = date.fromisoformat(args.oos_start)
    oos_end = date.fromisoformat(args.oos_end)

    is_uni = make_universe(prices, days, is_start, is_end)
    oos_uni = make_universe(prices, days, oos_start, oos_end)
    bench_is, bench_is_n = equal_weight_buy_hold(prices, is_start, is_end)
    bench_oos, bench_oos_n = equal_weight_buy_hold(prices, oos_start, oos_end)

    selected = tuple(s for s in args.strategies.split(",") if s)
    unknown = [s for s in selected if s not in STRATEGIES]
    if unknown or not selected:
        raise SystemExit(f"unknown strategies: {unknown}")

    allocator_cfg: AllocatorConfig | None = None
    if "allocator" in selected:
        if not args.market_file:
            raise SystemExit("--market-file is required for allocator")
        market = pd.read_pickle(args.market_file)
        if market.empty:
            raise SystemExit("market file is empty")
        if not {"open", "high", "low", "close"}.issubset(market.columns):
            raise SystemExit("market file must contain OHLC columns")
        if not isinstance(market.index, pd.DatetimeIndex):
            raise SystemExit("market file index must be DatetimeIndex")
        if not market.index.is_monotonic_increasing or market.index.has_duplicates:
            raise SystemExit(
                "market file index must be monotonic increasing without duplicates"
            )
        if market.index.min().date() > days[0] or market.index.max().date() < days[-1]:
            raise SystemExit("market file must cover the full backtest period")
        allocator_cfg = AllocatorConfig(
            market=market,
            policy=FixedAllocationPolicy(),
            machine=RegimeStateMachine(),
            risk_factory=PortfolioRiskManager,
        )

    config = {
        "symbols": len(prices),
        "strategies": list(selected),
        "is_start": args.is_start,
        "is_end": args.is_end,
        "oos_start": args.oos_start,
        "oos_end": args.oos_end,
        "wfo_is_days": args.wfo_is_days,
        "wfo_oos_days": args.wfo_oos_days,
        "wfo_step": args.wfo_step,
        "wfo_only": args.wfo_only,
        "tickers": Path(args.tickers).name if args.tickers else "",
        "market_file": Path(args.market_file).name if args.market_file else "",
        "data_filter": "drop_suspended_bars",
        "slots_per_leg": allocator_cfg.slots_per_leg if allocator_cfg else 0,
    }
    existing: dict[str, Any] = {"oos": [], "is": [], "wfo": [], "config": config}
    if args.json_out and os.path.exists(args.json_out):
        with open(args.json_out, encoding="utf-8") as fh:
            loaded = json.load(fh)
        previous = loaded.get("config")
        if previous is not None and previous != config:
            raise SystemExit(
                "resume config mismatch; use a new --json-out path.\n"
                f"existing={previous}\nrequested={config}"
            )
        existing.update(loaded)
        existing["config"] = config
        print(
            f"resume: {len(existing['oos'])} OOS / {len(existing['is'])} IS rows cached",
            flush=True,
        )

    existing["benchmarks"] = {
        "is_pct": bench_is,
        "is_symbols": bench_is_n,
        "oos_pct": bench_oos,
        "oos_symbols": bench_oos_n,
    }

    def run_block(
        label: str, universe: dict[date, list[str]], start: date, end: date, key: str
    ) -> list[dict[str, float | int | str]]:
        done = {str(row["strategy"]): row for row in existing[key]}
        rows = list(existing[key])
        print(f"{label}:", flush=True)
        for strat in selected:
            if strat in done:
                print(f"  {strat:16s} cached", flush=True)
                continue
            row = run_strategy(
                prices,
                universe,
                strat,
                days,
                start,
                end,
                allocator=allocator_cfg if strat == "allocator" else None,
            )
            done[strat] = row
            rows = [done[s] for s in selected if s in done]
            if args.json_out:
                existing[key] = rows
                with open(args.json_out, "w", encoding="utf-8") as fh:
                    json.dump(existing, fh, indent=1)
                    fh.write("\n")
        return rows

    oos_rows = existing["oos"] if args.wfo_only else run_block(
        "OOS", oos_uni, oos_start, oos_end, "oos"
    )
    is_rows = existing["is"] if args.wfo_only else run_block(
        "IS", is_uni, is_start, is_end, "is"
    )

    wfo_rows: list[dict[str, float | int | str]] = list(existing["wfo"])
    if args.wfo_step > 0:
        print("WFO:", flush=True)
        windows = build_wf_windows(
            days,
            is_days=args.wfo_is_days,
            oos_days=args.wfo_oos_days,
            step_days=args.wfo_step,
        )
        print(f"  {len(windows)} folds", flush=True)
        for w in windows:
            if w.is_end >= w.oos_start:
                raise ValueError(
                    f"WFO window {w.fold} leaks: IS end {w.is_end} >= OOS start {w.oos_start}. "
                    "step_days must not exceed oos_days."
                )
        done_wfo = {str(row["strategy"]) for row in wfo_rows}
        for strat in selected:
            if strat in done_wfo:
                print(f"  {strat:16s} cached", flush=True)
                continue
            fold_rows: list[dict[str, float | int]] = []
            for w in windows:
                fold_uni_is = make_universe(prices, days, w.is_start, w.is_end)
                fold_uni_oos = make_universe(prices, days, w.oos_start, w.oos_end)
                if not fold_uni_is or not fold_uni_oos:
                    continue
                is_out = run_backtest(
                    prices,
                    fold_uni_is,
                    strategy=strat,
                    use_kmomentum=True,
                    year_tax_table=True,
                    allocator=allocator_cfg if strat == "allocator" else None,
                )
                oos_out = run_backtest(
                    prices,
                    fold_uni_oos,
                    strategy=strat,
                    use_kmomentum=True,
                    year_tax_table=True,
                    allocator=allocator_cfg if strat == "allocator" else None,
                )
                fold_days = sorted(fold_uni_oos)
                active_days = (
                    count_active_days(
                        allocator_cfg.market,
                        allocator_cfg.policy,
                        fold_days,
                        allocator_cfg.machine,
                    )
                    if allocator_cfg is not None
                    else 0
                )
                fold_rows.append(
                    {
                        "fold": w.fold,
                        "is_sharpe": is_out.summary.sharpe_ratio,
                        "oos_sharpe": oos_out.summary.sharpe_ratio,
                        "oos_mdd_pct": oos_out.summary.max_drawdown_pct,
                        "oos_trades": oos_out.summary.total_trades,
                        "active_days": active_days,
                        "oos_days": len(fold_days),
                    }
                )
            # A ratio of near-zero IS Sharpe explodes; aggregate with a guard.
            ratios = [
                float(r["oos_sharpe"]) / float(r["is_sharpe"])
                for r in fold_rows
                if abs(float(r["is_sharpe"])) >= 0.3
            ]
            ratios.sort()
            median_eff = ratios[len(ratios) // 2] if ratios else 0.0
            mean_is = (
                sum(float(r["is_sharpe"]) for r in fold_rows) / len(fold_rows) if fold_rows else 0.0
            )
            mean_oos = (
                sum(float(r["oos_sharpe"]) for r in fold_rows) / len(fold_rows)
                if fold_rows
                else 0.0
            )
            positive = sum(1 for r in fold_rows if float(r["oos_sharpe"]) > 0)
            wfo_rows.append(
                {
                    "strategy": strat,
                    "folds": len(fold_rows),
                    "mean_is_sharpe": round(mean_is, 2),
                    "mean_oos_sharpe": round(mean_oos, 2),
                    "positive_oos_folds": positive,
                    "median_efficiency": round(median_eff, 2),
                    "fold_detail": fold_rows,
                }
            )
            print(
                f"  {strat:16s} folds={len(fold_rows)} "
                f"meanIS={mean_is:.2f} meanOOS={mean_oos:.2f} "
                f"OOS>0={positive}/{len(fold_rows)} medianEff={median_eff:.2f}",
                flush=True,
            )
            if args.json_out:
                existing["wfo"] = wfo_rows
                with open(args.json_out, "w", encoding="utf-8") as fh:
                    json.dump(existing, fh, indent=1)
                    fh.write("\n")

    lines = [
        "# K-Momentum vs S-003 — head-to-head comparison",
        "",
        f"- Generated: {date.today().isoformat()}",
        f"- Universe: {len(prices)} KOSPI symbols (KOSPI 200 proxy by current market cap).",
        "- Survivorship bias: constituent list is the current top-200, not point-in-time;",
        "  delisted names are absent. Relative comparison is fair (same universe both sides),",
        "  absolute returns are upward biased.",
        "- Warm-up: full history precedes each window; indicators are warm on day 1.",
        "- Data hygiene: suspension bars (open/high/low = 0, stale close) are dropped",
        "  before indicators and trading.",
        "- Costs: yearly sell tax (2021-2022 0.23%, 2023 0.20%, 2024 0.18%, "
        "2025 0.15%, 2026 0.20%), commission 0.015%/side, slippage 0.2%/side.",
        "- Sizing: engine default (risk budget / ATR stop distance) for non-allocator;",
        "  allocator uses leg slots (slots_per_leg, default 2).",
        "- Execution: D-close signal, D+1 open entry; exits fill at the signal day's close",
        "  (same as the live paper trader). Limit-up deferral uses the execution day's",
        "  close as a conservative proxy (no intraday data); VI-suspect entries pay +1 tick.",
        "- S-003 proxy differences: universe-mean 20d benchmark (live uses 5 symbols),",
        "  engine sizing (live uses fixed 10 shares).",
        "",
        f"## OOS ({oos_start}..{oos_end})",
        "",
        *TABLE_HEADER,
        *[metric_row(str(m["strategy"]), m) for m in oos_rows],
        "",
        f"## IS reference ({is_start}..{is_end}, not a selection basis)",
        "",
        *TABLE_HEADER,
        *[metric_row(str(m["strategy"]), m) for m in is_rows],
        "",
        "## Equal-weight buy & hold (same universe, starting members only)",
        "",
        f"- IS: {bench_is:.1f}% ({bench_is_n} symbols)",
        f"- OOS: {bench_oos:.1f}% ({bench_oos_n} symbols)",
    ]
    if wfo_rows:
        lines += [
            "",
            f"## WFO sensitivity (anchored, IS {args.wfo_is_days}d min, OOS {args.wfo_oos_days}d, "
            f"step {args.wfo_step}d, purge 5d)",
            "",
            "| strategy | folds | mean IS | mean OOS | OOS>0 | median eff |",
            "|---|---|---|---|---|---|",
            *[
                f"| {r['strategy']} | {r['folds']} | {float(r.get('mean_is_sharpe', 0)):.2f} | "
                f"{float(r.get('mean_oos_sharpe', 0)):.2f} | "
                f"{r.get('positive_oos_folds', 0)}/{r['folds']} | "
                f"{float(r.get('median_efficiency', 0)):.2f} |"
                for r in wfo_rows
            ],
        ]

    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    if args.json_out:
        existing["oos"] = oos_rows
        existing["is"] = is_rows
        existing["wfo"] = wfo_rows
        existing.pop("gate", None)  # 결과가 갱신되면 이전 게이트 판정은 무효다.
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(existing, fh, indent=1)
            fh.write("\n")
    print("wrote", args.out, flush=True)


if __name__ == "__main__":
    main()
