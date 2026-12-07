"""H-006 2계층 공분산 변동성 타게팅 개별주 + 130730 집행 엔진 단위 테스트."""

from __future__ import annotations

import math
from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.backtest.engine import CostModel
from src.portfolio.h006_voltarget_engine import (
    StockVolTargetConfig,
    compute_basket_realized_vol,
    compute_h006_regime_scale,
    run_h006_backtest,
)
from src.regime.state_machine import RegimePhase, RegimeStateMachine, scan_regimes

ANNUALIZATION_FACTOR = 252.0
TEST_CAPITAL_KRW = 100_000_000
BASE_STOCK_PRICE = 10_000.0
BASE_TAX_PRICE = 100_000.0
HIGH_BAND = 1.005
LOW_BAND = 0.995
DEFAULT_VOLUME = 1_000_000.0

DEFAULT_VOL_FLOOR = 0.05
DEFAULT_TARGET_VOL = 0.10
EXPECTED_ZERO = 0.0
EXPECTED_HALF = 0.5
EXPECTED_ONE = 1.0
EXPECTED_TWO = 2
EXPECTED_THREE = 3
EXPECTED_FOUR = 4
MIN_HALT_NAV = 40_000_000.0
SMALL_DEADBAND_DROP_TOL = 0.90
MIN_HALF_SELL_RATIO = 0.45
MAX_HALF_SELL_RATIO = 0.60
MIN_ETF_SWEEP_VALUE = 45_000_000.0
ANALYTICAL_TOL = 1e-6

TAX_2024_STOCK_RATE = 0.0018
DOUBLE_TAX_MULT = 2.0
HALF_QTY_TOL = 2


def _make_ohlcv(
    closes: np.ndarray | list[float],
    *,
    start: str = "2024-01-02",
    opens: np.ndarray | list[float] | None = None,
    capitalized: bool = False,
) -> pd.DataFrame:
    """영업일 인덱스 기반 OHLCV DataFrame을 생성한다."""
    close_arr = np.asarray(closes, dtype=float)
    open_arr = close_arr.copy() if opens is None else np.asarray(opens, dtype=float)
    idx = pd.bdate_range(start, periods=len(close_arr))
    high_arr = np.where(close_arr > 0.0, np.maximum(open_arr, close_arr) * HIGH_BAND, 0.0)
    low_arr = np.where(close_arr > 0.0, np.minimum(open_arr, close_arr) * LOW_BAND, 0.0)
    vol_arr = np.where(close_arr > 0.0, DEFAULT_VOLUME, 0.0)
    if capitalized:
        return pd.DataFrame(
            {
                "Open": open_arr,
                "High": high_arr,
                "Low": low_arr,
                "Close": close_arr,
                "Volume": vol_arr,
            },
            index=idx,
        )
    return pd.DataFrame(
        {
            "open": open_arr,
            "high": high_arr,
            "low": low_arr,
            "close": close_arr,
            "volume": vol_arr,
        },
        index=idx,
    )


def _alternating_prices(
    base: float,
    returns: list[float],
) -> np.ndarray:
    """주어진 일간 수익률 시퀀스로부터 종가 배열을 생성한다."""
    prices = [base]
    for ret in returns:
        prices.append(prices[-1] * (1.0 + ret))
    return np.asarray(prices, dtype=float)


def _recover_qty_from_trade(entry_price: int, exit_price: int, profit_krw: int) -> int:
    """손익과 매수·매도 단가 차이로 체결 수량을 역산한다."""
    diff = exit_price - entry_price
    assert diff != 0
    return round(profit_krw / diff)


def test_stock_vol_target_config_validation() -> None:
    """잘못된 설정 파라미터는 ValueError를 발생시켜야 한다."""
    with pytest.raises(ValueError, match="capital"):
        StockVolTargetConfig(capital=0)
    with pytest.raises(ValueError, match="top_k"):
        StockVolTargetConfig(top_k=0)
    with pytest.raises(ValueError, match="buffer_rank"):
        StockVolTargetConfig(buffer_rank=0)
    with pytest.raises(ValueError, match="vol_rebalance_days"):
        StockVolTargetConfig(vol_rebalance_days=0)
    with pytest.raises(ValueError, match="vol_lookback"):
        StockVolTargetConfig(vol_lookback=1)
    with pytest.raises(ValueError, match="target_vol"):
        StockVolTargetConfig(target_vol=0.0)
    with pytest.raises(ValueError, match="target_vol"):
        StockVolTargetConfig(target_vol=float("nan"))
    with pytest.raises(ValueError, match="vol_floor"):
        StockVolTargetConfig(vol_floor=-0.01)
    with pytest.raises(ValueError, match="exposure_deadband"):
        StockVolTargetConfig(exposure_deadband=1.2)
    with pytest.raises(ValueError, match="quarterly_trim_band"):
        StockVolTargetConfig(quarterly_trim_band=-0.05)
    with pytest.raises(ValueError, match="cash_sweep_band"):
        StockVolTargetConfig(cash_sweep_band=float("inf"))
    with pytest.raises(ValueError, match="sell_tax_multiplier"):
        StockVolTargetConfig(sell_tax_multiplier=-1.0)
    with pytest.raises(ValueError, match="sell_tax_multiplier"):
        StockVolTargetConfig(sell_tax_multiplier=float("nan"))


def test_intermediate_20d_vol_spike_trims_stocks_and_sweeps_etf() -> None:
    """중간 20일 점검일에 변동성 급등 시 보유주가 실제 ~50% 매도되고 130730으로 스윕된다."""
    warmup = 80
    bt_len = 30
    total_bars = warmup + bt_len

    # 워밍업 ~ day[0]: 일간 ±0.35% 저변동성 (연환산 ~5.5% < target_vol=10%) -> 초기 노출 ~100%
    low_a = [0.0035 if i % 2 == 0 else -0.0035 for i in range(warmup)]
    low_b = [0.0035 if (i // 2) % 2 == 0 else -0.0035 for i in range(warmup)]
    # day[1..20]: 일간 ±2.2% 급등락 (60일 실현 변동성 ~21%) -> e_target ~0.48 (~52% 감량)
    high_ret = [0.022 if i % 2 == 0 else -0.022 for i in range(bt_len - 1)]

    closes_a = _alternating_prices(BASE_STOCK_PRICE, low_a + high_ret)
    closes_b = _alternating_prices(BASE_STOCK_PRICE, low_b + high_ret)
    etf_closes = np.full(total_bars, BASE_STOCK_PRICE, dtype=float)

    df_a = _make_ohlcv(closes_a, start="2024-01-02")
    df_b = _make_ohlcv(closes_b, start="2024-01-02")
    df_etf = _make_ohlcv(etf_closes, start="2024-01-02")

    bt_idx = df_a.index[warmup:]
    bt_days = [ts.date() for ts in bt_idx]
    panel = pd.DataFrame({"A": 2.0, "B": 1.0}, index=bt_idx)
    universe = {d: ["A", "B"] for d in bt_days}

    cfg = StockVolTargetConfig(
        capital=TEST_CAPITAL_KRW,
        top_k=2,
        buffer_rank=4,
        alpha_rebalance_dates=frozenset({bt_days[0]}),
        vol_rebalance_days=20,
        vol_lookback=60,
        target_vol=DEFAULT_TARGET_VOL,
        vol_floor=DEFAULT_VOL_FLOOR,
        exposure_deadband=0.10,
        quarterly_trim_band=0.02,
        cash_sweep_band=0.05,
    )

    out = run_h006_backtest(
        {"130730": df_etf},
        {"A": df_a, "B": df_b},
        universe,
        panel,
        bt_days,
        config=cfg,
    )

    # day[20] 위험 점검 후 day[21] 시가에 A·B 실제 부분 매도가 발생해야 한다.
    trim_a = [t for t in out.trades if t.code == "A" and t.exit_date == bt_days[21]]
    trim_b = [t for t in out.trades if t.code == "B" and t.exit_date == bt_days[21]]
    final_a = [t for t in out.trades if t.code == "A" and t.exit_date == bt_days[-1]]
    final_b = [t for t in out.trades if t.code == "B" and t.exit_date == bt_days[-1]]
    assert len(trim_a) == 1
    assert len(trim_b) == 1
    assert len(final_a) == 1
    assert len(final_b) == 1

    sold_a = _recover_qty_from_trade(
        trim_a[0].entry_price, trim_a[0].exit_price, trim_a[0].profit_krw
    )
    rem_a = _recover_qty_from_trade(
        final_a[0].entry_price, final_a[0].exit_price, final_a[0].profit_krw
    )
    sold_b = _recover_qty_from_trade(
        trim_b[0].entry_price, trim_b[0].exit_price, trim_b[0].profit_krw
    )
    rem_b = _recover_qty_from_trade(
        final_b[0].entry_price, final_b[0].exit_price, final_b[0].profit_krw
    )
    assert sold_a > 0
    assert rem_a > 0
    assert sold_b > 0
    assert rem_b > 0

    ratio_a = sold_a / (sold_a + rem_a)
    ratio_b = sold_b / (sold_b + rem_b)
    assert MIN_HALF_SELL_RATIO <= ratio_a <= MAX_HALF_SELL_RATIO
    assert MIN_HALF_SELL_RATIO <= ratio_b <= MAX_HALF_SELL_RATIO

    # 매각 대금이 130730 매수로 스윕되어 day[21] 진입 ETF 거래가 기록되어야 한다.
    etf_trades = [t for t in out.trades if t.code == "130730" and t.entry_date == bt_days[21]]
    assert len(etf_trades) == 1
    etf_qty = _recover_qty_from_trade(
        etf_trades[0].entry_price, etf_trades[0].exit_price, etf_trades[0].profit_krw
    )
    assert etf_qty * etf_trades[0].entry_price >= MIN_ETF_SWEEP_VALUE
    assert out.diagnostics["rebalance_count"] == EXPECTED_TWO


def test_intermediate_20d_deadband_suppresses_trades() -> None:
    """|E_target - E_current| < 0.10 이고 s_regime > 0 인 중간 20일 점검일에는 0건 매매한다."""
    warmup = 80
    bt_len = 30
    total_bars = warmup + bt_len

    # 워밍업: ±0.72% 교대 -> 일간 std ~0.00725 -> 연환산 ~11.5% (e_target ~0.87)
    base_rets = [0.0072 if i % 2 == 0 else -0.0072 for i in range(warmup)]
    # 이후 20일: ±0.74% (연환산 ~11.8%, |E_target - E_current| ~0.02 < 0.10 데드밴드 내부)
    mild_rets = [0.0074 if i % 2 == 0 else -0.0074 for i in range(bt_len - 1)]

    closes_a = _alternating_prices(BASE_STOCK_PRICE, base_rets + mild_rets)
    closes_b = _alternating_prices(BASE_STOCK_PRICE, base_rets + mild_rets)
    etf_closes = np.full(total_bars, BASE_STOCK_PRICE, dtype=float)

    df_a = _make_ohlcv(closes_a, start="2024-01-02")
    df_b = _make_ohlcv(closes_b, start="2024-01-02")
    df_etf = _make_ohlcv(etf_closes, start="2024-01-02")

    bt_idx = df_a.index[warmup:]
    bt_days = [ts.date() for ts in bt_idx]
    panel = pd.DataFrame({"A": 2.0, "B": 1.0}, index=bt_idx)
    universe = {d: ["A", "B"] for d in bt_days}

    cfg = StockVolTargetConfig(
        capital=TEST_CAPITAL_KRW,
        top_k=2,
        buffer_rank=4,
        alpha_rebalance_dates=frozenset({bt_days[0]}),
        vol_rebalance_days=20,
        vol_lookback=60,
        target_vol=DEFAULT_TARGET_VOL,
        vol_floor=DEFAULT_VOL_FLOOR,
        exposure_deadband=0.10,
    )

    out = run_h006_backtest(
        {"130730": df_etf},
        {"A": df_a, "B": df_b},
        universe,
        panel,
        bt_days,
        config=cfg,
        regime_scale_by_day=dict.fromkeys(bt_days, 1.0),
    )

    # 중간 청산/리사이징 거래가 전혀 없고 종료일 청산 거래만 존재해야 한다.
    mid_trades = [t for t in out.trades if t.exit_date != bt_days[-1]]
    assert mid_trades == []
    assert out.diagnostics["rebalance_count"] == 1


def test_compute_basket_realized_vol_fallbacks() -> None:
    """단일종목, 공통 <20행 대각 폴백, 0변동성 상수 주가 모두 유한 vol_floor 이상을 반환한다."""
    idx_60 = pd.bdate_range("2024-01-02", periods=65)
    sig_day = idx_60[-1].date()

    # 1) 빈/비양수 비중 -> vol_floor
    assert (
        compute_basket_realized_vol({}, {}, sig_day, vol_floor=DEFAULT_VOL_FLOOR)
        == DEFAULT_VOL_FLOOR
    )
    assert (
        compute_basket_realized_vol({}, {"A": 0.0, "B": -1.0}, sig_day, vol_floor=DEFAULT_VOL_FLOOR)
        == DEFAULT_VOL_FLOOR
    )

    # 2) 단일 종목 (양의 변동성 vs 0 변동성 상수 주가 vs 짧은 데이터)
    rets_a = [0.01 if i % 2 == 0 else -0.01 for i in range(64)]
    df_a = _make_ohlcv(_alternating_prices(BASE_STOCK_PRICE, rets_a), start="2024-01-02")
    expected_single = max(
        DEFAULT_VOL_FLOOR,
        float(df_a["close"].pct_change(fill_method=None).tail(60).dropna().std(ddof=1))
        * math.sqrt(ANNUALIZATION_FACTOR),
    )
    vol_single = compute_basket_realized_vol(
        {"A": df_a}, {"A": 1.0}, sig_day, vol_lookback=60, vol_floor=DEFAULT_VOL_FLOOR
    )
    assert math.isfinite(vol_single)
    assert abs(vol_single - expected_single) < ANALYTICAL_TOL

    df_flat = _make_ohlcv(np.full(65, BASE_STOCK_PRICE), start="2024-01-02")
    vol_flat_single = compute_basket_realized_vol(
        {"FLAT": df_flat}, {"FLAT": 1.0}, sig_day, vol_lookback=60, vol_floor=DEFAULT_VOL_FLOOR
    )
    assert vol_flat_single == DEFAULT_VOL_FLOOR

    df_short_1 = _make_ohlcv(np.full(2, BASE_STOCK_PRICE), start="2024-05-01")
    vol_short_single = compute_basket_realized_vol(
        {"SHORT": df_short_1},
        {"SHORT": 1.0},
        df_short_1.index[-1].date(),
        vol_lookback=60,
        vol_floor=DEFAULT_VOL_FLOOR,
    )
    assert vol_short_single == DEFAULT_VOL_FLOOR

    # 3) 복수 종목 공통 <20행 -> 결정론적 대각 분산 폴백
    short_start = idx_60[-12]  # 수익률 11행 (< 20 공통행)
    rets_b = [0.02 if i % 2 == 0 else -0.02 for i in range(11)]
    df_b_short = _make_ohlcv(
        _alternating_prices(BASE_STOCK_PRICE, rets_b),
        start=short_start.strftime("%Y-%m-%d"),
    )
    var_a = float(df_a["close"].pct_change(fill_method=None).tail(60).dropna().std(ddof=1)) ** 2
    var_b = (
        float(df_b_short["close"].pct_change(fill_method=None).tail(60).dropna().std(ddof=1)) ** 2
    )
    expected_diag = max(
        DEFAULT_VOL_FLOOR,
        math.sqrt(ANNUALIZATION_FACTOR * (0.25 * var_a + 0.25 * var_b)),
    )
    vol_diag = compute_basket_realized_vol(
        {"A": df_a, "B": df_b_short},
        {"A": 0.5, "B": 0.5},
        sig_day,
        vol_lookback=60,
        vol_floor=DEFAULT_VOL_FLOOR,
    )
    assert math.isfinite(vol_diag)
    assert abs(vol_diag - expected_diag) < ANALYTICAL_TOL

    # 4) 복수 종목 모두 0변동성 상수 주가 -> vol_floor 반환 (NaN/LinAlgError 없음)
    df_flat_2 = _make_ohlcv(np.full(65, 20_000.0), start="2024-01-02")
    vol_flat_multi = compute_basket_realized_vol(
        {"F1": df_flat, "F2": df_flat_2},
        {"F1": 0.5, "F2": 0.5},
        sig_day,
        vol_lookback=60,
        vol_floor=DEFAULT_VOL_FLOOR,
    )
    assert vol_flat_multi == DEFAULT_VOL_FLOOR


def test_regime_scale_five_phases() -> None:
    """RegimePhase 5상태와 60일 모멘텀에 따른 노출 스케일(1.0/0.5/0.0)을 검증한다."""
    # 220일 강한 상승 -> 65일 소폭 하락(MA200 상회, ret_60<0) -> 급락(BEARISH) -> 횡보(RANGE)
    seg_up = BASE_STOCK_PRICE * np.exp(0.004 * np.arange(220))
    peak = seg_up[-1]
    seg_pullback = peak * np.linspace(0.999, 0.96, 65)
    seg_crash = peak * np.linspace(0.95, 0.55, 30)
    all_closes = np.concatenate([seg_up, seg_pullback, seg_crash])
    ma200_end = float(pd.Series(all_closes).tail(200).mean())
    closes = np.concatenate([all_closes, np.full(15, ma200_end)])

    mkt_df = _make_ohlcv(closes, start="2022-01-03", capitalized=True)
    days = [ts.date() for ts in mkt_df.index]

    work = mkt_df.rename(columns=str.lower)
    states = scan_regimes(
        work,
        days,
        machine=RegimeStateMachine(ma_window=200, buffer=0.02, confirm=2, min_stay=5),
    )
    scales = compute_h006_regime_scale(mkt_df, days)

    bullish_pos_days = [
        d
        for d in days[205:220]
        if states[d].phase in {RegimePhase.BULLISH_STRONG, RegimePhase.BULLISH_WEAK}
    ]
    assert bullish_pos_days
    assert all(scales[d] == EXPECTED_ONE for d in bullish_pos_days)

    bullish_neg60_days = [
        d
        for d in days[250:285]
        if states[d].phase in {RegimePhase.BULLISH_STRONG, RegimePhase.BULLISH_WEAK}
    ]
    assert bullish_neg60_days
    assert any(scales[d] == EXPECTED_HALF for d in bullish_neg60_days)

    transition_days = [d for d in days if states[d].phase == RegimePhase.TRANSITION]
    bearish_days = [d for d in days if states[d].phase == RegimePhase.BEARISH]
    range_days = [d for d in days if states[d].phase == RegimePhase.RANGE]
    assert transition_days
    assert bearish_days
    assert range_days
    assert all(scales[d] == EXPECTED_HALF for d in transition_days)
    assert all(scales[d] == EXPECTED_ZERO for d in bearish_days)
    assert all(scales[d] == EXPECTED_HALF for d in range_days)

    missing_day = date(2020, 1, 1)
    assert compute_h006_regime_scale(mkt_df, [missing_day])[missing_day] == EXPECTED_HALF


def test_bearish_20d_immediate_liquidation_and_etf_sweep() -> None:
    """중간 20일 점검일 BEARISH(0.0) 전환 시 즉시 전량 청산하고 130730으로 100% 대피한다."""
    bt_len = 30
    idx_bt = pd.bdate_range("2024-01-02", periods=bt_len)
    bt_days = [ts.date() for ts in idx_bt]
    stk_df = _make_ohlcv(np.full(bt_len, BASE_STOCK_PRICE), start="2024-01-02")
    etf_df = _make_ohlcv(np.full(bt_len, BASE_STOCK_PRICE), start="2024-01-02")
    panel = pd.DataFrame({"A": 1.0}, index=idx_bt)
    universe = {d: ["A"] for d in bt_days}

    regime_map = dict.fromkeys(bt_days, 1.0)
    regime_map[bt_days[20]] = 0.0

    cfg = StockVolTargetConfig(
        capital=TEST_CAPITAL_KRW,
        top_k=1,
        buffer_rank=2,
        alpha_rebalance_dates=frozenset({bt_days[0]}),
        vol_rebalance_days=20,
        vol_lookback=20,
    )
    out = run_h006_backtest(
        {"130730": etf_df},
        {"A": stk_df},
        universe,
        panel,
        bt_days,
        config=cfg,
        regime_scale_by_day=regime_map,
    )

    stk_exit = [t for t in out.trades if t.code == "A"]
    assert len(stk_exit) == 1
    assert stk_exit[0].exit_date == bt_days[21]

    etf_entry = [t for t in out.trades if t.code == "130730"]
    assert len(etf_entry) == 1
    assert etf_entry[0].entry_date == bt_days[21]
    etf_qty = _recover_qty_from_trade(
        etf_entry[0].entry_price, etf_entry[0].exit_price, etf_entry[0].profit_krw
    )
    assert etf_qty * etf_entry[0].entry_price > TEST_CAPITAL_KRW * 0.98


def test_open_limit_up_cascade_and_halted_defer() -> None:
    """시가 상한가 종목 차순위 승계 매수와 거래정지 종목 재개일 이연 매도를 검증한다."""
    bt_len = 20
    idx = pd.bdate_range("2024-03-04", periods=bt_len)
    bt_days = [ts.date() for ts in idx]

    closes_a = np.full(bt_len, BASE_STOCK_PRICE)
    opens_a = np.full(bt_len, BASE_STOCK_PRICE)
    closes_a[11:13] = 0.0
    opens_a[11:13] = 0.0

    closes_b = np.full(bt_len, BASE_STOCK_PRICE)
    opens_b = np.full(bt_len, BASE_STOCK_PRICE)
    opens_b[1] = BASE_STOCK_PRICE * 1.30
    closes_b[1] = BASE_STOCK_PRICE * 1.30

    df_a = _make_ohlcv(closes_a, start="2024-03-04", opens=opens_a)
    df_b = _make_ohlcv(closes_b, start="2024-03-04", opens=opens_b)
    df_c = _make_ohlcv(np.full(bt_len, BASE_STOCK_PRICE), start="2024-03-04")
    df_d = _make_ohlcv(np.full(bt_len, BASE_STOCK_PRICE), start="2024-03-04")
    df_etf = _make_ohlcv(np.full(bt_len, BASE_STOCK_PRICE), start="2024-03-04")

    panel = pd.DataFrame(
        {
            "A": np.full(bt_len, 10.0),
            "B": np.full(bt_len, 9.0),
            "C": np.full(bt_len, 8.0),
            "D": np.full(bt_len, 7.0),
        },
        index=idx,
    )
    panel.loc[idx[10:], "A"] = 1.0
    panel.loc[idx[10:], "D"] = 20.0
    universe = {d: ["A", "B", "C", "D"] for d in bt_days}

    cfg = StockVolTargetConfig(
        capital=TEST_CAPITAL_KRW,
        top_k=2,
        buffer_rank=2,
        alpha_rebalance_dates=frozenset({bt_days[0], bt_days[10]}),
        vol_rebalance_days=50,
        vol_lookback=10,
        enable_vol_target=False,
    )
    out = run_h006_backtest(
        {"130730": df_etf},
        {"A": df_a, "B": df_b, "C": df_c, "D": df_d},
        universe,
        panel,
        bt_days,
        config=cfg,
    )

    assert out.diagnostics["skipped_limit_up"] >= 1
    assert out.diagnostics["skipped_halted"] >= EXPECTED_TWO
    assert not any(t.code == "B" for t in out.trades)
    c_trades = [t for t in out.trades if t.code == "C"]
    assert len(c_trades) == 1
    assert c_trades[0].entry_date == bt_days[1]

    a_trades = [t for t in out.trades if t.code == "A"]
    assert len(a_trades) == 1
    assert a_trades[0].exit_date == bt_days[13]
    assert all(val > MIN_HALT_NAV for val in out.equity_curve["equity"])


def test_double_sell_tax_and_etf_zero_tax() -> None:
    """sell_tax_multiplier=2.0 시 주식 거래세는 2배, 130730 매도세는 0.0을 검증한다."""
    tax_len = 15
    idx_tax = pd.bdate_range("2024-06-03", periods=tax_len)
    tax_days = [ts.date() for ts in idx_tax]
    df_stk_tax = _make_ohlcv(np.full(tax_len, BASE_TAX_PRICE), start="2024-06-03")
    df_etf_tax = _make_ohlcv(np.full(tax_len, BASE_TAX_PRICE), start="2024-06-03")

    tax_panel = pd.DataFrame({"STK": np.full(tax_len, 5.0)}, index=idx_tax)
    tax_regime = dict.fromkeys(tax_days, 1.0)
    tax_regime[tax_days[5]] = 0.0
    tax_cfg = StockVolTargetConfig(
        capital=TEST_CAPITAL_KRW,
        top_k=1,
        buffer_rank=1,
        alpha_rebalance_dates=frozenset({tax_days[0], tax_days[5]}),
        vol_rebalance_days=50,
        vol_lookback=5,
        enable_vol_target=False,
        sell_tax_multiplier=DOUBLE_TAX_MULT,
    )
    tax_out = run_h006_backtest(
        {"130730": df_etf_tax},
        {"STK": df_stk_tax},
        {d: ["STK"] for d in tax_days},
        tax_panel,
        tax_days,
        config=tax_cfg,
        regime_scale_by_day=tax_regime,
    )

    stk_sell = [t for t in tax_out.trades if t.code == "STK"]
    etf_sell = [t for t in tax_out.trades if t.code == "130730"]
    assert len(stk_sell) == 1
    assert len(etf_sell) == 1
    expected_stk_exit = CostModel(tax_rate_sell=TAX_2024_STOCK_RATE * DOUBLE_TAX_MULT).sell_cost(
        int(BASE_TAX_PRICE)
    )
    expected_etf_exit = CostModel(tax_rate_sell=0.0).sell_cost(int(BASE_TAX_PRICE))
    assert stk_sell[0].exit_price == expected_stk_exit
    assert etf_sell[0].exit_price == expected_etf_exit


def test_alpha_tiebreak_empty_days_and_regime_validation() -> None:
    """동점 시 코드 오름차순 선정, 빈 거래일, 잘못된 레짐 스케일 검증."""
    cfg = StockVolTargetConfig(
        capital=TEST_CAPITAL_KRW,
        top_k=1,
        buffer_rank=1,
        alpha_rebalance_dates=frozenset({date(2024, 1, 2)}),
        vol_rebalance_days=20,
        vol_lookback=5,
        enable_vol_target=False,
    )
    empty = run_h006_backtest({}, {}, {}, pd.DataFrame(), [], config=cfg)
    assert empty.summary.total_trades == 0
    assert empty.equity_curve.empty

    idx = pd.bdate_range("2024-01-02", periods=4)
    days = [ts.date() for ts in idx]
    prices = {
        "000002": _make_ohlcv(np.full(4, BASE_STOCK_PRICE), start="2024-01-02"),
        "000001": _make_ohlcv(np.full(4, BASE_STOCK_PRICE), start="2024-01-02"),
    }
    panel = pd.DataFrame({"000002": 1.0, "000001": 1.0}, index=idx)
    out = run_h006_backtest(
        {},
        prices,
        {d: ["000002", "000001"] for d in days},
        panel,
        days,
        config=cfg,
    )
    assert [t.code for t in out.trades] == ["000001"]

    with pytest.raises(ValueError, match="regime"):
        run_h006_backtest(
            {},
            prices,
            {d: ["000001"] for d in days},
            panel,
            days,
            config=cfg,
            regime_scale_by_day={days[0]: 1.5},
        )


def test_intermediate_20d_vol_drop_tops_up_stocks_and_sells_etf() -> None:
    """변동성 하락으로 목표 노출이 10%p 이상 상승하면 130730을 부분 매도해 보유주를 추매한다."""
    warmup = 65
    bt_len = 30
    # 워밍업 ±1.26% -> 연환산 ~20% -> 초기 e_target ~0.50 (주식 50% + 130730 50%)
    high_rets = [0.0126 if i % 2 == 0 else -0.0126 for i in range(warmup)]
    # 이후 20일 ±0.1% 저변동 (lookback=20 사용) -> s_vol=1.0 -> e_target=1.0
    low_rets = [0.001 if i % 2 == 0 else -0.001 for i in range(bt_len - 1)]

    df_a = _make_ohlcv(_alternating_prices(BASE_STOCK_PRICE, high_rets + low_rets))
    df_etf = _make_ohlcv(np.full(warmup + bt_len, BASE_STOCK_PRICE, dtype=float))
    bt_idx = df_a.index[warmup:]
    bt_days = [ts.date() for ts in bt_idx]
    panel = pd.DataFrame({"A": 1.0}, index=bt_idx)

    cfg = StockVolTargetConfig(
        capital=TEST_CAPITAL_KRW,
        top_k=1,
        buffer_rank=1,
        alpha_rebalance_dates=frozenset({bt_days[0]}),
        vol_rebalance_days=20,
        vol_lookback=20,
        target_vol=DEFAULT_TARGET_VOL,
        vol_floor=DEFAULT_VOL_FLOOR,
        exposure_deadband=0.10,
    )
    out = run_h006_backtest(
        {"130730": df_etf},
        {"A": df_a},
        {d: ["A"] for d in bt_days},
        panel,
        bt_days,
        config=cfg,
    )

    etf_partial_sells = [t for t in out.trades if t.code == "130730" and t.exit_date == bt_days[21]]
    assert len(etf_partial_sells) == 1
    assert out.diagnostics["rebalance_count"] == EXPECTED_TWO
    assert out.diagnostics["vol_resize_count"] == 1


def test_price_exceeds_slot_and_empty_regime_edge_cases() -> None:
    """고가 종목 슬롯 초과 스킵 및 빈 시장 데이터 레짐 스케일 안전 폴백을 검증한다."""
    assert compute_h006_regime_scale(pd.DataFrame(), []) == {}
    assert compute_h006_regime_scale(pd.DataFrame(), [date(2024, 1, 2)]) == {
        date(2024, 1, 2): EXPECTED_HALF
    }

    idx = pd.bdate_range("2024-01-02", periods=5)
    days = [ts.date() for ts in idx]
    expensive = _make_ohlcv(np.full(5, 200_000_000.0))
    df_etf = _make_ohlcv(np.full(5, BASE_STOCK_PRICE))
    panel = pd.DataFrame({"EXP": 1.0}, index=idx)

    cfg = StockVolTargetConfig(
        capital=TEST_CAPITAL_KRW,
        top_k=1,
        buffer_rank=1,
        alpha_rebalance_dates=frozenset({days[0]}),
        vol_rebalance_days=20,
        vol_lookback=3,
        enable_vol_target=False,
    )
    out = run_h006_backtest(
        {"130730": df_etf},
        {"EXP": expensive},
        {d: ["EXP"] for d in days},
        panel,
        days,
        config=cfg,
    )
    assert out.diagnostics["price_exceeds_slot_skips"] == 1
    assert any(t.code == "130730" for t in out.trades)
    assert not any(t.code == "EXP" for t in out.trades)
