"""
Tests for src.backtest.engine — Backtest engine and CostModel.

Creates small synthetic datasets with known profitable/unprofitable
scenarios to validate cost application and metric computation.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from src.backtest.engine import (
    COMMISSION_RATE,
    SLIPPAGE_RATE,
    TAX_RATE_SELL,
    BacktestSummary,
    CostModel,
    run_backtest,
)


# ── Fixtures ──────────────────────────────────────────────────────────


@pytest.fixture
def cost() -> CostModel:
    return CostModel()


@pytest.fixture
def flat_prices() -> dict[str, pd.DataFrame]:
    """100 days of flat OHLCV — should produce no trades."""
    dates = pd.date_range(start="2024-01-01", periods=100, freq="D")
    df = pd.DataFrame(
        {
            "open": 50000,
            "high": 51000,
            "low": 49000,
            "close": 50000,
            "volume": 1000000,
        },
        index=dates,
    )
    return {"005930": df}


@pytest.fixture
def uptrend_prices() -> dict[str, pd.DataFrame]:
    """Strong uptrend — entry rules should trigger and produce profits."""
    dates = pd.date_range(start="2024-01-01", periods=100, freq="D")
    np.random.seed(42)
    close = 10000 + np.cumsum(np.random.normal(2, 5, 100))
    close = np.maximum(close, 100)
    df = pd.DataFrame(
        {
            "open": close - 1,
            "high": close + 3,
            "low": close - 3,
            "close": close,
            "volume": np.random.randint(500000, 2000000, 100),
        },
        index=dates,
    )
    return {"005930": df}


@pytest.fixture
def universe() -> dict[date, list[str]]:
    dates = pd.date_range(start="2024-01-01", periods=100, freq="D")
    return {d.date(): ["005930"] for d in dates}


# ── CostModel tests ───────────────────────────────────────────────────


class TestCostModel:
    """Tests for transaction cost computation."""

    def test_buy_cost_increases_price(self, cost: CostModel) -> None:
        raw = 50000
        adjusted = cost.buy_cost(raw)
        assert adjusted > raw

    def test_sell_cost_decreases_price(self, cost: CostModel) -> None:
        raw = 50000
        adjusted = cost.sell_cost(raw)
        assert adjusted < raw

    def test_buy_cost_matches_expected(self, cost: CostModel) -> None:
        """Commission 0.015% + slippage 0.2% = 0.215% total on buy."""
        raw = 100000
        expected = int(raw * (1.0 + COMMISSION_RATE + SLIPPAGE_RATE))
        assert cost.buy_cost(raw) == expected

    def test_sell_cost_matches_expected(self, cost: CostModel) -> None:
        """Commission 0.015% + tax 0.3% + slippage 0.2% = 0.515% on sell."""
        raw = 100000
        expected = int(raw * (1.0 - COMMISSION_RATE - TAX_RATE_SELL - SLIPPAGE_RATE))
        assert cost.sell_cost(raw) == expected

    def test_round_trip_costs(self, cost: CostModel) -> None:
        """Buy at 50000, sell at 51000 — profit is reduced by costs."""
        buy = cost.buy_cost(50000)
        sell = cost.sell_cost(51000)
        profit = sell - buy
        # Without costs: 1000 profit; with costs it should be less
        assert profit < 1000
        # But still positive for a 2% move
        assert profit > 0


# ── Backtest engine tests ─────────────────────────────────────────────


class TestRunBacktest:
    """Integration tests for the full backtest engine."""

    def test_empty_universe(self) -> None:
        """Given empty universe, returns zero-result output."""
        output = run_backtest({}, {})
        assert output.summary.total_trades == 0
        assert output.summary.net_return_pct == 0.0

    def test_flat_market_no_trades(self, flat_prices: dict[str, pd.DataFrame], universe: dict[date, list[str]]) -> None:
        """Given flat prices, no entry signals trigger."""
        output = run_backtest(flat_prices, universe)
        assert output.summary.total_trades == 0

    def test_returns_backtest_output(self, uptrend_prices: dict[str, pd.DataFrame], universe: dict[date, list[str]]) -> None:
        """Given uptrend prices, returns valid BacktestOutput."""
        output = run_backtest(uptrend_prices, universe, capital=10_000_000)
        assert output.summary.total_trades >= 0
        assert len(output.equity_curve) > 0

    def test_output_has_equity_curve(self, flat_prices: dict[str, pd.DataFrame], universe: dict[date, list[str]]) -> None:
        """Given any input, equity_curve is a DataFrame with 'equity' column."""
        output = run_backtest(flat_prices, universe)
        assert "equity" in output.equity_curve.columns


class TestBacktestSummary:
    """Tests for the BacktestSummary computations."""

    def test_summary_dict_all_fields_present(self) -> None:
        """Given a valid summary, all expected fields are present."""
        s = BacktestSummary(
            net_return_pct=5.0,
            cagr_pct=10.0,
            max_drawdown_pct=-3.0,
            sharpe_ratio=1.2,
            hit_ratio_pct=60.0,
            total_trades=10,
            total_profit_krw=500000,
            total_fees_krw=20000,
            avg_hold_days=7.5,
        )
        d = s.to_dict()
        assert d["net_return_pct"] == 5.0
        assert d["sharpe_ratio"] == 1.2
        assert d["total_trades"] == 10
        assert d["hit_ratio_pct"] == 60.0


# ── Edge cases ────────────────────────────────────────────────────────


class TestBacktestEdgeCases:
    """Tests for edge cases in backtest engine."""

    def test_single_date_returns_empty(self) -> None:
        """Given a single date, no trades occur."""
        d = date(2024, 1, 1)
        prices = {"005930": _make_df(date(2024, 1, 1), 100)}
        universe = {d: ["005930"]}
        output = run_backtest(prices, universe)
        assert output.summary.total_trades == 0

    def test_short_history_no_signal(self) -> None:
        """Given < 60 rows of history, entry rules never trigger."""
        dates = pd.date_range(start="2024-01-01", periods=30, freq="D")
        df = pd.DataFrame(
            {"open": 100, "high": 110, "low": 90, "close": 100, "volume": 1000000},
            index=dates,
        )
        universe = {d.date(): ["005930"] for d in dates}
        output = run_backtest({"005930": df}, universe)
        assert output.summary.total_trades == 0


# ── Transaction-cost ledger ───────────────────────────────────────────


def _s003_round_trip_prices() -> dict[str, pd.DataFrame]:
    dates = pd.date_range(start="2024-01-01", periods=110, freq="D")
    close = [10000.0] * 80
    close += [10000.0 * (1.0 + 0.01 * i) for i in range(1, 21)]
    last = close[-1]
    close += [last * (1.0 - 0.013 * i) for i in range(1, 6)]
    close += [close[-1]] * 5
    frame = pd.DataFrame(
        {
            "open": close,
            "high": [c * 1.01 for c in close],
            "low": [c * 0.99 for c in close],
            "close": close,
            "volume": [1_000_000] * len(close),
        },
        index=dates,
    )
    return {"005930": frame}


def test_total_fees_are_recorded_for_a_round_trip() -> None:
    prices = _s003_round_trip_prices()
    universe = {d.date(): ["005930"] for d in prices["005930"].index}
    out = run_backtest(
        prices, universe, strategy="s003", use_kmomentum=True, year_tax_table=True
    )
    assert out.summary.total_trades == 1
    assert out.summary.total_fees_krw == 12420


def _s003_open_at_end_prices() -> dict[str, pd.DataFrame]:
    dates = pd.date_range(start="2024-01-01", periods=115, freq="D")
    close = [10000.0] * 80
    close += [10000.0 * (1.0 + 0.01 * i) for i in range(1, 21)]
    last = close[-1]
    close += [last * (1.0 - 0.013 * i) for i in range(1, 6)]
    tail = close[-1]
    close += [tail * (1.0 - 0.001 * i) for i in range(1, 11)]
    frame = pd.DataFrame(
        {
            "open": close,
            "high": [c * 1.01 for c in close],
            "low": [c * 0.99 for c in close],
            "close": close,
            "volume": [1_000_000] * len(close),
        },
        index=dates,
    )
    return {"005930": frame}


def test_final_liquidation_syncs_equity_with_cash() -> None:
    """Given an open position at the last date, equity[-1] reflects post-sale cash."""
    prices = _s003_open_at_end_prices()
    universe = {d.date(): ["005930"] for d in prices["005930"].index}
    out = run_backtest(
        prices, universe, strategy="s003", use_kmomentum=True, year_tax_table=True
    )
    assert out.summary.total_trades == 1
    last_date = prices["005930"].index[-1].date()
    assert out.trades[0].exit_date == last_date
    expected = 10_000_000 + sum(t.profit_krw for t in out.trades)
    assert out.equity_curve["equity"].iloc[-1] == expected


def test_final_suspended_bar_keeps_position_valued() -> None:
    """Given a fully halted final bar, no phantom liquidation occurs."""
    prices = _s003_open_at_end_prices()
    frame = prices["005930"].copy()
    for col in ("open", "high", "low", "close"):
        frame.iloc[-1, frame.columns.get_loc(col)] = 0
    halted = {"005930": frame}
    universe = {d.date(): ["005930"] for d in frame.index}
    halted_out = run_backtest(
        halted, universe, strategy="s003", use_kmomentum=True, year_tax_table=True
    )
    normal_out = run_backtest(
        prices, universe, strategy="s003", use_kmomentum=True, year_tax_table=True
    )
    assert halted_out.summary.total_trades == 0
    assert normal_out.summary.total_trades == 1
    halted_equity = halted_out.equity_curve["equity"].iloc[-1]
    normal_equity = normal_out.equity_curve["equity"].iloc[-1]
    assert halted_equity < normal_equity
    assert halted_equity > 0


def test_zero_cost_model_records_zero_fees() -> None:
    prices = _s003_round_trip_prices()
    universe = {d.date(): ["005930"] for d in prices["005930"].index}
    zero = CostModel(commission_rate=0.0, tax_rate_sell=0.0, slippage_rate=0.0)
    out = run_backtest(
        prices,
        universe,
        strategy="s003",
        use_kmomentum=True,
        year_tax_table=False,
        cost=zero,
    )
    assert out.summary.total_fees_krw == 0


# ── Helpers ───────────────────────────────────────────────────────────


def _make_df(start: date, close_price: int, days: int = 60) -> pd.DataFrame:
    dates = pd.date_range(start=start - timedelta(days=days - 1), periods=days, freq="D")
    return pd.DataFrame(
        {"open": close_price, "high": close_price + 10, "low": close_price - 10, "close": close_price, "volume": 1000000},
        index=dates,
    )
