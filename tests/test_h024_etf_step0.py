"""H-024 ETF Step0 수집·진단 가드 단위 테스트 (합성 데이터)."""

# ruff: noqa: PLR2004

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from scripts.collect_h024_etf_step0 import (
    IS_SEAL_END,
    EtfCandidate,
    collect,
    normalize_kis_daily_rows,
)
from scripts.step0_h024_etf import _load_is_frame
from src.collector.kis_gate import KisCallGate


def test_normalize_kis_daily_rows_filters_bounds_and_sorts() -> None:
    rows = [
        {
            "stck_bsop_date": "20160104",
            "stck_oprc": "101",
            "stck_hgpr": "103",
            "stck_lwpr": "100",
            "stck_clpr": "102",
            "acml_vol": "1000",
        },
        {
            "stck_bsop_date": "20160105",
            "stck_oprc": "0",
            "stck_hgpr": "103",
            "stck_lwpr": "100",
            "stck_clpr": "102",
            "acml_vol": "1000",
        },
        {
            "stck_bsop_date": "20160106",
            "stck_oprc": "102",
            "stck_hgpr": "104",
            "stck_lwpr": "101",
            "stck_clpr": "103",
            "acml_vol": "2000",
        },
        {
            "stck_bsop_date": "20240102",
            "stck_oprc": "110",
            "stck_hgpr": "111",
            "stck_lwpr": "109",
            "stck_clpr": "110",
            "acml_vol": "3000",
        },
    ]
    frame = normalize_kis_daily_rows(
        rows, start=date(2016, 1, 1), end=date(2023, 12, 31)
    )
    assert list(frame.columns) == ["open", "high", "low", "close", "volume"]
    assert len(frame) == 2
    assert frame.index.min().date().isoformat() == "2016-01-04"
    assert float(frame.loc[pd.Timestamp("2016-01-06"), "close"]) == 103.0


def test_collect_rejects_oos_end_before_api() -> None:
    candidate = EtfCandidate("069500", "KODEX 200", "broad")
    gate = KisCallGate(state_path=Path("data/kis_call_state.json"))
    with pytest.raises(SystemExit, match="IS-sealed"):
        asyncio.run(
            collect(
                [candidate],
                out_dir=Path("unused"),
                manifest_path=Path("unused.json"),
                start=date(2015, 1, 2),
                end=date(2024, 1, 2),
                gate=gate,
            )
        )
    assert date(2023, 12, 31) == IS_SEAL_END


def test_load_is_frame_rejects_oos_pickle(tmp_path: Path) -> None:
    dates = pd.bdate_range("2016-01-01", "2024-01-02")
    frame = pd.DataFrame(
        {
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0,
            "volume": 1000.0,
        },
        index=dates,
    )
    path = tmp_path / "oos.pkl"
    frame.to_pickle(path)
    with pytest.raises(SystemExit, match="OOS"):
        _load_is_frame(path, label="oos")
