"""채택 게이트와 재현 가능한 매니페스트. 실거래는 절대 켜지 않는다."""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

import pandas as pd

from src.portfolio.allocation import AllocationPolicy
from src.regime.state_machine import RegimeStateMachine, scan_regimes
from src.research.attribution import AttributionError, decompose_returns

MIN_ELIGIBLE_OOS_DAYS = 45
MIN_ACTIVE_DAYS = 5
MIN_ACTIVE_FOLDS = 4
CAPACITY_DAYS = 7.3
MIN_FOLDS = 8
MIN_OOS_SHARPE = 0.5
MAX_MDD = 0.25
MAX_FOLD_MDD_PCT = 100.0


class ExecutorMode(StrEnum):
    """실행 모드. 이 모듈은 paper_only만 존재한다."""

    PAPER_ONLY = "paper_only"


@dataclass(frozen=True, slots=True)
class GateInput:
    """게이트 판정 입력(활성·적격 폴드 집계)."""

    active_oos_sharpe: float
    all_oos_sharpe: float
    eligible_folds: int
    active_folds: int
    positive_active_folds: int
    trades_shortfall_folds: int
    max_mdd: float
    long_history_ok: bool
    new_oos_ok: bool


@dataclass(frozen=True, slots=True)
class GateReport:
    """게이트 판정 결과와 실패 사유(측정/미검증 분리)."""

    passed: bool
    failures: tuple[str, ...]
    measured_failures: tuple[str, ...]
    not_tested: tuple[str, ...]
    active_oos_sharpe: float
    all_oos_sharpe: float


def _is_int(value: object) -> bool:
    """bool을 제외한 정수 여부."""
    return isinstance(value, int) and not isinstance(value, bool)


def required_trades(active_days: int, capacity_days: float = CAPACITY_DAYS) -> int:
    """사전 등록된 용량일수 기준 폴드별 요구 거래 수."""
    if not _is_int(active_days) or active_days < 0:
        raise ValueError("active_days must be a non-negative integer")
    if not math.isfinite(capacity_days) or capacity_days <= 0:
        raise ValueError("capacity_days must be a positive finite number")
    return max(2, math.ceil(active_days / capacity_days))


def evaluate_gate(inp: GateInput) -> GateReport:
    """모든 조건을 만족할 때만 통과한다. 비유한·비정수 값은 실패로 처리한다."""
    measured: list[str] = []

    eligible_ok = _is_int(inp.eligible_folds) and inp.eligible_folds >= 1
    if not eligible_ok or inp.eligible_folds < MIN_FOLDS:
        measured.append("eligible_folds<8")

    active_ok = (
        _is_int(inp.active_folds)
        and inp.active_folds >= 1
        and (not eligible_ok or inp.active_folds <= inp.eligible_folds)
    )
    if not active_ok or inp.active_folds < MIN_ACTIVE_FOLDS:
        measured.append("active_folds<4")

    if not math.isfinite(inp.active_oos_sharpe) or inp.active_oos_sharpe < MIN_OOS_SHARPE:
        measured.append("active_oos_sharpe<0.5")

    positive_ok = (
        _is_int(inp.positive_active_folds)
        and inp.positive_active_folds >= 0
        and (not active_ok or inp.positive_active_folds <= inp.active_folds)
    )
    required_positive = (
        math.ceil(5 * inp.active_folds / 8) if active_ok else MIN_ACTIVE_FOLDS
    )
    if not positive_ok or inp.positive_active_folds < required_positive:
        measured.append("positive_active_folds<5/8")

    shortfall_ok = _is_int(inp.trades_shortfall_folds) and inp.trades_shortfall_folds >= 0
    if not shortfall_ok or inp.trades_shortfall_folds != 0:
        measured.append("active_fold_trades_short")

    if not math.isfinite(inp.max_mdd) or inp.max_mdd < 0 or inp.max_mdd > MAX_MDD:
        measured.append("max_mdd>0.25")

    not_tested: list[str] = []
    if not inp.long_history_ok:
        not_tested.append("long_history_missing")
    if not inp.new_oos_ok:
        not_tested.append("new_oos_missing")

    failures = tuple(measured) + tuple(not_tested)
    return GateReport(
        passed=not failures,
        failures=failures,
        measured_failures=tuple(measured),
        not_tested=tuple(not_tested),
        active_oos_sharpe=inp.active_oos_sharpe,
        all_oos_sharpe=inp.all_oos_sharpe,
    )


def build_gate_input(  # noqa: PLR0913 — 스펙이 고정한 폴드 시퀀스 + 용량 + 2개 플래그
    fold_sharpes: Sequence[float],
    fold_trades: Sequence[int],
    fold_mdd_pcts: Sequence[float],
    fold_active_days: Sequence[int],
    fold_oos_days: Sequence[int],
    long_history_ok: bool,
    new_oos_ok: bool,
    # 기본값은 사전 등록값(CAPACITY_DAYS)과 정확히 일치한다. 실측 14.7이 아니다.
    avg_hold_days: float = 14.6,
    slots_per_leg: int = 2,
) -> GateInput:
    """폴드별 결과를 활성·적격 폴드 기준으로 집계한다.

    `fold_mdd_pcts`는 **퍼센트** 단위다(예: -12.0은 -12%).
    """
    lengths = {
        len(fold_sharpes),
        len(fold_trades),
        len(fold_mdd_pcts),
        len(fold_active_days),
        len(fold_oos_days),
    }
    if not fold_sharpes or len(lengths) != 1:
        raise ValueError(
            "fold inputs must be non-empty and share the same length"
        )
    if any(not math.isfinite(value) for value in fold_sharpes):
        raise ValueError("fold_sharpes must be finite")
    if any(
        not math.isfinite(mdd) or abs(mdd) > MAX_FOLD_MDD_PCT for mdd in fold_mdd_pcts
    ):
        raise ValueError("fold_mdd_pcts must be finite percentages in [-100, 100]")
    if any(
        not _is_int(trades) or trades < 0 for trades in fold_trades
    ):
        raise ValueError("fold_trades must be non-negative integers")
    if any(not _is_int(days) or days < 0 for days in fold_active_days):
        raise ValueError("fold_active_days must be non-negative integers")
    if any(not _is_int(days) or days < 0 for days in fold_oos_days):
        raise ValueError("fold_oos_days must be non-negative integers")
    if any(
        active > oos
        for active, oos in zip(fold_active_days, fold_oos_days, strict=True)
    ):
        raise ValueError("fold_active_days must not exceed fold_oos_days")
    if not math.isfinite(avg_hold_days) or avg_hold_days <= 0:
        raise ValueError("avg_hold_days must be a positive finite number")
    if not _is_int(slots_per_leg) or slots_per_leg < 1:
        raise ValueError("slots_per_leg must be an integer >= 1")
    capacity_days = avg_hold_days / slots_per_leg
    if not math.isfinite(capacity_days) or capacity_days <= 0:
        raise ValueError("capacity days must be a positive finite number")

    eligible = [oos >= MIN_ELIGIBLE_OOS_DAYS for oos in fold_oos_days]
    active = [
        eligible[i] and fold_active_days[i] >= MIN_ACTIVE_DAYS
        for i in range(len(fold_sharpes))
    ]

    active_sharpes = [fold_sharpes[i] for i in range(len(fold_sharpes)) if active[i]]
    eligible_sharpes = [fold_sharpes[i] for i in range(len(fold_sharpes)) if eligible[i]]
    active_indexes = [i for i in range(len(fold_sharpes)) if active[i]]
    shortfall = sum(
        1
        for i in active_indexes
        if fold_trades[i] < required_trades(fold_active_days[i], capacity_days)
    )

    return GateInput(
        active_oos_sharpe=(
            sum(active_sharpes) / len(active_sharpes) if active_sharpes else 0.0
        ),
        all_oos_sharpe=(
            sum(eligible_sharpes) / len(eligible_sharpes) if eligible_sharpes else 0.0
        ),
        eligible_folds=sum(eligible),
        active_folds=len(active_indexes),
        positive_active_folds=sum(1 for value in active_sharpes if value > 0),
        trades_shortfall_folds=shortfall,
        max_mdd=max(abs(mdd) for mdd in fold_mdd_pcts) / MAX_FOLD_MDD_PCT,
        long_history_ok=long_history_ok,
        new_oos_ok=new_oos_ok,
    )


def gate_input_from_fold_rows(
    rows: Sequence[Mapping[str, float | int]],
    long_history_ok: bool,
    new_oos_ok: bool,
    avg_hold_days: float = 14.6,
    slots_per_leg: int = 2,
) -> GateInput:
    """러너의 fold_detail 행에서 게이트 입력을 만든다."""
    return build_gate_input(
        fold_sharpes=[float(row["oos_sharpe"]) for row in rows],
        fold_trades=[int(row["oos_trades"]) for row in rows],
        fold_mdd_pcts=[float(row["oos_mdd_pct"]) for row in rows],
        fold_active_days=[int(row["active_days"]) for row in rows],
        fold_oos_days=[int(row["oos_days"]) for row in rows],
        long_history_ok=long_history_ok,
        new_oos_ok=new_oos_ok,
        avg_hold_days=avg_hold_days,
        slots_per_leg=slots_per_leg,
    )


def count_active_days(
    market: pd.DataFrame,
    policy: AllocationPolicy,
    dates: Sequence[date],
    machine: RegimeStateMachine | None = None,
) -> int:
    """목표 익스포저가 0보다 큰 거래일 수(시장 지수 워밍업 스캔)."""
    states = scan_regimes(market, dates, machine)
    return sum(
        1 for state in states.values() if policy.target(state.phase).exposure > 0
    )


def resolve_execution_mode(passed_gate: bool) -> ExecutorMode:
    """게이트 통과 여부와 무관하게 paper_only를 돌려준다."""
    del passed_gate
    return ExecutorMode.PAPER_ONLY


def config_fingerprint(payload: Mapping[str, object]) -> str:
    """설정의 정규화 SHA-256 지문(키 순서 무관)."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_residual_attribution(
    equity_curve: pd.DataFrame,
    market: pd.DataFrame,
    *,
    start: date,
    end: date,
) -> dict[str, float | str | None]:
    """순자산 곡선과 시장 지수에서 잔여 알파를 분해한다.

    일자 교집합을 일별 수익률로 변환해 시장 베이스라인 대비 회귀 분해한다.
    관측치 부족·상수열 등으로 적합이 불가하면
    ``{"verdict": "INSUFFICIENT_DATA", ...}``를 돌려준다.
    """
    equity_close = equity_curve["equity"].astype(float)
    market_close = market["close"].astype(float)
    common = equity_close.index.intersection(market_close.index).sort_values()
    window = common[(common >= pd.Timestamp(start)) & (common <= pd.Timestamp(end))]
    strategy_rets = equity_close.loc[window].pct_change().dropna().tolist()
    market_rets = market_close.loc[window].pct_change().dropna().tolist()
    try:
        result = decompose_returns(strategy_rets, {"market": market_rets})
    except AttributionError as exc:
        return {"verdict": "INSUFFICIENT_DATA", "error": str(exc)}
    return {
        "alpha_annualized": result.alpha_annualized,
        "alpha_t_stat": result.alpha_t_stat,
        "residual_edge_ratio": result.residual_edge_ratio,
        "r_squared": result.r_squared,
        "beta_market": result.beta.get("market"),
        "observation_count": float(result.observation_count),
        "verdict": result.verdict,
    }


def build_manifest(
    gate: GateReport,
    config: Mapping[str, object],
    attribution: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """게이트 결과와 설정 지문을 담은 재현용 매니페스트."""
    return {
        "step": "D5",
        "executor_mode": ExecutorMode.PAPER_ONLY.value,
        "gate_passed": gate.passed,
        "gate_failures": list(gate.failures),
        "measured_failures": list(gate.measured_failures),
        "not_tested": list(gate.not_tested),
        "active_oos_sharpe": gate.active_oos_sharpe,
        "all_oos_sharpe": gate.all_oos_sharpe,
        "thresholds": {
            "min_eligible_oos_days": MIN_ELIGIBLE_OOS_DAYS,
            "min_active_days": MIN_ACTIVE_DAYS,
            "min_active_folds": MIN_ACTIVE_FOLDS,
            "capacity_days": CAPACITY_DAYS,
            "min_folds": MIN_FOLDS,
            "min_oos_sharpe": MIN_OOS_SHARPE,
            "max_mdd": MAX_MDD,
            "min_positive_ratio": "5/8",
        },
        "config_fingerprint": config_fingerprint(config),
        "config": dict(config),
        "attribution": dict(attribution) if attribution is not None else None,
    }
