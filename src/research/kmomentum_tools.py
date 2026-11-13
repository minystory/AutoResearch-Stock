"""
AutoResearchStock — K-Momentum research tools (validation loop).

LLM-callable wrappers around the backtest engine and walk-forward
validator. Tools never compute scores — they run deterministic code and
quote the numbers verbatim into Markdown.
"""
from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd
from pykrx import stock as krx_stock

from src.backtest.engine import run_backtest
from src.backtest.walk_forward import build_wf_windows

STRATEGIES = ("growth", "vcp", "avwap_pullback", "volume_momentum")


def _parse_query(query: str) -> dict[str, str]:
    params: dict[str, str] = {}
    for part in query.split("&"):
        if "=" in part:
            key, _, value = part.partition("=")
            params[key.strip()] = value.strip()
    return params


def load_validation_data(
    start: str,
    end: str,
    universe: str = "KOSPI",
    tickers: list[str] | None = None,
) -> tuple[dict[str, pd.DataFrame], dict[date, list[str]]]:
    """Fetch daily OHLCV via pykrx and build a date->codes universe.

    Constituents are taken as of ``start`` (point-in-time membership is
    NOT reconstructed). Delisted-after-start codes that no longer return
    data are skipped, so survivorship bias remains — see the Step-0 gate
    (``collector/universe_history.py``) for the mitigation path.
    """
    start_key = start.replace("-", "")
    end_key = end.replace("-", "")
    if tickers is None:
        tickers = krx_stock.get_market_ticker_list(start_key, market=universe)
    prices: dict[str, pd.DataFrame] = {}
    for code in tickers:
        try:
            raw = krx_stock.get_market_ohlcv(start_key, end_key, code)
        except Exception:
            continue
        if raw is None or raw.empty:
            continue
        df = raw.rename(
            columns={
                "시가": "open",
                "고가": "high",
                "저가": "low",
                "종가": "close",
                "거래량": "volume",
            }
        )
        df.index = pd.to_datetime(df.index)
        prices[code] = df[["open", "high", "low", "close", "volume"]].astype(float)
    if not prices:
        return {}, {}
    all_days = sorted({ts.date() for df in prices.values() for ts in df.index})
    full_universe: dict[date, list[str]] = {}
    for day in all_days:
        present = [code for code, df in prices.items() if pd.Timestamp(day) in df.index]
        if present:
            full_universe[day] = present
    return prices, full_universe


def _slice_range(
    prices: dict[str, pd.DataFrame],
    universe: dict[date, list[str]],
    start: date,
    end: date,
) -> tuple[dict[str, pd.DataFrame], dict[date, list[str]]]:
    sub_prices = {code: df.loc[str(start) : str(end)] for code, df in prices.items()}
    sub_prices = {code: df for code, df in sub_prices.items() if not df.empty}
    sub_universe = {day: codes for day, codes in universe.items() if start <= day <= end}
    return sub_prices, sub_universe


def _summary_block(label: str, out: Any) -> list[str]:
    s = out.summary
    return [
        f"## {label}",
        f"- Sharpe: {s.sharpe_ratio:.2f}",
        f"- MDD: {s.max_drawdown_pct:.2f}%",
        f"- Profit Factor: {s.profit_factor:.2f}",
        f"- Trades: {s.total_trades}",
        f"- Net: {s.total_profit_krw} KRW",
    ]


class KmomentumBacktestTool:
    """Run one K-momentum strategy backtest and quote the metrics."""

    name = "kmomentum_backtest"
    description = (
        "Run a K-momentum strategy backtest over daily bars "
        "and quote Sharpe/MDD/Profit Factor."
    )

    async def execute(self, query: str = "", **kwargs: str) -> str:
        params = _parse_query(query)
        params.update(kwargs)
        strategy = params.get("strategy", "")
        start = params.get("start", "")
        end = params.get("end", "")
        if strategy not in STRATEGIES:
            return f"Error: unknown strategy '{strategy}'. Use one of: {', '.join(STRATEGIES)}."
        if not start or not end:
            return "Error: query must include start=YYYY-MM-DD and end=YYYY-MM-DD."
        prices, universe = load_validation_data(start, end)
        if not prices or not universe:
            return "Error: no data returned for the given range."
        out = run_backtest(
            prices, universe, strategy=strategy, use_kmomentum=True, year_tax_table=True
        )
        lines = [f"# K-momentum backtest: {strategy} ({start}..{end})"]
        lines.extend(_summary_block("Summary (OOS-equivalent window)", out))
        lines.append(
            "Survivorship note: universe is start-date constituents; "
            "delisted names may be missing."
        )
        return "\n".join(lines)


class KmomentumWfoTool:
    """Run anchored walk-forward validation and quote fold metrics."""

    name = "kmomentum_wfo"
    description = (
        "Walk-forward validate a K-momentum strategy "
        "and quote per-fold Sharpe/MDD plus WFO efficiency."
    )

    async def execute(self, query: str = "", **kwargs: str) -> str:
        params = _parse_query(query)
        params.update(kwargs)
        strategy = params.get("strategy", "")
        start = params.get("start", "")
        end = params.get("end", "")
        if strategy not in STRATEGIES:
            return f"Error: unknown strategy '{strategy}'. Use one of: {', '.join(STRATEGIES)}."
        if not start or not end:
            return "Error: query must include start=YYYY-MM-DD and end=YYYY-MM-DD."
        prices, universe = load_validation_data(start, end)
        if not prices or not universe:
            return "Error: no data returned for the given range."
        all_dates = sorted(universe)
        windows = build_wf_windows(all_dates)
        lines = [f"# K-momentum WFO: {strategy} ({start}..{end})"]
        if not windows:
            lines.append("WFO: no complete folds for this range (need IS 365d + OOS 90d + purge).")
            return "\n".join(lines)
        efficiencies: list[float] = []
        for w in windows:
            is_prices, is_universe = _slice_range(prices, universe, w.is_start, w.is_end)
            oos_prices, oos_universe = _slice_range(prices, universe, w.oos_start, w.oos_end)
            if not is_prices or not oos_prices:
                continue
            is_out = run_backtest(
                is_prices, is_universe, strategy=strategy, use_kmomentum=True, year_tax_table=True
            )
            oos_out = run_backtest(
                oos_prices, oos_universe, strategy=strategy, use_kmomentum=True, year_tax_table=True
            )
            is_sharpe = is_out.summary.sharpe_ratio
            oos_sharpe = oos_out.summary.sharpe_ratio
            eff = oos_sharpe / is_sharpe if is_sharpe else 0.0
            efficiencies.append(eff)
            lines.append(f"## Fold {w.fold} ({w.oos_start}..{w.oos_end})")
            lines.append(f"- IS Sharpe: {is_out.summary.sharpe_ratio:.2f}")
            lines.append(f"- OOS Sharpe: {oos_out.summary.sharpe_ratio:.2f}")
            lines.append(f"- OOS MDD: {oos_out.summary.max_drawdown_pct:.2f}%")
            lines.append(f"- WFO efficiency (OOS/IS): {eff:.2f}")
        if efficiencies:
            avg_eff = sum(efficiencies) / len(efficiencies)
            lines.append(
                f"## WFO summary: {len(efficiencies)} folds, mean efficiency {avg_eff:.2f}"
            )
        return "\n".join(lines)
