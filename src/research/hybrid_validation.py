"""하이브리드 전략 v3 3-way 비교·스트레스·블록 WFO·2단계 승격 게이트 모듈.

정적 코어(``static``), 추세 방어 코어(``defended``), 통합 코어+위성(``hybrid``)
세 암(arm)을 동일 데이터와 전역 시행 횟수(``prior_trials + 3``)로 평가해
방어 레이어와 위성 레이어의 증분 기여를 분리 계측하고, 2배 비용·파라미터 지터·
블록 WFO·DSR·미검증 분리 2단계 게이트 판정 결과를 실험 원장에 기록한다.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path
from typing import Literal, cast

import pandas as pd

from src.backtest.engine import CostModel
from src.backtest.hybrid_portfolio import HybridBacktestConfig, run_hybrid_backtest
from src.backtest.summary import BacktestOutput
from src.research.allocator_validation import ExecutorMode, compute_residual_attribution
from src.research.validation_v2 import (
    BlockWfoSummary,
    append_experiment_ledger,
    count_ledger_trials,
    deflated_sharpe_ratio,
    evaluate_block_wfo,
)

ArmMode = Literal["static", "defended", "hybrid"]

_ARM_SPECS: tuple[tuple[str, ArmMode], ...] = (
    ("static_core", "static"),
    ("defended_core", "defended"),
    ("hybrid_unified", "hybrid"),
)
_BLOCK_DAYS = 126
_PURGE_DAYS = 5
_COST_MULTIPLIER = 2.0
_JITTER_WEIGHT_DELTA = 0.10
_JITTER_TOP_K_DELTA = 2
_ROUND_WEIGHT_DIGITS = 6
_MIN_STAGE1_SHARPE = 0.5
_MAX_STAGE1_MDD_PCT = 25.0
_MIN_STAGE1_WFO_RATIO = 0.5
_MIN_STAGE2_WFO_RATIO = 5.0 / 8.0
_MIN_STAGE2_DSR = 0.95


@dataclass(frozen=True, slots=True)
class HybridArmReport:
    """단일 전략 암(static/defended/hybrid)의 백테스트·스트레스·게이트 결과."""

    name: str
    output: BacktestOutput
    cost_2x_output: BacktestOutput
    jitter_outputs: tuple[BacktestOutput, ...]
    block_wfo: BlockWfoSummary
    dsr: float
    attribution: Mapping[str, object]
    stage1_passed: bool
    stage2_passed: bool
    measured_failures: tuple[str, ...]
    not_tested: tuple[str, ...]
    executor_mode: ExecutorMode


@dataclass(frozen=True, slots=True)
class HybridSuiteReport:
    """3-way 하이브리드 검증 결과 및 방어·위성 증분 델타."""

    static_core: HybridArmReport
    defended_core: HybridArmReport
    hybrid_unified: HybridArmReport
    defense_sharpe_delta: float
    defense_mdd_delta: float
    satellite_sharpe_delta: float
    satellite_mdd_delta: float
    n_trials: int


@dataclass(frozen=True, slots=True)
class _SuiteContext:
    """3-way 백테스트·스트레스 평가에 공유되는 불변 입력 컨텍스트."""

    etf_prices: Mapping[str, pd.DataFrame]
    stock_prices: Mapping[str, pd.DataFrame]
    stock_universe: Mapping[date, list[str]]
    satellite_panel: pd.DataFrame | None
    market_norm: pd.DataFrame | None
    days: Sequence[date]
    cfg: HybridBacktestConfig
    cost_2x_cfg: HybridBacktestConfig
    jitter_cfgs: tuple[HybridBacktestConfig, ...]
    regime_exposure: Mapping[date, float] | None
    n_trials: int
    long_history_ok: bool
    fresh_holdout_ok: bool
    not_tested: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _GateInputs:
    """단일 암 2단계 게이트 판정에 필요한 계측 결과 묶음."""

    output: BacktestOutput
    cost_2x_output: BacktestOutput
    jitter_outputs: tuple[BacktestOutput, ...]
    block_wfo: BlockWfoSummary
    dsr: float


def _build_not_tested_reasons(
    *,
    long_history_ok: bool,
    fresh_holdout_ok: bool,
    conditional_not_tested: Sequence[str],
) -> tuple[str, ...]:
    """미검증 사유 목록을 측정 실패와 분리해 순서대로 정규화한다."""
    reasons: list[str] = []
    if not long_history_ok:
        reasons.append("long_history_missing")
    if not fresh_holdout_ok:
        reasons.append("fresh_holdout_missing")
    for item in conditional_not_tested:
        cleaned = str(item).strip()
        if cleaned and cleaned not in reasons:
            reasons.append(cleaned)
    return tuple(reasons)


def _double_cost_model(base: CostModel) -> CostModel:
    """수수료·매도세·슬리피지를 2배로 상향한 스트레스 비용 모형을 생성한다."""
    return CostModel(
        commission_rate=base.commission_rate * _COST_MULTIPLIER,
        tax_rate_sell=base.tax_rate_sell * _COST_MULTIPLIER,
        slippage_rate=base.slippage_rate * _COST_MULTIPLIER,
    )


def _build_jitter_configs(cfg: HybridBacktestConfig) -> tuple[HybridBacktestConfig, ...]:
    """위성 최대 비중(±0.10) 및 편입 종목 수(±2) 지터 설정 4종을 생성한다."""
    variants: list[HybridBacktestConfig] = []
    for weight_delta in (-_JITTER_WEIGHT_DELTA, _JITTER_WEIGHT_DELTA):
        perturbed_weight = round(
            max(0.0, min(1.0, cfg.satellite_max_weight + weight_delta)),
            _ROUND_WEIGHT_DIGITS,
        )
        variants.append(replace(cfg, satellite_max_weight=perturbed_weight))
    for top_k_delta in (-_JITTER_TOP_K_DELTA, _JITTER_TOP_K_DELTA):
        perturbed_top_k = max(1, cfg.satellite_top_k + top_k_delta)
        variants.append(replace(cfg, satellite_top_k=perturbed_top_k))
    return tuple(variants)


def _compute_arm_dsr(output: BacktestOutput, n_trials: int) -> float:
    """자산곡선 일간 수익률로 다중 검정 보정 Sharpe(DSR)를 계산한다."""
    curve = output.equity_curve
    if curve.empty or "equity" not in curve.columns:
        return 0.0
    returns = curve["equity"].astype(float).pct_change().dropna().tolist()
    return deflated_sharpe_ratio(returns, n_trials)


def _normalize_market_frame(market: pd.DataFrame) -> pd.DataFrame | None:
    """잔여 알파 분해를 위해 시장 지수 DataFrame의 컬럼과 날짜 인덱스를 정규화한다."""
    if market.empty:
        return None
    if "close" in market.columns:
        normalized = market[["close"]].copy()
    elif "Close" in market.columns:
        normalized = market[["Close"]].rename(columns={"Close": "close"}).copy()
    else:
        return None
    idx = pd.to_datetime(normalized.index)
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Seoul").tz_localize(None)
    normalized.index = idx
    if not normalized.index.is_monotonic_increasing:
        normalized = normalized.sort_index()
    return normalized


def _compute_arm_attribution(
    output: BacktestOutput,
    market_norm: pd.DataFrame | None,
) -> Mapping[str, object]:
    """자산곡선과 시장 지수에서 잔여 알파 회귀 분해 결과를 산출한다."""
    curve = output.equity_curve
    if curve.empty or "equity" not in curve.columns:
        return {"verdict": "INSUFFICIENT_DATA", "error": "empty equity curve"}
    if market_norm is None:
        return {"verdict": "INSUFFICIENT_DATA", "error": "missing market close"}
    normalized = curve.copy()
    normalized.index = pd.to_datetime(normalized.index)
    start = normalized.index.min().date()
    end = normalized.index.max().date()
    return cast(
        "Mapping[str, object]",
        compute_residual_attribution(normalized, market_norm, start=start, end=end),
    )


def _evaluate_gate_for_arm(
    inputs: _GateInputs,
    *,
    long_history_ok: bool,
    fresh_holdout_ok: bool,
    not_tested: tuple[str, ...],
) -> tuple[bool, bool, tuple[str, ...]]:
    """Stage 1(측정) 및 Stage 2(승격) 게이트 통과 여부를 판정한다."""
    measured: list[str] = []
    cost_2x_net = inputs.cost_2x_output.summary.net_return_pct
    if not math.isfinite(cost_2x_net) or cost_2x_net <= 0.0:
        measured.append("cost_2x_fail")

    jitter_stable = bool(inputs.jitter_outputs) and all(
        math.isfinite(out.summary.net_return_pct)
        and out.summary.net_return_pct > 0.0
        and out.summary.total_trades > 0
        for out in inputs.jitter_outputs
    )
    if not jitter_stable:
        measured.append("jitter_fail")

    summary = inputs.output.summary
    if not math.isfinite(summary.sharpe_ratio) or summary.sharpe_ratio < _MIN_STAGE1_SHARPE:
        measured.append("sharpe<0.5")
    if (
        not math.isfinite(summary.max_drawdown_pct)
        or abs(summary.max_drawdown_pct) > _MAX_STAGE1_MDD_PCT
    ):
        measured.append("mdd>25%")
    if (
        inputs.block_wfo.blocks_evaluated <= 0
        or inputs.block_wfo.positive_ratio < _MIN_STAGE1_WFO_RATIO
    ):
        measured.append("block_wfo<0.5")

    stage1_passed = not measured
    stage2_passed = (
        stage1_passed
        and math.isfinite(inputs.dsr)
        and inputs.dsr >= _MIN_STAGE2_DSR
        and inputs.block_wfo.blocks_evaluated > 0
        and inputs.block_wfo.positive_ratio >= _MIN_STAGE2_WFO_RATIO
        and long_history_ok
        and fresh_holdout_ok
        and not not_tested
    )
    return stage1_passed, stage2_passed, tuple(measured)


def _evaluate_single_arm(
    arm_name: str,
    mode: ArmMode,
    ctx: _SuiteContext,
) -> HybridArmReport:
    """단일 암에 대해 기본·2배 비용·지터 백테스트 및 WFO·DSR·게이트를 평가한다."""
    output = run_hybrid_backtest(
        ctx.etf_prices,
        ctx.stock_prices,
        ctx.stock_universe,
        ctx.satellite_panel,
        ctx.days,
        config=ctx.cfg,
        regime_exposure=ctx.regime_exposure,
        mode=mode,
    )
    cost_2x_output = run_hybrid_backtest(
        ctx.etf_prices,
        ctx.stock_prices,
        ctx.stock_universe,
        ctx.satellite_panel,
        ctx.days,
        config=ctx.cost_2x_cfg,
        regime_exposure=ctx.regime_exposure,
        mode=mode,
    )
    jitter_outputs = tuple(
        run_hybrid_backtest(
            ctx.etf_prices,
            ctx.stock_prices,
            ctx.stock_universe,
            ctx.satellite_panel,
            ctx.days,
            config=j_cfg,
            regime_exposure=ctx.regime_exposure,
            mode=mode,
        )
        for j_cfg in ctx.jitter_cfgs
    )
    block_wfo = evaluate_block_wfo(
        output.equity_curve,
        block_days=_BLOCK_DAYS,
        purge_days=_PURGE_DAYS,
    )
    dsr = _compute_arm_dsr(output, ctx.n_trials)
    attribution = _compute_arm_attribution(output, ctx.market_norm)
    stage1_passed, stage2_passed, measured_failures = _evaluate_gate_for_arm(
        _GateInputs(
            output=output,
            cost_2x_output=cost_2x_output,
            jitter_outputs=jitter_outputs,
            block_wfo=block_wfo,
            dsr=dsr,
        ),
        long_history_ok=ctx.long_history_ok,
        fresh_holdout_ok=ctx.fresh_holdout_ok,
        not_tested=ctx.not_tested,
    )
    return HybridArmReport(
        name=arm_name,
        output=output,
        cost_2x_output=cost_2x_output,
        jitter_outputs=jitter_outputs,
        block_wfo=block_wfo,
        dsr=dsr,
        attribution=attribution,
        stage1_passed=stage1_passed,
        stage2_passed=stage2_passed,
        measured_failures=measured_failures,
        not_tested=ctx.not_tested,
        executor_mode=ExecutorMode.PAPER_ONLY,
    )


def _build_ledger_record(
    report: HybridArmReport,
    *,
    mode: ArmMode,
    n_trials: int,
    years_covered: float,
    cfg: HybridBacktestConfig,
) -> dict[str, object]:
    """실험 원장 JSONL에 추가할 단일 암 검증 레코드를 구성한다."""
    return {
        "arm": report.name,
        "mode": mode,
        "executor_mode": report.executor_mode.value,
        "n_trials": n_trials,
        "years_covered": years_covered,
        "stage1_passed": report.stage1_passed,
        "stage2_passed": report.stage2_passed,
        "measured_failures": list(report.measured_failures),
        "not_tested": list(report.not_tested),
        "dsr": report.dsr,
        "block_wfo": {
            "blocks_evaluated": report.block_wfo.blocks_evaluated,
            "positive_blocks": report.block_wfo.positive_blocks,
            "positive_ratio": report.block_wfo.positive_ratio,
            "mean_block_sharpe": report.block_wfo.mean_block_sharpe,
            "worst_block_mdd_pct": report.block_wfo.worst_block_mdd_pct,
        },
        "summary": report.output.summary.to_dict(),
        "cost_2x_net_return_pct": report.cost_2x_output.summary.net_return_pct,
        "jitter_net_returns_pct": [out.summary.net_return_pct for out in report.jitter_outputs],
        "attribution": dict(report.attribution),
        "config": asdict(cfg),
    }


def evaluate_hybrid_suite(  # noqa: PLR0913, PLR0917 — 태스크 명세 공개 시그니처 유지
    etf_prices: Mapping[str, pd.DataFrame],
    stock_prices: Mapping[str, pd.DataFrame],
    stock_universe: Mapping[date, list[str]],
    satellite_panel: pd.DataFrame | None,
    market: pd.DataFrame,
    days: Sequence[date],
    *,
    config: HybridBacktestConfig | None = None,
    regime_exposure: Mapping[date, float] | None = None,
    ledger_path: Path,
    years_covered: float,
    long_history_ok: bool,
    fresh_holdout_ok: bool,
    conditional_not_tested: Sequence[str] = (),
) -> HybridSuiteReport:
    """3-way 하이브리드 전략 비교·스트레스·블록 WFO·2단계 게이트를 일괄 평가한다."""
    if not math.isfinite(years_covered) or years_covered < 0.0:
        raise ValueError("years_covered must be a non-negative finite number")

    cfg = config if config is not None else HybridBacktestConfig()
    # 원장 append 전에 기존 시도 수를 읽어 세 암 모두 동일한 보수적 n_trials를 적용한다.
    prior_trials = count_ledger_trials(ledger_path)
    n_trials = prior_trials + len(_ARM_SPECS)

    ctx = _SuiteContext(
        etf_prices=etf_prices,
        stock_prices=stock_prices,
        stock_universe=stock_universe,
        satellite_panel=satellite_panel,
        market_norm=_normalize_market_frame(market),
        days=days,
        cfg=cfg,
        cost_2x_cfg=replace(cfg, cost=_double_cost_model(cfg.cost)),
        jitter_cfgs=_build_jitter_configs(cfg),
        regime_exposure=regime_exposure,
        n_trials=n_trials,
        long_history_ok=long_history_ok,
        fresh_holdout_ok=fresh_holdout_ok,
        not_tested=_build_not_tested_reasons(
            long_history_ok=long_history_ok,
            fresh_holdout_ok=fresh_holdout_ok,
            conditional_not_tested=conditional_not_tested,
        ),
    )

    arm_reports: dict[str, HybridArmReport] = {}
    for arm_name, mode in _ARM_SPECS:
        report = _evaluate_single_arm(arm_name, mode, ctx)
        arm_reports[arm_name] = report
        append_experiment_ledger(
            ledger_path,
            _build_ledger_record(
                report,
                mode=mode,
                n_trials=n_trials,
                years_covered=years_covered,
                cfg=cfg,
            ),
        )

    static_core = arm_reports["static_core"]
    defended_core = arm_reports["defended_core"]
    hybrid_unified = arm_reports["hybrid_unified"]

    return HybridSuiteReport(
        static_core=static_core,
        defended_core=defended_core,
        hybrid_unified=hybrid_unified,
        defense_sharpe_delta=(
            defended_core.output.summary.sharpe_ratio - static_core.output.summary.sharpe_ratio
        ),
        defense_mdd_delta=(
            defended_core.output.summary.max_drawdown_pct
            - static_core.output.summary.max_drawdown_pct
        ),
        satellite_sharpe_delta=(
            hybrid_unified.output.summary.sharpe_ratio - defended_core.output.summary.sharpe_ratio
        ),
        satellite_mdd_delta=(
            hybrid_unified.output.summary.max_drawdown_pct
            - defended_core.output.summary.max_drawdown_pct
        ),
        n_trials=n_trials,
    )
