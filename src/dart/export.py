"""DART PIT 전체 이력 as-of export · manifest 생성.

`fetch_history_for_export`가 돌려준 전체 이력을 동일 `(code, available_date)`
1건으로 축약해 JSON 리스트로 쓰고, 바이트 SHA-256과 스키마·개정 모드를 담은
manifest를 함께 남긴다.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from src.dart.schema import SCHEMA_VERSION
from src.dart.store import DartStore, ExportPitRow

REVISION_MODE = "restated_only"
REVISION_MODE_AS_FILED = "as_filed"
SOURCE = "dart"
_KST = timezone(timedelta(hours=9))


@dataclass(frozen=True, slots=True)
class ExportManifest:
    """export JSON과 함께 저장하는 무결성·재현성 manifest."""

    schema_version: str
    revision_mode: str
    as_of: str
    generated_at: str
    record_count: int
    code_count: int
    sha256: str
    source: str


def _export_sort_key(row: ExportPitRow) -> tuple[str, date, int, int, int]:
    """`(종목, 공시일, 사업연도 내림차순, CFS 우선, rcept_no 내림차순)` 정렬 키."""
    return (
        row.code,
        row.available_date,
        -row.bsns_year,
        0 if row.fs_div == "CFS" else 1,
        -int(row.rcept_no),
    )


def dedupe_and_sort_export_rows(rows: Sequence[ExportPitRow]) -> list[ExportPitRow]:
    """전체 이력을 정렬하고 동일 `(code, available_date)` 첫 건만 남긴다.

    추가로 종목별 공시일 오름차순으로 훑으며, 이미 내보낸 최신
    `(bsns_year, reprt_code)`보다 과거인 행은 제외한다. 늦게 접수된 과거
    사업연도 정정이 최신 사업연도를 덮어쓰는 것을 막는다(Phase 1 연간
    기준이므로 실질적으로 `bsns_year`가 기준).

    같은 공시일에 여러 사업연도가 섞이면 사업연도 내림차순 정렬로 최신
    사업연도를 먼저 남긴다. 기간 가드로 제외된 행은 동일자 키를 소모하지
    않도록 `seen` 추가를 가드 통과 뒤에 수행한다.
    """
    ordered = sorted(rows, key=_export_sort_key)
    seen: set[tuple[str, date]] = set()
    newest_period: dict[str, tuple[int, str]] = {}
    result: list[ExportPitRow] = []
    for row in ordered:
        period = (row.bsns_year, row.reprt_code)
        emitted_period = newest_period.get(row.code)
        if emitted_period is not None and period < emitted_period:
            continue
        key = (row.code, row.available_date)
        if key in seen:
            continue
        seen.add(key)
        if emitted_period is None or period > emitted_period:
            newest_period[row.code] = period
        result.append(row)
    return result


def _row_payload(row: ExportPitRow) -> dict[str, object]:
    """기존 로더가 읽는 4필드와 추적용 5필드를 담은 레코드로 변환한다."""
    return {
        "code": row.code,
        "available_date": row.available_date.isoformat(),
        "operating_income": row.operating_income,
        "debt_ratio": row.debt_ratio,
        "rcept_no": row.rcept_no,
        "bsns_year": row.bsns_year,
        "reprt_code": row.reprt_code,
        "fs_div": row.fs_div,
        "is_correction": row.is_correction,
    }


def _write_json(path: Path, payload: object) -> bytes:
    """JSON을 UTF-8로 쓰고 실제 기록한 바이트를 돌려준다."""
    data = (json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode(
        "utf-8"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def _generated_at_kst() -> str:
    """KST ISO 8601 생성 시각(초 단위)을 돌려준다."""
    return datetime.now(_KST).isoformat(timespec="seconds")


async def export_dart_pit_from_store(  # noqa: PLR0913 — export 설정 묶음
    store: DartStore,
    *,
    as_of: date,
    codes: Sequence[str] | None,
    out_path: Path,
    manifest_path: Path | None = None,
    revision_mode: str = REVISION_MODE,
) -> ExportManifest:
    """`rcept_dt <= as_of` 전체 이력을 중복 제거해 JSON·manifest로 저장한다.

    Args:
        store: DART PIT 저장소.
        as_of: 공시 접수일 상한(포함).
        codes: export 대상 종목코드. `None`이면 전체 종목.
        out_path: 레코드 JSON 리스트 출력 경로.
        manifest_path: manifest 출력 경로. `None`이면 `out_path`의
            접미사를 `.manifest.json`으로 바꾼 경로.
        revision_mode: `restated_only`(Phase 1) 또는 `as_filed`(Phase 1.5,
            정정된 기업-연도는 원공시, 나머지는 restated 값으로 병합).

    Returns:
        방금 기록한 manifest.
    """
    if revision_mode == REVISION_MODE_AS_FILED:
        asfiled_rows = await store.fetch_asfiled_history_for_export(codes, as_of)
        covered = {(row.code, row.bsns_year) for row in asfiled_rows}
        restated_rows = await store.fetch_history_for_export(codes, as_of)
        rows = asfiled_rows + [
            row for row in restated_rows if (row.code, row.bsns_year) not in covered
        ]
    elif revision_mode == REVISION_MODE:
        rows = await store.fetch_history_for_export(codes, as_of)
    else:
        raise ValueError(f"unsupported revision_mode: {revision_mode}")
    exported = dedupe_and_sort_export_rows(rows)
    data = _write_json(out_path, [_row_payload(row) for row in exported])
    manifest = ExportManifest(
        schema_version=SCHEMA_VERSION,
        revision_mode=revision_mode,
        as_of=as_of.isoformat(),
        generated_at=_generated_at_kst(),
        record_count=len(exported),
        code_count=len({row.code for row in exported}),
        sha256=hashlib.sha256(data).hexdigest(),
        source=SOURCE,
    )
    target = manifest_path if manifest_path is not None else out_path.with_suffix(".manifest.json")
    _write_json(target, asdict(manifest))
    return manifest
