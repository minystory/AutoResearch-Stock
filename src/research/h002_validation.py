"""H-002(KRX 수급 지속성 + DART PIT 필터 스윙) Stage 1 / Stage 2 검증 하네스."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd

from src.backtest.engine import CostModel
from src.backtest.hybrid_portfolio import HybridBacktestConfig, run_hybrid_backtest
from src.backtest.summary import BacktestOutput, BacktestSummary
from src.collector.investor_flow import normalize_datetime_frame_index
from src.portfolio.hybrid_core import HybridCoreConfig
from src.research.allocator_validation import (
    ExecutorMode,
    compute_residual_attribution,
    config_fingerprint,
)
from src.research.factor_ic import FactorIcReport, evaluate_factor_ic
from src.research.validation_v2 import (
    BlockWfoSummary,
    append_experiment_ledger,
    count_ledger_trials,
    deflated_sharpe_ratio,
    evaluate_block_wfo,
)

DEFAULT_HYPOTHESIS_ID = "H-002"
DEFAULT_ARM = "h002_krx_flow_pit_swing"
DEFAULT_HOLDOUT_START = date(2024, 1, 1)
DEFAULT_CAPITAL = 50_000_000
DEFAULT_TOP_K = 5
DEFAULT_BUFFER_RANK = 12
DEFAULT_REBALANCE_DAYS = 20
DEFAULT_NO_TRADE_BAND = 0.05
DEFAULT_WEIGHT_SCHEME: Literal["inv_vol", "equal"] = "equal"
DEFAULT_VOL_LOOKBACK = 20
DEFAULT_IDLE_SWEEP_ETF = "130730"
DEFAULT_UNIVERSE_TOP_N = 100
DEFAULT_MIN_ADTV20 = 10_000_000_000.0
DEFAULT_PIT_MAX_DEBT_RATIO = 200.0
DEFAULT_FLOW_WINDOW = 20
DEFAULT_REGIME_ETF = "102110"
DEFAULT_REGIME_MA_WINDOW = 200
DEFAULT_REGIME_BUFFER = 0.02
DEFAULT_REGIME_CONFIRM = 2
DEFAULT_REGIME_MIN_STAY = 5
DEFAULT_LIMIT_UP_MODE: Literal["open", "close"] = "open"
DEFAULT_JITTERS: tuple[tuple[int, int], ...] = ((4, 12), (6, 12), (5, 10), (5, 15))
DEFAULT_PLACEBO_SEEDS: tuple[int, ...] = (7, 17, 29, 43, 59)

BASE_COMMISSION_RATE = 0.00015
BASE_TAX_RATE_SELL = 0.003
BASE_SLIPPAGE_RATE = 0.002

TARGET_IC_HORIZON = 20
MIN_CROSS_SECTION = 10
COST_MULTIPLIER_2X = 2.0
MIN_HOLDOUT_DAYS = 2

_MIN_STAGE1_SHARPE = 0.50
_MAX_STAGE1_ABS_MDD = 25.0
_MIN_ALPHA_T_STAT = 2.0
_MIN_STAGE1_WFO_RATIO = 0.50
_MIN_STAGE2_WFO_RATIO = 0.625
_MIN_STAGE2_WFO_BLOCKS = 8
_MIN_STAGE2_DSR = 0.95
_MIN_HOLDOUT_SHARPE = 0.50
_DEFAULT_BLOCK_DAYS = 126
_DEFAULT_PURGE_DAYS = 5
_TRADING_DAYS_PER_YEAR = 252.0


@dataclass(frozen=True, slots=True)
class H002Config:
    """H-002 동결 전략·검증 임계치 설정."""

    hypothesis_id: str = DEFAULT_HYPOTHESIS_ID
    capital: int = DEFAULT_CAPITAL
    top_k: int = DEFAULT_TOP_K
    buffer_rank: int = DEFAULT_BUFFER_RANK
    rebalance_days: int = DEFAULT_REBALANCE_DAYS
    no_trade_band: float = DEFAULT_NO_TRADE_BAND
    weight_scheme: Literal["inv_vol", "equal"] = DEFAULT_WEIGHT_SCHEME
    vol_lookback: int = DEFAULT_VOL_LOOKBACK
    idle_sweep_etf: str = DEFAULT_IDLE_SWEEP_ETF
    universe_top_n: int = DEFAULT_UNIVERSE_TOP_N
    min_adtv20: float = DEFAULT_MIN_ADTV20
    pit_require_known: bool = True
    pit_min_operating_income_gt: float = 0.0
    pit_max_debt_ratio: float = DEFAULT_PIT_MAX_DEBT_RATIO
    flow_window: int = DEFAULT_FLOW_WINDOW
    require_positive_net_flow: bool = True
    regime_etf: str = DEFAULT_REGIME_ETF
    regime_ma_window: int = DEFAULT_REGIME_MA_WINDOW
    regime_buffer: float = DEFAULT_REGIME_BUFFER
    regime_confirm: int = DEFAULT_REGIME_CONFIRM
    regime_min_stay: int = DEFAULT_REGIME_MIN_STAY
    limit_up_mode: Literal["open", "close"] = DEFAULT_LIMIT_UP_MODE
    jitters: tuple[tuple[int, int], ...] = DEFAULT_JITTERS
    placebo_seeds: tuple[int, ...] = DEFAULT_PLACEBO_SEEDS
    holdout_start: date = DEFAULT_HOLDOUT_START
    min_sharpe: float = _MIN_STAGE1_SHARPE
    max_abs_mdd_pct: float = _MAX_STAGE1_ABS_MDD
    min_alpha_t_stat: float = _MIN_ALPHA_T_STAT
    min_stage1_wfo_ratio: float = _MIN_STAGE1_WFO_RATIO
    min_stage2_wfo_ratio: float = _MIN_STAGE2_WFO_RATIO
    min_stage2_wfo_blocks: int = _MIN_STAGE2_WFO_BLOCKS
    min_dsr: float = _MIN_STAGE2_DSR
    min_holdout_sharpe: float = _MIN_HOLDOUT_SHARPE
    block_days: int = _DEFAULT_BLOCK_DAYS
    purge_days: int = _DEFAULT_PURGE_DAYS


@dataclass(frozen=True, slots=True)
class H002Dataset:
    """H-002 백테스트·팩터 검증용 입력 데이터 묶음."""

    etf_prices: Mapping[str, pd.DataFrame]
    stock_prices: Mapping[str, pd.DataFrame]
    stock_universe: Mapping[date, list[str]]
    factor_panel: pd.DataFrame
    market: pd.DataFrame
    days: Sequence[date]
    regime_exposure: Mapping[date, float] | None = None


@dataclass(frozen=True, slots=True)
class H002Report:
    """H-002 Stage 1 / Stage 2 검증 결과 리포트."""

    hypothesis_id: str
    executor_mode: ExecutorMode
    allow_oos: bool
    summary: BacktestSummary
    holdout_summary: BacktestSummary | None
    h20_ic: float
    h20_hac_t_stat: float
    h20_ic_passed: bool
    cost_2x_net_return_pct: float
    jitter_outputs: dict[str, dict[str, float | int]]
    placebo_metrics: dict[str, float]
    residual_attribution: dict[str, float | str | None]
    block_wfo: BlockWfoSummary
    dsr: float
    n_trials: int
    not_tested: tuple[str, ...]
    stage1_passed: bool
    stage2_passed: bool
    failure_reasons: tuple[str, ...]
    config_fingerprint: str
    ledger_rows_after: int

    def to_dict(self) -> dict[str, object]:
        """리포트 핵심 수치·판정 결과를 JSON 직렬화 딕셔너리로 변환한다."""
        return {
            "hypothesis_id": self.hypothesis_id,
            "executor_mode": self.executor_mode.value,
            "allow_oos": self.allow_oos,
            "summary": self.summary.to_dict(),
            "holdout_summary": (
                self.holdout_summary.to_dict()
                if self.holdout_summary is not None
                else None
            ),
            "h20_ic": self.h20_ic,
            "h20_hac_t_stat": self.h20_hac_t_stat,
            "h20_ic_passed": self.h20_ic_passed,
            "cost_2x_net_return_pct": self.cost_2x_net_return_pct,
            "jitter_outputs": dict(self.jitter_outputs),
            "placebo_metrics": dict(self.placebo_metrics),
            "residual_attribution": dict(self.residual_attribution),
            "block_wfo": asdict(self.block_wfo),
            "dsr": self.dsr,
            "n_trials": self.n_trials,
            "not_tested": list(self.not_tested),
            "stage1_passed": self.stage1_passed,
            "stage2_passed": self.stage2_passed,
            "failure_reasons": list(self.failure_reasons),
            "config_fingerprint": self.config_fingerprint,
            "ledger_rows_after": self.ledger_rows_after,
        }


@dataclass(frozen=True, slots=True)
class _Stage1Metrics:
    """Stage 1 게이트 판정에 필요한 중간 계측치 묶음."""

    h20_ic_passed: bool
    base_summary: BacktestSummary
    cost_2x_net: float
    jitter_outputs: Mapping[str, Mapping[str, float | int]]
    placebo_metrics: Mapping[str, float]
    attribution: Mapping[str, float | str | None]
    block_wfo: BlockWfoSummary


@dataclass(frozen=True, slots=True)
class _Stage1Artifacts:
    """Stage 1 내부 산출물 묶음."""

    base_output: BacktestOutput
    h20_ic: float
    h20_hac_t_stat: float
    h20_ic_passed: bool
    cost_2x_net_return_pct: float
    jitter_outputs: dict[str, dict[str, float | int]]
    placebo_metrics: dict[str, float]
    residual_attribution: dict[str, float | str | None]
    block_wfo: BlockWfoSummary
    passed: bool
    failures: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Stage2Artifacts:
    """Stage 2(전구간·홀드아웃) 및 원장 기록용 산출물 묶음."""

    allow_oos: bool
    fingerprint: str
    years_covered: float
    holdout_summary: BacktestSummary | None
    dsr: float
    n_trials: int
    not_tested: tuple[str, ...]
    stage2_passed: bool
    failure_reasons: tuple[str, ...]


def build_h002_backtest_config(
    config: H002Config | None = None,
    *,
    top_k: int | None = None,
    buffer_rank: int | None = None,
    cost_multiplier: float = 1.0,
) -> HybridBacktestConfig:
    """H-002 단일 위성(미충족·하락장 130730 스윕) 백테스트 설정을 생성한다."""
    cfg = config or H002Config()
    effective_top_k = top_k if top_k is not None else cfg.top_k
    effective_buf = buffer_rank if buffer_rank is not None else cfg.buffer_rank
    effective_buf = max(effective_buf, effective_top_k)
    core_cfg = HybridCoreConfig(
        max_satellite_weight=1.0,
        risk_etfs=(cfg.idle_sweep_etf,),
        safe_haven_etfs=(cfg.idle_sweep_etf,),
    )
    cost = CostModel(
        commission_rate=BASE_COMMISSION_RATE * cost_multiplier,
        tax_rate_sell=BASE_TAX_RATE_SELL,
        slippage_rate=BASE_SLIPPAGE_RATE * cost_multiplier,
    )
    return HybridBacktestConfig(
        capital=cfg.capital,
        rebalance_days=cfg.rebalance_days,
        no_trade_band=cfg.no_trade_band,
        satellite_max_weight=1.0,
        satellite_top_k=effective_top_k,
        satellite_buffer_rank=effective_buf,
        satellite_weight_scheme=cfg.weight_scheme,
        vol_lookback=cfg.vol_lookback,
        cost=cost,
        sell_tax_multiplier=cost_multiplier,
        core_config=core_cfg,
    )


def shuffle_panel_cross_section(
    factor_panel: pd.DataFrame, *, seed: int
) -> pd.DataFrame:
    """각 일자의 비결측 횡단면 점수만 시드 기반으로 무작위 순열 치환한다."""
    rng = np.random.default_rng(seed)
    values = factor_panel.to_numpy(dtype=float, copy=True)
    for row_idx in range(values.shape[0]):
        row = values[row_idx]
        valid_mask = ~np.isnan(row)
        valid_count = int(valid_mask.sum())
        if valid_count > 1:
            row[valid_mask] = rng.permutation(row[valid_mask])
    return pd.DataFrame(values, index=factor_panel.index, columns=factor_panel.columns)


def run_rank_shuffled_placebo(
    dataset: H002Dataset,
    *,
    config: H002Config | None = None,
    seeds: Sequence[int] | None = None,
) -> dict[str, float]:
    """NaN 마스크를 유지한 순위 셔플 플라시보 시드들의 중앙 Sharpe·순수익률(%)을 반환한다."""
    cfg = config or H002Config()
    seed_list = tuple(seeds) if seeds is not None else cfg.placebo_seeds
    bt_cfg = build_h002_backtest_config(cfg)
    sharpes: list[float] = []
    nets: list[float] = []
    sorted_days = sorted(dataset.days)
    for seed in seed_list:
        shuffled_panel = shuffle_panel_cross_section(dataset.factor_panel, seed=seed)
        out = run_hybrid_backtest(
            dataset.etf_prices,
            dataset.stock_prices,
            dataset.stock_universe,
            shuffled_panel,
            sorted_days,
            config=bt_cfg,
            regime_exposure=dataset.regime_exposure,
            mode="hybrid",
        )
        sharpes.append(float(out.summary.sharpe_ratio))
        nets.append(float(out.summary.net_return_pct))
    return {
        "median_sharpe": float(np.median(sharpes)) if sharpes else 0.0,
        "median_net_return_pct": float(np.median(nets)) if nets else 0.0,
    }


def _normalize_datetime_frame_index(frame: pd.DataFrame) -> pd.DataFrame:
    """잔여 알파 계산 전 인덱스 타입을 tz-naive 자정 기준 DatetimeIndex로 맞춘다."""
    return normalize_datetime_frame_index(frame)


def _slice_panel_by_days(
    panel: pd.DataFrame, target_days: Sequence[date]
) -> pd.DataFrame:
    """날짜 시퀀스에 해당하는 팩터 패널 행만 인덱스 타입에 무관하게 추출한다."""
    target_set = set(target_days)
    keep_mask = [pd.Timestamp(idx).date() in target_set for idx in panel.index]
    return panel.loc[keep_mask]


def _extract_h20_metrics(report: FactorIcReport) -> tuple[float, float, bool]:
    """FactorIcReport에서 H20 지평 평균 IC, HAC t-통계량, Fast-Fail 통과 여부를 추출한다."""
    for metric in report.horizons:
        if metric.horizon == TARGET_IC_HORIZON:
            return float(metric.mean_ic), float(metric.hac_t_stat), bool(report.passed_fast_fail)
    return 0.0, 0.0, False


def _safe_residual_attribution(
    equity_curve: pd.DataFrame, market: pd.DataFrame, days: Sequence[date]
) -> dict[str, float | str | None]:
    """인덱스 정합성 확보 후 시장 대비 잔여 알파를 계산한다."""
    if not days or equity_curve.empty or market.empty:
        return {"verdict": "INSUFFICIENT_DATA", "alpha_annualized": None, "alpha_t_stat": None}
    eq_norm = _normalize_datetime_frame_index(equity_curve)
    mkt_norm = _normalize_datetime_frame_index(market)
    if "close" not in mkt_norm.columns and "Close" in mkt_norm.columns:
        mkt_norm = mkt_norm.rename(columns={"Close": "close"})
    return compute_residual_attribution(eq_norm, mkt_norm, start=days[0], end=days[-1])


def _is_finite_ge(value: object, bound: float) -> bool:
    """값이 유한 실수이고 ``>= bound`` 인지 확인한다(NaN/비수치는 False)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and (
        math.isfinite(float(value)) and float(value) >= bound
    )


def _is_finite_gt(value: object, bound: float) -> bool:
    """값이 유한 실수이고 ``> bound`` 인지 확인한다(NaN/비수치는 False)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and (
        math.isfinite(float(value)) and float(value) > bound
    )


def _collect_stage1_failures(
    cfg: H002Config, metrics: _Stage1Metrics
) -> tuple[str, ...]:
    """Stage 1 7종 게이트 실패 사유 목록을 수집한다(NaN 지표는 fail-closed)."""
    failures: list[str] = []
    if not metrics.h20_ic_passed:
        failures.append("stage1:h20_rank_ic")
    if not _is_finite_ge(metrics.base_summary.sharpe_ratio, cfg.min_sharpe):
        failures.append("stage1:sharpe_below_min")
    mdd = metrics.base_summary.max_drawdown_pct
    if not math.isfinite(mdd) or abs(mdd) > cfg.max_abs_mdd_pct:
        failures.append("stage1:mdd_exceeds_limit")
    if not _is_finite_gt(metrics.cost_2x_net, 0.0):
        failures.append("stage1:cost_2x_non_positive")
    jitter_ok = bool(metrics.jitter_outputs) and all(
        _is_finite_gt(entry["net_return_pct"], 0.0) and int(entry["total_trades"]) > 0
        for entry in metrics.jitter_outputs.values()
    )
    if not jitter_ok:
        failures.append("stage1:jitter_failed")
    med_sharpe = float(metrics.placebo_metrics.get("median_sharpe", float("nan")))
    med_net = float(metrics.placebo_metrics.get("median_net_return_pct", float("nan")))
    placebo_ok = (
        math.isfinite(med_sharpe)
        and math.isfinite(med_net)
        and _is_finite_gt(metrics.base_summary.sharpe_ratio, med_sharpe)
        and _is_finite_gt(metrics.base_summary.net_return_pct, med_net)
    )
    if not placebo_ok:
        failures.append("stage1:placebo_not_beaten")
    alpha_valid = _is_finite_gt(
        metrics.attribution.get("alpha_annualized"), 0.0
    ) and _is_finite_ge(metrics.attribution.get("alpha_t_stat"), cfg.min_alpha_t_stat)
    if not alpha_valid:
        failures.append("stage1:residual_alpha")
    if (
        metrics.block_wfo.blocks_evaluated == 0
        or not _is_finite_ge(metrics.block_wfo.positive_ratio, cfg.min_stage1_wfo_ratio)
    ):
        failures.append("stage1:block_wfo")
    return tuple(failures)


def _evaluate_stage1(dataset: H002Dataset, cfg: H002Config) -> _Stage1Artifacts:
    """대상 기간 데이터셋에 대해 Stage 1 7종 게이트를 실행한다."""
    sorted_days = sorted(dataset.days)
    active_cols = [
        str(col)
        for col in dataset.factor_panel.columns
        if bool(dataset.factor_panel[col].notna().any())
    ]
    ic_panel = dataset.factor_panel[active_cols] if active_cols else dataset.factor_panel
    ic_prices = {
        code: dataset.stock_prices[code]
        for code in active_cols
        if code in dataset.stock_prices
    }
    ic_report = evaluate_factor_ic(
        "h002_flow_persistence",
        ic_panel,
        ic_prices,
        horizons=(TARGET_IC_HORIZON,),
        min_cross_section=MIN_CROSS_SECTION,
        expected_sign=1,
        use_hac=True,
        limit_up_mode=cfg.limit_up_mode,
    )
    h20_ic, h20_hac_t, h20_ic_passed = _extract_h20_metrics(ic_report)

    base_out = run_hybrid_backtest(
        dataset.etf_prices,
        dataset.stock_prices,
        dataset.stock_universe,
        dataset.factor_panel,
        sorted_days,
        config=build_h002_backtest_config(cfg),
        regime_exposure=dataset.regime_exposure,
        mode="hybrid",
    )
    cost_2x_out = run_hybrid_backtest(
        dataset.etf_prices,
        dataset.stock_prices,
        dataset.stock_universe,
        dataset.factor_panel,
        sorted_days,
        config=build_h002_backtest_config(cfg, cost_multiplier=COST_MULTIPLIER_2X),
        regime_exposure=dataset.regime_exposure,
        mode="hybrid",
    )

    jitter_outputs: dict[str, dict[str, float | int]] = {}
    for j_top_k, j_buf in cfg.jitters:
        j_out = run_hybrid_backtest(
            dataset.etf_prices,
            dataset.stock_prices,
            dataset.stock_universe,
            dataset.factor_panel,
            sorted_days,
            config=build_h002_backtest_config(
                cfg, top_k=j_top_k, buffer_rank=j_buf
            ),
            regime_exposure=dataset.regime_exposure,
            mode="hybrid",
        )
        jitter_outputs[f"k{j_top_k}_b{j_buf}"] = {
            "net_return_pct": float(j_out.summary.net_return_pct),
            "total_trades": int(j_out.summary.total_trades),
        }

    placebo_metrics = run_rank_shuffled_placebo(dataset, config=cfg)
    attribution = _safe_residual_attribution(
        base_out.equity_curve, dataset.market, sorted_days
    )
    block_wfo = evaluate_block_wfo(
        base_out.equity_curve, block_days=cfg.block_days, purge_days=cfg.purge_days
    )
    stage1_metrics = _Stage1Metrics(
        h20_ic_passed=h20_ic_passed,
        base_summary=base_out.summary,
        cost_2x_net=float(cost_2x_out.summary.net_return_pct),
        jitter_outputs=jitter_outputs,
        placebo_metrics=placebo_metrics,
        attribution=attribution,
        block_wfo=block_wfo,
    )
    failures = _collect_stage1_failures(cfg, stage1_metrics)
    return _Stage1Artifacts(
        base_output=base_out,
        h20_ic=h20_ic,
        h20_hac_t_stat=h20_hac_t,
        h20_ic_passed=h20_ic_passed,
        cost_2x_net_return_pct=float(cost_2x_out.summary.net_return_pct),
        jitter_outputs=jitter_outputs,
        placebo_metrics=placebo_metrics,
        residual_attribution=attribution,
        block_wfo=block_wfo,
        passed=len(failures) == 0,
        failures=failures,
    )


def _run_holdout_standalone(
    dataset: H002Dataset, cfg: H002Config
) -> BacktestSummary | None:
    """홀드아웃 구간(`days >= holdout_start`) 단독 읽기 전용 백테스트 요약을 산출한다."""
    holdout_days = sorted(d for d in dataset.days if d >= cfg.holdout_start)
    if len(holdout_days) < MIN_HOLDOUT_DAYS:
        return None
    holdout_universe = {
        d: dataset.stock_universe[d] for d in holdout_days if d in dataset.stock_universe
    }
    holdout_panel = _slice_panel_by_days(dataset.factor_panel, holdout_days)
    holdout_exposure = (
        {d: dataset.regime_exposure[d] for d in holdout_days if d in dataset.regime_exposure}
        if dataset.regime_exposure is not None
        else None
    )
    holdout_out = run_hybrid_backtest(
        dataset.etf_prices,
        dataset.stock_prices,
        holdout_universe,
        holdout_panel,
        holdout_days,
        config=build_h002_backtest_config(cfg),
        regime_exposure=holdout_exposure,
        mode="hybrid",
    )
    return holdout_out.summary


@dataclass(frozen=True, slots=True)
class _Stage2Inputs:
    """Stage 2 게이트 판정에 필요한 입력 묶음."""

    stage1_passed: bool
    allow_oos: bool
    not_tested: tuple[str, ...]
    dsr: float
    block_wfo: BlockWfoSummary
    holdout_summary: BacktestSummary | None


def _collect_stage2_failures(
    cfg: H002Config, inputs: _Stage2Inputs
) -> tuple[str, ...]:
    """Stage 2(DSR·블록 WFO·홀드아웃 단독) 게이트 실패 사유를 수집한다(NaN은 fail-closed)."""
    if not inputs.allow_oos:
        return ("stage2:oos_blocked",)
    failures: list[str] = []
    if not inputs.stage1_passed:
        failures.append("stage2:stage1_failed")
    if inputs.not_tested:
        failures.append("stage2:not_tested")
    if not _is_finite_ge(inputs.dsr, cfg.min_dsr):
        failures.append("stage2:dsr_below_095")
    if (
        inputs.block_wfo.blocks_evaluated < cfg.min_stage2_wfo_blocks
        or not _is_finite_ge(inputs.block_wfo.positive_ratio, cfg.min_stage2_wfo_ratio)
    ):
        failures.append("stage2:block_wfo")
    if inputs.holdout_summary is None:
        failures.append("stage2:holdout_empty")
    elif not _is_finite_gt(
        inputs.holdout_summary.net_return_pct, 0.0
    ) or not _is_finite_ge(inputs.holdout_summary.sharpe_ratio, cfg.min_holdout_sharpe):
        failures.append("stage2:holdout_failed")
    return tuple(failures)


def _append_h002_ledger_row(
    ledger_path: Path,
    cfg: H002Config,
    stage1: _Stage1Artifacts,
    stage2: _Stage2Artifacts,
) -> int:
    """단일 실행 결과를 실험 원장(JSONL)에 정확히 1줄 추가한다."""
    measured_failures = [
        reason for reason in stage2.failure_reasons if reason != "stage2:oos_blocked"
    ]
    record: dict[str, object] = {
        "hypothesis_id": cfg.hypothesis_id,
        "arm": DEFAULT_ARM,
        "mode": "oos_holdout" if stage2.allow_oos else "is_only",
        "executor_mode": ExecutorMode.PAPER_ONLY.value,
        "config": asdict(cfg),
        "config_fingerprint": stage2.fingerprint,
        "summary": stage1.base_output.summary.to_dict(),
        "holdout_summary": (
            stage2.holdout_summary.to_dict()
            if stage2.holdout_summary is not None
            else None
        ),
        "h20_ic": stage1.h20_ic,
        "h20_hac_t_stat": stage1.h20_hac_t_stat,
        "h20_ic_passed": stage1.h20_ic_passed,
        "cost_2x_net_return_pct": stage1.cost_2x_net_return_pct,
        "jitter_outputs": stage1.jitter_outputs,
        "placebo_metrics": stage1.placebo_metrics,
        "attribution": stage1.residual_attribution,
        "block_wfo": asdict(stage1.block_wfo),
        "dsr": stage2.dsr,
        "n_trials": stage2.n_trials,
        "not_tested": list(stage2.not_tested),
        "stage1_passed": stage1.passed,
        "stage2_passed": stage2.stage2_passed,
        "measured_failures": measured_failures,
        "years_covered": stage2.years_covered,
    }
    return append_experiment_ledger(ledger_path, record)


def evaluate_h002(
    dataset: H002Dataset,
    *,
    ledger_path: Path,
    config: H002Config | None = None,
    allow_oos: bool = False,
) -> H002Report:
    """H-002 전략의 Stage 1 / Stage 2(OOS·DSR·홀드아웃) 검증 및 원장 기록을 수행한다."""
    cfg = config or H002Config()
    sorted_days = sorted(dataset.days)
    if not allow_oos and any(day >= cfg.holdout_start for day in sorted_days):
        raise ValueError(
            f"OOS dates (>= {cfg.holdout_start.isoformat()}) present when allow_oos=False"
        )
    stage1 = _evaluate_stage1(dataset, cfg)

    prior_trials = count_ledger_trials(ledger_path)
    n_trials = prior_trials + 1
    fingerprint = config_fingerprint(asdict(cfg))

    daily_rets = (
        stage1.base_output.equity_curve["equity"]
        .astype(float)
        .pct_change()
        .dropna()
        .tolist()
    )
    dsr = deflated_sharpe_ratio(daily_rets, n_trials=n_trials)
    not_tested: tuple[str, ...] = () if allow_oos else ("oos_not_evaluated",)
    holdout_summary = _run_holdout_standalone(dataset, cfg) if allow_oos else None
    s2_inputs = _Stage2Inputs(
        stage1_passed=stage1.passed,
        allow_oos=allow_oos,
        not_tested=not_tested,
        dsr=dsr,
        block_wfo=stage1.block_wfo,
        holdout_summary=holdout_summary,
    )
    s2_failures = _collect_stage2_failures(cfg, s2_inputs)
    all_failures = tuple(stage1.failures) + s2_failures
    stage2_passed = stage1.passed and len(s2_failures) == 0

    years_covered = round(len(sorted_days) / _TRADING_DAYS_PER_YEAR, 2) if sorted_days else 0.0
    stage2 = _Stage2Artifacts(
        allow_oos=allow_oos,
        fingerprint=fingerprint,
        years_covered=years_covered,
        holdout_summary=holdout_summary,
        dsr=dsr,
        n_trials=n_trials,
        not_tested=not_tested,
        stage2_passed=stage2_passed,
        failure_reasons=all_failures,
    )
    ledger_rows = _append_h002_ledger_row(ledger_path, cfg, stage1, stage2)
    return H002Report(
        hypothesis_id=cfg.hypothesis_id,
        executor_mode=ExecutorMode.PAPER_ONLY,
        allow_oos=allow_oos,
        summary=stage1.base_output.summary,
        holdout_summary=stage2.holdout_summary,
        h20_ic=stage1.h20_ic,
        h20_hac_t_stat=stage1.h20_hac_t_stat,
        h20_ic_passed=stage1.h20_ic_passed,
        cost_2x_net_return_pct=stage1.cost_2x_net_return_pct,
        jitter_outputs=stage1.jitter_outputs,
        placebo_metrics=stage1.placebo_metrics,
        residual_attribution=stage1.residual_attribution,
        block_wfo=stage1.block_wfo,
        dsr=stage2.dsr,
        n_trials=stage2.n_trials,
        not_tested=stage2.not_tested,
        stage1_passed=stage1.passed,
        stage2_passed=stage2.stage2_passed,
        failure_reasons=stage2.failure_reasons,
        config_fingerprint=fingerprint,
        ledger_rows_after=ledger_rows,
    )
