"""H-002 Stage 1 / Stage 2 검증 하네스 단위·통합 테스트."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.backtest.summary import BacktestSummary
from src.research.allocator_validation import ExecutorMode, config_fingerprint
from src.research.h002_validation import (
    BASE_COMMISSION_RATE,
    BASE_SLIPPAGE_RATE,
    H002Config,
    H002Dataset,
    _collect_stage1_failures,
    _collect_stage2_failures,
    _Stage1Metrics,
    _Stage2Inputs,
    build_h002_backtest_config,
    evaluate_h002,
    run_rank_shuffled_placebo,
    shuffle_panel_cross_section,
)
from src.research.validation_v2 import BlockWfoSummary
from src.rule_engine.factor_library import panel_h002_flow_persistence

IS_START_DATE = date(2021, 11, 1)
FULL_END_DATE = date(2025, 12, 31)
FAST_START_DATE = date(2023, 5, 1)
FAST_END_DATE = date(2024, 8, 30)
FAIL_HO_START_DATE = date(2022, 9, 1)
FAIL_HO_END_DATE = date(2024, 3, 15)
PLACEBO_START_DATE = date(2023, 9, 1)
PLACEBO_END_DATE = date(2023, 12, 29)
HOLDOUT_START_DATE = date(2024, 1, 1)
WARMUP_EXTRA_DAYS = 25
NAN_MASK_SLICE_DAYS = 10
FAST_BLOCK_DAYS = 35
FAST_PURGE_DAYS = 2
FAST_MIN_WFO_BLOCKS = 4

STOCK_COUNT = 12
TOP_SIGNAL_COUNT = 5
PLACEBO_SEED_PAIR = (7, 17)
PLACEBO_SINGLE_SEED = 7
MIN_H20_IC = 0.02
MIN_HAC_T = 2.0
MIN_STAGE1_SHARPE = 0.50
MAX_STAGE1_ABS_MDD = 25.0
MIN_STAGE2_WFO_RATIO = 0.625
MIN_STAGE2_WFO_BLOCKS = 8
MIN_STAGE2_DSR = 0.95
EXPECTED_FOUR_JITTERS = 4
EXPECTED_JITTER_KEYS = frozenset({"k4_b12", "k6_b12", "k5_b10", "k5_b15"})
EXPECTED_ONE_ROW = 1
EXPECTED_TWO_ROWS = 2
EXPECTED_SHA256_LEN = 64
COST_2X_MULTIPLIER = 2.0
PRIOR_TRIALS_FOR_DSR_FAIL = 100

BASE_PRICE_KRW = 50_000.0
SAFE_HAVEN_PRICE_KRW = 100_000.0
DAILY_SHARE_VOLUME = 1_200_000.0
SAFE_HAVEN_VOLUME = 5_000_000.0
HIGH_BAND = 1.005
LOW_BAND = 0.995
OPEN_MID_WEIGHT = 0.5
INST_FLOW_RATIO = 0.8
RANK_DECAY_TOP = 0.00005
RANK_DECAY_LAGGARD = 0.00003
BASE_MARKET_DRIFT = 0.0001
STRONG_ALPHA_DRIFT = 0.0020
WEAK_LAGGARD_DRIFT = -0.0002
FAIL_HOLDOUT_DRIFT = -0.0005
NOISE_SCALE = 0.0015
SINE_BASE_DRIFT = 0.0002
SINE_WAVE_AMP = 0.020
SINE_PERIOD_DAYS = 12.0
SINE_IDIO_SCALE = 0.0003
SINE_ALPHA_TOP = 0.0008
SINE_ALPHA_LAGGARD = -0.0006
SINE_RANK_DECAY = 0.00002
FLOW_BASE_UNIT = 100.0
FLOW_STEP_UNIT = 50.0


def _synthetic_codes() -> list[str]:
    """합성 12종목(6자리 보통주) 코드를 생성한다."""
    return [f"000{idx:02d}0" for idx in range(1, STOCK_COUNT + 1)]


def _build_synthetic_dataset(
    *,
    start: date = IS_START_DATE,
    end: date = FULL_END_DATE,
    fail_holdout: bool = False,
) -> H002Dataset:
    """IS·OOS 구간이 모두 포함된 12종목·130730 합성 데이터셋을 구성한다."""
    idx = pd.bdate_range(start, end)
    days = [ts.date() for ts in idx]
    n_days = len(days)
    rng = np.random.default_rng(PLACEBO_SINGLE_SEED)

    etf_close = np.full(n_days, SAFE_HAVEN_PRICE_KRW, dtype=float)
    etf_frame = pd.DataFrame(
        {
            "open": etf_close,
            "high": etf_close,
            "low": etf_close,
            "close": etf_close,
            "volume": np.full(n_days, SAFE_HAVEN_VOLUME, dtype=float),
        },
        index=idx,
    )
    etf_prices = {"130730": etf_frame}

    mkt_noise = rng.normal(0.0, NOISE_SCALE, size=n_days)
    mkt_ret = BASE_MARKET_DRIFT + mkt_noise
    mkt_close = BASE_PRICE_KRW * np.cumprod(1.0 + mkt_ret)
    market_frame = pd.DataFrame(
        {
            "open": mkt_close,
            "high": mkt_close * HIGH_BAND,
            "low": mkt_close * LOW_BAND,
            "close": mkt_close,
            "volume": np.full(n_days, DAILY_SHARE_VOLUME, dtype=float),
        },
        index=idx,
    )

    codes = _synthetic_codes()
    stock_prices: dict[str, pd.DataFrame] = {}
    flows: dict[str, pd.DataFrame] = {}
    is_holdout_mask = np.array([d >= HOLDOUT_START_DATE for d in days], dtype=bool)

    for rank_idx, code in enumerate(codes):
        stock_noise = rng.normal(0.0, NOISE_SCALE, size=n_days)
        is_top = rank_idx < TOP_SIGNAL_COUNT
        # 종목 순위에 따라 기대수익률을 단조 배치해 H20 Rank IC 및 초과수익을 검증한다.
        base_drift = (
            STRONG_ALPHA_DRIFT - rank_idx * RANK_DECAY_TOP
            if is_top
            else WEAK_LAGGARD_DRIFT - (rank_idx - TOP_SIGNAL_COUNT) * RANK_DECAY_LAGGARD
        )
        drifts = np.full(n_days, base_drift, dtype=float)
        if fail_holdout and is_top:
            drifts[is_holdout_mask] = FAIL_HOLDOUT_DRIFT

        rets = drifts + stock_noise
        close = BASE_PRICE_KRW * np.cumprod(1.0 + rets)
        open_px = close / (1.0 + rets * OPEN_MID_WEIGHT)
        stock_prices[code] = pd.DataFrame(
            {
                "open": open_px,
                "high": np.maximum(open_px, close) * HIGH_BAND,
                "low": np.minimum(open_px, close) * LOW_BAND,
                "close": close,
                "volume": np.full(n_days, DAILY_SHARE_VOLUME, dtype=float),
            },
            index=idx,
        )

        # 주가 상승 시 거래대금 대비 수급 비율이 일정하도록 종가 비례 수급을 생성한다.
        flow_level = FLOW_BASE_UNIT + (STOCK_COUNT - rank_idx) * FLOW_STEP_UNIT
        scaled_flow = flow_level * (close / BASE_PRICE_KRW)
        flows[code] = pd.DataFrame(
            {
                "foreign_net": scaled_flow,
                "inst_net": scaled_flow * INST_FLOW_RATIO,
            },
            index=idx,
        )

    factor_panel = panel_h002_flow_persistence(stock_prices, days, flows)
    universe = {d: list(codes) for d in days}
    exposure = dict.fromkeys(days, 1.0)

    return H002Dataset(
        etf_prices=etf_prices,
        stock_prices=stock_prices,
        stock_universe=universe,
        factor_panel=factor_panel,
        market=market_frame,
        days=days,
        regime_exposure=exposure,
    )


def _build_sine_borderline_dataset() -> H002Dataset:
    """결정적 사인파 시장 변동성으로 Stage 1은 통과하고 DSR만 낮춘 데이터셋을 만든다."""
    idx = pd.bdate_range(FAST_START_DATE, FAST_END_DATE)
    days = [ts.date() for ts in idx]
    n_days = len(days)
    t_arr = np.arange(n_days, dtype=float)
    rng = np.random.default_rng(PLACEBO_SEED_PAIR[1])

    etf_close = np.full(n_days, SAFE_HAVEN_PRICE_KRW, dtype=float)
    etf_frame = pd.DataFrame(
        {
            "open": etf_close,
            "high": etf_close,
            "low": etf_close,
            "close": etf_close,
            "volume": np.full(n_days, SAFE_HAVEN_VOLUME, dtype=float),
        },
        index=idx,
    )
    etf_prices = {"130730": etf_frame}

    # 주기적 시장 파동은 잔여 알파·횡단면 IC를 유지하면서 총 Sharpe만 ~1.0 수준으로 낮춘다.
    common_mkt_ret = SINE_BASE_DRIFT + SINE_WAVE_AMP * np.sin(
        2.0 * np.pi * t_arr / SINE_PERIOD_DAYS
    )
    mkt_close = BASE_PRICE_KRW * np.cumprod(1.0 + common_mkt_ret)
    market_frame = pd.DataFrame(
        {
            "open": mkt_close,
            "high": mkt_close * HIGH_BAND,
            "low": mkt_close * LOW_BAND,
            "close": mkt_close,
            "volume": np.full(n_days, DAILY_SHARE_VOLUME, dtype=float),
        },
        index=idx,
    )

    codes = _synthetic_codes()
    stock_prices: dict[str, pd.DataFrame] = {}
    flows: dict[str, pd.DataFrame] = {}
    for rank_idx, code in enumerate(codes):
        is_top = rank_idx < TOP_SIGNAL_COUNT
        alpha_spread = (
            SINE_ALPHA_TOP - rank_idx * SINE_RANK_DECAY
            if is_top
            else SINE_ALPHA_LAGGARD - (rank_idx - TOP_SIGNAL_COUNT) * SINE_RANK_DECAY
        )
        idio = rng.normal(0.0, SINE_IDIO_SCALE, size=n_days)
        rets = common_mkt_ret + alpha_spread + idio
        close = BASE_PRICE_KRW * np.cumprod(1.0 + rets)
        open_px = close / (1.0 + rets * OPEN_MID_WEIGHT)
        stock_prices[code] = pd.DataFrame(
            {
                "open": open_px,
                "high": np.maximum(open_px, close) * HIGH_BAND,
                "low": np.minimum(open_px, close) * LOW_BAND,
                "close": close,
                "volume": np.full(n_days, DAILY_SHARE_VOLUME, dtype=float),
            },
            index=idx,
        )
        flow_level = FLOW_BASE_UNIT + (STOCK_COUNT - rank_idx) * FLOW_STEP_UNIT
        scaled_flow = flow_level * (close / BASE_PRICE_KRW)
        flows[code] = pd.DataFrame(
            {
                "foreign_net": scaled_flow,
                "inst_net": scaled_flow * INST_FLOW_RATIO,
            },
            index=idx,
        )

    return H002Dataset(
        etf_prices=etf_prices,
        stock_prices=stock_prices,
        stock_universe={d: list(codes) for d in days},
        factor_panel=panel_h002_flow_persistence(stock_prices, days, flows),
        market=market_frame,
        days=days,
        regime_exposure=dict.fromkeys(days, 1.0),
    )


def test_rank_shuffled_placebo_is_deterministic_and_preserves_mask() -> None:
    """순위 셔플 플라시보는 시드별로 결정적이며 NaN 마스크와 중앙 딕셔너리 계약를 지킨다."""
    dataset = _build_synthetic_dataset(start=PLACEBO_START_DATE, end=PLACEBO_END_DATE)
    panel = dataset.factor_panel.copy()
    codes = _synthetic_codes()
    # 마지막 종목 일부 구간을 결측으로 만들어 마스크 보존을 직접 검증한다.
    end_pos = WARMUP_EXTRA_DAYS + NAN_MASK_SLICE_DAYS
    col_pos = panel.columns.get_loc(codes[-1])
    panel.iloc[WARMUP_EXTRA_DAYS:end_pos, col_pos] = np.nan

    shuffled_a = shuffle_panel_cross_section(panel, seed=PLACEBO_SINGLE_SEED)
    shuffled_b = shuffle_panel_cross_section(panel, seed=PLACEBO_SINGLE_SEED)
    assert shuffled_a.equals(shuffled_b)
    assert shuffled_a.notna().equals(panel.notna())

    # 각 일자 유효 종목 점수의 멀티셋이 보존되는지 검증한다.
    sample_ts = pd.Timestamp(dataset.days[WARMUP_EXTRA_DAYS])
    orig_vals = sorted(float(v) for v in panel.loc[sample_ts].dropna())
    shuf_vals = sorted(float(v) for v in shuffled_a.loc[sample_ts].dropna())
    assert orig_vals == shuf_vals

    placebo_a = run_rank_shuffled_placebo(dataset, seeds=PLACEBO_SEED_PAIR)
    placebo_b = run_rank_shuffled_placebo(dataset, seeds=PLACEBO_SEED_PAIR)
    assert placebo_a == placebo_b
    assert set(placebo_a) == {"median_sharpe", "median_net_return_pct"}


def _assert_h002_config_defaults() -> None:
    """동결 H-002 백테스트 기본 설정 및 2x 비용 배율 설정을 검증한다."""
    cfg = build_h002_backtest_config(H002Config())
    assert cfg.satellite_weight_scheme == "equal"
    assert cfg.sell_tax_multiplier == pytest.approx(1.0)
    assert cfg.core_config.risk_etfs == ("130730",)
    assert cfg.core_config.safe_haven_etfs == ("130730",)

    cfg_2x = build_h002_backtest_config(H002Config(), cost_multiplier=COST_2X_MULTIPLIER)
    assert cfg_2x.cost.commission_rate == pytest.approx(
        BASE_COMMISSION_RATE * COST_2X_MULTIPLIER
    )
    assert cfg_2x.cost.slippage_rate == pytest.approx(
        BASE_SLIPPAGE_RATE * COST_2X_MULTIPLIER
    )
    assert cfg_2x.sell_tax_multiplier == pytest.approx(COST_2X_MULTIPLIER)


def test_evaluate_h002_enforces_stage1_stage2_gates_and_appends_single_ledger_row(
    tmp_path: Path,
) -> None:
    """동결 설정(equal·2x 비용·지터 4종), IS 전용 차단, OOS 통과, 원장 1줄 추가를 검증한다."""
    _assert_h002_config_defaults()
    dataset = _build_synthetic_dataset(fail_holdout=False)
    is_days = [d for d in dataset.days if d < HOLDOUT_START_DATE]
    is_idx = pd.DatetimeIndex(is_days)
    is_dataset = H002Dataset(
        etf_prices=dataset.etf_prices,
        stock_prices=dataset.stock_prices,
        stock_universe={d: dataset.stock_universe[d] for d in is_days},
        factor_panel=dataset.factor_panel.loc[is_idx],
        market=dataset.market.loc[is_idx],
        days=is_days,
        regime_exposure=dict.fromkeys(is_days, 1.0),
    )

    ledger_path = tmp_path / "ledger.jsonl"

    # allow_oos=False이면 Stage 1만 통과하고 Stage 2는 차단되어야 한다.
    is_report = evaluate_h002(is_dataset, ledger_path=ledger_path, allow_oos=False)
    assert is_report.hypothesis_id == "H-002"
    assert is_report.executor_mode == ExecutorMode.PAPER_ONLY
    assert is_report.stage1_passed is True
    assert is_report.stage2_passed is False
    assert "oos_not_evaluated" in is_report.not_tested
    assert is_report.holdout_summary is None
    assert is_report.h20_ic_passed is True
    assert is_report.h20_ic >= MIN_H20_IC
    assert is_report.h20_hac_t_stat >= MIN_HAC_T
    assert is_report.summary.sharpe_ratio >= MIN_STAGE1_SHARPE
    assert abs(is_report.summary.max_drawdown_pct) <= MAX_STAGE1_ABS_MDD
    assert is_report.cost_2x_net_return_pct > 0.0
    assert set(is_report.jitter_outputs) == EXPECTED_JITTER_KEYS
    assert len(is_report.jitter_outputs) == EXPECTED_FOUR_JITTERS
    assert all(
        int(entry["total_trades"]) > 0 and float(entry["net_return_pct"]) > 0.0
        for entry in is_report.jitter_outputs.values()
    )
    assert is_report.n_trials == EXPECTED_ONE_ROW
    is_lines = ledger_path.read_text(encoding="utf-8").splitlines()
    assert len(is_lines) == EXPECTED_ONE_ROW
    is_rec = json.loads(is_lines[-1])
    assert "oos_not_evaluated" in is_rec["not_tested"]
    assert "stage2:oos_blocked" not in is_rec["measured_failures"]

    # allow_oos=True이면 Stage 1 + Stage 2(블록 WFO, DSR, 홀드아웃 단독) 모두 통과해야 한다.
    full_report = evaluate_h002(dataset, ledger_path=ledger_path, allow_oos=True)
    assert full_report.stage1_passed is True
    assert full_report.stage2_passed is True
    assert full_report.not_tested == ()
    assert full_report.holdout_summary is not None
    assert full_report.holdout_summary.net_return_pct > 0.0
    assert full_report.holdout_summary.sharpe_ratio >= MIN_STAGE1_SHARPE
    assert full_report.block_wfo.blocks_evaluated >= MIN_STAGE2_WFO_BLOCKS
    assert full_report.block_wfo.positive_ratio >= MIN_STAGE2_WFO_RATIO
    assert full_report.dsr >= MIN_STAGE2_DSR
    assert full_report.n_trials == EXPECTED_TWO_ROWS
    assert full_report.ledger_rows_after == EXPECTED_TWO_ROWS

    lines = ledger_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == EXPECTED_TWO_ROWS
    rec = json.loads(lines[-1])
    assert len(rec["config_fingerprint"]) == EXPECTED_SHA256_LEN


def test_evaluate_h002_fails_stage2_when_holdout_negative_or_dsr_below_095(
    tmp_path: Path,
) -> None:
    """IS(Stage 1)는 통과하더라도 홀드아웃 음수 또는 DSR<0.95이면 Stage 2가 실패해야 한다."""
    fast_cfg = H002Config(
        holdout_start=HOLDOUT_START_DATE,
        block_days=FAST_BLOCK_DAYS,
        purge_days=FAST_PURGE_DAYS,
        min_stage2_wfo_blocks=FAST_MIN_WFO_BLOCKS,
    )

    # 케이스 1: 홀드아웃(2024+) 구간만 음수 성과로 역전
    fail_ho_dataset = _build_synthetic_dataset(
        start=FAIL_HO_START_DATE, end=FAIL_HO_END_DATE, fail_holdout=True
    )
    ledger_ho = tmp_path / "ledger_holdout.jsonl"
    report_ho = evaluate_h002(
        fail_ho_dataset, ledger_path=ledger_ho, config=fast_cfg, allow_oos=True
    )
    assert report_ho.stage1_passed is True
    assert report_ho.stage2_passed is False
    assert report_ho.holdout_summary is not None
    assert report_ho.holdout_summary.net_return_pct <= 0.0
    assert report_ho.failure_reasons == ("stage2:holdout_failed",)

    # 케이스 2: 결정적 사인파 시장 변동성 + 누적 시도로 Stage 1은 통과하되 DSR < 0.95 실패
    sine_dataset = _build_sine_borderline_dataset()
    ledger_dsr = tmp_path / "ledger_dsr.jsonl"
    prior_lines = [
        json.dumps({"trial": idx, "config_fingerprint": f"fp_{idx}"})
        for idx in range(PRIOR_TRIALS_FOR_DSR_FAIL)
    ]
    ledger_dsr.write_text("\n".join(prior_lines) + "\n", encoding="utf-8")

    report_dsr = evaluate_h002(
        sine_dataset, ledger_path=ledger_dsr, config=fast_cfg, allow_oos=True
    )
    assert report_dsr.stage1_passed is True
    assert report_dsr.stage2_passed is False
    assert report_dsr.dsr < MIN_STAGE2_DSR
    assert report_dsr.failure_reasons == ("stage2:dsr_below_095",)


def test_evaluate_h002_blocks_holdout_without_allow_oos_and_hashes_spec9(
    tmp_path: Path,
) -> None:
    """직접 호출에서도 allow_oos=False + 홀드아웃 일자 차단을 강제하고 Spec §9 해시를 반영한다."""
    base_cfg = H002Config()
    altered_cfg = H002Config(
        universe_top_n=200,
        min_adtv20=5_000_000_000.0,
        pit_require_known=False,
        pit_max_debt_ratio=150.0,
        regime_ma_window=120,
        limit_up_mode="close",
    )
    assert config_fingerprint(
        {"universe_top_n": base_cfg.universe_top_n, "limit_up_mode": base_cfg.limit_up_mode}
    ) != config_fingerprint(
        {
            "universe_top_n": altered_cfg.universe_top_n,
            "limit_up_mode": altered_cfg.limit_up_mode,
        }
    )

    dataset = _build_synthetic_dataset(start=FAIL_HO_START_DATE, end=FAIL_HO_END_DATE)
    with pytest.raises(ValueError, match="allow_oos"):
        evaluate_h002(dataset, ledger_path=tmp_path / "blocked.jsonl", allow_oos=False)


def test_stage1_stage2_gates_fail_closed_on_nan_and_cover_every_gate() -> None:
    """NaN 지표가 게이트를 우회하지 않으며 Stage 1·Stage 2 개별 실패 사유를 누락 없이 포착한다."""
    cfg = H002Config(min_stage2_wfo_blocks=FAST_MIN_WFO_BLOCKS)
    good_summary = BacktestSummary(
        net_return_pct=20.0,
        cagr_pct=10.0,
        max_drawdown_pct=-5.0,
        sharpe_ratio=1.2,
        hit_ratio_pct=60.0,
        total_trades=10,
        total_profit_krw=10_000_000,
        total_fees_krw=100_000,
        avg_hold_days=20.0,
    )
    good_wfo = BlockWfoSummary(
        blocks_evaluated=4,
        positive_blocks=3,
        positive_ratio=0.75,
        mean_block_sharpe=1.0,
        worst_block_mdd_pct=-5.0,
        block_sharpes=(1.0, 1.0, 1.0, -0.5),
    )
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
    nan_metrics = _Stage1Metrics(
        h20_ic_passed=False,
        base_summary=nan_summary,
        cost_2x_net=float("nan"),
        jitter_outputs={"k4_b12": {"net_return_pct": float("nan"), "total_trades": 0}},
        placebo_metrics={"median_sharpe": 0.0, "median_net_return_pct": 0.0},
        attribution={"alpha_annualized": float("nan"), "alpha_t_stat": float("nan")},
        block_wfo=BlockWfoSummary(1, 0, float("nan"), 0.0, 0.0, (float("nan"),)),
    )
    s1_fails = _collect_stage1_failures(cfg, nan_metrics)
    assert set(s1_fails) == {
        "stage1:h20_rank_ic",
        "stage1:sharpe_below_min",
        "stage1:mdd_exceeds_limit",
        "stage1:cost_2x_non_positive",
        "stage1:jitter_failed",
        "stage1:placebo_not_beaten",
        "stage1:residual_alpha",
        "stage1:block_wfo",
    }

    s2_nan_fails = _collect_stage2_failures(
        cfg,
        _Stage2Inputs(
            stage1_passed=False,
            allow_oos=True,
            not_tested=(),
            dsr=float("nan"),
            block_wfo=good_wfo,
            holdout_summary=nan_summary,
        ),
    )
    assert set(s2_nan_fails) == {
        "stage2:stage1_failed",
        "stage2:dsr_below_095",
        "stage2:holdout_failed",
    }

    # 경계 확인: 정상 요약은 실패 0건을 반환한다.
    pass_metrics = _Stage1Metrics(
        h20_ic_passed=True,
        base_summary=good_summary,
        cost_2x_net=12.0,
        jitter_outputs={"k4_b12": {"net_return_pct": 10.0, "total_trades": 5}},
        placebo_metrics={"median_sharpe": 0.4, "median_net_return_pct": 5.0},
        attribution={"alpha_annualized": 0.1, "alpha_t_stat": 3.0},
        block_wfo=good_wfo,
    )
    assert _collect_stage1_failures(cfg, pass_metrics) == ()


def test_evaluate_h002_handles_tz_aware_and_capitalized_close_market(
    tmp_path: Path,
) -> None:
    """tz-aware 시장 지수 인덱스와 대문자 Close 컬럼에서도 잔여 알파가 정상 산출된다."""
    dataset = _build_synthetic_dataset(start=PLACEBO_START_DATE, end=PLACEBO_END_DATE)
    tz_market = dataset.market.rename(columns={"close": "Close"}).copy()
    tz_market.index = pd.DatetimeIndex(tz_market.index).tz_localize("Asia/Seoul")
    tz_dataset = H002Dataset(
        etf_prices=dataset.etf_prices,
        stock_prices=dataset.stock_prices,
        stock_universe=dataset.stock_universe,
        factor_panel=dataset.factor_panel,
        market=tz_market,
        days=dataset.days,
        regime_exposure=dataset.regime_exposure,
    )
    fast_cfg = H002Config(block_days=FAST_BLOCK_DAYS, purge_days=FAST_PURGE_DAYS)
    report = evaluate_h002(
        tz_dataset,
        ledger_path=tmp_path / "tz_ledger.jsonl",
        config=fast_cfg,
        allow_oos=False,
    )
    assert report.residual_attribution.get("alpha_annualized") is not None
