"""H-003 크로스-에셋 초과수익 TSMOM · 공분산 변동성 타게팅 · ETF 시뮬레이터 단위 테스트."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.backtest.engine import CostModel
from src.portfolio.cross_asset_voltarget import (
    CrossAssetConfig,
    EtfBacktestConfig,
    compute_cross_asset_weights,
    compute_excess_tsmom_strengths,
    run_etf_portfolio_backtest,
)

WARMUP_BARS = 260
TEST_START_DATE = date(2020, 1, 2)
BASE_PRICE_KRW = 10_000.0
DEFAULT_VOLUME = 1_000_000.0
HIGH_BAND = 1.005
LOW_BAND = 0.995
BAR_TURN_MIX = 40
BAR_TURN_SHORT = 15
MKT_LOOKBACK_DAYS = 100

EXPECTED_STRENGTH_ONE = 1.0
EXPECTED_STRENGTH_HALF = 0.5
EXPECTED_STRENGTH_QUARTER = 0.25
EXPECTED_STRENGTH_ZERO = 0.0
SINGLE_WEAK_CAP = 0.40 * EXPECTED_STRENGTH_QUARTER
WEIGHT_SUM_TOL = 1e-9
TARGET_VOL_EIGHT_PCT = 0.08
HIGH_VOL_SIGMA_THRESHOLD = 0.5

SELL_COST_NO_TAX_RATE = 0.00015 + 0.002
EXPECTED_EXIT_NO_TAX = int(BASE_PRICE_KRW * (1.0 - SELL_COST_NO_TAX_RATE))
NO_TRADE_SMALL_BAND_TARGET = 0.52
FULL_WEIGHT = 1.0
REBALANCE_TEN_DAYS = 10
SMALL_BAND_LEN = 35
EXPECTED_FOUR_REBALANCES = 4
EXPECTED_TWO_TRADES = 2
HALTED_PRICE_OPEN = 0.0
ALT_OPEN_PRICE = 11_000.0
SWEEP_BUY_WEIGHT = 0.03
VOL_FLOOR_TEST = 0.03
VOL_LOOKBACK_DAYS = 60
ANNUALIZATION_FACTOR = 252.0
UNCAPPED_WEIGHT_CAP = 1.0
ANALYTICAL_TOL = 1e-7


def _make_price_series_frame(
    idx: pd.DatetimeIndex,
    closes: np.ndarray,
    *,
    opens: np.ndarray | None = None,
) -> pd.DataFrame:
    """단일 ETF OHLCV DataFrame을 생성한다."""
    open_arr = closes if opens is None else opens
    return pd.DataFrame(
        {
            "open": open_arr,
            "high": np.maximum(open_arr, closes) * HIGH_BAND,
            "low": np.minimum(open_arr, closes) * LOW_BAND,
            "close": closes,
            "volume": np.full(len(idx), DEFAULT_VOLUME, dtype=float),
        },
        index=idx,
    )


def _build_etf_universe_frames(
    total_bars: int = 300,
) -> tuple[pd.DatetimeIndex, dict[str, pd.DataFrame]]:
    """5개 추세 ETF + 130730 단기자금 ETF 합성 가격 딕셔너리를 구성한다."""
    idx = pd.bdate_range(TEST_START_DATE, periods=total_bars)
    t_arr = np.arange(total_bars, dtype=float)

    # 130730: 연 ~2% 완만한 상승
    cash_closes = BASE_PRICE_KRW * np.exp(0.00008 * t_arr)
    # 069500: 전 구간 강세 (4개 지평 모두 130730 상회 -> 1.0)
    up_closes = BASE_PRICE_KRW * np.exp(0.0012 * t_arr)
    # 143850: 초기 하락 후 최근 63일 내 반등 (21d, 63d 양수 / 126d, 252d 음수 -> 0.5)
    mix_turn = total_bars - BAR_TURN_MIX
    mix_log = np.where(
        t_arr < mix_turn,
        -0.0015 * t_arr,
        -0.0015 * mix_turn + 0.0030 * (t_arr - mix_turn),
    )
    mix_closes = BASE_PRICE_KRW * np.exp(mix_log)
    # 152380: 전 구간 하락 -> 0.0
    down_closes = BASE_PRICE_KRW * np.exp(-0.0010 * t_arr)
    # 132030: 최근 15일만 반등 (21d만 양수 / 63d, 126d, 252d 음수 -> 0.25)
    short_turn = total_bars - BAR_TURN_SHORT
    short_log = np.where(
        t_arr < short_turn,
        -0.0012 * t_arr,
        -0.0012 * short_turn + 0.0025 * (t_arr - short_turn),
    )
    short_closes = BASE_PRICE_KRW * np.exp(short_log)
    # 138230: 130730보다 느리게 상승 (절대수익은 양수지만 초과수익은 음수 -> 0.0 검증)
    lag_closes = BASE_PRICE_KRW * np.exp(0.00003 * t_arr)

    prices = {
        "069500": _make_price_series_frame(idx, up_closes),
        "143850": _make_price_series_frame(idx, mix_closes),
        "152380": _make_price_series_frame(idx, down_closes),
        "132030": _make_price_series_frame(idx, short_closes),
        "138230": _make_price_series_frame(idx, lag_closes),
        "130730": _make_price_series_frame(idx, cash_closes),
    }
    return idx, prices


def test_excess_tsmom_strengths_discrete_levels_and_strict_causality() -> None:
    """단기자금 초과수익 4지평 추세 강도의 이산값과 인과성을 검증한다."""
    cfg = CrossAssetConfig()
    idx, prices = _build_etf_universe_frames(total_bars=300)
    signal_day = idx[-2].date()

    strengths = compute_excess_tsmom_strengths(prices, signal_day, cfg)
    assert strengths["069500"] == pytest.approx(EXPECTED_STRENGTH_ONE)
    assert strengths["143850"] == pytest.approx(EXPECTED_STRENGTH_HALF)
    assert strengths["152380"] == pytest.approx(EXPECTED_STRENGTH_ZERO)
    assert strengths["132030"] == pytest.approx(EXPECTED_STRENGTH_QUARTER)
    # 138230은 절대수익 양수여도 130730 초과수익 음수이므로 0.0이어야 한다.
    assert strengths["138230"] == pytest.approx(EXPECTED_STRENGTH_ZERO)

    # D+1 봉 변조 시 D일 추세 강도가 비트 단위로 동일해야 한다.
    mutated = {code: df.copy() for code, df in prices.items()}
    mutated["069500"].iloc[-1, mutated["069500"].columns.get_loc("close")] = 1.0
    mutated["152380"].iloc[-1, mutated["152380"].columns.get_loc("close")] = 999_999.0
    assert compute_excess_tsmom_strengths(mutated, signal_day, cfg) == strengths

    # 거래정지(open <= 0) 또는 예열 바 부족(< 253일)은 0.0으로 안전 처리한다.
    halted = {code: df.copy() for code, df in prices.items()}
    halted["069500"].loc[pd.Timestamp(signal_day), "open"] = HALTED_PRICE_OPEN
    halted_strengths = compute_excess_tsmom_strengths(halted, signal_day, cfg)
    assert halted_strengths["069500"] == pytest.approx(EXPECTED_STRENGTH_ZERO)

    too_early_day = idx[MKT_LOOKBACK_DAYS].date()
    early_strengths = compute_excess_tsmom_strengths(prices, too_early_day, cfg)
    assert all(val == 0.0 for val in early_strengths.values())


def test_cross_asset_weights_enforces_vol_target_single_cap_and_cash_sweep() -> None:
    """변동성 타게팅 8%, 단일자산 상한(0.40*S), 전 종목 하락 시 130730 100% 스윕을 검증한다."""
    cfg = CrossAssetConfig(target_vol=TARGET_VOL_EIGHT_PCT)
    idx = pd.bdate_range(TEST_START_DATE, periods=300)
    t_arr = np.arange(300, dtype=float)
    rng = np.random.default_rng(7)

    # 고변동성(>50% 연변동) 추세 자산별 상이한 수익률 노이즈로 공분산이 비특이 행렬이 되게 만든다.
    prices_high_vol: dict[str, pd.DataFrame] = {}
    for i, code in enumerate(cfg.trend_etfs):
        asset_rets = 0.0015 + rng.normal(0.0, 0.035 + 0.002 * i, size=300)
        closes = BASE_PRICE_KRW * np.cumprod(1.0 + asset_rets)
        prices_high_vol[code] = _make_price_series_frame(idx, closes)
    prices_high_vol[cfg.cash_etf] = _make_price_series_frame(
        idx, BASE_PRICE_KRW * np.exp(0.00005 * t_arr)
    )

    sig_day = idx[-2].date()
    weights_all_up = compute_cross_asset_weights(
        prices_high_vol,
        sig_day,
        config=cfg,
        strengths_override=dict.fromkeys(cfg.trend_etfs, EXPECTED_STRENGTH_ONE),
    )
    assert sum(weights_all_up.values()) == pytest.approx(FULL_WEIGHT, abs=WEIGHT_SUM_TOL)
    risk_sum = sum(weights_all_up[c] for c in cfg.trend_etfs)
    # 고변동 자산이므로 ex-ante 8% 스케일링으로 현금 스윕 비중이 커야 한다.
    assert risk_sum < HIGH_VOL_SIGMA_THRESHOLD
    assert weights_all_up[cfg.cash_etf] == pytest.approx(FULL_WEIGHT - risk_sum, abs=WEIGHT_SUM_TOL)

    # 단일 약한 추세(S_0=0.25)에서는 저변동 자산도 0.40*0.25=0.10 상한에 걸린다.
    low_vol_prices = {
        code: _make_price_series_frame(
            idx, BASE_PRICE_KRW * np.exp(0.0003 * t_arr + 0.0005 * np.sin(t_arr + i))
        )
        for i, code in enumerate(cfg.trend_etfs)
    }
    low_vol_prices[cfg.cash_etf] = _make_price_series_frame(
        idx, BASE_PRICE_KRW * np.exp(0.00005 * t_arr)
    )
    weak_override = {cfg.trend_etfs[0]: EXPECTED_STRENGTH_QUARTER}
    weights_single_weak = compute_cross_asset_weights(
        low_vol_prices, sig_day, config=cfg, strengths_override=weak_override
    )
    assert weights_single_weak[cfg.trend_etfs[0]] <= SINGLE_WEAK_CAP + WEIGHT_SUM_TOL
    assert weights_single_weak[cfg.cash_etf] >= (FULL_WEIGHT - SINGLE_WEAK_CAP) - WEIGHT_SUM_TOL

    # 전 추세 강도 0.0이면 130730 100.0%
    zero_weights = compute_cross_asset_weights(
        low_vol_prices,
        sig_day,
        config=cfg,
        strengths_override=dict.fromkeys(cfg.trend_etfs, EXPECTED_STRENGTH_ZERO),
    )
    assert zero_weights[cfg.cash_etf] == pytest.approx(FULL_WEIGHT, abs=WEIGHT_SUM_TOL)
    assert all(zero_weights[c] == 0.0 for c in cfg.trend_etfs)


def test_etf_portfolio_backtest_applies_zero_sell_tax_sweeps_and_band() -> None:
    """ETF 매도세 0%, 무매매 밴드 억제, 현금 스윕, D+1 시가 체결을 검증한다."""
    idx = pd.bdate_range(TEST_START_DATE, periods=SMALL_BAND_LEN)
    days = [ts.date() for ts in idx]
    prices = {
        "069500": _make_price_series_frame(idx, np.full(SMALL_BAND_LEN, BASE_PRICE_KRW)),
        "130730": _make_price_series_frame(idx, np.full(SMALL_BAND_LEN, BASE_PRICE_KRW)),
    }

    # day[0]: 50/50 -> day[10]: 52/48 (<5%p 억제)
    # -> day[20]: 90/10 (130730 매도 스윕) -> day[30]: 0/100 (전량 청산)
    schedule: dict[date, dict[str, float]] = {
        days[0]: {"069500": 0.50, "130730": 0.50},
        days[REBALANCE_TEN_DAYS]: {"069500": NO_TRADE_SMALL_BAND_TARGET, "130730": 0.48},
        days[2 * REBALANCE_TEN_DAYS]: {"069500": 0.90, "130730": 0.10},
        days[3 * REBALANCE_TEN_DAYS]: {"069500": 0.00, "130730": 1.00},
    }
    default_w = {"069500": 0.50, "130730": 0.50}

    def _wfn(d: date) -> dict[str, float]:
        return schedule.get(d, default_w)

    # tax_rate_sell=0.003 CostModel을 주어도 ETF 매도는 비과세(0.0)여야 한다.
    cfg = EtfBacktestConfig(
        capital=10_000_000,
        rebalance_days=REBALANCE_TEN_DAYS,
        no_trade_band=0.05,
        cost=CostModel(commission_rate=0.00015, tax_rate_sell=0.003, slippage_rate=0.002),
        cash_etf="130730",
    )
    out = run_etf_portfolio_backtest(prices, days, weight_fn=_wfn, config=cfg)
    assert out.diagnostics["rebalance_count"] == EXPECTED_FOUR_REBALANCES

    # day[10]에서는 ±5%p 밴드 내이므로 day[11]에 추가 매매가 없어야 한다.
    day11_trades = [t for t in out.trades if t.exit_date == days[REBALANCE_TEN_DAYS + 1]]
    assert day11_trades == []

    # day[20] 130730 매도 스윕으로 현금 확보, 모든 매도는 비과세(exit_price=9978)다.
    assert len(out.trades) >= EXPECTED_TWO_TRADES
    assert all(t.exit_price == EXPECTED_EXIT_NO_TAX for t in out.trades)
    # day[30] 069500 목표 0%는 밴드 예외 전량 청산이므로 day[31]에 069500 매도가 기록돼야 한다.
    assert any(
        t.code == "069500" and t.exit_date == days[3 * REBALANCE_TEN_DAYS + 1]
        for t in out.trades
    )

    # D+1 시가 변경 시 체결가가 즉시 변해 D+1 시가 체결임을 증명한다.
    alt_prices = {code: df.copy() for code, df in prices.items()}
    alt_prices["069500"].loc[pd.Timestamp(days[1]), "open"] = ALT_OPEN_PRICE
    alt_out = run_etf_portfolio_backtest(alt_prices, days, weight_fn=_wfn, config=cfg)
    assert alt_out.summary.total_profit_krw != out.summary.total_profit_krw


def test_cash_sweep_bypasses_no_trade_band_to_fund_new_buy() -> None:
    """130730 목표 감축폭(<5%p)이 밴드 이내여도 신규 매수용 현금 스윕 매도가 실행된다."""
    idx = pd.bdate_range(TEST_START_DATE, periods=SMALL_BAND_LEN)
    days = [ts.date() for ts in idx]
    prices = {
        code: _make_price_series_frame(idx, np.full(SMALL_BAND_LEN, BASE_PRICE_KRW))
        for code in ("069500", "143850", "130730")
    }
    # day[0]: 069500=50%, 130730=50%
    # day[10]: 143850=3% 신규 편입, 130730=47% (차이 3%p < 5%p 밴드 -> 현금 스윕 매도로만 충당)
    # day[20]: 143850=0% 청산해 day[11] 진입 및 청산 거래가 기록되는지 확인한다.
    schedule: dict[date, dict[str, float]] = {
        days[0]: {"069500": 0.50, "143850": 0.00, "130730": 0.50},
        days[REBALANCE_TEN_DAYS]: {
            "069500": 0.50,
            "143850": SWEEP_BUY_WEIGHT,
            "130730": 1.0 - 0.50 - SWEEP_BUY_WEIGHT,
        },
        days[2 * REBALANCE_TEN_DAYS]: {"069500": 0.50, "143850": 0.00, "130730": 0.50},
    }
    cfg = EtfBacktestConfig(
        capital=10_000_000,
        rebalance_days=REBALANCE_TEN_DAYS,
        no_trade_band=0.05,
        cost=CostModel(commission_rate=0.00015, tax_rate_sell=0.0, slippage_rate=0.002),
        cash_etf="130730",
    )
    out = run_etf_portfolio_backtest(
        prices,
        days,
        weight_fn=lambda d: schedule.get(d, schedule[days[0]]),
        config=cfg,
    )
    assert any(
        t.code == "130730" and t.exit_date == days[REBALANCE_TEN_DAYS + 1] for t in out.trades
    )
    assert any(
        t.code == "143850" and t.entry_date == days[REBALANCE_TEN_DAYS + 1] for t in out.trades
    )


def test_weights_vol_floor_halted_fallback_and_analytical_formula() -> None:
    """변동성 하한(0.03), 개별 자산 정지·이력 부족 폴백, Spec §4 수식 정밀 일치를 검증한다."""
    idx = pd.bdate_range(TEST_START_DATE, periods=WARMUP_BARS)
    sig_day = idx[-1].date()
    t_arr = np.arange(WARMUP_BARS, dtype=float)
    rng = np.random.default_rng(19)

    cfg = CrossAssetConfig(
        vol_floor=VOL_FLOOR_TEST,
        target_vol=TARGET_VOL_EIGHT_PCT,
        max_single_weight=UNCAPPED_WEIGHT_CAP,
    )
    prices: dict[str, pd.DataFrame] = {
        cfg.cash_etf: _make_price_series_frame(idx, BASE_PRICE_KRW * np.exp(0.00004 * t_arr))
    }
    # 069500은 완전 상수 가격(일간 표준편차 0 -> vol_floor=0.03 적용), 나머지는 양수 변동성 부여
    prices[cfg.trend_etfs[0]] = _make_price_series_frame(
        idx, np.full(WARMUP_BARS, BASE_PRICE_KRW)
    )
    for code in cfg.trend_etfs[1:]:
        rets = 0.0005 + rng.normal(0.0, 0.015, size=WARMUP_BARS)
        prices[code] = _make_price_series_frame(idx, BASE_PRICE_KRW * np.cumprod(1.0 + rets))

    strengths_all = dict.fromkeys(cfg.trend_etfs, EXPECTED_STRENGTH_ONE)
    weights = compute_cross_asset_weights(
        prices, sig_day, config=cfg, strengths_override=strengths_all
    )
    assert sum(weights.values()) == pytest.approx(FULL_WEIGHT, abs=WEIGHT_SUM_TOL)

    # 해석적 Spec §4 계산치와 비교한다.
    rets_dict = {
        c: prices[c]["close"].pct_change().dropna().tail(VOL_LOOKBACK_DAYS)
        for c in cfg.trend_etfs
    }
    sigmas = {
        c: max(float(rets_dict[c].std()) * float(np.sqrt(ANNUALIZATION_FACTOR)), VOL_FLOOR_TEST)
        for c in cfg.trend_etfs
    }
    assert sigmas[cfg.trend_etfs[0]] == pytest.approx(VOL_FLOOR_TEST)
    denom = sum(1.0 / sigmas[c] for c in cfg.trend_etfs)
    w_base = {c: (strengths_all[c] / sigmas[c]) / denom for c in cfg.trend_etfs}
    cov_ann = pd.DataFrame(rets_dict).cov().to_numpy(dtype=float) * ANNUALIZATION_FACTOR
    for pos, code in enumerate(cfg.trend_etfs):
        cov_ann[pos, pos] = max(cov_ann[pos, pos], sigmas[code] ** 2)
    w_vec = np.array([w_base[c] for c in cfg.trend_etfs], dtype=float)
    sigma_p = float(np.sqrt(w_vec @ cov_ann @ w_vec))
    scale = min(FULL_WEIGHT / float(w_vec.sum()), cfg.target_vol / sigma_p)
    for code in cfg.trend_etfs:
        assert weights[code] == pytest.approx(scale * w_base[code], abs=ANALYTICAL_TOL)
    risk_vec = np.array([weights[c] for c in cfg.trend_etfs], dtype=float)
    ex_ante_vol = float(np.sqrt(risk_vec @ cov_ann @ risk_vec))
    assert ex_ante_vol <= cfg.target_vol + ANALYTICAL_TOL

    # 단일 자산 정지(open <= 0) 또는 이력 부족 시 해당 자산만 0.0, NaN 전파 없이 합계 1.0 유지
    halted_prices = {code: df.copy() for code, df in prices.items()}
    halted_prices[cfg.trend_etfs[1]].loc[pd.Timestamp(sig_day), "open"] = HALTED_PRICE_OPEN
    short_code = cfg.trend_etfs[2]
    halted_prices[short_code] = halted_prices[short_code].tail(10)
    fallback_w = compute_cross_asset_weights(
        halted_prices, sig_day, config=cfg, strengths_override=strengths_all
    )
    assert fallback_w[cfg.trend_etfs[1]] == 0.0
    assert fallback_w[short_code] == 0.0
    assert all(np.isfinite(val) for val in fallback_w.values())
    assert sum(fallback_w.values()) == pytest.approx(FULL_WEIGHT, abs=WEIGHT_SUM_TOL)
