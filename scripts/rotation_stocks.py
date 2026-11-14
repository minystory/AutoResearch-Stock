"""
Stock-level sector rotation test using FDR industry classifications.

Hypothesis: during Korean sector rotation, stocks in the leading industries
offer better AVWAP pullback entries than the broad universe.

Rules:
  - industry map: FinanceDataReader StockListing('KRX-DESC')['Industry']
  - ex-ante filter: industries with at least --min-size cached stocks
  - industry momentum: equal-weight mean of member 60-day returns, using
    data up to the prior trading day
  - top-K industries with positive momentum form the daily universe
  - timing: AVWAP Pullback v2 (frozen entry anchor)
  - optional market filter: TIGER 200 close > 200MA

Run:
    python scripts/rotation_stocks.py --data STOCK_CACHE --out REPORT.md \
        --top-k 3 --momentum-days 60 --min-size 3 [--market-filter] [--wfo]
"""

from __future__ import annotations

import argparse
import glob
import json
import os
from datetime import date

import pandas as pd

from src.backtest.engine import run_backtest
from src.backtest.summary import BacktestOutput

BROAD_ETF = "102110"
MOMENTUM_DAYS = 60


def load_prices(data_dir: str, tickers: list[str]) -> dict[str, pd.DataFrame]:
    prices: dict[str, pd.DataFrame] = {}
    for path in sorted(glob.glob(os.path.join(data_dir, "*.pkl"))):
        code = os.path.splitext(os.path.basename(path))[0]
        if code not in tickers:
            continue
        df = pd.read_pickle(path)
        valid = (df[["open", "high", "low"]] > 0).all(axis=1)
        df = df.loc[valid]
        if len(df) >= 60:
            prices[code] = df
    return prices


def industry_map(tickers: list[str], cache_path: str | None = None) -> dict[str, str]:
    if cache_path and os.path.exists(cache_path):
        with open(cache_path, encoding="utf-8") as fh:
            return {k: v for k, v in json.load(fh).items() if k in tickers}
    import FinanceDataReader as fdr

    desc = fdr.StockListing("KRX-DESC")
    mapping = {
        str(row["Code"]): str(row["Industry"])
        for _, row in desc.iterrows()
        if str(row["Code"]) in tickers and isinstance(row["Industry"], str)
    }
    if cache_path:
        with open(cache_path, "w", encoding="utf-8") as fh:
            json.dump(mapping, fh, ensure_ascii=False, indent=1)
    return mapping


def industry_universe(
    prices: dict[str, pd.DataFrame],
    mapping: dict[str, str],
    days: list[date],
    top_k: int,
    lookback: int,
    min_size: int,
    market_ok: pd.Series | None = None,
) -> tuple[dict[date, list[str]], int]:
    groups: dict[str, list[str]] = {}
    for code, industry in mapping.items():
        if code in prices:
            groups.setdefault(industry, []).append(code)
    groups = {k: v for k, v in groups.items() if len(v) >= min_size}

    mom = pd.DataFrame(
        {code: df["close"] / df["close"].shift(lookback) - 1.0 for code, df in prices.items()}
    ).sort_index().shift(1)  # decisions use data up to the prior day

    universe: dict[date, list[str]] = {}
    for day in days:
        ts = pd.Timestamp(day)
        if ts not in mom.index:
            continue
        if market_ok is not None and not bool(market_ok.get(ts, False)):
            continue
        row = mom.loc[ts]
        scores: list[tuple[str, float]] = []
        for industry, members in groups.items():
            values = row.reindex(members).dropna()
            if len(values) < min_size:
                continue
            score = float(values.mean())
            if score > 0:
                scores.append((industry, score))
        if not scores:
            continue
        scores.sort(key=lambda x: x[1], reverse=True)
        chosen = [industry for industry, _ in scores[:top_k]]
        members_present = [
            code
            for industry in chosen
            for code in groups[industry]
            if ts in prices[code].index
        ]
        if members_present:
            universe[day] = members_present
    return universe, len(groups)


def all_universe(prices: dict[str, pd.DataFrame], days: list[date]) -> dict[date, list[str]]:
    out: dict[date, list[str]] = {}
    for day in days:
        ts = pd.Timestamp(day)
        present = [c for c in prices if ts in prices[c].index]
        if present:
            out[day] = present
    return out


def row(label: str, out: BacktestOutput) -> str:
    s = out.summary
    return (
        f"| {label} | {s.net_return_pct:.1f} | {s.max_drawdown_pct:.1f} | "
        f"{s.sharpe_ratio:.2f} | {s.profit_factor:.2f} | {s.hit_ratio_pct:.1f} | "
        f"{s.total_trades} |"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--tickers", required=True, help="JSON list of stock codes")
    ap.add_argument("--industry-json", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--top-k", type=int, default=3)
    ap.add_argument("--momentum-days", type=int, default=MOMENTUM_DAYS)
    ap.add_argument("--min-size", type=int, default=3)
    ap.add_argument("--market-filter", action="store_true")
    ap.add_argument("--wfo", action="store_true")
    ap.add_argument("--is-start", default="2021-01-01")
    ap.add_argument("--is-end", default="2023-12-31")
    ap.add_argument("--oos-start", default="2024-01-01")
    ap.add_argument("--oos-end", default="2026-10-31")
    args = ap.parse_args()

    with open(args.tickers, encoding="utf-8") as fh:
        tickers = json.load(fh)
    prices = load_prices(args.data, tickers)
    mapping = industry_map(tickers, args.industry_json)
    days = sorted({ts.date() for df in prices.values() for ts in df.index})

    market_ok = None
    if args.market_filter:
        import FinanceDataReader as fdr

        broad = fdr.DataReader(BROAD_ETF, "2021-01-04", "2026-10-31")
        close = broad["Close"]
        market_ok = (close > close.rolling(200).mean()).shift(1)

    rot, group_count = industry_universe(
        prices,
        mapping,
        days,
        args.top_k,
        args.momentum_days,
        args.min_size,
        market_ok=market_ok,
    )
    control = all_universe(prices, days)

    is_start, is_end = date.fromisoformat(args.is_start), date.fromisoformat(args.is_end)
    oos_start, oos_end = date.fromisoformat(args.oos_start), date.fromisoformat(args.oos_end)

    lines = [
        "# 종목 단위 순환매 검증",
        "",
        f"- 유니버스: KOSPI 200 프록시 {len(prices)}종목",
        f"- 업종: {args.industry_json or 'FDR KRX-DESC'} "
        f"({group_count}개, 최소 {args.min_size}종목)",
        f"- 회전: 업종 동일가중 {args.momentum_days}일 수익률 상위 {args.top_k}개, "
        "직전 거래일 기준, 모멘텀 > 0",
        "- 타이밍: AVWAP Pullback v2(진입 시점 고정 앵커)",
        f"- 시장 필터: {'TIGER 200 > 200MA' if args.market_filter else '없음'}",
        "",
        "| 구간/전략 | 순수익% | MDD% | Sharpe | PF | 승률% | 거래수 |",
        "|---|---|---|---|---|---|---|",
    ]

    for label, start, end in (("IS", is_start, is_end), ("OOS", oos_start, oos_end)):
        rot_w = {d: v for d, v in rot.items() if start <= d <= end}
        ctrl_w = {d: v for d, v in control.items() if start <= d <= end}
        out_rot = run_backtest(
            prices, rot_w, strategy="avwap_pullback", use_kmomentum=True, year_tax_table=True
        )
        out_ctrl = run_backtest(
            prices, ctrl_w, strategy="avwap_pullback", use_kmomentum=True, year_tax_table=True
        )
        lines.append(row(f"{label} 순환매 상위{args.top_k} 업종", out_rot))
        lines.append(row(f"{label} 회전 없음(전체)", out_ctrl))
        print(
            f"{label}: rotation net={out_rot.summary.net_return_pct:.1f}% "
            f"sharpe={out_rot.summary.sharpe_ratio:.2f} | "
            f"control net={out_ctrl.summary.net_return_pct:.1f}%",
            flush=True,
        )

    if args.wfo:
        from src.backtest.walk_forward import build_wf_windows

        windows = build_wf_windows(days, is_days=730, oos_days=180, step_days=180)
        is_sharpes: list[float] = []
        oos_sharpes: list[float] = []
        for w in windows:
            if w.is_end >= w.oos_start:
                raise ValueError(f"WFO fold {w.fold} leaks")
            is_u = {d: v for d, v in rot.items() if w.is_start <= d <= w.is_end}
            oos_u = {d: v for d, v in rot.items() if w.oos_start <= d <= w.oos_end}
            if not is_u or not oos_u:
                continue
            i_out = run_backtest(
                prices, is_u, strategy="avwap_pullback", use_kmomentum=True, year_tax_table=True
            )
            o_out = run_backtest(
                prices, oos_u, strategy="avwap_pullback", use_kmomentum=True, year_tax_table=True
            )
            is_sharpes.append(i_out.summary.sharpe_ratio)
            oos_sharpes.append(o_out.summary.sharpe_ratio)
        lines += [
            "",
            f"## WFO (anchored, {len(oos_sharpes)} folds)",
            "",
            f"- IS Sharpe 평균: {sum(is_sharpes)/len(is_sharpes):.2f}",
            f"- OOS Sharpe 평균: {sum(oos_sharpes)/len(oos_sharpes):.2f}",
            f"- OOS > 0 폴드: {sum(1 for s in oos_sharpes if s > 0)}/{len(oos_sharpes)}",
        ]
        print(
            f"WFO: folds={len(oos_sharpes)} "
            f"meanIS={sum(is_sharpes)/len(is_sharpes):.2f} "
            f"meanOOS={sum(oos_sharpes)/len(oos_sharpes):.2f}",
            flush=True,
        )

    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("wrote", args.out, flush=True)


if __name__ == "__main__":
    main()
