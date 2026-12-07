"""H-002 수급 슬라이스 로더·DART PIT 긍정 확인 필터·H-002 수급 지속성 패널 단위 테스트."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from src.collector.investor_flow import PitFundamentalRecord, load_flow_cache_slice
from src.rule_engine.alpha_candidates import (
    filter_pit_fundamentals,
    filter_pit_fundamentals_indexed,
    index_pit_records,
)
from src.rule_engine.factor_library import panel_h002_flow_persistence

_MERGED_OVERLAP_NET = 30.0
_MAX_DEBT_RATIO = 200.0
_FLOW_WINDOW = 20
_SPLIT_BAR_IDX = 15
_UNIT_SCALE = 1_000_000.0
_ADTV_15B = 15_000_000_000.0


def _make_price_df(
    dates: pd.DatetimeIndex, *, close: float = 50_000.0, volume: float = 300_000.0
) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": volume,
        },
        index=dates,
    )


def _make_flow_df(dates: pd.DatetimeIndex, net_sums: list[float]) -> pd.DataFrame:
    half = [v / 2.0 for v in net_sums]
    return pd.DataFrame(
        {"foreign_net": half, "inst_net": half, "net_sum": net_sums},
        index=dates,
    )


def test_load_flow_cache_slice_merges_overlapping_spans_and_enforces_causal_end(
    tmp_path: Path,
) -> None:
    d1 = pd.bdate_range("2020-01-02", periods=5)
    d2 = pd.bdate_range("2020-01-06", periods=6)
    f1 = _make_flow_df(d1, [1.0, 2.0, 3.0, 4.0, 5.0])
    f2 = _make_flow_df(d2, [30.0, 40.0, 50.0, 60.0, 70.0, 80.0])
    f1.to_pickle(tmp_path / "005930_20200102_20200108.pkl")
    f2.to_pickle(tmp_path / "005930_20200106_20200113.pkl")

    sliced = load_flow_cache_slice(
        "005930", date(2020, 1, 2), date(2020, 1, 9), cache_dir=str(tmp_path)
    )
    assert sliced is not None
    assert sliced.index.max().date() <= date(2020, 1, 9)
    assert sliced.loc[pd.Timestamp("2020-01-06"), "net_sum"] == pytest.approx(
        _MERGED_OVERLAP_NET
    )
    assert pd.Timestamp("2020-01-13") not in sliced.index
    assert (
        load_flow_cache_slice(
            "000660", date(2020, 1, 2), date(2020, 1, 9), cache_dir=str(tmp_path)
        )
        is None
    )


def test_filter_pit_fundamentals_require_known_rejects_missing_loss_and_high_debt() -> None:
    records = [
        PitFundamentalRecord("005930", date(2020, 3, 30), 1_000.0, 50.0),
        PitFundamentalRecord("000660", date(2020, 3, 30), 500.0, 200.1),
        PitFundamentalRecord("035420", date(2020, 3, 30), 0.0, 40.0),
        PitFundamentalRecord("051910", date(2020, 3, 30), 500.0, float("nan")),
        PitFundamentalRecord("005380", date(2020, 3, 30), 500.0, -5.0),
    ]
    codes = ["005930", "000660", "035420", "051910", "005380", "999990"]
    assert filter_pit_fundamentals(
        codes, records, date(2020, 4, 1), max_debt_ratio=_MAX_DEBT_RATIO, require_known=False
    ) == {"005930", "999990"}
    assert filter_pit_fundamentals(
        codes, records, date(2020, 4, 1), max_debt_ratio=_MAX_DEBT_RATIO, require_known=True
    ) == {"005930"}
    assert (
        filter_pit_fundamentals(
            ["005930"],
            records,
            date(2020, 3, 29),
            max_debt_ratio=_MAX_DEBT_RATIO,
            require_known=True,
        )
        == set()
    )


def test_panel_h002_flow_persistence_scales_million_krw_masks_non_positive_and_is_causal() -> None:
    idx = pd.bdate_range("2020-01-02", periods=30)
    day = idx[-2].date()
    prices = {
        "POS20": _make_price_df(idx, close=50_000.0, volume=300_000.0),
        "NEG20": _make_price_df(idx, close=50_000.0, volume=300_000.0),
        "LOWLQ": _make_price_df(idx, close=10_000.0, volume=100_000.0),
        "SHORT": _make_price_df(idx, close=50_000.0, volume=300_000.0),
    }
    pos_vals = [15.0 if i < _SPLIT_BAR_IDX else -5.0 for i in range(30)]
    neg_vals = [-10.0] * 30
    flows = {
        "POS20": _make_flow_df(idx, pos_vals),
        "NEG20": _make_flow_df(idx, neg_vals),
        "LOWLQ": _make_flow_df(idx, [100.0] * 30),
        "SHORT": _make_flow_df(idx[-10:], [100.0] * 10),
    }

    panel = panel_h002_flow_persistence(prices, [day], flows)
    ts = pd.Timestamp(day)
    win = flows["POS20"]["net_sum"].loc[:ts].tail(_FLOW_WINDOW)
    expected = (float(win.sum()) * _UNIT_SCALE / _ADTV_15B) * (
        float((win > 0).sum()) / _FLOW_WINDOW
    )
    assert panel.loc[ts, "POS20"] == pytest.approx(expected)
    assert pd.isna(panel.loc[ts, "NEG20"])
    assert pd.isna(panel.loc[ts, "LOWLQ"])
    assert pd.isna(panel.loc[ts, "SHORT"])

    mutated_prices = {k: v.copy() for k, v in prices.items()}
    mutated_flows = {k: v.copy() for k, v in flows.items()}
    mutated_prices["POS20"].iloc[-1, mutated_prices["POS20"].columns.get_loc("close")] = 999_999.0
    mutated_flows["POS20"].iloc[-1, mutated_flows["POS20"].columns.get_loc("net_sum")] = -999_999.0
    panel_after = panel_h002_flow_persistence(mutated_prices, [day], mutated_flows)
    pd.testing.assert_frame_equal(panel, panel_after)


def test_filter_pit_fundamentals_require_known_rejects_none_nan_and_matches_indexed() -> None:
    """require_known=True일 때 None/NaN 공시를 거르고 인덱스 고속 조회가 동일 결과를 낸다."""
    records = [
        PitFundamentalRecord("005930", date(2020, 3, 30), 1_000.0, 50.0),
        PitFundamentalRecord("000660", date(2020, 3, 30), None, 50.0),
        PitFundamentalRecord("035420", date(2020, 3, 30), float("nan"), 50.0),
        PitFundamentalRecord("051910", date(2020, 3, 30), 500.0, None),
        PitFundamentalRecord("005380", date(2020, 4, 15), 2_000.0, 40.0),
    ]
    codes = ["005930", "000660", "035420", "051910", "005380", "999990"]
    expected = filter_pit_fundamentals(
        codes, records, date(2020, 4, 1), max_debt_ratio=_MAX_DEBT_RATIO, require_known=True
    )
    assert expected == {"005930"}

    indexed = index_pit_records(records)
    actual = filter_pit_fundamentals_indexed(
        codes, indexed, date(2020, 4, 1), max_debt_ratio=_MAX_DEBT_RATIO, require_known=True
    )
    assert actual == expected

    # 후속 공시일 이후에는 005380도 포함되어야 한다.
    assert filter_pit_fundamentals_indexed(
        codes, indexed, date(2020, 4, 15), max_debt_ratio=_MAX_DEBT_RATIO, require_known=True
    ) == {"005930", "005380"}
