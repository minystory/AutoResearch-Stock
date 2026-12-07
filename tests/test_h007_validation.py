"""H-007 Stage 1 / Stage 2 검증 하네스 단위·통합 테스트."""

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
from src.research.h007_validation import (
    DEFAULT_ARM,
    DEFAULT_HYPOTHESIS_ID,
    DEFAULT_PLACEBO_SEEDS,
    EXPECTED_JITTER_KEYS,
    H007Config,
    H007Dataset,
    H007Report,
    PlaceboSeedResult,
    _collect_stage2_failures,
    _evaluate_stage1_gates,
    _Stage1Metrics,
    _Stage2Inputs,
    evaluate_h007,
    run_cross_sectional_placebo,
)
from src.research.validation_v2 import BlockWfoSummary

WARMUP_BARS = 260
FULL_EVAL_BARS = 1080
HO_FAIL_EVAL_BARS = 840
PLACEBO_EVAL_BARS = 180
START_WARMUP_FULL = date(2020, 12, 1)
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
NOISE_DSR_FAIL_STD = 0.0065
DSR_UP_DRIFT = 0.0011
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
EXPECTED_FIVE_SEEDS = 5
EXPECTED_SEVEN_GATES = 7
EXPECTED_ONE_ROW = 1
EXPECTED_TWO_ROWS = 2
EXPECTED_SHA256_LEN = 64

EXPECTED_STAGE1_GATE_NAMES: frozenset[str] = frozenset(
    {
        "stage1:signal_spread",
        "stage1:risk_adjusted",
        "stage1:cost_2x",
        "stage1:param_jitters",
        "stage1:placebo",
        "stage1:residual_alpha",
        "stage1:block_wfo",
    }
)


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
    up_drift: float = STRONG_UP_DRIFT,
) -> H007Dataset:
    """5개 추세 ETF의 장기 주기적 상승/하락 국면을 포함한 합성 데이터셋을 구성한다."""
    total = WARMUP_BARS + eval_bars
    idx = pd.bdate_range(warmup_start, periods=total)
    eval_days = [ts.date() for ts in idx[WARMUP_BARS:]]
    t_arr = np.arange(total, dtype=float)
    rng = np.random.default_rng(DEFAULT_PLACEBO_SEEDS[0])

    cfg = H007Config()
    prices: dict[str, pd.DataFrame] = {}

    cash_closes = BASE_PRICE_KRW * np.exp(CASH_DAILY_DRIFT * t_arr)
    prices[cfg.cash_etf] = _make_frame(idx, cash_closes)

    ho_mask = np.array([ts.date() >= HOLDOUT_START_DATE for ts in idx], dtype=bool)
    for asset_idx, code in enumerate(cfg.trend_etfs):
        phase_shift = asset_idx * (REGIME_HALF_PERIOD // len(cfg.trend_etfs))
        cycle = ((t_arr + phase_shift) // REGIME_HALF_PERIOD) % 2 == 0
        # 상승·하락 국면을 교차해 13612W 활성>비활성 분리 및 카나리아 방어를 유도한다.
        drift = np.where(cycle, up_drift, STRONG_DOWN_DRIFT)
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
    return H007Dataset(etf_prices=prices, benchmark=benchmark, days=eval_days)


def test_cross_sectional_placebo_is_deterministic_across_five_seeds() -> None:
    """5-시드 횡단면 치환 플라시보는 시드별로 결정적이며 5개 결과를 반환한다."""
    dataset = _build_macro_trend_dataset(eval_bars=PLACEBO_EVAL_BARS)
    res_a = run_cross_sectional_placebo(dataset)
    res_b = run_cross_sectional_placebo(dataset)
    assert res_a == res_b
    assert len(res_a) == EXPECTED_FIVE_SEEDS
    assert tuple(item.seed for item in res_a) == DEFAULT_PLACEBO_SEEDS


def _assert_is_stage1_report(is_report: H007Report, ledger_path: Path) -> None:
    """IS 전용 리포트의 Stage 1 7개 게이트·보조 비교군·원장 1행 기록을 검증한다."""
    assert is_report.hypothesis_id == DEFAULT_HYPOTHESIS_ID
    assert is_report.executor_mode == ExecutorMode.PAPER_ONLY
    assert set(is_report.gates) == EXPECTED_STAGE1_GATE_NAMES
    assert len(is_report.gates) == EXPECTED_SEVEN_GATES
    assert is_report.stage1_passed is True
    assert all(is_report.gates.values()) is True
    assert is_report.stage2_passed is False
    assert is_report.holdout_summary is None
    assert "oos_not_evaluated" in is_report.not_tested
    assert bool(is_report.trend_signal_metrics["passed"]) is True
    assert float(is_report.trend_signal_metrics["spread_pct"]) > 0.0
    assert is_report.summary.sharpe_ratio >= MIN_STAGE1_SHARPE
    assert abs(is_report.summary.max_drawdown_pct) <= MAX_STAGE1_ABS_MDD
    assert is_report.cost_2x_net_return_pct > 0.0
    assert set(is_report.jitters) == EXPECTED_JITTER_KEYS
    assert frozenset({"tv06_b08", "tv10_b08", "tv08_b05", "tv08_b10"}) == EXPECTED_JITTER_KEYS
    assert len(is_report.jitters) == EXPECTED_FOUR_JITTERS
    assert len(is_report.placebo_results) == EXPECTED_FIVE_SEEDS
    assert is_report.summary.sharpe_ratio > max(p.sharpe for p in is_report.placebo_results)
    assert is_report.static_ew.total_trades > 0
    assert is_report.benchmark_summary.net_return_pct != 0.0
    assert is_report.residual_alpha.get("alpha_annualized") is not None
    assert is_report.block_wfo.blocks_evaluated > 0
    assert is_report.n_trials == EXPECTED_ONE_ROW
    assert is_report.ledger_rows_after == EXPECTED_ONE_ROW
    assert len(is_report.config_fingerprint) == EXPECTED_SHA256_LEN

    is_lines = ledger_path.read_text(encoding="utf-8").splitlines()
    assert len(is_lines) == EXPECTED_ONE_ROW
    is_rec = json.loads(is_lines[-1])
    assert is_rec["hypothesis_id"] == DEFAULT_HYPOTHESIS_ID
    assert is_rec["arm"] == DEFAULT_ARM
    assert "oos_not_evaluated" in is_rec["not_tested"]
    assert "stage2:oos_blocked" not in is_rec["measured_failures"]
    assert len(is_rec["config_fingerprint"]) == EXPECTED_SHA256_LEN
    json.dumps(is_report.to_dict())


def test_evaluate_h007_stage1_stage2_gates_and_single_ledger_row(
    tmp_path: Path,
) -> None:
    """IS 전용(Stage 2 차단) 및 OOS 허용(Stage 1/2 통과·보조 비교군·원장 1행 추가)을 검증한다."""
    dataset = _build_macro_trend_dataset()
    is_days = [d for d in dataset.days if d < HOLDOUT_START_DATE]
    is_dataset = H007Dataset(
        etf_prices=dataset.etf_prices,
        benchmark=dataset.benchmark.loc[dataset.benchmark.index <= pd.Timestamp(is_days[-1])],
        days=is_days,
    )
    ledger_path = tmp_path / "ledger.jsonl"

    # allow_oos=False: Stage 1 7개 게이트 통과 및 Stage 2 OOS 차단
    is_report = evaluate_h007(is_dataset, allow_oos=False, ledger_path=ledger_path)
    _assert_is_stage1_report(is_report, ledger_path)

    # ledger_path=None 호출 시 원장 미기록 확인
    no_ledger_report = evaluate_h007(is_dataset, allow_oos=False, ledger_path=None)
    assert no_ledger_report.ledger_rows_after is None
    assert no_ledger_report.n_trials == EXPECTED_ONE_ROW
    assert no_ledger_report.config_fingerprint == is_report.config_fingerprint
    assert len(ledger_path.read_text(encoding="utf-8").splitlines()) == EXPECTED_ONE_ROW

    # allow_oos=True: Stage 1 + Stage 2(WFO >= 8블록, DSR >= 0.95, 홀드아웃 단독) 모두 통과
    full_report = evaluate_h007(dataset, allow_oos=True, ledger_path=ledger_path)
    assert full_report.stage1_passed is True
    assert full_report.stage2_passed is True
    assert full_report.failed_gates == ()
    assert full_report.not_tested == ()
    assert full_report.holdout_summary is not None
    assert full_report.holdout_summary.net_return_pct > 0.0
    assert full_report.holdout_summary.sharpe_ratio >= MIN_STAGE1_SHARPE
    assert full_report.block_wfo.blocks_evaluated >= MIN_STAGE2_WFO_BLOCKS
    assert full_report.block_wfo.positive_ratio >= MIN_STAGE2_WFO_RATIO
    assert full_report.dsr >= MIN_STAGE2_DSR
    assert full_report.n_trials == EXPECTED_TWO_ROWS
    assert full_report.ledger_rows_after == EXPECTED_TWO_ROWS


def test_evaluate_h007_oos_fail_closed_and_stage2_failures(tmp_path: Path) -> None:
    """OOS Fail-Closed 차단, 홀드아웃 실패, 누적 trial DSR<0.95 실패를 검증한다."""
    fast_cfg = H007Config(
        holdout_start=HOLDOUT_START_DATE,
        block_days=FAST_BLOCK_DAYS,
        purge_days=FAST_PURGE_DAYS,
        min_stage2_wfo_blocks=FAST_MIN_WFO_BLOCKS,
    )

    # 케이스 0: allow_oos=False + end >= 2024-01-01 -> ValueError 및 원장 미생성
    ho_fail_dataset = _build_macro_trend_dataset(
        eval_bars=HO_FAIL_EVAL_BARS,
        whipsaw_holdout=True,
    )
    guard_ledger = tmp_path / "guard.jsonl"
    with pytest.raises(ValueError, match="OOS period requires explicit allow_oos=True"):
        evaluate_h007(
            ho_fail_dataset,
            config=fast_cfg,
            allow_oos=False,
            ledger_path=guard_ledger,
        )
    assert not guard_ledger.exists()

    # 케이스 1: 홀드아웃 휩쏘 구간에서 Stage 2 holdout_failed
    ho_report = evaluate_h007(
        ho_fail_dataset,
        config=fast_cfg,
        allow_oos=True,
        ledger_path=tmp_path / "ho.jsonl",
    )
    assert ho_report.stage1_passed is True
    assert ho_report.stage2_passed is False
    assert ho_report.holdout_summary is not None
    assert ho_report.holdout_summary.net_return_pct <= 0.0
    assert "stage2:holdout_failed" in ho_report.failed_gates

    # 케이스 2: 누적 trial 5000건으로 DSR < 0.95 Stage 2 실패
    dsr_ledger = tmp_path / "dsr.jsonl"
    prior_lines = [
        json.dumps({"trial": idx, "config_fingerprint": f"fp_{idx}"})
        for idx in range(DSR_BENCH_TRIALS)
    ]
    dsr_ledger.write_text("\n".join(prior_lines) + "\n", encoding="utf-8")

    dsr_dataset = _build_macro_trend_dataset(
        noise_std=NOISE_DSR_FAIL_STD,
        up_drift=DSR_UP_DRIFT,
    )
    dsr_report = evaluate_h007(
        dsr_dataset,
        config=fast_cfg,
        allow_oos=True,
        ledger_path=dsr_ledger,
    )
    assert dsr_report.stage1_passed is True
    assert dsr_report.stage2_passed is False
    assert dsr_report.dsr < MIN_STAGE2_DSR
    assert dsr_report.failed_gates == ("stage2:dsr_below_095",)


def test_h007_fingerprint_stability_nan_fail_closed_and_tz_benchmark(
    tmp_path: Path,
) -> None:
    """config_fingerprint 안정성, NaN fail-closed 차단, tz-aware 벤치마크를 검증한다."""
    fp_a = config_fingerprint(asdict(H007Config(target_vol=0.08, no_trade_band=0.08)))
    fp_b = config_fingerprint(asdict(H007Config(target_vol=0.08, no_trade_band=0.08)))
    fp_c = config_fingerprint(asdict(H007Config(target_vol=0.10, no_trade_band=0.08)))
    assert fp_a == fp_b
    assert fp_a != fp_c
    assert len(fp_a) == EXPECTED_SHA256_LEN

    cfg = H007Config(min_stage2_wfo_blocks=FAST_MIN_WFO_BLOCKS)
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
    gates, s1_fails = _evaluate_stage1_gates(
        cfg,
        _Stage1Metrics(
            trend_signal_passed=False,
            base_summary=nan_summary,
            cost_2x_net=float("nan"),
            jitters={
                "tv06_b08": {
                    "net_return_pct": float("nan"),
                    "sharpe": float("nan"),
                    "max_drawdown_pct": 0.0,
                    "total_trades": 0,
                }
            },
            placebo_results=(PlaceboSeedResult(7, 0.0, 0.0, 0.0),),
            residual_alpha={"alpha_annualized": float("nan"), "alpha_t_stat": float("nan")},
            block_wfo=BlockWfoSummary(1, 0, float("nan"), 0.0, 0.0, (float("nan"),)),
        ),
    )
    assert set(gates) == EXPECTED_STAGE1_GATE_NAMES
    assert all(passed is False for passed in gates.values())
    assert set(s1_fails) == EXPECTED_STAGE1_GATE_NAMES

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
    fast_cfg = H007Config(block_days=FAST_BLOCK_DAYS, purge_days=FAST_PURGE_DAYS)
    report = evaluate_h007(
        H007Dataset(etf_prices=ds.etf_prices, benchmark=tz_bench, days=ds.days),
        config=fast_cfg,
        allow_oos=False,
        ledger_path=tmp_path / "tz.jsonl",
    )
    assert report.residual_alpha.get("alpha_annualized") is not None
    assert report.benchmark_summary.net_return_pct != 0.0
