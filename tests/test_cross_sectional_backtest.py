"""위험조정 단면 모멘텀 + 턴오버 버퍼 백테스트 테스트."""
from __future__ import annotations

import pandas as pd

from src.backtest.cross_sectional import run_cross_sectional_backtest
from src.rule_engine.alpha_candidates import score_risk_adj_momentum

FLAT_CLOSE = 10_000.0
TOP_K = 2
BUFFER_RANK = 3
REBALANCE_DAYS = 10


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
