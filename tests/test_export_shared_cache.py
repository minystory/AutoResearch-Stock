"""공유 DB 캐시 내보내기 헬퍼 테스트 (순수 함수, DB 불필요)."""
from __future__ import annotations

import pandas as pd
import pytest

from scripts.export_shared_cache import normalize_frame, strip_symbol


def test_strip_symbol_extracts_code() -> None:
    assert strip_symbol("stock:krx:005930@Asia/Seoul") == "005930"
    assert strip_symbol("stock:krx:102110@Asia/Seoul") == "102110"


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
