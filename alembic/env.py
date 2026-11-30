"""Alembic async 환경 설정 (ADR-031).

DB URL 결정 순서: `-x db_url=...` > alembic.ini `sqlalchemy.url`.
settings를 import하지 않는다 (DB URL 없이도 `alembic history` 등이 동작해야 함).
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

import src.database.models  # noqa: F401 (모델 등록용)
from alembic import context
from src.database import Base

config = context.config

if config.config_file_name is not None:
    # 기존 로거를 비활성화하면(기본 True) 테스트 프로세스에서 이 env.py를
    # import한 뒤의 모든 `autoresearchstock.*` caplog 회귀가 가려진다.
    # Alembic 표준 안전 설정인 False를 사용한다.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def get_url() -> str:
    """마이그레이션 대상 DB URL."""
    args = context.get_x_argument(as_dictionary=True)
    if args.get("db_url"):
        return str(args["db_url"])
    url = config.get_main_option("sqlalchemy.url")
    if not url:
        raise RuntimeError("DB URL 미설정: -x db_url=... 또는 alembic.ini 확인")
    return url


def run_migrations_offline() -> None:
    """SQL 스크립트 출력 모드."""
    context.configure(
        url=get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    """온라인 모드 (async 엔진)."""
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = get_url()
    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_async_migrations() -> None:
    asyncio.run(run_migrations_online())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_async_migrations()
