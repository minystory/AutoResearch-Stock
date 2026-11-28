"""OHLCV 서버 기반 가격 캐시 갱신 테스트 (KRX 차단 시 대체 경로).

네트워크를 사용하지 않으며, 서버 응답은 가짜 transport로 주입한다.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from src.collector.ohlcv_server import (
    TOKEN_ENV,
    normalize_server_candles,
    refresh_cache_from_server,
    require_token,
    server_symbol,
)


def _rows() -> list[dict]:
    return [
        {
            "timestamp": "2023-01-04T00:00:00+00:00",
            "open": 100.0,
            "high": 102.0,
            "low": 99.0,
            "close": 101.0,
            "volume": 1000.0,
        },
        {
            "timestamp": "2023-01-03T00:00:00+00:00",
            "open": 99.0,
            "high": 100.0,
            "low": 98.0,
            "close": 99.5,
            "volume": 900.0,
        },
    ]


EXPECTED_ROWS = 2
EXPECTED_LAST_CLOSE = 101.0


def test_server_symbol_krx_format() -> None:
    assert server_symbol("005930") == "stock:krx:005930@Asia/Seoul"


def test_server_symbol_invalid_rejected() -> None:
    with pytest.raises(ValueError):
        server_symbol("")


def test_normalize_sorted_columns() -> None:
    frame = normalize_server_candles(_rows())
    assert list(frame.columns) == ["open", "high", "low", "close", "volume"]
    assert frame.index.is_monotonic_increasing
    assert len(frame) == EXPECTED_ROWS
    assert float(frame["close"].iloc[-1]) == EXPECTED_LAST_CLOSE


def test_refresh_writes_cache_pkl(tmp_path: Path) -> None:
    seen: list[str] = []

    def fake_fetch(symbol: str, start: str, end: str) -> list[dict]:
        seen.append(symbol)
        assert start <= end
        return _rows()

    summary = refresh_cache_from_server(
        ["005930"], "2023-01-01", "2023-01-31", str(tmp_path), fetch=fake_fetch
    )
    assert seen == ["stock:krx:005930@Asia/Seoul"]
    assert summary == {"005930": 2}
    cached = pd.read_pickle(tmp_path / "005930.pkl")
    assert list(cached.columns) == ["open", "high", "low", "close", "volume"]


def test_require_token_missing_guidance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    with pytest.raises(RuntimeError, match=TOKEN_ENV):
        require_token()
