"""H-024 트랙 B 수급 괴리 Step0 진단 단위 테스트 (합성 데이터)."""


from __future__ import annotations

import math

import pandas as pd

from scripts.step0_h024_flow_divergence import _health_panel, _newey_west_t
from src.collector.dart_qmj_pit import QmjPitRecord


def test_newey_west_t_constant_and_positive_mean() -> None:
    mean, t_stat = _newey_west_t(pd.Series([0.01] * 20).to_numpy(dtype=float))
    assert math.isclose(mean, 0.01)
    assert math.isnan(t_stat)
    vals = pd.Series([0.01, 0.02, 0.015, 0.005, 0.012, 0.018, 0.011, 0.014]).to_numpy(
        dtype=float
    )
    mean2, t2 = _newey_west_t(vals, lag=2)
    assert math.isclose(mean2, float(vals.mean()))
    assert t2 > 0.0


def test_health_panel_causal_freshness_and_debt_filter() -> None:
    calendar = pd.bdate_range("2023-01-02", periods=250)
    rec = {
        "code": "000001",
        "bsns_year": 2022,
        "reprt_code": "11011",
        "fs_div": "CFS",
        "rcept_no": "20230331000001",
        "available_date": "2023-03-31",
        "assets": 2.0e11,
        "liabilities": 5.0e10,
        "equity": 1.5e11,
        "debt_ratio": 33.3,
        "revenue": 1.0e11,
        "revenue_prev": 9.0e10,
        "revenue_add": None,
        "revenue_prev_add": None,
        "operating_income": 1.0e10,
        "operating_income_prev": 9.0e9,
        "operating_income_add": None,
        "operating_income_prev_add": None,
        "net_income": 8.0e9,
        "net_income_prev": 7.0e9,
        "net_income_add": None,
        "net_income_prev_add": None,
        "currency": "KRW",
    }
    qmj = {"000001": [QmjPitRecord.from_dict(rec)]}
    panel = _health_panel(qmj, calendar, ["000001"], fresh_days=150, debt_max=200.0)
    assert bool(panel.loc[pd.Timestamp("2023-03-30"), "000001"]) is False
    assert bool(panel.loc[pd.Timestamp("2023-03-31"), "000001"]) is True
    assert bool(panel.loc[pd.Timestamp("2023-08-28"), "000001"]) is True
    assert bool(panel.loc[pd.Timestamp("2023-08-29"), "000001"]) is False
