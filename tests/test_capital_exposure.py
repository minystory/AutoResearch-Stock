"""capital_exposure_pct 단위 테스트 (엔진 무변경, 출력 재현용)."""
from __future__ import annotations

from datetime import date

import pandas as pd

from scripts.compare_kmomentum_s003 import capital_exposure_pct
from src.backtest.engine import run_backtest
from src.backtest.summary import BacktestOutput, BacktestSummary

FULL_ALLOCATION_PCT = 100.0


def _output(*, invested: tuple[float, ...] = (0.0, 5_000_000.0, 5_000_000.0)) -> BacktestOutput:
    dates = [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)]
    equity = pd.DataFrame(
        {"date": dates, "equity": [10_000_000.0, 10_000_000.0, 10_100_000.0]}
    ).set_index("date")


def _output(*, invested: tuple[float, ...] = (0.0, 5_000_000.0, 5_000_000.0)) -> BacktestOutput:
    dates = [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)]
    equity = pd.DataFrame({"date": dates, "equity": [10_000_000.0, 10_000_000.0, 10_100_000.0]}).set_index("date")
    summary = BacktestSummary(
        net_return_pct=1.0,
        cagr_pct=1.0,
        max_drawdown_pct=0.0,
        sharpe_ratio=0.0,
        hit_ratio_pct=0.0,
        total_trades=0,
        total_profit_krw=0,
        total_fees_krw=0,
        avg_hold_days=0.0,
    )
    return BacktestOutput(
        summary=summary,
        equity_curve=equity,
        trades=[],
        invested=invested,
    )


def test_capital_exposure_averages_daily_invested_ratio() -> None:
    out = _output()
    days = [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)]
    # (0 + 50 + 49.5...) / 3 → 약 33.17
    assert capital_exposure_pct(out, days, days[0], days[-1]) == round(
        (0.0 + 50.0 + 5_000_000.0 / 10_100_000.0 * 100.0) / 3, 2
    )


def test_capital_exposure_empty_window_returns_zero() -> None:
    out = _output()
    assert capital_exposure_pct(out, [], date(2024, 1, 2), date(2024, 1, 4)) == 0.0


def test_capital_exposure_missing_invested_returns_zero() -> None:
    out = _output(invested=())
    days = [date(2024, 1, 2), date(2024, 1, 3)]
    assert capital_exposure_pct(out, days, days[0], days[-1]) == 0.0


def test_engine_records_daily_invested_values() -> None:
    prices = {
        "005930": pd.DataFrame(
            {
                "open": [10000.0] * 70,
                "high": [10100.0] * 70,
                "low": [9900.0] * 70,
                "close": [10000.0] * 70,
                "volume": [1000000] * 70,
            },
            index=pd.date_range("2024-01-01", periods=70, freq="D"),
        )
    }
    universe = {d.date(): ["005930"] for d in prices["005930"].index}
    out = run_backtest(prices, universe)
    assert len(out.invested) == len(out.equity_curve)
    assert 0.0 <= capital_exposure_pct(
        out,
        list(out.equity_curve.index),
        out.equity_curve.index[0],
        out.equity_curve.index[-1],
    ) <= FULL_ALLOCATION_PCT
