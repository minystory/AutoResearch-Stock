"""`dart` PIT 테이블 저장소(멱등 upsert·정정 체인·원자적 쿼터·as-of 조회).

운영은 PostgreSQL `dart` 스키마, 테스트는 `schema=None` 복제본을 SQLite에
생성한다. 두 방언이 공통으로 지원하는 `ON CONFLICT`와 윈도우 함수만 사용한다.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from src.collector.investor_flow import PitFundamentalRecord
from src.dart.schema import SCHEMA_NAME, SCHEMA_VERSION, DartTables, create_dart_tables

logger = logging.getLogger("autoresearchstock.dart")

DEFAULT_MAX_REQUESTS_PER_DAY = 18_000
_CORP_CODE_BATCH_SIZE = 500
_COOLDOWN_KEY = "api_cooldown_until"


class QuotaExceededError(RuntimeError):
    """일일 OpenDART 호출 쿼터를 초과했을 때 발생한다."""


@dataclass(frozen=True, slots=True)
class CorpCodeInput:
    """`dart.corp_code` upsert 입력."""

    corp_code: str
    stock_code: str | None
    corp_name: str
    modified_date: date | None


@dataclass(frozen=True, slots=True)
class FilingInput:
    """`dart.filing` insert 입력(정정 여부는 저장소가 판정)."""

    rcept_no: str
    corp_code: str
    stock_code: str | None
    rcept_dt: date
    bsns_year: int
    reprt_code: str
    fs_div: str
    report_nm: str | None
    raw_sha256: str
    source_url: str


@dataclass(frozen=True, slots=True)
class MetricInput:
    """`dart.pit_metric` upsert 입력."""

    operating_income: int | None
    liabilities: int | None
    equity: int | None
    debt_ratio: float | None
    currency: str = "KRW"


@dataclass(frozen=True, slots=True)
class FilingEventInput:
    """`dart.filing_event` upsert 입력(Census 정정 체인)."""

    rcept_no: str
    corp_code: str
    stock_code: str | None
    rcept_dt: date
    bsns_year: int | None
    reprt_code: str | None
    report_nm: str | None
    is_correction: bool
    supersedes_rcept_no: str | None
    raw_sha256: str
    source_url: str


@dataclass(frozen=True, slots=True)
class AnnualFilingEvent:
    """as-filed 대상 산정용 연간 공시 이벤트 행."""

    rcept_no: str
    corp_code: str
    stock_code: str | None
    rcept_dt: date
    bsns_year: int
    reprt_code: str
    report_nm: str | None
    is_correction: bool


@dataclass(frozen=True, slots=True)
class AsFiledDocumentInput:
    """`dart.asfiled_document` upsert 입력."""

    rcept_no: str
    corp_code: str
    stock_code: str | None
    bsns_year: int
    reprt_code: str
    rcept_dt: date
    correction_count: int
    status: str
    zip_sha256: str | None = None
    zip_bytes: int | None = None
    source_url: str | None = None
    last_error: str | None = None


@dataclass(frozen=True, slots=True)
class AsFiledMetricInput:
    """`dart.asfiled_metric` upsert 입력."""

    rcept_no: str
    fs_div: str
    operating_income: int | None
    liabilities: int | None
    equity: int | None
    debt_ratio: float | None
    parse_method: str
    currency: str = "KRW"


@dataclass(frozen=True, slots=True)
class StoredFilingResult:
    """`record_filing_and_metric` 결과."""

    filing_id: int
    inserted: bool
    is_correction: bool
    supersedes_filing_id: int | None


@dataclass(frozen=True, slots=True)
class ExportPitRow:
    """export용 as-of 전체 이력 행."""

    code: str
    available_date: date
    operating_income: float | None
    debt_ratio: float | None
    rcept_no: str
    bsns_year: int
    reprt_code: str
    fs_div: str
    is_correction: bool


def normalize_async_db_url(db_url: str) -> str:
    """동기 PostgreSQL 드라이버 URL을 asyncpg URL로 정규화한다."""
    for prefix in ("postgresql+psycopg://", "postgresql://"):
        if db_url.startswith(prefix):
            return f"postgresql+asyncpg://{db_url[len(prefix) :]}"
    return db_url


def infer_schema(db_url: str) -> str | None:
    """SQLite URL이면 `None`, 그 외에는 `dart` 스키마를 돌려준다."""
    if db_url.startswith("sqlite"):
        return None
    return SCHEMA_NAME


def make_dart_engine(db_url: str) -> AsyncEngine:
    """정규화된 URL로 비동기 엔진을 만든다."""
    return create_async_engine(normalize_async_db_url(db_url))


class DartStore:
    """`dart` 스키마 read/write 계층."""

    def __init__(self, engine: AsyncEngine, *, schema: str | None = SCHEMA_NAME) -> None:
        """엔진과 스키마를 고정한다."""
        self.engine = engine
        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            engine, expire_on_commit=False
        )
        self.tables: DartTables = create_dart_tables(schema)

    async def create_tables_for_test(self) -> None:
        """현재 엔진에 테이블을 생성한다(SQLite 테스트 전용)."""
        async with self.engine.begin() as connection:
            await connection.run_sync(self.tables.metadata.create_all)

    def _dialect_insert(self, session: AsyncSession, table: sa.Table) -> Any:
        """PostgreSQL/SQLite `ON CONFLICT` insert 생성자를 돌려준다."""
        dialect_name = session.get_bind().dialect.name
        if dialect_name == "postgresql":
            return postgresql.insert(table)
        if dialect_name == "sqlite":
            return sqlite.insert(table)
        raise NotImplementedError(f"unsupported dialect for ON CONFLICT: {dialect_name}")

    async def ensure_schema_meta(self, version: str = SCHEMA_VERSION) -> None:
        """`schema_meta`에 스키마 버전을 기록한다."""
        table = self.tables.schema_meta
        async with self.session_factory() as session, session.begin():
            statement = self._dialect_insert(session, table).values(
                key="schema_version",
                value=version,
                updated_at=sa.func.now(),
            )
            statement = statement.on_conflict_do_update(
                index_elements=[table.c.key],
                set_={
                    "value": statement.excluded.value,
                    "updated_at": sa.func.now(),
                },
            )
            await session.execute(statement)

    async def get_cooldown_until(self) -> datetime | None:
        """429 쿨다운 종료 시각을 읽는다. 없거나 비정상 값이면 None."""
        table = self.tables.schema_meta
        async with self.session_factory() as session:
            value = await session.scalar(
                sa.select(table.c.value).where(table.c.key == _COOLDOWN_KEY)
            )
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(str(value))
        except ValueError:
            logger.warning("dart cooldown value is not ISO-8601")
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed

    async def set_cooldown_until(self, until: datetime) -> None:
        """429 쿨다운 종료 시각을 `schema_meta`에 멱등 저장한다."""
        if until.tzinfo is None:
            until = until.replace(tzinfo=UTC)
        table = self.tables.schema_meta
        async with self.session_factory() as session, session.begin():
            statement = self._dialect_insert(session, table).values(
                key=_COOLDOWN_KEY,
                value=until.isoformat(),
                updated_at=sa.func.now(),
            )
            statement = statement.on_conflict_do_update(
                index_elements=[table.c.key],
                set_={
                    "value": statement.excluded.value,
                    "updated_at": sa.func.now(),
                },
            )
            await session.execute(statement)

    async def upsert_corp_codes(self, items: Sequence[CorpCodeInput]) -> int:
        """기업코드 매핑을 멱등 upsert하고 처리 건수를 돌려준다.

        `corpCode.xml`은 10만 건 이상이므로 `_CORP_CODE_BATCH_SIZE` 단위의
        다중 행 `INSERT ... ON CONFLICT`로 묶고, 청크 내 `corp_code` 중복은
        마지막 항목으로 접어 한 문장이 같은 행을 두 번 갱신하지 않게 한다.
        """
        if not items:
            return 0
        table = self.tables.corp_code
        async with self.session_factory() as session, session.begin():
            for start in range(0, len(items), _CORP_CODE_BATCH_SIZE):
                chunk = items[start : start + _CORP_CODE_BATCH_SIZE]
                unique_items = {item.corp_code: item for item in chunk}
                batch = [
                    {
                        "corp_code": item.corp_code,
                        "stock_code": item.stock_code,
                        "corp_name": item.corp_name,
                        "modified_date": item.modified_date,
                    }
                    for item in unique_items.values()
                ]
                statement = self._dialect_insert(session, table).values(batch)
                statement = statement.on_conflict_do_update(
                    index_elements=[table.c.corp_code],
                    set_={
                        "stock_code": statement.excluded.stock_code,
                        "corp_name": statement.excluded.corp_name,
                        "modified_date": statement.excluded.modified_date,
                        "fetched_at": sa.func.now(),
                    },
                )
                await session.execute(statement)
        return len(items)

    async def get_corp_code_map(self, stock_codes: Sequence[str] | None = None) -> dict[str, str]:
        """종목코드 → 기업코드 매핑을 돌려준다."""
        table = self.tables.corp_code
        statement = sa.select(table.c.stock_code, table.c.corp_code).where(
            table.c.stock_code.is_not(None)
        )
        if stock_codes is not None:
            statement = statement.where(table.c.stock_code.in_(stock_codes))
        async with self.session_factory() as session:
            rows = (await session.execute(statement)).all()
        return {
            str(row.stock_code): str(row.corp_code) for row in rows if row.stock_code is not None
        }

    async def upsert_filing_events(self, events: Sequence[FilingEventInput]) -> int:
        """공시 이벤트를 `rcept_no` 기준으로 멱등 upsert한다."""
        if not events:
            return 0
        table = self.tables.filing_event
        async with self.session_factory() as session, session.begin():
            for event in events:
                statement = self._dialect_insert(session, table).values(
                    rcept_no=event.rcept_no,
                    corp_code=event.corp_code,
                    stock_code=event.stock_code,
                    rcept_dt=event.rcept_dt,
                    bsns_year=event.bsns_year,
                    reprt_code=event.reprt_code,
                    report_nm=event.report_nm,
                    is_correction=event.is_correction,
                    supersedes_rcept_no=event.supersedes_rcept_no,
                    raw_sha256=event.raw_sha256,
                    source_url=event.source_url,
                    collected_at=sa.func.now(),
                )
                statement = statement.on_conflict_do_update(
                    index_elements=[table.c.rcept_no],
                    set_={
                        "corp_code": statement.excluded.corp_code,
                        "stock_code": statement.excluded.stock_code,
                        "rcept_dt": statement.excluded.rcept_dt,
                        "bsns_year": statement.excluded.bsns_year,
                        "reprt_code": statement.excluded.reprt_code,
                        "report_nm": statement.excluded.report_nm,
                        "is_correction": statement.excluded.is_correction,
                        "supersedes_rcept_no": statement.excluded.supersedes_rcept_no,
                        "raw_sha256": statement.excluded.raw_sha256,
                        "source_url": statement.excluded.source_url,
                        "collected_at": sa.func.now(),
                    },
                )
                await session.execute(statement)
        return len(events)

    async def get_filing_events_for_corp(self, corp_code: str) -> list[FilingEventInput]:
        """기업의 공시 이벤트를 접수일 오름차순으로 돌려준다."""
        table = self.tables.filing_event
        statement = (
            sa.select(
                table.c.rcept_no,
                table.c.corp_code,
                table.c.stock_code,
                table.c.rcept_dt,
                table.c.bsns_year,
                table.c.reprt_code,
                table.c.report_nm,
                table.c.is_correction,
                table.c.supersedes_rcept_no,
                table.c.raw_sha256,
                table.c.source_url,
            )
            .where(table.c.corp_code == corp_code)
            .order_by(table.c.rcept_dt.asc(), table.c.rcept_no.asc())
        )
        async with self.session_factory() as session:
            rows = (await session.execute(statement)).all()
        return [
            FilingEventInput(
                rcept_no=str(row.rcept_no),
                corp_code=str(row.corp_code),
                stock_code=None if row.stock_code is None else str(row.stock_code),
                rcept_dt=row.rcept_dt,
                bsns_year=None if row.bsns_year is None else int(row.bsns_year),
                reprt_code=None if row.reprt_code is None else str(row.reprt_code),
                report_nm=None if row.report_nm is None else str(row.report_nm),
                is_correction=bool(row.is_correction),
                supersedes_rcept_no=(
                    None if row.supersedes_rcept_no is None else str(row.supersedes_rcept_no)
                ),
                raw_sha256=str(row.raw_sha256),
                source_url=str(row.source_url),
            )
            for row in rows
        ]

    async def get_annual_filing_events(
        self,
        *,
        start_year: int,
        end_year: int,
        reprt_code: str,
    ) -> list[AnnualFilingEvent]:
        """as-filed 대상 산정에 필요한 연간 이벤트를 모두 읽는다."""
        table = self.tables.filing_event
        statement = (
            sa.select(
                table.c.rcept_no,
                table.c.corp_code,
                table.c.stock_code,
                table.c.rcept_dt,
                table.c.bsns_year,
                table.c.reprt_code,
                table.c.report_nm,
                table.c.is_correction,
            )
            .where(
                table.c.bsns_year >= start_year,
                table.c.bsns_year <= end_year,
                table.c.reprt_code == reprt_code,
            )
            .order_by(table.c.corp_code.asc(), table.c.bsns_year.asc(), table.c.rcept_dt.asc())
        )
        async with self.session_factory() as session:
            rows = (await session.execute(statement)).all()
        return [
            AnnualFilingEvent(
                rcept_no=str(row.rcept_no),
                corp_code=str(row.corp_code),
                stock_code=None if row.stock_code is None else str(row.stock_code),
                rcept_dt=row.rcept_dt,
                bsns_year=int(row.bsns_year),
                reprt_code=str(row.reprt_code),
                report_nm=None if row.report_nm is None else str(row.report_nm),
                is_correction=bool(row.is_correction),
            )
            for row in rows
        ]

    async def upsert_asfiled_document(self, item: AsFiledDocumentInput) -> None:
        """as-filed 원문 문서 상태를 `rcept_no` 기준으로 upsert한다."""
        table = self.tables.asfiled_document
        async with self.session_factory() as session, session.begin():
            statement = self._dialect_insert(session, table).values(
                rcept_no=item.rcept_no,
                corp_code=item.corp_code,
                stock_code=item.stock_code,
                bsns_year=item.bsns_year,
                reprt_code=item.reprt_code,
                rcept_dt=item.rcept_dt,
                correction_count=item.correction_count,
                status=item.status,
                zip_sha256=item.zip_sha256,
                zip_bytes=item.zip_bytes,
                source_url=item.source_url,
                last_error=item.last_error,
                fetched_at=sa.func.now(),
            )
            statement = statement.on_conflict_do_update(
                index_elements=[table.c.rcept_no],
                set_={
                    "status": statement.excluded.status,
                    "zip_sha256": statement.excluded.zip_sha256,
                    "zip_bytes": statement.excluded.zip_bytes,
                    "source_url": statement.excluded.source_url,
                    "last_error": statement.excluded.last_error,
                    "fetched_at": sa.func.now(),
                },
            )
            await session.execute(statement)

    async def get_asfiled_document_statuses(self, rcept_nos: Sequence[str]) -> dict[str, str]:
        """`rcept_no` → as-filed 문서 수집 상태 매핑을 돌려준다."""
        if not rcept_nos:
            return {}
        table = self.tables.asfiled_document
        async with self.session_factory() as session:
            rows = (
                await session.execute(
                    sa.select(table.c.rcept_no, table.c.status).where(
                        table.c.rcept_no.in_(list(rcept_nos))
                    )
                )
            ).all()
        return {str(row.rcept_no): str(row.status) for row in rows}

    async def upsert_asfiled_metric(self, item: AsFiledMetricInput) -> None:
        """as-filed 파싱 지표를 `(rcept_no, fs_div)` 기준으로 upsert한다."""
        table = self.tables.asfiled_metric
        async with self.session_factory() as session, session.begin():
            statement = self._dialect_insert(session, table).values(
                rcept_no=item.rcept_no,
                fs_div=item.fs_div,
                operating_income=item.operating_income,
                liabilities=item.liabilities,
                equity=item.equity,
                debt_ratio=item.debt_ratio,
                currency=item.currency,
                parse_method=item.parse_method,
                parsed_at=sa.func.now(),
            )
            statement = statement.on_conflict_do_update(
                index_elements=[table.c.rcept_no, table.c.fs_div],
                set_={
                    "operating_income": statement.excluded.operating_income,
                    "liabilities": statement.excluded.liabilities,
                    "equity": statement.excluded.equity,
                    "debt_ratio": statement.excluded.debt_ratio,
                    "currency": statement.excluded.currency,
                    "parse_method": statement.excluded.parse_method,
                    "parsed_at": sa.func.now(),
                },
            )
            await session.execute(statement)

    async def get_restated_metric(
        self,
        stock_code: str,
        bsns_year: int,
        reprt_code: str,
        fs_div: str,
    ) -> dict[str, float | None] | None:
        """동일 (종목, 연도, 보고서, FS)의 최신 restated 지표를 돌려준다."""
        filing = self.tables.filing
        metric = self.tables.pit_metric
        statement = (
            sa.select(
                metric.c.operating_income,
                metric.c.liabilities,
                metric.c.equity,
                metric.c.debt_ratio,
            )
            .join(filing, filing.c.filing_id == metric.c.filing_id)
            .where(
                filing.c.stock_code == stock_code,
                filing.c.bsns_year == bsns_year,
                filing.c.reprt_code == reprt_code,
                filing.c.fs_div == fs_div,
            )
            .order_by(filing.c.rcept_dt.desc(), filing.c.rcept_no.desc())
            .limit(1)
        )
        async with self.session_factory() as session:
            row = (await session.execute(statement)).first()
        if row is None:
            return None
        return {
            "operating_income": (
                None if row.operating_income is None else float(row.operating_income)
            ),
            "liabilities": None if row.liabilities is None else float(row.liabilities),
            "equity": None if row.equity is None else float(row.equity),
            "debt_ratio": None if row.debt_ratio is None else float(row.debt_ratio),
        }

    async def get_asfiled_metrics(self, rcept_no: str) -> list[AsFiledMetricInput]:
        """한 원공시의 as-filed 지표(CFS/OFS)를 돌려준다."""
        table = self.tables.asfiled_metric
        async with self.session_factory() as session:
            rows = (
                await session.execute(
                    sa.select(
                        table.c.rcept_no,
                        table.c.fs_div,
                        table.c.operating_income,
                        table.c.liabilities,
                        table.c.equity,
                        table.c.debt_ratio,
                        table.c.parse_method,
                        table.c.currency,
                    )
                    .where(table.c.rcept_no == rcept_no)
                    .order_by(table.c.fs_div.asc())
                )
            ).all()
        return [
            AsFiledMetricInput(
                rcept_no=str(row.rcept_no),
                fs_div=str(row.fs_div),
                operating_income=(
                    None if row.operating_income is None else int(row.operating_income)
                ),
                liabilities=None if row.liabilities is None else int(row.liabilities),
                equity=None if row.equity is None else int(row.equity),
                debt_ratio=None if row.debt_ratio is None else float(row.debt_ratio),
                parse_method=str(row.parse_method),
                currency=str(row.currency),
            )
            for row in rows
        ]

    async def upsert_census_state(
        self,
        corp_code: str,
        status: str,
        *,
        pages_fetched: int = 0,
        last_error: str | None = None,
    ) -> None:
        """기업별 Census 진행 상태를 upsert한다."""
        table = self.tables.census_state
        async with self.session_factory() as session, session.begin():
            statement = self._dialect_insert(session, table).values(
                corp_code=corp_code,
                status=status,
                pages_fetched=pages_fetched,
                last_error=last_error,
                updated_at=sa.func.now(),
            )
            statement = statement.on_conflict_do_update(
                index_elements=[table.c.corp_code],
                set_={
                    "status": statement.excluded.status,
                    "pages_fetched": statement.excluded.pages_fetched,
                    "last_error": statement.excluded.last_error,
                    "updated_at": sa.func.now(),
                },
            )
            await session.execute(statement)

    async def get_census_states(self, corp_codes: Sequence[str] | None = None) -> dict[str, str]:
        """기업코드 → Census 상태 매핑을 돌려준다."""
        table = self.tables.census_state
        statement = sa.select(table.c.corp_code, table.c.status)
        if corp_codes is not None:
            statement = statement.where(table.c.corp_code.in_(corp_codes))
        async with self.session_factory() as session:
            rows = (await session.execute(statement)).all()
        return {str(row.corp_code): str(row.status) for row in rows}

    async def _upsert_collection_state_row(  # noqa: PLR0913 — 스펙 고정 컬럼 묶음
        self,
        session: AsyncSession,
        *,
        stock_code: str,
        corp_code: str | None,
        bsns_year: int,
        reprt_code: str,
        fs_div: str,
        status: str,
        last_rcept_no: str | None = None,
        last_error: str | None = None,
    ) -> None:
        """호출자 트랜잭션 안에서 collection_state를 upsert한다."""
        table = self.tables.collection_state
        statement = self._dialect_insert(session, table).values(
            stock_code=stock_code,
            corp_code=corp_code,
            bsns_year=bsns_year,
            reprt_code=reprt_code,
            fs_div=fs_div,
            status=status,
            last_rcept_no=last_rcept_no,
            attempts=1,
            last_error=last_error,
            updated_at=sa.func.now(),
        )
        statement = statement.on_conflict_do_update(
            index_elements=[
                table.c.stock_code,
                table.c.bsns_year,
                table.c.reprt_code,
                table.c.fs_div,
            ],
            set_={
                "corp_code": statement.excluded.corp_code,
                "status": statement.excluded.status,
                "last_rcept_no": statement.excluded.last_rcept_no,
                "last_error": statement.excluded.last_error,
                "attempts": table.c.attempts + 1,
                "updated_at": sa.func.now(),
            },
        )
        await session.execute(statement)

    async def upsert_collection_state(  # noqa: PLR0913 — 스펙 고정 컬럼 묶음
        self,
        *,
        stock_code: str,
        corp_code: str | None,
        bsns_year: int,
        reprt_code: str,
        fs_div: str,
        status: str,
        last_rcept_no: str | None = None,
        last_error: str | None = None,
    ) -> None:
        """재무 수집 진행 상태를 upsert하고 시도 횟수를 누적한다."""
        async with self.session_factory() as session, session.begin():
            await self._upsert_collection_state_row(
                session,
                stock_code=stock_code,
                corp_code=corp_code,
                bsns_year=bsns_year,
                reprt_code=reprt_code,
                fs_div=fs_div,
                status=status,
                last_rcept_no=last_rcept_no,
                last_error=last_error,
            )

    async def get_collection_states(
        self, stock_codes: Sequence[str] | None = None
    ) -> dict[tuple[str, int, str, str], str]:
        """(종목코드, 사업연도, 보고서, FS구분) → 수집 상태 매핑을 돌려준다."""
        table = self.tables.collection_state
        statement = sa.select(
            table.c.stock_code,
            table.c.bsns_year,
            table.c.reprt_code,
            table.c.fs_div,
            table.c.status,
        )
        if stock_codes is not None:
            statement = statement.where(table.c.stock_code.in_(stock_codes))
        async with self.session_factory() as session:
            rows = (await session.execute(statement)).all()
        return {
            (str(row.stock_code), int(row.bsns_year), str(row.reprt_code), str(row.fs_div)): str(
                row.status
            )
            for row in rows
        }

    async def consume_quota(
        self, call_date: date, *, max_requests: int = DEFAULT_MAX_REQUESTS_PER_DAY
    ) -> int:
        """일일 쿼터를 원자적으로 1회 소비하고 사용량을 돌려준다.

        초기화(`ON CONFLICT DO NOTHING`) 후 조건부 `UPDATE ... RETURNING` 한
        문장으로 증가시켜, 동시 호출에서도 한도를 넘지 않는다.
        """
        table = self.tables.api_call_log
        async with self.session_factory() as session, session.begin():
            init_statement = self._dialect_insert(session, table).values(
                call_date=call_date,
                request_count=0,
            )
            init_statement = init_statement.on_conflict_do_nothing(
                index_elements=[table.c.call_date]
            )
            await session.execute(init_statement)
            update_statement = (
                sa.update(table)
                .where(
                    table.c.call_date == call_date,
                    table.c.request_count < max_requests,
                )
                .values(request_count=table.c.request_count + 1)
                .returning(table.c.request_count)
            )
            row = (await session.execute(update_statement)).first()
            if row is None:
                raise QuotaExceededError(f"daily request quota exceeded: {max_requests}")
            return int(row[0])

    async def get_quota_used(self, call_date: date) -> int:
        """해당 일자의 누적 호출 수를 돌려준다(없으면 0)."""
        table = self.tables.api_call_log
        statement = sa.select(table.c.request_count).where(table.c.call_date == call_date)
        async with self.session_factory() as session:
            used = await session.scalar(statement)
        return 0 if used is None else int(used)

    async def _upsert_metric(
        self, session: AsyncSession, filing_id: int, metric_in: MetricInput
    ) -> None:
        """`filing_id` 기준으로 지표를 멱등 upsert한다."""
        table = self.tables.pit_metric
        statement = self._dialect_insert(session, table).values(
            filing_id=filing_id,
            operating_income=metric_in.operating_income,
            liabilities=metric_in.liabilities,
            equity=metric_in.equity,
            debt_ratio=metric_in.debt_ratio,
            currency=metric_in.currency,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[table.c.filing_id],
            set_={
                "operating_income": statement.excluded.operating_income,
                "liabilities": statement.excluded.liabilities,
                "equity": statement.excluded.equity,
                "debt_ratio": statement.excluded.debt_ratio,
                "currency": statement.excluded.currency,
            },
        )
        await session.execute(statement)

    async def _find_existing_filing(self, session: AsyncSession, filing_in: FilingInput) -> Any:
        """동일 `(rcept_no, fs_div)` filing 행을 찾는다."""
        table = self.tables.filing
        return (
            await session.execute(
                sa.select(
                    table.c.filing_id,
                    table.c.is_correction,
                    table.c.supersedes_filing_id,
                ).where(
                    table.c.rcept_no == filing_in.rcept_no,
                    table.c.fs_div == filing_in.fs_div,
                )
            )
        ).first()

    def _stored_result_from_existing(self, existing: Any, *, inserted: bool) -> StoredFilingResult:
        """기존 filing 행을 결과 DTO로 변환한다."""
        return StoredFilingResult(
            filing_id=int(existing.filing_id),
            inserted=inserted,
            is_correction=bool(existing.is_correction),
            supersedes_filing_id=(
                None
                if existing.supersedes_filing_id is None
                else int(existing.supersedes_filing_id)
            ),
        )

    async def _find_prior_event_rcept_no(
        self, session: AsyncSession, filing_in: FilingInput
    ) -> str | None:
        """동일 (기업, 연도, 보고서) 체인에서 현재보다 앞선 직전 event를 찾는다."""
        table = self.tables.filing_event
        statement = (
            sa.select(table.c.rcept_no)
            .where(
                table.c.corp_code == filing_in.corp_code,
                table.c.bsns_year == filing_in.bsns_year,
                table.c.reprt_code == filing_in.reprt_code,
                sa.or_(
                    table.c.rcept_dt < filing_in.rcept_dt,
                    sa.and_(
                        table.c.rcept_dt == filing_in.rcept_dt,
                        table.c.rcept_no < filing_in.rcept_no,
                    ),
                ),
            )
            .order_by(table.c.rcept_dt.desc(), table.c.rcept_no.desc())
            .limit(1)
        )
        value = await session.scalar(statement)
        return None if value is None else str(value)

    async def _find_filing_id_for_rcept(
        self, session: AsyncSession, rcept_no: str, fs_div: str
    ) -> int | None:
        """직전 event의 접수번호에 대응하는 filing id를 찾는다(FS구분 우선)."""
        table = self.tables.filing
        statement = (
            sa.select(table.c.filing_id)
            .where(table.c.rcept_no == rcept_no)
            .order_by(
                sa.case((table.c.fs_div == fs_div, 0), else_=1),
                sa.case((table.c.fs_div == "CFS", 0), else_=1),
                table.c.filing_id.desc(),
            )
            .limit(1)
        )
        value = await session.scalar(statement)
        return None if value is None else int(value)

    async def _find_prior_filing_id(
        self, session: AsyncSession, filing_in: FilingInput
    ) -> int | None:
        """동일 (기업, 연도, 보고서, FS구분)에서 현재보다 앞선 filing id를 찾는다."""
        table = self.tables.filing
        statement = (
            sa.select(table.c.filing_id)
            .where(
                table.c.corp_code == filing_in.corp_code,
                table.c.bsns_year == filing_in.bsns_year,
                table.c.reprt_code == filing_in.reprt_code,
                table.c.fs_div == filing_in.fs_div,
                sa.or_(
                    table.c.rcept_dt < filing_in.rcept_dt,
                    sa.and_(
                        table.c.rcept_dt == filing_in.rcept_dt,
                        table.c.rcept_no < filing_in.rcept_no,
                    ),
                ),
            )
            .order_by(
                table.c.rcept_dt.desc(),
                table.c.rcept_no.desc(),
                table.c.filing_id.desc(),
            )
            .limit(1)
        )
        value = await session.scalar(statement)
        return None if value is None else int(value)

    async def record_filing_and_metric(
        self, filing_in: FilingInput, metric_in: MetricInput
    ) -> StoredFilingResult:
        """공시·지표를 스펙 §4.3 순서로 단일 트랜잭션에 기록한다.

        동일 `(rcept_no, fs_div)`는 지표만 멱등 upsert한다. 신규 filing은
        `filing_event` 체인을 우선 사용하고, 없으면 동일 키의 직전 `filing`으로
        정정 여부를 판정한다.
        """
        filing_table = self.tables.filing
        async with self.session_factory() as session, session.begin():
            existing = await self._find_existing_filing(session, filing_in)
            if existing is not None:
                filing_id = int(existing.filing_id)
                await self._upsert_metric(session, filing_id, metric_in)
                return self._stored_result_from_existing(existing, inserted=False)

            prior_event_rcept_no = await self._find_prior_event_rcept_no(session, filing_in)
            is_correction = False
            supersedes_filing_id: int | None = None
            if prior_event_rcept_no is not None:
                is_correction = True
                supersedes_filing_id = await self._find_filing_id_for_rcept(
                    session, prior_event_rcept_no, filing_in.fs_div
                )
            else:
                prior_filing_id = await self._find_prior_filing_id(session, filing_in)
                if prior_filing_id is not None:
                    is_correction = True
                    supersedes_filing_id = prior_filing_id

            insert_statement = (
                self._dialect_insert(session, filing_table)
                .values(
                    rcept_no=filing_in.rcept_no,
                    corp_code=filing_in.corp_code,
                    stock_code=filing_in.stock_code,
                    rcept_dt=filing_in.rcept_dt,
                    bsns_year=filing_in.bsns_year,
                    reprt_code=filing_in.reprt_code,
                    fs_div=filing_in.fs_div,
                    report_nm=filing_in.report_nm,
                    is_correction=is_correction,
                    supersedes_filing_id=supersedes_filing_id,
                    raw_sha256=filing_in.raw_sha256,
                    source_url=filing_in.source_url,
                )
                .on_conflict_do_nothing(
                    index_elements=[filing_table.c.rcept_no, filing_table.c.fs_div]
                )
                .returning(filing_table.c.filing_id)
            )
            inserted_filing_id = (await session.execute(insert_statement)).scalar_one_or_none()
            if inserted_filing_id is None:
                existing = await self._find_existing_filing(session, filing_in)
                if existing is None:
                    raise RuntimeError("filing conflict did not resolve to an existing row")
                await self._upsert_metric(session, int(existing.filing_id), metric_in)
                return self._stored_result_from_existing(existing, inserted=False)

            filing_id = int(inserted_filing_id)
            await self._upsert_metric(session, filing_id, metric_in)
            if filing_in.stock_code is not None:
                await self._upsert_collection_state_row(
                    session,
                    stock_code=filing_in.stock_code,
                    corp_code=filing_in.corp_code,
                    bsns_year=filing_in.bsns_year,
                    reprt_code=filing_in.reprt_code,
                    fs_div=filing_in.fs_div,
                    status="success",
                    last_rcept_no=filing_in.rcept_no,
                )
            return StoredFilingResult(
                filing_id=filing_id,
                inserted=True,
                is_correction=is_correction,
                supersedes_filing_id=supersedes_filing_id,
            )

    async def query_as_of_pit(
        self, codes: Sequence[str], as_of: date
    ) -> list[PitFundamentalRecord]:
        """`as_of` 시점에 공개된 종목별 최신 PIT 레코드를 돌려준다."""
        if not codes:
            return []
        filing_table = self.tables.filing
        metric_table = self.tables.pit_metric
        row_number = sa.func.row_number().over(
            partition_by=filing_table.c.stock_code,
            order_by=[
                filing_table.c.bsns_year.desc(),
                filing_table.c.rcept_dt.desc(),
                sa.case((filing_table.c.fs_div == "CFS", 0), else_=1),
                filing_table.c.rcept_no.desc(),
            ],
        )
        ranked = (
            sa.select(
                filing_table.c.stock_code.label("stock_code"),
                filing_table.c.rcept_dt.label("rcept_dt"),
                metric_table.c.operating_income.label("operating_income"),
                metric_table.c.debt_ratio.label("debt_ratio"),
                row_number.label("row_number"),
            )
            .join(metric_table, metric_table.c.filing_id == filing_table.c.filing_id)
            .where(
                filing_table.c.stock_code.in_(codes),
                filing_table.c.rcept_dt <= as_of,
            )
            .subquery("ranked_pit")
        )
        statement = (
            sa.select(
                ranked.c.stock_code,
                ranked.c.rcept_dt,
                ranked.c.operating_income,
                ranked.c.debt_ratio,
            )
            .where(ranked.c.row_number == 1)
            .order_by(ranked.c.stock_code.asc())
        )
        async with self.session_factory() as session:
            rows = (await session.execute(statement)).all()
        return [
            PitFundamentalRecord(
                code=str(row.stock_code),
                available_date=row.rcept_dt,
                operating_income=(
                    None if row.operating_income is None else float(row.operating_income)
                ),
                debt_ratio=None if row.debt_ratio is None else float(row.debt_ratio),
            )
            for row in rows
        ]

    async def fetch_asfiled_history_for_export(
        self, codes: Sequence[str] | None, as_of: date
    ) -> list[ExportPitRow]:
        """`rcept_dt <= as_of`인 as-filed 원공시 이력을 export용으로 돌려준다."""
        if codes is not None and not codes:
            return []
        document = self.tables.asfiled_document
        metric = self.tables.asfiled_metric
        statement = (
            sa.select(
                document.c.stock_code,
                document.c.rcept_dt,
                metric.c.operating_income,
                metric.c.debt_ratio,
                document.c.rcept_no,
                document.c.bsns_year,
                document.c.reprt_code,
                metric.c.fs_div,
            )
            .join(metric, metric.c.rcept_no == document.c.rcept_no)
            .where(
                document.c.stock_code.is_not(None),
                document.c.rcept_dt <= as_of,
                metric.c.parse_method == "xbrl",
            )
        )
        if codes is not None:
            statement = statement.where(document.c.stock_code.in_(codes))
        statement = statement.order_by(
            document.c.stock_code.asc(),
            document.c.rcept_dt.asc(),
            sa.case((metric.c.fs_div == "CFS", 0), else_=1),
            document.c.rcept_no.desc(),
        )
        async with self.session_factory() as session:
            rows = (await session.execute(statement)).all()
        return [
            ExportPitRow(
                code=str(row.stock_code),
                available_date=row.rcept_dt,
                operating_income=(
                    None if row.operating_income is None else float(row.operating_income)
                ),
                debt_ratio=None if row.debt_ratio is None else float(row.debt_ratio),
                rcept_no=str(row.rcept_no),
                bsns_year=int(row.bsns_year),
                reprt_code=str(row.reprt_code),
                fs_div=str(row.fs_div),
                is_correction=False,
            )
            for row in rows
        ]

    async def fetch_history_for_export(
        self, codes: Sequence[str] | None, as_of: date
    ) -> list[ExportPitRow]:
        """`rcept_dt <= as_of`인 전체 filing 이력을 export용으로 돌려준다."""
        if codes is not None and not codes:
            return []
        filing_table = self.tables.filing
        metric_table = self.tables.pit_metric
        statement = (
            sa.select(
                filing_table.c.stock_code,
                filing_table.c.rcept_dt,
                metric_table.c.operating_income,
                metric_table.c.debt_ratio,
                filing_table.c.rcept_no,
                filing_table.c.bsns_year,
                filing_table.c.reprt_code,
                filing_table.c.fs_div,
                filing_table.c.is_correction,
            )
            .join(metric_table, metric_table.c.filing_id == filing_table.c.filing_id)
            .where(
                filing_table.c.stock_code.is_not(None),
                filing_table.c.rcept_dt <= as_of,
            )
        )
        if codes is not None:
            statement = statement.where(filing_table.c.stock_code.in_(codes))
        statement = statement.order_by(
            filing_table.c.stock_code.asc(),
            filing_table.c.rcept_dt.asc(),
            sa.case((filing_table.c.fs_div == "CFS", 0), else_=1),
            filing_table.c.rcept_no.desc(),
        )
        async with self.session_factory() as session:
            rows = (await session.execute(statement)).all()
        return [
            ExportPitRow(
                code=str(row.stock_code),
                available_date=row.rcept_dt,
                operating_income=(
                    None if row.operating_income is None else float(row.operating_income)
                ),
                debt_ratio=None if row.debt_ratio is None else float(row.debt_ratio),
                rcept_no=str(row.rcept_no),
                bsns_year=int(row.bsns_year),
                reprt_code=str(row.reprt_code),
                fs_div=str(row.fs_div),
                is_correction=bool(row.is_correction),
            )
            for row in rows
        ]
