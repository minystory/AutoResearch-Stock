"""H-015 핵심 설정·비용·지표·신호 단위 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from src.research.h015_core import (
    ADTV_FLOOR,
    JITTER_CONFIGS,
    H015Config,
    H015Cost,
    combine_slots,
    compute_indicators,
    compute_signal_series,
    run_slot,
)
from src.rule_engine.exit import ExitReason

SYNTHETIC_BARS = 60
HIGH_VOLUME = 1_000_000.0
LOW_VOLUME = 1_000.0
BASE_PRICE = 10_000
EXPECTED_ROUNDTRIP_LOSS = 0.004295
ROUNDTRIP_TOLERANCE = 0.0001
SIGNAL_BAR_POS = 38


def _synthetic_ohlcv(bars: int = SYNTHETIC_BARS, volume: float = HIGH_VOLUME) -> pd.DataFrame:
    """위치 38 부근에서 ZLR 신호를 발생시키는 합성 60봉 OHLCV를 만든다."""
    typical = [
        10_000.0 + 6.0 * i + 300.0 * math.sin(i / 7.0 + 1.5) + 100.0 * math.sin(i / 2.0 + 4.5)
        for i in range(bars)
    ]
    index = pd.bdate_range("2016-02-15", periods=bars)
    return pd.DataFrame(
        {
            "open": typical,
            "high": typical,
            "low": typical,
            "close": typical,
            "volume": [volume] * bars,
        },
        index=index,
    )


def test_cost_buy_sell_roundtrip_is_0_43pct() -> None:
    cost = H015Cost()
    bought = cost.buy_price(BASE_PRICE)
    sold = cost.sell_price(BASE_PRICE)

    assert isinstance(bought, int)
    assert isinstance(sold, int)
    assert bought > BASE_PRICE
    assert sold < BASE_PRICE

    roundtrip_loss = 1.0 - (sold / bought)
    assert math.isclose(roundtrip_loss, EXPECTED_ROUNDTRIP_LOSS, abs_tol=ROUNDTRIP_TOLERANCE)


def test_compute_indicators_columns_and_dtypes() -> None:
    frame = _synthetic_ohlcv()
    ind = compute_indicators(frame)

    expected_cols = {
        "open",
        "high",
        "low",
        "close",
        "volume",
        "cci9",
        "adtv20",
        "tradable",
        "signal_raw",
    }
    assert expected_cols.issubset(set(ind.columns))
    assert ind.index.equals(frame.index)
    for col in ("open", "high", "low", "close", "volume"):
        assert ind[col].dtype == float
    assert ind["tradable"].dtype == bool
    assert ind["signal_raw"].dtype == bool
    assert bool(ind["signal_raw"].any()) is True


def test_adtv_floor_and_untradable_excluded() -> None:
    high_df = _synthetic_ohlcv(volume=HIGH_VOLUME)
    high_ind = compute_indicators(high_df)
    assert bool(high_ind["signal_raw"].iloc[SIGNAL_BAR_POS]) is True
    assert float(high_ind["adtv20"].iloc[SIGNAL_BAR_POS]) >= ADTV_FLOOR

    low_df = _synthetic_ohlcv(volume=LOW_VOLUME)
    low_ind = compute_indicators(low_df)
    assert float(low_ind["adtv20"].iloc[SIGNAL_BAR_POS]) < ADTV_FLOOR
    assert bool(low_ind["signal_raw"].iloc[SIGNAL_BAR_POS]) is False

    untradable_df = high_df.copy()
    untradable_df.iloc[SIGNAL_BAR_POS, untradable_df.columns.get_loc("open")] = 0.0
    untradable_ind = compute_indicators(untradable_df)
    assert bool(untradable_ind["tradable"].iloc[SIGNAL_BAR_POS]) is False
    assert bool(untradable_ind["signal_raw"].iloc[SIGNAL_BAR_POS]) is False


def test_compute_signal_series_filters_window() -> None:
    frame = _synthetic_ohlcv()
    cfg = H015Config()
    signal_day = pd.Timestamp(frame.index[SIGNAL_BAR_POS])
    after_signal_start = pd.Timestamp(frame.index[SIGNAL_BAR_POS + 1])
    end_day = pd.Timestamp(frame.index[-1])

    inside = compute_signal_series(frame, cfg, start=signal_day, end=end_day)
    assert inside.dtype == bool
    assert inside.index.equals(frame.index)
    assert bool(inside.iloc[SIGNAL_BAR_POS]) is True

    excluded = compute_signal_series(frame, cfg, start=after_signal_start, end=end_day)
    assert bool(excluded.iloc[: SIGNAL_BAR_POS + 1].any()) is False
    assert bool(excluded.iloc[SIGNAL_BAR_POS]) is False

    before_end = pd.Timestamp(frame.index[SIGNAL_BAR_POS - 1])
    excluded_after_end = compute_signal_series(
        frame, cfg, start=pd.Timestamp(frame.index[0]), end=before_end
    )
    assert bool(excluded_after_end.iloc[SIGNAL_BAR_POS]) is False


def test_jitter_configs_match_prereg() -> None:
    expected = (
        H015Config(cci_period=10),
        H015Config(trend_level=110.0),
        H015Config(sustain_window=5),
        H015Config(max_hold_days=15),
    )
    assert expected == JITTER_CONFIGS


SLOT_CAPITAL = 10_000_000.0
DEFAULT_ADTV20 = 10_000_000_000.0


def _make_slot_inputs(
    bars: int = 30,
    start_date: str = "2020-01-02",
    base_price: float = 10_000.0,
) -> tuple[pd.DataFrame, pd.Series]:
    """슬롯 시뮬레이션 단위 테스트용 지표 DataFrame과 빈 신호 Series를 생성한다."""
    index = pd.bdate_range(start_date, periods=bars)
    cci_vals = [100.0 + float(i) for i in range(bars)]
    ind = pd.DataFrame(
        {
            "open": [base_price] * bars,
            "high": [base_price + 100.0] * bars,
            "low": [base_price - 100.0] * bars,
            "close": [base_price] * bars,
            "volume": [HIGH_VOLUME] * bars,
            "cci9": cci_vals,
            "adtv20": [DEFAULT_ADTV20] * bars,
            "tradable": [True] * bars,
        },
        index=index,
    )
    signals = pd.Series([False] * bars, index=index, dtype=bool)
    return ind, signals


def test_entry_fills_next_open_with_cost() -> None:
    ind, signals = _make_slot_inputs(bars=10)
    signals.iloc[2] = True
    ind.iloc[3, ind.columns.get_loc("open")] = 10_000.0
    ind.iloc[3, ind.columns.get_loc("close")] = 10_200.0
    # 진입 다음날(D+2 = 4) CCI 하향 후크 → 5번 봉 시가 청산
    ind.iloc[4, ind.columns.get_loc("cci9")] = float(ind["cci9"].iloc[3]) - 5.0
    ind.iloc[5, ind.columns.get_loc("open")] = 10_500.0

    cost = H015Cost()
    cfg = H015Config()
    res = run_slot(
        ind,
        signals,
        cost,
        cfg,
        SLOT_CAPITAL,
        "069500",
        start=pd.Timestamp(ind.index[0]),
        end=pd.Timestamp(ind.index[-1]),
    )

    expected_buy = cost.buy_price(10_000)
    expected_sell = cost.sell_price(10_500)
    qty = math.floor(SLOT_CAPITAL / expected_buy)
    expected_fees = (expected_buy - 10_000) * qty + (10_500 - expected_sell) * qty

    assert res.entry_signal_positions == [2]
    assert res.exit_fill_positions == [5]
    assert res.cost_counts == [(1, 1)]
    assert res.total_buy_calls == 1
    assert res.total_sell_calls == 1
    assert res.total_fees == expected_fees
    assert len(res.trades) == 1

    trade = res.trades[0]
    assert trade.entry_date == ind.index[3].date()
    assert trade.exit_date == ind.index[5].date()
    assert trade.entry_price == expected_buy
    assert trade.exit_price == expected_sell
    assert trade.exit_reason == ExitReason.TREND_EXHAUST

    expected_cash_3 = SLOT_CAPITAL - float(qty * expected_buy)
    expected_inv_3 = float(qty) * 10_200.0
    assert math.isclose(res.cash[3], expected_cash_3, abs_tol=1e-6)
    assert math.isclose(res.invested[3], expected_inv_3, abs_tol=1e-6)
    assert math.isclose(float(res.equity.iloc[3]), expected_cash_3 + expected_inv_3, abs_tol=1e-6)


def test_untradable_next_bar_skips_entry() -> None:
    cost = H015Cost()
    cfg = H015Config()

    # 케이스 1: D+1 volume == 0 (이월 없이 스킵)
    ind_zero_vol, signals_a = _make_slot_inputs(bars=10)
    signals_a.iloc[2] = True
    ind_zero_vol.iloc[3, ind_zero_vol.columns.get_loc("volume")] = 0.0
    ind_zero_vol.iloc[3, ind_zero_vol.columns.get_loc("tradable")] = False
    res_a = run_slot(
        ind_zero_vol,
        signals_a,
        cost,
        cfg,
        SLOT_CAPITAL,
        "069500",
        start=pd.Timestamp(ind_zero_vol.index[0]),
        end=pd.Timestamp(ind_zero_vol.index[-1]),
    )
    assert res_a.trades == []
    assert res_a.diagnostics["untradable_entry_skipped"] == 1
    assert res_a.diagnostics["entries"] == 0
    assert res_a.total_buy_calls == 0

    # 케이스 2: D+1 open <= 0 (이월 없이 스킵)
    ind_zero_open, signals_b = _make_slot_inputs(bars=10)
    signals_b.iloc[2] = True
    ind_zero_open.iloc[3, ind_zero_open.columns.get_loc("open")] = 0.0
    ind_zero_open.iloc[3, ind_zero_open.columns.get_loc("tradable")] = False
    res_b = run_slot(
        ind_zero_open,
        signals_b,
        cost,
        cfg,
        SLOT_CAPITAL,
        "069500",
        start=pd.Timestamp(ind_zero_open.index[0]),
        end=pd.Timestamp(ind_zero_open.index[-1]),
    )
    assert res_b.trades == []
    assert res_b.diagnostics["untradable_entry_skipped"] == 1
    assert res_b.diagnostics["entries"] == 0
    assert res_b.total_buy_calls == 0


def test_hook_exit_next_open() -> None:
    ind, signals = _make_slot_inputs(bars=10)
    signals.iloc[1] = True
    # 진입 체결(2번 봉) 다음날(3번 봉) CCI9 하락 → 4번 봉 시가 청산
    ind.iloc[3, ind.columns.get_loc("cci9")] = float(ind["cci9"].iloc[2]) - 1.0
    ind.iloc[4, ind.columns.get_loc("open")] = 10_300.0

    cost = H015Cost()
    res = run_slot(
        ind,
        signals,
        cost,
        H015Config(),
        SLOT_CAPITAL,
        "069500",
        start=pd.Timestamp(ind.index[0]),
        end=pd.Timestamp(ind.index[-1]),
    )

    assert len(res.trades) == 1
    assert res.exit_fill_positions == [4]
    assert res.trades[0].exit_reason == ExitReason.TREND_EXHAUST
    assert res.trades[0].exit_date == ind.index[4].date()
    assert res.trades[0].exit_price == cost.sell_price(10_300)
    assert res.diagnostics["hook_exits"] == 1


def test_time_stop_exits_after_20_held_days() -> None:
    ind, signals = _make_slot_inputs(bars=30)
    signals.iloc[2] = True  # 3번 봉 진입 체결(1일째) → 22번 봉(20일째) 판정 → 23번 봉 시가 청산

    res = run_slot(
        ind,
        signals,
        H015Cost(),
        H015Config(max_hold_days=20),
        SLOT_CAPITAL,
        "069500",
        start=pd.Timestamp(ind.index[0]),
        end=pd.Timestamp(ind.index[-1]),
    )

    assert len(res.trades) == 1
    assert res.entry_signal_positions == [2]
    assert res.exit_fill_positions == [23]
    assert res.trades[0].exit_date == ind.index[23].date()
    assert res.trades[0].exit_reason == ExitReason.TIME_STOP
    assert res.diagnostics["time_stop_exits"] == 1


def test_lockout_boundary_0_5_rejected_6_accepted() -> None:
    ind, signals = _make_slot_inputs(bars=20)
    # 1번 봉 신호 → 2번 봉 매수 → 3번 봉 후크 → 4번 봉 청산 체결(e = 4)
    signals.iloc[1] = True
    ind.iloc[3, ind.columns.get_loc("cci9")] = float(ind["cci9"].iloc[2]) - 1.0
    # e(4), e+5(9) 신호 거절, e+6(10) 신호 허용 → 11번 봉 매수 → 12번 봉 후크 → 13번 봉 청산
    signals.iloc[4] = True
    signals.iloc[9] = True
    signals.iloc[10] = True
    ind.iloc[12, ind.columns.get_loc("cci9")] = float(ind["cci9"].iloc[11]) - 1.0

    res = run_slot(
        ind,
        signals,
        H015Cost(),
        H015Config(reentry_lockout=5),
        SLOT_CAPITAL,
        "069500",
        start=pd.Timestamp(ind.index[0]),
        end=pd.Timestamp(ind.index[-1]),
    )

    assert res.entry_signal_positions == [1, 10]
    assert res.exit_fill_positions == [4, 13]
    assert res.diagnostics["lockout_rejected"] == 2
    assert len(res.trades) == 2


def test_last_bar_forced_close_with_cost() -> None:
    ind, signals = _make_slot_inputs(bars=10)
    signals.iloc[2] = True
    ind.iloc[-1, ind.columns.get_loc("close")] = 11_000.0

    cost = H015Cost()
    res = run_slot(
        ind,
        signals,
        cost,
        H015Config(),
        SLOT_CAPITAL,
        "069500",
        start=pd.Timestamp(ind.index[0]),
        end=pd.Timestamp(ind.index[-1]),
    )

    assert len(res.trades) == 1
    trade = res.trades[0]
    assert trade.exit_reason == ExitReason.PORTFOLIO_STOP
    assert trade.exit_date == ind.index[-1].date()
    assert trade.exit_price == cost.sell_price(11_000)
    assert res.cost_counts == [(1, 1)]
    assert res.total_buy_calls == 1
    assert res.total_sell_calls == 1
    assert res.diagnostics["forced_exits"] == 1
    assert res.invested[-1] == 0.0
    assert math.isclose(float(res.equity.iloc[-1]), res.cash[-1], abs_tol=1e-6)


def test_signal_on_last_bar_skipped() -> None:
    ind, signals = _make_slot_inputs(bars=10)
    signals.iloc[-1] = True

    res = run_slot(
        ind,
        signals,
        H015Cost(),
        H015Config(),
        SLOT_CAPITAL,
        "069500",
        start=pd.Timestamp(ind.index[0]),
        end=pd.Timestamp(ind.index[-1]),
    )

    assert res.trades == []
    assert res.diagnostics["no_next_bar"] == 1
    assert res.total_buy_calls == 0


def test_combine_slots_sums_equity_and_trades() -> None:
    ind1, sig1 = _make_slot_inputs(bars=12, start_date="2020-01-02")
    sig1.iloc[1] = True
    ind1.iloc[3, ind1.columns.get_loc("cci9")] = float(ind1["cci9"].iloc[2]) - 1.0
    ind1.iloc[4, ind1.columns.get_loc("open")] = 10_400.0

    # 두 번째 슬롯은 달력 2거래일 늦게 시작(상장 후 편입 시 bfill 금지 검증)
    calendar = pd.DatetimeIndex(ind1.index)
    ind2, sig2 = _make_slot_inputs(bars=10, start_date=str(calendar[2].date()))
    sig2.iloc[1] = True
    ind2.iloc[3, ind2.columns.get_loc("cci9")] = float(ind2["cci9"].iloc[2]) - 1.0
    ind2.iloc[4, ind2.columns.get_loc("open")] = 10_600.0

    cost = H015Cost()
    cfg = H015Config()
    slot1 = run_slot(
        ind1, sig1, cost, cfg, SLOT_CAPITAL, "069500", start=calendar[0], end=calendar[-1]
    )
    slot2 = run_slot(
        ind2, sig2, cost, cfg, SLOT_CAPITAL, "229200", start=calendar[0], end=calendar[-1]
    )

    portfolio = combine_slots(
        {"069500": slot1, "229200": slot2},
        calendar=calendar,
        starting_capital=int(SLOT_CAPITAL * 2),
    )

    assert portfolio.equity_curve.columns.tolist() == ["equity"]
    assert portfolio.equity_curve.index.equals(calendar)
    # 0번 봉에서는 slot2가 시작 전이므로 slot2 초기 자본으로 채워진다(.bfill 금지).
    assert math.isclose(
        float(portfolio.equity_curve["equity"].iloc[0]),
        float(slot1.equity.iloc[0]) + SLOT_CAPITAL,
        abs_tol=1e-6,
    )
    assert math.isclose(
        float(portfolio.equity_curve["equity"].iloc[-1]),
        float(slot1.equity.iloc[-1]) + float(slot2.equity.iloc[-1]),
        abs_tol=1e-6,
    )
    assert portfolio.total_fees == slot1.total_fees + slot2.total_fees
    assert portfolio.summary.total_fees_krw == portfolio.total_fees
    assert portfolio.summary.total_trades == 2
    assert [t.code for t in portfolio.trades] == ["069500", "229200"]
    assert portfolio.diagnostics["entries"] == 2


def test_no_negative_cash_and_invested_le_equity() -> None:
    ind, signals = _make_slot_inputs(bars=25)
    # 1차 진입: adtv_cap 제한 발생 + 보유 중 종가 NaN 구간 포함
    signals.iloc[1] = True
    ind.iloc[1, ind.columns.get_loc("adtv20")] = 500_000_000.0  # 1% = 5_000_000 < 10_000_000
    ind.iloc[3, ind.columns.get_loc("close")] = np.nan
    ind.iloc[4, ind.columns.get_loc("cci9")] = float(ind["cci9"].iloc[3]) - 1.0
    # 2차 진입: 1주 매수 불가 수준(qty == 0)으로 비용 카운터 증가 없이 스킵
    signals.iloc[12] = True
    ind.iloc[13, ind.columns.get_loc("open")] = 50_000_000.0

    res = run_slot(
        ind,
        signals,
        H015Cost(),
        H015Config(),
        SLOT_CAPITAL,
        "069500",
        start=pd.Timestamp(ind.index[0]),
        end=pd.Timestamp(ind.index[-1]),
    )

    assert res.diagnostics["locked_cap_entries"] == 1
    assert res.diagnostics["entries"] == 1
    assert res.total_buy_calls == 1
    assert res.total_sell_calls == 1
    for i in range(len(res.equity)):
        assert res.cash[i] >= 0.0
        assert 0.0 <= res.invested[i] <= float(res.equity.iloc[i])
        assert math.isclose(res.cash[i] + res.invested[i], float(res.equity.iloc[i]), abs_tol=1e-6)


def test_halt_defers_exit_without_double_count() -> None:
    ind, signals = _make_slot_inputs(bars=12)
    signals.iloc[1] = True  # 2번 봉 매수
    ind.iloc[3, ind.columns.get_loc("cci9")] = float(ind["cci9"].iloc[2]) - 1.0  # 4번 봉 청산 예약
    ind.iloc[4, ind.columns.get_loc("tradable")] = False  # 4번 봉 거래정지 → 이월
    ind.iloc[5, ind.columns.get_loc("open")] = 10_200.0

    cost = H015Cost()
    res = run_slot(
        ind,
        signals,
        cost,
        H015Config(),
        SLOT_CAPITAL,
        "069500",
        start=pd.Timestamp(ind.index[0]),
        end=pd.Timestamp(ind.index[-1]),
    )

    assert res.diagnostics["halt"] == 1
    assert res.diagnostics["hook_exits"] == 1
    assert res.exit_fill_positions == [5]
    assert len(res.trades) == 1
    assert res.trades[0].exit_reason == ExitReason.TREND_EXHAUST
    assert res.trades[0].exit_price == cost.sell_price(10_200)
