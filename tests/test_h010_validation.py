"""H-010 Stage 1 / Stage 2 이중 게이트 검증 하네스 단위·통합 테스트."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.backtest.summary import BacktestSummary
from src.portfolio.h010_erc_shrinkage import compute_h010_weights
from src.research.allocator_validation import ExecutorMode, config_fingerprint
from src.research.h010_validation import (
    DEFAULT_ARM,
    DEFAULT_HYPOTHESIS_ID,
    DEFAULT_PLACEBO_ERC_SEEDS,
    DEFAULT_PLACEBO_TREND_SEEDS,
    EXPECTED_JITTER_KEYS,
    H010Config,
    H010Dataset,
    H010Report,
    PlaceboSeedResult,
    _collect_stage2_failures,
    _evaluate_stage1_gates,
    _Stage1Metrics,
    _Stage2Inputs,
    evaluate_erc_vol_reduction,
    evaluate_h010,
    evaluate_trend_signal_spread,
    run_dual_placebo,
)
from src.research.validation_v2 import BlockWfoSummary

WARMUP_BARS = 260
FULL_EVAL_BARS = 1080
HO_FAIL_EVAL_BARS = 680
PLACEBO_EVAL_BARS = 240
ERC_TEST_EVAL_BARS = 240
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
REGIME_HALF_PERIOD = 360
STRONG_UP_DRIFT = 0.0016
STRONG_DOWN_DRIFT = -0.0014
LOW_VOL_UP_DRIFT = 0.0011
LOW_VOL_DOWN_DRIFT = -0.0008
CASH_DAILY_DRIFT = 0.00004
BENCH_DAILY_DRIFT = 0.00003
EQUITY_FACTOR_STD = 0.015
EQUITY_IDIO_STD = 0.004
LOW_VOL_IDIO_STD = 0.0020
GOLD_IDIO_STD = 0.0025
NEG_CORR_BETA = -0.15
NOISE_DSR_FAIL_STD = 0.018
DSR_LOW_VOL_STD = 0.0024
DSR_GOLD_STD = 0.0030
DSR_LOW_VOL_UP_DRIFT = 0.00070
DSR_LOW_VOL_DOWN_DRIFT = -0.00060
DSR_UP_DRIFT = 0.0014
NOISE_BENCH_STD = 0.0050
WHIPSAW_AMP = 0.010
WHIPSAW_PERIOD = 14.0
WHIPSAW_DRIFT = -0.0016
DSR_BENCH_TRIALS = 5000

MIN_STAGE1_SHARPE = 0.50
MAX_STAGE1_ABS_MDD = 20.0
MIN_STAGE2_WFO_RATIO = 0.625
MIN_STAGE2_WFO_BLOCKS = 8
MIN_STAGE2_DSR = 0.95
EXPECTED_FOUR_JITTERS = 4
EXPECTED_FIVE_SEEDS = 5
EXPECTED_TEN_SEEDS = 10
EXPECTED_SEVEN_GATES = 7
EXPECTED_ONE_ROW = 1
EXPECTED_TWO_ROWS = 2
EXPECTED_SHA256_LEN = 64
MIN_ERC_PERIODS = 2

EXPECTED_STAGE1_GATE_NAMES: frozenset[str] = frozenset(
    {
        "stage1:dual_fast_fail",
        "stage1:risk_adjusted",
        "stage1:cost_2x",
        "stage1:param_jitters",
        "stage1:dual_placebo",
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


@dataclass(frozen=True, slots=True)
class _SynthMarketParams:
    """합성 매크로 ETF 생성용 변동성·드리프트 파라미터."""

    equity_std: float = EQUITY_FACTOR_STD
    up_drift: float = STRONG_UP_DRIFT
    low_vol_std: float = LOW_VOL_IDIO_STD
    gold_std: float = GOLD_IDIO_STD
    low_vol_up_drift: float = LOW_VOL_UP_DRIFT
    low_vol_down_drift: float = LOW_VOL_DOWN_DRIFT


def _build_macro_erc_dataset(
    *,
    warmup_start: date = START_WARMUP_FULL,
    eval_bars: int = FULL_EVAL_BARS,
    whipsaw_holdout: bool = False,
    params: _SynthMarketParams | None = None,
) -> H010Dataset:
    """이질적 변동성·상관구조 및 장기 추세 국면을 갖는 합성 5대 매크로 ETF 데이터셋을 구성한다."""
    market = params or _SynthMarketParams()
    total = WARMUP_BARS + eval_bars
    idx = pd.bdate_range(warmup_start, periods=total)
    eval_days = [ts.date() for ts in idx[WARMUP_BARS:]]
    t_arr = np.arange(total, dtype=float)
    rng = np.random.default_rng(DEFAULT_PLACEBO_TREND_SEEDS[0])

    cfg = H010Config()
    prices: dict[str, pd.DataFrame] = {}
    cash_closes = BASE_PRICE_KRW * np.exp(CASH_DAILY_DRIFT * t_arr)
    prices[cfg.cash_etf] = _make_frame(idx, cash_closes)

    eq_factor = rng.normal(0.0, market.equity_std, size=total)
    ho_mask = np.array([ts.date() >= HOLDOUT_START_DATE for ts in idx], dtype=bool)
    equity_codes = {"069500", "143850"}
    regime_map: dict[str, tuple[int, int] | None] = {
        "069500": (REGIME_HALF_PERIOD, 0),
        "143850": (REGIME_HALF_PERIOD, REGIME_HALF_PERIOD),
        "152380": None,
        "132030": (REGIME_HALF_PERIOD + 60, 0),
        "138230": (REGIME_HALF_PERIOD + 60, REGIME_HALF_PERIOD + 60),
    }

    for code in cfg.asset_etfs:
        schedule = regime_map[code]
        if schedule is None:
            cycle = np.ones(total, dtype=bool)
        else:
            half_period, phase_shift = schedule
            cycle = ((t_arr + phase_shift) // half_period) % 2 == 0
        if code in equity_codes:
            drift = np.where(cycle, market.up_drift, STRONG_DOWN_DRIFT)
            noise = eq_factor + rng.normal(0.0, EQUITY_IDIO_STD, size=total)
        else:
            # 채권·금·달러 자산은 저변동성 및 주식 팩터 역상관으로 ERC 분산 효과를 구현한다.
            drift = np.where(cycle, market.low_vol_up_drift, market.low_vol_down_drift)
            beta = NEG_CORR_BETA if code in {"152380", "138230"} else 0.0
            idio_std = market.gold_std if code == "132030" else market.low_vol_std
            noise = beta * eq_factor + rng.normal(0.0, idio_std, size=total)
        if whipsaw_holdout:
            ho_wave = WHIPSAW_DRIFT + WHIPSAW_AMP * np.sin(2.0 * np.pi * t_arr / WHIPSAW_PERIOD)
            drift = np.where(ho_mask, ho_wave, drift)
        rets = np.clip(drift + noise, -0.25, 0.25)
        closes = BASE_PRICE_KRW * np.cumprod(1.0 + rets)
        prices[code] = _make_frame(idx, closes)

    bench_noise = rng.normal(0.0, NOISE_BENCH_STD, size=total)
    bench_closes = BENCHMARK_PRICE_KRW * np.cumprod(1.0 + BENCH_DAILY_DRIFT + bench_noise)
    benchmark = _make_frame(idx, bench_closes)
    return H010Dataset(etf_prices=prices, benchmark=benchmark, days=eval_days)


def test_dual_placebo_is_deterministic_across_ten_seeds() -> None:
    """Track A(5시드) + Track B(5시드) 총 10개 시드 이중 플라시보는 결정적이다."""
    dataset = _build_macro_erc_dataset(eval_bars=PLACEBO_EVAL_BARS)
    res_a = run_dual_placebo(dataset)
    res_b = run_dual_placebo(dataset)
    assert res_a == res_b
    assert len(res_a) == EXPECTED_TEN_SEEDS

    trend_res = [item for item in res_a if item.track == "trend"]
    erc_res = [item for item in res_a if item.track == "erc"]
    assert len(trend_res) == EXPECTED_FIVE_SEEDS
    assert len(erc_res) == EXPECTED_FIVE_SEEDS
    assert tuple(item.seed for item in trend_res) == DEFAULT_PLACEBO_TREND_SEEDS
    assert tuple(item.seed for item in erc_res) == DEFAULT_PLACEBO_ERC_SEEDS


def test_dual_g1_erc_vol_reduction_and_fail_closed_edges() -> None:
    """Dual G1(추세 스프레드·ERC 변동성 감소) 통과 조건 및 데이터 부족 fail-closed를 검증한다."""
    dataset = _build_macro_erc_dataset(eval_bars=ERC_TEST_EVAL_BARS)
    spread_metrics = evaluate_trend_signal_spread(dataset.etf_prices, dataset.days)
    assert bool(spread_metrics["passed"]) is True
    assert float(spread_metrics["spread_pct"]) > 0.0

    erc_metrics = evaluate_erc_vol_reduction(dataset.etf_prices, dataset.days)
    assert bool(erc_metrics["passed"]) is True
    assert int(erc_metrics["n_periods"]) >= MIN_ERC_PERIODS
    assert float(erc_metrics["mean_erc_vol_pct"]) < float(erc_metrics["mean_ew_vol_pct"])
    assert float(erc_metrics["vol_reduction_pct"]) > 0.0

    # 저변동성·음의 상관 자산(152380)이 고변동성 자산(069500)보다 높은 ERC 비중을 받는지 확인
    sample_weights = compute_h010_weights(
        dataset.etf_prices,
        dataset.days[0],
        active_override=("069500", "152380", "132030"),
    )
    assert sample_weights["152380"] > sample_weights["069500"]

    # 빈 일자·단일 구간(n_periods < 2)·데이터 부족 시 fail-closed 차단 확인
    empty_spread = evaluate_trend_signal_spread(dataset.etf_prices, [])
    assert empty_spread["passed"] is False
    empty_erc = evaluate_erc_vol_reduction(dataset.etf_prices, [])
    assert empty_erc["passed"] is False
    assert empty_erc["n_periods"] == 0

    short_days = list(dataset.days[:4])
    short_erc = evaluate_erc_vol_reduction(dataset.etf_prices, short_days)
    assert short_erc["passed"] is False
    assert short_erc["n_periods"] == 0

    one_period_days = list(dataset.days[:25])
    one_period_erc = evaluate_erc_vol_reduction(dataset.etf_prices, one_period_days)
    assert one_period_erc["n_periods"] == 1
    assert one_period_erc["passed"] is False


def _assert_is_stage1_report(is_report: H010Report, ledger_path: Path) -> None:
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
    assert bool(is_report.erc_vol_metrics["passed"]) is True
    assert float(is_report.erc_vol_metrics["vol_reduction_pct"]) > 0.0
    assert is_report.summary.sharpe_ratio >= MIN_STAGE1_SHARPE
    assert abs(is_report.summary.max_drawdown_pct) <= MAX_STAGE1_ABS_MDD
    assert is_report.cost_2x_net_return_pct > 0.0
    assert set(is_report.jitters) == EXPECTED_JITTER_KEYS
    assert frozenset({"tv06_r20", "tv10_r20", "tv08_r15", "tv08_r30"}) == EXPECTED_JITTER_KEYS
    assert len(is_report.jitters) == EXPECTED_FOUR_JITTERS
    assert len(is_report.placebo_results) == EXPECTED_TEN_SEEDS
    assert is_report.summary.sharpe_ratio > max(p.sharpe for p in is_report.placebo_results)
    assert is_report.static_ew.total_trades > 0
    assert is_report.ew_trend.total_trades > 0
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
    assert "ew_trend" in is_rec
    assert "erc_vol_metrics" in is_rec
    assert "oos_not_evaluated" in is_rec["not_tested"]
    assert "stage2:oos_blocked" not in is_rec["measured_failures"]
    assert len(is_rec["config_fingerprint"]) == EXPECTED_SHA256_LEN
    json.dumps(is_report.to_dict())


def test_evaluate_h010_stage1_stage2_gates_and_single_ledger_row(
    tmp_path: Path,
) -> None:
    """IS 전용(Stage 2 차단) 및 OOS 허용(Stage 1/2 통과·보조 비교군·원장 1행 추가)을 검증한다."""
    dataset = _build_macro_erc_dataset()
    is_days = [d for d in dataset.days if d < HOLDOUT_START_DATE]
    is_dataset = H010Dataset(
        etf_prices=dataset.etf_prices,
        benchmark=dataset.benchmark.loc[dataset.benchmark.index <= pd.Timestamp(is_days[-1])],
        days=is_days,
    )
    ledger_path = tmp_path / "ledger.jsonl"

    # allow_oos=False: Stage 1 7개 게이트 통과 및 Stage 2 OOS 차단
    is_report = evaluate_h010(is_dataset, allow_oos=False, ledger_path=ledger_path)
    _assert_is_stage1_report(is_report, ledger_path)

    # ledger_path=None 호출 시 원장 미기록 확인
    no_ledger_report = evaluate_h010(is_dataset, allow_oos=False, ledger_path=None)
    assert no_ledger_report.ledger_rows_after is None
    assert no_ledger_report.n_trials == EXPECTED_ONE_ROW
    assert no_ledger_report.config_fingerprint == is_report.config_fingerprint
    assert len(ledger_path.read_text(encoding="utf-8").splitlines()) == EXPECTED_ONE_ROW

    # allow_oos=True: Stage 1 + Stage 2(WFO >= 8블록, DSR >= 0.95, 홀드아웃 단독) 모두 통과
    full_report = evaluate_h010(dataset, allow_oos=True, ledger_path=ledger_path)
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


def test_evaluate_h010_oos_fail_closed_and_stage2_failures(tmp_path: Path) -> None:
    """OOS Fail-Closed 차단, 홀드아웃 실패, 누적 trial DSR<0.95 실패를 검증한다."""
    fast_cfg = H010Config(
        holdout_start=HOLDOUT_START_DATE,
        block_days=FAST_BLOCK_DAYS,
        purge_days=FAST_PURGE_DAYS,
        min_stage2_wfo_blocks=FAST_MIN_WFO_BLOCKS,
    )

    # 케이스 0: allow_oos=False + end >= 2024-01-01 -> ValueError 및 원장 미생성
    ho_fail_dataset = _build_macro_erc_dataset(
        eval_bars=HO_FAIL_EVAL_BARS,
        whipsaw_holdout=True,
    )
    guard_ledger = tmp_path / "guard.jsonl"
    with pytest.raises(ValueError, match="OOS period requires explicit allow_oos=True"):
        evaluate_h010(
            ho_fail_dataset,
            config=fast_cfg,
            allow_oos=False,
            ledger_path=guard_ledger,
        )
    assert not guard_ledger.exists()

    # 케이스 1: 홀드아웃 휩쏘 구간에서 Stage 2 holdout_failed
    ho_report = evaluate_h010(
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

    dsr_dataset = _build_macro_erc_dataset(
        params=_SynthMarketParams(
            equity_std=NOISE_DSR_FAIL_STD,
            up_drift=DSR_UP_DRIFT,
            low_vol_std=DSR_LOW_VOL_STD,
            gold_std=DSR_GOLD_STD,
            low_vol_up_drift=DSR_LOW_VOL_UP_DRIFT,
            low_vol_down_drift=DSR_LOW_VOL_DOWN_DRIFT,
        )
    )
    dsr_report = evaluate_h010(
        dsr_dataset,
        config=fast_cfg,
        allow_oos=True,
        ledger_path=dsr_ledger,
    )
    assert dsr_report.stage1_passed is True
    assert dsr_report.stage2_passed is False
    assert dsr_report.dsr < MIN_STAGE2_DSR
    assert dsr_report.failed_gates == ("stage2:dsr_below_095",)


def test_h010_fingerprint_stability_nan_fail_closed_and_tz_benchmark(
    tmp_path: Path,
) -> None:
    """config_fingerprint 안정성, NaN/이중 게이트 fail-closed, tz-aware 벤치마크를 검증한다."""
    fp_a = config_fingerprint(asdict(H010Config(target_vol=0.08, rebalance_days=20)))
    fp_b = config_fingerprint(asdict(H010Config(target_vol=0.08, rebalance_days=20)))
    fp_c = config_fingerprint(asdict(H010Config(target_vol=0.10, rebalance_days=20)))
    assert fp_a == fp_b
    assert fp_a != fp_c
    assert len(fp_a) == EXPECTED_SHA256_LEN

    cfg = H010Config(min_stage2_wfo_blocks=FAST_MIN_WFO_BLOCKS)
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
            trend_signal_passed=True,
            erc_vol_passed=False,
            base_summary=nan_summary,
            cost_2x_net=float("nan"),
            jitters={
                "tv06_r20": {
                    "net_return_pct": float("nan"),
                    "sharpe": float("nan"),
                    "max_drawdown_pct": 0.0,
                    "total_trades": 0,
                }
            },
            placebo_results=(PlaceboSeedResult("trend", 7, 0.0, 0.0, 0.0),),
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

    ds = _build_macro_erc_dataset(eval_bars=PLACEBO_EVAL_BARS)
    tz_bench = ds.benchmark.rename(columns={"close": "Close"}).copy()
    tz_bench.index = pd.DatetimeIndex(tz_bench.index).tz_localize("Asia/Seoul")
    fast_cfg = H010Config(block_days=FAST_BLOCK_DAYS, purge_days=FAST_PURGE_DAYS)
    report = evaluate_h010(
        H010Dataset(etf_prices=ds.etf_prices, benchmark=tz_bench, days=ds.days),
        config=fast_cfg,
        allow_oos=False,
        ledger_path=tmp_path / "tz.jsonl",
    )
    assert report.residual_alpha.get("alpha_annualized") is not None
    assert report.benchmark_summary.net_return_pct != 0.0
