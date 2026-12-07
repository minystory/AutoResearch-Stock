"""H-009 Stage 1 / Stage 2 검증 하네스 단위·통합 테스트."""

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
from src.research.h009_validation import (
    DEFAULT_ARM,
    DEFAULT_HYPOTHESIS_ID,
    DEFAULT_PLACEBO_SEEDS,
    EXPECTED_JITTER_KEYS,
    H009Config,
    H009Dataset,
    H009Report,
    PlaceboSeedResult,
    _collect_stage2_failures,
    _evaluate_stage1_gates,
    _Stage1Metrics,
    _Stage2Inputs,
    evaluate_h009,
    evaluate_residual_mom_ic,
    run_cross_sectional_placebo,
)
from src.research.validation_v2 import BlockWfoSummary

WARMUP_BARS = 270
FULL_EVAL_BARS = 1150
PLACEBO_EVAL_BARS = 240
START_WARMUP_FULL = date(2020, 1, 2)
HOLDOUT_START_DATE = date(2024, 1, 1)
FAST_BLOCK_DAYS = 80
FAST_PURGE_DAYS = 5
FAST_MIN_WFO_BLOCKS = 4

N_STOCKS = 30
BASE_STOCK_PRICE = 50_000.0
BASE_ETF_PRICE = 20_000.0
BASE_BENCH_PRICE = 30_000.0
DEFAULT_VOLUME = 1_000_000.0
HIGH_BAND = 1.005
LOW_BAND = 0.995
MKT_CYCLE_PERIOD = 420.0
MKT_CYCLE_AMP = 0.0025
MKT_DAILY_DRIFT = 0.00015
MKT_NOISE_STD = 0.004
CASH_DAILY_DRIFT = 0.00012
IDIO_CYCLE_PERIOD = 120.0
IDIO_CYCLE_AMP = 0.14
STOCK_IDIO_NOISE_STD = 0.0025

MIN_IC_T_STAT = 1.5
MIN_STAGE1_SHARPE = 0.50
MAX_STAGE1_ABS_MDD = 20.0
MIN_ALPHA_T_STAT = 2.0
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
        "stage1:ic",
        "stage1:risk_adjusted",
        "stage1:cost_2x",
        "stage1:param_jitters",
        "stage1:placebo",
        "stage1:residual_alpha",
        "stage1:block_wfo",
    }
)


def _make_frame(idx: pd.DatetimeIndex, closes: np.ndarray) -> pd.DataFrame:
    """OHLCV DataFrame을 생성한다."""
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


def _build_residual_mom_dataset(
    *,
    warmup_start: date = START_WARMUP_FULL,
    eval_bars: int = FULL_EVAL_BARS,
    n_stocks: int = N_STOCKS,
) -> H009Dataset:
    """지속적 특유 알파 차이를 갖는 30종목 + 114800/130730/102110 합성 데이터셋을 구성한다."""
    total = WARMUP_BARS + eval_bars
    idx = pd.bdate_range(warmup_start, periods=total)
    eval_days = [ts.date() for ts in idx[WARMUP_BARS:]]
    t_arr = np.arange(total, dtype=float)
    rng = np.random.default_rng(DEFAULT_PLACEBO_SEEDS[0])

    mkt_ret = (
        MKT_DAILY_DRIFT
        + MKT_CYCLE_AMP * np.sin(2.0 * np.pi * t_arr / MKT_CYCLE_PERIOD)
        + rng.normal(0.0, MKT_NOISE_STD, size=total)
    )
    mkt_ret = np.clip(mkt_ret, -0.07, 0.07)
    bench_closes = BASE_BENCH_PRICE * np.cumprod(1.0 + mkt_ret)
    inv_closes = BASE_ETF_PRICE * np.cumprod(1.0 - mkt_ret)
    cash_closes = BASE_ETF_PRICE * np.exp(CASH_DAILY_DRIFT * t_arr)

    # 종목별 위상이 다른 120일 특유 사이클로 분기 ResMom이 선행 60일 수익률을 예측하게 구성한다.
    codes = [f"{idx_i + 1:06d}" for idx_i in range(n_stocks)]
    stock_prices: dict[str, pd.DataFrame] = {}
    for stock_idx, code in enumerate(codes):
        beta_i = 0.85 + 0.3 * float(rng.random())
        phase = stock_idx * (IDIO_CYCLE_PERIOD / n_stocks)
        idio_wave = IDIO_CYCLE_AMP * np.sin(2.0 * np.pi * (t_arr + phase) / IDIO_CYCLE_PERIOD)
        idio_ret = np.diff(idio_wave, prepend=idio_wave[0]) + rng.normal(
            0.0, STOCK_IDIO_NOISE_STD, size=total
        )
        stock_ret = np.clip(beta_i * mkt_ret + idio_ret, -0.09, 0.09)
        stock_closes = BASE_STOCK_PRICE * np.cumprod(1.0 + stock_ret)
        stock_prices[code] = _make_frame(idx, stock_closes)

    universe_by_day = {day: tuple(codes) for day in eval_days}
    return H009Dataset(
        stock_prices=stock_prices,
        universe_by_day=universe_by_day,
        inverse_etf=_make_frame(idx, inv_closes),
        cash_etf=_make_frame(idx, cash_closes),
        benchmark=_make_frame(idx, bench_closes),
        days=eval_days,
    )


def test_evaluate_h009_oos_fail_closed(tmp_path: Path) -> None:
    """end >= 2024-01-01 구간에서 allow_oos=False 호출 시 백테스트·원장 전 ValueError를 발생한다."""
    dataset = _build_residual_mom_dataset(eval_bars=FULL_EVAL_BARS)
    assert max(dataset.days) >= HOLDOUT_START_DATE
    guard_ledger = tmp_path / "guard.jsonl"

    with pytest.raises(ValueError, match="OOS period requires explicit allow_oos=True"):
        evaluate_h009(dataset, allow_oos=False, ledger_path=guard_ledger)
    assert not guard_ledger.exists()


def test_evaluate_residual_mom_ic_positive_and_empty_fail_closed() -> None:
    """양의 잔차 모멘텀 IC 통과 및 빈·NaN 데이터셋 fail-closed 차단을 검증한다."""
    dataset = _build_residual_mom_dataset(eval_bars=PLACEBO_EVAL_BARS)
    ic_res = evaluate_residual_mom_ic(dataset)
    assert ic_res["passed"] is True
    assert float(ic_res["mean_ic"]) > 0.0
    assert float(ic_res["ic_t_stat"]) >= MIN_IC_T_STAT
    assert int(ic_res["n_rebalances"]) >= EXPECTED_TWO_ROWS

    empty_ds = H009Dataset(
        stock_prices={},
        universe_by_day={},
        inverse_etf=pd.DataFrame(),
        cash_etf=pd.DataFrame(),
        benchmark=pd.DataFrame(),
        days=[],
    )
    empty_ic = evaluate_residual_mom_ic(empty_ds)
    assert empty_ic["passed"] is False
    assert empty_ic["n_rebalances"] == 0

    # 모든 점수가 NaN일 때도 fail-closed로 차단된다.
    nan_scores = {
        day: {code: float("nan") for code in codes}
        for day, codes in dataset.universe_by_day.items()
    }
    nan_ic = evaluate_residual_mom_ic(dataset, scores_by_day=nan_scores)
    assert nan_ic["passed"] is False
    assert nan_ic["n_rebalances"] == 0


def test_cross_sectional_placebo_is_deterministic_across_five_seeds() -> None:
    """5-시드 분기 ResMom 횡단면 치환 플라시보는 결정적이며 정확히 5개 결과를 반환한다."""
    dataset = _build_residual_mom_dataset(eval_bars=PLACEBO_EVAL_BARS)
    res_a = run_cross_sectional_placebo(dataset)
    res_b = run_cross_sectional_placebo(dataset)
    assert res_a == res_b
    assert len(res_a) == EXPECTED_FIVE_SEEDS
    assert tuple(item.seed for item in res_a) == DEFAULT_PLACEBO_SEEDS


def _assert_is_stage1_report(is_report: H009Report, ledger_path: Path) -> None:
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
    assert bool(is_report.ic_metrics["passed"]) is True
    assert float(is_report.ic_metrics["mean_ic"]) > 0.0
    assert float(is_report.ic_metrics["ic_t_stat"]) >= MIN_IC_T_STAT
    assert is_report.summary.sharpe_ratio >= MIN_STAGE1_SHARPE
    assert abs(is_report.summary.max_drawdown_pct) <= MAX_STAGE1_ABS_MDD
    assert is_report.cost_2x_net_return_pct > 0.0
    assert set(is_report.jitters) == EXPECTED_JITTER_KEYS
    assert frozenset({"k10_ma120", "k20_ma120", "k15_ma090", "k15_ma180"}) == EXPECTED_JITTER_KEYS
    assert len(is_report.jitters) == EXPECTED_FOUR_JITTERS
    assert len(is_report.placebo_results) == EXPECTED_FIVE_SEEDS
    assert is_report.summary.sharpe_ratio > max(p.sharpe for p in is_report.placebo_results)
    assert is_report.unhedged_resmom.total_trades > 0
    assert is_report.benchmark_summary.net_return_pct != 0.0
    alpha_ann = is_report.residual_alpha.get("alpha_annualized")
    alpha_t = is_report.residual_alpha.get("alpha_t_stat")
    assert isinstance(alpha_ann, float) and alpha_ann > 0.0
    assert isinstance(alpha_t, float) and alpha_t >= MIN_ALPHA_T_STAT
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


def test_evaluate_h009_stage1_stage2_gates_and_single_ledger_row(
    tmp_path: Path,
) -> None:
    """IS 전용(Stage 2 차단) 및 OOS 허용(Stage 1/2 통과·홀드아웃·원장 1행 추가)을 검증한다."""
    dataset = _build_residual_mom_dataset(eval_bars=FULL_EVAL_BARS)
    is_days = [d for d in dataset.days if d < HOLDOUT_START_DATE]
    is_end_ts = pd.Timestamp(is_days[-1])
    is_dataset = H009Dataset(
        stock_prices={
            code: df.loc[df.index <= is_end_ts] for code, df in dataset.stock_prices.items()
        },
        universe_by_day={day: dataset.universe_by_day[day] for day in is_days},
        inverse_etf=dataset.inverse_etf.loc[dataset.inverse_etf.index <= is_end_ts],
        cash_etf=dataset.cash_etf.loc[dataset.cash_etf.index <= is_end_ts],
        benchmark=dataset.benchmark.loc[dataset.benchmark.index <= is_end_ts],
        days=is_days,
    )
    ledger_path = tmp_path / "ledger.jsonl"

    # allow_oos=False: Stage 1 7개 게이트 통과 및 Stage 2 OOS 차단 + 원장 1행 기록
    is_report = evaluate_h009(is_dataset, allow_oos=False, ledger_path=ledger_path)
    _assert_is_stage1_report(is_report, ledger_path)

    # ledger_path=None 호출 시 원장 미기록 확인
    short_days = is_days[:PLACEBO_EVAL_BARS]
    short_end_ts = pd.Timestamp(short_days[-1])
    short_dataset = H009Dataset(
        stock_prices={
            code: df.loc[df.index <= short_end_ts] for code, df in is_dataset.stock_prices.items()
        },
        universe_by_day={day: is_dataset.universe_by_day[day] for day in short_days},
        inverse_etf=is_dataset.inverse_etf.loc[is_dataset.inverse_etf.index <= short_end_ts],
        cash_etf=is_dataset.cash_etf.loc[is_dataset.cash_etf.index <= short_end_ts],
        benchmark=is_dataset.benchmark.loc[is_dataset.benchmark.index <= short_end_ts],
        days=short_days,
    )
    no_ledger_report = evaluate_h009(short_dataset, allow_oos=False, ledger_path=None)
    assert no_ledger_report.ledger_rows_after is None
    assert no_ledger_report.n_trials == EXPECTED_ONE_ROW
    assert no_ledger_report.config_fingerprint == is_report.config_fingerprint
    assert len(ledger_path.read_text(encoding="utf-8").splitlines()) == EXPECTED_ONE_ROW

    # allow_oos=True: Stage 1 + Stage 2(DSR, WFO, 홀드아웃 단독) 모두 통과
    full_report = evaluate_h009(dataset, allow_oos=True, ledger_path=ledger_path)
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
    assert len(ledger_path.read_text(encoding="utf-8").splitlines()) == EXPECTED_TWO_ROWS


def test_h009_nan_fail_closed_and_fingerprint_stability() -> None:
    """NaN 지표 fail-closed 및 config_fingerprint 결정적 안정성을 검증한다."""
    fp_a = config_fingerprint(asdict(H009Config(top_k=15, regime_ma_days=120)))
    fp_b = config_fingerprint(asdict(H009Config(top_k=15, regime_ma_days=120)))
    fp_c = config_fingerprint(asdict(H009Config(top_k=20, regime_ma_days=120)))
    assert fp_a == fp_b
    assert fp_a != fp_c
    assert len(fp_a) == EXPECTED_SHA256_LEN

    cfg = H009Config(
        block_days=FAST_BLOCK_DAYS,
        purge_days=FAST_PURGE_DAYS,
        min_stage2_wfo_blocks=FAST_MIN_WFO_BLOCKS,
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
    gates, s1_fails = _evaluate_stage1_gates(
        cfg,
        _Stage1Metrics(
            ic_passed=False,
            base_summary=nan_summary,
            cost_2x_net=float("nan"),
            jitters={
                "k10_ma120": {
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


def test_sparse_universe_carry_forward_works_in_stage2_holdout() -> None:
    """분기 PIT 날짜 키만 있는 희소 universe_by_day에서도 Stage 2 홀드아웃이 정상 거래한다."""
    dataset = _build_residual_mom_dataset(eval_bars=FULL_EVAL_BARS)
    # idx % 60 == 0 및 holdout_days[0]과 어긋나는 희소 PIT 날짜(0, 63, 126, ...)만 부여한다.
    sparse_keys = [
        dataset.days[idx]
        for idx in range(0, len(dataset.days), 63)
        if dataset.days[idx] < HOLDOUT_START_DATE
    ]
    sparse_universe = {day: dataset.universe_by_day[day] for day in sparse_keys}
    sparse_ds = H009Dataset(
        stock_prices=dataset.stock_prices,
        universe_by_day=sparse_universe,
        inverse_etf=dataset.inverse_etf,
        cash_etf=dataset.cash_etf,
        benchmark=dataset.benchmark,
        days=dataset.days,
    )
    report = evaluate_h009(sparse_ds, allow_oos=True, ledger_path=None)
    assert report.stage1_passed is True
    assert report.holdout_summary is not None
    assert report.holdout_summary.total_trades > 0
    assert report.holdout_summary.net_return_pct > 0.0
