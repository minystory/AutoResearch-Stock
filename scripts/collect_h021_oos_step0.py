"""H-021 OOS 확장 데이터 병합·무결성 감사 스크립트 (수익률 미열람).

기존 IS 동결 export(`dart_pit_qmj_h005_is.json`, `pit_mcap_h005_is.json`)를 보존한 채
2024~2026 OpenDART/KIS 수집 원본을 병합해 `*_h021_full.json`을 생성하고,
PIT 스냅샷 유니버스가 IS 구간에서 Stage 1과 완전히 동일함을 단언한다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import structlog

from src.collector.dart_qmj_pit import (
    PERIOD_ORDER,
    ShareCountPitRecord,
    compute_pit_mcap_universe,
)

DEFAULT_IS_QMJ = Path("data/exports/dart_pit_qmj_h005_is.json")
DEFAULT_RAW_QMJ = Path("data/exports/h021_oos_tmp/dart_pit_qmj_h021_raw.json")
DEFAULT_IS_MCAP = Path("data/exports/pit_mcap_h005_is.json")
DEFAULT_RAW_MCAP = Path("data/exports/h021_oos_tmp/pit_mcap_h021_raw.json")
DEFAULT_OUT_QMJ = Path("data/exports/dart_pit_qmj_h021_full.json")
DEFAULT_OUT_MCAP = Path("data/exports/pit_mcap_h021_full.json")
DEFAULT_OUT_AUDIT = Path("data/exports/h021_oos_merge_audit.json")
DEFAULT_IS_END = date(2023, 12, 31)
DEFAULT_SNAPSHOT_BOUNDARY = date(2023, 11, 16)
DEFAULT_END = date(2026, 12, 2)
OOS_YEAR_START = 2024
logger = structlog.get_logger(__name__)


def _atomic_write_json(path: Path, payload: object) -> str:
    """JSON 직렬화 후 원자적으로 저장하고 SHA-256 다이제스트를 반환한다."""
    raw_bytes = (
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp")
    try:
        tmp.write_bytes(raw_bytes)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return hashlib.sha256(raw_bytes).hexdigest()


def _parse_qmj_records(payload: object) -> list[dict[str, Any]]:
    raw_items: object = (
        payload.get("records", []) if isinstance(payload, Mapping) else payload
    )
    if not isinstance(raw_items, list):
        raise SystemExit("QMJ export must be a JSON list or dict with records")
    return [dict(item) for item in raw_items if isinstance(item, Mapping)]


def merge_qmj_records(
    is_records: Sequence[Mapping[str, Any]],
    raw_records: Sequence[Mapping[str, Any]],
    *,
    is_end: date,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """IS 동결 레코드를 보존하고 ``available_date > is_end`` 확장분만 병합한다."""
    merged: dict[tuple[object, ...], dict[str, Any]] = {}
    for item in is_records:
        rec = dict(item)
        key = (
            rec.get("code"),
            int(rec.get("bsns_year", 0)),
            rec.get("reprt_code"),
            rec.get("fs_div"),
            rec.get("rcept_no"),
            rec.get("available_date"),
        )
        merged[key] = rec
    is_count = len(merged)
    raw_kept = 0
    raw_skipped_is_window = 0
    for item in raw_records:
        rec = dict(item)
        try:
            avail = date.fromisoformat(str(rec.get("available_date")))
        except ValueError:
            continue
        if avail <= is_end:
            raw_skipped_is_window += 1
            continue
        key = (
            rec.get("code"),
            int(rec.get("bsns_year", 0)),
            rec.get("reprt_code"),
            rec.get("fs_div"),
            rec.get("rcept_no"),
            rec.get("available_date"),
        )
        if key in merged:
            continue
        merged[key] = rec
        raw_kept += 1
    expected_is = {
        (
            rec.get("code"),
            str(rec.get("bsns_year")),
            rec.get("reprt_code"),
            rec.get("fs_div"),
            rec.get("rcept_no"),
            rec.get("available_date"),
        )
        for rec in is_records
    }
    merged_keys = {
        (
            rec.get("code"),
            str(rec.get("bsns_year")),
            rec.get("reprt_code"),
            rec.get("fs_div"),
            rec.get("rcept_no"),
            rec.get("available_date"),
        )
        for rec in merged.values()
    }
    is_preserved = expected_is.issubset(merged_keys)
    if not is_preserved:
        raise SystemExit("QMJ merge dropped Stage 1 IS records")
    ordered = sorted(
        merged.values(),
        key=lambda r: (
            str(r.get("code", "")),
            int(r.get("bsns_year", 0)),
            PERIOD_ORDER.get(str(r.get("reprt_code", "")), 0),
            str(r.get("fs_div", "")),
            str(r.get("available_date", "")),
            str(r.get("rcept_no", "")),
        ),
    )
    oos_years: dict[str, int] = {}
    for rec in ordered:
        yr = int(rec.get("bsns_year", 0))
        if yr >= OOS_YEAR_START:
            oos_years[str(yr)] = oos_years.get(str(yr), 0) + 1
    audit = {
        "is_record_count": is_count,
        "raw_record_count": len(raw_records),
        "raw_skipped_is_window": raw_skipped_is_window,
        "raw_extension_added": raw_kept,
        "merged_record_count": len(ordered),
        "merged_code_count": len({str(r.get("code")) for r in ordered}),
        "is_records_preserved": is_preserved,
        "years_2024_plus_record_counts": dict(sorted(oos_years.items())),
    }
    return ordered, audit


def _parse_unadjusted_closes(
    raw_closes: Mapping[str, Any],
) -> dict[str, dict[date, float]]:
    out: dict[str, dict[date, float]] = {}
    for code, day_map in raw_closes.items():
        if not isinstance(day_map, Mapping):
            continue
        parsed: dict[date, float] = {}
        for day_iso, px_raw in day_map.items():
            px = float(px_raw)
            if math.isfinite(px) and px > 0.0:
                parsed[date.fromisoformat(str(day_iso))] = px
        out[str(code)] = parsed
    return out


def _format_unadjusted_closes(
    unadj: Mapping[str, Mapping[date, float]],
) -> dict[str, dict[str, float]]:
    return {
        code: {d.isoformat(): float(px) for d, px in sorted(day_map.items())}
        for code, day_map in sorted(unadj.items())
    }


def _share_sort_key(rec: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        str(rec.get("code", "")),
        int(rec.get("bsns_year", 0)),
        PERIOD_ORDER.get(str(rec.get("reprt_code", "")), 0),
        str(rec.get("available_date", "")),
        str(rec.get("rcept_no", "")),
    )


def merge_mcap_exports(  # noqa: PLR0912, PLR0915 — IS 보존·OOS 병합·무결성 단언 계약
    is_payload: Mapping[str, Any],
    raw_payload: Mapping[str, Any],
    *,
    snapshot_boundary: date,
    end: date,
    is_end: date = DEFAULT_IS_END,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """IS 스냅샷·원주가·주식총수를 보존하고 OOS 스냅샷 확장분만 병합·검증한다."""
    is_unadj = _parse_unadjusted_closes(is_payload["unadjusted_closes"])
    raw_unadj = _parse_unadjusted_closes(raw_payload["unadjusted_closes"])

    merged_unadj: dict[str, dict[date, float]] = {}
    for code, is_map in is_unadj.items():
        dates: dict[date, float] = {
            d: px for d, px in is_map.items() if d <= snapshot_boundary
        }
        raw_map = raw_unadj.get(code, {})
        for d, px in raw_map.items():
            if snapshot_boundary < d <= end:
                dates[d] = px
        if dates:
            merged_unadj[code] = dates
    is_codes = set(is_unadj)
    for code, raw_map in raw_unadj.items():
        if code in is_codes:
            continue
        oos_dates = {
            d: px for d, px in raw_map.items() if snapshot_boundary < d <= end
        }
        if oos_dates:
            merged_unadj[code] = oos_dates

    is_share = [dict(r) for r in is_payload.get("share_records", [])]
    raw_share = [dict(r) for r in raw_payload.get("share_records", [])]
    is_share_codes = {str(r.get("code")) for r in is_share}
    by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
    for rec in is_share:
        key = (
            rec.get("code"),
            int(rec.get("bsns_year", 0)),
            rec.get("reprt_code"),
            rec.get("rcept_no"),
            rec.get("available_date"),
        )
        by_key[key] = rec
    dropped_is_window_old_codes = 0
    for rec in raw_share:
        code = str(rec.get("code"))
        try:
            avail = date.fromisoformat(str(rec.get("available_date")))
        except ValueError:
            continue
        # 기존 IS 종목의 IS 기간 신규 레코드는 Stage 1 스냅샷을 변화시키므로 제외한다.
        # 신규 종목은 IS 날짜 원주가가 없어 무해하며, OOS 초기 스냅샷 적합성에 필요하다.
        if code in is_share_codes and avail <= is_end:
            dropped_is_window_old_codes += 1
            continue
        key = (
            rec.get("code"),
            int(rec.get("bsns_year", 0)),
            rec.get("reprt_code"),
            rec.get("rcept_no"),
            rec.get("available_date"),
        )
        by_key.setdefault(key, rec)
    ordered_shares = sorted(by_key.values(), key=_share_sort_key)

    snap_dates = sorted({d for m in merged_unadj.values() for d in m})
    is_snaps = sorted(d for d in snap_dates if d <= snapshot_boundary)
    oos_snaps = sorted(d for d in snap_dates if d > snapshot_boundary)
    if not is_snaps or not oos_snaps:
        raise SystemExit("Merged MCap must include both IS and OOS snapshot dates")

    def _share_objs(items: Sequence[Mapping[str, Any]]) -> list[ShareCountPitRecord]:
        return [ShareCountPitRecord.from_dict(item) for item in items]

    is_pit = compute_pit_mcap_universe(
        _share_objs(is_share), is_unadj, is_snaps, top_n=150
    )
    merged_pit_is = compute_pit_mcap_universe(
        _share_objs(ordered_shares), merged_unadj, is_snaps, top_n=150
    )
    universe_equal = is_pit.top_n_universe == merged_pit_is.top_n_universe
    mcap_equal = True
    for snap in is_snaps:
        left = is_pit.mcap_by_day.get(snap, {})
        right = merged_pit_is.mcap_by_day.get(snap, {})
        if set(left) != set(right):
            mcap_equal = False
            break
        if any(
            not math.isclose(left[c], right[c], rel_tol=1e-12, abs_tol=1e-6) for c in left
        ):
            mcap_equal = False
            break
    if not (universe_equal and mcap_equal):
        raise SystemExit(
            f"MCap IS snapshot regression detected: universe_equal={universe_equal}, "
            f"mcap_equal={mcap_equal}"
        )

    raw_seed = raw_payload.get("seed_codes", [])
    is_seed = is_payload.get("seed_codes", [])
    seed_codes = sorted(
        {str(c) for c in raw_seed if str(c)} | {str(c) for c in is_seed if str(c)}
    )
    is_cov = float(is_payload.get("coverage", 0.0))
    raw_cov = float(raw_payload.get("coverage", 0.0))
    merged_payload: dict[str, Any] = {
        "schema_version": "1",
        "as_of": end.isoformat(),
        "seed_codes": seed_codes,
        "coverage": round(min(is_cov, raw_cov), 6),
        "share_records": ordered_shares,
        "unadjusted_closes": _format_unadjusted_closes(merged_unadj),
    }
    audit = {
        "is_snapshot_count": len(is_snaps),
        "oos_snapshot_count": len(oos_snaps),
        "snapshot_dates_total": len(snap_dates),
        "first_snapshot": snap_dates[0].isoformat(),
        "last_snapshot": snap_dates[-1].isoformat(),
        "oos_snapshot_dates": [d.isoformat() for d in oos_snaps],
        "is_unadjusted_code_count": len(is_unadj),
        "raw_unadjusted_code_count": len(raw_unadj),
        "merged_unadjusted_code_count": len(merged_unadj),
        "merged_share_record_count": len(ordered_shares),
        "is_share_record_count": len(is_share),
        "dropped_raw_is_window_old_code_records": dropped_is_window_old_codes,
        "new_seed_codes": len(set(seed_codes) - {str(c) for c in is_seed}),
        "is_coverage": round(is_cov, 6),
        "raw_full_coverage": round(raw_cov, 6),
        "is_snapshot_universe_equal": universe_equal,
        "is_snapshot_mcap_equal": mcap_equal,
        "is_universe_snapshot_sizes": sorted(
            {len(v) for v in is_pit.top_n_universe.values()}
        ),
    }
    return merged_payload, audit


def _read_optional_manifest(path: Path) -> dict[str, Any]:
    manifest_path = path.with_suffix(".manifest.json")
    if not manifest_path.is_file():
        return {}
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return dict(raw) if isinstance(raw, Mapping) else {}


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Merge H-021 IS exports with OOS extension")
    parser.add_argument("--is-qmj", type=Path, default=DEFAULT_IS_QMJ)
    parser.add_argument("--raw-qmj", type=Path, default=DEFAULT_RAW_QMJ)
    parser.add_argument("--is-mcap", type=Path, default=DEFAULT_IS_MCAP)
    parser.add_argument("--raw-mcap", type=Path, default=DEFAULT_RAW_MCAP)
    parser.add_argument("--out-qmj", type=Path, default=DEFAULT_OUT_QMJ)
    parser.add_argument("--out-mcap", type=Path, default=DEFAULT_OUT_MCAP)
    parser.add_argument("--out-audit", type=Path, default=DEFAULT_OUT_AUDIT)
    parser.add_argument("--is-end", default=DEFAULT_IS_END.isoformat())
    parser.add_argument("--snapshot-boundary", default=DEFAULT_SNAPSHOT_BOUNDARY.isoformat())
    parser.add_argument("--end", default=DEFAULT_END.isoformat())
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> None:
    args = _parse_args(argv)
    is_end = date.fromisoformat(args.is_end)
    boundary = date.fromisoformat(args.snapshot_boundary)
    end = date.fromisoformat(args.end)
    for label, path in (
        ("is_qmj", args.is_qmj),
        ("raw_qmj", args.raw_qmj),
        ("is_mcap", args.is_mcap),
        ("raw_mcap", args.raw_mcap),
    ):
        if not path.is_file():
            raise SystemExit(f"[H-021 merge] 입력 파일 부재({label}): {path}")

    is_qmj_records = _parse_qmj_records(json.loads(args.is_qmj.read_text(encoding="utf-8")))
    raw_qmj_records = _parse_qmj_records(
        json.loads(args.raw_qmj.read_text(encoding="utf-8"))
    )
    merged_qmj, qmj_audit = merge_qmj_records(
        is_qmj_records, raw_qmj_records, is_end=is_end
    )
    raw_qmj_manifest = _read_optional_manifest(args.raw_qmj)
    qmj_digest = _atomic_write_json(args.out_qmj, merged_qmj)
    qmj_manifest = {
        "schema_version": "1",
        "source": "opendart_fnlttMultiAcnt_qmj_h005_is+full_oos_merge",
        "as_of": end.isoformat(),
        "record_count": len(merged_qmj),
        "code_count": qmj_audit["merged_code_count"],
        "coverage": raw_qmj_manifest.get("coverage"),
        "sha256": qmj_digest,
        "is_record_count": qmj_audit["is_record_count"],
        "oos_extension_records": qmj_audit["raw_extension_added"],
        "is_records_preserved": qmj_audit["is_records_preserved"],
    }
    _atomic_write_json(args.out_qmj.with_suffix(".manifest.json"), qmj_manifest)

    is_mcap_payload = json.loads(args.is_mcap.read_text(encoding="utf-8"))
    raw_mcap_payload = json.loads(args.raw_mcap.read_text(encoding="utf-8"))
    merged_mcap, mcap_audit = merge_mcap_exports(
        is_mcap_payload,
        raw_mcap_payload,
        snapshot_boundary=boundary,
        end=end,
        is_end=is_end,
    )
    mcap_digest = _atomic_write_json(args.out_mcap, merged_mcap)
    raw_mcap_manifest = _read_optional_manifest(args.raw_mcap)
    mcap_manifest = {
        "schema_version": "1",
        "as_of": end.isoformat(),
        "sha256": mcap_digest,
        "coverage": merged_mcap["coverage"],
        "code_count": mcap_audit["merged_unadjusted_code_count"],
        "rebalance_dates": mcap_audit["snapshot_dates_total"],
        "is_snapshot_count": mcap_audit["is_snapshot_count"],
        "oos_snapshot_count": mcap_audit["oos_snapshot_count"],
        "delisted_fallback_codes": raw_mcap_manifest.get("delisted_fallback_codes"),
        "is_coverage": mcap_audit["is_coverage"],
        "raw_full_coverage": mcap_audit["raw_full_coverage"],
        "is_snapshot_universe_equal": mcap_audit["is_snapshot_universe_equal"],
        "is_snapshot_mcap_equal": mcap_audit["is_snapshot_mcap_equal"],
        "new_seed_codes": mcap_audit["new_seed_codes"],
    }
    _atomic_write_json(args.out_mcap.with_suffix(".manifest.json"), mcap_manifest)

    audit = {
        "qmj": {
            **qmj_audit,
            "is_sha256": _sha256_file(args.is_qmj),
            "raw_sha256": _sha256_file(args.raw_qmj),
            "full_sha256": qmj_digest,
        },
        "mcap": {
            **mcap_audit,
            "is_sha256": _sha256_file(args.is_mcap),
            "raw_sha256": _sha256_file(args.raw_mcap),
            "full_sha256": mcap_digest,
        },
    }
    _atomic_write_json(args.out_audit, audit)
    logger.info(
        "h021_oos_merge_complete",
        qmj_records=len(merged_qmj),
        qmj_extension=qmj_audit["raw_extension_added"],
        mcap_codes=mcap_audit["merged_unadjusted_code_count"],
        snapshots=mcap_audit["snapshot_dates_total"],
        is_universe_equal=mcap_audit["is_snapshot_universe_equal"],
    )


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1_048_576), b""):
            h.update(chunk)
    return h.hexdigest()


if __name__ == "__main__":
    main(sys.argv[1:])
