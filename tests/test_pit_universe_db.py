"""거래대금 기반 PIT 유니버스 빌더 단위 테스트."""

from __future__ import annotations

from datetime import date

import pandas as pd

from src.collector.pit_universe_db import build_liquidity_pit_universe


def _make_ohlcv(
    dates: pd.DatetimeIndex,
    *,
    close: float,
    volume: float,
    open_price: float | None = None,
) -> pd.DataFrame:
    open_val = close if open_price is None else open_price
    return pd.DataFrame(
        {
            "open": [open_val] * len(dates),
            "high": [close] * len(dates),
            "low": [close] * len(dates),
            "close": [close] * len(dates),
            "volume": [volume] * len(dates),
        },
        index=dates,
    )


def test_pit_universe_ranks_by_prior_adtv20_without_lookahead() -> None:
    # 2020-01-01 ~ 2020-01-21 (21일): D = 2020-01-20 (20봉), D+1 = 2020-01-21
    dates_all = pd.date_range("2020-01-01", periods=21, freq="D")
    dates_d = dates_all[:-1]
    d_day = date(2020, 1, 20)
    d_next = date(2020, 1, 21)

    # A: ADTV = 100억, B: ADTV = 80억, C: D까지는 60억이지만 D+1에 1조 스파이크
    df_a = _make_ohlcv(dates_all, close=10_000.0, volume=1_000_000.0)
    df_b = _make_ohlcv(dates_all, close=10_000.0, volume=800_000.0)
    df_c = _make_ohlcv(dates_all, close=10_000.0, volume=600_000.0)
    df_c.loc[pd.Timestamp(d_next), "volume"] = 100_000_000.0

    # D_LOW: ADTV = 40억 (< min_adtv20 50억) -> 제외
    df_low = _make_ohlcv(dates_all, close=10_000.0, volume=400_000.0)

    prices_with_future = {"A": df_a, "B": df_b, "C": df_c, "D_LOW": df_low}
    prices_until_d = {
        code: df.loc[: pd.Timestamp(d_day)].copy() for code, df in prices_with_future.items()
    }
    warmup_days = 20
    assert len(dates_d) == warmup_days

    universe_with_future = build_liquidity_pit_universe(
        prices_with_future,
        [d_day],
        top_n=2,
        min_adtv20=5_000_000_000.0,
        warmup_days=warmup_days,
    )
    universe_until_d = build_liquidity_pit_universe(
        prices_until_d,
        [d_day],
        top_n=2,
        min_adtv20=5_000_000_000.0,
        warmup_days=warmup_days,
    )

    assert universe_with_future[d_day] == ["A", "B"]
    assert universe_until_d[d_day] == universe_with_future[d_day]

    # D+1 시점에서는 C의 D+1 스파이크가 반영되어 C가 1위로 올라와야 한다.
    universe_next = build_liquidity_pit_universe(
        prices_with_future,
        [d_next],
        top_n=2,
        min_adtv20=5_000_000_000.0,
        warmup_days=20,
    )
    assert universe_next[d_next] == ["C", "A"]


def test_pit_universe_excludes_halted_or_short_history() -> None:
    dates = pd.date_range("2020-01-01", periods=20, freq="D")
    d_day = date(2020, 1, 20)

    # 정상 종목
    df_ok = _make_ohlcv(dates, close=10_000.0, volume=1_000_000.0)
    # 19봉만 있는 짧은 이력 종목 (< warmup_days=20)
    df_short = _make_ohlcv(dates[1:], close=10_000.0, volume=2_000_000.0)
    # 최근 20봉 중 하루 거래정지(open <= 0) 종목
    df_halted = _make_ohlcv(dates, close=10_000.0, volume=2_000_000.0)
    df_halted.iloc[5, df_halted.columns.get_loc("open")] = 0.0
    # 최근 20봉 중 하루 종가 0 이하 종목
    df_bad_close = _make_ohlcv(dates, close=10_000.0, volume=2_000_000.0)
    df_bad_close.iloc[10, df_bad_close.columns.get_loc("close")] = 0.0

    universe = build_liquidity_pit_universe(
        {
            "OK": df_ok,
            "SHORT": df_short,
            "HALTED": df_halted,
            "BAD_CLOSE": df_bad_close,
        },
        [d_day],
        top_n=10,
        min_adtv20=5_000_000_000.0,
        warmup_days=20,
    )
    assert universe[d_day] == ["OK"]


def test_pit_universe_handles_unsorted_duplicate_timestamps_and_non_numeric_coercion() -> None:
    dates_all = pd.date_range("2020-01-01", periods=21, freq="D")
    d_day = date(2020, 1, 20)
    d_next = date(2020, 1, 21)

    # 1) 비정렬 + 기준일(D) 중복 타임스탬프 + D+1 스파이크: searchsorted(side='right') 검증
    df_dup_unsorted = _make_ohlcv(dates_all, close=10_000.0, volume=1_000_000.0)
    df_dup_unsorted.loc[pd.Timestamp(d_next), "volume"] = 500_000_000.0
    dup_row = df_dup_unsorted.loc[[pd.Timestamp(d_day)]].copy()
    dup_row["volume"] = 1_200_000.0
    df_dup_unsorted = pd.concat([df_dup_unsorted.iloc[::-1], dup_row])

    # 2) 문자열 숫자 정상 변환 종목
    df_str_valid = _make_ohlcv(dates_all, close=10_000.0, volume=800_000.0)
    df_str_valid["close"] = df_str_valid["close"].astype(str)

    # 3) 비수치 문자열/NaN/inf 포함 종목 -> 제외
    df_non_numeric = _make_ohlcv(dates_all, close=10_000.0, volume=2_000_000.0)
    df_non_numeric["open"] = df_non_numeric["open"].astype(object)
    df_non_numeric.iloc[5, df_non_numeric.columns.get_loc("open")] = "invalid"

    df_inf = _make_ohlcv(dates_all, close=10_000.0, volume=2_000_000.0)
    df_inf.iloc[5, df_inf.columns.get_loc("volume")] = float("inf")

    universe = build_liquidity_pit_universe(
        {
            "DUP_UNSORTED": df_dup_unsorted,
            "STR_VALID": df_str_valid,
            "NON_NUMERIC": df_non_numeric,
            "INF_VOL": df_inf,
        },
        [d_day],
        top_n=10,
        min_adtv20=5_000_000_000.0,
        warmup_days=20,
    )
    assert universe[d_day] == ["DUP_UNSORTED", "STR_VALID"]


def test_pit_universe_excludes_delisted_symbol_after_final_trading_day() -> None:
    """최종 거래일 이후 상장폐지·비활성 종목은 이후 기준일 유니버스에서 제외되어야 한다."""
    dates_all = pd.date_range("2020-01-01", periods=25, freq="D")
    delisted_last_day = dates_all[21].date()
    d_day = dates_all[24].date()

    # DELISTED: 상폐 전까지는 일 거래대금 1,000억으로 압도적 1위지만 22일차 이후 거래 없음
    df_delisted = _make_ohlcv(dates_all[:22], close=50_000.0, volume=2_000_000.0)
    df_active_a = _make_ohlcv(dates_all, close=10_000.0, volume=1_000_000.0)
    df_active_b = _make_ohlcv(dates_all, close=10_000.0, volume=800_000.0)

    universe = build_liquidity_pit_universe(
        {"DELISTED": df_delisted, "ACTIVE_A": df_active_a, "ACTIVE_B": df_active_b},
        [delisted_last_day, d_day],
        top_n=2,
        min_adtv20=5_000_000_000.0,
        warmup_days=20,
    )

    assert universe[delisted_last_day] == ["DELISTED", "ACTIVE_A"]
    assert universe[d_day] == ["ACTIVE_A", "ACTIVE_B"]


def test_pit_universe_normalizes_tz_intraday_and_deduplicates_warmup_days() -> None:
    """타임존·장중 시각은 KST 자정으로 정규화하고, 중복 일봉은 고유 거래일 수를 부풀리지 않는다."""
    dates_20 = pd.date_range("2020-01-01", periods=20, freq="D")
    d_day = dates_20[-1].date()

    # 15:30 KST 타임존 포함 인덱스 -> 자정 정규화 후 기준일 매칭
    tz_idx = dates_20.tz_localize("Asia/Seoul") + pd.Timedelta(hours=15, minutes=30)
    df_tz = _make_ohlcv(tz_idx, close=10_000.0, volume=1_000_000.0)

    # 19 고유 거래일 + d_day 중복 행 1개(총 20행) -> 고유 일수 19일 < warmup_days=20 이므로 제외
    dates_19 = dates_20[1:]
    df_19_dup = _make_ohlcv(dates_19, close=10_000.0, volume=2_000_000.0)
    df_19_dup = pd.concat([df_19_dup, df_19_dup.loc[[pd.Timestamp(d_day)]]])

    universe = build_liquidity_pit_universe(
        {"TZ_OK": df_tz, "DUP_SHORT": df_19_dup},
        [d_day],
        top_n=10,
        min_adtv20=5_000_000_000.0,
        warmup_days=20,
    )
    assert universe[d_day] == ["TZ_OK"]
