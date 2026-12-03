"""DART PIT 전체 이력 as-of export CLI.

`--as-of`는 필수이며, 종목 범위를 생략하면 전체 종목을 export한다. 종료
코드는 정상 `0`, argparse 인자 오류 `2`, 실행 설정 오류(DB URL·코드
입력·DB 초기화/조회·쓰기) `4`다.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from scripts.collect_dart_pit import load_codes_input
from src.dart.export import export_dart_pit_from_store
from src.dart.store import DartStore, infer_schema, make_dart_engine

logger = logging.getLogger("autoresearchstock.dart")

EXIT_OK = 0
EXIT_CONFIG_ERROR = 4


def _build_parser() -> argparse.ArgumentParser:
    """CLI 인자 파서를 만든다."""
    parser = argparse.ArgumentParser(description="OpenDART PIT 전체 이력 as-of export")
    parser.add_argument(
        "--as-of",
        dest="as_of",
        type=date.fromisoformat,
        required=True,
        help="공시 접수일 상한 YYYY-MM-DD",
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--codes-file", type=Path, help="6자리 종목코드 JSON 배열 파일")
    source.add_argument(
        "--codes-from-cache",
        type=Path,
        help="pkl 캐시 디렉터리(파일명이 종목코드)",
    )
    parser.add_argument("--db-url", help="DB URL(미지정 시 DART_DB_URL, DB_URL)")
    parser.add_argument(
        "--revision-mode",
        choices=("restated_only", "as_filed"),
        default="restated_only",
        help="restated_only(Phase 1) 또는 as_filed(Phase 1.5)",
    )
    parser.add_argument("--out", type=Path, required=True, help="레코드 JSON 리스트 출력 경로")
    parser.add_argument(
        "--manifest",
        type=Path,
        help="manifest 출력 경로(미지정 시 <out>.manifest.json)",
    )
    return parser


def _resolve_db_url(db_url: str | None) -> str:
    """인자·`DART_DB_URL`·`DB_URL` 순으로 DB URL을 결정한다."""
    resolved = db_url or os.environ.get("DART_DB_URL") or os.environ.get("DB_URL")
    if not resolved:
        raise ValueError("db_url, DART_DB_URL or DB_URL is required")
    return resolved


def _resolve_codes(codes_file: Path | None, codes_from_cache: Path | None) -> list[str] | None:
    """종목 범위 입력을 읽는다. 둘 다 없으면 전체 종목(`None`)이다."""
    if codes_file is None and codes_from_cache is None:
        return None
    try:
        return load_codes_input(codes_file, codes_from_cache)
    except ValueError as exc:
        raise ValueError(f"failed to load codes: {exc}") from exc


def _write_summary(summary: dict[str, object]) -> None:
    """요약 JSON 한 줄을 표준출력에 쓴다."""
    sys.stdout.write(json.dumps(summary, ensure_ascii=False) + "\n")


async def run_export_cli(argv: Sequence[str] | None = None) -> int:
    """CLI 인자를 해석해 export를 실행하고 종료 코드를 돌려준다.

    Args:
        argv: `argparse` 인자 목록. `None`이면 `sys.argv[1:]`을 사용한다.
    """
    started = time.monotonic()
    args = _build_parser().parse_args(argv)
    try:
        db_url = _resolve_db_url(args.db_url)
        codes = _resolve_codes(args.codes_file, args.codes_from_cache)
    except ValueError as exc:
        logger.error("dart export config error: %s", exc)
        return EXIT_CONFIG_ERROR

    try:
        engine = make_dart_engine(db_url)
        store = DartStore(engine, schema=infer_schema(db_url))
    except Exception as exc:  # 잘못된 DB URL·미지원 방언 등 초기화 실패
        logger.error("dart export engine init failed type=%s", type(exc).__name__)
        return EXIT_CONFIG_ERROR

    try:
        manifest = await export_dart_pit_from_store(
            store,
            as_of=args.as_of,
            codes=codes,
            out_path=args.out,
            manifest_path=args.manifest,
            revision_mode=args.revision_mode,
        )
    except Exception as exc:  # 조회·쓰기 실패를 설정 오류 종료 코드로 변환
        logger.error("dart export failed type=%s", type(exc).__name__)
        return EXIT_CONFIG_ERROR
    finally:
        await engine.dispose()

    _write_summary(
        {
            "as_of": manifest.as_of,
            "record_count": manifest.record_count,
            "code_count": manifest.code_count,
            "sha256": manifest.sha256,
            "out": str(args.out),
            "elapsed": round(time.monotonic() - started, 3),
        }
    )
    return EXIT_OK


def main() -> None:
    """스크립트 진입점."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    raise SystemExit(asyncio.run(run_export_cli()))


if __name__ == "__main__":
    main()
