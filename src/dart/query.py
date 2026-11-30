"""`dart` PIT 읽기 전용 API.

`load_pit_fundamentals`는 호출자가 엔진을 주지 않으면 `db_url`(또는
`DART_DB_URL`/`DB_URL`)로 임시 엔진을 만들어 as-of 조회 후 정리한다.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from datetime import date

from sqlalchemy.ext.asyncio import AsyncEngine

from src.collector.investor_flow import PitFundamentalRecord
from src.dart.store import DartStore, infer_schema, make_dart_engine


async def load_pit_fundamentals(
    codes: Sequence[str],
    as_of: date,
    *,
    db_url: str | None = None,
    engine: AsyncEngine | None = None,
    schema: str | None = None,
) -> list[PitFundamentalRecord]:
    """`as_of` 시점 기준 종목별 최신 PIT 재무 레코드를 읽는다.

    Args:
        codes: 6자리 종목코드 목록.
        as_of: 공개일 기준일(접수일이 이 날짜 이하인 공시만 사용).
        db_url: DB URL. 미지정 시 `DART_DB_URL` → `DB_URL` 순으로 사용한다.
        engine: 기존 비동기 엔진. 주어지면 소유하지 않으므로 dispose하지 않는다.
        schema: 스키마 이름. 미지정 시 URL에서 추론한다(SQLite는 `None`).

    Returns:
        종목별 최신 `PitFundamentalRecord` 목록.
    """
    resolved_url = db_url or os.environ.get("DART_DB_URL") or os.environ.get("DB_URL")
    owned_engine: AsyncEngine | None = None
    if engine is None:
        if not resolved_url:
            raise ValueError("db_url, engine, DART_DB_URL or DB_URL is required")
        owned_engine = make_dart_engine(resolved_url)
        active_engine = owned_engine
        resolved_schema = schema if schema is not None else infer_schema(resolved_url)
    else:
        active_engine = engine
        resolved_schema = schema if schema is not None else infer_schema(str(engine.url))
    try:
        store = DartStore(active_engine, schema=resolved_schema)
        return await store.query_as_of_pit(codes, as_of)
    finally:
        if owned_engine is not None:
            await owned_engine.dispose()
