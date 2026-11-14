"""
Sector-rotation timing decomposition and market-filter hysteresis.

Compares, on the same top-K industry universe:
  1. pure rotation (equal-weight basket, 20-day rebalance)
  2. AVWAP pullback timing (v2)
under three market filters:
  - none
  - TIGER 200 > 200MA (1-day confirmation)
  - TIGER 200 200MA +/-2% band, 2-day confirmation (hysteresis)

Run:
    python scripts/rotation_timing.py --data STOCK_CACHE --tickers LIST.json \
        --industry-json MAP.json --out REPORT.md [--wfo]
"""

from __future__ import annotations

import argparse
import json
from datetime import date

import pandas as pd
from FinanceDataReader import DataReader

from scripts.rotation_stocks import (
    all_universe,
    industry_map,
    industry_universe,
    load_prices,
)
from src.backtest.engine import run_backtest
from src.backtest.summary import BacktestOutput

BROAD_ETF = "102110"


def market_state(close: pd.Series, buffer: float, confirm: int) -> pd.Series:
    """Binary market filter; decisions are shifted one day to avoid look-ahead."""
    ma = close.rolling(200).mean()
    above = close > ma * (1.0 + buffer)
    below = close < ma * (1.0 - buffer)
    state = False
    count_above = 0
    count_below = 0
    out: list[bool] = []
    for i in range(len(close)):
        if bool(above.iloc[i]):
            count_above += 1
            count_below = 0
        elif bool(below.iloc[i]):
            count_below += 1
            count_above = 0
        else:
            count_above = 0
            count_below = 0
        if count_above >= confirm:
            state = True
        if count_below >= confirm:
            state = False
        out.append(state)
    return pd.Series(out, index=close.index, dtype=bool).shift(1, fill_value=False)


def industry_groups(
    prices: dict[str, pd.DataFrame], mapping: dict[str, str], min_size: int
) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for code, industry in mapping.items():
        if code in prices:
            groups.setdefault(industry, []).append(code)
    return {k: v for k, v in groups.items() if len(v) >= min_size}


def pure_rotation_stocks(
    prices: dict[str, pd.DataFrame],
    groups: dict[str, list[str]],
    top_k: int,
    lookback: int,
    start: date,
    end: date,
    rebalance: int = 20,
    market_ok: pd.Series | None = None,
) -> tuple[float, float, float]:
    """Equal-weight top-K industry basket, rebalanced every N days."""
    min_size = min(len(v) for v in groups.values()) if groups else 1
    closes = pd.DataFrame({c: df["close"] for c, df in prices.items()}).sort_index()
    rets = closes.pct_change(fill_method=None)
    mom = (closes / closes.shift(lookback) - 1.0).shift(1)
    days = closes.loc[str(start) : str(end)].index
    selected: list[str] = []
    equity = 1.0
    curve: list[float] = []
    cost = 0.00015 + 0.002 + 0.0018 / 2
    for i, day in enumerate(days):
        allowed = market_ok is None or bool(market_ok.get(day, False))
        if not allowed:
            if selected:
                equity *= 1.0 - cost
                selected = []
            curve.append(equity)
            continue
        if i % rebalance == 0:
            row = mom.loc[day]
            scores: list[tuple[str, float]] = []
            for industry, members in groups.items():
                values = row.reindex(members).dropna()
                if len(values) < min_size:
                    continue
                score = float(values.mean())
                if score > 0:
                    scores.append((industry, score))
            scores.sort(key=lambda x: x[1], reverse=True)
            new = [
                code
                for industry, _ in scores[:top_k]
                for code in groups[industry]
                if day in prices[code].index
            ]
            changed = len(set(new) ^ set(selected))
            equity *= 1.0 - (changed / max(len(new), 1)) * cost
            selected = new
        if selected:
            daily = rets.loc[day, selected].dropna()
            if len(daily):
                equity *= 1.0 + float(daily.mean())
        curve.append(equity)
    series = pd.Series(curve)
    net = (series.iloc[-1] - 1.0) * 100.0
    drawdown = float((series / series.cummax() - 1.0).min()) * 100.0
    daily_returns = series.pct_change().dropna()
    sharpe = (
        float(daily_returns.mean() / daily_returns.std() * (252**0.5))
        if daily_returns.std() > 0
        else 0.0
    )
    return net, drawdown, sharpe


def avwap_row(label: str, out: BacktestOutput) -> str:
    s = out.summary
    return (
        f"| {label} | {s.net_return_pct:.1f} | {s.max_drawdown_pct:.1f} | "
        f"{s.sharpe_ratio:.2f} | {s.total_trades} |"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--tickers", required=True)
    ap.add_argument("--industry-json", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--top-k", type=int, default=3)
    ap.add_argument("--momentum-days", type=int, default=60)
    ap.add_argument("--min-size", type=int, default=3)
    ap.add_argument("--wfo", action="store_true")
    ap.add_argument("--pure-wfo", action="store_true", help="only WFO for the pure rotation basket")
    args = ap.parse_args()

    with open(args.tickers, encoding="utf-8") as fh:
        tickers = json.load(fh)
    prices = load_prices(args.data, tickers)
    mapping = industry_map(tickers, args.industry_json)
    days = sorted({ts.date() for df in prices.values() for ts in df.index})
    groups = industry_groups(prices, mapping, args.min_size)

    broad = DataReader(BROAD_ETF, "2021-01-04", "2026-10-31")["Close"]
    filters = {
        "없음": None,
        "200MA": market_state(broad, 0.0, 1),
        "200MA±2%·2일": market_state(broad, 0.02, 2),
    }

    is_start, is_end = date(2021, 1, 1), date(2023, 12, 31)
    oos_start, oos_end = date(2024, 1, 1), date(2026, 10, 31)

    if args.pure_wfo:
        from src.backtest.walk_forward import build_wf_windows

        windows = build_wf_windows(days, is_days=730, oos_days=180, step_days=180)
        for filter_name, market_ok in filters.items():
            is_sharpes: list[float] = []
            oos_sharpes: list[float] = []
            for w in windows:
                _, _, sh_is = pure_rotation_stocks(
                    prices,
                    groups,
                    args.top_k,
                    args.momentum_days,
                    w.is_start,
                    w.is_end,
                    market_ok=market_ok,
                )
                _, _, sh_oos = pure_rotation_stocks(
                    prices,
                    groups,
                    args.top_k,
                    args.momentum_days,
                    w.oos_start,
                    w.oos_end,
                    market_ok=market_ok,
                )
                is_sharpes.append(sh_is)
                oos_sharpes.append(sh_oos)
            print(
                f"PURE WFO {filter_name}: folds={len(oos_sharpes)} "
                f"meanIS={sum(is_sharpes)/len(is_sharpes):.2f} "
                f"meanOOS={sum(oos_sharpes)/len(oos_sharpes):.2f} "
                f"OOS>0={sum(1 for x in oos_sharpes if x > 0)}",
                flush=True,
            )
        return

    lines = [
        "# 순환매 타이밍 분해 및 시장 필터",
        "",
        f"- 유니버스: {len(prices)}종목, {len(groups)}개 업종(최소 {args.min_size}종목)",
        f"- 회전: 업종 {args.momentum_days}일 수익률 상위 {args.top_k}개, 모멘텀 > 0",
        "- 비교: 순수 회전(동일가중 바스켓, 20일 리밸런스) vs AVWAP v2 타이밍",
        "",
        "| 구간/필터/방식 | 순수익% | MDD% | Sharpe | 거래수 |",
        "|---|---|---|---|---|",
    ]

    control = all_universe(prices, days)
    for label, start, end in (("IS", is_start, is_end), ("OOS", oos_start, oos_end)):
        ctrl_w = {d: v for d, v in control.items() if start <= d <= end}
        out_ctrl = run_backtest(
            prices, ctrl_w, strategy="avwap_pullback", use_kmomentum=True, year_tax_table=True
        )
        s = out_ctrl.summary
        lines.append(
            f"| {label} 전체(대조군) AVWAP | {s.net_return_pct:.1f} | "
            f"{s.max_drawdown_pct:.1f} | {s.sharpe_ratio:.2f} | {s.total_trades} |"
        )
        for filter_name, market_ok in filters.items():
            rot, _ = industry_universe(
                prices, mapping, days, args.top_k, args.momentum_days, args.min_size,
                market_ok=market_ok,
            )
            rot_w = {d: v for d, v in rot.items() if start <= d <= end}
            if not rot_w:
                continue
            out_rot = run_backtest(
                prices, rot_w, strategy="avwap_pullback", use_kmomentum=True, year_tax_table=True
            )
            lines.append(avwap_row(f"{label} {filter_name} AVWAP", out_rot))
            net, mdd, sharpe = pure_rotation_stocks(
                prices, groups, args.top_k, args.momentum_days, start, end, market_ok=market_ok
            )
            lines.append(
                f"| {label} {filter_name} 순수 회전 | {net:.1f} | {mdd:.1f} | {sharpe:.2f} | - |"
            )
            print(
                f"{label} {filter_name}: avwap={out_rot.summary.net_return_pct:.1f}% "
                f"pure={net:.1f}%",
                flush=True,
            )

    if args.wfo:
        from src.backtest.walk_forward import build_wf_windows

        windows = build_wf_windows(days, is_days=730, oos_days=180, step_days=180)
        for filter_name, market_ok in filters.items():
            rot, _ = industry_universe(
                prices, mapping, days, args.top_k, args.momentum_days, args.min_size,
                market_ok=market_ok,
            )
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
                    prices,
                    oos_u,
                    strategy="avwap_pullback",
                    use_kmomentum=True,
                    year_tax_table=True,
                )
                is_sharpes.append(i_out.summary.sharpe_ratio)
                oos_sharpes.append(o_out.summary.sharpe_ratio)
            if oos_sharpes:
                lines.append(
                    f"| WFO {filter_name} | - | - | "
                    f"OOS평균 {sum(oos_sharpes)/len(oos_sharpes):.2f} | "
                    f"{sum(1 for x in oos_sharpes if x > 0)}/{len(oos_sharpes)} 양수 |"
                )
                print(
                    f"WFO {filter_name}: meanOOS={sum(oos_sharpes)/len(oos_sharpes):.2f} "
                    f"folds={len(oos_sharpes)}",
                    flush=True,
                )

    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("wrote", args.out, flush=True)


if __name__ == "__main__":
    main()
