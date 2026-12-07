"""H-010 장기 추세 + Ledoit-Wolf 수축 공분산 ERC + 변동성 타게팅 단위 테스트."""

from __future__ import annotations

import math
from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.portfolio.h010_erc_shrinkage import (
    DEFAULT_ASSET_ETFS,
    DEFAULT_BENCHMARK_ETF,
    DEFAULT_CAPITAL,
    DEFAULT_CASH_ETF,
    DEFAULT_COMMISSION_RATE,
    DEFAULT_COV_LOOKBACK,
    DEFAULT_MA_DAYS,
    DEFAULT_MAX_SINGLE_WEIGHT,
    DEFAULT_NO_TRADE_BAND,
    DEFAULT_REBALANCE_DAYS,
    DEFAULT_SLIPPAGE_RATE,
    DEFAULT_TARGET_VOL,
    DEFAULT_TREND_LOOKBACK,
    DEFAULT_VOL_FLOOR,
    H010PortfolioConfig,
    build_h010_backtest_config,
    compute_h010_weights,
    compute_long_term_trend_flags,
    ledoit_wolf_shrinkage_cov,
    run_h010_backtest,
    solve_capped_erc_weights,
)

FULL_WEIGHT = 1.0
WEIGHT_TOL = 1e-9
RC_TOL = 1e-6
ZERO_TOL = 1e-12
TRADING_DAYS = 252.0

PREREG_CAPITAL = 50_000_000
PREREG_TREND_LOOKBACK = 252
PREREG_MA_DAYS = 200
PREREG_COV_LOOKBACK = 120
PREREG_VOL_FLOOR = 0.03
PREREG_MAX_SINGLE_WEIGHT = 0.45
PREREG_TARGET_VOL = 0.08
PREREG_REBALANCE_DAYS = 20
PREREG_NO_TRADE_BAND = 0.08
PREREG_COMMISSION = 0.00015
PREREG_SLIPPAGE = 0.002

TEST_START = date(2020, 1, 2)
BASE_PRICE = 10_000.0
DEFAULT_VOLUME = 1_000_000.0
HIGH_BAND = 1.005
LOW_BAND = 0.995
TOTAL_BARS = 320
SHORT_BARS = 100
RADEMACHER_STEP = 0.01
POSITIVE_DELTA_MIN = 0.0
EIG_POS_MIN = 0.0
SEED_COLLINEAR = 42
SEED_VOL_TARGET = 123
OBS_SHRINK = 120
LOW_VOL_DAILY = 0.001
HIGH_VOL_DAILY = 0.03
CAP_TWO_ASSETS_SUM = 0.90
EXPECTED_CAPPED_THREE_W1 = 0.33
EXPECTED_CAPPED_THREE_W2 = 0.22
CAPPED_TOL = 1e-5
RECENT_PULLBACK_BARS = 30
BACKTEST_EVAL_DAYS = 80
SMALL_TWO_ASSET_RATIO_HI = 0.80
SMALL_TWO_ASSET_RATIO_LO = 0.20
MIN_EXPECTED_CASH_SWEEP = 0.1


def _make_ohlcv_frame(idx: pd.DatetimeIndex, closes: np.ndarray) -> pd.DataFrame:
    """단일 ETF 합성 OHLCV DataFrame을 생성한다."""
    rounded = np.maximum(1.0, np.round(closes))
    return pd.DataFrame(
        {
            "open": rounded,
            "high": np.round(rounded * HIGH_BAND),
            "low": np.round(rounded * LOW_BAND),
            "close": rounded,
            "volume": np.full(len(idx), DEFAULT_VOLUME, dtype=float),
        },
        index=idx,
    )


def _build_trend_universe(
    total_bars: int = TOTAL_BARS,
) -> tuple[pd.DatetimeIndex, dict[str, pd.DataFrame]]:
    """5개 추세 ETF와 130730 현금 ETF의 합성 가격 딕셔너리를 생성한다."""
    idx = pd.bdate_range(TEST_START, periods=total_bars)
    t_arr = np.arange(total_bars, dtype=float)

    # 130730: 연 ~2% 완만한 상승
    cash_closes = BASE_PRICE * np.exp(0.00008 * t_arr)
    # 069500: 전 구간 강세 -> 252d > 130730 AND close >= MA200 (True)
    strong_up = BASE_PRICE * np.exp(0.0012 * t_arr)
    # 143850: 완만한 상승이지만 130730보다 느림 -> close >= MA200 이나 초과수익 False
    slow_lag = BASE_PRICE * np.exp(0.00003 * t_arr)
    # 152380: 초반 급등 후 최근 30일 급락 -> 252d > 130730 이나 close < MA200 (False)
    turn_idx = total_bars - RECENT_PULLBACK_BARS
    pullback_log = np.where(
        t_arr < turn_idx,
        0.0020 * t_arr,
        0.0020 * turn_idx - 0.0150 * (t_arr - turn_idx),
    )
    pullback_closes = BASE_PRICE * np.exp(pullback_log)
    # 132030: 최근 30일만 급반등 -> close >= MA200 이나 252d < 130730 (False)
    rebound_log = np.where(
        t_arr < turn_idx,
        -0.0020 * t_arr,
        -0.0020 * turn_idx + 0.0140 * (t_arr - turn_idx),
    )
    rebound_closes = BASE_PRICE * np.exp(rebound_log)
    # 138230: 전 구간 하락 -> 둘 다 False
    down_closes = BASE_PRICE * np.exp(-0.0010 * t_arr)

    prices = {
        "069500": _make_ohlcv_frame(idx, strong_up),
        "143850": _make_ohlcv_frame(idx, slow_lag),
        "152380": _make_ohlcv_frame(idx, pullback_closes),
        "132030": _make_ohlcv_frame(idx, rebound_closes),
        "138230": _make_ohlcv_frame(idx, down_closes),
        "130730": _make_ohlcv_frame(idx, cash_closes),
    }
    return idx, prices


def test_h010_config_defaults_and_validation() -> None:
    """사전 등록 명세(Prereg §9) 기본값과 입력 검증을 확인한다."""
    cfg = H010PortfolioConfig()
    assert cfg.asset_etfs == DEFAULT_ASSET_ETFS
    assert cfg.cash_etf == DEFAULT_CASH_ETF
    assert cfg.benchmark_etf == DEFAULT_BENCHMARK_ETF
    assert cfg.trend_lookback == PREREG_TREND_LOOKBACK == DEFAULT_TREND_LOOKBACK
    assert cfg.ma_days == PREREG_MA_DAYS == DEFAULT_MA_DAYS
    assert cfg.cov_lookback == PREREG_COV_LOOKBACK == DEFAULT_COV_LOOKBACK
    assert cfg.vol_floor == PREREG_VOL_FLOOR == DEFAULT_VOL_FLOOR
    assert cfg.max_single_weight == PREREG_MAX_SINGLE_WEIGHT == DEFAULT_MAX_SINGLE_WEIGHT
    assert cfg.target_vol == PREREG_TARGET_VOL == DEFAULT_TARGET_VOL

    assert DEFAULT_CAPITAL == PREREG_CAPITAL
    assert DEFAULT_REBALANCE_DAYS == PREREG_REBALANCE_DAYS
    assert DEFAULT_NO_TRADE_BAND == PREREG_NO_TRADE_BAND
    assert DEFAULT_COMMISSION_RATE == PREREG_COMMISSION
    assert DEFAULT_SLIPPAGE_RATE == PREREG_SLIPPAGE

    with pytest.raises(ValueError, match="asset_etfs"):
        H010PortfolioConfig(asset_etfs=())
    with pytest.raises(ValueError, match="unique"):
        H010PortfolioConfig(asset_etfs=("069500", "069500"))
    with pytest.raises(ValueError, match="cash_etf"):
        H010PortfolioConfig(asset_etfs=("069500", "130730"), cash_etf="130730")
    with pytest.raises(ValueError, match="trend_lookback"):
        H010PortfolioConfig(trend_lookback=1)
    with pytest.raises(ValueError, match="ma_days"):
        H010PortfolioConfig(ma_days=1)
    with pytest.raises(ValueError, match="cov_lookback"):
        H010PortfolioConfig(cov_lookback=1)
    with pytest.raises(ValueError, match="vol_floor"):
        H010PortfolioConfig(vol_floor=0.0)
    with pytest.raises(ValueError, match="max_single_weight"):
        H010PortfolioConfig(max_single_weight=0.0)
    with pytest.raises(ValueError, match="max_single_weight"):
        H010PortfolioConfig(max_single_weight=1.1)
    with pytest.raises(ValueError, match="target_vol"):
        H010PortfolioConfig(target_vol=-0.05)


def test_long_term_trend_flags_conditions_and_causality() -> None:
    """252d 초과수익·MA200 동시 조건과 미래 쇼크 비누수를 검증한다."""
    idx, prices = _build_trend_universe()
    as_of_idx = TOTAL_BARS - 5
    as_of = idx[as_of_idx].date()
    cfg = H010PortfolioConfig()

    flags = compute_long_term_trend_flags(prices, as_of, cfg)
    assert flags == {
        "069500": True,
        "143850": False,
        "152380": False,
        "132030": False,
        "138230": False,
    }

    # 미래 바(as_of + 1 이후)를 극단적으로 조작해도 as_of 판정은 불변이어야 한다.
    shocked = {code: frame.copy() for code, frame in prices.items()}
    shocked["069500"].iloc[as_of_idx + 1 :, shocked["069500"].columns.get_loc("close")] = 1.0
    shocked["138230"].iloc[as_of_idx + 1 :, shocked["138230"].columns.get_loc("close")] = 999_999.0
    flags_after_shock = compute_long_term_trend_flags(shocked, as_of, cfg)
    assert flags_after_shock == flags

    # 역사 부족 시 전부 False
    short_prices = {code: frame.iloc[:SHORT_BARS] for code, frame in prices.items()}
    assert all(
        not flag
        for flag in compute_long_term_trend_flags(
            short_prices, idx[SHORT_BARS - 1].date(), cfg
        ).values()
    )


def test_ledoit_wolf_shrinkage_cov_properties() -> None:
    """Ledoit-Wolf 수축 공분산의 수축강도 범위, 공선성 완화, 분산 하한 및 양정치성을 검증한다."""
    rng = np.random.default_rng(SEED_COLLINEAR)
    factor = rng.normal(0.0, 0.012, size=OBS_SHRINK)
    # 완벽 공선성 행렬(rank-1)
    collinear = np.column_stack([factor, factor * 1.5, -factor * 0.8])
    sigma_col, delta_col = ledoit_wolf_shrinkage_cov(collinear)

    assert POSITIVE_DELTA_MIN < delta_col <= FULL_WEIGHT
    assert sigma_col.shape == (3, 3)
    assert np.allclose(sigma_col, sigma_col.T, atol=ZERO_TOL)
    assert float(np.linalg.eigvalsh(sigma_col)[0]) > EIG_POS_MIN
    assert np.all(np.diag(sigma_col) >= PREREG_VOL_FLOOR**2 - ZERO_TOL)

    # 제로 분산 수익률 -> vol_floor^2 대각 하한 및 delta = 1.0
    zeros = np.zeros((OBS_SHRINK, 2), dtype=float)
    sigma_zero, delta_zero = ledoit_wolf_shrinkage_cov(zeros, vol_floor=PREREG_VOL_FLOOR)
    assert math.isclose(delta_zero, FULL_WEIGHT, abs_tol=ZERO_TOL)
    assert np.allclose(sigma_zero, np.eye(2) * (PREREG_VOL_FLOOR**2), atol=ZERO_TOL)

    # 단일 자산(N=1) -> delta = 0.0, 분산 하한 적용
    single = np.full((OBS_SHRINK, 1), 0.0, dtype=float)
    sigma_one, delta_one = ledoit_wolf_shrinkage_cov(single, vol_floor=PREREG_VOL_FLOOR)
    assert sigma_one.shape == (1, 1)
    assert delta_one == 0.0
    assert math.isclose(float(sigma_one[0, 0]), PREREG_VOL_FLOOR**2, abs_tol=ZERO_TOL)

    # 이진 대칭(Rademacher) 공선성으로 4차 모멘트가 상쇄돼도 PD 보장
    alt = np.tile(np.array([RADEMACHER_STEP, -RADEMACHER_STEP]), OBS_SHRINK // 2)
    rademacher = np.column_stack([alt, alt])
    sigma_rad, _ = ledoit_wolf_shrinkage_cov(rademacher)
    assert float(np.linalg.eigvalsh(sigma_rad)[0]) > EIG_POS_MIN

    with pytest.raises(ValueError, match="T >= 2"):
        ledoit_wolf_shrinkage_cov(np.array([[0.01, 0.02]]))
    with pytest.raises(ValueError, match="finite"):
        ledoit_wolf_shrinkage_cov(np.array([[0.01, np.nan], [0.02, 0.01]]))


def test_solve_capped_erc_weights_exact_rc_and_box_caps() -> None:
    """비제약 ERC의 정확 리스크 기여도 균등성과 1/2/3자산 박스 상한 동작을 검증한다."""
    cov_3 = np.array(
        [
            [0.04, 0.015, 0.0],
            [0.015, 0.01, 0.0],
            [0.0, 0.0, 0.0225],
        ],
        dtype=float,
    )
    w_uncapped = solve_capped_erc_weights(cov_3, max_single_weight=FULL_WEIGHT)
    assert math.isclose(float(np.sum(w_uncapped)), FULL_WEIGHT, abs_tol=WEIGHT_TOL)
    assert np.all(w_uncapped > 0.0)

    sigma_p = math.sqrt(float(w_uncapped @ cov_3 @ w_uncapped))
    rc = (w_uncapped * (cov_3 @ w_uncapped)) / sigma_p
    assert float(np.max(rc) - np.min(rc)) < RC_TOL

    # 1개 자산 -> 상한 0.45 적용
    w_one = solve_capped_erc_weights(np.array([[0.04]]), PREREG_MAX_SINGLE_WEIGHT)
    assert np.allclose(w_one, np.array([PREREG_MAX_SINGLE_WEIGHT]), atol=WEIGHT_TOL)

    # 2개 자산 -> 둘 다 상한 0.45 적용 (합 0.90)
    w_two = solve_capped_erc_weights(np.diag([0.04, 0.01]), PREREG_MAX_SINGLE_WEIGHT)
    assert np.allclose(
        w_two,
        np.array([PREREG_MAX_SINGLE_WEIGHT, PREREG_MAX_SINGLE_WEIGHT]),
        atol=WEIGHT_TOL,
    )
    assert math.isclose(float(np.sum(w_two)), CAP_TWO_ASSETS_SUM, abs_tol=WEIGHT_TOL)

    # 3개 대각 자산: 자산0(vol=0.05)이 0.45 상한에 걸리고 잔여 0.55를 3:2(vol 0.2:0.3 역수) 배분
    cov_cap = np.diag([0.0025, 0.04, 0.09])
    w_cap = solve_capped_erc_weights(cov_cap, PREREG_MAX_SINGLE_WEIGHT)
    assert math.isclose(float(w_cap[0]), PREREG_MAX_SINGLE_WEIGHT, abs_tol=WEIGHT_TOL)
    assert math.isclose(float(w_cap[1]), EXPECTED_CAPPED_THREE_W1, abs_tol=CAPPED_TOL)
    assert math.isclose(float(w_cap[2]), EXPECTED_CAPPED_THREE_W2, abs_tol=CAPPED_TOL)
    assert math.isclose(float(np.sum(w_cap)), FULL_WEIGHT, abs_tol=WEIGHT_TOL)


def test_compute_h010_weights_vol_target_and_overrides() -> None:
    """빈 활성 집합 130730 대피, 변동성 타게팅 스케일링, Track A/B 오버라이드, 인과성을 검증한다."""
    rng = np.random.default_rng(SEED_VOL_TARGET)
    idx = pd.bdate_range(TEST_START, periods=TOTAL_BARS)

    # 고변동성 2종 + 저변동성 1종 + 현금
    r_hi1 = rng.normal(0.001, HIGH_VOL_DAILY, size=TOTAL_BARS)
    r_hi2 = rng.normal(0.001, HIGH_VOL_DAILY, size=TOTAL_BARS)
    r_lo = rng.normal(0.0005, LOW_VOL_DAILY, size=TOTAL_BARS)
    r_cash = np.full(TOTAL_BARS, 0.00008, dtype=float)

    prices = {
        "069500": _make_ohlcv_frame(idx, BASE_PRICE * np.exp(np.cumsum(r_hi1))),
        "143850": _make_ohlcv_frame(idx, BASE_PRICE * np.exp(np.cumsum(r_hi2))),
        "152380": _make_ohlcv_frame(idx, BASE_PRICE * np.exp(np.cumsum(r_lo))),
        "132030": _make_ohlcv_frame(
            idx, BASE_PRICE * np.exp(np.cumsum(-0.001 * np.ones(TOTAL_BARS)))
        ),
        "138230": _make_ohlcv_frame(
            idx, BASE_PRICE * np.exp(np.cumsum(-0.001 * np.ones(TOTAL_BARS)))
        ),
        "130730": _make_ohlcv_frame(idx, BASE_PRICE * np.exp(np.cumsum(r_cash))),
    }
    as_of = idx[-5].date()
    cfg = H010PortfolioConfig()

    # 빈 활성 집합 -> 100% 130730
    w_empty = compute_h010_weights(prices, as_of, cfg, active_override=[])
    assert math.isclose(w_empty[DEFAULT_CASH_ETF], FULL_WEIGHT, abs_tol=WEIGHT_TOL)
    assert all(math.isclose(w_empty[c], 0.0, abs_tol=ZERO_TOL) for c in DEFAULT_ASSET_ETFS)

    # 고변동성 2종 활성 -> 변동성 타게팅(8%)에 의해 총 위험 비중 축소 및 130730 스윕
    w_hi = compute_h010_weights(
        prices,
        as_of,
        cfg,
        active_override=["069500", "143850"],
    )
    assert math.isclose(sum(w_hi.values()), FULL_WEIGHT, abs_tol=WEIGHT_TOL)
    assert w_hi["069500"] <= PREREG_MAX_SINGLE_WEIGHT + WEIGHT_TOL
    assert w_hi["143850"] <= PREREG_MAX_SINGLE_WEIGHT + WEIGHT_TOL
    assert w_hi[DEFAULT_CASH_ETF] > MIN_EXPECTED_CASH_SWEEP

    # 스케일링 후 포트폴리오 ex-ante 연변동성이 정확히 target_vol(8%)과 일치하는지 검증한다.
    hi_df = pd.DataFrame(
        {
            "069500": prices["069500"]
            .loc[prices["069500"].index <= pd.Timestamp(as_of), "close"]
            .pct_change()
            .dropna(),
            "143850": prices["143850"]
            .loc[prices["143850"].index <= pd.Timestamp(as_of), "close"]
            .pct_change()
            .dropna(),
        }
    ).tail(PREREG_COV_LOOKBACK)
    sigma_hi, _ = ledoit_wolf_shrinkage_cov(hi_df.to_numpy(dtype=float))
    w_hi_vec = np.array([w_hi["069500"], w_hi["143850"]], dtype=float)
    scaled_vol = math.sqrt(float(w_hi_vec @ sigma_hi @ w_hi_vec))
    assert math.isclose(scaled_vol, PREREG_TARGET_VOL, abs_tol=WEIGHT_TOL)

    # 저변동성 1종 활성 -> 무레버리지(lam <= 1.0) 및 0.45 단일 상한 준수
    w_lo = compute_h010_weights(prices, as_of, cfg, active_override=["152380"])
    assert w_lo["152380"] <= PREREG_MAX_SINGLE_WEIGHT + WEIGHT_TOL
    assert math.isclose(w_lo["152380"] + w_lo[DEFAULT_CASH_ETF], FULL_WEIGHT, abs_tol=WEIGHT_TOL)

    # Track B weights_override: 상한 0.45와 변동성 타게팅을 공정하게 유지한다.
    w_ovr = compute_h010_weights(
        prices,
        as_of,
        cfg,
        active_override=["069500", "143850"],
        weights_override={"069500": SMALL_TWO_ASSET_RATIO_HI, "143850": SMALL_TWO_ASSET_RATIO_LO},
    )
    assert math.isclose(w_ovr["069500"], w_ovr["143850"], abs_tol=WEIGHT_TOL)
    assert math.isclose(sum(w_ovr.values()), FULL_WEIGHT, abs_tol=WEIGHT_TOL)

    # 미래 바 조작 시 as_of 비중 불변
    shocked = {c: f.copy() for c, f in prices.items()}
    shocked["069500"].iloc[-2:, shocked["069500"].columns.get_loc("close")] = 500_000.0
    w_shocked = compute_h010_weights(
        shocked,
        as_of,
        cfg,
        active_override=["069500", "143850"],
    )
    for key, val in w_hi.items():
        assert math.isclose(w_shocked[key], val, abs_tol=WEIGHT_TOL)


def test_build_backtest_config_and_run_h010_backtest_e2e() -> None:
    """H-010 백테스트 설정 기본값과 종가->익일시가 시뮬레이션 실행을 검증한다."""
    bt_cfg = build_h010_backtest_config()
    assert bt_cfg.capital == PREREG_CAPITAL
    assert bt_cfg.rebalance_days == PREREG_REBALANCE_DAYS
    assert bt_cfg.no_trade_band == PREREG_NO_TRADE_BAND
    assert bt_cfg.cost.tax_rate_sell == 0.0
    assert bt_cfg.cost.commission_rate == PREREG_COMMISSION
    assert bt_cfg.cost.slippage_rate == PREREG_SLIPPAGE
    assert bt_cfg.cash_etf == DEFAULT_CASH_ETF

    idx, prices = _build_trend_universe(total_bars=TOTAL_BARS)
    eval_days = [ts.date() for ts in idx[TOTAL_BARS - BACKTEST_EVAL_DAYS :]]

    output = run_h010_backtest(
        prices,
        eval_days,
        portfolio_config=H010PortfolioConfig(),
        backtest_config=bt_cfg,
    )
    assert len(output.equity_curve) == BACKTEST_EVAL_DAYS
    assert math.isfinite(output.summary.net_return_pct)
    assert output.diagnostics["rebalance_count"] > 0
    assert len(output.trades) > 0
