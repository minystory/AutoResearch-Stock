"""검증 JSON의 WFO 폴드에서 allocator 게이트를 계산해 기록한다."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from src.research.allocator_validation import (
    build_manifest,
    evaluate_gate,
    gate_input_from_fold_rows,
)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json-path", required=True)
    ap.add_argument("--slots-per-leg", type=int, default=2)
    ap.add_argument("--avg-hold-days", type=float, default=14.6)
    ap.add_argument("--long-history-ok", action="store_true")
    ap.add_argument("--new-oos-ok", action="store_true")
    args = ap.parse_args()

    path = Path(args.json_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    folds = next(
        row for row in payload["wfo"] if row["strategy"] == "allocator"
    )["fold_detail"]
    gate_input = gate_input_from_fold_rows(
        folds,
        long_history_ok=args.long_history_ok,
        new_oos_ok=args.new_oos_ok,
        avg_hold_days=args.avg_hold_days,
        slots_per_leg=args.slots_per_leg,
    )
    report = evaluate_gate(gate_input)
    manifest = build_manifest(
        report,
        {
            "market": "102110",
            "policy": "fixed",
            "step": "D5",
            "slots_per_leg": args.slots_per_leg,
            "avg_hold_days": args.avg_hold_days,
            "eligible_folds": gate_input.eligible_folds,
            "active_folds": gate_input.active_folds,
            "positive_active_folds": gate_input.positive_active_folds,
            "trades_shortfall_folds": gate_input.trades_shortfall_folds,
            "max_mdd": round(gate_input.max_mdd, 4),
            "long_history_ok": gate_input.long_history_ok,
            "new_oos_ok": gate_input.new_oos_ok,
        },
    )
    payload["gate"] = manifest
    path.write_text(
        json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    sys.stdout.write(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
