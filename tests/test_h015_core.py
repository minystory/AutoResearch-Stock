"""H-015 핵심 설정·비용·지표·신호 단위 테스트."""

from __future__ import annotations

import math

import pandas as pd

from src.research.h015_core import (
    ADTV_FLOOR,
    JITTER_CONFIGS,
    H015Config,
    H015Cost,
    compute_indicators,
    compute_signal_series,
)

SYNTHETIC_BARS = 60
HIGH_VOLUME = 1_000_000.0
LOW_VOLUME = 1_000.0
BASE_PRICE = 10_000
EXPECTED_ROUNDTRIP_LOSS = 0.004295
ROUNDTRIP_TOLERANCE = 0.0001
SIGNAL_BAR_POS = 38


def _synthetic_ohlcv(bars: int = SYNTHETIC_BARS, volume: float = HIGH_VOLUME) -> pd.DataFrame:
    """위치 38 부근에서 ZLR 신호를 발생시키는 합성 60봉 OHLCV를 만든다."""
    typical = [
        10_000.0 + 6.0 * i + 300.0 * math.sin(i / 7.0 + 1.5) + 100.0 * math.sin(i / 2.0 + 4.5)
        for i in range(bars)
    ]
    index = pd.bdate_range("2016-02-15", periods=bars)
    return pd.DataFrame(
        {
            "open": typical,
            "high": typical,
            "low": typical,
            "close": typical,
            "volume": [volume] * bars,
        },
        index=index,
    )


def test_cost_buy_sell_roundtrip_is_0_43pct() -> None:
    cost = H015Cost()
    bought = cost.buy_price(BASE_PRICE)
    sold = cost.sell_price(BASE_PRICE)

    assert isinstance(bought, int)
    assert isinstance(sold, int)
    assert bought > BASE_PRICE
    assert sold < BASE_PRICE

    roundtrip_loss = 1.0 - (sold / bought)
    assert math.isclose(roundtrip_loss, EXPECTED_ROUNDTRIP_LOSS, abs_tol=ROUNDTRIP_TOLERANCE)


def test_compute_indicators_columns_and_dtypes() -> None:
    frame = _synthetic_ohlcv()
    ind = compute_indicators(frame)

    expected_cols = {
        "open",
        "high",
        "low",
        "close",
        "volume",
        "cci9",
        "adtv20",
        "tradable",
        "signal_raw",
    }
    assert expected_cols.issubset(set(ind.columns))
    assert ind.index.equals(frame.index)
    for col in ("open", "high", "low", "close", "volume"):
        assert ind[col].dtype == float
    assert ind["tradable"].dtype == bool
    assert ind["signal_raw"].dtype == bool
    assert bool(ind["signal_raw"].any()) is True


def test_adtv_floor_and_untradable_excluded() -> None:
    high_df = _synthetic_ohlcv(volume=HIGH_VOLUME)
    high_ind = compute_indicators(high_df)
    assert bool(high_ind["signal_raw"].iloc[SIGNAL_BAR_POS]) is True
    assert float(high_ind["adtv20"].iloc[SIGNAL_BAR_POS]) >= ADTV_FLOOR

    low_df = _synthetic_ohlcv(volume=LOW_VOLUME)
    low_ind = compute_indicators(low_df)
    assert float(low_ind["adtv20"].iloc[SIGNAL_BAR_POS]) < ADTV_FLOOR
    assert bool(low_ind["signal_raw"].iloc[SIGNAL_BAR_POS]) is False

    untradable_df = high_df.copy()
    untradable_df.iloc[SIGNAL_BAR_POS, untradable_df.columns.get_loc("open")] = 0.0
    untradable_ind = compute_indicators(untradable_df)
    assert bool(untradable_ind["tradable"].iloc[SIGNAL_BAR_POS]) is False
    assert bool(untradable_ind["signal_raw"].iloc[SIGNAL_BAR_POS]) is False


def test_compute_signal_series_filters_window() -> None:
    frame = _synthetic_ohlcv()
    cfg = H015Config()
    signal_day = pd.Timestamp(frame.index[SIGNAL_BAR_POS])
    after_signal_start = pd.Timestamp(frame.index[SIGNAL_BAR_POS + 1])
    end_day = pd.Timestamp(frame.index[-1])

    inside = compute_signal_series(frame, cfg, start=signal_day, end=end_day)
    assert inside.dtype == bool
    assert inside.index.equals(frame.index)
    assert bool(inside.iloc[SIGNAL_BAR_POS]) is True

    excluded = compute_signal_series(frame, cfg, start=after_signal_start, end=end_day)
    assert bool(excluded.iloc[: SIGNAL_BAR_POS + 1].any()) is False
    assert bool(excluded.iloc[SIGNAL_BAR_POS]) is False

    before_end = pd.Timestamp(frame.index[SIGNAL_BAR_POS - 1])
    excluded_after_end = compute_signal_series(
        frame, cfg, start=pd.Timestamp(frame.index[0]), end=before_end
    )
    assert bool(excluded_after_end.iloc[SIGNAL_BAR_POS]) is False


def test_jitter_configs_match_prereg() -> None:
    expected = (
        H015Config(cci_period=10),
        H015Config(trend_level=110.0),
        H015Config(sustain_window=5),
        H015Config(max_hold_days=15),
    )
    assert expected == JITTER_CONFIGS
