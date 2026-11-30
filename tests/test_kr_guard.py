"""
Tests for src.backtest.kr_guard — KR limit-up/VI guards and yearly tax table.
"""
from __future__ import annotations

import pandas as pd
import pytest

from src.backtest.kr_guard import (
    adjust_buy_price,
    get_sell_tax_rate,
    is_limit_up,
    is_vi_suspect,
)


def test_limit_up_blocks_same_day_entry() -> None:
    row = pd.Series(
        {"open": 10000, "high": 13000, "low": 10000, "close": 12950, "volume": 1000}
    )
    assert is_limit_up(row, 9960) is True
    assert is_limit_up(row, 10000) is False


def test_sell_tax_year_table() -> None:
    assert get_sell_tax_rate(2026) == pytest.approx(0.0020)
    assert get_sell_tax_rate(2024) == pytest.approx(0.0018)


def test_sell_tax_table_covers_research_years() -> None:
    assert get_sell_tax_rate(2021) == pytest.approx(0.0023)
    assert get_sell_tax_rate(2022) == pytest.approx(0.0023)
    assert get_sell_tax_rate(2023) == pytest.approx(0.0020)
    assert get_sell_tax_rate(2024) == pytest.approx(0.0018)
    assert get_sell_tax_rate(2025) == pytest.approx(0.0015)
    assert get_sell_tax_rate(2026) == pytest.approx(0.0020)


def test_vi_suspect_flags_wide_range_close_off_high() -> None:
    suspect = pd.Series(
        {"open": 10000, "high": 11200, "low": 10000, "close": 10600, "volume": 1000}
    )
    assert is_vi_suspect(suspect) is True
    calm = pd.Series(
        {"open": 10000, "high": 10100, "low": 9950, "close": 10050, "volume": 1000}
    )
    assert is_vi_suspect(calm) is False


def test_adjust_buy_price_adds_one_tick_on_suspect() -> None:
    base, ticked = 10000, 10050
    assert adjust_buy_price(base, True) == ticked
    assert adjust_buy_price(base, False) == base


def test_sell_tax_table_covers_2016_to_2026() -> None:
    for yr in (2016, 2017, 2018, 2019):
        assert get_sell_tax_rate(yr) == pytest.approx(0.0030)
    assert get_sell_tax_rate(2020) == pytest.approx(0.0025)
    assert get_sell_tax_rate(2021) == pytest.approx(0.0023)
    assert get_sell_tax_rate(2026) == pytest.approx(0.0020)


def test_sell_tax_rate_is_zero_for_etf() -> None:
    assert get_sell_tax_rate(2016, is_etf=True) == 0.0
    assert get_sell_tax_rate(2026, is_etf=True) == 0.0


def test_sell_tax_rate_rejects_unknown_year() -> None:
    with pytest.raises(KeyError):
        get_sell_tax_rate(2014)
