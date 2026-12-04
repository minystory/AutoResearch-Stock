"""공유 DB 캐시 내보내기 헬퍼 테스트 (순수 함수, DB 불필요)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from scripts import export_shared_cache as esc
from scripts.export_shared_cache import (
    export_etf_cache,
    fetch_krx_stock_symbols,
    is_krx_etf_name,
    normalize_frame,
    strip_symbol,
)


def test_strip_symbol_extracts_code() -> None:
    assert strip_symbol("stock:krx:005930@Asia/Seoul") == "005930"
    assert strip_symbol("stock:krx:102110@Asia/Seoul") == "102110"
    assert strip_symbol("stock:krx:0001A0@Asia/Seoul") == "0001A0"


def test_strip_symbol_rejects_unknown_format() -> None:
    with pytest.raises(ValueError):
        strip_symbol("not-a-symbol")


def test_normalize_frame_schema() -> None:
    idx = pd.date_range("2024-01-01 15:00", periods=3, freq="D", tz="UTC")
    frame = pd.DataFrame(
        {
            "ts": idx,
            "open": [1.0, 2.0, 3.0],
            "high": [1.0, 2.0, 3.0],
            "low": [1.0, 2.0, 3.0],
            "close": [1.0, 2.0, 3.0],
            "volume": [10.0, 20.0, 30.0],
            "source": ["x", "y", "z"],
        }
    )
    out = normalize_frame(frame)
    assert list(out.columns) == ["open", "high", "low", "close", "volume"]
    assert out.index[0].date().isoformat() == "2024-01-02"
    assert out.index.is_monotonic_increasing
    assert out.index.tz is None
    assert float(out["close"].iloc[0]) == 1.0


class _FakeCursor:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows
        self.executed_sql: str | None = None
        self.executed_params: tuple[Any, ...] | None = None

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> None:
        self.executed_sql = sql
        self.executed_params = params

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows


class _FakeConn:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.cursor_obj = _FakeCursor(rows)
        self.closed = False

    def cursor(self) -> _FakeCursor:
        return self.cursor_obj

    def close(self) -> None:
        self.closed = True


def test_is_krx_etf_name_separates_etf_from_stocks() -> None:
    assert is_krx_etf_name("KODEX 200") is True
    assert is_krx_etf_name("TIGER 미국S&P500선물(H)") is True
    assert is_krx_etf_name("KIWOOM 단기자금") is True
    assert is_krx_etf_name("솔루션홀딩스") is False
    assert is_krx_etf_name("삼성전자") is False
    assert is_krx_etf_name(None) is False
    assert is_krx_etf_name("SOLUTIONS") is False


def test_fetch_krx_stock_symbols_excludes_etf_keeps_delisted() -> None:
    conn = _FakeConn(
        [
            ("stock:krx:005930@Asia/Seoul", "삼성전자", {}),
            ("stock:krx:069500@Asia/Seoul", "KODEX 200", {}),
            ("stock:krx:000010@Asia/Seoul", None, {"delisted": True}),
        ]
    )
    assert fetch_krx_stock_symbols(conn) == ["005930", "000010"]
    assert fetch_krx_stock_symbols(conn, include_delisted=False) == ["005930"]


def test_export_etf_cache_writes_pkl_and_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    idx = pd.date_range("2024-01-01 15:00", periods=2, freq="D", tz="UTC")
    sample_df = pd.DataFrame(
        {
            "ts": idx,
            "open": [100.0, 101.0],
            "high": [102.0, 103.0],
            "low": [99.0, 100.0],
            "close": [101.0, 102.0],
            "volume": [1000.0, 2000.0],
        }
    )

    def _fake_fetch_symbol(_conn: Any, key: str, _start: str, _end: str) -> pd.DataFrame:
        if key == "stock:krx:069500@Asia/Seoul":
            return sample_df
        return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])

    monkeypatch.setattr(esc, "fetch_symbol", _fake_fetch_symbol)
    conn = _FakeConn([])
    manifest = export_etf_cache(
        conn, str(tmp_path), ["069500", "999999"], "2024-01-01", "2024-01-10"
    )
    assert manifest["symbols"] == ["069500"]
    assert manifest["missing"] == ["999999"]
    assert (tmp_path / "069500.pkl").exists()
    assert not (tmp_path / "999999.pkl").exists()


def test_cli_backward_compatible_tickers_and_new_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tickers_file = tmp_path / "tickers.json"
    tickers_file.write_text(json.dumps(["005930"]), encoding="utf-8")
    etf_file = tmp_path / "etf.json"
    etf_file.write_text(json.dumps(["069500"]), encoding="utf-8")

    # 1) 기존 --tickers 동작 하위 호환성 검증
    called: list[tuple[str, list[str]]] = []

    def _fake_export_shared_cache(
        _out_dir: str, codes: list[str], start: str, end: str
    ) -> dict[str, object]:
        called.append(("shared", list(codes)))
        return {"start": start, "end": end, "symbols": list(codes), "missing": []}

    monkeypatch.setattr(esc, "export_shared_cache", _fake_export_shared_cache)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "export_shared_cache.py",
            "--out-dir",
            str(tmp_path / "out1"),
            "--tickers",
            str(tickers_file),
        ],
    )
    esc.main()
    assert called[-1] == ("shared", ["005930"])

    # 2) --exclude-etf 모드 검증
    fake_conn = _FakeConn(
        [
            ("stock:krx:005930@Asia/Seoul", "삼성전자", {}),
            ("stock:krx:069500@Asia/Seoul", "KODEX 200", {}),
        ]
    )
    monkeypatch.setattr(esc, "_connect", lambda: fake_conn)
    idx = pd.date_range("2024-01-01 15:00", periods=1, freq="D", tz="UTC")
    one_row = pd.DataFrame(
        {
            "ts": idx,
            "open": [100.0],
            "high": [101.0],
            "low": [99.0],
            "close": [100.0],
            "volume": [1000.0],
        }
    )

    def _fake_fetch_row(_conn: Any, key: str, _start: str, _end: str) -> pd.DataFrame:
        if "005930" in key or "069500" in key:
            return one_row
        return pd.DataFrame()

    monkeypatch.setattr(esc, "fetch_symbol", _fake_fetch_row)
    monkeypatch.setattr(
        sys,
        "argv",
        ["export_shared_cache.py", "--out-dir", str(tmp_path / "out_stock"), "--exclude-etf"],
    )
    esc.main()
    assert (tmp_path / "out_stock" / "005930.pkl").exists()
    assert not (tmp_path / "out_stock" / "069500.pkl").exists()

    # 3) --etf-tickers 모드 검증
    fake_conn_etf = _FakeConn([])
    monkeypatch.setattr(esc, "_connect", lambda: fake_conn_etf)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "export_shared_cache.py",
            "--out-dir",
            str(tmp_path / "out_etf"),
            "--etf-tickers",
            str(etf_file),
        ],
    )
    esc.main()
    assert (tmp_path / "out_etf" / "069500.pkl").exists()
