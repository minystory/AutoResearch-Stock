"""Strategy Discovery v2 — DSR·블록 WFO·2단계 승격 게이트·실험 원장.

승격 판정은 측정 실패(measured_failures)와 미검증(not_tested)을 분리한다.
어떤 경우에도 실행 모드는 ``ExecutorMode.PAPER_ONLY``를 벗어나지 않는다.
"""
from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pandas as pd

from src.backtest.summary import BacktestOutput
from src.research.allocator_validation import (
    ExecutorMode,
    compute_residual_attribution,
    config_fingerprint,
)
from src.research.edge_stress import EdgeStressReport

EULER_GAMMA = 0.5772156649
TRADING_DAYS_PER_YEAR = 252.0
MIN_DSR_OBSERVATIONS = 10
MIN_BLOCK_DAYS = 2
VARIANCE_FLOOR = 1e-12
LONG_SAMPLE_YEARS = 5.0
MIN_ALPHA_T_STAT = 2.0
MIN_SHORT_ALPHA_T_STAT = 1.0
MIN_SHORT_EDGE_RATIO = 0.5


@dataclass(frozen=True, slots=True)
class BlockWfoSummary:
    """비중첩 블록 워크포워드 요약."""

    blocks_evaluated: int
    positive_blocks: int
    positive_ratio: float
    mean_block_sharpe: float
    worst_block_mdd_pct: float
    block_sharpes: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class StrategyV2GateReport:
    """2단계 승격 게이트 판정 결과."""

    strategy: str
    stage1_passed: bool
    stage2_passed: bool
    executor_mode: ExecutorMode
    dsr: float
    block_wfo: BlockWfoSummary
    measured_failures: tuple[str, ...]
    not_tested: tuple[str, ...]
    power_warnings: tuple[str, ...]
    details: dict[str, object]


def _normal_ppf(probability: float) -> float:
    """표준정규 역CDF(이분법, 외부 의존성 없음)."""
    if probability <= 0.0:
        return float("-inf")
    if probability >= 1.0:
        return float("inf")
    low, high = -10.0, 10.0
    for _ in range(200):
        middle = (low + high) / 2.0
        cdf = 0.5 * (1.0 + math.erf(middle / math.sqrt(2.0)))
        if cdf < probability:
            low = middle
        else:
            high = middle
    return (low + high) / 2.0


def deflated_sharpe_ratio(
    returns: Sequence[float],
    n_trials: int,
    *,
    periods_per_year: float = TRADING_DAYS_PER_YEAR,
) -> float:
    """Bailey & López de Prado(2014) DSR을 계산한다.

    다중 검정 횟수 ``n_trials``가 늘수록 기대 최대 Sharpe 벤치마크가
    커져 DSR은 단조 감소한다. 표본 부족·상수열·비정상 입력은 0.0이다.
    ``sigma_trials = 1 / sqrt(n - 1)``은 시도 간 분산을 모를 때 쓰는
    이론적 null-variance 근사이며, 원장 기반 전역 시도 수는 재실행을
    포함해 의도적으로 보수적이다.
    """
    del periods_per_year  # 입력 수익률은 이미 기간 단위다.
    values = [float(value) for value in returns]
    n = len(values)
    if n < MIN_DSR_OBSERVATIONS or n_trials < 1:
        return 0.0
    mean = sum(values) / n
    variance = sum((value - mean) ** 2 for value in values) / (n - 1)
    if variance <= 0.0:
        return 0.0
    std = math.sqrt(variance)
    sharpe = mean / std
    if not math.isfinite(sharpe):
        return 0.0
    third_moment = sum((value - mean) ** 3 for value in values) / n
    fourth_moment = sum((value - mean) ** 4 for value in values) / n
    skewness = third_moment / (std**3)
    kurtosis = fourth_moment / (std**4)
    variance_sr = (
        1.0 - skewness * sharpe + (kurtosis - 1.0) / 4.0 * sharpe**2
    ) / (n - 1)
    variance_sr = max(VARIANCE_FLOOR, variance_sr)
    standard_error = math.sqrt(variance_sr)
    trials = max(1, int(n_trials))
    if trials == 1:
        benchmark = 0.0
    else:
        sigma_trials = 1.0 / math.sqrt(max(n - 1, 1))
        benchmark = sigma_trials * (
            (1.0 - EULER_GAMMA) * _normal_ppf(1.0 - 1.0 / trials)
            + EULER_GAMMA * _normal_ppf(1.0 - 1.0 / (trials * math.e))
        )
    z_score = (sharpe - benchmark) / standard_error
    return 0.5 * (1.0 + math.erf(z_score / math.sqrt(2.0)))


def evaluate_block_wfo(
    equity_curve: pd.DataFrame,
    *,
    block_days: int = 126,
    purge_days: int = 5,
) -> BlockWfoSummary:
    """비중첩 블록별 Sharpe·MDD를 집계하는 블록 안정성 검사.

    블록 내부에서 파라미터를 재적합하지 않는 단순 안정성 점검이며,
    워크포워드 최적화가 아니다. 블록 사이 ``purge_days`` 거래일을
    건너뛰어 인접 블록의 정보 누출을 줄인다. 전체 블록을 만들 수 없으면
    fail-closed 0건을 돌려준다.
    """
    if block_days < MIN_BLOCK_DAYS:
        raise ValueError(f"block_days must be at least {MIN_BLOCK_DAYS}")
    if purge_days < 0:
        raise ValueError("purge_days must be non-negative")
    if equity_curve.empty or "equity" not in equity_curve.columns:
        return BlockWfoSummary(0, 0, 0.0, 0.0, 0.0, ())
    equity = equity_curve["equity"].astype(float).reset_index(drop=True)
    if equity.isna().all():
        return BlockWfoSummary(0, 0, 0.0, 0.0, 0.0, ())
    sharpes: list[float] = []
    drawdowns: list[float] = []
    start = 0
    total = len(equity)
    while start + block_days <= total:
        block = equity.iloc[start : start + block_days]
        returns = block.pct_change().dropna()
        if len(returns) > 1 and float(returns.std()) > 0.0:
            sharpe = float(
                returns.mean() / returns.std() * math.sqrt(TRADING_DAYS_PER_YEAR)
            )
        else:
            sharpe = 0.0
        peak = block.cummax()
        drawdown = ((block / peak.where(peak != 0.0)) - 1.0) * 100.0
        sharpes.append(sharpe)
        drawdowns.append(float(drawdown.min()))
        start += block_days + purge_days
    if not sharpes:
        return BlockWfoSummary(0, 0, 0.0, 0.0, 0.0, ())
    positive = sum(1 for value in sharpes if value > 0.0)
    return BlockWfoSummary(
        blocks_evaluated=len(sharpes),
        positive_blocks=positive,
        positive_ratio=positive / len(sharpes),
        mean_block_sharpe=sum(sharpes) / len(sharpes),
        worst_block_mdd_pct=min(drawdowns),
        block_sharpes=tuple(sharpes),
    )


def _as_float(value: object) -> float | None:
    """object 값을 유한 float로 안전 변환한다."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _residual_alpha(
    base_output: BacktestOutput, market: pd.DataFrame
) -> Mapping[str, object]:
    """자산곡선 인덱스를 Timestamp로 정규화해 잔여 알파를 분해한다."""
    curve = base_output.equity_curve
    if curve.empty:
        return {"verdict": "INSUFFICIENT_DATA", "error": "empty equity curve"}
    normalized = curve.copy()
    normalized.index = pd.to_datetime(normalized.index)
    start = normalized.index.min().date()
    end = normalized.index.max().date()
    return cast(
        "Mapping[str, object]",
        compute_residual_attribution(normalized, market, start=start, end=end),
    )


def evaluate_strategy_v2_gate(  # noqa: PLR0912, PLR0913, PLR0915
    strategy: str,
    base_output: BacktestOutput,
    market: pd.DataFrame,
    stress_report: EdgeStressReport,
    *,
    ic_passed: bool,
    n_trials: int,
    years_covered: float,
    long_history_ok: bool = False,
    fresh_holdout_ok: bool = False,
    block_days: int = 126,
    purge_days: int = 5,
    min_sharpe: float = 0.5,
    max_mdd_pct: float = 25.0,
    min_wfo_pos_ratio_stage1: float = 0.5,
    min_wfo_pos_ratio_stage2: float = 5.0 / 8.0,
    min_dsr: float = 0.95,
) -> StrategyV2GateReport:
    """Stage 1(측정) + Stage 2(승격) 게이트를 평가한다."""
    block_wfo = evaluate_block_wfo(
        base_output.equity_curve, block_days=block_days, purge_days=purge_days
    )
    equity = base_output.equity_curve
    if equity.empty or "equity" not in equity.columns:
        returns: list[float] = []
    else:
        returns = equity["equity"].astype(float).pct_change().dropna().tolist()
    dsr = deflated_sharpe_ratio(returns, n_trials)

    measured: list[str] = []
    power_warnings: list[str] = []
    if not ic_passed:
        measured.append("ic_fast_fail")
    if not stress_report.beats_placebo:
        measured.append("placebo_fail")
    if not stress_report.cost_2x_positive:
        measured.append("cost_2x_fail")
    if not stress_report.jitter_stable:
        measured.append("jitter_fail")
    summary = base_output.summary
    if summary.sharpe_ratio < min_sharpe:
        measured.append("sharpe<0.5")
    if abs(summary.max_drawdown_pct) > max_mdd_pct:
        measured.append("mdd>25%")
    if (
        block_wfo.blocks_evaluated <= 0
        or block_wfo.positive_ratio < min_wfo_pos_ratio_stage1
    ):
        measured.append("block_wfo<0.5")

    attribution = _residual_alpha(base_output, market)
    alpha_annualized = _as_float(attribution.get("alpha_annualized"))
    alpha_t_stat = _as_float(attribution.get("alpha_t_stat"))
    residual_edge_ratio = _as_float(attribution.get("residual_edge_ratio"))
    alpha_positive = alpha_annualized is not None and alpha_annualized > 0.0
    if years_covered >= LONG_SAMPLE_YEARS:
        if not (
            alpha_positive
            and alpha_t_stat is not None
            and alpha_t_stat >= MIN_ALPHA_T_STAT
        ):
            measured.append("residual_alpha_t<2.0")
    else:
        power_warnings.append("short_sample_power_warning")
        if not (
            alpha_positive
            and alpha_t_stat is not None
            and alpha_t_stat >= MIN_SHORT_ALPHA_T_STAT
            and residual_edge_ratio is not None
            and residual_edge_ratio >= MIN_SHORT_EDGE_RATIO
        ):
            measured.append("short_sample_residual_alpha_fail")

    stage1_passed = not measured
    not_tested: list[str] = []
    if not long_history_ok:
        not_tested.append("long_history_missing")
    if not fresh_holdout_ok:
        not_tested.append("fresh_holdout_missing")

    stage2_failures: list[str] = []
    if not stage1_passed:
        stage2_failures.append("stage1_failed")
    if dsr < min_dsr:
        stage2_failures.append("dsr<0.95")
    if (
        block_wfo.blocks_evaluated <= 0
        or block_wfo.positive_ratio < min_wfo_pos_ratio_stage2
    ):
        stage2_failures.append("wfo_pos<5/8")
    stage2_passed = stage1_passed and not stage2_failures and not not_tested

    details: dict[str, object] = {
        "alpha_annualized": alpha_annualized,
        "alpha_t_stat": alpha_t_stat,
        "residual_edge_ratio": residual_edge_ratio,
        "attribution_verdict": attribution.get("verdict"),
        "sharpe_ratio": summary.sharpe_ratio,
        "max_drawdown_pct": summary.max_drawdown_pct,
        "wfo_positive_ratio": block_wfo.positive_ratio,
        "wfo_blocks": block_wfo.blocks_evaluated,
        "stage2_failures": stage2_failures,
        "n_trials": n_trials,
        "years_covered": years_covered,
    }
    return StrategyV2GateReport(
        strategy=strategy,
        stage1_passed=stage1_passed,
        stage2_passed=stage2_passed,
        executor_mode=ExecutorMode.PAPER_ONLY,
        dsr=dsr,
        block_wfo=block_wfo,
        measured_failures=tuple(measured),
        not_tested=tuple(not_tested),
        power_warnings=tuple(power_warnings),
        details=details,
    )


def count_ledger_trials(path: Path) -> int:
    """실험 원장의 유효 JSON 라인 수를 센다(파일 부재 시 0).

    DSR의 전역 시도 수는 이전 실행의 원장 라인까지 포함하므로 재실행이
    반복될수록 보수적으로 증가한다.
    """
    if not path.exists():
        return 0
    count = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            json.loads(line)
        except json.JSONDecodeError:
            continue
        count += 1
    return count


def append_experiment_ledger(
    path: Path, record: Mapping[str, object]
) -> int:
    """지문을 보장한 뒤 JSONL 한 줄을 추가하고 총 유효 라인 수를 돌려준다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(record)
    if not payload.get("config_fingerprint"):
        payload["config_fingerprint"] = config_fingerprint(payload)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
    return count_ledger_trials(path)


@dataclass(frozen=True, slots=True)
class CashCoreExcessReport:
    """현금성 코어 대비 초과수익 및 위험자산 슬리브 단독 검증 결과."""

    excess_raw_sharpe: float
    excess_dsr: float
    satellite_raw_sharpe: float
    satellite_dsr: float
    satellite_wfo_ratio: float
    passed: bool
    failures: tuple[str, ...]


def _annualized_sharpe(returns: Sequence[float]) -> float:
    """일간 수익률 시퀀스에서 연율화 Sharpe 비율을 계산한다."""
    values = [float(value) for value in returns if math.isfinite(float(value))]
    if len(values) < MIN_DSR_OBSERVATIONS:
        return 0.0
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
    if variance <= VARIANCE_FLOOR:
        return 0.0
    return mean / math.sqrt(variance) * math.sqrt(TRADING_DAYS_PER_YEAR)


def evaluate_cash_core_excess(  # noqa: PLR0913
    combined_curve: pd.DataFrame,
    cash_core_curve: pd.DataFrame,
    satellite_curve: pd.DataFrame,
    n_trials: int,
    *,
    min_dsr: float = 0.95,
    min_wfo_ratio: float = 5.0 / 8.0,
    block_days: int = 126,
    purge_days: int = 5,
) -> CashCoreExcessReport:
    """정적 현금성 코어(`130730` 등) 결합에 의한 DSR·Sharpe 희석 착시를 점검한다."""
    failures: list[str] = []
    if (
        combined_curve.empty
        or cash_core_curve.empty
        or "equity" not in combined_curve.columns
        or "equity" not in cash_core_curve.columns
    ):
        excess_rets: list[float] = []
    else:
        comb_eq = pd.to_numeric(combined_curve["equity"], errors="coerce").astype(float)
        core_eq = pd.to_numeric(cash_core_curve["equity"], errors="coerce").astype(float)
        comb_eq.index = pd.to_datetime(comb_eq.index)
        core_eq.index = pd.to_datetime(core_eq.index)
        common = comb_eq.index.intersection(core_eq.index).sort_values()
        comb_ret = comb_eq.loc[common].pct_change()
        core_ret = core_eq.loc[common].pct_change()
        excess_series = (comb_ret - core_ret).dropna()
        excess_rets = [float(v) for v in excess_series if math.isfinite(float(v))]

    if satellite_curve.empty or "equity" not in satellite_curve.columns:
        sat_rets: list[float] = []
    else:
        sat_eq = pd.to_numeric(satellite_curve["equity"], errors="coerce").astype(float)
        sat_series = sat_eq.pct_change().dropna()
        sat_rets = [float(v) for v in sat_series if math.isfinite(float(v))]

    excess_sr = _annualized_sharpe(excess_rets)
    excess_dsr = deflated_sharpe_ratio(excess_rets, n_trials)
    sat_sr = _annualized_sharpe(sat_rets)
    sat_dsr = deflated_sharpe_ratio(sat_rets, n_trials)
    sat_wfo = evaluate_block_wfo(
        satellite_curve, block_days=block_days, purge_days=purge_days
    )
    sat_wfo_ratio = float(sat_wfo.positive_ratio)

    if len(excess_rets) < MIN_DSR_OBSERVATIONS:
        failures.append("excess_returns_insufficient")
    if excess_dsr < min_dsr:
        failures.append("excess_dsr<min")
    if sat_dsr < min_dsr:
        failures.append("satellite_dsr<min")
    if sat_wfo.blocks_evaluated <= 0 or sat_wfo_ratio < min_wfo_ratio:
        failures.append("satellite_wfo<min")
    if excess_dsr < min_dsr and sat_dsr < min_dsr:
        failures.append("core_dilution_detected")

    return CashCoreExcessReport(
        excess_raw_sharpe=excess_sr,
        excess_dsr=excess_dsr,
        satellite_raw_sharpe=sat_sr,
        satellite_dsr=sat_dsr,
        satellite_wfo_ratio=sat_wfo_ratio,
        passed=not failures,
        failures=tuple(failures),
    )
