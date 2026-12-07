"""H-006 Stage 1 / Stage 2 검증 하네스(`src/research/h006_validation.py`) 테스트."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.backtest.summary import BacktestSummary
from src.collector.dart_qmj_pit import resolve_quarterly_rebalance_dates
from src.portfolio.h006_voltarget_engine import run_h006_backtest
from src.research.allocator_validation import ExecutorMode, config_fingerprint
from src.research.h006_validation import (
    BASE_COMMISSION_RATE,
    BASE_SLIPPAGE_RATE,
    BASE_TAX_RATE_SELL,
    DEFAULT_ARM,
    DEFAULT_BUFFER_RANK,
    DEFAULT_CAPITAL,
    DEFAULT_CASH_SWEEP_BAND,
    DEFAULT_EXPOSURE_DEADBAND,
    DEFAULT_HOLDOUT_START,
    DEFAULT_HYPOTHESIS_ID,
    DEFAULT_IDLE_SWEEP_ETF,
    DEFAULT_JITTERS,
    DEFAULT_LIMIT_UP_MODE,
    DEFAULT_PLACEBO_SEEDS,
    DEFAULT_QUARTERLY_TRIM_BAND,
    DEFAULT_REGIME_BUFFER,
    DEFAULT_REGIME_CONFIRM,
    DEFAULT_REGIME_ETF,
    DEFAULT_REGIME_MA_WINDOW,
    DEFAULT_REGIME_MIN_STAY,
    DEFAULT_REGIME_TREND_WINDOW,
    DEFAULT_TARGET_VOL,
    DEFAULT_TOP_K,
    DEFAULT_VOL_FLOOR,
    DEFAULT_VOL_LOOKBACK,
    DEFAULT_VOL_REBALANCE_DAYS,
    DEFAULT_WEIGHT_SCHEME,
    EXPECTED_JITTER_KEYS,
    H006Config,
    H006Dataset,
    _build_placebo_inputs,
    _collect_stage1_failures,
    _collect_stage2_failures,
    _evaluate_panel_h60_ic,
    _normalize_ic_price_frame,
    _Stage1Metrics,
    _Stage2Inputs,
    build_h006_backtest_config,
    evaluate_h006,
    run_breadth_matched_placebo,
)
from src.research.validation_v2 import BlockWfoSummary, count_ledger_trials

IS_START_DATE = date(2021, 9, 1)
FULL_END_DATE = date(2025, 12, 31)
FAIL_HO_START_DATE = date(2021, 9, 1)
FAIL_HO_END_DATE = date(2024, 6, 30)
PLACEBO_START_DATE = date(2023, 1, 2)
PLACEBO_END_DATE = date(2023, 12, 29)
HOLDOUT_START_DATE = date(2024, 1, 1)

FAST_BLOCK_DAYS = 35
FAST_PURGE_DAYS = 2
FAST_MIN_WFO_BLOCKS = 4

STOCK_COUNT = 38
LONG_ELIGIBLE_COUNT = 22
SMALL_LONG_COUNT = 4
PLACEBO_SEED_PAIR = (7, 17)
PLACEBO_ALT_SEED_PAIR = (29, 43)
PLACEBO_SINGLE_SEED = 7

EXPECTED_CAPITAL = 100_000_000
EXPECTED_PIT_MCAP_TOP_N = 150
EXPECTED_MIN_ADTV20 = 2_000_000_000.0
EXPECTED_MAX_DEBT_RATIO = 200.0
EXPECTED_FRESHNESS_DAYS = 65
EXPECTED_FLOW_WINDOW = 60
EXPECTED_MIN_FLOW_CONSISTENCY = 0.50
EXPECTED_TOP_K = 15
EXPECTED_BUFFER_RANK = 25
EXPECTED_ALT_TOP_K = 12
EXPECTED_VOL_REBALANCE_DAYS = 20
EXPECTED_VOL_LOOKBACK = 60
EXPECTED_TARGET_VOL = 0.10
EXPECTED_ALT_TARGET_VOL = 0.08
EXPECTED_VOL_FLOOR = 0.05
EXPECTED_EXPOSURE_DEADBAND = 0.10
EXPECTED_QUARTERLY_TRIM_BAND = 0.02
EXPECTED_CASH_SWEEP_BAND = 0.05
EXPECTED_REGIME_MA_WINDOW = 200
EXPECTED_REGIME_BUFFER = 0.02
EXPECTED_REGIME_CONFIRM = 2
EXPECTED_REGIME_MIN_STAY = 5
EXPECTED_REGIME_TREND_WINDOW = 60
EXPECTED_FOUR_JITTERS = 4
EXPECTED_SHA256_LEN = 64

MIN_H60_IC = 0.02
MIN_HAC_T = 2.0
MIN_STAGE1_SHARPE = 0.50
MAX_STAGE1_ABS_MDD = 25.0
MIN_STAGE2_WFO_RATIO = 0.625
MIN_STAGE2_WFO_BLOCKS = 8
MIN_STAGE2_DSR = 0.95

COST_2X_MULTIPLIER = 2.0
PRIOR_TRIALS_DSR_FAIL = 5000
EXPECTED_ONE_ROW = 1
EXPECTED_TWO_ROWS = 2

BASE_PRICE_KRW = 20_000.0
SAFE_HAVEN_PRICE_KRW = 100_000.0
DAILY_VOLUME = 500_000.0
SAFE_HAVEN_VOLUME = 5_000_000.0
HIGH_BAND = 1.005
LOW_BAND = 0.995
OPEN_MID_WEIGHT = 0.5
STRONG_ALPHA_DRIFT = 0.0019
RANK_DECAY_TOP = 0.00004
WEAK_LAGGARD_DRIFT = -0.0005
RANK_DECAY_LAGGARD = 0.00002
FAIL_HOLDOUT_DRIFT = -0.0014
BASE_MARKET_DRIFT = 0.00005
NOISE_SMALL_STD = 0.0018
NOISE_DSR_FAIL_STD = 0.014
NEUTRAL_REGIME_SCALE = 0.5
FULL_REGIME_SCALE = 1.0

VALID_POSITIVE_NET = 12.5
VALID_POSITIVE_TRADES = 10
VALID_SHARPE = 1.5
VALID_MDD = -5.0
EXCESSIVE_MDD = -30.0
LOW_SHARPE = 0.2
BAD_ALPHA = -0.02
LOW_ALPHA_T = 1.2
VALID_ALPHA = 0.10
VALID_ALPHA_T = 3.0
VALID_WFO_POS_RATIO = 0.75
LOW_WFO_POS_RATIO = 0.25
VALID_DSR = 0.99
INSUFFICIENT_WFO_BLOCKS = 3
PLACEBO_EQUAL_SHARPE = 1.5
PLACEBO_LOW_SHARPE = 0.1
PLACEBO_LOW_NET = 1.0
EIGHT_STAGE1_FAILURES = 8
ALL_STAGE1_FAIL_CODES = frozenset(
    {
        "stage1:h60_rank_ic",
        "stage1:sharpe_below_min",
        "stage1:mdd_exceeds_limit",
        "stage1:cost_2x_non_positive",
        "stage1:jitter_failed",
        "stage1:placebo_not_beaten",
        "stage1:residual_alpha",
        "stage1:block_wfo",
    }
)


def _synthetic_codes(count: int = STOCK_COUNT) -> list[str]:
    """합성 보통주 6자리 종목코드를 생성한다."""
    return [f"000{idx:02d}0" for idx in range(1, count + 1)]


def _build_synthetic_h006_dataset(
    *,
    start: date = IS_START_DATE,
    end: date = FULL_END_DATE,
    fail_holdout: bool = False,
    noise_std: float = NOISE_SMALL_STD,
    long_count: int = LONG_ELIGIBLE_COUNT,
) -> H006Dataset:
    """연 4회 리밸런싱 기반 H-006 합성 데이터셋을 구성한다."""
    idx = pd.bdate_range(start, end)
    days = [ts.date() for ts in idx]
    n_days = len(days)
    rng = np.random.default_rng(PLACEBO_SINGLE_SEED)

    etf_close = np.full(n_days, SAFE_HAVEN_PRICE_KRW, dtype=float)
    etf_prices = {
        DEFAULT_IDLE_SWEEP_ETF: pd.DataFrame(
            {
                "open": etf_close,
                "high": etf_close,
                "low": etf_close,
                "close": etf_close,
                "volume": np.full(n_days, SAFE_HAVEN_VOLUME, dtype=float),
            },
            index=idx,
        )
    }

    mkt_noise = rng.normal(0.0, NOISE_SMALL_STD, size=n_days)
    mkt_close = BASE_PRICE_KRW * np.cumprod(1.0 + BASE_MARKET_DRIFT + mkt_noise)
    market_frame = pd.DataFrame(
        {
            "open": mkt_close,
            "high": mkt_close * HIGH_BAND,
            "low": mkt_close * LOW_BAND,
            "close": mkt_close,
            "volume": np.full(n_days, DAILY_VOLUME, dtype=float),
        },
        index=idx,
    )

    codes = _synthetic_codes()
    rebal_days = resolve_quarterly_rebalance_dates(days)
    ho_mask = np.array([d >= HOLDOUT_START_DATE for d in days], dtype=bool)
    common_shock = (
        rng.normal(0.0, noise_std, size=n_days)
        if noise_std > NOISE_SMALL_STD
        else np.zeros(n_days, dtype=float)
    )
    idio_std = NOISE_SMALL_STD if noise_std > NOISE_SMALL_STD else noise_std
    stock_prices: dict[str, pd.DataFrame] = {}

    for rank_idx, code in enumerate(codes):
        is_long_top = rank_idx < long_count
        drift = (
            STRONG_ALPHA_DRIFT - rank_idx * RANK_DECAY_TOP
            if is_long_top
            else WEAK_LAGGARD_DRIFT - (rank_idx - long_count) * RANK_DECAY_LAGGARD
        )
        drifts = np.full(n_days, drift, dtype=float)
        if fail_holdout and is_long_top:
            drifts[ho_mask] = FAIL_HOLDOUT_DRIFT
        noise = common_shock + rng.normal(0.0, idio_std, size=n_days)
        rets = drifts + noise
        close = BASE_PRICE_KRW * np.cumprod(1.0 + rets)
        open_px = close / (1.0 + rets * OPEN_MID_WEIGHT)
        stock_prices[code] = pd.DataFrame(
            {
                "open": open_px,
                "high": np.maximum(open_px, close) * HIGH_BAND,
                "low": np.minimum(open_px, close) * LOW_BAND,
                "close": close,
                "volume": np.full(n_days, DAILY_VOLUME, dtype=float),
            },
            index=idx,
        )

    rebal_idx = pd.DatetimeIndex([pd.Timestamp(d) for d in rebal_days])
    ic_panel = pd.DataFrame(index=rebal_idx, columns=codes, dtype=float)
    long_panel = pd.DataFrame(index=rebal_idx, columns=codes, dtype=float)
    for rank_idx, code in enumerate(codes):
        score = float(STOCK_COUNT - rank_idx) / float(STOCK_COUNT)
        ic_panel[code] = score
        long_panel[code] = score if rank_idx < long_count else float("nan")

    return H006Dataset(
        etf_prices=etf_prices,
        stock_prices=stock_prices,
        investable_universe={d: list(codes) for d in rebal_days},
        long_eligible_universe={d: list(codes[:long_count]) for d in rebal_days},
        ic_score_panel=ic_panel,
        long_score_panel=long_panel,
        rebalance_dates=tuple(rebal_days),
        market=market_frame,
        days=days,
        regime_scale_by_day=dict.fromkeys(days, FULL_REGIME_SCALE),
    )


def _with_inverted_scores(dataset: H006Dataset) -> H006Dataset:
    """IC 게이트 실패 테스트를 위해 스코어 부호를 반전한 데이터셋을 반환한다."""
    return H006Dataset(
        etf_prices=dataset.etf_prices,
        stock_prices=dataset.stock_prices,
        investable_universe=dataset.investable_universe,
        long_eligible_universe=dataset.long_eligible_universe,
        ic_score_panel=-dataset.ic_score_panel,
        long_score_panel=-dataset.long_score_panel,
        rebalance_dates=dataset.rebalance_dates,
        market=dataset.market,
        days=dataset.days,
        regime_scale_by_day=dataset.regime_scale_by_day,
    )


def _with_regime_scale(dataset: H006Dataset, scale: float) -> H006Dataset:
    """레짐 스케일만 지정 값으로 교체한 데이터셋을 반환한다."""
    return H006Dataset(
        etf_prices=dataset.etf_prices,
        stock_prices=dataset.stock_prices,
        investable_universe=dataset.investable_universe,
        long_eligible_universe=dataset.long_eligible_universe,
        ic_score_panel=dataset.ic_score_panel,
        long_score_panel=dataset.long_score_panel,
        rebalance_dates=dataset.rebalance_dates,
        market=dataset.market,
        days=dataset.days,
        regime_scale_by_day=dict.fromkeys(dataset.days, scale),
    )


def _slice_is_dataset(dataset: H006Dataset) -> H006Dataset:
    """전체 합성 데이터셋에서 홀드아웃 이전 IS 구간만 인과적으로 분리한다."""
    is_days = [d for d in dataset.days if d < HOLDOUT_START_DATE]
    is_rebal = tuple(d for d in dataset.rebalance_dates if d < HOLDOUT_START_DATE)
    is_idx = pd.DatetimeIndex([pd.Timestamp(d) for d in is_rebal])
    is_regime = (
        {d: dataset.regime_scale_by_day[d] for d in is_days if d in dataset.regime_scale_by_day}
        if dataset.regime_scale_by_day is not None
        else None
    )
    return H006Dataset(
        etf_prices=dataset.etf_prices,
        stock_prices=dataset.stock_prices,
        investable_universe={d: dataset.investable_universe[d] for d in is_rebal},
        long_eligible_universe={d: dataset.long_eligible_universe[d] for d in is_rebal},
        ic_score_panel=dataset.ic_score_panel.loc[is_idx],
        long_score_panel=dataset.long_score_panel.loc[is_idx],
        rebalance_dates=is_rebal,
        market=dataset.market.loc[pd.DatetimeIndex(is_days)],
        days=is_days,
        regime_scale_by_day=is_regime,
    )


def _make_valid_stage1_metrics() -> _Stage1Metrics:
    """모든 Stage 1 게이트를 통과하는 기준 계측치 묶음을 생성한다."""
    valid_summary = BacktestSummary(
        net_return_pct=VALID_POSITIVE_NET,
        cagr_pct=VALID_POSITIVE_NET,
        max_drawdown_pct=VALID_MDD,
        sharpe_ratio=VALID_SHARPE,
        hit_ratio_pct=60.0,
        total_trades=VALID_POSITIVE_TRADES,
        total_profit_krw=1_000_000,
        total_fees_krw=10_000,
        avg_hold_days=60.0,
    )
    valid_jitters = {
        key: {"net_return_pct": VALID_POSITIVE_NET, "total_trades": VALID_POSITIVE_TRADES}
        for key in sorted(EXPECTED_JITTER_KEYS)
    }
    return _Stage1Metrics(
        h60_ic_passed=True,
        base_summary=valid_summary,
        cost_2x_net=VALID_POSITIVE_NET,
        jitter_outputs=valid_jitters,
        placebo_metrics={
            "median_sharpe": PLACEBO_LOW_SHARPE,
            "median_net_return_pct": PLACEBO_LOW_NET,
        },
        attribution={"alpha_annualized": VALID_ALPHA, "alpha_t_stat": VALID_ALPHA_T},
        block_wfo=BlockWfoSummary(
            FAST_MIN_WFO_BLOCKS, 3, VALID_WFO_POS_RATIO, 1.0, VALID_MDD, (1.0,)
        ),
    )


def _assert_frozen_config_defaults(cfg: H006Config) -> None:
    """H006Config 사전 등록 기본값과 지터 키 완전성을 검증한다."""
    assert cfg.hypothesis_id == DEFAULT_HYPOTHESIS_ID
    assert cfg.capital == EXPECTED_CAPITAL
    assert cfg.pit_mcap_top_n == EXPECTED_PIT_MCAP_TOP_N
    assert cfg.min_adtv20 == pytest.approx(EXPECTED_MIN_ADTV20)
    assert cfg.pit_max_debt_ratio == pytest.approx(EXPECTED_MAX_DEBT_RATIO)
    assert cfg.filing_freshness_trading_days == EXPECTED_FRESHNESS_DAYS
    assert cfg.flow_window == EXPECTED_FLOW_WINDOW
    assert cfg.min_flow_consistency == pytest.approx(EXPECTED_MIN_FLOW_CONSISTENCY)
    assert cfg.top_k == EXPECTED_TOP_K == DEFAULT_TOP_K
    assert cfg.buffer_rank == EXPECTED_BUFFER_RANK == DEFAULT_BUFFER_RANK
    assert cfg.weight_scheme == DEFAULT_WEIGHT_SCHEME == "inv_vol"
    assert cfg.vol_rebalance_days == EXPECTED_VOL_REBALANCE_DAYS == DEFAULT_VOL_REBALANCE_DAYS
    assert cfg.vol_lookback == EXPECTED_VOL_LOOKBACK == DEFAULT_VOL_LOOKBACK
    assert cfg.target_vol == pytest.approx(EXPECTED_TARGET_VOL)
    assert cfg.target_vol == pytest.approx(DEFAULT_TARGET_VOL)
    assert cfg.vol_floor == pytest.approx(EXPECTED_VOL_FLOOR)
    assert cfg.vol_floor == pytest.approx(DEFAULT_VOL_FLOOR)
    assert cfg.exposure_deadband == pytest.approx(EXPECTED_EXPOSURE_DEADBAND)
    assert cfg.exposure_deadband == pytest.approx(DEFAULT_EXPOSURE_DEADBAND)
    assert cfg.quarterly_trim_band == pytest.approx(EXPECTED_QUARTERLY_TRIM_BAND)
    assert cfg.quarterly_trim_band == pytest.approx(DEFAULT_QUARTERLY_TRIM_BAND)
    assert cfg.cash_sweep_band == pytest.approx(EXPECTED_CASH_SWEEP_BAND)
    assert cfg.cash_sweep_band == pytest.approx(DEFAULT_CASH_SWEEP_BAND)
    assert cfg.idle_sweep_etf == DEFAULT_IDLE_SWEEP_ETF == "130730"
    assert cfg.regime_benchmark_etf == DEFAULT_REGIME_ETF == "102110"
    assert cfg.regime_ma_window == EXPECTED_REGIME_MA_WINDOW == DEFAULT_REGIME_MA_WINDOW
    assert cfg.regime_buffer == pytest.approx(EXPECTED_REGIME_BUFFER)
    assert cfg.regime_buffer == pytest.approx(DEFAULT_REGIME_BUFFER)
    assert cfg.regime_confirm == DEFAULT_REGIME_CONFIRM
    assert cfg.regime_min_stay == DEFAULT_REGIME_MIN_STAY
    assert cfg.regime_trend_window == EXPECTED_REGIME_TREND_WINDOW == DEFAULT_REGIME_TREND_WINDOW
    assert cfg.limit_up_mode == DEFAULT_LIMIT_UP_MODE == "open"
    assert cfg.commission_rate == pytest.approx(BASE_COMMISSION_RATE)
    assert cfg.slippage_rate == pytest.approx(BASE_SLIPPAGE_RATE)
    assert cfg.jitters == DEFAULT_JITTERS
    assert cfg.placebo_seeds == DEFAULT_PLACEBO_SEEDS
    assert cfg.holdout_start == DEFAULT_HOLDOUT_START
    assert (
        frozenset({"k12_b25_tv10", "k18_b25_tv10", "k15_b25_tv08", "k15_b25_tv12"})
        == EXPECTED_JITTER_KEYS
    )
    assert len(EXPECTED_JITTER_KEYS) == EXPECTED_FOUR_JITTERS


def test_h006_frozen_config_and_backtest_config_contract() -> None:
    """H006Config 동결 기본값·지터 키 계약 및 StockVolTargetConfig 매핑을 검증한다."""
    cfg = H006Config()
    _assert_frozen_config_defaults(cfg)

    rebal = (date(2023, 4, 3),)
    bt_cfg = build_h006_backtest_config(cfg, rebalance_dates=rebal)
    assert bt_cfg.capital == DEFAULT_CAPITAL
    assert bt_cfg.top_k == EXPECTED_TOP_K
    assert bt_cfg.buffer_rank == EXPECTED_BUFFER_RANK
    assert bt_cfg.target_vol == pytest.approx(EXPECTED_TARGET_VOL)
    assert bt_cfg.vol_floor == pytest.approx(EXPECTED_VOL_FLOOR)
    assert bt_cfg.vol_rebalance_days == EXPECTED_VOL_REBALANCE_DAYS
    assert bt_cfg.vol_lookback == EXPECTED_VOL_LOOKBACK
    assert bt_cfg.enable_vol_target is True
    assert bt_cfg.exposure_deadband == pytest.approx(EXPECTED_EXPOSURE_DEADBAND)
    assert bt_cfg.quarterly_trim_band == pytest.approx(EXPECTED_QUARTERLY_TRIM_BAND)
    assert bt_cfg.cash_sweep_band == pytest.approx(EXPECTED_CASH_SWEEP_BAND)
    assert bt_cfg.cash_etf == DEFAULT_IDLE_SWEEP_ETF
    assert bt_cfg.cost.tax_rate_sell == pytest.approx(BASE_TAX_RATE_SELL)
    assert bt_cfg.sell_tax_multiplier == pytest.approx(1.0)

    bt_alt = build_h006_backtest_config(
        cfg,
        rebalance_dates=rebal,
        top_k=EXPECTED_ALT_TOP_K,
        target_vol=EXPECTED_ALT_TARGET_VOL,
        enable_vol_target=False,
        cost_multiplier=COST_2X_MULTIPLIER,
    )
    assert bt_alt.top_k == EXPECTED_ALT_TOP_K
    assert bt_alt.target_vol == pytest.approx(EXPECTED_ALT_TARGET_VOL)
    assert bt_alt.enable_vol_target is False
    assert bt_alt.cost.commission_rate == pytest.approx(BASE_COMMISSION_RATE * COST_2X_MULTIPLIER)
    assert bt_alt.cost.slippage_rate == pytest.approx(BASE_SLIPPAGE_RATE * COST_2X_MULTIPLIER)
    assert bt_alt.sell_tax_multiplier == pytest.approx(COST_2X_MULTIPLIER)


def test_h006_breadth_matched_placebo_determinism_breadth_and_zero_safe() -> None:
    """브레드스 일치 플라시보 결정성·분기별 m(D) 보존·m(D)=0 안전 처리를 검증한다."""
    dataset = _build_synthetic_h006_dataset(start=PLACEBO_START_DATE, end=PLACEBO_END_DATE)
    sorted_days = sorted(dataset.days)
    rebal_in_scope = [
        d for d in sorted(set(dataset.rebalance_dates)) if sorted_days[0] <= d < sorted_days[-1]
    ]
    uni_a, panel_a = _build_placebo_inputs(dataset, rebal_in_scope, seed=PLACEBO_SINGLE_SEED)
    uni_b, panel_b = _build_placebo_inputs(dataset, rebal_in_scope, seed=PLACEBO_SINGLE_SEED)
    assert uni_a == uni_b
    assert panel_a.equals(panel_b)

    for rebal_day in rebal_in_scope:
        ts = pd.Timestamp(rebal_day)
        picked = uni_a[rebal_day]
        pool = set(dataset.investable_universe[rebal_day])
        expected_m = min(len(pool), len(dataset.long_eligible_universe[rebal_day]))
        assert len(picked) == expected_m
        assert len(set(picked)) == expected_m
        assert set(picked).issubset(pool)
        row_scores = [float(panel_a.at[ts, code]) for code in picked]
        assert row_scores == [float(expected_m - i) for i in range(expected_m)]

    p_a = run_breadth_matched_placebo(dataset, seeds=PLACEBO_SEED_PAIR)
    p_b = run_breadth_matched_placebo(dataset, seeds=PLACEBO_SEED_PAIR)
    p_alt = run_breadth_matched_placebo(dataset, seeds=PLACEBO_ALT_SEED_PAIR)
    assert p_a == p_b
    assert p_a != p_alt
    assert set(p_a) == {"median_sharpe", "median_net_return_pct"}
    assert np.isfinite(p_a["median_sharpe"])
    assert np.isfinite(p_a["median_net_return_pct"])

    # m(D) == 0 인 경우 빈 유니버스·개별주 매매 0건(130730 스윕만 허용)으로 안전 처리된다.
    zero_long_ds = _build_synthetic_h006_dataset(
        start=PLACEBO_START_DATE, end=PLACEBO_END_DATE, long_count=0
    )
    zero_uni, zero_panel = _build_placebo_inputs(
        zero_long_ds, rebal_in_scope, seed=PLACEBO_SINGLE_SEED
    )
    assert all(zero_uni[d] == [] for d in rebal_in_scope)
    assert zero_panel.empty or bool(zero_panel.isna().all().all())
    zero_bt = run_h006_backtest(
        zero_long_ds.etf_prices,
        zero_long_ds.stock_prices,
        zero_uni,
        zero_panel,
        sorted_days,
        config=build_h006_backtest_config(H006Config(), rebalance_dates=rebal_in_scope),
        regime_scale_by_day=zero_long_ds.regime_scale_by_day,
    )
    assert all(tr.code == DEFAULT_IDLE_SWEEP_ETF for tr in zero_bt.trades)
    zero_placebo_a = run_breadth_matched_placebo(zero_long_ds, seeds=PLACEBO_SEED_PAIR)
    zero_placebo_b = run_breadth_matched_placebo(zero_long_ds, seeds=PLACEBO_SEED_PAIR)
    assert zero_placebo_a == zero_placebo_b
    assert np.isfinite(zero_placebo_a["median_sharpe"])
    assert np.isfinite(zero_placebo_a["median_net_return_pct"])
    assert zero_placebo_a["median_net_return_pct"] <= 0.0
    assert run_breadth_matched_placebo(dataset, seeds=()) == {
        "median_sharpe": 0.0,
        "median_net_return_pct": 0.0,
    }


def _assert_is_report_and_ledger(ledger_path: Path, is_dataset: H006Dataset) -> None:
    """IS 전용 평가 리포트와 1행 원장 기록을 검증한다."""
    is_report = evaluate_h006(is_dataset, ledger_path=ledger_path, allow_oos=False)
    assert is_report.hypothesis_id == DEFAULT_HYPOTHESIS_ID
    assert is_report.executor_mode == ExecutorMode.PAPER_ONLY
    assert is_report.stage1_passed is True
    assert is_report.stage2_passed is False
    assert is_report.holdout_summary is None
    assert "oos_not_evaluated" in is_report.not_tested
    assert "stage2:oos_blocked" in is_report.failure_reasons
    assert is_report.h60_ic_passed is True
    assert is_report.h60_ic >= MIN_H60_IC
    assert is_report.h60_hac_t_stat >= MIN_HAC_T
    assert np.isfinite(is_report.long_h60_ic)
    assert np.isfinite(is_report.long_h60_hac_t_stat)
    assert is_report.summary.sharpe_ratio >= MIN_STAGE1_SHARPE
    assert abs(is_report.summary.max_drawdown_pct) <= MAX_STAGE1_ABS_MDD
    assert is_report.cost_2x_net_return_pct > 0.0
    assert set(is_report.jitter_outputs) == EXPECTED_JITTER_KEYS
    assert len(is_report.jitter_outputs) == EXPECTED_FOUR_JITTERS
    assert is_report.unscaled_summary.total_trades > 0
    assert np.isfinite(is_report.benchmark_net_return_pct)
    assert is_report.n_trials == EXPECTED_ONE_ROW
    assert is_report.ledger_rows_after == EXPECTED_ONE_ROW
    assert count_ledger_trials(ledger_path) == EXPECTED_ONE_ROW


def _assert_aux_long_ic_fallback(tmp_path: Path) -> None:
    """long_score_panel 표본 부족(< 10종목)·빈 컬럼에서도 (0.0, 0.0)을 반환하는지 검증한다."""
    small_long_ds = _with_regime_scale(
        _build_synthetic_h006_dataset(
            start=PLACEBO_START_DATE,
            end=PLACEBO_END_DATE,
            long_count=SMALL_LONG_COUNT,
            noise_std=NOISE_DSR_FAIL_STD,
        ),
        NEUTRAL_REGIME_SCALE,
    )
    fast_cfg = H006Config(block_days=FAST_BLOCK_DAYS, purge_days=FAST_PURGE_DAYS)
    small_report = evaluate_h006(
        small_long_ds,
        ledger_path=tmp_path / "small_long.jsonl",
        config=fast_cfg,
        allow_oos=False,
    )
    assert small_report.long_h60_ic == 0.0
    assert small_report.long_h60_hac_t_stat == 0.0
    assert small_report.h60_ic_passed is True
    assert small_report.unscaled_summary.net_return_pct != small_report.summary.net_return_pct

    empty_long_ds = H006Dataset(
        etf_prices=small_long_ds.etf_prices,
        stock_prices=small_long_ds.stock_prices,
        investable_universe=small_long_ds.investable_universe,
        long_eligible_universe=small_long_ds.long_eligible_universe,
        ic_score_panel=small_long_ds.ic_score_panel,
        long_score_panel=pd.DataFrame(index=small_long_ds.long_score_panel.index),
        rebalance_dates=small_long_ds.rebalance_dates,
        market=small_long_ds.market,
        days=small_long_ds.days,
        regime_scale_by_day=small_long_ds.regime_scale_by_day,
    )
    empty_long_report = evaluate_h006(
        empty_long_ds,
        ledger_path=tmp_path / "empty_long.jsonl",
        config=fast_cfg,
        allow_oos=False,
    )
    assert empty_long_report.long_h60_ic == 0.0
    assert empty_long_report.long_h60_hac_t_stat == 0.0
    assert empty_long_report.h60_ic_passed is True


def test_h006_stage1_pass_stage2_pass_unscaled_aux_ic_and_ledger_monotonic(
    tmp_path: Path,
) -> None:
    """IS/OOS Stage1·Stage2 통과, unscaled/102110 비교, 보조 IC 안전 처리, 원장 단조 증가."""
    dataset = _build_synthetic_h006_dataset(fail_holdout=False)
    is_dataset = _slice_is_dataset(dataset)
    ledger_path = tmp_path / "h006_ledger.jsonl"
    assert count_ledger_trials(ledger_path) == 0

    _assert_is_report_and_ledger(ledger_path, is_dataset)

    full_report = evaluate_h006(dataset, ledger_path=ledger_path, allow_oos=True)
    assert full_report.stage1_passed is True
    assert full_report.stage2_passed is True
    assert full_report.not_tested == ()
    assert full_report.failure_reasons == ()
    assert full_report.holdout_summary is not None
    assert full_report.holdout_summary.net_return_pct > 0.0
    assert full_report.holdout_summary.sharpe_ratio >= MIN_STAGE1_SHARPE
    assert full_report.block_wfo.blocks_evaluated >= MIN_STAGE2_WFO_BLOCKS
    assert full_report.block_wfo.positive_ratio >= MIN_STAGE2_WFO_RATIO
    assert full_report.dsr >= MIN_STAGE2_DSR
    assert full_report.n_trials == EXPECTED_TWO_ROWS
    assert full_report.ledger_rows_after == EXPECTED_TWO_ROWS
    assert count_ledger_trials(ledger_path) == EXPECTED_TWO_ROWS

    # 원장 n_trials 단조 증가(0 -> 1 -> 2) 및 JSON-safe 직렬화를 검증한다.
    lines = ledger_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == EXPECTED_TWO_ROWS
    last_rec = json.loads(lines[-1])
    assert last_rec["arm"] == DEFAULT_ARM
    assert "unscaled_summary" in last_rec
    assert "long_h60_ic" in last_rec
    assert "long_h60_hac_t_stat" in last_rec
    assert len(last_rec["config_fingerprint"]) == EXPECTED_SHA256_LEN
    serialized = json.dumps(full_report.to_dict())
    assert isinstance(serialized, str)
    assert json.loads(serialized)["hypothesis_id"] == DEFAULT_HYPOTHESIS_ID

    _assert_aux_long_ic_fallback(tmp_path)


def test_h006_stage1_individual_gates_and_nan_fail_closed(tmp_path: Path) -> None:
    """Stage 1 개별 게이트 8종 실패, NaN fail-closed, 지문 민감도 및 역전 IC를 검증한다."""
    fp_default = config_fingerprint(asdict(H006Config(top_k=EXPECTED_TOP_K)))
    fp_alt = config_fingerprint(asdict(H006Config(top_k=EXPECTED_ALT_TOP_K)))
    assert len(fp_default) == EXPECTED_SHA256_LEN
    assert fp_default != fp_alt

    cfg = H006Config(min_stage2_wfo_blocks=FAST_MIN_WFO_BLOCKS)
    base_metrics = _make_valid_stage1_metrics()
    assert _collect_stage1_failures(cfg, base_metrics) == ()

    # 개별 게이트 8종이 각각 단독으로 실패를 유발하는지 검증한다.
    assert _collect_stage1_failures(
        cfg,
        _Stage1Metrics(
            h60_ic_passed=False,
            base_summary=base_metrics.base_summary,
            cost_2x_net=base_metrics.cost_2x_net,
            jitter_outputs=base_metrics.jitter_outputs,
            placebo_metrics=base_metrics.placebo_metrics,
            attribution=base_metrics.attribution,
            block_wfo=base_metrics.block_wfo,
        ),
    ) == ("stage1:h60_rank_ic",)

    low_sharpe_summary = BacktestSummary(
        net_return_pct=VALID_POSITIVE_NET,
        cagr_pct=VALID_POSITIVE_NET,
        max_drawdown_pct=VALID_MDD,
        sharpe_ratio=LOW_SHARPE,
        hit_ratio_pct=60.0,
        total_trades=VALID_POSITIVE_TRADES,
        total_profit_krw=1_000_000,
        total_fees_krw=10_000,
        avg_hold_days=60.0,
    )
    assert _collect_stage1_failures(
        cfg,
        _Stage1Metrics(
            h60_ic_passed=True,
            base_summary=low_sharpe_summary,
            cost_2x_net=base_metrics.cost_2x_net,
            jitter_outputs=base_metrics.jitter_outputs,
            placebo_metrics=base_metrics.placebo_metrics,
            attribution=base_metrics.attribution,
            block_wfo=base_metrics.block_wfo,
        ),
    ) == ("stage1:sharpe_below_min",)

    high_mdd_summary = BacktestSummary(
        net_return_pct=VALID_POSITIVE_NET,
        cagr_pct=VALID_POSITIVE_NET,
        max_drawdown_pct=EXCESSIVE_MDD,
        sharpe_ratio=VALID_SHARPE,
        hit_ratio_pct=60.0,
        total_trades=VALID_POSITIVE_TRADES,
        total_profit_krw=1_000_000,
        total_fees_krw=10_000,
        avg_hold_days=60.0,
    )
    assert _collect_stage1_failures(
        cfg,
        _Stage1Metrics(
            h60_ic_passed=True,
            base_summary=high_mdd_summary,
            cost_2x_net=base_metrics.cost_2x_net,
            jitter_outputs=base_metrics.jitter_outputs,
            placebo_metrics=base_metrics.placebo_metrics,
            attribution=base_metrics.attribution,
            block_wfo=base_metrics.block_wfo,
        ),
    ) == ("stage1:mdd_exceeds_limit",)

    assert _collect_stage1_failures(
        cfg,
        _Stage1Metrics(
            h60_ic_passed=True,
            base_summary=base_metrics.base_summary,
            cost_2x_net=0.0,
            jitter_outputs=base_metrics.jitter_outputs,
            placebo_metrics=base_metrics.placebo_metrics,
            attribution=base_metrics.attribution,
            block_wfo=base_metrics.block_wfo,
        ),
    ) == ("stage1:cost_2x_non_positive",)

    incomplete_jitters = {
        key: {"net_return_pct": VALID_POSITIVE_NET, "total_trades": VALID_POSITIVE_TRADES}
        for key in sorted(EXPECTED_JITTER_KEYS)[:-1]
    }
    assert _collect_stage1_failures(
        cfg,
        _Stage1Metrics(
            h60_ic_passed=True,
            base_summary=base_metrics.base_summary,
            cost_2x_net=base_metrics.cost_2x_net,
            jitter_outputs=incomplete_jitters,
            placebo_metrics=base_metrics.placebo_metrics,
            attribution=base_metrics.attribution,
            block_wfo=base_metrics.block_wfo,
        ),
    ) == ("stage1:jitter_failed",)

    assert _collect_stage1_failures(
        cfg,
        _Stage1Metrics(
            h60_ic_passed=True,
            base_summary=base_metrics.base_summary,
            cost_2x_net=base_metrics.cost_2x_net,
            jitter_outputs=base_metrics.jitter_outputs,
            placebo_metrics={
                "median_sharpe": PLACEBO_EQUAL_SHARPE,
                "median_net_return_pct": PLACEBO_LOW_NET,
            },
            attribution=base_metrics.attribution,
            block_wfo=base_metrics.block_wfo,
        ),
    ) == ("stage1:placebo_not_beaten",)

    assert _collect_stage1_failures(
        cfg,
        _Stage1Metrics(
            h60_ic_passed=True,
            base_summary=base_metrics.base_summary,
            cost_2x_net=base_metrics.cost_2x_net,
            jitter_outputs=base_metrics.jitter_outputs,
            placebo_metrics=base_metrics.placebo_metrics,
            attribution={"alpha_annualized": BAD_ALPHA, "alpha_t_stat": LOW_ALPHA_T},
            block_wfo=base_metrics.block_wfo,
        ),
    ) == ("stage1:residual_alpha",)

    assert _collect_stage1_failures(
        cfg,
        _Stage1Metrics(
            h60_ic_passed=True,
            base_summary=base_metrics.base_summary,
            cost_2x_net=base_metrics.cost_2x_net,
            jitter_outputs=base_metrics.jitter_outputs,
            placebo_metrics=base_metrics.placebo_metrics,
            attribution=base_metrics.attribution,
            block_wfo=BlockWfoSummary(
                FAST_MIN_WFO_BLOCKS, 1, LOW_WFO_POS_RATIO, 0.2, VALID_MDD, (0.2,)
            ),
        ),
    ) == ("stage1:block_wfo",)

    # NaN 전파 시 8개 게이트 모두 fail-closed 로 차단되어야 한다.
    nan_summary = BacktestSummary(
        net_return_pct=float("nan"),
        cagr_pct=0.0,
        max_drawdown_pct=float("nan"),
        sharpe_ratio=float("nan"),
        hit_ratio_pct=0.0,
        total_trades=0,
        total_profit_krw=0,
        total_fees_krw=0,
        avg_hold_days=0.0,
    )
    nan_fails = _collect_stage1_failures(
        cfg,
        _Stage1Metrics(
            h60_ic_passed=False,
            base_summary=nan_summary,
            cost_2x_net=float("nan"),
            jitter_outputs={"k12_b25_tv10": {"net_return_pct": float("nan"), "total_trades": 0}},
            placebo_metrics={"median_sharpe": 0.0, "median_net_return_pct": 0.0},
            attribution={"alpha_annualized": float("nan"), "alpha_t_stat": float("nan")},
            block_wfo=BlockWfoSummary(1, 0, float("nan"), 0.0, 0.0, (float("nan"),)),
        ),
    )
    assert len(nan_fails) == EIGHT_STAGE1_FAILURES
    assert set(nan_fails) == ALL_STAGE1_FAIL_CODES

    # 실제 데이터셋에서 IC 부호 반전 시 G1 IC 게이트가 end-to-end 로 실패해야 한다.
    inverted_ds = _slice_is_dataset(_with_inverted_scores(_build_synthetic_h006_dataset()))
    inv_report = evaluate_h006(
        inverted_ds,
        ledger_path=tmp_path / "inv.jsonl",
        allow_oos=False,
    )
    assert inv_report.h60_ic < 0.0
    assert inv_report.h60_ic_passed is False
    assert inv_report.stage1_passed is False
    assert "stage1:h60_rank_ic" in inv_report.failure_reasons


def test_h006_oos_guard_empty_days_stage2_failures_and_tz_aware_market(
    tmp_path: Path,
) -> None:
    """빈 거래일·OOS 가드(원장 0행), Stage 2 실패(DSR/홀드아웃/WFO), tz-aware 시장을 검증한다."""
    fast_cfg = H006Config(
        holdout_start=HOLDOUT_START_DATE,
        block_days=FAST_BLOCK_DAYS,
        purge_days=FAST_PURGE_DAYS,
        min_stage2_wfo_blocks=FAST_MIN_WFO_BLOCKS,
    )
    ho_fail_dataset = _build_synthetic_h006_dataset(
        start=FAIL_HO_START_DATE, end=FAIL_HO_END_DATE, fail_holdout=True
    )

    empty_ledger = tmp_path / "empty.jsonl"
    empty_dataset = H006Dataset(
        etf_prices=ho_fail_dataset.etf_prices,
        stock_prices=ho_fail_dataset.stock_prices,
        investable_universe=ho_fail_dataset.investable_universe,
        long_eligible_universe=ho_fail_dataset.long_eligible_universe,
        ic_score_panel=ho_fail_dataset.ic_score_panel,
        long_score_panel=ho_fail_dataset.long_score_panel,
        rebalance_dates=ho_fail_dataset.rebalance_dates,
        market=ho_fail_dataset.market,
        days=(),
        regime_scale_by_day=ho_fail_dataset.regime_scale_by_day,
    )
    with pytest.raises(ValueError, match="empty"):
        evaluate_h006(empty_dataset, ledger_path=empty_ledger, config=fast_cfg, allow_oos=False)
    assert not empty_ledger.exists()

    guard_ledger = tmp_path / "guard.jsonl"
    with pytest.raises(ValueError, match="allow_oos"):
        evaluate_h006(ho_fail_dataset, ledger_path=guard_ledger, config=fast_cfg, allow_oos=False)
    assert not guard_ledger.exists()

    ho_report = evaluate_h006(
        ho_fail_dataset, ledger_path=tmp_path / "ho.jsonl", config=fast_cfg, allow_oos=True
    )
    assert ho_report.stage1_passed is True
    assert ho_report.stage2_passed is False
    assert ho_report.holdout_summary is not None
    assert ho_report.holdout_summary.net_return_pct <= 0.0
    assert "stage2:holdout_failed" in ho_report.failure_reasons

    # 고노이즈 + 5,000회 사전 시행 -> Stage 1 통과, DSR < 0.95 실패
    dsr_ledger = tmp_path / "dsr.jsonl"
    dsr_ledger.write_text(
        "\n".join(
            json.dumps({"trial": i, "config_fingerprint": f"fp_{i}"})
            for i in range(PRIOR_TRIALS_DSR_FAIL)
        )
        + "\n",
        encoding="utf-8",
    )
    dsr_dataset = _build_synthetic_h006_dataset(
        start=FAIL_HO_START_DATE, end=FAIL_HO_END_DATE, noise_std=NOISE_DSR_FAIL_STD
    )
    dsr_report = evaluate_h006(dsr_dataset, ledger_path=dsr_ledger, config=fast_cfg, allow_oos=True)
    assert dsr_report.stage1_passed is True
    assert dsr_report.stage2_passed is False
    assert dsr_report.dsr < MIN_STAGE2_DSR
    assert "stage2:dsr_below_095" in dsr_report.failure_reasons

    nan_summary = BacktestSummary(
        net_return_pct=float("nan"),
        cagr_pct=0.0,
        max_drawdown_pct=float("nan"),
        sharpe_ratio=float("nan"),
        hit_ratio_pct=0.0,
        total_trades=0,
        total_profit_krw=0,
        total_fees_krw=0,
        avg_hold_days=0.0,
    )
    s2_fails = _collect_stage2_failures(
        fast_cfg,
        _Stage2Inputs(
            stage1_passed=False,
            allow_oos=True,
            not_tested=(),
            dsr=float("nan"),
            block_wfo=BlockWfoSummary(
                FAST_MIN_WFO_BLOCKS, 3, VALID_WFO_POS_RATIO, 1.0, VALID_MDD, (1.0,)
            ),
            holdout_summary=nan_summary,
        ),
    )
    assert set(s2_fails) == {
        "stage2:stage1_failed",
        "stage2:dsr_below_095",
        "stage2:holdout_failed",
    }

    s2_missing = _collect_stage2_failures(
        fast_cfg,
        _Stage2Inputs(
            stage1_passed=True,
            allow_oos=True,
            not_tested=("oos_not_evaluated",),
            dsr=VALID_DSR,
            block_wfo=BlockWfoSummary(INSUFFICIENT_WFO_BLOCKS, 3, 1.0, 1.0, VALID_MDD, (1.0,)),
            holdout_summary=None,
        ),
    )
    assert set(s2_missing) == {
        "stage2:not_tested",
        "stage2:block_wfo",
        "stage2:holdout_empty",
    }

    ds = _build_synthetic_h006_dataset(start=PLACEBO_START_DATE, end=PLACEBO_END_DATE)
    tz_mkt = ds.market.rename(columns={"close": "Close", "open": "Open"}).copy()
    tz_mkt.index = pd.DatetimeIndex(tz_mkt.index).tz_localize("Asia/Seoul")
    tz_report = evaluate_h006(
        H006Dataset(
            etf_prices=ds.etf_prices,
            stock_prices=ds.stock_prices,
            investable_universe=ds.investable_universe,
            long_eligible_universe=ds.long_eligible_universe,
            ic_score_panel=ds.ic_score_panel,
            long_score_panel=ds.long_score_panel,
            rebalance_dates=ds.rebalance_dates,
            market=tz_mkt,
            days=ds.days,
            regime_scale_by_day=ds.regime_scale_by_day,
        ),
        ledger_path=tmp_path / "tz.jsonl",
        config=H006Config(block_days=FAST_BLOCK_DAYS, purge_days=FAST_PURGE_DAYS),
        allow_oos=False,
    )
    assert tz_report.residual_attribution.get("alpha_annualized") is not None
    assert np.isfinite(tz_report.benchmark_net_return_pct)


def test_h006_ic_price_column_normalization_uppercase_and_dual_case(tmp_path: Path) -> None:
    """대문자(OPEN/CLOSE)·이중 케이스(close+Close) OHLC 컬럼의 IC 정규화를 검증한다."""
    base_ds = _build_synthetic_h006_dataset(start=PLACEBO_START_DATE, end=PLACEBO_END_DATE)
    sample_code = sorted(base_ds.stock_prices)[0]
    sample_df = base_ds.stock_prices[sample_code]

    # 1) 전부 대문자(OPEN/HIGH/LOW/CLOSE/VOLUME)인 경우 소문자 정규화 확인
    upper_df = sample_df.rename(columns=str.upper)
    norm_upper = _normalize_ic_price_frame(upper_df)
    assert {"open", "high", "low", "close", "volume"}.issubset(norm_upper.columns)
    assert norm_upper.columns.is_unique

    # 2) close + Close 이중 컬럼 존재 시 중복 "close" 생성 차단 및 기존 소문자 값 보존
    dual_df = sample_df.copy()
    dual_df["Close"] = dual_df["close"] * HIGH_BAND
    dual_df["Open"] = dual_df["open"] * LOW_BAND
    norm_dual = _normalize_ic_price_frame(dual_df)
    assert norm_dual.columns.is_unique
    assert (norm_dual.columns == "close").sum() == 1
    assert (norm_dual.columns == "open").sum() == 1
    assert norm_dual["close"].equals(sample_df["close"])

    # 3) CLOSE + Close 동시 존재(소문자 미존재) 시 첫 번째만 소문자화되어 중복 없음
    upper_title_df = sample_df.rename(columns={"open": "OPEN", "close": "CLOSE"}).copy()
    upper_title_df["Close"] = sample_df["close"]
    upper_title_df["Open"] = sample_df["open"]
    norm_ut = _normalize_ic_price_frame(upper_title_df)
    assert norm_ut.columns.is_unique
    assert (norm_ut.columns == "close").sum() == 1
    assert (norm_ut.columns == "open").sum() == 1

    # 4) 대문자(OPEN/CLOSE)와 이중(close+Close)이 섞인 stock_prices로 IC·전체 하네스를 검증한다.
    sorted_days = sorted(base_ds.days)
    rebal_in_scope = [
        d for d in sorted(set(base_ds.rebalance_dates)) if sorted_days[0] <= d < sorted_days[-1]
    ]
    cfg = H006Config(block_days=FAST_BLOCK_DAYS, purge_days=FAST_PURGE_DAYS)
    baseline_ic, baseline_t, baseline_ok = _evaluate_panel_h60_ic(
        base_ds.ic_score_panel,
        base_ds.stock_prices,
        cfg,
        rebal_in_scope,
        sorted_days[-1],
        factor_name="h006_flow_lowvol",
    )
    assert baseline_ok is True

    mixed_prices: dict[str, pd.DataFrame] = {}
    for pos, (code, df) in enumerate(sorted(base_ds.stock_prices.items())):
        if pos % 2 == 0:
            mixed_prices[code] = df.rename(columns=str.upper)
        else:
            dual_copy = df.copy()
            dual_copy["Close"] = dual_copy["close"] * HIGH_BAND
            dual_copy["Open"] = dual_copy["open"] * LOW_BAND
            mixed_prices[code] = dual_copy

    mixed_ic, mixed_t, mixed_ok = _evaluate_panel_h60_ic(
        base_ds.ic_score_panel,
        mixed_prices,
        cfg,
        rebal_in_scope,
        sorted_days[-1],
        factor_name="h006_flow_lowvol",
    )
    assert mixed_ok is True
    assert mixed_ic == pytest.approx(baseline_ic)
    assert mixed_t == pytest.approx(baseline_t)

    mixed_report = evaluate_h006(
        H006Dataset(
            etf_prices=base_ds.etf_prices,
            stock_prices=mixed_prices,
            investable_universe=base_ds.investable_universe,
            long_eligible_universe=base_ds.long_eligible_universe,
            ic_score_panel=base_ds.ic_score_panel,
            long_score_panel=base_ds.long_score_panel,
            rebalance_dates=base_ds.rebalance_dates,
            market=base_ds.market,
            days=base_ds.days,
            regime_scale_by_day=base_ds.regime_scale_by_day,
        ),
        ledger_path=tmp_path / "mixed_cols.jsonl",
        config=cfg,
        allow_oos=False,
    )
    assert mixed_report.h60_ic_passed is True
    assert mixed_report.h60_ic == pytest.approx(baseline_ic)
