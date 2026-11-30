"""DART PIT 전체 이력 export · 동일자 CFS 우선 중복 제거 · manifest · 룩어헤드 0 검증."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from scripts.export_dart_pit import EXIT_CONFIG_ERROR, run_export_cli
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
        ExportPitRow(
            "005930",
            date(2022, 3, 15),
            100.0,
            50.0,
            "20220315000010",
            2021,
            "11011",
            "OFS",
            False,
        ),
        ExportPitRow(
            "005930",
            date(2022, 3, 15),
            200.0,
            40.0,
            "20220315000005",
            2021,
            "11011",
            "CFS",
            False,
        ),
        ExportPitRow(
            "005930",
            date(2023, 3, 15),
            300.0,
            30.0,
            "20230315000001",
            2022,
            "11011",
            "CFS",
            False,
        ),
        ExportPitRow(
            "005930",
            date(2023, 3, 15),
            350.0,
            25.0,
            "20230315000099",
            2022,
            "11011",
            "CFS",
            True,
        ),
    ]
    out = dedupe_and_sort_export_rows(rows)
    assert [(r.available_date, r.fs_div, r.rcept_no) for r in out] == [
        (date(2022, 3, 15), "CFS", "20220315000005"),
        (date(2023, 3, 15), "CFS", "20230315000099"),
    ]


def test_export_drops_older_fiscal_year_row_after_newer_year_emitted() -> None:
    """FY2016 원공시(2016-03) → FY2017(2018-03) → FY2016 정정(2018-05) 순서에서
    최신 사업연도가 이미 export된 뒤 도착한 과거 사업연도 행은 제외한다."""
    rows = [
        ExportPitRow(
            "005930",
            date(2016, 3, 31),
            100.0,
            50.0,
            "20160331000001",
            2016,
            "11011",
            "CFS",
            False,
        ),
        ExportPitRow(
            "005930",
            date(2018, 3, 30),
            200.0,
            40.0,
            "20180330000001",
            2017,
            "11011",
            "CFS",
            False,
        ),
        ExportPitRow(
            "005930",
            date(2018, 5, 15),
            300.0,
            30.0,
            "20180515000001",
            2016,
            "11011",
            "CFS",
            True,
        ),
    ]
    out = dedupe_and_sort_export_rows(rows)
    assert [(r.available_date, r.bsns_year, r.operating_income) for r in out] == [
        (date(2016, 3, 31), 2016, 100.0),
        (date(2018, 3, 30), 2017, 200.0),
    ]


def test_export_same_day_prefers_newest_fiscal_year_and_keeps_valid_row() -> None:
    """같은 공시일에 과거 사업연도 정정(CFS, 큰 rcept_no)과 최신 사업연도(OFS,
    작은 rcept_no)가 섞여도 최신 사업연도를 남기고, 기간 가드로 제외된
    과거 행이 동일자 키를 소모하지 않는다."""
    rows = [
        ExportPitRow(
            "005930",
            date(2018, 3, 30),
            200.0,
            40.0,
            "20180330000001",
            2017,
            "11011",
            "CFS",
            False,
        ),
        ExportPitRow(
            "005930",
            date(2018, 5, 15),
            300.0,
            30.0,
            "20180515000002",
            2016,
            "11011",
            "CFS",
            True,
        ),
        ExportPitRow(
            "005930",
            date(2018, 5, 15),
            250.0,
            35.0,
            "20180515000001",
            2017,
            "11011",
            "OFS",
            False,
        ),
    ]
    out = dedupe_and_sort_export_rows(rows)
    assert [(r.available_date, r.bsns_year, r.fs_div, r.operating_income) for r in out] == [
        (date(2018, 3, 30), 2017, "CFS", 200.0),
        (date(2018, 5, 15), 2017, "OFS", 250.0),
    ]


async def test_export_as_of_selects_newest_fiscal_year_not_late_correction(
    tmp_path: Path,
) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/exp_fy.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await store.record_filing_and_metric(
        FilingInput(
            "20160331000001",
            "00126380",
            "005930",
            date(2016, 3, 31),
            2016,
            "11011",
            "CFS",
            "사업보고서",
            "a" * 64,
            "https://x",
        ),
        MetricInput(100, 500, 1000, 50.0),
    )
    await store.record_filing_and_metric(
        FilingInput(
            "20180330000001",
            "00126380",
            "005930",
            date(2018, 3, 30),
            2017,
            "11011",
            "CFS",
            "사업보고서",
            "a" * 64,
            "https://x",
        ),
        MetricInput(200, 500, 1000, 40.0),
    )
    await store.record_filing_and_metric(
        FilingInput(
            "20180515000001",
            "00126380",
            "005930",
            date(2018, 5, 15),
            2016,
            "11011",
            "CFS",
            "사업보고서",
            "a" * 64,
            "https://x",
        ),
        MetricInput(300, 500, 1000, 30.0),
    )

    out_path = tmp_path / "pit.json"
    await export_dart_pit_from_store(
        store, as_of=date(2018, 12, 31), codes=["005930"], out_path=out_path
    )
    payload = json.loads(out_path.read_text("utf-8"))
    assert [(r["available_date"], r["bsns_year"]) for r in payload] == [
        ("2016-03-31", 2016),
        ("2018-03-30", 2017),
    ]
    await engine.dispose()


async def test_export_full_history_prevents_lookahead_in_panel_pit_quality(
    tmp_path: Path,
) -> None:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/exp_hist.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    await store.upsert_corp_codes([CorpCodeInput("00126380", "005930", "삼성전자", None)])
    await store.record_filing_and_metric(
        FilingInput(
            "20160330000001",
            "00126380",
            "005930",
            date(2016, 3, 30),
            2015,
            "11011",
            "CFS",
            "사업보고서",
            "a" * 64,
            "https://x",
        ),
        MetricInput(-100, 500, 1000, 50.0),
    )
    await store.record_filing_and_metric(
        FilingInput(
            "20230330000001",
            "00126380",
            "005930",
            date(2023, 3, 30),
            2022,
            "11011",
            "CFS",
            "사업보고서",
            "b" * 64,
            "https://x",
        ),
        MetricInput(500, 300, 1000, 30.0),
    )

    out_path = tmp_path / "pit.json"
    await export_dart_pit_from_store(
        store, as_of=date(2023, 12, 31), codes=["005930"], out_path=out_path
    )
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
        MetricInput(1000, 500, 1000, 50.0),
    )
    await engine.dispose()

    out_path = tmp_path / "out.json"
    manifest_path = tmp_path / "out.manifest.json"
    exit_code = await run_export_cli(
        [
            "--as-of",
            "2023-12-31",
            "--db-url",
            db_url,
            "--out",
            str(out_path),
            "--manifest",
            str(manifest_path),
        ]
    )
    assert exit_code == 0
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["schema_version"] == "1"
    assert manifest["revision_mode"] == "restated_only"
    assert manifest["as_of"] == "2023-12-31"
    assert manifest["record_count"] == 1
    assert manifest["code_count"] == 1
    assert manifest["source"] == "dart"
    assert manifest["sha256"] == hashlib.sha256(out_path.read_bytes()).hexdigest()


def _corp_code_for(code: str) -> str:
    """테스트용 8자리 기업코드를 만든다."""
    return f"00{code}"


async def _seed_database(
    db_url: str,
    filings: Sequence[tuple[str, str, date, int, MetricInput]],
) -> None:
    """`(rcept_no, code, rcept_dt, bsns_year, metric)` 목록을 SQLite에 기록한다."""
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    try:
        await store.create_tables_for_test()
        codes = list(dict.fromkeys(filing[1] for filing in filings))
        await store.upsert_corp_codes(
            [CorpCodeInput(_corp_code_for(code), code, code, None) for code in codes]
        )
        for rcept_no, code, rcept_dt, bsns_year, metric in filings:
            await store.record_filing_and_metric(
                FilingInput(
                    rcept_no,
                    _corp_code_for(code),
                    code,
                    rcept_dt,
                    bsns_year,
                    "11011",
                    "CFS",
                    "사업보고서",
                    "a" * 64,
                    "https://x",
                ),
                metric,
            )
    finally:
        await engine.dispose()


async def _export(
    db_url: str,
    out_path: Path,
    *,
    as_of: date = date(2023, 12, 31),
    codes: Sequence[str] | None = None,
) -> dict[str, object]:
    """저장소를 열어 export하고 기본 manifest JSON을 돌려준다."""
    engine = make_dart_engine(db_url)
    store = DartStore(engine, schema=None)
    try:
        await export_dart_pit_from_store(store, as_of=as_of, codes=codes, out_path=out_path)
    finally:
        await engine.dispose()
    manifest_path = out_path.with_suffix(".manifest.json")
    return json.loads(manifest_path.read_text(encoding="utf-8"))


async def test_export_json_contains_all_nine_fields(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path}/fields.db"
    await _seed_database(
        db_url,
        [
            (
                "20230315000001",
                "005930",
                date(2023, 3, 15),
                2022,
                MetricInput(1000, 500, 1000, 50.0),
            )
        ],
    )
    out_path = tmp_path / "fields.json"
    await _export(db_url, out_path, codes=["005930"])

    assert json.loads(out_path.read_text(encoding="utf-8")) == [
        {
            "code": "005930",
            "available_date": "2023-03-15",
            "operating_income": 1000.0,
            "debt_ratio": 50.0,
            "rcept_no": "20230315000001",
            "bsns_year": 2022,
            "reprt_code": "11011",
            "fs_div": "CFS",
            "is_correction": False,
        }
    ]


async def test_export_excludes_filings_after_as_of(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path}/cutoff.db"
    await _seed_database(
        db_url,
        [
            (
                "20220315000001",
                "005930",
                date(2022, 3, 15),
                2021,
                MetricInput(100, 500, 1000, 50.0),
            ),
            (
                "20230315000001",
                "005930",
                date(2023, 3, 15),
                2022,
                MetricInput(200, 500, 1000, 40.0),
            ),
        ],
    )
    out_path = tmp_path / "cutoff.json"
    manifest = await _export(db_url, out_path, as_of=date(2022, 12, 31), codes=["005930"])

    raw = json.loads(out_path.read_text(encoding="utf-8"))
    assert [record["available_date"] for record in raw] == ["2022-03-15"]
    assert manifest["record_count"] == 1


async def test_export_empty_store_writes_empty_list_and_zero_counts(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path}/empty.db"
    await _seed_database(db_url, [])
    out_path = tmp_path / "empty.json"
    manifest = await _export(db_url, out_path)

    assert json.loads(out_path.read_text(encoding="utf-8")) == []
    assert manifest["record_count"] == 0
    assert manifest["code_count"] == 0
    assert manifest["sha256"] == hashlib.sha256(out_path.read_bytes()).hexdigest()


async def test_export_multi_code_counts_and_code_order(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path}/multi.db"
    await _seed_database(
        db_url,
        [
            (
                "20230315000001",
                "005930",
                date(2023, 3, 15),
                2022,
                MetricInput(1000, 500, 1000, 50.0),
            ),
            (
                "20230320000001",
                "000660",
                date(2023, 3, 20),
                2022,
                MetricInput(2000, 400, 1000, 40.0),
            ),
        ],
    )
    out_path = tmp_path / "multi.json"
    manifest = await _export(db_url, out_path)

    raw = json.loads(out_path.read_text(encoding="utf-8"))
    assert [record["code"] for record in raw] == ["000660", "005930"]
    assert manifest["record_count"] == len(raw)
    assert manifest["code_count"] == len({record["code"] for record in raw})


async def test_export_cli_writes_default_manifest_path(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path}/default_manifest.db"
    await _seed_database(
        db_url,
        [
            (
                "20230315000001",
                "005930",
                date(2023, 3, 15),
                2022,
                MetricInput(1000, 500, 1000, 50.0),
            )
        ],
    )
    out_path = tmp_path / "out.json"

    exit_code = await run_export_cli(
        ["--as-of", "2023-12-31", "--db-url", db_url, "--out", str(out_path)]
    )

    assert exit_code == 0
    manifest_path = tmp_path / "out.manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["sha256"] == hashlib.sha256(out_path.read_bytes()).hexdigest()


async def test_export_cli_uses_codes_file(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path}/codes_file.db"
    await _seed_database(
        db_url,
        [
            (
                "20230315000001",
                "005930",
                date(2023, 3, 15),
                2022,
                MetricInput(1000, 500, 1000, 50.0),
            ),
            (
                "20230320000001",
                "000660",
                date(2023, 3, 20),
                2022,
                MetricInput(2000, 400, 1000, 40.0),
            ),
        ],
    )
    codes_file = tmp_path / "codes.json"
    codes_file.write_text('["005930"]', encoding="utf-8")
    out_path = tmp_path / "codes_file.json"

    exit_code = await run_export_cli(
        [
            "--as-of",
            "2023-12-31",
            "--db-url",
            db_url,
            "--codes-file",
            str(codes_file),
            "--out",
            str(out_path),
        ]
    )

    assert exit_code == 0
    raw = json.loads(out_path.read_text(encoding="utf-8"))
    assert [record["code"] for record in raw] == ["005930"]


async def test_export_cli_uses_codes_from_cache(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path}/codes_cache.db"
    await _seed_database(
        db_url,
        [
            (
                "20230315000001",
                "005930",
                date(2023, 3, 15),
                2022,
                MetricInput(1000, 500, 1000, 50.0),
            ),
            (
                "20230320000001",
                "000660",
                date(2023, 3, 20),
                2022,
                MetricInput(2000, 400, 1000, 40.0),
            ),
        ],
    )
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "005930.pkl").write_bytes(b"")
    out_path = tmp_path / "codes_cache.json"

    exit_code = await run_export_cli(
        [
            "--as-of",
            "2023-12-31",
            "--db-url",
            db_url,
            "--codes-from-cache",
            str(cache_dir),
            "--out",
            str(out_path),
        ]
    )

    assert exit_code == 0
    raw = json.loads(out_path.read_text(encoding="utf-8"))
    assert [record["code"] for record in raw] == ["005930"]


async def test_export_cli_rejects_both_codes_inputs(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    codes_file = tmp_path / "codes.json"
    codes_file.write_text("[]", encoding="utf-8")

    with pytest.raises(SystemExit):
        await run_export_cli(
            [
                "--as-of",
                "2023-12-31",
                "--out",
                str(tmp_path / "out.json"),
                "--codes-file",
                str(codes_file),
                "--codes-from-cache",
                str(cache_dir),
            ]
        )


@pytest.mark.parametrize("env_name", ["DART_DB_URL", "DB_URL"])
async def test_export_cli_falls_back_to_env_db_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env_name: str
) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path}/env.db"
    await _seed_database(
        db_url,
        [
            (
                "20230315000001",
                "005930",
                date(2023, 3, 15),
                2022,
                MetricInput(1000, 500, 1000, 50.0),
            )
        ],
    )
    monkeypatch.delenv("DART_DB_URL", raising=False)
    monkeypatch.delenv("DB_URL", raising=False)
    monkeypatch.setenv(env_name, db_url)
    out_path = tmp_path / "env_out.json"

    exit_code = await run_export_cli(["--as-of", "2023-12-31", "--out", str(out_path)])

    assert exit_code == 0
    assert out_path.is_file()


async def test_export_cli_returns_config_error_without_db_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DART_DB_URL", raising=False)
    monkeypatch.delenv("DB_URL", raising=False)

    exit_code = await run_export_cli(["--as-of", "2023-12-31", "--out", str(tmp_path / "out.json")])

    assert exit_code == EXIT_CONFIG_ERROR


async def test_export_cli_returns_config_error_for_missing_codes_file(
    tmp_path: Path,
) -> None:
    exit_code = await run_export_cli(
        [
            "--as-of",
            "2023-12-31",
            "--db-url",
            f"sqlite+aiosqlite:///{tmp_path}/missing.db",
            "--codes-file",
            str(tmp_path / "absent.json"),
            "--out",
            str(tmp_path / "out.json"),
        ]
    )

    assert exit_code == EXIT_CONFIG_ERROR


async def test_export_cli_returns_config_error_for_malformed_db_url(
    tmp_path: Path,
) -> None:
    exit_code = await run_export_cli(
        [
            "--as-of",
            "2023-12-31",
            "--db-url",
            "not a url",
            "--out",
            str(tmp_path / "out.json"),
        ]
    )

    assert exit_code == EXIT_CONFIG_ERROR
