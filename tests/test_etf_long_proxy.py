"""ETF 장기 프록시 커버리지 가드 테스트."""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from scripts.etf_long_proxy import etf_coverage_ok


def _frame(start: str, end: str) -> pd.DataFrame:
    idx = pd.date_range(start, end, freq="D")
    close = [100.0 + i for i in range(len(idx))]
    return pd.DataFrame(
        {"open": close, "high": close, "low": close, "close": close, "volume": 1000},
        index=idx,
    )


def test_etf_long_coverage_guard(tmp_path: Path) -> None:
    good = tmp_path / "good.pkl"
    _frame("2015-01-02", "2020-12-31").to_pickle(good)
    assert etf_coverage_ok(str(good), "2015-01-01", "2020-12-31") is True


def test_etf_long_coverage_guard_rejects_late_start(tmp_path: Path) -> None:
    late = tmp_path / "late.pkl"
    _frame("2016-01-01", "2020-12-31").to_pickle(late)
    assert etf_coverage_ok(str(late), "2015-01-01", "2020-12-31") is False
