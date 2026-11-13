"""
Tests for k-momentum backtest integration (Task 4).

Entry/exit dispatch by strategy, KR execution rules (limit-up deferral,
VI slippage), yearly sell-tax table, and Profit Factor reporting.
"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.backtest.engine import run_backtest
from src.backtest.summary import TradeRecord, regime_split_summary
from src.rule_engine.exit import ExitReason


def _frame(close: np.ndarray, volume: np.ndarray, start: str) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "open": close - 10,
            "high": close + 30,
            "low": close - 30,
            "close": close,
            "volume": volume,
        },
        index=pd.date_range(start=start, periods=len(close), freq="D"),
    )


@pytest.fixture
def prices_2stocks() -> dict[str, pd.DataFrame]:
    """Stock A spikes then crashes (one volume-momentum round trip);
    stock B is flat and never signals."""
    n = 70
    a_close = np.full(n, 10000.0)
    a_close[60] = 10150.0
    a_close[61:] = np.linspace(10150, 8500, n - 61)
    a_vol = np.full(n, 1_000_000.0)
    a_vol[60] = 5_000_000.0
    b_close = np.full(n, 5000.0)
    return {
        "A": _frame(a_close, a_vol, "2026-01-01"),
        "B": _frame(b_close, np.full(n, 500_000.0), "2026-01-01"),
    }


@pytest.fixture
def universe_2d(prices_2stocks: dict[str, pd.DataFrame]) -> dict[date, list[str]]:
    dates = [d.date() for d in prices_2stocks["A"].index]
    return {d: ["A", "B"] for d in dates}


@pytest.fixture
def limit_up_prices() -> dict[str, pd.DataFrame]:
    """Signal day spikes, execution day locks limit-up -> must defer (0 trades)."""
    n = 70
    close = np.full(n, 10000.0)
    close[60] = 10150.0
    close[61] = 13190.0
    close[62:] = 13190.0
    vol = np.full(n, 1_000_000.0)
    vol[60] = 5_000_000.0
    df = _frame(close, vol, "2026-01-01")
    df.iloc[61, df.columns.get_loc("high")] = 13200.0
    return {"A": df}


@pytest.fixture
def limit_up_universe(limit_up_prices: dict[str, pd.DataFrame]) -> dict[date, list[str]]:
    dates = [d.date() for d in limit_up_prices["A"].index]
    return {d: ["A"] for d in dates}


def test_kmomentum_backtest_uses_next_open(
    prices_2stocks: dict[str, pd.DataFrame], universe_2d: dict[date, list[str]]
) -> None:
    out = run_backtest(prices_2stocks, universe_2d, strategy="volume_momentum", use_kmomentum=True)
    assert isinstance(out.trades, list) and out.equity_curve is not None
    assert out.summary.profit_factor >= 0.0


def test_limit_up_defers_entry(
    limit_up_prices: dict[str, pd.DataFrame], limit_up_universe: dict[date, list[str]]
) -> None:
    out = run_backtest(
        limit_up_prices, limit_up_universe, strategy="volume_momentum", use_kmomentum=True
    )
    assert len(out.trades) == 0


def test_kmomentum_exit_records_trade(
    prices_2stocks: dict[str, pd.DataFrame], universe_2d: dict[date, list[str]]
) -> None:
    out = run_backtest(prices_2stocks, universe_2d, strategy="volume_momentum", use_kmomentum=True)
    assert len(out.trades) >= 1
    assert out.trades[0].exit_date > out.trades[0].entry_date


def test_year_tax_table_changes_sell_proceeds(
    prices_2stocks: dict[str, pd.DataFrame], universe_2d: dict[date, list[str]]
) -> None:
    base = run_backtest(prices_2stocks, universe_2d, strategy="volume_momentum", use_kmomentum=True)
    assert len(base.trades) >= 1
    taxed = run_backtest(
        prices_2stocks,
        universe_2d,
        strategy="volume_momentum",
        use_kmomentum=True,
        year_tax_table=True,
    )
    assert len(taxed.trades) == len(base.trades)
    assert taxed.summary.total_profit_krw > base.summary.total_profit_krw  # 2026: 0.20% < 0.30%


def test_unknown_kmomentum_strategy_raises(
    prices_2stocks: dict[str, pd.DataFrame], universe_2d: dict[date, list[str]]
) -> None:
    with pytest.raises(ValueError, match="unknown k-momentum strategy"):
        run_backtest(prices_2stocks, universe_2d, strategy="nope", use_kmomentum=True)


def test_zero_open_bar_is_skipped() -> None:
    """A suspended bar (open=0) must not produce a division-by-zero crash."""
    n = 70
    close = np.full(n, 10000.0)
    close[60] = 10150.0
    volume = np.full(n, 1_000_000.0)
    volume[60] = 5_000_000.0
    df = _frame(close, volume, "2026-01-01")
    df.iloc[61, df.columns.get_loc("open")] = 0.0
    prices = {"A": df}
    universe = {d.date(): ["A"] for d in df.index}
    out = run_backtest(prices, universe, strategy="volume_momentum", use_kmomentum=True)
    assert len(out.trades) == 0


def test_kmomentum_default_strategy_rejected(
    prices_2stocks: dict[str, pd.DataFrame], universe_2d: dict[date, list[str]]
) -> None:
    with pytest.raises(ValueError, match="unknown k-momentum strategy"):
        run_backtest(prices_2stocks, universe_2d, use_kmomentum=True)


def test_s003_dispatch_runs(
    prices_2stocks: dict[str, pd.DataFrame], universe_2d: dict[date, list[str]]
) -> None:
    out = run_backtest(prices_2stocks, universe_2d, strategy="s003", use_kmomentum=True)
    assert isinstance(out.trades, list) and out.equity_curve is not None


def test_kmomentum_with_regime_entry_conflicts(
    prices_2stocks: dict[str, pd.DataFrame], universe_2d: dict[date, list[str]]
) -> None:
    with pytest.raises(ValueError, match="mutually exclusive"):
        run_backtest(
            prices_2stocks, universe_2d, strategy="vcp", use_kmomentum=True, use_regime_entry=True
        )


def test_regime_split_groups_by_200ma() -> None:
    idx = pd.date_range("2024-01-01", periods=300, freq="D")
    market = pd.Series(np.linspace(100.0, 200.0, 300), index=idx)
    trades = [
        TradeRecord(
            "A", idx[250].date(), idx[260].date(), 100, 110, ExitReason.TIME_STOP, 10.0, 1000
        ),
        TradeRecord(
            "B", idx[10].date(), idx[20].date(), 100, 90, ExitReason.STOP_LOSS, -10.0, -1000
        ),
    ]
    out = regime_split_summary(trades, market)
    assert out["above_200ma"]["trades"] == 1
    assert out["below_200ma"]["trades"] == 0
    assert out["unknown"]["trades"] == 1  # MA200 undefined on day 10
