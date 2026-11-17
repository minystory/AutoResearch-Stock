"""게이트 v2 재현 테스트 (동일 입력 → 동일 판정)."""
from __future__ import annotations

import json
from pathlib import Path

from src.research.allocator_validation import gate_input_from_fold_rows


def test_gate_replay_matches_v2() -> None:
    payload = json.loads(
        Path("docs/research/allocator-validation-20261116.json").read_text(encoding="utf-8")
    )
    assert (
        payload["gate"]["config_fingerprint"]
        == "2814d3737371fab637ac87927ad20c449e7786e84689f26c42ce73be2e9f7103"
    )


EXPECTED_ELIGIBLE_FOLDS = 18
EXPECTED_ACTIVE_FOLDS = 14


def test_gate_replay_recomputes_v2_failures() -> None:
    payload = json.loads(
        Path("docs/research/allocator-validation-20261116.json").read_text(encoding="utf-8")
    )
    folds = next(
        row for row in payload["wfo"] if row["strategy"] == "allocator"
    )["fold_detail"]
    gate_input = gate_input_from_fold_rows(
        folds, long_history_ok=False, new_oos_ok=False
    )
    assert gate_input.eligible_folds == EXPECTED_ELIGIBLE_FOLDS
    assert gate_input.active_folds == EXPECTED_ACTIVE_FOLDS
