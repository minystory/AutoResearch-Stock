"""H-026 sector CCI9 A2 breadth + 069500 trend/ADTV signal unit tests."""

# ruff: noqa: PLR2004

from __future__ import annotations

import pandas as pd
import pytest

from scripts.run_h026 import main as run_h026_main
from src.research.h026_signals import (
    H026_BREADTH_MIN,
    H026_CCI_CONFIRM_LEVEL,
    H026_CCI_LEVEL,
    H026_DEFAULT_CONFIG,
    H026_MA_TREND,
    H026_MIN_ADTV,
    H026_SECTOR_CODES,
    H026_SELL_TAX,
    H026_TRADE_CODE,
    check_h026_prefix_invariance,
    compute_h026_signal,
    sector_cci9_a2_count,
)


def _make_flat_frame(dates: pd.DatetimeIndex, price: float = 10_000.0) -> pd.DataFrame:
    n = len(dates)
    return pd.DataFrame(
        {
            "open": [price] * n,
            "high": [price * 1.01] * n,
            "low": [price * 0.99] * n,
            "close": [price] * n,
            "volume": [1_000_000.0] * n,
        },
        index=dates,
    )


def _make_a2_frame(dates: pd.DatetimeIndex, signal_pos: int) -> pd.DataFrame:
    """Create a price path with a CCI9 A2 cross (confirm > -50) at signal_pos."""
    n = len(dates)
    closes: list[float] = []
    px = 10_000.0
    for i in range(n):
        if i < signal_pos - 10:
            px *= 1.001
        elif i < signal_pos:
            px *= 0.96
        else:
            px *= 1.12
        closes.append(px)
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": [1_000_000.0] * n,
        },
        index=dates,
    )


def _sector_panel(dates: pd.DatetimeIndex, signal_pos: int) -> dict[str, pd.DataFrame]:
    frames = {code: _make_flat_frame(dates) for code in H026_SECTOR_CODES}
    frames[H026_SECTOR_CODES[0]] = _make_a2_frame(dates, signal_pos)
    return frames


def test_h026_constants_and_adr039_shape() -> None:
    assert H026_DEFAULT_CONFIG.entry_mode == "single_100"
    assert H026_DEFAULT_CONFIG.w_max == 0.5
    assert H026_SELL_TAX == 0.0
    assert H026_CCI_LEVEL == -100.0
    assert H026_CCI_CONFIRM_LEVEL == -50.0
    assert H026_BREADTH_MIN == 1
    assert H026_MA_TREND == 120
    assert H026_MIN_ADTV == 2_000_000_000.0
    assert H026_TRADE_CODE == "069500"
    assert len(H026_SECTOR_CODES) == 21
    assert len(set(H026_SECTOR_CODES)) == 21


def test_sector_cci9_a2_count_detects_cross() -> None:
    n = 650
    dates = pd.bdate_range(start="2020-01-01", periods=n)
    panel = _sector_panel(dates, signal_pos=400)
    count = sector_cci9_a2_count(panel, dates)
    assert int(count.iloc[400]) == 1
    assert count.index.equals(dates)
    assert int(count.max()) == 1


def test_h026_signal_filters_and_prefix_invariance() -> None:
    n = 650
    dates = pd.bdate_range(start="2020-01-01", periods=n)
    panel = _sector_panel(dates, signal_pos=400)
    closes = [10_000.0 * (1.002**i) for i in range(n)]
    trade = pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": [5_000_000.0] * n,
        },
        index=dates,
    )
    sig = compute_h026_signal(trade, panel)
    assert bool(sig.iloc[400]) is True
    assert int(sig.sum()) == 1

    low_vol = trade.copy()
    low_vol["volume"] = 1.0
    assert not bool(compute_h026_signal(low_vol, panel).any())

    ok, reason = check_h026_prefix_invariance(trade, panel)
    assert ok, reason


def test_unknown_or_oos_flags_fail_closed() -> None:
    with pytest.raises(SystemExit, match="sealed"):
        run_h026_main(["--allow-oos"])
