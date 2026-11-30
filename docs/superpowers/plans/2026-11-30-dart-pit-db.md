# DART PIT PostgreSQL 저장·수집 (Phase 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** OpenDART 정기공시 목록(`list.json`)·기업코드(`corpCode.xml`)·재무제표(`fnlttSinglAcntAll.json`)를 공시 접수일(`rcept_dt`) 기준 PIT 데이터로 PostgreSQL `dart` 스키마에 멱등 수집·보관하고, `--as-of` 전체 이력 JSON + manifest를 export해 기존 `run_hybrid_v3.py --pit-file` 및 `load_pit_records` 계약에 공급한다.

**Architecture:** 앱 ORM(`src/database/models.py`)과 분리된 독립 `MetaData(schema="dart")` 및 Alembic 마이그레이션(`0002_dart_pit_tables.py`)을 두고, SQLite 테스트용 `schema=None` 테이블 팩토리(`create_dart_tables`)를 제공한다. 쓰기는 async SQLAlchemy Core 기반 `DartStore`와 수집기(`census.py`, `collector.py`)·CLI(`scripts/collect_dart_pit.py`, 선택 `scripts/import_dart_pit.py`)만 수행하며, 읽기는 윈도우 함수 기반 `src/dart/query.py`와 `scripts/export_dart_pit.py`로 격리한다.

**Tech Stack:** Python 3.13+, SQLAlchemy 2.0+ (asyncpg / aiosqlite), Alembic 1.14+, httpx 0.28+, pytest / pytest-asyncio, Ruff, mypy (`strict = true`).

**Spec:** `docs/superpowers/specs/2026-11-30-dart-pit-db-design.md`

## Global Constraints

- **S-003 / 보호 파일 동결**: `trading_engine/`(S-003), `src/main.py`, `src/core/settings.py`, `pyproject.toml`, `docker-compose.yml`, `Dockerfile`, `.env.example`, `.opencode/opencode.json`, `.github/workflows/ci.yml`, `src/database/models.py`, `src/collector/fundamental.py`, `src/collector/price.py`, `scripts/run_edge_discovery.py`, `scripts/run_hybrid_v3.py`는 0줄 변경 유지.
- **OOS 및 기준선 불변**: `2024-01-01` 이후 OOS 평가 차단 유지, 기존 2026-11 IS 기준선(`docs/research/hybrid-v3-is-20261130.*`, `experiment_ledger.jsonl`) 덮어쓰기 및 사후 파라미터 튜닝 금지.
- **Phase 1 범위 고정**: `revision_mode = "restated_only"`, 기본 보고서 `reprt_code = "11011"`(연간), 정정 Census(`list.json`) 포함, MCP·멀티테넌시·공시 본문 저장·as-filed 원문 복원(`document.xml`/`fnlttXbrl`) 제외.
- **P0 코딩 규칙**: `# type: ignore[...]` 금지(`mypy --strict` 0 errors), 빈 `except` 블록 금지, `print()` 금지(`T20` — `logging.getLogger("autoresearchstock.dart")` 및 `sys.stdout.write` 사용), `from __future__ import annotations` 필수, 줄 길이 100, 코드 주석·docstring 한국어 작성(식별자/경로/명령어/API명 영문 유지).
- **시크릿 보호**: `DART_API_KEY`는 환경변수에서만 읽고(`require_dart_api_key`), `source_url`·로그·JSON·manifest에 `crtfc_key` 및 DB URL 자격증명 절대 미노출.
- **추가 의존성 금지**: 기존 `sqlalchemy`, `asyncpg`, `aiosqlite`, `alembic`, `httpx`, `pytest` 외 신규 패키지 추가 금지.
- **시간 표기**: `generated_at` 등 산출물 타임스탬프는 KST(`Asia/Seoul`, `+09:00`) 오프셋 명시 ISO 8601(`datetime.now(ZoneInfo("Asia/Seoul")).isoformat()`).
- **기존 계약 호환**: `src/collector/dart_pit.py`의 `parse_fnltt_rows`, `parse_corp_code_xml`, `CAPITAL_IMPAIRED_DEBT_RATIO`, `src/collector/investor_flow.py`의 `PitFundamentalRecord`, `scripts/run_edge_discovery.py`의 `load_pit_records`와 `filter_pit_fundamentals` 계약 100% 보존.

## Review Focus

1. **SQLite `BigInteger` PK 자동 증가 실패 및 `schema="dart"` 비호환**: SQLite는 `BIGINT PRIMARY KEY`를 rowid 별칭으로 취급하지 않아 `filing_id`/`event_id` 삽입 시 `NOT NULL constraint failed`가 발생하며 `schema="dart"`도 동작하지 않는다 → `BigInteger().with_variant(Integer(), "sqlite")` 및 `create_dart_tables(schema=None)`로 해결하고 Task 1·Task 2의 `test_insert_filing_auto_increments_surrogate_pk_on_sqlite`에서 검증한다.
2. **`fnlttSinglAcntAll` 응답 내 `rcept_no` 누락·형식 오류·잘못된 날짜**: `rcept_no`가 공백·14자리 미만·비숫자·존재하지 않는 날짜(`20230230`)일 때 `list.json`으로 추정하거나 `filing`을 생성하면 안 되고 오류 상태로 기록해야 한다 → Task 4의 `test_collect_financial_rejects_missing_or_malformed_rcept_no`에서 검증한다.
3. **동일 `(code, available_date)` 내 CFS/OFS 또는 복수 정정공시의 Export 중복, 룩어헤드, 늦은 과거 사업연도 정정**: `load_pit_records`와 `panel_pit_quality`는 날짜 정렬에 의존하므로 export가 최신-only이거나 OFS가 CFS를 덮어쓰면 룩어헤드 또는 비결정적 품질 왜곡이 생긴다 → 전체 이력(`rcept_dt <= as_of`) 출력 + 동일 `(code, available_date)`에서 `CFS` 우선·`rcept_no DESC` 1건 축약을 Task 6의 `test_export_dedupes_same_day_with_cfs_priority_and_keeps_full_history`에서 검증한다. 최종 리뷰 정정(스펙 §4.2.3/§5.2): 최신 사업연도 우선 정렬(`bsns_year DESC`)을 query·view에 적용하고, export는 공시일 오름차순으로 이미 내보낸 최신 `(bsns_year, reprt_code)`보다 과거인 행을 제외한다. 늦게 접수된 과거 사업연도 정정(FY2016 정정이 FY2017 뒤에 접수)이 최신값으로 선택되는 결함 방지.
4. **동시 요청(`concurrency=4`)과 일일 쿼터(`18,000`) 경계 경쟁 및 OpenDART `020` 재시도 금지**: 잔여 쿼터가 1일 때 다수 코루틴이 동시에 선검사 후 증가하면 한도를 초과할 수 있고 `020` 응답 시 재시도하면 안 된다 → 단일 SQL 조건부 증가(`request_count < max_requests ... RETURNING`)와 `020` 무재시도 즉시 중단을 Task 2의 `test_quota_atomic_increment_blocks_concurrent_overshoot` 및 Task 4의 `test_client_retries_5xx_and_429_but_aborts_immediately_on_status_020`에서 검증한다.
5. **시크릿(`DART_API_KEY`, DB URL 비밀번호) 유출 경로**: HTTP 예외 메시지, `source_url` 컬럼, CLI stdout/stderr, JSON export, manifest 어디에도 `crtfc_key`나 DB 비밀번호가 노출되면 안 된다 → `sanitize_url` 및 마스킹 로깅을 Task 4·Task 8의 `test_no_secrets_leaked_in_db_logs_export_or_manifest`에서 검증한다.

---

## File Structure

- `src/dart/__init__.py` — 패키지 공개 심볼 내보내기
- `src/dart/schema.py` — `MetaData(schema="dart")` 8개 테이블 정의, `create_dart_tables(schema)`, `clone_schemaless_metadata()`
- `alembic/versions/0002_dart_pit_tables.py` — `dart` 스키마, 8개 테이블, `schema_version='1'`, 인덱스 3개, `dart.v_pit_latest` 뷰 생성/롤백
- `src/dart/store.py` — async SQLAlchemy 저장소(`DartStore`), DTO, URL/스키마 헬퍼, 멱등 upsert, 정정 체인 판정, 원자적 쿼터, `as_of`/export 조회
- `src/dart/query.py` — read-only 조회 API `load_pit_fundamentals(codes, as_of, ...)`
- `src/dart/census.py` — `list.json` 페이지네이션 정정 Census 수집기(`filing_event`, `census_state`)
- `src/dart/collector.py` — `OpenDartClient`(httpx 재시도/URL 정화/`020` 차단) 및 `fnlttSinglAcntAll` CFS/OFS 폴백 수집기
- `src/dart/export.py` — 전체 이력 export, 동일자 CFS 우선 중복 제거, manifest(`schema_version`, `revision_mode`, `sha256`) 생성
- `scripts/collect_dart_pit.py` — 수집 CLI (`--stage census|financial|all`, `--plan`, `--dry-run`, 종료 코드 `0/2/3/4`)
- `scripts/export_dart_pit.py` — as-of export CLI (`--as-of` 필수)
- `scripts/import_dart_pit.py` — (선택) Phase 2/백업 JSON → DB 멱등 적재 CLI
- `tests/test_dart_schema_and_migration.py` — 스키마·SQLite 복제·Alembic 0002 오프라인 DDL 테스트
- `tests/test_dart_store.py` — 저장소 멱등성·정정 체인·쿼터 동시성·`collection_state`·`as_of` 조회 테스트
- `tests/test_dart_query.py` — `load_pit_fundamentals` 읽기 API 테스트
- `tests/test_dart_census.py` — `list.json` 페이지네이션·`report_nm` 파싱·`supersedes_rcept_no` 체인 테스트
- `tests/test_dart_collector.py` — 파서 어댑터·CFS/OFS 폴백·`rcept_no` 검증·재시도/`020`·event 체인 연계 테스트
- `tests/test_collect_dart_pit_cli.py` — 수집 CLI 인자·`--plan`·`--dry-run`·종료 코드 `0/2/3/4` 테스트
- `tests/test_dart_export.py` — 전체 이력 export·동일자 CFS 우선·`load_pit_records`/`panel_pit_quality` 룩어헤드 0 검증·manifest 테스트
- `tests/test_import_dart_pit_cli.py` — `import_dart_pit.py` 멱등 적재 및 `corp_code` 결측 오류 처리 테스트
- `tests/test_dart_security_and_integration.py` — 시크릿 비노출·`run_hybrid_v3.py` 호환 회귀·`@pytest.mark.integration` Postgres 검증
- `DEVLOG.md` — Phase 1 구현 기록 추가

---

### Task 1: `dart` 스키마 팩토리 및 Alembic 마이그레이션 (`0002_dart_pit_tables`)

**Files:**
- Create: `src/dart/__init__.py`
- Create: `src/dart/schema.py`
- Create: `alembic/versions/0002_dart_pit_tables.py`
- Test: `tests/test_dart_schema_and_migration.py`

**Interfaces:**
- Produces in `src/dart/schema.py`:
  - `SCHEMA_NAME: str = "dart"`
  - `SCHEMA_VERSION: str = "1"`
  - `@dataclass(frozen=True, slots=True) class DartTables`: `metadata: MetaData`, `schema_meta: Table`, `corp_code: Table`, `filing: Table`, `pit_metric: Table`, `filing_event: Table`, `census_state: Table`, `collection_state: Table`, `api_call_log: Table`
  - `create_dart_tables(schema: str | None = SCHEMA_NAME) -> DartTables`
  - `clone_schemaless_metadata() -> DartTables`
  - `DART_TABLES: DartTables` (`schema="dart"`)
  - `DART_METADATA: MetaData` (`DART_TABLES.metadata`)
- Produces in `alembic/versions/0002_dart_pit_tables.py`:
  - `revision = "0002"`, `down_revision = "0001"`
  - `upgrade() -> None`, `downgrade() -> None`

- [ ] **Step 1: Write the failing test**

```python
"""DART 스키마 정의 및 Alembic 0002 마이그레이션 오프라인 테스트."""
from __future__ import annotations

import os

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

from alembic import command
from src.dart.schema import DART_METADATA, SCHEMA_NAME, clone_schemaless_metadata

EXPECTED_TABLES = {
    "schema_meta",
    "corp_code",
    "filing",
    "pit_metric",
    "filing_event",
    "census_state",
    "collection_state",
    "api_call_log",
}


def test_dart_metadata_defines_isolated_schema_and_tables() -> None:
    assert DART_METADATA.schema == SCHEMA_NAME
    table_names = {table.name for table in DART_METADATA.tables.values()}
    assert table_names == EXPECTED_TABLES
    filing = DART_METADATA.tables["dart.filing"]
    uq_cols = [
        tuple(c.columns.keys())
        for c in filing.constraints
        if isinstance(c, sa.UniqueConstraint)
    ]
    assert ("rcept_no", "fs_div") in uq_cols


def test_clone_schemaless_metadata_creates_sqlite_tables() -> None:
    tables = clone_schemaless_metadata()
    assert tables.metadata.schema is None
    engine = create_engine("sqlite:///:memory:")
    tables.metadata.create_all(engine)
    inspector = inspect(engine)
    assert set(inspector.get_table_names()) == EXPECTED_TABLES


def test_alembic_0002_offline_sql_includes_schema_tables_view_and_version(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if not os.environ.get("DB_URL"):
        monkeypatch.setenv("DB_URL", "postgresql+asyncpg://user:pass@localhost:5432/test")
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", "postgresql+psycopg://user:pass@localhost:5432/test")
    script = ScriptDirectory.from_config(cfg)
    assert script.get_current_head() == "0002"

    command.upgrade(cfg, "0002", sql=True)
    upgrade_sql = capsys.readouterr().out
    assert "CREATE SCHEMA IF NOT EXISTS dart" in upgrade_sql
    assert "CREATE TABLE dart.filing" in upgrade_sql
    assert "CREATE TABLE dart.pit_metric" in upgrade_sql
    assert "CREATE TABLE dart.filing_event" in upgrade_sql
    assert "ix_filing_pit" in upgrade_sql
    assert "ix_filing_corp_year" in upgrade_sql
    assert "ix_filing_event_pit" in upgrade_sql
    assert "schema_version" in upgrade_sql
    assert "CREATE VIEW dart.v_pit_latest" in upgrade_sql

    command.downgrade(cfg, "0002:0001", sql=True)
    downgrade_sql = capsys.readouterr().out
    assert "DROP VIEW IF EXISTS dart.v_pit_latest" in downgrade_sql
    assert "DROP SCHEMA IF EXISTS dart" in downgrade_sql
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_dart_schema_and_migration.py --no-cov -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.dart'`

- [ ] **Step 3: Implement `src/dart/__init__.py`, `src/dart/schema.py`, and `alembic/versions/0002_dart_pit_tables.py`**

1. `src/dart/__init__.py`: 패키지 docstring(한국어)과 `SCHEMA_NAME`, `SCHEMA_VERSION`, `create_dart_tables`, `clone_schemaless_metadata` 공개.
2. `src/dart/schema.py`:
   - `BigInteger().with_variant(Integer(), "sqlite")`를 `filing.filing_id`, `filing.supersedes_filing_id`, `pit_metric.filing_id`, `filing_event.event_id`에 적용해 SQLite surrogate PK 자동 증가 보장.
   - `_fk(schema, table, col)` 헬퍼로 `schema="dart"`일 때 `f"dart.{table}.{col}"`, `schema=None`일 때 `f"{table}.{col}"` 외래키 대상 문자열 생성.
   - 스펙 §3.1의 8개 테이블, 제약(`ck_filing_fs_div`, `uq_filing_rcept_no_fs_div`, `ck_census_state_status`, `ck_collection_state_status`, `pk_collection_state`), 인덱스 3개(`ix_filing_pit`, `ix_filing_corp_year`, `ix_filing_event_pit`) 정의.
   - `clone_schemaless_metadata()`는 `create_dart_tables(schema=None)` 반환.
3. `alembic/versions/0002_dart_pit_tables.py`:
   - `revision = "0002"`, `down_revision = "0001"`, `branch_labels = None`, `depends_on = None`.
   - `upgrade()`: `CREATE SCHEMA IF NOT EXISTS dart`, 8개 테이블(`schema="dart"`)·인덱스 3개 생성, `dart.schema_meta`에 `('schema_version', '1')` upsert, 스펙 §3.2의 `dart.v_pit_latest` 뷰 생성.
   - `downgrade()`: `DROP VIEW IF EXISTS dart.v_pit_latest`, 인덱스·테이블 역순 삭제(`schema="dart"`), `DROP SCHEMA IF EXISTS dart`.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_dart_schema_and_migration.py --no-cov -v && python -m ruff check src/dart alembic/versions/0002_dart_pit_tables.py tests/test_dart_schema_and_migration.py && python -m mypy src/dart --ignore-missing-imports`
Expected: PASS (3 passed, ruff clean, mypy 0 errors)

- [ ] **Step 5: Commit**

```bash
git add src/dart/__init__.py src/dart/schema.py alembic/versions/0002_dart_pit_tables.py tests/test_dart_schema_and_migration.py
git commit -m "feat(dart): add dart PIT schema factory and alembic 0002 migration"
```

---

### Task 2: SQLite 호환 `DartStore` 저장소 및 읽기 API `src/dart/query.py`

**Files:**
- Create: `src/dart/store.py`
- Create: `src/dart/query.py`
- Test: `tests/test_dart_store.py`
- Test: `tests/test_dart_query.py`

**Interfaces:**
- Consumes from Task 1 (`src/dart/schema.py`): `DartTables`, `SCHEMA_NAME`, `SCHEMA_VERSION`, `create_dart_tables`
- Consumes existing: `PitFundamentalRecord` (`src/collector/investor_flow.py`)
- Produces in `src/dart/store.py`:
  - `DEFAULT_MAX_REQUESTS_PER_DAY = 18_000`
  - `class QuotaExceededError(RuntimeError)`
  - `@dataclass(frozen=True, slots=True) class CorpCodeInput(corp_code: str, stock_code: str | None, corp_name: str, modified_date: date | None)`
  - `@dataclass(frozen=True, slots=True) class FilingInput(rcept_no: str, corp_code: str, stock_code: str | None, rcept_dt: date, bsns_year: int, reprt_code: str, fs_div: str, report_nm: str | None, raw_sha256: str, source_url: str)`
  - `@dataclass(frozen=True, slots=True) class MetricInput(operating_income: int | None, liabilities: int | None, equity: int | None, debt_ratio: float | None, currency: str = "KRW")`
  - `@dataclass(frozen=True, slots=True) class FilingEventInput(rcept_no: str, corp_code: str, stock_code: str | None, rcept_dt: date, bsns_year: int | None, reprt_code: str | None, report_nm: str | None, is_correction: bool, supersedes_rcept_no: str | None, raw_sha256: str, source_url: str)`
  - `@dataclass(frozen=True, slots=True) class StoredFilingResult(filing_id: int, inserted: bool, is_correction: bool, supersedes_filing_id: int | None)`
  - `@dataclass(frozen=True, slots=True) class ExportPitRow(code: str, available_date: date, operating_income: float | None, debt_ratio: float | None, rcept_no: str, bsns_year: int, reprt_code: str, fs_div: str, is_correction: bool)`
  - `normalize_async_db_url(db_url: str) -> str`
  - `infer_schema(db_url: str) -> str | None`
  - `make_dart_engine(db_url: str) -> AsyncEngine`
  - `class DartStore`:
    - `__init__(self, engine: AsyncEngine, *, schema: str | None = SCHEMA_NAME) -> None`
    - `async def create_tables_for_test(self) -> None`
    - `async def ensure_schema_meta(self, version: str = SCHEMA_VERSION) -> None`
    - `async def upsert_corp_codes(self, items: Sequence[CorpCodeInput]) -> int`
    - `async def get_corp_code_map(self, stock_codes: Sequence[str] | None = None) -> dict[str, str]`
    - `async def upsert_filing_events(self, events: Sequence[FilingEventInput]) -> int`
    - `async def get_filing_events_for_corp(self, corp_code: str) -> list[FilingEventInput]`
    - `async def upsert_census_state(self, corp_code: str, status: str, *, pages_fetched: int = 0, last_error: str | None = None) -> None`
    - `async def get_census_states(self, corp_codes: Sequence[str] | None = None) -> dict[str, str]`
    - `async def upsert_collection_state(self, *, stock_code: str, corp_code: str | None, bsns_year: int, reprt_code: str, fs_div: str, status: str, last_rcept_no: str | None = None, last_error: str | None = None) -> None`
    - `async def get_collection_states(self, stock_codes: Sequence[str] | None = None) -> dict[tuple[str, int, str, str], str]`
    - `async def consume_quota(self, call_date: date, *, max_requests: int = DEFAULT_MAX_REQUESTS_PER_DAY) -> int`
    - `async def get_quota_used(self, call_date: date) -> int`
    - `async def record_filing_and_metric(self, filing_in: FilingInput, metric_in: MetricInput) -> StoredFilingResult`
    - `async def query_as_of_pit(self, codes: Sequence[str], as_of: date) -> list[PitFundamentalRecord]`
    - `async def fetch_history_for_export(self, codes: Sequence[str] | None, as_of: date) -> list[ExportPitRow]`
- Produces in `src/dart/query.py`:
  - `async def load_pit_fundamentals(codes: Sequence[str], as_of: date, *, db_url: str | None = None, engine: AsyncEngine | None = None, schema: str | None = None) -> list[PitFundamentalRecord]`

- [ ] **Step 1: Write the failing tests (`tests/test_dart_store.py`, `tests/test_dart_query.py`)**

```python
"""DartStore SQLite 저장소(멱등 upsert·정정 체인·원자적 쿼터·as-of 조회) 테스트."""
from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select

from src.dart.store import (
    CorpCodeInput,
    DartStore,
    FilingEventInput,
    FilingInput,
    MetricInput,
    QuotaExceededError,
    make_dart_engine,
)


async def _make_store(tmp_path: Path) -> DartStore:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/dart.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes(
        [CorpCodeInput("00126380", "005930", "삼성전자", date(2023, 1, 1))]
    )
    return store


def _filing(
    rcept_no: str,
    rcept_dt: date,
    *,
    fs_div: str = "CFS",
    bsns_year: int = 2022,
) -> FilingInput:
    return FilingInput(
        rcept_no=rcept_no,
        corp_code="00126380",
        stock_code="005930",
        rcept_dt=rcept_dt,
        bsns_year=bsns_year,
        reprt_code="11011",
        fs_div=fs_div,
        report_nm="사업보고서 (2022.12)",
        raw_sha256="a" * 64,
        source_url="https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json",
    )


async def test_insert_filing_auto_increments_surrogate_pk_on_sqlite(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        r1 = await store.record_filing_and_metric(
            _filing("20230315000001", date(2023, 3, 15)),
            MetricInput(1000, 500, 1000, 50.0),
        )
        r2 = await store.record_filing_and_metric(
            _filing("20230315000001", date(2023, 3, 15), fs_div="OFS"),
            MetricInput(900, 400, 1000, 40.0),
        )
        assert r1.inserted is True
        assert r2.inserted is True
        assert r2.filing_id == r1.filing_id + 1
    finally:
        await store.engine.dispose()


async def test_record_filing_is_idempotent_on_same_rcept_no_and_fs_div(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        first = await store.record_filing_and_metric(
            _filing("20230315000001", date(2023, 3, 15)),
            MetricInput(1000, 500, 1000, 50.0),
        )
        second = await store.record_filing_and_metric(
            _filing("20230315000001", date(2023, 3, 15)),
            MetricInput(1200, 600, 1000, 60.0),
        )
        assert second.inserted is False
        assert second.filing_id == first.filing_id
        rows = await store.query_as_of_pit(["005930"], date(2023, 12, 31))
        assert len(rows) == 1
        assert rows[0].operating_income == pytest.approx(1200.0)
    finally:
        await store.engine.dispose()


async def test_same_rcept_no_prefers_cfs_over_ofs_in_as_of_query(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        await store.record_filing_and_metric(
            _filing("20230315000001", date(2023, 3, 15), fs_div="OFS"),
            MetricInput(900, 400, 1000, 40.0),
        )
        await store.record_filing_and_metric(
            _filing("20230315000001", date(2023, 3, 15), fs_div="CFS"),
            MetricInput(1500, 500, 1000, 50.0),
        )
        rows = await store.query_as_of_pit(["005930"], date(2023, 3, 15))
        assert len(rows) == 1
        assert rows[0].operating_income == pytest.approx(1500.0)
    finally:
        await store.engine.dispose()


async def test_correction_chain_uses_event_first_then_filing_fallback(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        await store.upsert_filing_events([
            FilingEventInput(
                "20230315000001", "00126380", "005930", date(2023, 3, 15),
                2022, "11011", "사업보고서 (2022.12)", False, None, "a" * 64, "https://x",
            ),
            FilingEventInput(
                "20230615000099", "00126380", "005930", date(2023, 6, 15),
                2022, "11011", "[기재정정]사업보고서 (2022.12)", True, "20230315000001", "b" * 64, "https://x",
            ),
        ])
        res = await store.record_filing_and_metric(
            _filing("20230615000099", date(2023, 6, 15)),
            MetricInput(800, 500, 1000, 50.0),
        )
        assert res.is_correction is True
        assert res.supersedes_filing_id is None

        orig = await store.record_filing_and_metric(
            _filing("20220315000010", date(2022, 3, 15), bsns_year=2021),
            MetricInput(700, 500, 1000, 50.0),
        )
        corr = await store.record_filing_and_metric(
            _filing("20220510000020", date(2022, 5, 10), bsns_year=2021),
            MetricInput(650, 500, 1000, 50.0),
        )
        assert orig.is_correction is False
        assert corr.is_correction is True
        assert corr.supersedes_filing_id == orig.filing_id
    finally:
        await store.engine.dispose()


async def test_quota_atomic_increment_blocks_concurrent_overshoot(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        call_day = date(2026, 11, 30)

        async def _try_consume() -> int | str:
            try:
                return await store.consume_quota(call_day, max_requests=3)
            except QuotaExceededError:
                return "exceeded"

        results = await asyncio.gather(*(_try_consume() for _ in range(5)))
        succeeded = sorted(r for r in results if isinstance(r, int))
        exceeded = [r for r in results if r == "exceeded"]
        assert succeeded == [1, 2, 3]
        assert len(exceeded) == 2
        assert await store.get_quota_used(call_day) == 3
    finally:
        await store.engine.dispose()


async def test_collection_and_census_state_resume_tracking(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        await store.upsert_census_state("00126380", "success", pages_fetched=2)
        await store.upsert_collection_state(
            stock_code="999999", corp_code=None, bsns_year=2022,
            reprt_code="11011", fs_div="ALL", status="no_corp_code",
        )
        await store.upsert_collection_state(
            stock_code="005930", corp_code="00126380", bsns_year=2022,
            reprt_code="11011", fs_div="CFS", status="error", last_error="timeout",
        )
        await store.upsert_collection_state(
            stock_code="005930", corp_code="00126380", bsns_year=2022,
            reprt_code="11011", fs_div="CFS", status="success", last_rcept_no="20230315000001",
        )
        assert await store.get_census_states(["00126380"]) == {"00126380": "success"}
        states = await store.get_collection_states(["005930", "999999"])
        assert states[("999999", 2022, "11011", "ALL")] == "no_corp_code"
        assert states[("005930", 2022, "11011", "CFS")] == "success"
        async with store.session_factory() as session:
            attempts = await session.scalar(
                select(func.max(store.tables.collection_state.c.attempts)).where(
                    store.tables.collection_state.c.stock_code == "005930"
                )
            )
            assert attempts == 2
    finally:
        await store.engine.dispose()


async def test_query_as_of_pit_excludes_future_rcept_dt_and_separates_correction(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    try:
        await store.record_filing_and_metric(
            _filing("20230331000001", date(2023, 3, 31)),
            MetricInput(1000, 500, 1000, 50.0),
        )
        await store.record_filing_and_metric(
            _filing("20230615000002", date(2023, 6, 15)),
            MetricInput(800, 600, 1000, 60.0),
        )
        assert await store.query_as_of_pit(["005930"], date(2023, 3, 30)) == []
        at_orig = await store.query_as_of_pit(["005930"], date(2023, 3, 31))
        assert at_orig[0].operating_income == pytest.approx(1000.0)
        at_corr = await store.query_as_of_pit(["005930"], date(2023, 6, 15))
        assert at_corr[0].operating_income == pytest.approx(800.0)
    finally:
        await store.engine.dispose()
```

```python
"""DART read-only query API(load_pit_fundamentals) 테스트."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from src.collector.investor_flow import PitFundamentalRecord
from src.dart.query import load_pit_fundamentals
from src.dart.store import (
    CorpCodeInput,
    DartStore,
    FilingInput,
    MetricInput,
    make_dart_engine,
)


async def test_load_pit_fundamentals_returns_as_of_records_via_sqlite_url(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path}/query.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes(
        [CorpCodeInput("00126380", "005930", "삼성전자", date(2023, 1, 1))]
    )
    await store.record_filing_and_metric(
        FilingInput(
            "20230315000001", "00126380", "005930", date(2023, 3, 15),
            2022, "11011", "CFS", "사업보고서 (2022.12)", "a" * 64, "https://x",
        ),
        MetricInput(1234, 500, 1000, 50.0),
    )
    await engine.dispose()

    records = await load_pit_fundamentals(["005930"], date(2023, 3, 15), db_url=db_url)
    assert records == [
        PitFundamentalRecord(
            code="005930",
            available_date=date(2023, 3, 15),
            operating_income=pytest.approx(1234.0),
            debt_ratio=pytest.approx(50.0),
        )
    ]
    assert await load_pit_fundamentals(["005930"], date(2023, 3, 14), db_url=db_url) == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_dart_store.py tests/test_dart_query.py --no-cov -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.dart.store'`

- [ ] **Step 3: Implement `src/dart/store.py` and `src/dart/query.py`**

1. `src/dart/store.py`:
   - `normalize_async_db_url`: `postgresql://`·`postgresql+psycopg://`를 `postgresql+asyncpg://`로 정규화. `infer_schema`: SQLite URL이면 `None`, 그 외 `"dart"`.
   - `DartStore`에 `engine`, `session_factory = async_sessionmaker(engine, expire_on_commit=False)`, `tables = create_dart_tables(schema)` 보유.
   - `_dialect_insert(session, table)` 헬퍼로 PostgreSQL/SQLite `ON CONFLICT` 공통 처리. `upsert_collection_state`는 충돌 시 `attempts = table.c.attempts + 1`로 누적.
   - `consume_quota`: `ON CONFLICT DO NOTHING` 초기화 후 `UPDATE api_call_log SET request_count = request_count + 1 WHERE call_date = :d AND request_count < :limit RETURNING request_count`로 동시성 하에서도 원자적 증가(`None` 반환 시 `QuotaExceededError`).
   - `record_filing_and_metric`: 스펙 §4.3 순서로 단일 트랜잭션 실행(동일 `(rcept_no, fs_div)` metric 멱등 upsert → `filing_event` 체인 우선 조회 후 `filing` 폴백으로 `is_correction`·`supersedes_filing_id` 결정 → `filing`+`pit_metric` insert).
   - `query_as_of_pit`: `ROW_NUMBER() OVER (PARTITION BY stock_code ORDER BY bsns_year DESC, rcept_dt DESC, CASE fs_div WHEN 'CFS' THEN 0 ELSE 1 END, rcept_no DESC)` 서브쿼리로 SQLite/Postgres 동일하게 `as_of` 최신 1건 반환(최신 사업연도 우선 — 최종 리뷰 정정, 스펙 §4.2.3).
   - `fetch_history_for_export`: `rcept_dt <= as_of` 전체 이력 반환.
2. `src/dart/query.py`:
   - `load_pit_fundamentals`: `engine` 미지정 시 `db_url` 또는 `DART_DB_URL`/`DB_URL`에서 임시 엔진 생성 후 `finally: await owned_engine.dispose()`. `schema` 미지정 시 `infer_schema(resolved_url)` 적용.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_dart_store.py tests/test_dart_query.py --no-cov -v && python -m ruff check src/dart/store.py src/dart/query.py tests/test_dart_store.py tests/test_dart_query.py && python -m mypy src/dart --ignore-missing-imports`
Expected: PASS (8 passed, ruff clean, mypy 0 errors)

- [ ] **Step 5: Commit**

```bash
git add src/dart/store.py src/dart/query.py tests/test_dart_store.py tests/test_dart_query.py
git commit -m "feat(dart): add SQLite-compatible DartStore and as-of query API"
```

---

### Task 3: 정정 Census 수집기 (`list.json` → `dart.filing_event`, `dart.census_state`)

**Files:**
- Create: `src/dart/census.py`
- Test: `tests/test_dart_census.py`

**Interfaces:**
- Consumes from Task 2 (`src/dart/store.py`): `DartStore`, `FilingEventInput`, `QuotaExceededError`, `DEFAULT_MAX_REQUESTS_PER_DAY`
- Produces in `src/dart/census.py`:
  - `@dataclass(frozen=True, slots=True) class CensusStats(requested: int, success: int, no_data: int, errors: int, events_upserted: int, quota_used: int, quota_exhausted: bool)`
  - `parse_report_meta(report_nm: str, rcept_dt: date) -> tuple[int | None, str | None]`
  - `parse_list_items(items: Sequence[Mapping[str, Any]], *, raw_sha256: str, source_url: str) -> list[FilingEventInput]`
  - `link_event_corrections(events: Sequence[FilingEventInput]) -> list[FilingEventInput]`
  - `async def collect_census_for_corp(store: DartStore, *, corp_code: str, bgn_de: str, end_de: str, fetch_page: Callable[[str, str, str, int], Awaitable[tuple[Mapping[str, Any], str, str]]], max_requests: int = DEFAULT_MAX_REQUESTS_PER_DAY, call_date: date | None = None, dry_run: bool = False) -> tuple[str, int, int]`
  - `async def run_census(store: DartStore, *, corp_codes: Sequence[str], start_year: int, end_year: int, fetch_page: Callable[[str, str, str, int], Awaitable[tuple[Mapping[str, Any], str, str]]], concurrency: int = 4, max_requests: int = DEFAULT_MAX_REQUESTS_PER_DAY, refresh: bool = False, refresh_no_data: bool = False, limit: int | None = None, dry_run: bool = False, jitter_range: tuple[float, float] = (0.15, 0.30)) -> CensusStats`

- [ ] **Step 1: Write the failing test (`tests/test_dart_census.py`)**

```python
"""OpenDART list.json 정정 Census 수집기 테스트."""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from src.dart.census import (
    link_event_corrections,
    parse_list_items,
    parse_report_meta,
    run_census,
)
from src.dart.store import DartStore, make_dart_engine


def test_parse_report_meta_handles_regular_and_correction_names() -> None:
    assert parse_report_meta("사업보고서 (2022.12)", date(2023, 3, 20)) == (2022, "11011")
    assert parse_report_meta("[기재정정]사업보고서 (2022.12)", date(2023, 6, 1)) == (2022, "11011")
    assert parse_report_meta("[첨부정정]반기보고서 (2022.06)", date(2022, 8, 20)) == (2022, "11012")
    assert parse_report_meta("분기보고서 (2022.03)", date(2022, 5, 16)) == (2022, "11013")
    assert parse_report_meta("분기보고서 (2022.09)", date(2022, 11, 14)) == (2022, "11014")
    assert parse_report_meta("사업보고서 (2022.03)", date(2022, 6, 28)) == (2022, "11011")


async def test_run_census_paginates_links_corrections_and_is_idempotent(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/census.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    calls: list[tuple[str, str, str, int]] = []

    async def fetch_page(
        corp_code: str, bgn_de: str, end_de: str, page_no: int
    ) -> tuple[dict[str, Any], str, str]:
        calls.append((corp_code, bgn_de, end_de, page_no))
        pages = {
            1: {
                "status": "000",
                "page_no": 1,
                "total_page": 2,
                "list": [
                    {
                        "corp_code": corp_code,
                        "stock_code": "005930",
                        "report_nm": "사업보고서 (2022.12)",
                        "rcept_no": "20230320000001",
                        "rcept_dt": "20230320",
                    }
                ],
            },
            2: {
                "status": "000",
                "page_no": 2,
                "total_page": 2,
                "list": [
                    {
                        "corp_code": corp_code,
                        "stock_code": "005930",
                        "report_nm": "[기재정정]사업보고서 (2022.12)",
                        "rcept_no": "20230601000099",
                        "rcept_dt": "20230601",
                    }
                ],
            },
        }
        return pages[page_no], f"{page_no}" * 64, "https://opendart.fss.or.kr/api/list.json"

    try:
        stats = await run_census(
            store, corp_codes=["00126380"], start_year=2022, end_year=2022,
            fetch_page=fetch_page, jitter_range=(0.0, 0.0),
        )
        assert stats.success == 1
        assert stats.events_upserted == 2
        assert calls == [
            ("00126380", "20220101", "20231231", 1),
            ("00126380", "20220101", "20231231", 2),
        ]
        events = await store.get_filing_events_for_corp("00126380")
        assert [(e.rcept_no, e.is_correction, e.supersedes_rcept_no) for e in events] == [
            ("20230320000001", False, None),
            ("20230601000099", True, "20230320000001"),
        ]

        rerun = await run_census(
            store, corp_codes=["00126380"], start_year=2022, end_year=2022,
            fetch_page=fetch_page, jitter_range=(0.0, 0.0),
        )
        assert rerun.requested == 0
        assert len(calls) == 2
    finally:
        await engine.dispose()


async def test_run_census_records_no_data_and_respects_refresh_no_data(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/census_empty.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    call_count = 0

    async def fetch_page(
        _corp_code: str, _bgn: str, _end: str, _page: int
    ) -> tuple[dict[str, Any], str, str]:
        nonlocal call_count
        call_count += 1
        return {"status": "013", "list": []}, "0" * 64, "https://opendart.fss.or.kr/api/list.json"

    try:
        s1 = await run_census(
            store, corp_codes=["00999999"], start_year=2022, end_year=2022,
            fetch_page=fetch_page, jitter_range=(0.0, 0.0),
        )
        assert s1.no_data == 1
        assert await store.get_census_states(["00999999"]) == {"00999999": "no_data"}

        s2 = await run_census(
            store, corp_codes=["00999999"], start_year=2022, end_year=2022,
            fetch_page=fetch_page, jitter_range=(0.0, 0.0),
        )
        assert s2.requested == 0
        assert call_count == 1

        s3 = await run_census(
            store, corp_codes=["00999999"], start_year=2022, end_year=2022,
            fetch_page=fetch_page, refresh_no_data=True, jitter_range=(0.0, 0.0),
        )
        assert s3.no_data == 1
        assert call_count == 2
    finally:
        await engine.dispose()


def test_link_event_corrections_marks_report_nm_even_without_prior_event() -> None:
    events = parse_list_items(
        [
            {
                "corp_code": "00126380",
                "stock_code": "005930",
                "report_nm": "[기재정정]사업보고서 (2015.12)",
                "rcept_no": "20160501000111",
                "rcept_dt": "20160501",
            }
        ],
        raw_sha256="a" * 64,
        source_url="https://opendart.fss.or.kr/api/list.json",
    )
    linked = link_event_corrections(events)
    assert linked[0].is_correction is True
    assert linked[0].supersedes_rcept_no is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_dart_census.py --no-cov -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.dart.census'`

- [ ] **Step 3: Implement `src/dart/census.py`**

- `parse_report_meta`: 정규식 `r"\((\d{4})\.(\d{2})\)"`로 연·월 추출 후 `"사업보고서"` → `"11011"`, `"반기보고서"` → `"11012"`, `"분기보고서"` + 월 `03`/`09` → `"11013"`/`"11014"`.
- `parse_list_items`: `rcept_no` 14자리 숫자·날짜 검증, `parse_report_meta` 적용.
- `link_event_corrections`: 동일 `(corp_code, bsns_year, reprt_code)` 그룹을 `(rcept_dt, rcept_no)` 순 정렬 후 직전 이벤트 존재 시 `is_correction=True, supersedes_rcept_no=prev.rcept_no`, 미존재 시 `"정정" in (report_nm or "")`로 보조 판정.
- `collect_census_for_corp` & `run_census`: `end_de = f"{end_year + 1}1231"`, `dry_run=True`일 때는 `consume_quota`와 DB 쓰기(`upsert_filing_events`·`upsert_census_state`) 모두 생략. `status="013"` 또는 빈 list는 `no_data`, `020` 또는 `QuotaExceededError` 시 `quota_exhausted=True`로 중단.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_dart_census.py --no-cov -v && python -m ruff check src/dart/census.py tests/test_dart_census.py && python -m mypy src/dart --ignore-missing-imports`
Expected: PASS (4 passed, ruff clean, mypy 0 errors)

- [ ] **Step 5: Commit**

```bash
git add src/dart/census.py tests/test_dart_census.py
git commit -m "feat(dart): add OpenDART list.json correction census collector"
```

---

### Task 4: OpenDART HTTP 클라이언트 및 Financial 수집기 (`src/dart/collector.py`)

**Files:**
- Create: `src/dart/collector.py`
- Test: `tests/test_dart_collector.py`

**Interfaces:**
- Consumes existing (`src/collector/dart_pit.py`): `CAPITAL_IMPAIRED_DEBT_RATIO`, `parse_fnltt_rows`, `_find_amount`, `LIABILITY_NAMES`, `LIABILITY_IDS`, `EQUITY_NAMES`, `EQUITY_IDS`, `require_dart_api_key`
- Consumes from Task 2 (`src/dart/store.py`): `DartStore`, `CorpCodeInput`, `FilingInput`, `MetricInput`, `QuotaExceededError`, `DEFAULT_MAX_REQUESTS_PER_DAY`
- Produces in `src/dart/collector.py`:
  - `OPENDART_BASE_URL = "https://opendart.fss.or.kr/api"`
  - `class DartApiError(RuntimeError)` (`status: str`, `message: str`)
  - `class DartQuotaApiError(DartApiError)`
  - `@dataclass(frozen=True, slots=True) class FinancialStats(requested: int, success: int, no_data: int, no_corp_code: int, errors: int, records: int, quota_used: int, quota_exhausted: bool)`
  - `sanitize_url(url: str) -> str`
  - `canonical_json_sha256(payload: object) -> str`
  - `validate_rcept_no(raw_rcept_no: object) -> tuple[str, date]`
  - `parse_corp_code_records(xml_bytes_or_zip: bytes) -> list[CorpCodeInput]`
  - `extract_fnltt_payload(rows: Sequence[Mapping[str, Any]], *, stock_code: str, corp_code: str, bsns_year: int, reprt_code: str, fs_div: str, raw_sha256: str, source_url: str) -> tuple[FilingInput, MetricInput] | None`
  - `class OpenDartClient`:
    - `__init__(self, api_key: str, *, client: httpx.AsyncClient | None = None, base_url: str = OPENDART_BASE_URL, max_retries: int = 3, backoff_base: float = 0.5) -> None`
    - `async def __aenter__(self) -> Self`, `async def __aexit__(...) -> None`
    - `async def fetch_corp_code_zip(self) -> bytes`
    - `async def fetch_list_page(self, corp_code: str, bgn_de: str, end_de: str, page_no: int, *, page_count: int = 100) -> tuple[dict[str, Any], str, str]`
    - `async def fetch_fnltt_all(self, corp_code: str, bsns_year: int, reprt_code: str, fs_div: str) -> tuple[dict[str, Any], str, str]`
  - `async def sync_corp_codes(store: DartStore, client: OpenDartClient, *, dry_run: bool = False) -> dict[str, str]`
  - `async def run_financial_collection(store: DartStore, *, stock_codes: Sequence[str], corp_code_map: Mapping[str, str], years: Sequence[int], report_codes: Sequence[str], fetch_fnltt: Callable[[str, int, str, str], Awaitable[tuple[Mapping[str, Any], str, str]]], concurrency: int = 4, max_requests: int = DEFAULT_MAX_REQUESTS_PER_DAY, refresh: bool = False, refresh_no_data: bool = False, limit: int | None = None, dry_run: bool = False, jitter_range: tuple[float, float] = (0.15, 0.30)) -> FinancialStats`

- [ ] **Step 1: Write the failing test (`tests/test_dart_collector.py`)**

```python
"""OpenDART HTTP 클라이언트 및 fnlttSinglAcntAll financial 수집기 테스트."""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from src.collector.dart_pit import CAPITAL_IMPAIRED_DEBT_RATIO
from src.dart.collector import (
    DartQuotaApiError,
    OpenDartClient,
    extract_fnltt_payload,
    run_financial_collection,
    sanitize_url,
    validate_rcept_no,
)
from src.dart.store import CorpCodeInput, DartStore, FilingEventInput, make_dart_engine


def test_sanitize_url_strips_crtfc_key() -> None:
    raw = "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json?crtfc_key=SECRET123&corp_code=00126380"
    cleaned = sanitize_url(raw)
    assert "SECRET123" not in cleaned
    assert "crtfc_key" not in cleaned
    assert "corp_code=00126380" in cleaned


def test_validate_rcept_no_accepts_14_digits_and_rejects_bad_inputs() -> None:
    assert validate_rcept_no("20230315000123") == ("20230315000123", date(2023, 3, 15))
    for bad in ("", None, "20230315", "2023031500012A", "20230230000001"):
        with pytest.raises(ValueError):
            validate_rcept_no(bad)


def test_extract_fnltt_payload_preserves_capital_impairment_and_liabilities_equity() -> None:
    rows = [
        {"rcept_no": "20230315000123", "fs_div": "CFS", "account_nm": "영업이익", "thstrm_amount": "(500)"},
        {"rcept_no": "20230315000123", "fs_div": "CFS", "account_nm": "부채총계", "thstrm_amount": "10,000"},
        {"rcept_no": "20230315000123", "fs_div": "CFS", "account_nm": "자본총계", "thstrm_amount": "-2,000"},
    ]
    extracted = extract_fnltt_payload(
        rows, stock_code="005930", corp_code="00126380", bsns_year=2022,
        reprt_code="11011", fs_div="CFS", raw_sha256="a" * 64, source_url="https://x",
    )
    assert extracted is not None
    filing_in, metric_in = extracted
    assert filing_in.rcept_dt == date(2023, 3, 15)
    assert metric_in.operating_income == -500
    assert metric_in.liabilities == 10000
    assert metric_in.equity == -2000
    assert metric_in.debt_ratio == CAPITAL_IMPAIRED_DEBT_RATIO


async def test_client_retries_5xx_and_429_but_aborts_immediately_on_status_020() -> None:
    attempts = 0

    def retry_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(503, json={"status": "999"})
        return httpx.Response(200, json={"status": "000", "list": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(retry_handler)) as raw_client:
        client = OpenDartClient("SECRET", client=raw_client, backoff_base=0.0)
        payload, _sha, source_url = await client.fetch_fnltt_all("00126380", 2022, "11011", "CFS")
        assert attempts == 3
        assert payload["status"] == "000"
        assert "SECRET" not in source_url

    quota_attempts = 0

    def quota_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal quota_attempts
        quota_attempts += 1
        return httpx.Response(200, json={"status": "020", "message": "요청 제한 초과"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(quota_handler)) as raw_client:
        client = OpenDartClient("SECRET", client=raw_client, backoff_base=0.0)
        with pytest.raises(DartQuotaApiError):
            await client.fetch_fnltt_all("00126380", 2022, "11011", "CFS")
        assert quota_attempts == 1


async def test_collect_financial_falls_back_cfs_to_ofs_and_handles_no_data(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/fin_fb.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([
        CorpCodeInput("00126380", "005930", "삼성전자", None),
        CorpCodeInput("00164779", "000660", "SK하이닉스", None),
    ])

    async def fetch_fnltt(
        corp_code: str, _year: int, _reprt: str, fs_div: str
    ) -> tuple[dict[str, Any], str, str]:
        if corp_code == "00126380" and fs_div == "OFS":
            return {
                "status": "000",
                "list": [
                    {"rcept_no": "20230315000010", "fs_div": "OFS", "account_nm": "영업이익", "thstrm_amount": "500"},
                    {"rcept_no": "20230315000010", "fs_div": "OFS", "account_nm": "부채비율", "thstrm_amount": "80"},
                ],
            }, "a" * 64, "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json"
        return {"status": "013", "list": []}, "b" * 64, "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json"

    try:
        stats = await run_financial_collection(
            store, stock_codes=["005930", "000660", "999999"],
            corp_code_map={"005930": "00126380", "000660": "00164779"},
            years=[2022], report_codes=["11011"], fetch_fnltt=fetch_fnltt, jitter_range=(0.0, 0.0),
        )
        assert stats.success == 1
        assert stats.no_data == 1
        assert stats.no_corp_code == 1
        assert stats.records == 1
        states = await store.get_collection_states(["005930", "000660", "999999"])
        assert states[("005930", 2022, "11011", "CFS")] == "no_data"
        assert states[("005930", 2022, "11011", "OFS")] == "success"
        assert states[("000660", 2022, "11011", "OFS")] == "no_data"
        assert states[("999999", 2022, "11011", "ALL")] == "no_corp_code"
    finally:
        await engine.dispose()


async def test_collect_financial_rejects_missing_or_malformed_rcept_no(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/fin_bad_rcept.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])

    async def fetch_bad(
        _corp: str, _yr: int, _rp: str, _fs: str
    ) -> tuple[dict[str, Any], str, str]:
        return {
            "status": "000",
            "list": [{"rcept_no": "BAD", "fs_div": "CFS", "account_nm": "영업이익", "thstrm_amount": "100"}],
        }, "a" * 64, "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json"

    try:
        stats = await run_financial_collection(
            store, stock_codes=["005930"], corp_code_map={"005930": "00126380"},
            years=[2022], report_codes=["11011"], fetch_fnltt=fetch_bad, jitter_range=(0.0, 0.0),
        )
        assert stats.errors == 1
        assert stats.records == 0
        assert await store.query_as_of_pit(["005930"], date(2023, 12, 31)) == []
        states = await store.get_collection_states(["005930"])
        assert states[("005930", 2022, "11011", "CFS")] == "error"
    finally:
        await engine.dispose()


async def test_collect_financial_links_census_event_correction_chain(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/fin_event.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await store.upsert_filing_events([
        FilingEventInput("20230315000001", "00126380", "005930", date(2023, 3, 15), 2022, "11011", "사업보고서", False, None, "a" * 64, "https://x"),
        FilingEventInput("20230615000099", "00126380", "005930", date(2023, 6, 15), 2022, "11011", "[기재정정]사업보고서", True, "20230315000001", "b" * 64, "https://x"),
    ])

    async def fetch_corr(
        _corp: str, _yr: int, _rp: str, _fs: str
    ) -> tuple[dict[str, Any], str, str]:
        return {
            "status": "000",
            "list": [
                {"rcept_no": "20230615000099", "fs_div": "CFS", "account_nm": "영업이익", "thstrm_amount": "700"},
                {"rcept_no": "20230615000099", "fs_div": "CFS", "account_nm": "부채비율", "thstrm_amount": "60"},
            ],
        }, "c" * 64, "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json"

    try:
        stats = await run_financial_collection(
            store, stock_codes=["005930"], corp_code_map={"005930": "00126380"},
            years=[2022], report_codes=["11011"], fetch_fnltt=fetch_corr, jitter_range=(0.0, 0.0),
        )
        assert stats.records == 1
        exported = await store.fetch_history_for_export(["005930"], date(2023, 12, 31))
        assert len(exported) == 1
        assert exported[0].is_correction is True
        assert exported[0].rcept_no == "20230615000099"
    finally:
        await engine.dispose()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_dart_collector.py --no-cov -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.dart.collector'`

- [ ] **Step 3: Implement `src/dart/collector.py`**

- `sanitize_url`: `urllib.parse`로 `crtfc_key` 쿼리 파라미터 제거 후 재조립.
- `validate_rcept_no`: 14자리 숫자 확인 및 `rcept_no[:8]` 달력 날짜 파싱(`list.json` 추정 금지).
- `OpenDartClient`: 429/5xx/timeout 3회 지수 백오프 재시도, JSON `status == "020"`은 재시도 없이 즉시 `DartQuotaApiError`, 로그·예외에 `sanitize_url`만 사용.
- `extract_fnltt_payload`: `src/collector/dart_pit.py`의 `parse_fnltt_rows`·`_find_amount` 재사용, `operating_income`/`liabilities`/`equity`는 정수 `BigInteger` 컬럼용 `round`.
- `run_financial_collection`: `corp_code` 결측은 `no_corp_code` 기록(`dry_run=True` 시 기록 생략), `dry_run=False`일 때만 각 HTTP 호출 전 `store.consume_quota`, CFS → `013`/빈 행 시 OFS 폴백, `dry_run=True` 시 모든 DB 쓰기(`record_filing_and_metric`, `upsert_collection_state`, `upsert_corp_codes`) 생략.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_dart_collector.py --no-cov -v && python -m ruff check src/dart/collector.py tests/test_dart_collector.py && python -m mypy src/dart --ignore-missing-imports`
Expected: PASS (7 passed, ruff clean, mypy 0 errors)

- [ ] **Step 5: Commit**

```bash
git add src/dart/collector.py tests/test_dart_collector.py
git commit -m "feat(dart): add OpenDART HTTP client and fnltt financial collector"
```

---

### Task 5: 수집 CLI `scripts/collect_dart_pit.py`

**Files:**
- Create: `scripts/collect_dart_pit.py`
- Test: `tests/test_collect_dart_pit_cli.py`

**Interfaces:**
- Consumes from Task 2–4: `DartStore`, `make_dart_engine`, `infer_schema`, `run_census`, `OpenDartClient`, `sync_corp_codes`, `run_financial_collection`, `require_dart_api_key`
- Produces in `scripts/collect_dart_pit.py`:
  - `EXIT_OK = 0`
  - `EXIT_PARTIAL_ERROR = 2`
  - `EXIT_QUOTA_EXCEEDED = 3`
  - `EXIT_CONFIG_ERROR = 4`
  - `load_codes_input(codes_file: Path | None, codes_from_cache: Path | None) -> list[str]`
  - `build_collection_plan(...) -> dict[str, int]` (`census_requests_est`, `financial_requests_est`, `total_requests_est`, `code_count` — 단 `financial_requests_est`는 미완료 `(code, year, report_code)` 당 기본 1회 기준이며 런타임 CFS→OFS 폴백 시 최대 2배까지 증가 가능)
  - `async def run_collect_cli(argv: Sequence[str] | None = None, *, client_factory: Callable[[str], OpenDartClient] | None = None) -> int`
  - `def main() -> None`
  - `--dry-run` 정책: HTTP 호출·파싱은 수행하되 DB 쓰기(파일링·메트릭·상태 테이블·`api_call_log` 쿼터 차감 포함)는 일절 수행하지 않는다.

- [ ] **Step 1: Write the failing test (`tests/test_collect_dart_pit_cli.py`)**

```python
"""scripts/collect_dart_pit.py CLI 인자·플랜·드라이런·종료 코드 테스트."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from scripts.collect_dart_pit import (
    EXIT_CONFIG_ERROR,
    EXIT_OK,
    EXIT_PARTIAL_ERROR,
    EXIT_QUOTA_EXCEEDED,
    load_codes_input,
    run_collect_cli,
)
from src.dart.collector import OpenDartClient
from src.dart.store import CorpCodeInput, DartStore, make_dart_engine


def test_load_codes_input_from_file_and_cache_dir(tmp_path: Path) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930", "000660", "005930"]', encoding="utf-8")
    assert load_codes_input(codes_json, None) == ["000660", "005930"]

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "005930.pkl").write_bytes(b"")
    (cache_dir / "035420.pkl").write_bytes(b"")
    assert load_codes_input(None, cache_dir) == ["005930", "035420"]


async def test_cli_returns_exit_4_when_api_key_or_db_url_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    monkeypatch.delenv("DART_API_KEY", raising=False)
    monkeypatch.delenv("DART_DB_URL", raising=False)
    monkeypatch.delenv("DB_URL", raising=False)
    code = await run_collect_cli(["--codes-file", str(codes_json), "--stage", "financial"])
    assert code == EXIT_CONFIG_ERROR


async def test_cli_plan_outputs_estimate_without_http_or_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930", "000660"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/plan.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await engine.dispose()

    monkeypatch.delenv("DART_API_KEY", raising=False)
    code = await run_collect_cli([
        "--codes-file", str(codes_json),
        "--start-year", "2022", "--end-year", "2023",
        "--report-codes", "11011",
        "--stage", "all",
        "--db-url", db_url,
        "--plan",
    ])
    assert code == EXIT_OK
    summary = json.loads(capsys.readouterr().out)
    assert summary["code_count"] == 2
    assert summary["census_requests_est"] == 2
    assert summary["financial_requests_est"] == 4
    assert summary["total_requests_est"] == 6


async def test_cli_dry_run_makes_http_calls_without_writing_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/dry.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])

    http_calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        if "list.json" in str(req.url):
            return httpx.Response(200, json={
                "status": "000", "page_no": 1, "total_page": 1,
                "list": [{
                    "corp_code": "00126380", "stock_code": "005930",
                    "report_nm": "사업보고서 (2022.12)", "rcept_no": "20230315000001", "rcept_dt": "20230315",
                }],
            })
        return httpx.Response(200, json={
            "status": "000",
            "list": [
                {"rcept_no": "20230315000001", "fs_div": "CFS", "account_nm": "영업이익", "thstrm_amount": "100"},
                {"rcept_no": "20230315000001", "fs_div": "CFS", "account_nm": "부채비율", "thstrm_amount": "50"},
            ],
        })

    monkeypatch.setenv("DART_API_KEY", "test-key")
    code = await run_collect_cli(
        [
            "--codes-file", str(codes_json), "--start-year", "2022", "--end-year", "2022",
            "--stage", "all", "--db-url", db_url, "--dry-run",
        ],
        client_factory=lambda key: OpenDartClient(
            key, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), backoff_base=0.0
        ),
    )
    assert code == EXIT_OK
    assert http_calls == 2
    async with store.session_factory() as session:
        for table in (
            store.tables.filing,
            store.tables.pit_metric,
            store.tables.filing_event,
            store.tables.collection_state,
            store.tables.census_state,
            store.tables.api_call_log,
        ):
            count = await session.scalar(select(func.count()).select_from(table))
            assert count == 0
    await engine.dispose()


async def test_cli_returns_exit_3_on_quota_exceeded_and_exit_2_on_partial_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    monkeypatch.setenv("DART_API_KEY", "test-key")

    db_q = f"sqlite+aiosqlite:///{tmp_path}/quota.db"
    eng_q = make_dart_engine(db_q)
    st_q = DartStore(eng_q, schema=None)
    await st_q.create_tables_for_test()
    await st_q.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await eng_q.dispose()

    http_calls = 0

    def counting_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(200, json={"status": "013", "list": []})

    exit_q = await run_collect_cli(
        [
            "--codes-file", str(codes_json), "--start-year", "2022", "--end-year", "2022",
            "--stage", "financial", "--db-url", db_q, "--max-requests-per-day", "0",
        ],
        client_factory=lambda key: OpenDartClient(
            key, client=httpx.AsyncClient(transport=httpx.MockTransport(counting_handler)), backoff_base=0.0
        ),
    )
    assert exit_q == EXIT_QUOTA_EXCEEDED
    assert http_calls == 0

    db_e = f"sqlite+aiosqlite:///{tmp_path}/err.db"
    eng_e = make_dart_engine(db_e)
    st_e = DartStore(eng_e, schema=None)
    await st_e.create_tables_for_test()
    await st_e.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await eng_e.dispose()

    def bad_rcept_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "status": "000",
            "list": [{"rcept_no": "SHORT", "fs_div": "CFS", "account_nm": "영업이익", "thstrm_amount": "100"}],
        })

    capsys.readouterr()
    exit_e = await run_collect_cli(
        [
            "--codes-file", str(codes_json), "--start-year", "2022", "--end-year", "2022",
            "--stage", "financial", "--db-url", db_e,
        ],
        client_factory=lambda key: OpenDartClient(
            key, client=httpx.AsyncClient(transport=httpx.MockTransport(bad_rcept_handler)), backoff_base=0.0
        ),
    )
    assert exit_e == EXIT_PARTIAL_ERROR
    err_summary = json.loads(capsys.readouterr().out)
    assert err_summary["errors"] == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_collect_dart_pit_cli.py --no-cov -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.collect_dart_pit'`

- [ ] **Step 3: Implement `scripts/collect_dart_pit.py`**

- 스펙 §5.1 전체 CLI 인자 구현 (`--codes-file`/`--codes-from-cache` 상호배타 필수, `--stage`, `--start-year`, `--end-year`, `--report-codes`, `--db-url`, `--max-requests-per-day`, `--requests-per-second`, `--jitter-max`, `--rate-limit-cooldown`, `--concurrency`, `--limit`, `--refresh`, `--refresh-no-data`, `--plan`, `--dry-run`). 기본 `--start-year`는 **2015**다(OpenDART 재무정보가 2015년 이후만 제공됨 — 2026-12-01 공식 가이드 확인).
- 설정 오류 시 `EXIT_CONFIG_ERROR (4)`. `--plan`은 HTTP·API 키 없이 `census_state`/`collection_state` 조회 후 기본 추정치(`census_requests_est`, `financial_requests_est`, `total_requests_est`, `code_count`) 출력.
- `--stage all` 시 `sync_corp_codes` → `run_census` → `run_financial_collection` 실행(DB에 대상 종목 매핑이 이미 모두 존재하고 `refresh=False`면 `corpCode.xml` 호출 생략). `--dry-run`일 때는 쿼터 차감 및 DB 쓰기 전면 생략하되, `max_requests_per_day`는 메모리 카운터로 강제해 초과 시 `quota_exhausted=True`로 중단한다(최종 리뷰 정정).
- `sys.stdout.write`로 요약 JSON(`requested`, `success`, `no_data`, `errors`, `records`, `quota_used`, `elapsed`) 출력 후 종료 코드(`0/2/3/4`) 반환.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_collect_dart_pit_cli.py --no-cov -v && python -m ruff check scripts/collect_dart_pit.py tests/test_collect_dart_pit_cli.py`
Expected: PASS (5 passed, ruff clean)

- [ ] **Step 5: Commit**

```bash
git add scripts/collect_dart_pit.py tests/test_collect_dart_pit_cli.py
git commit -m "feat(dart): add collect_dart_pit CLI with plan, dry-run, and quota exit codes"
```

---

### Task 6: Export 모듈 및 CLI (`src/dart/export.py`, `scripts/export_dart_pit.py`)

**Files:**
- Create: `src/dart/export.py`
- Create: `scripts/export_dart_pit.py`
- Test: `tests/test_dart_export.py`

**Interfaces:**
- Consumes from Task 2 (`src/dart/store.py`): `DartStore`, `ExportPitRow`, `SCHEMA_VERSION`, `make_dart_engine`, `infer_schema`
- Consumes existing: `load_pit_records` (`scripts/run_edge_discovery.py`), `panel_pit_quality` (`src/rule_engine/factor_library.py`)
- Produces in `src/dart/export.py`:
  - `REVISION_MODE = "restated_only"`
  - `@dataclass(frozen=True, slots=True) class ExportManifest(schema_version: str, revision_mode: str, as_of: str, generated_at: str, record_count: int, code_count: int, sha256: str, source: str)`
  - `dedupe_and_sort_export_rows(rows: Sequence[ExportPitRow]) -> list[ExportPitRow]`
  - `async def export_dart_pit_from_store(store: DartStore, *, as_of: date, codes: Sequence[str] | None, out_path: Path, manifest_path: Path | None = None) -> ExportManifest`
- Produces in `scripts/export_dart_pit.py`:
  - `async def run_export_cli(argv: Sequence[str] | None = None) -> int`
  - `def main() -> None`

- [ ] **Step 1: Write the failing test (`tests/test_dart_export.py`)**

```python
"""DART PIT 전체 이력 export · 동일자 CFS 우선 중복 제거 · manifest · 룩어헤드 0 검증."""
from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from scripts.export_dart_pit import run_export_cli
from scripts.run_edge_discovery import load_pit_records
from src.dart.export import dedupe_and_sort_export_rows, export_dart_pit_from_store
from src.dart.store import (
    CorpCodeInput,
    DartStore,
    ExportPitRow,
    FilingInput,
    MetricInput,
    make_dart_engine,
)
from src.rule_engine.factor_library import panel_pit_quality


def test_export_dedupes_same_day_with_cfs_priority_and_keeps_full_history() -> None:
    rows = [
        ExportPitRow("005930", date(2022, 3, 15), 100.0, 50.0, "20220315000010", 2021, "11011", "OFS", False),
        ExportPitRow("005930", date(2022, 3, 15), 200.0, 40.0, "20220315000005", 2021, "11011", "CFS", False),
        ExportPitRow("005930", date(2023, 3, 15), 300.0, 30.0, "20230315000001", 2022, "11011", "CFS", False),
        ExportPitRow("005930", date(2023, 3, 15), 350.0, 25.0, "20230315000099", 2022, "11011", "CFS", True),
    ]
    out = dedupe_and_sort_export_rows(rows)
    assert [(r.available_date, r.fs_div, r.rcept_no) for r in out] == [
        (date(2022, 3, 15), "CFS", "20220315000005"),
        (date(2023, 3, 15), "CFS", "20230315000099"),
    ]


async def test_export_full_history_prevents_lookahead_in_panel_pit_quality(tmp_path: Path) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/exp_hist.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await store.record_filing_and_metric(
        FilingInput("20160330000001", "00126380", "005930", date(2016, 3, 30), 2015, "11011", "CFS", "사업보고서", "a" * 64, "https://x"),
        MetricInput(-100, 500, 1000, 50.0),
    )
    await store.record_filing_and_metric(
        FilingInput("20230330000001", "00126380", "005930", date(2023, 3, 30), 2022, "11011", "CFS", "사업보고서", "b" * 64, "https://x"),
        MetricInput(500, 300, 1000, 30.0),
    )

    out_path = tmp_path / "pit.json"
    await export_dart_pit_from_store(store, as_of=date(2023, 12, 31), codes=["005930"], out_path=out_path)
    await engine.dispose()

    records = load_pit_records(str(out_path))
    assert [r.available_date for r in records] == [date(2016, 3, 30), date(2023, 3, 30)]

    idx = pd.to_datetime(["2016-06-01", "2023-06-01"])
    days = [date(2016, 6, 1), date(2023, 6, 1)]
    full_idx = pd.bdate_range("2016-05-01", "2023-06-05")
    prices = {
        "005930": pd.DataFrame(
            {"open": 100.0, "close": 100.0, "volume": 100_000_000.0},
            index=full_idx,
        )
    }
    panel = panel_pit_quality(prices, days, records, max_debt_ratio=300.0)
    assert panel.loc[idx[0], "005930"] == pytest.approx(-1.0)
    assert panel.loc[idx[1], "005930"] == pytest.approx(0.9)


async def test_export_cli_requires_as_of_and_writes_manifest(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        await run_export_cli(["--out", str(tmp_path / "missing_asof.json")])

    db_url = f"sqlite+aiosqlite:///{tmp_path}/exp_cli.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await store.record_filing_and_metric(
        FilingInput("20230315000001", "00126380", "005930", date(2023, 3, 15), 2022, "11011", "CFS", "사업보고서", "a" * 64, "https://x"),
        MetricInput(1000, 500, 1000, 50.0),
    )
    await engine.dispose()

    out_path = tmp_path / "out.json"
    manifest_path = tmp_path / "out.manifest.json"
    exit_code = await run_export_cli([
        "--as-of", "2023-12-31", "--db-url", db_url,
        "--out", str(out_path), "--manifest", str(manifest_path),
    ])
    assert exit_code == 0
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["schema_version"] == "1"
    assert manifest["revision_mode"] == "restated_only"
    assert manifest["as_of"] == "2023-12-31"
    assert manifest["record_count"] == 1
    assert manifest["code_count"] == 1
    assert manifest["source"] == "dart"
    assert manifest["sha256"] == hashlib.sha256(out_path.read_bytes()).hexdigest()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_dart_export.py --no-cov -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.dart.export'`

- [ ] **Step 3: Implement `src/dart/export.py` and `scripts/export_dart_pit.py`**

1. `src/dart/export.py`:
   - `dedupe_and_sort_export_rows`: `(row.code, row.available_date, -row.bsns_year, 0 if row.fs_div == "CFS" else 1, -int(row.rcept_no))` 정렬 후 `(code, available_date)` 첫 건만 유지하고, 종목별 공시일 오름차순으로 이미 내보낸 최신 `(bsns_year, reprt_code)`보다 과거인 행은 제외한다(최종 리뷰 정정, 스펙 §5.2). 동일자 키는 기간 가드 통과 뒤에만 소비한다.
   - `export_dart_pit_from_store`: 전체 이력 조회 → 중복 제거 → 스펙 §5.2의 9개 필드 JSON 리스트 저장 → UTF-8 파일 바이트 SHA-256 계산 → KST ISO 8601 `generated_at`으로 `ExportManifest` 생성·저장.
2. `scripts/export_dart_pit.py`:
   - `--as-of` (`required=True`), `--codes-file`/`--codes-from-cache` (선택), `--db-url` (`DART_DB_URL` -> `DB_URL`), `--out` (`required=True`), `--manifest` (미지정 시 `out_path.with_suffix(".manifest.json")`).

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_dart_export.py --no-cov -v && python -m ruff check src/dart/export.py scripts/export_dart_pit.py tests/test_dart_export.py && python -m mypy src/dart --ignore-missing-imports`
Expected: PASS (3 passed, ruff clean, mypy 0 errors)

- [ ] **Step 5: Commit**

```bash
git add src/dart/export.py scripts/export_dart_pit.py tests/test_dart_export.py
git commit -m "feat(dart): add full-history as-of PIT export and manifest generator"
```

---

### Task 7: 선택적 JSON → DB Import CLI `scripts/import_dart_pit.py`

**Files:**
- Create: `scripts/import_dart_pit.py`
- Test: `tests/test_import_dart_pit_cli.py`

**Interfaces:**
- Consumes from Task 2 (`src/dart/store.py`): `DartStore`, `CorpCodeInput`, `FilingInput`, `MetricInput`, `make_dart_engine`, `infer_schema`
- Consumes from Task 4 (`src/dart/collector.py`): `canonical_json_sha256`, `validate_rcept_no`
- Produces in `scripts/import_dart_pit.py`:
  - `async def import_pit_json_to_store(store: DartStore, json_path: Path, *, corp_map_override: Mapping[str, str] | None = None, dry_run: bool = False) -> dict[str, int]`
  - 동작 규칙: 모든 레코드는 DB의 `dart.corp_code` 또는 `--corp-map-file`에 `stock_code -> corp_code` 매핑이 있어야 하며, 매핑이 누락된 레코드는 임의의 가짜 `corp_code`를 합성하지 않고 오류(`errors += 1`)로 기록한 뒤 건너뛴다.
  - `async def run_import_cli(argv: Sequence[str] | None = None) -> int`
  - `def main() -> None`

- [ ] **Step 1: Write the failing test (`tests/test_import_dart_pit_cli.py`)**

```python
"""scripts/import_dart_pit.py JSON -> DB 멱등 이관 및 corp_code 누락 처리 테스트."""
from __future__ import annotations

import json
from pathlib import Path

from scripts.import_dart_pit import import_pit_json_to_store, run_import_cli
from src.dart.store import DartStore, make_dart_engine


async def test_import_dart_pit_is_idempotent_by_rcept_no_and_fs_div(tmp_path: Path) -> None:
    pit_json = tmp_path / "pit.json"
    pit_json.write_text(
        json.dumps([
            {
                "code": "005930",
                "available_date": "2023-03-15",
                "operating_income": 1000,
                "debt_ratio": 50.0,
                "rcept_no": "20230315000001",
                "bsns_year": 2022,
                "reprt_code": "11011",
                "fs_div": "CFS",
                "is_correction": False,
            }
        ]),
        encoding="utf-8",
    )
    corp_map_file = tmp_path / "corp_map.json"
    corp_map_file.write_text('{"005930": "00126380"}', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/import.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await engine.dispose()

    exit1 = await run_import_cli([
        "--in", str(pit_json), "--db-url", db_url, "--corp-map-file", str(corp_map_file),
    ])
    assert exit1 == 0

    engine2 = make_dart_engine(db_url)
    store2 = DartStore(engine2, schema=None)
    stats2 = await import_pit_json_to_store(
        store2, pit_json, corp_map_override={"005930": "00126380"}
    )
    assert stats2 == {"total": 1, "inserted": 0, "updated_or_existing": 1, "errors": 0}
    await engine2.dispose()


async def test_import_dart_pit_skips_and_counts_error_when_corp_code_missing(tmp_path: Path) -> None:
    pit_json = tmp_path / "pit_missing.json"
    pit_json.write_text(
        json.dumps([
            {
                "code": "999999",
                "available_date": "2023-03-15",
                "operating_income": 1000,
                "debt_ratio": 50.0,
                "rcept_no": "20230315000001",
                "bsns_year": 2022,
                "reprt_code": "11011",
                "fs_div": "CFS",
                "is_correction": False,
            }
        ]),
        encoding="utf-8",
    )
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/import_err.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    stats = await import_pit_json_to_store(store, pit_json)
    assert stats == {"total": 1, "inserted": 0, "updated_or_existing": 0, "errors": 1}
    await engine.dispose()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_import_dart_pit_cli.py --no-cov -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.import_dart_pit'`

- [ ] **Step 3: Implement `scripts/import_dart_pit.py`**

- `--in` (필수), `--db-url` (`DART_DB_URL` -> `DB_URL`), `--corp-map-file` (선택 JSON `{stock_code: corp_code}`), `--dry-run`.
- `corp_map_override`가 있으면 `store.upsert_corp_codes` 선반영 후 DB의 `store.get_corp_code_map` 조회. 매핑 없는 레코드는 절대 가짜 코드를 합성하지 않고 `errors += 1` 기록 후 건너뜀.
- `validate_rcept_no` 검증 후 `(rcept_no, fs_div)` 기준 `store.record_filing_and_metric` 멱등 적재, `sys.stdout.write`로 요약 JSON 출력. `errors > 0`이면 종료 코드 `2`.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_import_dart_pit_cli.py --no-cov -v && python -m ruff check scripts/import_dart_pit.py tests/test_import_dart_pit_cli.py`
Expected: PASS (2 passed, ruff clean)

- [ ] **Step 5: Commit**

```bash
git add scripts/import_dart_pit.py tests/test_import_dart_pit_cli.py
git commit -m "feat(dart): add optional idempotent import_dart_pit CLI"
```

---

### Task 8: 보안·`run_hybrid_v3.py` 회귀·PostgreSQL 통합 검증

**Files:**
- Create: `tests/test_dart_security_and_integration.py`

**Interfaces:**
- Consumes from Tasks 1–6: `scripts.collect_dart_pit.EXIT_OK`, `scripts.collect_dart_pit.run_collect_cli`, `scripts.export_dart_pit.run_export_cli`, `src.dart.collector.OpenDartClient`, `src.dart.query.load_pit_fundamentals`, `src.dart.store.CorpCodeInput`, `src.dart.store.DartStore`, `src.dart.store.FilingInput`, `src.dart.store.MetricInput`, `src.dart.store.make_dart_engine`, `src.dart.store.normalize_async_db_url`
- Consumes existing: `scripts.run_hybrid_v3._load_etf_and_stock_caches`, `scripts.run_hybrid_v3._prepare_universe_and_modalities`, `tests.test_run_hybrid_v3._build_synthetic_caches`

- [ ] **Step 1: Write the failing security, compatibility, and PostgreSQL integration tests**

```python
"""DART PIT 보안(키/DB URL 비노출) · run_hybrid_v3 --pit-file 호환 · Postgres 통합 테스트."""
from __future__ import annotations

import argparse
import asyncio
import os
from datetime import date
from pathlib import Path

import httpx
import pandas as pd
import pytest
from alembic.config import Config
from sqlalchemy import select, text

from alembic import command
from scripts.collect_dart_pit import EXIT_OK, run_collect_cli
from scripts.export_dart_pit import run_export_cli
from scripts.run_hybrid_v3 import _load_etf_and_stock_caches, _prepare_universe_and_modalities
from src.dart.collector import OpenDartClient
from src.dart.query import load_pit_fundamentals
from src.dart.store import (
    CorpCodeInput,
    DartStore,
    FilingInput,
    MetricInput,
    make_dart_engine,
    normalize_async_db_url,
)
from tests.test_run_hybrid_v3 import _build_synthetic_caches


async def test_no_secrets_leaked_in_db_logs_export_or_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dart_secret = "SENTINEL_DART_KEY_999"
    db_secret = "SENTINEL_DB_PASS_999"
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/sec_{db_secret}.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await engine.dispose()

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "status": "000",
            "list": [
                {"rcept_no": "20230315000001", "fs_div": "CFS", "account_nm": "영업이익", "thstrm_amount": "1000"},
                {"rcept_no": "20230315000001", "fs_div": "CFS", "account_nm": "부채비율", "thstrm_amount": "50"},
            ],
        })

    monkeypatch.setenv("DART_API_KEY", dart_secret)
    out_json = tmp_path / "pit.json"
    manifest_json = tmp_path / "pit.manifest.json"
    with caplog.at_level("DEBUG"):
        assert await run_collect_cli(
            [
                "--codes-file", str(codes_json), "--start-year", "2022", "--end-year", "2022",
                "--stage", "financial", "--db-url", db_url,
            ],
            client_factory=lambda key: OpenDartClient(
                key, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), backoff_base=0.0
            ),
        ) == EXIT_OK
        assert await run_export_cli([
            "--as-of", "2023-12-31", "--db-url", db_url,
            "--out", str(out_json), "--manifest", str(manifest_json),
        ]) == 0

    captured = capsys.readouterr()
    for text_blob in (
        captured.out,
        captured.err,
        caplog.text,
        out_json.read_text("utf-8"),
        manifest_json.read_text("utf-8"),
    ):
        assert dart_secret not in text_blob
        assert db_secret not in text_blob

    engine_check = make_dart_engine(db_url)
    store_check = DartStore(engine_check, schema=None)
    async with store_check.session_factory() as session:
        urls = (await session.scalars(select(store_check.tables.filing.c.source_url))).all()
        assert all(dart_secret not in u for u in urls)
    await engine_check.dispose()


async def test_exported_dart_pit_json_feeds_run_hybrid_v3_composite(tmp_path: Path) -> None:
    etf_dir, stock_dir, _mkt, start_str, end_str, stock_codes = _build_synthetic_caches(tmp_path)
    _etf_prices, stock_prices = _load_etf_and_stock_caches(str(etf_dir), str(stock_dir))

    db_url = f"sqlite+aiosqlite:///{tmp_path}/v3_compat.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([
        CorpCodeInput(f"0010000{i}", code, f"종목{i}", None) for i, code in enumerate(stock_codes)
    ])
    for i, code in enumerate(stock_codes):
        await store.record_filing_and_metric(
            FilingInput(
                f"2021111500000{i}", f"0010000{i}", code, date(2021, 11, 15),
                2020, "11011", "CFS", "사업보고서", f"{i}" * 64, "https://x",
            ),
            MetricInput(100_000_000_000, 500, 1000, 50.0 + i),
        )
    await engine.dispose()

    pit_json = tmp_path / "v3_pit.json"
    assert await run_export_cli([
        "--as-of", end_str, "--db-url", db_url, "--out", str(pit_json),
    ]) == 0

    days = [
        pd.Timestamp(d).date()
        for d in sorted(next(iter(stock_prices.values())).index)
        if start_str <= d.date().isoformat() <= end_str
    ]
    args = argparse.Namespace(
        pit_file=str(pit_json),
        pit_max_debt_ratio=300.0,
        flow_cache=None,
        satellite_factor="composite",
    )
    modalities = _prepare_universe_and_modalities(
        stock_prices, days, start=date.fromisoformat(start_str), end=date.fromisoformat(end_str), args=args,
    )
    assert modalities.pit_records_count == len(stock_codes)
    assert "pit_quality:skipped_no_data" not in modalities.conditional_not_tested


@pytest.mark.integration
@pytest.mark.skipif(
    not os.environ.get("DART_TEST_DB_URL"),
    reason="DART_TEST_DB_URL 미설정 시 Postgres 통합 테스트 건너뜀",
)
async def test_postgres_dart_schema_migration_and_view_integration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_url = os.environ["DART_TEST_DB_URL"]
    async_url = normalize_async_db_url(raw_url)
    # alembic/env.py가 src.database를 import하므로 DB_URL도 함께 설정한다.
    monkeypatch.setenv("DB_URL", async_url)
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", async_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")

    engine = make_dart_engine(async_url)
    store = DartStore(engine, schema="dart")
    try:
        await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
        await store.record_filing_and_metric(
            FilingInput(
                "20230315000001", "00126380", "005930", date(2023, 3, 15),
                2022, "11011", "CFS", "사업보고서", "a" * 64, "https://x",
            ),
            MetricInput(1234, 500, 1000, 50.0),
        )
        records = await load_pit_fundamentals(["005930"], date(2023, 12, 31), db_url=async_url)
        assert len(records) == 1
        assert records[0].code == "005930"
        assert records[0].operating_income == pytest.approx(1234.0)

        async with store.session_factory() as session:
            view_row = (
                await session.execute(
                    text("SELECT stock_code, operating_income, debt_ratio FROM dart.v_pit_latest WHERE stock_code = :code"),
                    {"code": "005930"},
                )
            ).mappings().first()
            assert view_row is not None
            assert float(view_row["operating_income"]) == pytest.approx(1234.0)
            assert float(view_row["debt_ratio"]) == pytest.approx(50.0)
    finally:
        await engine.dispose()
```

- [ ] **Step 2: Run the new test file and targeted checks**

Run:
```bash
python -m pytest tests/test_dart_schema_and_migration.py tests/test_dart_store.py tests/test_dart_query.py tests/test_dart_census.py tests/test_dart_collector.py tests/test_collect_dart_pit_cli.py tests/test_dart_export.py tests/test_import_dart_pit_cli.py tests/test_dart_security_and_integration.py tests/test_collectors_non_pykrx.py tests/test_pit_cli.py --no-cov -v
python -m ruff check src/dart scripts/collect_dart_pit.py scripts/export_dart_pit.py scripts/import_dart_pit.py alembic/versions/0002_dart_pit_tables.py tests/test_dart_*.py tests/test_collect_dart_pit_cli.py tests/test_import_dart_pit_cli.py
python -m mypy src/dart --ignore-missing-imports
```
Expected: All unit/security/compatibility tests PASS (integration test skipped unless `DART_TEST_DB_URL` is set), `ruff` 0 errors, `mypy` 0 errors.

- [ ] **Step 3: Run full regression suite & verify frozen/protected files untouched**

Run:
```bash
python -m pytest tests/ -x -q
PYTHONPATH=trading_engine/src python -m pytest trading_engine/tests -q --no-cov -p no:cacheprovider -o addopts=""
git diff --stat -- trading_engine/ src/main.py src/core/settings.py pyproject.toml src/database/models.py src/collector/fundamental.py scripts/run_edge_discovery.py scripts/run_hybrid_v3.py docs/research/
```
Expected: root `pytest` passes, `trading_engine/tests` 230 passed, `git diff --stat` on protected paths is empty.

- [ ] **Step 4: Commit**

```bash
git add tests/test_dart_security_and_integration.py
git commit -m "test(dart): add secret leak, hybrid_v3 compatibility, and optional pg integration tests"
```

---

### Task 9: `DEVLOG.md` 업데이트

**Files:**
- Modify: `DEVLOG.md` (최상단 항목 추가)

- [ ] **Step 1: Add Phase 1 implementation entry at top of `DEVLOG.md`**

`agent_knowledge/shared/rules/documentation.md` §1 서식(`작업자`, `변경 파일`, `작업 내용 (What)`, `작업 이유 (Why)`, `사이드 이펙트 검토`, `미완료 / 다음 작업`)에 맞춰 최상단에 기록한다. 포함 내용:
- 신규 파일 목록(`src/dart/*`, `alembic/versions/0002_dart_pit_tables.py`, `scripts/collect_dart_pit.py`, `scripts/export_dart_pit.py`, `scripts/import_dart_pit.py`, 신규 테스트 파일)
- 실측 검증 결과(루트 `pytest`, `trading_engine/tests`, `ruff`, `mypy`)
- 보호 파일(`trading_engine/`, `src/main.py`, `src/core/settings.py`, `pyproject.toml`, 2026-11 IS 기준선) 0줄 변경 확인
- 다음 단계: `DART_API_KEY` 확보 후 `--limit 5` 수동 smoke 1회 → `--stage census` 완료·정정 비율 측정 → 전체 수집 및 `export_dart_pit.py` 실행

- [ ] **Step 2: Verify git status and lint**

Run: `git status -s && python -m ruff check src/dart scripts/collect_dart_pit.py scripts/export_dart_pit.py scripts/import_dart_pit.py`
Expected: `DEVLOG.md` 외 의도치 않은 수정 없음, `ruff` clean.

- [ ] **Step 3: Commit**

```bash
git add DEVLOG.md
git commit -m "docs: record DART PIT Phase 1 implementation in DEVLOG"
```

---

## Self-Review

### 1. Spec Coverage
- §3.1 8개 테이블(`schema_meta`, `corp_code`, `filing`, `pit_metric`, `filing_event`, `census_state`, `collection_state`, `api_call_log`) & §3.2 뷰(`dart.v_pit_latest`) & 인덱스 3개: Task 1 (`src/dart/schema.py`, `0002_dart_pit_tables.py`).
- SQLite `schema=None` 복제 및 윈도우 함수 기반 as-of 조회: Task 1 (`clone_schemaless_metadata`) + Task 2 (`DartStore.query_as_of_pit`, `src/dart/query.py`).
- §4.1~§4.6 `corpCode.xml`, `fnlttSinglAcntAll` CFS→OFS 폴백, `013`/`020` 처리, `rcept_no` 14자리/`rcept_dt` 검증, 정정 판정 순서(event 체인 → filing 폴백), 원자적 쿼터 18,000, `corp_code` 결측 `no_corp_code`: Task 2 + Task 4.
- §4.7 정정 Census(`list.json` 페이지네이션, `end-year+1`, `report_nm` "정정" 보조 신호, `filing_event`, `census_state`): Task 3.
- §5.1 수집 CLI (`--stage census|financial|all`, `--codes-file`/`--codes-from-cache`, `--plan`, `--dry-run`, `--limit`, `--refresh`, `--refresh-no-data`, 종료 코드 `0/2/3/4`, JSON 요약): Task 5.
- §5.2 Export (`--as-of` 필수, 전체 이력, 동일자 CFS 우선 중복 제거, manifest `schema_version`/`revision_mode`/`sha256`): Task 6.
- §5.3 읽기 API `load_pit_fundamentals`: Task 2.
- §6.3 선택적 `import_dart_pit.py`: Task 7.
- §7·§8 보안/회귀/통합 테스트: Task 8.
- §9 `DEVLOG.md`: Task 9.

### 2. Type Consistency
- `DartStore(engine, schema=...)` 시그니처와 메서드명(`upsert_corp_codes`, `upsert_filing_events`, `upsert_census_state`, `upsert_collection_state`, `consume_quota`, `record_filing_and_metric`, `query_as_of_pit`, `fetch_history_for_export`) 및 DTO(`CorpCodeInput`, `FilingInput`, `MetricInput`, `FilingEventInput`, `StoredFilingResult`, `ExportPitRow`, `QuotaExceededError`)가 Task 2~8 전 구간에서 일치한다.
- Task 8의 `src.dart.store` (`CorpCodeInput`, `DartStore`, `FilingInput`, `MetricInput`, `make_dart_engine`, `normalize_async_db_url`), `src.dart.query` (`load_pit_fundamentals`), `src.dart.collector` (`OpenDartClient`) 임포트와 시그니처가 Task 2·Task 4 정의와 정확히 일치한다.
- `OpenDartClient`의 반환 튜플 `(payload_dict, raw_sha256, sanitized_source_url)` 계약이 Task 3(`census.py`)과 Task 4(`collector.py`)에서 동일하게 사용된다.
- `PitFundamentalRecord`(`src/collector/investor_flow.py`) 4필드 계약이 `query.py`와 `run_edge_discovery.load_pit_records`와 일치한다.

### 3. Review Focus Alignment
- 5개 Review Focus 항목이 각각 Task 1·2(`test_insert_filing_auto_increments_surrogate_pk_on_sqlite`, `test_quota_atomic_increment_blocks_concurrent_overshoot`), Task 4(`test_collect_financial_rejects_missing_or_malformed_rcept_no`, `test_client_retries_5xx_and_429_but_aborts_immediately_on_status_020`), Task 6(`test_export_dedupes_same_day_with_cfs_priority_and_keeps_full_history`), Task 8(`test_no_secrets_leaked_in_db_logs_export_or_manifest`) 테스트에 1:1로 고정되었다.

### 4. Remaining Spec Gaps / Clarifications
- **Spec §4.7 `list.json` → `bsns_year`/`reprt_code` 파싱**: OpenDART `list.json` 응답은 `bsns_year`·`reprt_code` 필드를 직접 주지 않으므로 `parse_report_meta(report_nm, rcept_dt)`로 `(YYYY.MM)`과 보고서명을 파싱하며, 비표준 공시명은 `(None, None)`으로 두고 `"정정" in report_nm` 보조 신호만 반영한다.
- **Spec §5.2 `--manifest` 기본값**: 스펙 §5.2 CLI 예시에는 `--manifest`가 명시되어 있으나 생략 시 동작이 비어 있으므로, 본 계획에서는 `--manifest` 생략 시 `<out>.manifest.json` 경로에 자동 기록하도록 확정했다.
- **Spec §6.3 `import_dart_pit.py` `corp_code` 부재 시 처리**: exported JSON에는 `corp_code` 컬럼이 없고 `dart.filing.corp_code`는 `NOT NULL REFERENCES dart.corp_code`이므로, DB 또는 `--corp-map-file`에 매핑이 없는 종목은 합성하지 않고 오류로 건너뛰도록 확정했다.

