"""위험조정 단면 모멘텀 + 턴오버 버퍼 백테스트 테스트."""
from __future__ import annotations

from typing import Any, cast

import pandas as pd
import pytest

from src.backtest.cross_sectional import run_cross_sectional_backtest
from src.rule_engine.alpha_candidates import score_risk_adj_momentum

FLAT_CLOSE = 10_000.0
TOP_K = 2
BUFFER_RANK = 3
REBALANCE_DAYS = 10
EXPECTED_REBALANCES = 4
HALF_CAPITAL = 5_000_000.0


def _frame(closes: list[float], start: str = "2024-01-01") -> pd.DataFrame:
    idx = pd.bdate_range(start, periods=len(closes))
    opens = [closes[0], *closes[:-1]]
    return pd.DataFrame(
        {
            "open": opens,
            "high": [max(o, c) for o, c in zip(opens, closes, strict=True)],
            "low": [min(o, c) for o, c in zip(opens, closes, strict=True)],
            "close": closes,
            "volume": [1_000_000] * len(closes),
        },
        index=idx,
    )


def test_risk_adj_momentum_penalizes_high_volatility_stock() -> None:
    smooth = [100.0 * (1.0 + 0.003 * i) for i in range(61)]
    noisy = [100.0 * (1.0 + 0.0025 * i) for i in range(41)]
    price = noisy[-1]
    for i in range(20):
        price *= 1.02 if i % 2 == 0 else 0.98
        noisy.append(price)
    scale = smooth[-1] / noisy[-1]
    noisy = [p * scale for p in noisy]
    calm = score_risk_adj_momentum(_frame(smooth))
    shaky = score_risk_adj_momentum(_frame(noisy))
    assert calm is not None and shaky is not None
    assert calm > shaky


def test_rebalance_buffer_preserves_top_m_without_extra_fees() -> None:
    idx = pd.bdate_range("2024-01-01", periods=20)
    prices = {code: _frame([FLAT_CLOSE] * 20) for code in ("A", "B", "C")}
    first = pd.Series({"A": 3.0, "B": 2.0, "C": 1.0})
    second = pd.Series({"A": 3.0, "C": 2.0, "B": 1.0})
    panel = pd.DataFrame([first] * 10 + [second] * 10, index=idx)
    universe = {day.date(): ["A", "B", "C"] for day in idx}
    out = run_cross_sectional_backtest(
        prices,
        universe,
        panel,
        top_k=TOP_K,
        buffer_rank=BUFFER_RANK,
        rebalance_days=REBALANCE_DAYS,
    )
    by_code: dict[str, int] = {}
    for trade in out.trades:
        by_code[trade.code] = by_code.get(trade.code, 0) + 1
    assert by_code.get("A", 0) == 1
    assert by_code.get("B", 0) == 1
    assert by_code.get("C", 0) == 0
    assert out.summary.total_trades == TOP_K

    events: list[tuple] = []
    for trade in out.trades:
        events.append((trade.entry_date, 1))
        events.append((trade.exit_date, -1))
    events.sort()
    open_positions = 0
    peak = 0
    for _, delta in events:
        open_positions += delta
        peak = max(peak, open_positions)
    assert peak <= TOP_K


def test_cross_sectional_skips_limit_up_and_halted_on_rebalance() -> None:
    idx = pd.bdate_range("2024-01-01", periods=20)
    prices = {
        "A": _frame([FLAT_CLOSE] * 20),
        "B": _frame([FLAT_CLOSE] * 20),
        "H": _frame([FLAT_CLOSE] * 20),
    }
    halted = prices["H"].copy()
    halted.iloc[1, halted.columns.get_loc("open")] = 0.0
    chases = halted["close"].copy()
    chases.iloc[1] = FLAT_CLOSE * 1.30
    halted["close"] = chases
    prices["H"] = halted
    panel = pd.DataFrame(
        [{"H": 3.0, "A": 2.0, "B": 1.0}] * 20, index=idx
    )
    universe = {day.date(): ["A", "B", "H"] for day in idx}
    out = run_cross_sectional_backtest(
        prices, universe, panel, top_k=1, buffer_rank=1, rebalance_days=20
    )
    assert all(trade.code != "H" for trade in out.trades)
    assert out.summary.total_trades == 1


def test_open_limit_up_mode_checks_open_not_close() -> None:
    idx = pd.bdate_range("2024-01-01", periods=20)
    prices = {
        "A": _frame([100.0, 130.0] + [130.0] * 18),
        "B": _frame([100.0] * 20),
    }
    panel = pd.DataFrame([{"A": 2.0, "B": 1.0}] * 20, index=idx)
    universe = {day.date(): ["A", "B"] for day in idx}

    close_mode = run_cross_sectional_backtest(
        prices, universe, panel, top_k=1, buffer_rank=1, rebalance_days=20
    )
    assert [trade.code for trade in close_mode.trades] == ["B"]
    assert close_mode.diagnostics["skipped_limit_up"] >= 1

    open_mode = run_cross_sectional_backtest(
        prices,
        universe,
        panel,
        top_k=1,
        buffer_rank=1,
        rebalance_days=20,
        limit_up_mode="open",
    )
    assert "A" in [trade.code for trade in open_mode.trades]
    assert open_mode.diagnostics["skipped_limit_up"] == 0

    with pytest.raises(ValueError):
        run_cross_sectional_backtest(
            prices, universe, panel, limit_up_mode=cast("Any", "bad")
        )


def test_regime_exposure_zero_liquidates_and_blocks_new_buys() -> None:
    idx = pd.bdate_range("2024-01-01", periods=20)
    prices = {"A": _frame([10_000.0] * 20), "B": _frame([10_000.0] * 20)}
    panel = pd.DataFrame([{"A": 2.0, "B": 1.0}] * 20, index=idx)
    universe = {day.date(): ["A", "B"] for day in idx}
    exposure = {
        idx[0].date(): 1.0,
        idx[5].date(): 0.0,
        idx[10].date(): 1.0,
        idx[15].date(): 1.0,
    }
    out = run_cross_sectional_backtest(
        prices,
        universe,
        panel,
        top_k=1,
        buffer_rank=1,
        rebalance_days=5,
        regime_exposure=exposure,
    )
    entries = [trade.entry_date for trade in out.trades]
    exits = [trade.exit_date for trade in out.trades]
    assert idx[1].date() in entries
    assert idx[6].date() in exits
    assert idx[11].date() in entries
    assert out.diagnostics["rebalance_count"] == EXPECTED_REBALANCES


def test_regime_exposure_scales_slot_notional() -> None:
    idx = pd.bdate_range("2024-01-01", periods=20)
    prices = {"A": _frame([10_000.0] * 20)}
    panel = pd.DataFrame([{"A": 1.0}] * 20, index=idx)
    universe = {day.date(): ["A"] for day in idx}
    out = run_cross_sectional_backtest(
        prices,
        universe,
        panel,
        top_k=1,
        buffer_rank=1,
        rebalance_days=20,
        capital=10_000_000,
        regime_exposure={idx[0].date(): 0.5},
    )
    assert max(out.invested) <= HALF_CAPITAL
    assert max(out.invested) > 0.0


def test_inv_vol_weights_give_more_shares_to_low_vol_name() -> None:
    idx = pd.bdate_range("2024-01-01", periods=60)
    low_vol = [10_000.0] * 40 + [11_000.0] + [12_000.0] * 19
    high_vol = [10_000.0 + (100.0 if i % 2 else -100.0) for i in range(40)]
    high_vol += [11_000.0] + [12_000.0] * 19
    prices = {
        "LOW": _frame(low_vol),
        "HIGH": _frame(high_vol),
    }
    panel = pd.DataFrame(
        [{"HIGH": 2.0 if day >= idx[40] else float("nan"),
          "LOW": 1.0 if day >= idx[40] else float("nan")} for day in idx],
        index=idx,
    )
    universe = {day.date(): ["HIGH", "LOW"] for day in idx}
    out = run_cross_sectional_backtest(
        prices,
        universe,
        panel,
        top_k=2,
        buffer_rank=2,
        rebalance_days=20,
        weight_scheme="inv_vol",
        vol_lookback=20,
    )
    profits = {trade.code: trade.profit_krw for trade in out.trades}
    assert profits["LOW"] > profits["HIGH"]


def test_diagnostics_counts_price_above_slot() -> None:
    idx = pd.bdate_range("2024-01-01", periods=10)
    prices = {"A": _frame([10_000.0] * 10)}
    panel = pd.DataFrame([{"A": 1.0}] * 10, index=idx)
    universe = {day.date(): ["A"] for day in idx}
    out = run_cross_sectional_backtest(
        prices,
        universe,
        panel,
        top_k=1,
        buffer_rank=1,
        rebalance_days=20,
        capital=1_000,
    )
    assert out.summary.total_trades == 0
    assert out.diagnostics["skipped_price_exceeds_slot"] == 1
    assert out.diagnostics["rebalance_count"] == 1
