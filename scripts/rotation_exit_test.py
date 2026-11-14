"""
Fair timing test: same industry basket, hold-to-rebalance vs AVWAP exit.

Both variants use the same top-K industry basket, the same equal weights,
and the same 20-day rebalance schedule. The only difference is the exit:
  - hold: keep every member until the next rebalance
  - avwap: exit a member when exit_avwap_pullback fires; stay in cash for
    that sleeve until the next rebalance

This removes the position-count/diversification confound from the earlier
AVWAP-vs-pure-rotation comparison.

Run:
    python scripts/rotation_exit_test.py --data STOCK_CACHE --tickers LIST.json \
        --industry-json MAP.json --out REPORT.md [--wfo]
"""

from __future__ import annotations

import argparse
import json
from datetime import date

import pandas as pd

from scripts.rotation_stocks import industry_map, load_prices
from scripts.rotation_timing import industry_groups, market_state
from src.indicators.technical import resolve_anchor
from src.rule_engine.kmomentum import exit_avwap_pullback

BROAD_ETF = "102110"
EXIT_WINDOW = 300
COST = 0.00015 + 0.002 + 0.0018 / 2


def select_basket(
    prices: dict[str, pd.DataFrame],
    groups: dict[str, list[str]],
    mom: pd.DataFrame,
    day: pd.Timestamp,
    top_k: int,
    min_size: int,
) -> list[str]:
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
    return [
        code
        for industry, _ in scores[:top_k]
        for code in groups[industry]
        if day in prices[code].index
    ]


def basket_timing(
    prices: dict[str, pd.DataFrame],
    groups: dict[str, list[str]],
    top_k: int,
    lookback: int,
    min_size: int,
    start: date,
    end: date,
    exit_mode: str,
    rebalance: int = 20,
    market_ok: pd.Series | None = None,
) -> tuple[float, float, float, int]:
    closes = pd.DataFrame({c: df["close"] for c, df in prices.items()}).sort_index()
    rets = closes.pct_change(fill_method=None)
    mom = (closes / closes.shift(lookback) - 1.0).shift(1)
    days = closes.loc[str(start) : str(end)].index
    holdings: dict[str, tuple[float, float, date]] = {}
    equity = 1.0
    curve: list[float] = []
    exits = 0
    for i, day in enumerate(days):
        # 1) today's return from holdings set at the previous close
        if holdings:
            daily = 0.0
            for code, (weight, _entry, _anchor) in holdings.items():
                r = rets.at[day, code] if code in rets.columns else 0.0
                if pd.notna(r):
                    daily += weight * float(r)
            equity *= 1.0 + daily

        # 2) AVWAP exits at today's close
        if exit_mode == "avwap" and holdings:
            ts = pd.Timestamp(day)
            for code in list(holdings):
                weight, entry_price, anchor = holdings[code]
                window = prices[code].loc[:ts].iloc[-EXIT_WINDOW:]
                if exit_avwap_pullback(entry_price, window, anchor) == "EXIT":
                    equity *= 1.0 - weight * (COST + 0.0018 / 2)
                    holdings.pop(code)
                    exits += 1

        # 3) rebalance at today's close
        if i % rebalance == 0:
            allowed = market_ok is None or bool(market_ok.get(day, False))
            if not allowed:
                new: list[str] = []
            else:
                new = select_basket(
                    prices, groups, mom, pd.Timestamp(day), top_k, min_size
                )
            old_w = {c: w for c, (w, _, _) in holdings.items()}
            new_w = {c: 1.0 / len(new) for c in new} if new else {}
            turnover = sum(
                abs(new_w.get(c, 0.0) - old_w.get(c, 0.0))
                for c in set(old_w) | set(new_w)
            )
            equity *= 1.0 - turnover * COST
            ts = pd.Timestamp(day)
            holdings = {}
            for code in new:
                history = prices[code].loc[:ts]
                anchor_idx = resolve_anchor(history)
                holdings[code] = (
                    1.0 / len(new),
                    float(history["close"].iloc[-1]),
                    history.index[anchor_idx].date(),
                )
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
    return net, drawdown, sharpe, exits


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
    args = ap.parse_args()

    with open(args.tickers, encoding="utf-8") as fh:
        tickers = json.load(fh)
    prices = load_prices(args.data, tickers)
    mapping = industry_map(tickers, args.industry_json)
    days = sorted({ts.date() for df in prices.values() for ts in df.index})
    groups = industry_groups(prices, mapping, args.min_size)

    from FinanceDataReader import DataReader

    broad = DataReader(BROAD_ETF, "2021-01-04", "2026-10-31")["Close"]
    filters = {
        "없음": None,
        "200MA±2%·2일": market_state(broad, 0.02, 2),
    }

    is_start, is_end = date(2021, 1, 1), date(2023, 12, 31)
    oos_start, oos_end = date(2024, 1, 1), date(2026, 10, 31)

    lines = [
        "# 순환매 바스켓 청산 규칙 비교",
        "",
        f"- 유니버스: {len(prices)}종목, {len(groups)}개 업종"
        f"(최소 {args.min_size}종목, 소스: {args.industry_json or 'FDR KRX-DESC'})",
        f"- 바스켓: 업종 {args.momentum_days}일 수익률 상위 {args.top_k}개 소속 종목 동일가중",
        "- 스케줄: 20일 리밸런스, 두 변형 동일",
        "- 차이: 보유 유지 vs AVWAP 청산(청산 후 다음 리밸런스까지 현금)",
        "",
        "| 구간/필터/청산 | 순수익% | MDD% | Sharpe | 청산횟수 |",
        "|---|---|---|---|---|",
    ]

    for label, start, end in (("IS", is_start, is_end), ("OOS", oos_start, oos_end)):
        for filter_name, market_ok in filters.items():
            for mode in ("hold", "avwap"):
                net, mdd, sharpe, exits = basket_timing(
                    prices,
                    groups,
                    args.top_k,
                    args.momentum_days,
                    args.min_size,
                    start,
                    end,
                    exit_mode=mode,
                    market_ok=market_ok,
                )
                lines.append(
                    f"| {label} {filter_name} {mode} | {net:.1f} | {mdd:.1f} | "
                    f"{sharpe:.2f} | {exits} |"
                )
                print(
                    f"{label} {filter_name} {mode}: net={net:.1f}% mdd={mdd:.1f}% "
                    f"sharpe={sharpe:.2f} exits={exits}",
                    flush=True,
                )

    if args.wfo:
        from src.backtest.walk_forward import build_wf_windows

        windows = build_wf_windows(days, is_days=730, oos_days=180, step_days=180)
        wfo_filters = {"200MA±2%·2일": filters["200MA±2%·2일"]}
        for filter_name, market_ok in wfo_filters.items():
            for mode in ("hold", "avwap"):
                is_sharpes: list[float] = []
                oos_sharpes: list[float] = []
                for w in windows:
                    _, _, sh_is, _ = basket_timing(
                        prices,
                        groups,
                        args.top_k,
                        args.momentum_days,
                        args.min_size,
                        w.is_start,
                        w.is_end,
                        exit_mode=mode,
                        market_ok=market_ok,
                    )
                    _, _, sh_oos, _ = basket_timing(
                        prices,
                        groups,
                        args.top_k,
                        args.momentum_days,
                        args.min_size,
                        w.oos_start,
                        w.oos_end,
                        exit_mode=mode,
                        market_ok=market_ok,
                    )
                    is_sharpes.append(sh_is)
                    oos_sharpes.append(sh_oos)
                lines.append(
                    f"| WFO {filter_name} {mode} | - | - | "
                    f"IS {sum(is_sharpes)/len(is_sharpes):.2f} / "
                    f"OOS {sum(oos_sharpes)/len(oos_sharpes):.2f} | "
                    f"{sum(1 for x in oos_sharpes if x > 0)}/{len(oos_sharpes)} 양수 |"
                )
                print(
                    f"WFO {filter_name} {mode}: meanIS={sum(is_sharpes)/len(is_sharpes):.2f} "
                    f"meanOOS={sum(oos_sharpes)/len(oos_sharpes):.2f}",
                    flush=True,
                )

    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("wrote", args.out, flush=True)


if __name__ == "__main__":
    main()
