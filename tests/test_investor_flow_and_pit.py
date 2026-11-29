"""KRX 수급 수집기 + DART PIT 부정적 필터 테스트."""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from types import ModuleType

import pandas as pd
import pytest

from src.collector.investor_flow import (
    PitFundamentalRecord,
    fetch_investor_flow,
    load_or_flow_cache,
)
from src.rule_engine.alpha_candidates import filter_pit_fundamentals, score_flow_drift

FLOW_WINDOW = 5
N_FLOW_DAYS = 30
SCORE_TOLERANCE = 1e-9
EXPECTED_NET_SUM = 3.0


def _ohlcv(
    daily_pcts: list[float], base: float = 50_000.0, volume: float = 300_000.0
) -> pd.DataFrame:
    closes = [base]
    for pct in daily_pcts:
        closes.append(closes[-1] * (1.0 + pct))
    closes = closes[1:]
    idx = pd.bdate_range("2024-01-01", periods=len(closes))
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


def _flow(net_sums: list[float], start: str = "2024-01-01") -> pd.DataFrame:
    idx = pd.bdate_range(start, periods=len(net_sums))
    half = [v / 2.0 for v in net_sums]
    return pd.DataFrame(
        {"foreign_net": half, "inst_net": half, "net_sum": net_sums}, index=idx
    )


def test_score_flow_drift_normalizes_by_adtv20_and_requires_trend() -> None:
    pcts = [0.008 if i % 2 == 0 else -0.005 for i in range(N_FLOW_DAYS)]
    ohlcv = _ohlcv(pcts)
    net_sums = [1_000_000_000.0] * N_FLOW_DAYS
    flow = _flow(net_sums)
    score = score_flow_drift(ohlcv, flow, window=FLOW_WINDOW)
    assert score is not None
    adtv20 = float((ohlcv["close"] * ohlcv["volume"]).tail(20).mean())
    assert abs(score - sum(net_sums[-FLOW_WINDOW:]) / max(adtv20, 1.0)) < SCORE_TOLERANCE

    falling = _ohlcv([-0.01] * N_FLOW_DAYS)
    assert score_flow_drift(falling, flow, window=FLOW_WINDOW) is None

    rally = _ohlcv([0.03] * N_FLOW_DAYS)
    assert score_flow_drift(rally, flow, window=FLOW_WINDOW) is None


def test_pit_fundamental_and_flow_filter_blocks_future_disclosure() -> None:
    loss = PitFundamentalRecord(
        code="005930",
        available_date=date(2023, 3, 30),
        operating_income=-100.0,
        debt_ratio=50.0,
    )
    assert filter_pit_fundamentals(["005930"], [loss], date(2023, 3, 29)) == {"005930"}
    assert filter_pit_fundamentals(["005930"], [loss], date(2023, 3, 30)) == set()

    indebted = PitFundamentalRecord(
        code="000660",
        available_date=date(2023, 1, 1),
        operating_income=100.0,
        debt_ratio=350.0,
    )
    assert filter_pit_fundamentals(["000660"], [indebted], date(2023, 6, 1)) == set()

    stale_bad = PitFundamentalRecord(
        code="035420",
        available_date=date(2022, 3, 30),
        operating_income=-50.0,
        debt_ratio=10.0,
    )
    fixed = PitFundamentalRecord(
        code="035420",
        available_date=date(2023, 3, 30),
        operating_income=200.0,
        debt_ratio=40.0,
    )
    assert filter_pit_fundamentals(["035420"], [stale_bad, fixed], date(2024, 1, 1)) == {
        "035420"
    }

    negative_debt = PitFundamentalRecord(
        code="051910",
        available_date=date(2023, 1, 1),
        operating_income=100.0,
        debt_ratio=-1_000.0,
    )
    assert (
        filter_pit_fundamentals(["051910"], [negative_debt], date(2023, 6, 1))
        == set()
    )


def test_fetch_investor_flow_normalizes_columns_and_caches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    idx = pd.bdate_range("2024-01-01", periods=5)
    raw = pd.DataFrame({"외국인합계": [1.0] * 5, "기관합계": [2.0] * 5}, index=idx)
    stock = ModuleType("stock")
    stock.get_market_trading_value_by_date = lambda *_a, **_k: raw
    fake = ModuleType("pykrx")
    fake.stock = stock
    monkeypatch.setitem(sys.modules, "pykrx", fake)
    out = fetch_investor_flow(
        "005930", "20240101", "20240131", cache_dir=str(tmp_path)
    )
    assert list(out.columns) == ["foreign_net", "inst_net", "net_sum"]
    assert float(out["net_sum"].iloc[-1]) == EXPECTED_NET_SUM
    cached = load_or_flow_cache("005930", "20240101", "20240131", cache_dir=str(tmp_path))
    assert cached is not None
    assert float(cached["net_sum"].iloc[-1]) == EXPECTED_NET_SUM
