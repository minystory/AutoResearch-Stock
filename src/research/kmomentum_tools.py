"""
AutoResearchStock — K-Momentum research validation tools.

LLM-callable wrappers around the backtest engine and walk-forward
validator. Tools never compute strategy scores themselves; they run the
deterministic engine and quote the numbers verbatim into Markdown.
"""
from __future__ import annotations

from datetime import date

import pandas as pd

from src.backtest.engine import run_backtest
from src.backtest.summary import BacktestOutput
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
    start: str, end: str, universe: str = "KOSPI", tickers: list[str] | None = None
) -> tuple[dict[str, pd.DataFrame], dict[date, list[str]]]:
    """Fetch daily OHLCV for a validation window.

    Universe defaults to the KOSPI ticker list as of ``start``.
    Delisted names that no longer return data are skipped, so a
    survivorship bias remains — see the Step-0 gate before trusting
    long-horizon results.
    """
    # 함수 내부 지연 로딩: 수집 시점에 pykrx(pkg_resources 의존성)를 끌어오지 않는다.
    from pykrx import stock as krx  # noqa: PLC0415

    start_key = start.replace("-", "")
    end_key = end.replace("-", "")
    if tickers is None:
        tickers = krx.get_market_ticker_list(start_key, market=universe)
    prices: dict[str, pd.DataFrame] = {}
    for code in tickers:
        try:
            raw = krx.get_market_ohlcv(start_key, end_key, code)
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


def _summary_block(label: str, out: BacktestOutput) -> list[str]:
    s = out.summary
    return [
        f"## {label}",
        f"Sharpe: {s.sharpe_ratio:.2f}",
        f"MDD: {s.max_drawdown_pct:.2f}%",
        f"Profit Factor: {s.profit_factor:.2f}",
        f"Trades: {s.total_trades}",
        f"Net: {s.total_profit_krw} KRW",
    ]


class KmomentumBacktestTool:
    """Run a K-momentum strategy backtest and quote Sharpe/MDD/Profit Factor."""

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
    """Walk-forward validate a K-momentum strategy and quote per-fold Sharpe/MDD."""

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
        # 검증 창 고정: IS 365일·OOS 90일·purge 5일.
        windows = build_wf_windows(all_dates, is_days=365, oos_days=90, purge_days=5)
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
            eff = oos_out.summary.sharpe_ratio / is_sharpe if is_sharpe else 0.0
            efficiencies.append(eff)
            lines.append(f"## Fold {w.fold} ({w.oos_start}..{w.oos_end})")
            lines.append(f"IS Sharpe: {is_sharpe:.2f}")
            lines.append(f"OOS Sharpe: {oos_out.summary.sharpe_ratio:.2f}")
            lines.append(f"OOS MDD: {oos_out.summary.max_drawdown_pct:.2f}%")
            lines.append(f"WFO efficiency (OOS/IS): {eff:.2f}")
        if efficiencies:
            avg_eff = sum(efficiencies) / len(efficiencies)
            lines.append(f"## WFO: {len(efficiencies)} folds, mean efficiency {avg_eff:.2f}")
        return "\n".join(lines)
