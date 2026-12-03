"""PIT export JSON 검증·스모크 CLI.

`export_dart_pit.py`가 만든 JSON을 읽어 구조·중복·결측·사업연도 분포를
검사하고, 요청 시 실제 가격 캐시로 `panel_pit_quality` 스모크까지 수행한다.
종료 코드는 정상 `0`, 검증 실패 `2`, 입력·실행 오류 `4`다.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from scripts.run_edge_discovery import load_pit_records

EXIT_OK = 0
EXIT_INVALID = 2
EXIT_ERROR = 4


def _build_parser() -> argparse.ArgumentParser:
    """CLI 파서를 만든다."""
    parser = argparse.ArgumentParser(description="DART PIT export JSON 검증")
    parser.add_argument("--in", dest="input_path", type=Path, required=True)
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path("data/shared_cache/krx_stocks_v3"),
        help="패널 스모크용 가격 캐시 디렉터리",
    )
    parser.add_argument(
        "--panel-codes",
        type=int,
        default=0,
        help="패널 스모크에 쓸 종목 수(0이면 생략)",
    )
    parser.add_argument("--max-debt-ratio", type=float, default=300.0)
    return parser


def validate_export(raw: object) -> dict[str, Any]:
    """export JSON 목록의 구조·중복·결측을 검사한다."""
    if not isinstance(raw, list):
        raise ValueError("pit export must be a JSON list")
    if not raw:
        raise ValueError("pit export is empty")

    keys: set[tuple[str, str]] = set()
    duplicates = 0
    fiscal: Counter[int] = Counter()
    null_debt = 0
    null_income = 0
    early = 0
    min_date: date | None = None
    max_date: date | None = None

    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("pit record must be an object")
        code = str(item.get("code", "")).strip()
        if not code:
            raise ValueError("pit record missing code")
        available = date.fromisoformat(str(item["available_date"]))
        year = int(item["bsns_year"])
        key = (code, available.isoformat())
        if key in keys:
            duplicates += 1
        keys.add(key)
        fiscal[year] += 1
        null_debt += item.get("debt_ratio") is None
        null_income += item.get("operating_income") is None
        if available < date(year, 12, 31):
            early += 1
        min_date = available if min_date is None or available < min_date else min_date
        max_date = available if max_date is None or available > max_date else max_date

    per_code = Counter(str(item["code"]) for item in raw)
    counts = sorted(per_code.values())
    return {
        "record_count": len(raw),
        "code_count": len(per_code),
        "duplicate_keys": duplicates,
        "null_debt_ratio": null_debt,
        "null_operating_income": null_income,
        "fiscal_years": {str(year): count for year, count in sorted(fiscal.items())},
        "available_before_dec31": early,
        "available_date_min": None if min_date is None else min_date.isoformat(),
        "available_date_max": None if max_date is None else max_date.isoformat(),
        "per_code_min": counts[0],
        "per_code_median": counts[len(counts) // 2],
        "per_code_max": counts[-1],
        "ok": duplicates == 0,
    }


def panel_smoke(
    records: Sequence[Any],
    *,
    cache_dir: Path,
    panel_codes: int,
    max_debt_ratio: float,
) -> dict[str, Any] | None:
    """실제 가격 캐시 일부로 `panel_pit_quality` 스모크를 수행한다."""
    if panel_codes <= 0:
        return None

    import pandas as pd  # noqa: PLC0415 — 패널 스모크에서만 필요

    from scripts.run_hybrid_v3 import _normalize_ohlcv_index  # noqa: PLC0415
    from src.rule_engine.factor_library import panel_pit_quality  # noqa: PLC0415

    code_set = {record.code for record in records}
    prices: dict[str, Any] = {}
    for path in sorted(cache_dir.glob("*.pkl")):
        if path.stem not in code_set:
            continue
        frame = _normalize_ohlcv_index(pd.read_pickle(path))
        if not frame.empty:
            prices[path.stem] = frame
        if len(prices) >= panel_codes:
            break
    if not prices:
        return {"codes": [], "shape": [0, 0], "non_null": 0, "negative": 0}

    days = sorted({day.date() for frame in prices.values() for day in frame.index})
    panel = panel_pit_quality(prices, days, records, max_debt_ratio=max_debt_ratio)
    return {
        "codes": sorted(prices),
        "shape": [int(panel.shape[0]), int(panel.shape[1])],
        "non_null": int(panel.notna().sum().sum()),
        "negative": int((panel < 0).sum().sum()),
    }


def main(argv: Sequence[str] | None = None) -> None:
    """스크립트 진입점."""
    args = _build_parser().parse_args(argv)
    try:
        raw = json.loads(args.input_path.read_text(encoding="utf-8"))
        summary = validate_export(raw)
        records = load_pit_records(str(args.input_path))
        summary["panel"] = panel_smoke(
            records,
            cache_dir=args.cache_dir,
            panel_codes=args.panel_codes,
            max_debt_ratio=args.max_debt_ratio,
        )
    except (OSError, ValueError, KeyError) as exc:
        sys.stderr.write(f"invalid pit export: {exc}\n")
        raise SystemExit(EXIT_ERROR) from exc

    sys.stdout.write(json.dumps(summary, ensure_ascii=False) + "\n")
    raise SystemExit(EXIT_OK if summary["ok"] else EXIT_INVALID)


if __name__ == "__main__":
    main()
