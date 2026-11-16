"""ETF 장기 프록시: 2015~2020 국면 분포와 MDD 흐름 산출 (수익과 혼합 금지)."""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import pandas as pd

from src.regime.state_machine import RegimeStateMachine, scan_regimes

COVERAGE_CUTOFF = "2015-01-15"


def etf_coverage_ok(path: str, start: str, end: str) -> bool:
    """ETF 파일이 [start, end] 구간을 덮으면 True(시작은 영업일 기준)."""
    if start > end:
        raise ValueError("start must not be after end")
    frame = pd.read_pickle(path)
    if not isinstance(frame.index, pd.DatetimeIndex) or frame.empty:
        return False
    if frame.index.min().date().isoformat() > COVERAGE_CUTOFF:
        return False
    days = [ts.date() for ts in frame.index]
    return min(days).isoformat() <= COVERAGE_CUTOFF and max(days).isoformat() >= end


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--etf-file", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--end", default="2020-12-31")
    args = ap.parse_args()

    if not etf_coverage_ok(args.etf_file, args.start, args.end):
        sys.stdout.write(f"coverage insufficient: {args.etf_file}\n")
        raise SystemExit(1)

    frame = pd.read_pickle(args.etf_file)
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    days = [ts.date() for ts in frame.index if start <= ts.date() <= end]
    states = scan_regimes(frame, days, RegimeStateMachine())
    dist = dict(Counter(state.phase.value for state in states.values()))
    window = frame.loc[args.start:args.end]
    peak = window["close"].cummax()
    max_mdd = float(((window["close"] - peak) / peak).min())

    payload = {
        "start": args.start,
        "end": args.end,
        "coverage_start": frame.index.min().date().isoformat(),
        "coverage_end": frame.index.max().date().isoformat(),
        "regime_distribution": dist,
        "max_mdd_pct": round(max_mdd * 100.0, 2),
        "note": "regime proxy only; not mixed with stock returns",
    }
    Path(args.out).write_text(
        json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    sys.stdout.write(json.dumps(payload, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
