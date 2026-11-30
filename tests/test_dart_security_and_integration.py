"""DART PIT 보안(키/DB URL 비노출) · run_hybrid_v3 --pit-file 호환 · Postgres 통합 테스트."""

from __future__ import annotations

import argparse
import asyncio
import logging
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
    # `tests/test_dart_schema_and_migration.py`가 Alembic `fileConfig()`를 실행하면
    # 기존 로거가 `disabled=True`로 꺼져서, 보안 회귀(httpx INFO 요청 로그의
    # crtfc_key 노출)가 파일 순서에 따라 감지되지 않는다. 여기서 httpx/httpcore
    # 로거를 명시적으로 되살려 순서와 무관하게 회귀를 잡는다.
    for logger_name in ("httpx", "httpcore"):
        http_logger = logging.getLogger(logger_name)
        http_logger.disabled = False
        http_logger.setLevel(logging.NOTSET)
        http_logger.propagate = True
    codes_json = tmp_path / "codes.json"
    codes_json.write_text('["005930"]', encoding="utf-8")
    db_url = f"sqlite+aiosqlite:///{tmp_path}/sec_{db_secret}.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await engine.dispose()

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "000",
                "list": [
                    {
                        "rcept_no": "20230315000001",
                        "fs_div": "CFS",
                        "account_nm": "영업이익",
                        "thstrm_amount": "1000",
                    },
                    {
                        "rcept_no": "20230315000001",
                        "fs_div": "CFS",
                        "account_nm": "부채비율",
                        "thstrm_amount": "50",
                    },
                ],
            },
        )

    monkeypatch.setenv("DART_API_KEY", dart_secret)
    out_json = tmp_path / "pit.json"
    manifest_json = tmp_path / "pit.manifest.json"
    with caplog.at_level("DEBUG"):
        assert (
            await run_collect_cli(
                [
                    "--codes-file",
                    str(codes_json),
                    "--start-year",
                    "2022",
                    "--end-year",
                    "2022",
                    "--stage",
                    "financial",
                    "--db-url",
                    db_url,
                ],
                client_factory=lambda key: OpenDartClient(
                    key,
                    client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
                    backoff_base=0.0,
                ),
            )
            == EXIT_OK
        )
        assert (
            await run_export_cli(
                [
                    "--as-of",
                    "2023-12-31",
                    "--db-url",
                    db_url,
                    "--out",
                    str(out_json),
                    "--manifest",
                    str(manifest_json),
                ]
            )
            == 0
        )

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
        assert len(urls) == 1
        assert all(dart_secret not in u for u in urls)
    await engine_check.dispose()


async def test_exported_dart_pit_json_feeds_run_hybrid_v3_composite(tmp_path: Path) -> None:
    etf_dir, stock_dir, _mkt, start_str, end_str, stock_codes = _build_synthetic_caches(tmp_path)
    _etf_prices, stock_prices = _load_etf_and_stock_caches(str(etf_dir), str(stock_dir))

    db_url = f"sqlite+aiosqlite:///{tmp_path}/v3_compat.db"
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes(
        [CorpCodeInput(f"0010000{i}", code, f"종목{i}", None) for i, code in enumerate(stock_codes)]
    )
    for i, code in enumerate(stock_codes):
        await store.record_filing_and_metric(
            FilingInput(
                f"2021111500000{i}",
                f"0010000{i}",
                code,
                date(2021, 11, 15),
                2020,
                "11011",
                "CFS",
                "사업보고서",
                f"{i}" * 64,
                "https://x",
            ),
            MetricInput(100_000_000_000, 500, 1000, 50.0 + i),
        )
    await engine.dispose()

    pit_json = tmp_path / "v3_pit.json"
    assert (
        await run_export_cli(
            [
                "--as-of",
                end_str,
                "--db-url",
                db_url,
                "--out",
                str(pit_json),
            ]
        )
        == 0
    )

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
        stock_prices,
        days,
        start=date.fromisoformat(start_str),
        end=date.fromisoformat(end_str),
        args=args,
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
                "20230315000001",
                "00126380",
                "005930",
                date(2023, 3, 15),
                2022,
                "11011",
                "CFS",
                "사업보고서",
                "a" * 64,
                "https://x",
            ),
            MetricInput(1234, 500, 1000, 50.0),
        )
        records = await load_pit_fundamentals(["005930"], date(2023, 12, 31), db_url=async_url)
        assert len(records) == 1
        assert records[0].code == "005930"
        assert records[0].operating_income == pytest.approx(1234.0)

        view_sql = (
            "SELECT stock_code, operating_income, debt_ratio "
            "FROM dart.v_pit_latest WHERE stock_code = :code"
        )
        async with store.session_factory() as session:
            view_row = (
                (await session.execute(text(view_sql), {"code": "005930"})).mappings().first()
            )
            assert view_row is not None
            assert float(view_row["operating_income"]) == pytest.approx(1234.0)
            assert float(view_row["debt_ratio"]) == pytest.approx(50.0)
    finally:
        await engine.dispose()
