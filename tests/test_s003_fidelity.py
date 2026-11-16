"""S-003 live-fidelity 비교기 테스트 (고정 5종목·고정 10주·실전 비용)."""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from src.research.s003_fidelity import (
    FIXED_BENCHMARK_CODES,
    benchmark_return_20d,
    fixed_lot_quantity,
    net_pnl,
    run_fixed_lot,
)

EXPECTED_LOT = 10
EXPECTED_TRADES = 5


def test_live_fidelity_constants_match_paper_trading() -> None:
    assert FIXED_BENCHMARK_CODES == ("005930", "000660", "005380", "000270", "035420")
    assert fixed_lot_quantity() == EXPECTED_LOT


def test_benchmark_uses_mean_of_closes_not_mean_of_returns() -> None:
    idx = pd.date_range("2024-01-01", periods=21, freq="D")
    a = pd.Series([1000.0] * 20 + [1100.0], index=idx)
    b = pd.Series([100.0] * 21, index=idx)
    closes = {code: (a if code == "005930" else b) for code in FIXED_BENCHMARK_CODES}

    result = benchmark_return_20d(closes, date(2024, 1, 21))

    # 5종목 종가 단순평균: now 300, then 280 (2종목 기대값 600/550과 다름).
    assert result == pytest.approx((300.0 / 280.0 - 1.0) * 100.0)


def test_missing_symbol_returns_none() -> None:
    idx = pd.date_range("2024-01-01", periods=21, freq="D")
    closes = {
        code: pd.Series([100.0] * 21, index=idx)
        for code in FIXED_BENCHMARK_CODES
        if code != "035420"
    }
    assert benchmark_return_20d(closes, date(2024, 1, 21)) is None


def test_net_pnl_replicates_live_cost_model() -> None:
    assert net_pnl(10000.0, 11000.0, 10) == pytest.approx(9659.95)


def _ohlcv(closes: list[float]) -> pd.DataFrame:
    idx = pd.date_range("2024-01-01", periods=len(closes), freq="D")
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": [1_000_000] * len(closes),
        },
        index=idx,
    )


def _s003_path() -> list[float]:
    close = [10000.0] * 80
    close += [10000.0 * (1.0 + 0.01 * i) for i in range(1, 21)]
    last = close[-1]
    close += [last * (1.0 - 0.013 * i) for i in range(1, 6)]
    close += [close[-1]] * 5
    return close


def test_run_fixed_lot_enters_all_five_with_live_costs() -> None:
    prices = {code: _ohlcv(_s003_path()) for code in FIXED_BENCHMARK_CODES}
    result = run_fixed_lot(prices, date(2024, 1, 1), date(2024, 12, 31))

    assert len(result.trades) == EXPECTED_TRADES
    for trade in result.trades:
        assert trade.net_pnl == pytest.approx(net_pnl(trade.entry_open, trade.exit_close))
    assert result.net_pnl == pytest.approx(sum(t.net_pnl for t in result.trades))
