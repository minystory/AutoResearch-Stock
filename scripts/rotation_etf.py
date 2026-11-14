"""
Sector-rotation test on Korean sector ETFs.

Hypothesis: during Korean sector rotation, the leading sectors' pullbacks
resume. We test two layers:
  1. rotation filter: only trade sectors ranked in the top-K by 60-day
     momentum (using data up to the previous trading day)
  2. AVWAP pullback entries/exits (the K-Momentum module) on those ETFs

Also runs the same strategy without the rotation filter as a control, and
reports the TIGER 200 buy-and-hold return.

Run:
    python scripts/rotation_etf.py --data DIR --out REPORT.md
"""

from __future__ import annotations

import argparse
import os
from datetime import date

import pandas as pd

from src.backtest.engine import run_backtest
from src.backtest.summary import BacktestOutput

SECTOR_ETFS: tuple[tuple[str, str], ...] = (
    ("139220", "건설"),
    ("139230", "중공업"),
    ("139240", "철강소재"),
    ("139250", "에너지화학"),
    ("139260", "IT"),
    ("139270", "금융"),
    ("139290", "경기소비재"),
    ("227540", "헬스케어"),
    ("227550", "산업재"),
    ("227560", "생활소비재"),
    ("315270", "커뮤니케이션서비스"),
)
BROAD_ETF = "102110"  # TIGER 200
MOMENTUM_DAYS = 60


def load_etfs(
    cache_dir: str,
    refresh: bool = False,
    start: str = "2015-01-01",
    end: str = "2026-10-31",
    exclude: set[str] | None = None,
) -> dict[str, pd.DataFrame]:
    import FinanceDataReader as fdr

    prices: dict[str, pd.DataFrame] = {}
    for code, _name in SECTOR_ETFS:
        if exclude and code in exclude:
            continue
        path = os.path.join(cache_dir, f"{code}.pkl")
        if refresh or not os.path.exists(path):
            raw = fdr.DataReader(code, start, end)
            df = raw.rename(
                columns={
                    "Open": "open",
                    "High": "high",
                    "Low": "low",
                    "Close": "close",
                    "Volume": "volume",
                }
            )[["open", "high", "low", "close", "volume"]].astype(float)
            df.index = pd.to_datetime(df.index)
            df.to_pickle(path)
        prices[code] = pd.read_pickle(path)
    return prices


def momentum_frame(prices: dict[str, pd.DataFrame], lookback: int = MOMENTUM_DAYS) -> pd.DataFrame:
    return pd.DataFrame(
        {
            code: df["close"] / df["close"].shift(lookback) - 1.0
            for code, df in prices.items()
        }
    ).sort_index()


def rotation_universe(
    prices: dict[str, pd.DataFrame],
    days: list[date],
    top_k: int,
    lookback: int = MOMENTUM_DAYS,
    market_ok: pd.Series | None = None,
) -> dict[date, list[str]]:
    """Date -> top-K sector ETFs by momentum known before that day."""
    mom = momentum_frame(prices, lookback).shift(1)  # data up to the prior day
    universe: dict[date, list[str]] = {}
    for day in days:
        ts = pd.Timestamp(day)
        if ts not in mom.index:
            continue
        if market_ok is not None and not bool(market_ok.get(ts, False)):
            continue
        row = mom.loc[ts].dropna()
        row = row[row > 0]
        if row.empty:
            continue
        chosen = list(row.nlargest(top_k).index)
        present = [c for c in chosen if ts in prices[c].index]
        if present:
            universe[day] = present
    return universe


def all_universe(prices: dict[str, pd.DataFrame], days: list[date]) -> dict[date, list[str]]:
    universe: dict[date, list[str]] = {}
    for day in days:
        ts = pd.Timestamp(day)
        present = [c for c in prices if ts in prices[c].index]
        if present:
            universe[day] = present
    return universe


def _row(label: str, out: BacktestOutput) -> str:
    s = out.summary
    return (
        f"| {label} | {s.net_return_pct:.1f} | {s.max_drawdown_pct:.1f} | "
        f"{s.sharpe_ratio:.2f} | {s.profit_factor:.2f} | {s.hit_ratio_pct:.1f} | "
        f"{s.total_trades} |"
    )


def buy_hold(prices: dict[str, pd.DataFrame], code: str, start: date, end: date) -> float:
    df = prices[code].loc[str(start) : str(end)]
    if len(df) < 2:
        return 0.0
    return float(df["close"].iloc[-1] / df["close"].iloc[0] - 1.0) * 100.0


def pure_rotation(
    prices: dict[str, pd.DataFrame],
    top_k: int,
    lookback: int,
    start: date,
    end: date,
    rebalance: int = 20,
    market_ok: pd.Series | None = None,
) -> tuple[float, float, float]:
    """Equal-weight top-K rotation, rebalanced every N days. No timing overlay."""
    closes = pd.DataFrame({c: df["close"] for c, df in prices.items()}).sort_index()
    rets = closes.pct_change()
    mom = (closes / closes.shift(lookback) - 1.0).shift(1)  # data up to the prior day
    days = closes.loc[str(start) : str(end)].index
    selected: list[str] = []
    equity = 1.0
    curve: list[float] = []
    cost_per_turnover = 0.00015 + 0.002 + 0.0018 / 2
    for i, day in enumerate(days):
        allowed = market_ok is None or bool(market_ok.get(day, False))
        if not allowed:
            if selected:
                equity *= 1.0 - cost_per_turnover * len(selected) / max(len(selected), 1)
                selected = []
            curve.append(equity)
            continue
        if i % rebalance == 0:
            row = mom.loc[day].dropna()
            row = row[row > 0]
            new = list(row.nlargest(top_k).index)
            changed = len(set(new) ^ set(selected))
            equity *= 1.0 - (changed / max(len(new), 1)) * cost_per_turnover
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


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="ETF cache directory")
    ap.add_argument("--out", required=True)
    ap.add_argument("--top-k", type=int, default=3)
    ap.add_argument("--momentum-days", type=int, default=MOMENTUM_DAYS)
    ap.add_argument("--is-start", default="2021-01-01")
    ap.add_argument("--is-end", default="2023-12-31")
    ap.add_argument("--oos-start", default="2024-01-01")
    ap.add_argument("--oos-end", default="2026-10-31")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--exclude", default="", help="comma-separated ETF codes to skip")
    ap.add_argument("--wfo", action="store_true", help="add anchored WFO folds")
    ap.add_argument("--market-filter", action="store_true", help="TIGER 200 above 200MA only")
    ap.add_argument("--pure-wfo", action="store_true", help="only WFO for the pure rotation basket")
    args = ap.parse_args()

    os.makedirs(args.data, exist_ok=True)
    exclude = {c.strip() for c in args.exclude.split(",") if c.strip()}
    sector_prices = load_etfs(args.data, refresh=args.refresh, exclude=exclude)
    import FinanceDataReader as fdr

    broad_path = os.path.join(args.data, f"{BROAD_ETF}.pkl")
    if args.refresh or not os.path.exists(broad_path):
        raw = fdr.DataReader(BROAD_ETF, "2015-01-01", "2026-10-31")
        df = raw.rename(
            columns={
                "Open": "open",
                "High": "high",
                "Low": "low",
                "Close": "close",
                "Volume": "volume",
            }
        )[["open", "high", "low", "close", "volume"]].astype(float)
        df.to_pickle(broad_path)
    prices = {**sector_prices, BROAD_ETF: pd.read_pickle(broad_path)}
    sector_prices = {c: prices[c] for c, _ in SECTOR_ETFS if c in prices}
    days = sorted({ts.date() for df in sector_prices.values() for ts in df.index})

    is_start, is_end = date.fromisoformat(args.is_start), date.fromisoformat(args.is_end)
    oos_start, oos_end = date.fromisoformat(args.oos_start), date.fromisoformat(args.oos_end)
    broad_close = prices[BROAD_ETF]["close"]
    if args.market_filter:
        from scripts.rotation_timing import market_state

        market_ok = market_state(broad_close, 0.02, 2)
    else:
        market_ok = None

    rot_all = rotation_universe(
        sector_prices,
        days,
        args.top_k,
        args.momentum_days,
        market_ok=market_ok,
    )
    all_all = all_universe(sector_prices, days)

    if args.pure_wfo:
        from src.backtest.walk_forward import build_wf_windows

        windows = build_wf_windows(days, is_days=730, oos_days=180, step_days=180)
        is_sharpes: list[float] = []
        oos_sharpes: list[float] = []
        for w in windows:
            _, _, sh_is = pure_rotation(
                sector_prices,
                args.top_k,
                args.momentum_days,
                w.is_start,
                w.is_end,
                market_ok=market_ok,
            )
            _, _, sh_oos = pure_rotation(
                sector_prices,
                args.top_k,
                args.momentum_days,
                w.oos_start,
                w.oos_end,
                market_ok=market_ok,
            )
            is_sharpes.append(sh_is)
            oos_sharpes.append(sh_oos)
        lines = [
            "# 섹터 ETF 순수 회전 WFO",
            "",
            f"- 시장 필터: {'TIGER 200 200MA±2%·2일' if args.market_filter else '없음'}",
            f"- 폴드: {len(oos_sharpes)}",
            f"- IS Sharpe 평균: {sum(is_sharpes)/len(is_sharpes):.2f}",
            f"- OOS Sharpe 평균: {sum(oos_sharpes)/len(oos_sharpes):.2f}",
            f"- OOS > 0 폴드: {sum(1 for x in oos_sharpes if x > 0)}/{len(oos_sharpes)}",
        ]
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        print(
            f"PURE WFO folds={len(oos_sharpes)} "
            f"meanIS={sum(is_sharpes)/len(is_sharpes):.2f} "
            f"meanOOS={sum(oos_sharpes)/len(oos_sharpes):.2f}",
            flush=True,
        )
        return

    def window(universe: dict[date, list[str]], start: date, end: date) -> dict[date, list[str]]:
        return {d: v for d, v in universe.items() if start <= d <= end}

    lines = [
        "# 섹터 ETF 순환매 검증",
        "",
        f"- 유니버스: TIGER 200 섹터 ETF {len(SECTOR_ETFS)}종",
        f"- 회전 규칙: {args.momentum_days}일 수익률 상위 {args.top_k}개, "
        "직전 거래일 데이터 기준, 모멘텀 > 0",
        "- 전략: AVWAP Pullback (v2, 진입 시점 고정 앵커)",
        f"- 시장 필터: {'TIGER 200 > 200MA' if args.market_filter else '없음'}",
        "- 비용: 수수료 0.015% + 슬리피지 0.2% + 연도별 매도세"
        "(ETF는 실제 면세이나 보수적으로 동일 적용)",
        "",
        "| 구간/전략 | 순수익% | MDD% | Sharpe | PF | 승률% | 거래수 |",
        "|---|---|---|---|---|---|---|",
    ]

    for label, start, end in (
        ("IS", is_start, is_end),
        ("OOS", oos_start, oos_end),
    ):
        rot = window(rot_all, start, end)
        all_uni = window(all_all, start, end)
        out_rot = run_backtest(
            sector_prices, rot, strategy="avwap_pullback", use_kmomentum=True, year_tax_table=True
        )
        out_all = run_backtest(
            sector_prices,
            all_uni,
            strategy="avwap_pullback",
            use_kmomentum=True,
            year_tax_table=True,
        )
        lines.append(_row(f"{label} 순환매 상위{args.top_k}", out_rot))
        lines.append(_row(f"{label} 회전 없음(전체)", out_all))
        bh = buy_hold(prices, BROAD_ETF, start, end)
        pr_net, pr_mdd, pr_sharpe = pure_rotation(
            sector_prices,
            args.top_k,
            args.momentum_days,
            start,
            end,
            market_ok=market_ok if args.market_filter else None,
        )
        lines.append(f"| {label} TIGER 200 바이앤홀드 | {bh:.1f} | - | - | - | - | - |")
        lines.append(
            f"| {label} 순수 회전(상위{args.top_k}, 20일 리밸런스) | {pr_net:.1f} | "
            f"{pr_mdd:.1f} | {pr_sharpe:.2f} | - | - | - |"
        )
        print(
            f"{label}: rotation net={out_rot.summary.net_return_pct:.1f}% "
            f"all net={out_all.summary.net_return_pct:.1f}% bh={bh:.1f}%",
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
            is_u = {d: v for d, v in rot_all.items() if w.is_start <= d <= w.is_end}
            oos_u = {d: v for d, v in rot_all.items() if w.oos_start <= d <= w.oos_end}
            if not is_u or not oos_u:
                continue
            i_out = run_backtest(
                sector_prices,
                is_u,
                strategy="avwap_pullback",
                use_kmomentum=True,
                year_tax_table=True,
            )
            o_out = run_backtest(
                sector_prices,
                oos_u,
                strategy="avwap_pullback",
                use_kmomentum=True,
                year_tax_table=True,
            )
            is_sharpes.append(i_out.summary.sharpe_ratio)
            oos_sharpes.append(o_out.summary.sharpe_ratio)
        lines += [
            "",
            f"## WFO (anchored, {len(oos_sharpes)} folds)",
            "",
            f"- IS Sharpe 평균: {sum(is_sharpes)/len(is_sharpes):.2f}" if is_sharpes else "- 없음",
            f"- OOS Sharpe 평균: {sum(oos_sharpes)/len(oos_sharpes):.2f}"
            if oos_sharpes
            else "- 없음",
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
