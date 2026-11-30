"""
AutoResearchStock — KR market guard + yearly sell-tax table.

Pure functions for Korean-market execution rules used by the
K-Momentum validation loop: daily limit-up detection (no same-day
entry), VI-suspect flagging (extra slippage), and the year-dependent
sell-side tax rate (2021~2023: 0.23%, 0.23%, 0.20% 포함; 2024: 0.18%,
2025: 0.15%, 2026: 0.20%).
"""
from __future__ import annotations

import pandas as pd

LIMIT_UP_THRESHOLD = 0.299  # ±30% limit minus close-rounding margin
VI_RANGE_THRESHOLD = 0.08
VI_CLOSE_FACTOR = 0.97

SELL_TAX_BY_YEAR: dict[int, float] = {
    # 한국 증권거래세 연도별 요율 (매도 측, 2016~2026).
    2016: 0.0030,
    2017: 0.0030,
    2018: 0.0030,
    2019: 0.0030,
    2020: 0.0025,
    2021: 0.0023,
    2022: 0.0023,
    2023: 0.0020,
    2024: 0.0018,
    2025: 0.0015,
    2026: 0.0020,
}


def is_limit_up(df_row: pd.Series, prev_close: float) -> bool:
    """True when the day closed at (or effectively at) the upper limit.

    Args:
        df_row: Single-day OHLCV row with a 'close' field.
        prev_close: Previous trading day's close (caller-supplied —
            a single bar cannot carry it).
    """
    return bool(df_row["close"] / prev_close - 1 >= LIMIT_UP_THRESHOLD)


def is_open_limit_up(df_row: pd.Series, prev_close: float) -> bool:
    """D+1 시가가 전일 종가 대비 상한가인지 판정한다.

    D+1 종가로 상한가를 판정하면 당일 종가 정보를 매수 판정에 사용하는
    룩어헤드가 생긴다. 시가 체결을 가정하는 경로에서는 시가 기준으로
    매수 가능 여부를 판단해야 한다. ``prev_close <= 0``이면 판정 불가로
    False를 돌려준다.

    Args:
        df_row: D+1 단일 일봉(``open`` 필드 필요).
        prev_close: D일 종가(호출자가 전달).
    """
    if prev_close <= 0:
        return False
    return bool(float(df_row["open"]) / prev_close - 1.0 >= LIMIT_UP_THRESHOLD)


def is_vi_suspect(df_row: pd.Series) -> bool:
    """True for wide-range days closing well off the high (VI proxy).

    Daily bars cannot observe an actual VI halt, so a large intraday
    range with a weak close stands in for a suspected halt.
    """
    high = float(df_row["high"])
    low = float(df_row["low"])
    close = float(df_row["close"])
    return (high - low) / close > VI_RANGE_THRESHOLD and close < high * VI_CLOSE_FACTOR


def get_sell_tax_rate(year: int, *, is_etf: bool = False) -> float:
    """연도별 매도 측 증권거래세율을 반환한다.

    국내 상장 ETF 매도는 증권거래세가 면제되므로 ``is_etf=True``일 때
    ``0.0``을 반환하고, 일반 주식은 ``SELL_TAX_BY_YEAR``에서 해당 연도
    세율을 조회한다.

    Args:
        year: 매도 발생 연도(``2016``~``2026``).
        is_etf: ETF 여부. ``True``이면 거래세 면제(``0.0``).
    """
    if is_etf:
        return 0.0
    return SELL_TAX_BY_YEAR[year]


TICK_TABLE: tuple[tuple[int, int], ...] = (
    (1000, 1),
    (5000, 5),
    (10000, 10),
    (50000, 50),
    (100000, 100),
    (500000, 500),
)


def _tick_size(price: int) -> int:
    """KRX tick size for a price level."""
    for ceiling, tick in TICK_TABLE:
        if price < ceiling:
            return tick
    return 1000


def adjust_buy_price(price: int, suspect: bool) -> int:
    """Add one tick of slippage for VI-suspect bars, else pass through."""
    return price + _tick_size(price) if suspect else price
