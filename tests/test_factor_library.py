"""Strategy Discovery v2 — 사전 등록 팩터 패널·합성팩터 테스트."""
from __future__ import annotations

import time
from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.collector.investor_flow import PitFundamentalRecord
from src.rule_engine.factor_library import (
    DEFAULT_OHLCV_FACTORS,
    PRE_REGISTERED_COMPOSITES,
    build_composite_panel,
    cross_sectional_zscore,
    panel_dist_52w_high,
    panel_flow_persistence_20,
    panel_idio_vol_60,
    panel_low_vol_60,
    panel_mom_6_1,
    panel_pit_quality,
    panel_rev_20,
)

CLIP_LIMIT = 3.0
DEFAULT_REBALANCE_DAYS = 20
PIT_PANEL_TIME_BUDGET_S = 2.0


def _frame(
    closes: list[float],
    *,
    start: str = "2022-01-03",
    volumes: list[float] | None = None,
    highs: list[float] | None = None,
) -> pd.DataFrame:
    idx = pd.bdate_range(start, periods=len(closes))
    opens = [closes[0], *closes[:-1]]
    return pd.DataFrame(
        {
            "open": opens,
            "high": highs if highs is not None else [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": volumes if volumes is not None else [100_000_000.0] * len(closes),
        },
        index=idx,
    )


def _days(df: pd.DataFrame) -> list[date]:
    return [ts.date() for ts in df.index]


def test_mom_6_1_skips_recent_month_and_is_causal() -> None:
    closes = list(100.0 * np.cumprod(np.full(200, 1.002)))
    df = _frame(closes)
    day = df.index[-1].date()
    panel = panel_mom_6_1({"A": df}, [day])
    expected = closes[-22] / closes[-127] - 1.0
    assert panel.loc[pd.Timestamp(day), "A"] == pytest.approx(expected)

    mutated = df.copy()
    mutated.iloc[-10:, mutated.columns.get_loc("close")] *= 5.0
    mutated_panel = panel_mom_6_1({"A": mutated}, [day])
    pd.testing.assert_frame_equal(panel, mutated_panel)

    assert pd.isna(panel_mom_6_1({"A": _frame(closes[:100])}, [df.index[99].date()]).iloc[0, 0])
    illiquid = _frame(closes, volumes=[1.0] * 200)
    assert pd.isna(panel_mom_6_1({"A": illiquid}, [day]).iloc[0, 0])


def test_low_vol_and_rev_match_definitions() -> None:
    rng = np.random.default_rng(3)
    closes = list(100.0 * np.cumprod(1.0 + rng.normal(0.0, 0.01, 80)))
    df = _frame(closes)
    day = df.index[-1].date()
    returns = pd.Series(closes).pct_change().tail(60)
    expected_low_vol = -float(returns.std()) * np.sqrt(252.0)
    assert panel_low_vol_60({"A": df}, [day]).iloc[0, 0] == pytest.approx(expected_low_vol)
    expected_rev = -(closes[-1] / closes[-21] - 1.0)
    assert panel_rev_20({"A": df}, [day]).iloc[0, 0] == pytest.approx(expected_rev)
    assert pd.isna(panel_low_vol_60({"A": _frame(closes[:30])}, [df.index[29].date()]).iloc[0, 0])


def test_dist_52w_high_uses_trailing_high_and_min_history() -> None:
    closes = [100.0 + i for i in range(200)]
    highs = [c * 1.10 for c in closes]
    df = _frame(closes, highs=highs)
    day = df.index[-1].date()
    panel = panel_dist_52w_high({"A": df}, [day])
    expected = closes[-1] / max(highs)
    assert panel.iloc[0, 0] == pytest.approx(expected)
    short = _frame(closes[:100], highs=highs[:100])
    assert pd.isna(panel_dist_52w_high({"A": short}, [short.index[-1].date()]).iloc[0, 0])


def test_idio_vol_is_causal_and_requires_common_history() -> None:
    rng = np.random.default_rng(5)
    n = 140
    market_rets = rng.normal(0.0002, 0.008, n)
    ticker_rets = 2.0 * market_rets + rng.normal(0.0, 0.003, n)
    idx = pd.bdate_range("2022-01-03", periods=n)
    market = pd.DataFrame({"close": 100.0 * np.cumprod(1.0 + market_rets)}, index=idx)
    ticker = pd.DataFrame(
        {
            "open": 100.0 * np.cumprod(1.0 + ticker_rets),
            "high": 100.0 * np.cumprod(1.0 + ticker_rets) * 1.01,
            "low": 100.0 * np.cumprod(1.0 + ticker_rets) * 0.99,
            "close": 100.0 * np.cumprod(1.0 + ticker_rets),
            "volume": [100_000_000.0] * n,
        },
        index=idx,
    )
    day = idx[-10].date()
    panel = panel_idio_vol_60({"A": ticker}, [day], market)
    assert panel.iloc[0, 0] < 0.0

    mutated_ticker = ticker.copy()
    mutated_market = market.copy()
    mutated_ticker.iloc[-9:, mutated_ticker.columns.get_loc("close")] *= 3.0
    mutated_market.iloc[-9:, mutated_market.columns.get_loc("close")] *= 3.0
    mutated_panel = panel_idio_vol_60({"A": mutated_ticker}, [day], mutated_market)
    pd.testing.assert_frame_equal(panel, mutated_panel)

    short = ticker.iloc[:40]
    assert pd.isna(
        panel_idio_vol_60({"A": short}, [short.index[-1].date()], market).iloc[0, 0]
    )


def test_flow_persistence_matches_formula() -> None:
    closes = [10_000.0] * 60
    df = _frame(closes, volumes=[1_000_000.0] * 60)
    flow_idx = df.index[-20:]
    net = pd.Series([1e9] * 10 + [-2e9] * 10, index=flow_idx)
    flow = pd.DataFrame({"net_sum": net})
    day = df.index[-1].date()
    panel = panel_flow_persistence_20({"A": df}, [day], {"A": flow}, window=20)
    adtv = 10_000.0 * 1_000_000.0
    expected = (net.sum() / adtv) * (int((net > 0).sum()) / 20)
    assert panel.iloc[0, 0] == pytest.approx(expected)
    assert pd.isna(
        panel_flow_persistence_20({"A": df}, [day], {}, window=20).iloc[0, 0]
    )


def test_pit_quality_only_uses_records_available_by_day() -> None:
    df = _frame([10_000.0] * 80)
    early = PitFundamentalRecord("A", date(2022, 1, 3), 100.0, 150.0)
    late = PitFundamentalRecord("A", date(2022, 4, 1), -1.0, 10.0)
    days = [df.index[30].date(), df.index[70].date()]
    panel = panel_pit_quality({"A": df}, days, [early, late], max_debt_ratio=300.0)
    assert panel.iloc[0, 0] == pytest.approx(1.0 - 150.0 / 300.0)
    assert panel.iloc[1, 0] == -1.0

    no_debt = PitFundamentalRecord("A", date(2022, 1, 3), 100.0, None)
    only_early = panel_pit_quality({"A": df}, [days[0]], [no_debt])
    assert only_early.iloc[0, 0] == pytest.approx(0.5)
    assert pd.isna(
        panel_pit_quality({"A": df}, [df.index[0].date()], [late]).iloc[0, 0]
    )


def test_pit_quality_penalizes_negative_or_nonfinite_debt() -> None:
    df = _frame([10_000.0] * 80)
    day = df.index[30].date()
    negative = PitFundamentalRecord("A", date(2022, 1, 3), 100.0, -1_000.0)
    nonfinite = PitFundamentalRecord("A", date(2022, 1, 3), 100.0, float("nan"))
    negative_panel = panel_pit_quality({"A": df}, [day], [negative])
    nonfinite_panel = panel_pit_quality({"A": df}, [day], [nonfinite])
    assert negative_panel.iloc[0, 0] == -1.0
    assert nonfinite_panel.iloc[0, 0] == -1.0


def test_pit_quality_same_day_amended_record_wins_deterministically() -> None:
    df = _frame([10_000.0] * 80)
    day = df.index[30].date()
    records = [
        PitFundamentalRecord("A", date(2022, 1, 3), -1.0, 10.0),
        PitFundamentalRecord("A", date(2022, 1, 3), 100.0, 150.0),
    ]
    panel = panel_pit_quality({"A": df}, [day], records)
    assert panel.iloc[0, 0] == pytest.approx(0.5)


def test_pit_quality_mixed_tickers_none_debt_keeps_half_score() -> None:
    """교차 종목 float 열 강제 변환으로 debt_ratio=None이 -1.0으로 오염되면 안 된다."""
    df_a = _frame([10_000.0] * 80)
    df_b = _frame([10_000.0] * 80)
    day = df_a.index[30].date()
    records = [
        PitFundamentalRecord("A", date(2022, 1, 3), 100.0, None),
        PitFundamentalRecord("B", date(2022, 1, 3), 100.0, 150.0),
    ]
    panel = panel_pit_quality({"A": df_a, "B": df_b}, [day], records)
    assert panel.loc[pd.Timestamp(day), "A"] == pytest.approx(0.5)
    assert panel.loc[pd.Timestamp(day), "B"] == pytest.approx(0.5)


def test_pit_quality_panel_scales_linear_not_quadratic() -> None:
    """100 종목 x 500일 패널이 2초 이내에 완성되고 동일자 정정은 마지막 기록이 이긴다."""
    n_days = 500
    idx = pd.bdate_range("2022-01-03", periods=20 + n_days)
    days = [ts.date() for ts in idx[20 : 20 + n_days]]
    codes = [f"C{i:03d}" for i in range(100)]
    prices = {
        code: pd.DataFrame(
            {
                "open": [10_000.0] * len(idx),
                "high": [10_100.0] * len(idx),
                "low": [9_900.0] * len(idx),
                "close": [10_000.0] * len(idx),
                "volume": [100_000_000.0] * len(idx),
            },
            index=idx,
        )
        for code in codes
    }
    records = [
        PitFundamentalRecord(code, day, 100.0, 150.0)
        for code in codes
        for day in days
    ]
    # C000 첫날 정정공시: 마지막 기록(부채비율 100)이 승리해야 한다.
    records.append(PitFundamentalRecord(codes[0], days[0], 200.0, 100.0))
    start = time.perf_counter()
    panel = panel_pit_quality(prices, days, records)
    elapsed = time.perf_counter() - start
    assert elapsed < PIT_PANEL_TIME_BUDGET_S
    assert panel.loc[pd.Timestamp(days[0]), codes[0]] == pytest.approx(
        1.0 - 100.0 / 300.0
    )


def test_cross_sectional_zscore_clips_and_nan_rules() -> None:
    panel = pd.DataFrame(
        {
            "A": [1.0, 5.0, 100.0, 1.0],
            "B": [2.0, 5.0, 0.0, float("nan")],
            "C": [3.0, 5.0, -100.0, float("nan")],
        },
        index=pd.bdate_range("2024-01-01", periods=4),
    )
    z = cross_sectional_zscore(panel, clip=CLIP_LIMIT)
    assert z.iloc[0].tolist() == pytest.approx([-1.0, 0.0, 1.0])
    assert z.iloc[1].isna().all()
    assert z.iloc[3].isna().all()

    clip_values = {f"C{i:02d}": [0.0] for i in range(19)}
    clip_values["OUTLIER"] = [100.0]
    clip_panel = pd.DataFrame(
        clip_values, index=pd.bdate_range("2024-01-01", periods=1)
    )
    clipped = cross_sectional_zscore(clip_panel, clip=CLIP_LIMIT)
    assert clipped.iloc[0].max() == pytest.approx(CLIP_LIMIT)
    assert clipped.iloc[0].min() >= -CLIP_LIMIT


def test_composite_requires_minimum_factors_and_averages_zscores() -> None:
    idx = pd.bdate_range("2024-01-01", periods=1)
    first = pd.DataFrame({"A": [1.0], "B": [2.0], "C": [3.0]}, index=idx)
    second = pd.DataFrame({"A": [3.0], "B": [2.0], "C": [float("nan")]}, index=idx)
    composite = build_composite_panel(
        {"first": first, "second": second},
        {"first": 0.5, "second": 0.5},
        min_factors=2,
    )
    z_first = cross_sectional_zscore(first)
    z_second = cross_sectional_zscore(second)
    assert composite.loc[idx[0], "A"] == pytest.approx(
        0.5 * z_first.loc[idx[0], "A"] + 0.5 * z_second.loc[idx[0], "A"]
    )
    assert composite.loc[idx[0], "B"] == pytest.approx(
        0.5 * z_first.loc[idx[0], "B"] + 0.5 * z_second.loc[idx[0], "B"]
    )
    assert pd.isna(composite.loc[idx[0], "C"])

    with pytest.raises(ValueError):
        build_composite_panel({"first": first}, {"missing": 1.0})


def test_pre_registered_catalog_is_fixed() -> None:
    assert [spec.name for spec in DEFAULT_OHLCV_FACTORS] == [
        "mom_6_1",
        "low_vol_60",
        "rev_20",
        "dist_52w_high",
        "idio_vol_60",
    ]
    assert all(spec.expected_sign == 1 for spec in DEFAULT_OHLCV_FACTORS)
    assert all(
        spec.rebalance_days == DEFAULT_REBALANCE_DAYS
        for spec in DEFAULT_OHLCV_FACTORS
    )
    assert set(PRE_REGISTERED_COMPOSITES) == {
        "comp_defensive_mom",
        "comp_lowvol_rev",
        "comp_quality_defensive",
    }
    for spec, weights in PRE_REGISTERED_COMPOSITES.values():
        assert spec.modality == "composite"
        assert sum(weights.values()) == pytest.approx(1.0)


def test_all_panels_ignore_future_bars() -> None:
    rng = np.random.default_rng(11)
    n = 160
    idx = pd.bdate_range("2022-01-03", periods=n)
    market_rets = rng.normal(0.0002, 0.008, n)
    market = pd.DataFrame({"close": 100.0 * np.cumprod(1.0 + market_rets)}, index=idx)
    prices: dict[str, pd.DataFrame] = {}
    for code in ("A", "B"):
        rets = 0.8 * market_rets + rng.normal(0.0, 0.004, n)
        close = 100.0 * np.cumprod(1.0 + rets)
        prices[code] = pd.DataFrame(
            {
                "open": close,
                "high": close * 1.01,
                "low": close * 0.99,
                "close": close,
                "volume": [100_000_000.0] * n,
            },
            index=idx,
        )
    flow_idx = idx[-30:]
    flows = {
        code: pd.DataFrame(
            {"net_sum": rng.normal(0.0, 1e9, len(flow_idx))}, index=flow_idx
        )
        for code in prices
    }
    day = idx[-10].date()
    days = [day]
    builders = {
        "mom_6_1": lambda p: panel_mom_6_1(p, days),
        "low_vol_60": lambda p: panel_low_vol_60(p, days),
        "rev_20": lambda p: panel_rev_20(p, days),
        "dist_52w_high": lambda p: panel_dist_52w_high(p, days),
        "idio_vol_60": lambda p: panel_idio_vol_60(p, days, market),
        "flow": lambda p: panel_flow_persistence_20(p, days, flows),
    }
    mutated_prices = {code: df.copy() for code, df in prices.items()}
    mutated_market = market.copy()
    for df in mutated_prices.values():
        df.iloc[-9:, df.columns.get_loc("close")] *= 7.0
        df.iloc[-9:, df.columns.get_loc("open")] *= 7.0
        df.iloc[-9:, df.columns.get_loc("volume")] *= 7.0
    mutated_market.iloc[-9:, mutated_market.columns.get_loc("close")] *= 7.0
    for name, builder in builders.items():
        before = builder(prices)
        after = builder(mutated_prices)
        pd.testing.assert_frame_equal(
            before, after, obj=f"{name} mutated future bars"
        )
    pd.testing.assert_frame_equal(
        panel_idio_vol_60(prices, days, market),
        panel_idio_vol_60(mutated_prices, days, mutated_market),
    )
