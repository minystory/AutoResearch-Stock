"""H-004 Stage 1 / Stage 2 검증 하네스(`src/research/h004_validation.py`) 테스트."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.backtest.summary import BacktestSummary
from src.collector.dart_quarterly_pit import resolve_quarterly_rebalance_dates
from src.research.allocator_validation import ExecutorMode, config_fingerprint
from src.research.h002_validation import shuffle_panel_cross_section
from src.research.h004_validation import (
    EXPECTED_JITTER_KEYS,
    H004Config,
    H004Dataset,
    _collect_stage1_failures,
    _collect_stage2_failures,
    _Stage1Metrics,
    _Stage2Inputs,
    build_h004_backtest_config,
    evaluate_h004,
    run_rank_shuffled_placebo,
)
from src.research.validation_v2 import BlockWfoSummary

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

STOCK_COUNT = 22
TOP_SIGNAL_COUNT = 15
PLACEBO_SEED_PAIR = (7, 17)
PLACEBO_SINGLE_SEED = 7
MIN_H60_IC = 0.02
MIN_HAC_T = 2.0
MIN_STAGE1_SHARPE = 0.50
MAX_STAGE1_ABS_MDD = 25.0
MIN_STAGE2_WFO_RATIO = 0.625
MIN_STAGE2_WFO_BLOCKS = 8
MIN_STAGE2_DSR = 0.95
EXPECTED_FOUR_JITTERS = 4
EXPECTED_ONE_ROW = 1
EXPECTED_TWO_ROWS = 2
EXPECTED_SHA256_LEN = 64
COST_2X_MULTIPLIER = 2.0
PRIOR_TRIALS_DSR_FAIL = 5000

BASE_PRICE_KRW = 20_000.0
SAFE_HAVEN_PRICE_KRW = 100_000.0
DAILY_VOLUME = 500_000.0
SAFE_HAVEN_VOLUME = 5_000_000.0
HIGH_BAND = 1.005
LOW_BAND = 0.995
OPEN_MID_WEIGHT = 0.5
STRONG_ALPHA_DRIFT = 0.0018
RANK_DECAY_TOP = 0.00004
WEAK_LAGGARD_DRIFT = -0.0004
RANK_DECAY_LAGGARD = 0.00002
FAIL_HOLDOUT_DRIFT = -0.0012
BASE_MARKET_DRIFT = 0.00005
NOISE_SMALL_STD = 0.0018
NOISE_DSR_FAIL_STD = 0.014


def _synthetic_codes() -> list[str]:
    """합성 22종목(6자리 보통주) 코드를 생성한다."""
    return [f"000{idx:02d}0" for idx in range(1, STOCK_COUNT + 1)]


def _build_synthetic_h004_dataset(
    *,
    start: date = IS_START_DATE,
    end: date = FULL_END_DATE,
    fail_holdout: bool = False,
    noise_std: float = NOISE_SMALL_STD,
) -> H004Dataset:
    """연 4회 공시 시즌 리밸런싱 기반 H-004 합성 데이터셋을 구성한다."""
    idx = pd.bdate_range(start, end)
    days = [ts.date() for ts in idx]
    n_days = len(days)
    rng = np.random.default_rng(PLACEBO_SINGLE_SEED)

    etf_close = np.full(n_days, SAFE_HAVEN_PRICE_KRW, dtype=float)
    etf_prices = {
        "130730": pd.DataFrame(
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
        is_top = rank_idx < TOP_SIGNAL_COUNT
        drift = (
            STRONG_ALPHA_DRIFT - rank_idx * RANK_DECAY_TOP
            if is_top
            else WEAK_LAGGARD_DRIFT - (rank_idx - TOP_SIGNAL_COUNT) * RANK_DECAY_LAGGARD
        )
        drifts = np.full(n_days, drift, dtype=float)
        if fail_holdout and is_top:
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
    pure_panel = pd.DataFrame(index=rebal_idx, columns=codes, dtype=float)
    filtered_panel = pd.DataFrame(index=rebal_idx, columns=codes, dtype=float)
    for rank_idx, code in enumerate(codes):
        score = float(STOCK_COUNT - rank_idx) / float(STOCK_COUNT)
        pure_panel[code] = score
        # 하위 몇 종목은 Q1 수급 배제 시나리오 모사를 위해 filtered_panel에서만 NaN 마스킹
        filtered_panel[code] = score if rank_idx < STOCK_COUNT - 4 else float("nan")

    eligible_uni = {d: list(codes[: STOCK_COUNT - 4]) for d in rebal_days}
    pure_uni = {d: list(codes) for d in rebal_days}

    return H004Dataset(
        etf_prices=etf_prices,
        stock_prices=stock_prices,
        stock_universe=eligible_uni,
        factor_panel=filtered_panel,
        pure_pead_universe=pure_uni,
        pure_pead_panel=pure_panel,
        rebalance_dates=tuple(rebal_days),
        market=market_frame,
        days=days,
        regime_exposure=dict.fromkeys(days, 1.0),
    )


def test_h004_rank_shuffled_placebo_is_deterministic_and_preserves_contract() -> None:
    """순위 셔플 플라시보의 결정성·마스크 보존 및 중앙 성과 딕셔너리 계약을 검증한다."""
    dataset = _build_synthetic_h004_dataset(start=PLACEBO_START_DATE, end=PLACEBO_END_DATE)
    shuffled_a = shuffle_panel_cross_section(dataset.factor_panel, seed=PLACEBO_SINGLE_SEED)
    shuffled_b = shuffle_panel_cross_section(dataset.factor_panel, seed=PLACEBO_SINGLE_SEED)
    assert shuffled_a.equals(shuffled_b)
    assert shuffled_a.notna().equals(dataset.factor_panel.notna())

    p_a = run_rank_shuffled_placebo(dataset, seeds=PLACEBO_SEED_PAIR)
    p_b = run_rank_shuffled_placebo(dataset, seeds=PLACEBO_SEED_PAIR)
    assert p_a == p_b
    assert set(p_a) == {"median_sharpe", "median_net_return_pct"}


def test_evaluate_h004_enforces_stage1_stage2_gates_and_appends_single_ledger_row(
    tmp_path: Path,
) -> None:
    """IS 전용(Stage 2 차단), OOS 통과(Stage 1/2·원장 1행), pure_pead/102110 병기를 검증한다."""
    cfg_default = H004Config()
    bt_cfg = build_h004_backtest_config(cfg_default, rebalance_dates=(date(2021, 5, 17),))
    assert bt_cfg.satellite_weight_scheme == "equal"
    assert bt_cfg.sell_tax_multiplier == pytest.approx(1.0)
    assert bt_cfg.cost.commission_rate * COST_2X_MULTIPLIER == pytest.approx(
        build_h004_backtest_config(
            cfg_default, rebalance_dates=(date(2021, 5, 17),), cost_multiplier=COST_2X_MULTIPLIER
        ).cost.commission_rate
    )

    dataset = _build_synthetic_h004_dataset(fail_holdout=False)
    is_days = [d for d in dataset.days if d < HOLDOUT_START_DATE]
    is_rebal = tuple(d for d in dataset.rebalance_dates if d < HOLDOUT_START_DATE)
    is_idx = pd.DatetimeIndex([pd.Timestamp(d) for d in is_rebal])
    is_dataset = H004Dataset(
        etf_prices=dataset.etf_prices,
        stock_prices=dataset.stock_prices,
        stock_universe={d: dataset.stock_universe[d] for d in is_rebal},
        factor_panel=dataset.factor_panel.loc[is_idx],
        pure_pead_universe={d: dataset.pure_pead_universe[d] for d in is_rebal},
        pure_pead_panel=dataset.pure_pead_panel.loc[is_idx],
        rebalance_dates=is_rebal,
        market=dataset.market.loc[pd.DatetimeIndex(is_days)],
        days=is_days,
        regime_exposure=dict.fromkeys(is_days, 1.0),
    )

    ledger_path = tmp_path / "h004_ledger.jsonl"
    is_report = evaluate_h004(is_dataset, ledger_path=ledger_path, allow_oos=False)
    assert is_report.hypothesis_id == "H-004"
    assert is_report.executor_mode == ExecutorMode.PAPER_ONLY
    assert is_report.stage1_passed is True
    assert is_report.stage2_passed is False
    assert is_report.holdout_summary is None
    assert "oos_not_evaluated" in is_report.not_tested
    assert is_report.h60_ic_passed is True
    assert is_report.h60_ic >= MIN_H60_IC
    assert is_report.h60_hac_t_stat >= MIN_HAC_T
    assert is_report.summary.sharpe_ratio >= MIN_STAGE1_SHARPE
    assert abs(is_report.summary.max_drawdown_pct) <= MAX_STAGE1_ABS_MDD
    assert is_report.cost_2x_net_return_pct > 0.0
    assert set(is_report.jitter_outputs) == EXPECTED_JITTER_KEYS
    assert len(is_report.jitter_outputs) == EXPECTED_FOUR_JITTERS
    assert is_report.pure_pead_summary.total_trades > 0
    assert np.isfinite(is_report.benchmark_net_return_pct)
    assert is_report.n_trials == EXPECTED_ONE_ROW
    assert len(ledger_path.read_text(encoding="utf-8").splitlines()) == EXPECTED_ONE_ROW

    full_report = evaluate_h004(dataset, ledger_path=ledger_path, allow_oos=True)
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
    rec = json.loads(ledger_path.read_text(encoding="utf-8").splitlines()[-1])
    assert len(rec["config_fingerprint"]) == EXPECTED_SHA256_LEN


def test_evaluate_h004_blocks_oos_guard_and_fails_stage2_on_bad_holdout_or_low_dsr(
    tmp_path: Path,
) -> None:
    """allow_oos=False OOS 차단(원장 미생성), 홀드아웃 실패, DSR<0.95 실패를 검증한다."""
    fast_cfg = H004Config(
        holdout_start=HOLDOUT_START_DATE,
        block_days=FAST_BLOCK_DAYS,
        purge_days=FAST_PURGE_DAYS,
        min_stage2_wfo_blocks=FAST_MIN_WFO_BLOCKS,
    )
    ho_fail_dataset = _build_synthetic_h004_dataset(
        start=FAIL_HO_START_DATE, end=FAIL_HO_END_DATE, fail_holdout=True
    )
    guard_ledger = tmp_path / "guard.jsonl"
    with pytest.raises(ValueError, match="allow_oos"):
        evaluate_h004(
            ho_fail_dataset, ledger_path=guard_ledger, config=fast_cfg, allow_oos=False
        )
    assert not guard_ledger.exists()

    ho_report = evaluate_h004(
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
    dsr_dataset = _build_synthetic_h004_dataset(
        start=FAIL_HO_START_DATE, end=FAIL_HO_END_DATE, noise_std=NOISE_DSR_FAIL_STD
    )
    dsr_report = evaluate_h004(
        dsr_dataset, ledger_path=dsr_ledger, config=fast_cfg, allow_oos=True
    )
    assert dsr_report.stage1_passed is True
    assert dsr_report.stage2_passed is False
    assert dsr_report.dsr < MIN_STAGE2_DSR
    assert "stage2:dsr_below_095" in dsr_report.failure_reasons


def test_h004_gates_fail_closed_on_nan_and_handle_tz_aware_market(tmp_path: Path) -> None:
    """NaN fail-closed 차단, Spec §9 해시 민감도, tz-aware 대문자 Close 시장을 검증한다."""
    assert config_fingerprint(asdict(H004Config(top_k=15))) != config_fingerprint(
        asdict(H004Config(top_k=12))
    )
    cfg = H004Config(min_stage2_wfo_blocks=FAST_MIN_WFO_BLOCKS)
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
    s1_fails = _collect_stage1_failures(
        cfg,
        _Stage1Metrics(
            h60_ic_passed=False,
            base_summary=nan_summary,
            cost_2x_net=float("nan"),
            jitter_outputs={"k12_b25": {"net_return_pct": float("nan"), "total_trades": 0}},
            placebo_metrics={"median_sharpe": 0.0, "median_net_return_pct": 0.0},
            attribution={"alpha_annualized": float("nan"), "alpha_t_stat": float("nan")},
            block_wfo=BlockWfoSummary(1, 0, float("nan"), 0.0, 0.0, (float("nan"),)),
        ),
    )
    assert set(s1_fails) == {
        "stage1:h60_rank_ic",
        "stage1:sharpe_below_min",
        "stage1:mdd_exceeds_limit",
        "stage1:cost_2x_non_positive",
        "stage1:jitter_failed",
        "stage1:placebo_not_beaten",
        "stage1:residual_alpha",
        "stage1:block_wfo",
    }

    s2_fails = _collect_stage2_failures(
        cfg,
        _Stage2Inputs(
            stage1_passed=False,
            allow_oos=True,
            not_tested=(),
            dsr=float("nan"),
            block_wfo=BlockWfoSummary(4, 3, 0.75, 1.0, -3.0, (1.0,)),
            holdout_summary=nan_summary,
        ),
    )
    assert set(s2_fails) == {
        "stage2:stage1_failed",
        "stage2:dsr_below_095",
        "stage2:holdout_failed",
    }

    ds = _build_synthetic_h004_dataset(start=PLACEBO_START_DATE, end=PLACEBO_END_DATE)
    tz_mkt = ds.market.rename(columns={"close": "Close"}).copy()
    tz_mkt.index = pd.DatetimeIndex(tz_mkt.index).tz_localize("Asia/Seoul")
    report = evaluate_h004(
        H004Dataset(
            etf_prices=ds.etf_prices,
            stock_prices=ds.stock_prices,
            stock_universe=ds.stock_universe,
            factor_panel=ds.factor_panel,
            pure_pead_universe=ds.pure_pead_universe,
            pure_pead_panel=ds.pure_pead_panel,
            rebalance_dates=ds.rebalance_dates,
            market=tz_mkt,
            days=ds.days,
            regime_exposure=ds.regime_exposure,
        ),
        ledger_path=tmp_path / "tz.jsonl",
        config=H004Config(block_days=FAST_BLOCK_DAYS, purge_days=FAST_PURGE_DAYS),
        allow_oos=False,
    )
    assert report.residual_attribution.get("alpha_annualized") is not None
