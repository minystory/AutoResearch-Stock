"""일반화 단기 평균회귀(short_reversion) 후보 테스트."""
from __future__ import annotations

import pandas as pd

from src.backtest.engine import run_backtest
from src.rule_engine.alpha_candidates import (
    exit_short_reversion,
    score_short_reversion,
    signal_short_reversion,
)

UP_DAYS = 125
DIP_PCT = 0.985
EXIT_TEST_BARS = 30
LAST_BAR = 29
FLAT_CLOSE = 100.0
CRASH_CLOSE = 94.0
RECOVERY_CLOSE = 106.0
WEAK_CLOSE = 98.0
ENTRY_PRICE = 100.0
MAX_HOLD_BARS = 5

def _frame(
    closes: list[float], volume: float = 300_000.0, start: str = "2024-01-01"
) -> pd.DataFrame:
    idx = pd.bdate_range(start, periods=len(closes))
    opens = [closes[0], *closes[:-1]]
    return pd.DataFrame(
        {
            "open": opens,
            "high": [max(o, c) for o, c in zip(opens, closes, strict=True)],
            "low": [min(o, c) for o, c in zip(opens, closes, strict=True)],
            "close": closes,
            "volume": [volume] * len(closes),
        },
        index=idx,
    )


def _dip_closes(base: float = 30_000.0, step: float = 200.0) -> list[float]:
    closes = [base + step * i for i in range(UP_DAYS)]
    price = closes[-1]
    for _ in range(5):
        price *= DIP_PCT
        closes.append(price)
    return closes


def test_short_reversion_requires_uptrend_liquidity_and_oversold_dip() -> None:
    frame = _frame(_dip_closes())
    assert signal_short_reversion(frame) == "BUY"
    assert score_short_reversion(frame) is not None

    down = [60_000.0 - 200.0 * i for i in range(UP_DAYS + 5)]
    assert signal_short_reversion(_frame(down)) == "HOLD"

    thin = _frame(_dip_closes(), volume=1_000.0)
    assert signal_short_reversion(thin) == "HOLD"

    halted = _frame(_dip_closes())
    halted.iloc[-3, halted.columns.get_loc("open")] = 0.0
    assert signal_short_reversion(halted) == "HOLD"


def test_short_reversion_exits_on_ma5_recovery_and_5d_time_stop() -> None:
    base = [FLAT_CLOSE] * EXIT_TEST_BARS

    crashed = _frame([c if i != LAST_BAR else CRASH_CLOSE for i, c in enumerate(base)])
    assert exit_short_reversion(ENTRY_PRICE, crashed, bars_held=2) == "EXIT"

    recovered = _frame([c if i != LAST_BAR else RECOVERY_CLOSE for i, c in enumerate(base)])
    assert exit_short_reversion(ENTRY_PRICE, recovered, bars_held=1) == "EXIT"

    stale = _frame(base)
    assert exit_short_reversion(ENTRY_PRICE, stale, bars_held=MAX_HOLD_BARS) == "EXIT"

    holding = _frame([c if i != LAST_BAR else WEAK_CLOSE for i, c in enumerate(base)])
    assert exit_short_reversion(ENTRY_PRICE, holding, bars_held=2) == "HOLD"


def test_short_reversion_backtest_completes_within_five_days() -> None:
    prices = {"005930": _frame(_dip_closes(), start="2023-01-01")}
    days = sorted({ts.date() for ts in prices["005930"].index})
    universe = {day: ["005930"] for day in days}
    out = run_backtest(
        prices, universe, strategy="short_reversion", use_kmomentum=True
    )
    assert out.summary.total_trades >= 1
    for trade in out.trades:
        assert (trade.exit_date - trade.entry_date).days <= MAX_HOLD_BARS


def test_short_reversion_holds_through_bars_and_time_stops() -> None:
    closes = [30_000.0 + 200.0 * i for i in range(120)]
    price = closes[-1]
    for _ in range(5):
        price *= DIP_PCT
        closes.append(price)
    closes.extend([closes[-1]] * 25)
    prices = {"005930": _frame(closes, start="2023-01-01")}
    days = sorted({ts.date() for ts in prices["005930"].index})
    universe = {day: ["005930"] for day in days}
    out = run_backtest(
        prices, universe, strategy="short_reversion", use_kmomentum=True
    )
    assert out.summary.total_trades >= 1
    for trade in out.trades:
        assert (trade.exit_date - trade.entry_date).days <= MAX_HOLD_BARS
    assert any(t.exit_reason.value == "time_stop" for t in out.trades)
