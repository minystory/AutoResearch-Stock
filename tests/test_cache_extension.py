"""캐시 연장 거래일 공백 감지 테스트."""
from __future__ import annotations

from scripts.extend_cache import find_trading_gap


def test_cache_gap_aborts_extension() -> None:
    assert find_trading_gap(["2026-10-29", "2026-11-03"]) == ("2026-10-30", "2026-11-02")
