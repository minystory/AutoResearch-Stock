"""H-003 Stage 1 / Stage 2 검증 하네스 단위·통합 테스트."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.backtest.summary import BacktestSummary
from src.research.allocator_validation import ExecutorMode, config_fingerprint
from src.research.h003_validation import (
    EXPECTED_JITTER_KEYS,
    H003Config,
    H003Dataset,
    _collect_stage1_failures,
    _collect_stage2_failures,
    _Stage1Metrics,
    _Stage2Inputs,
    evaluate_h003,
    run_signal_shuffled_placebo,
)
from src.research.validation_v2 import BlockWfoSummary

WARMUP_BARS = 260
FULL_EVAL_BARS = 1080
HO_FAIL_EVAL_BARS = 840
PLACEBO_EVAL_BARS = 180
START_WARMUP_FULL = date(2020, 12, 1)
START_WARMUP_HO_FAIL = date(2020, 12, 1)
HOLDOUT_START_DATE = date(2024, 1, 1)
FAST_BLOCK_DAYS = 40
FAST_PURGE_DAYS = 5
FAST_MIN_WFO_BLOCKS = 4

BASE_PRICE_KRW = 10_000.0
BENCHMARK_PRICE_KRW = 30_000.0
DEFAULT_VOLUME = 1_000_000.0
HIGH_BAND = 1.005
LOW_BAND = 0.995
REGIME_HALF_PERIOD = 200
STRONG_UP_DRIFT = 0.0020
STRONG_DOWN_DRIFT = -0.0018
CASH_DAILY_DRIFT = 0.00004
BENCH_DAILY_DRIFT = 0.00003
NOISE_SMALL_STD = 0.0025
NOISE_DSR_FAIL_STD = 0.009
NOISE_BENCH_STD = 0.0050
WHIPSAW_AMP = 0.005
WHIPSAW_PERIOD = 16.0
WHIPSAW_DRIFT = -0.0006
DSR_BENCH_TRIALS = 5000

MIN_STAGE1_SHARPE = 0.50
MAX_STAGE1_ABS_MDD = 20.0
MIN_STAGE2_WFO_RATIO = 0.625
MIN_STAGE2_WFO_BLOCKS = 8
MIN_STAGE2_DSR = 0.95
EXPECTED_FOUR_JITTERS = 4
EXPECTED_ONE_ROW = 1
EXPECTED_TWO_ROWS = 2
EXPECTED_SHA256_LEN = 64
PLACEBO_SEED_PAIR = (7, 17)


def _make_frame(idx: pd.DatetimeIndex, closes: np.ndarray) -> pd.DataFrame:
    """ETF OHLCV DataFrame을 생성한다."""
    open_px = np.concatenate([[closes[0]], closes[:-1]])
    return pd.DataFrame(
        {
            "open": open_px,
            "high": np.maximum(open_px, closes) * HIGH_BAND,
            "low": np.minimum(open_px, closes) * LOW_BAND,
            "close": closes,
            "volume": np.full(len(idx), DEFAULT_VOLUME, dtype=float),
        },
        index=idx,
    )


def _build_macro_trend_dataset(
    *,
    warmup_start: date = START_WARMUP_FULL,
    eval_bars: int = FULL_EVAL_BARS,
    whipsaw_holdout: bool = False,
    noise_std: float = NOISE_SMALL_STD,
) -> H003Dataset:
    """5개 추세 ETF의 장기 주기적 상승/하락 국면을 포함한 합성 데이터셋을 구성한다."""
    total = WARMUP_BARS + eval_bars
    idx = pd.bdate_range(warmup_start, periods=total)
    eval_days = [ts.date() for ts in idx[WARMUP_BARS:]]
    t_arr = np.arange(total, dtype=float)
    rng = np.random.default_rng(PLACEBO_SEED_PAIR[0])

    cfg = H003Config()
    prices: dict[str, pd.DataFrame] = {}

    cash_closes = BASE_PRICE_KRW * np.exp(CASH_DAILY_DRIFT * t_arr)
    prices[cfg.cash_etf] = _make_frame(idx, cash_closes)

    ho_mask = np.array([ts.date() >= HOLDOUT_START_DATE for ts in idx], dtype=bool)
    for asset_idx, code in enumerate(cfg.trend_etfs):
        phase_shift = asset_idx * (REGIME_HALF_PERIOD // len(cfg.trend_etfs))
        cycle = ((t_arr + phase_shift) // REGIME_HALF_PERIOD) % 2 == 0
        # 상승·하락 국면을 길게 교차해 active > inactive 초과수익 분리 및 현금 대피를 유도한다.
        drift = np.where(cycle, STRONG_UP_DRIFT, STRONG_DOWN_DRIFT)
        if whipsaw_holdout:
            ho_wave = WHIPSAW_DRIFT + WHIPSAW_AMP * np.sin(
                2.0 * np.pi * t_arr / WHIPSAW_PERIOD
            )
            drift = np.where(ho_mask, ho_wave, drift)
        noise = rng.normal(0.0, noise_std, size=total)
        closes = BASE_PRICE_KRW * np.cumprod(1.0 + drift + noise)
        prices[code] = _make_frame(idx, closes)

    bench_noise = rng.normal(0.0, NOISE_BENCH_STD, size=total)
    bench_closes = BENCHMARK_PRICE_KRW * np.cumprod(1.0 + BENCH_DAILY_DRIFT + bench_noise)
    benchmark = _make_frame(idx, bench_closes)
    return H003Dataset(etf_prices=prices, benchmark=benchmark, days=eval_days)


def test_signal_shuffled_placebo_is_deterministic_and_preserves_contract() -> None:
    """무작위 시그널 플라시보는 시드별로 결정적이며 중앙 Sharpe·순수익률 딕셔너리를 반환한다."""
    dataset = _build_macro_trend_dataset(eval_bars=PLACEBO_EVAL_BARS)
    res_a = run_signal_shuffled_placebo(dataset, seeds=PLACEBO_SEED_PAIR)
    res_b = run_signal_shuffled_placebo(dataset, seeds=PLACEBO_SEED_PAIR)
    assert res_a == res_b
    assert set(res_a) == {"median_sharpe", "median_net_return_pct"}


def test_evaluate_h003_enforces_stage1_stage2_gates_and_appends_single_ledger_row(
    tmp_path: Path,
) -> None:
    """IS 전용(Stage 2 차단) 및 OOS 허용(Stage 1/2 통과·static_ew 병기·원장 1행 추가)을 검증한다."""
    dataset = _build_macro_trend_dataset()
    is_days = [d for d in dataset.days if d < HOLDOUT_START_DATE]
    is_dataset = H003Dataset(
        etf_prices=dataset.etf_prices,
        benchmark=dataset.benchmark.loc[dataset.benchmark.index <= pd.Timestamp(is_days[-1])],
        days=is_days,
    )
    ledger_path = tmp_path / "h003_ledger.jsonl"

    # allow_oos=False: Stage 1 통과 및 OOS 차단
    is_report = evaluate_h003(is_dataset, ledger_path=ledger_path, allow_oos=False)
    assert is_report.hypothesis_id == "H-003"
    assert is_report.executor_mode == ExecutorMode.PAPER_ONLY
    assert is_report.stage1_passed is True
    assert is_report.stage2_passed is False
    assert is_report.holdout_summary is None
    assert "oos_not_evaluated" in is_report.not_tested
    assert bool(is_report.trend_signal_metrics["passed"]) is True
    assert int(is_report.trend_signal_metrics["active_count"]) > 0
    assert int(is_report.trend_signal_metrics["inactive_count"]) > 0
    assert is_report.summary.sharpe_ratio >= MIN_STAGE1_SHARPE
    assert abs(is_report.summary.max_drawdown_pct) <= MAX_STAGE1_ABS_MDD
    assert is_report.cost_2x_net_return_pct > 0.0
    assert set(is_report.jitter_outputs) == EXPECTED_JITTER_KEYS
    assert len(is_report.jitter_outputs) == EXPECTED_FOUR_JITTERS
    assert is_report.static_ew_summary.total_trades > 0
    assert is_report.n_trials == EXPECTED_ONE_ROW

    is_lines = ledger_path.read_text(encoding="utf-8").splitlines()
    assert len(is_lines) == EXPECTED_ONE_ROW
    is_rec = json.loads(is_lines[-1])
    assert "oos_not_evaluated" in is_rec["not_tested"]
    assert "stage2:oos_blocked" not in is_rec["measured_failures"]
    assert len(is_rec["config_fingerprint"]) == EXPECTED_SHA256_LEN

    # allow_oos=True: Stage 1 + Stage 2(WFO >= 8블록, DSR >= 0.95, 홀드아웃 단독) 모두 통과
    full_report = evaluate_h003(dataset, ledger_path=ledger_path, allow_oos=True)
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


def test_evaluate_h003_fails_stage2_on_negative_holdout_or_low_dsr_and_blocks_oos_guard(
    tmp_path: Path,
) -> None:
    """직접 호출 OOS 가드, 홀드아웃 음수, 다중검정 DSR<0.95 실패를 검증한다."""
    fast_cfg = H003Config(
        holdout_start=HOLDOUT_START_DATE,
        block_days=FAST_BLOCK_DAYS,
        purge_days=FAST_PURGE_DAYS,
        min_stage2_wfo_blocks=FAST_MIN_WFO_BLOCKS,
    )

    # 케이스 0: allow_oos=False 직접 호출 시 홀드아웃 일자 포함하면 ValueError
    ho_fail_dataset = _build_macro_trend_dataset(
        warmup_start=START_WARMUP_HO_FAIL,
        eval_bars=HO_FAIL_EVAL_BARS,
        whipsaw_holdout=True,
    )
    with pytest.raises(ValueError, match="allow_oos"):
        evaluate_h003(
            ho_fail_dataset,
            ledger_path=tmp_path / "guard.jsonl",
            config=fast_cfg,
            allow_oos=False,
        )
    assert not (tmp_path / "guard.jsonl").exists()

    # 케이스 1: 홀드아웃 휩쏘 구간에서 Stage 2 holdout_failed
    ho_report = evaluate_h003(
        ho_fail_dataset,
        ledger_path=tmp_path / "ho.jsonl",
        config=fast_cfg,
        allow_oos=True,
    )
    assert ho_report.stage1_passed is True
    assert ho_report.stage2_passed is False
    assert ho_report.holdout_summary is not None
    assert ho_report.holdout_summary.net_return_pct <= 0.0
    assert "stage2:holdout_failed" in ho_report.failure_reasons

    # 케이스 2: 다수 누적 trial에서 DSR < 0.95로 Stage 2 실패
    dsr_ledger = tmp_path / "dsr.jsonl"
    prior_lines = [
        json.dumps({"trial": idx, "config_fingerprint": f"fp_{idx}"})
        for idx in range(DSR_BENCH_TRIALS)
    ]
    dsr_ledger.write_text("\n".join(prior_lines) + "\n", encoding="utf-8")

    dsr_dataset = _build_macro_trend_dataset(noise_std=NOISE_DSR_FAIL_STD)
    dsr_report = evaluate_h003(
        dsr_dataset,
        ledger_path=dsr_ledger,
        config=fast_cfg,
        allow_oos=True,
    )
    assert dsr_report.stage1_passed is True
    assert dsr_report.stage2_passed is False
    assert dsr_report.dsr < MIN_STAGE2_DSR
    assert dsr_report.failure_reasons == ("stage2:dsr_below_095",)


def test_h003_gates_fail_closed_on_nan_and_handle_tz_aware_benchmark(
    tmp_path: Path,
) -> None:
    """NaN 지표 fail-closed 차단, Spec §9 해시 민감도, tz-aware 대문자 Close 벤치마크를 검증한다."""
    assert config_fingerprint(asdict(H003Config(target_vol=0.08))) != config_fingerprint(
        asdict(H003Config(target_vol=0.10))
    )
    cfg = H003Config(min_stage2_wfo_blocks=FAST_MIN_WFO_BLOCKS)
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
            trend_signal_passed=False,
            base_summary=nan_summary,
            cost_2x_net=float("nan"),
            jitter_outputs={"tv06_r20": {"net_return_pct": float("nan"), "total_trades": 0}},
            placebo_metrics={"median_sharpe": 0.0, "median_net_return_pct": 0.0},
            attribution={"alpha_annualized": float("nan"), "alpha_t_stat": float("nan")},
            block_wfo=BlockWfoSummary(1, 0, float("nan"), 0.0, 0.0, (float("nan"),)),
        ),
    )
    assert set(s1_fails) == {
        "stage1:trend_signal_edge",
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

    ds = _build_macro_trend_dataset(eval_bars=PLACEBO_EVAL_BARS)
    tz_bench = ds.benchmark.rename(columns={"close": "Close"}).copy()
    tz_bench.index = pd.DatetimeIndex(tz_bench.index).tz_localize("Asia/Seoul")
    fast_cfg = H003Config(block_days=FAST_BLOCK_DAYS, purge_days=FAST_PURGE_DAYS)
    report = evaluate_h003(
        H003Dataset(etf_prices=ds.etf_prices, benchmark=tz_bench, days=ds.days),
        ledger_path=tmp_path / "tz.jsonl",
        config=fast_cfg,
        allow_oos=False,
    )
    assert report.residual_attribution.get("alpha_annualized") is not None
