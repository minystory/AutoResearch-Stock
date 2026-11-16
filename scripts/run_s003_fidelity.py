"""S-003 live-fidelity 비교를 IS/OOS 구간으로 실행한다."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

import pandas as pd

from src.research.s003_fidelity import FIXED_BENCHMARK_CODES, run_fixed_lot


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--is-start", default="2021-01-01")
    ap.add_argument("--is-end", default="2023-12-31")
    ap.add_argument("--oos-start", default="2024-01-01")
    ap.add_argument("--oos-end", default="2026-10-31")
    args = ap.parse_args()

    prices: dict[str, pd.DataFrame] = {}
    missing = [
        code
        for code in FIXED_BENCHMARK_CODES
        if not (Path(args.data) / f"{code}.pkl").exists()
    ]
    if missing:
        raise SystemExit(f"missing fixed benchmark files: {missing}")
    for code in FIXED_BENCHMARK_CODES:
        df = pd.read_pickle(Path(args.data) / f"{code}.pkl")
        valid = (df[["open", "high", "low"]] > 0).all(axis=1)
        prices[code] = df.loc[valid]

    rows: dict[str, dict[str, float | int]] = {}
    for label, start, end in (
        ("is", args.is_start, args.is_end),
        ("oos", args.oos_start, args.oos_end),
    ):
        result = run_fixed_lot(prices, date.fromisoformat(start), date.fromisoformat(end))
        rows[label] = {
            "trades": len(result.trades),
            "net_pnl": result.net_pnl,
            "return_pct": result.return_pct,
        }

    with Path(args.out).open("w", encoding="utf-8") as fh:
        json.dump(rows, fh, indent=1, ensure_ascii=False)
    sys.stdout.write(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
