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

BACKWARD_START = "2015-01-01"
BACKWARD_FIRST_DAY = "2015-01-02"
EXISTING_CLOSE_005930 = 100.0
EXISTING_CLOSE_000660 = 200.0
EXISTING_BAR_COUNT = 5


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


def _korean_frame(idx: pd.DatetimeIndex, close: float, zero_open_at: int = -1) -> pd.DataFrame:
    opens = [close] * len(idx)
    if 0 <= zero_open_at < len(idx):
        opens[zero_open_at] = 0.0
    return pd.DataFrame(
        {
            "시가": opens,
            "고가": [close] * len(idx),
            "저가": [close] * len(idx),
            "종가": [close] * len(idx),
            "거래량": [1000.0] * len(idx),
        },
        index=idx,
    )


def test_backward_cache_extension_prepends_older_bars_without_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "kospi_ohlcv").mkdir()
    existing_idx = pd.date_range("2021-01-04", periods=5, freq="D")
    pd.to_pickle(_mini_frame(existing_idx, 100.0), tmp_path / "kospi_ohlcv" / "005930.pkl")
    etf_path = tmp_path / "102110.pkl"
    _mini_frame(existing_idx, 30000.0).to_pickle(etf_path)

    def _fake_fetch(ticker: str, start: str, _end: str) -> pd.DataFrame | None:
        assert start == "20150101"
        back_idx = pd.date_range(BACKWARD_FIRST_DAY, periods=5, freq="D")
        if ticker == "005930":
            # 기존 구간과 하루 겹치고(2021-01-04~05) 0원봉 1개 포함.
            idx = back_idx.append(pd.date_range("2021-01-04", periods=2, freq="D"))
            return _korean_frame(idx, 999.0, zero_open_at=1)
        if ticker == "102110":
            return _korean_frame(back_idx, 29000.0)
        return None

    monkeypatch.setattr(extend_cache_mod, "_fetch_window", _fake_fetch)
    result = extend_cache(
        str(tmp_path / "kospi_ohlcv"), str(etf_path), "2021-01-08",
        start_date=BACKWARD_START,
    )
    assert result["failed"] == []
    assert result["skipped_backward"] == []
    frame = pd.read_pickle(tmp_path / "kospi_ohlcv" / "005930.pkl")
    assert frame.index.min().date().isoformat() == BACKWARD_FIRST_DAY
    assert frame.index.is_unique
    assert frame.index.is_monotonic_increasing
    # 겹친 구간은 기존 캐시 값이 이긴다.
    assert float(frame.loc["2021-01-04", "close"]) == EXISTING_CLOSE_005930
    # 0원봉도 탈락 없이 원본 그대로 보존된다(판정은 백테스트 적재 시점).
    assert float(frame.loc["2015-01-03", "open"]) == 0.0
    etf = pd.read_pickle(etf_path)
    assert etf.index.min().date().isoformat() == BACKWARD_FIRST_DAY


def test_backward_cache_extension_handles_zero_bars_and_empty_fetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "kospi_ohlcv").mkdir()
    existing_idx = pd.date_range("2021-01-04", periods=5, freq="D")
    pd.to_pickle(_mini_frame(existing_idx, 100.0), tmp_path / "kospi_ohlcv" / "005930.pkl")
    pd.to_pickle(_mini_frame(existing_idx, 200.0), tmp_path / "kospi_ohlcv" / "000660.pkl")
    etf_path = tmp_path / "102110.pkl"
    _mini_frame(existing_idx, 30000.0).to_pickle(etf_path)

    def _fake_fetch(ticker: str, _start: str, _end: str) -> pd.DataFrame | None:
        if ticker == "005930":
            return _korean_frame(pd.date_range(BACKWARD_FIRST_DAY, periods=3, freq="D"), 999.0)
        if ticker == "102110":
            return _korean_frame(pd.date_range(BACKWARD_FIRST_DAY, periods=3, freq="D"), 29000.0)
        # 000660은 신규 상장으로 과거 구간 빈 응답.
        return None

    monkeypatch.setattr(extend_cache_mod, "_fetch_window", _fake_fetch)
    result = extend_cache(
        str(tmp_path / "kospi_ohlcv"), str(etf_path), "2021-01-08",
        start_date=BACKWARD_START,
    )
    assert "000660" in result["skipped_backward"]
    assert "000660" not in result["failed"]
    kept = pd.read_pickle(tmp_path / "kospi_ohlcv" / "000660.pkl")
    assert len(kept) == EXISTING_BAR_COUNT
    assert float(kept["close"].iloc[0]) == EXISTING_CLOSE_000660
    grown = pd.read_pickle(tmp_path / "kospi_ohlcv" / "005930.pkl")
    assert grown.index.min().date().isoformat() == BACKWARD_FIRST_DAY
