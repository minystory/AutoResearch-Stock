"""채택 게이트와 재현 가능한 매니페스트. 실거래는 절대 켜지 않는다."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

MIN_FOLDS = 8
MIN_OOS_SHARPE = 0.5
MIN_TRADES_PER_FOLD = 20
MAX_MDD = 0.25


class ExecutorMode(StrEnum):
    """실행 모드. 이 모듈은 paper_only만 존재한다."""

    PAPER_ONLY = "paper_only"


@dataclass(frozen=True, slots=True)
class GateInput:
    """게이트 판정 입력(폴드 집계)."""

    oos_sharpe: float
    folds: int
    positive_folds: int
    min_trades_per_fold: int
    max_mdd: float
    long_history_ok: bool
    new_oos_ok: bool


@dataclass(frozen=True, slots=True)
class GateReport:
    """게이트 판정 결과와 실패 사유."""

    passed: bool
    failures: tuple[str, ...]


def evaluate_gate(inp: GateInput) -> GateReport:
    """모든 조건을 만족할 때만 통과한다. 실거래 허가는 별도다."""
    failures: list[str] = []
    if inp.oos_sharpe < MIN_OOS_SHARPE:
        failures.append("oos_sharpe<0.5")
    if inp.folds < MIN_FOLDS:
        failures.append("folds<8")
    required_positive = (5 * inp.folds + 7) // 8
    if inp.positive_folds < required_positive:
        failures.append("positive_folds<5/8")
    if inp.min_trades_per_fold < MIN_TRADES_PER_FOLD:
        failures.append("min_trades_per_fold<20")
    if inp.max_mdd > MAX_MDD:
        failures.append("max_mdd>0.25")
    if not inp.long_history_ok:
        failures.append("long_history_missing")
    if not inp.new_oos_ok:
        failures.append("new_oos_missing")
    return GateReport(not failures, tuple(failures))


def build_gate_input(
    fold_sharpes: Sequence[float],
    fold_trades: Sequence[int],
    fold_mdds: Sequence[float],
    long_history_ok: bool,
    new_oos_ok: bool,
) -> GateInput:
    """폴드별 결과를 게이트 입력으로 집계한다(샤프 평균·MDD 최댓값)."""
    if (
        not fold_sharpes
        or len(fold_sharpes) != len(fold_trades)
        or len(fold_sharpes) != len(fold_mdds)
    ):
        raise ValueError(
            "fold_sharpes, fold_trades and fold_mdds must be non-empty and equal length"
        )
    return GateInput(
        oos_sharpe=sum(fold_sharpes) / len(fold_sharpes),
        folds=len(fold_sharpes),
        positive_folds=sum(1 for value in fold_sharpes if value > 0),
        min_trades_per_fold=min(fold_trades),
        max_mdd=max(abs(mdd) for mdd in fold_mdds) / 100.0,
        long_history_ok=long_history_ok,
        new_oos_ok=new_oos_ok,
    )


def resolve_execution_mode(_passed_gate: bool) -> ExecutorMode:
    """게이트 통과 여부와 무관하게 paper_only를 돌려준다."""
    return ExecutorMode.PAPER_ONLY


def config_fingerprint(payload: Mapping[str, object]) -> str:
    """설정의 정규화 SHA-256 지문(키 순서 무관)."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_manifest(gate: GateReport, config: Mapping[str, object]) -> dict[str, object]:
    """게이트 결과와 설정 지문을 담은 재현용 매니페스트."""
    return {
        "step": "D5",
        "executor_mode": ExecutorMode.PAPER_ONLY.value,
        "gate_passed": gate.passed,
        "gate_failures": list(gate.failures),
        "config_fingerprint": config_fingerprint(config),
        "config": dict(config),
    }
