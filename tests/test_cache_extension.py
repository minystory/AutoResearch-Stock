"""캐시 연장 거래일 공백 감지 테스트."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

import scripts.extend_cache as extend_cache_mod
from scripts.extend_cache import (
    drop_bad_append,
    extend_cache,
    find_trading_gap,
    is_fresh_enough,
    normalize_frame,
)


def test_cache_gap_aborts_extension() -> None:
    assert find_trading_gap(["2026-10-29", "2026-11-03"]) == ("2026-10-30", "2026-11-02")


def test_normalize_frame_maps_korean_columns() -> None:
    expected_close = 100.5
    frame = pd.DataFrame(
        {
            "시가": [100.0],
            "고가": [101.0],
            "저가": [99.0],
            "종가": [expected_close],
            "거래량": [1000.0],
        },
        index=pd.date_range("2026-11-02", periods=1, freq="D"),
    )
    out = normalize_frame(frame)
    assert out.columns.tolist() == ["open", "high", "low", "close", "volume"]
    assert float(out["close"].iloc[0]) == expected_close


def test_drop_bad_append_removes_korean_bars() -> None:
    idx = pd.date_range("2026-10-30", periods=2, freq="D")
    frame = pd.DataFrame(
        {
            "open": [220500.0, float("nan")],
            "high": [229500.0, float("nan")],
            "low": [216500.0, float("nan")],
            "close": [220500.0, float("nan")],
            "volume": [1000.0, float("nan")],
            "시가": [float("nan"), 219000.0],
        },
        index=idx,
    )
    out = drop_bad_append(frame)
    assert len(out) == 1
    assert out.index[0].date().isoformat() == "2026-10-30"


def test_stale_tail_fails_freshness_guard() -> None:
    assert is_fresh_enough("2026-11-16", "2026-11-17", max_lag_days=7) is True
    assert is_fresh_enough("2026-11-01", "2026-11-17", max_lag_days=7) is False


def _mini_frame(idx: pd.DatetimeIndex, close: float) -> pd.DataFrame:
    n = len(idx)
    return pd.DataFrame(
        {
            "open": [close] * n,
            "high": [close] * n,
            "low": [close] * n,
            "close": [close] * n,
            "volume": [1000] * n,
        },
        index=idx,
    )


def test_stale_etf_is_recorded_as_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    idx = pd.date_range("2026-10-01", periods=5, freq="D")
    (tmp_path / "kospi_ohlcv").mkdir()
    pd.to_pickle(_mini_frame(idx, 100.0), tmp_path / "kospi_ohlcv" / "005930.pkl")
    etf_path = tmp_path / "102110.pkl"
    _mini_frame(idx, 30000.0).to_pickle(etf_path)
    monkeypatch.setattr(extend_cache_mod, "_fetch_window", lambda *_: None)
    result = extend_cache(str(tmp_path / "kospi_ohlcv"), str(etf_path), "2026-11-17")
    assert "ETF:stale" in result["failed"]


def test_main_exits_when_failures_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    idx = pd.date_range("2026-10-01", periods=5, freq="D")
    (tmp_path / "kospi_ohlcv").mkdir()
    pd.to_pickle(_mini_frame(idx, 100.0), tmp_path / "kospi_ohlcv" / "005930.pkl")
    etf_path = tmp_path / "102110.pkl"
    _mini_frame(idx, 30000.0).to_pickle(etf_path)
    out_path = tmp_path / "manifest.json"
    monkeypatch.setattr(extend_cache_mod, "_fetch_window", lambda *_: None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "extend_cache.py",
            "--cache-dir",
            str(tmp_path / "kospi_ohlcv"),
            "--etf-file",
            str(etf_path),
            "--out",
            str(out_path),
            "--today",
            "2026-11-17",
        ],
    )
    with pytest.raises(SystemExit):
        extend_cache_mod.main()
