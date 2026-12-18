"""H-018 개별주 매도세, 인과 신호 게이트, prefix 불변성 단위 테스트."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pandas as pd

from src.research.h017_core import H017Cost
from src.research.h018_signals import (
    H018_DEFAULT_CONFIG,
    H018_SELL_TAX,
    H018SignalContext,
    build_h018_indicators_and_signals,
)

EXPECTED_ETF_SELL = 99_785
EXPECTED_STOCK_SELL = 99_535
EXPECTED_STOCK_RT = 0.0068
TOL = 1e-9


def _make_ohlcv(closes: list[float], start: str = "2019-01-01") -> pd.DataFrame:
    dates = pd.bdate_range(start=start, periods=len(closes))
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": [200_000.0] * len(closes),
        },
        index=dates,
    )


def test_h017_cost_with_sell_tax() -> None:
    """sell_tax 지정 시 매도 체결가와 roundtrip_cost에 정확히 반영된다."""
    etf_cost = H017Cost()
    stock_cost = H017Cost(sell_tax=H018_SELL_TAX)
    assert etf_cost.sell_price(100_000) == EXPECTED_ETF_SELL
    assert stock_cost.sell_price(100_000) == EXPECTED_STOCK_SELL
    assert abs(stock_cost.roundtrip_cost - EXPECTED_STOCK_RT) < TOL


def test_build_h018_signals_gates_regime_and_qmj() -> None:
    """CoreRegime BEAR 또는 QMJ 미달 종목은 Donchian 60일 돌파여도 진입 신호가 차단된다."""
    n_days = 260
    bench_up = _make_ohlcv([10_000.0 + i * 10.0 for i in range(n_days)])
    bench_down = _make_ohlcv([10_000.0 - i * 10.0 for i in range(n_days)])

    stock_closes = [20_000.0] * n_days
    stock_closes[250] = 21_600.0
    stock_df = _make_ohlcv(stock_closes)

    snap_day = date(2019, 1, 1)
    baskets = {snap_day: (["005930"], [])}
    qmj_good = {
        "005930": [
            SimpleNamespace(
                available_date=date(2019, 11, 1),
                operating_income=1_000_000_000.0,
                debt_ratio=50.0,
            )
        ]
    }

    _, sig_on, _ = build_h018_indicators_and_signals(
        {"005930": stock_df},
        H018SignalContext(
            bench=bench_up,
            baskets=baskets,
            qmj_by_code=qmj_good,  # type: ignore[arg-type]
            cfg=H018_DEFAULT_CONFIG,
        ),
    )
    _, sig_off, _ = build_h018_indicators_and_signals(
        {"005930": stock_df},
        H018SignalContext(
            bench=bench_down,
            baskets=baskets,
            qmj_by_code=qmj_good,  # type: ignore[arg-type]
            cfg=H018_DEFAULT_CONFIG,
        ),
    )
    _, sig_no_qmj, _ = build_h018_indicators_and_signals(
        {"005930": stock_df},
        H018SignalContext(bench=bench_up, baskets=baskets, qmj_by_code={}, cfg=H018_DEFAULT_CONFIG),
    )

    breakout_day = stock_df.index[250]
    assert bool(sig_on["005930"].loc[breakout_day]) is True
    assert bool(sig_off["005930"].loc[breakout_day]) is False
    assert bool(sig_no_qmj["005930"].loc[breakout_day]) is False
