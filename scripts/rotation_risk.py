"""
Risk overlays for the rotation basket: volatility targeting and drawdown stop.

The basket is the same top-K industry equal-weight portfolio with a 20-day
rebalance and the 200MA hysteresis market filter. The overlays only scale
exposure; they do not change stock selection.

Run:
    python scripts/rotation_risk.py --data STOCK_CACHE --tickers LIST.json \
        --industry-json MAP.json --out REPORT.md [--wfo]
"""

from __future__ import annotations

import argparse
import json
from datetime import date

import numpy as np
import pandas as pd

from scripts.rotation_exit_test import select_basket
from scripts.rotation_stocks import industry_map, load_prices
from scripts.rotation_timing import industry_groups, market_state

BROAD_ETF = "102110"
COST = 0.00015 + 0.002 + 0.0018 / 2


def basket_daily(
    prices: dict[str, pd.DataFrame],
    groups: dict[str, list[str]],
    top_k: int,
    lookback: int,
    min_size: int,
    start: date,
    end: date,
    market_ok: pd.Series | None,
    rebalance: int = 20,
) -> tuple[pd.Series, pd.Series]:
    """Daily net returns of the hold basket and rebalance-day flags."""
    closes = pd.DataFrame({c: df["close"] for c, df in prices.items()}).sort_index()
    rets = closes.pct_change(fill_method=None)
    mom = (closes / closes.shift(lookback) - 1.0).shift(1)
    days = closes.loc[str(start) : str(end)].index
    holdings: dict[str, float] = {}
    daily: list[float] = []
    rebal: list[bool] = []
    for i, day in enumerate(days):
        ret = 0.0
        for code, weight in holdings.items():
            value = rets.at[day, code] if code in rets.columns else np.nan
            if pd.notna(value):
                ret += weight * float(value)
        is_rebalance = i % rebalance == 0
        if is_rebalance:
            allowed = market_ok is None or bool(market_ok.get(day, False))
            new = (
                select_basket(prices, groups, mom, pd.Timestamp(day), top_k, min_size)
                if allowed
                else []
            )
            new_w = {c: 1.0 / len(new) for c in new} if new else {}
            turnover = sum(
                abs(new_w.get(c, 0.0) - holdings.get(c, 0.0))
                for c in set(holdings) | set(new_w)
            )
            ret -= turnover * COST
            holdings = new_w
        daily.append(ret)
        rebal.append(is_rebalance)
    return pd.Series(daily, index=days), pd.Series(rebal, index=days)


def overlay(
    daily: pd.Series,
    rebal: pd.Series,
    target_vol: float | None,
    dd_limit: float | None,
) -> pd.Series:
    """Apply vol targeting and/or a drawdown stop to daily returns."""
    exposure = pd.Series(1.0, index=daily.index)
    if target_vol is not None:
        realized = daily.rolling(20).std() * np.sqrt(252)
        exposure = (target_vol / realized).clip(upper=1.0).shift(1).fillna(1.0)
    equity = 1.0
    peak = 1.0
    stopped = False
    out: list[float] = []
    for i, day in enumerate(daily.index):
        if bool(rebal.iloc[i]):
            stopped = False
        e = 0.0 if stopped else float(exposure.iloc[i])
        ret = e * float(daily.iloc[i])
        equity *= 1.0 + ret
        peak = max(peak, equity)
        if dd_limit is not None and equity / peak - 1.0 < -dd_limit:
            stopped = True
        out.append(ret)
    return pd.Series(out, index=daily.index)


def metrics(daily: pd.Series) -> tuple[float, float, float]:
    equity = (1.0 + daily).cumprod()
    net = (equity.iloc[-1] - 1.0) * 100.0
    mdd = float((equity / equity.cummax() - 1.0).min()) * 100.0
    sharpe = (
        float(daily.mean() / daily.std() * (252**0.5)) if daily.std() > 0 else 0.0
    )
    return net, mdd, sharpe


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
    market_ok = market_state(broad, 0.02, 2)

    variants: list[tuple[str, float | None, float | None]] = [
        ("기준(hold)", None, None),
        ("변동성 타깃 15%", 0.15, None),
        ("DD 스톱 15%", None, 0.15),
        ("변동성 15% + DD 15%", 0.15, 0.15),
    ]

    is_start, is_end = date(2021, 1, 1), date(2023, 12, 31)
    oos_start, oos_end = date(2024, 1, 1), date(2026, 10, 31)

    lines = [
        "# 순환매 바스켓 리스크 오버레이",
        "",
        f"- 유니버스: {len(prices)}종목, {len(groups)}개 업종(최소 {args.min_size}종목)",
        f"- 바스켓: 업종 {args.momentum_days}일 수익률 상위 {args.top_k}개, "
        "동일가중, 20일 리밸런스",
        "- 시장 필터: TIGER 200 200MA±2%·2일 히스테리시스",
        "",
        "| 구간/변형 | 순수익% | MDD% | Sharpe |",
        "|---|---|---|---|",
    ]

    for label, start, end in (("IS", is_start, is_end), ("OOS", oos_start, oos_end)):
        daily, rebal = basket_daily(
            prices,
            groups,
            args.top_k,
            args.momentum_days,
            args.min_size,
            start,
            end,
            market_ok,
        )
        for name, target_vol, dd_limit in variants:
            net, mdd, sharpe = metrics(overlay(daily, rebal, target_vol, dd_limit))
            lines.append(f"| {label} {name} | {net:.1f} | {mdd:.1f} | {sharpe:.2f} |")

    if args.wfo:
        from src.backtest.walk_forward import build_wf_windows

        windows = build_wf_windows(days, is_days=730, oos_days=180, step_days=180)
        for name, target_vol, dd_limit in variants:
            is_sharpes: list[float] = []
            oos_sharpes: list[float] = []
            for w in windows:
                for window, bucket in (
                    ((w.is_start, w.is_end), is_sharpes),
                    ((w.oos_start, w.oos_end), oos_sharpes),
                ):
                    daily, rebal = basket_daily(
                        prices,
                        groups,
                        args.top_k,
                        args.momentum_days,
                        args.min_size,
                        window[0],
                        window[1],
                        market_ok,
                    )
                    _, _, sharpe = metrics(overlay(daily, rebal, target_vol, dd_limit))
                    bucket.append(sharpe)
            lines.append(
                f"| WFO {name} | - | - | IS {sum(is_sharpes)/len(is_sharpes):.2f} / "
                f"OOS {sum(oos_sharpes)/len(oos_sharpes):.2f} |"
            )

    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("wrote", args.out, flush=True)


if __name__ == "__main__":
    main()
