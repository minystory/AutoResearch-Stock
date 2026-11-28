"""Strategy Discovery v2 — 비-pykrx 수집기(DART PIT·KIS 수급) 테스트."""
from __future__ import annotations

import io
import json
import math
import zipfile
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import cast

import pandas as pd
import pytest

from src.collector.dart_pit import (
    CAPITAL_IMPAIRED_DEBT_RATIO,
    DART_API_KEY_ENV,
    collect_dart_pit_for_codes,
    export_pit_records_json,
    parse_corp_code_xml,
    parse_fnltt_rows,
    require_dart_api_key,
)
from src.collector.investor_flow import PitFundamentalRecord, load_or_flow_cache
from src.collector.kis_flow import (
    fetch_kis_investor_flow,
    normalize_kis_investor_rows,
)

MAX_DEBT_RATIO = 300.0
CORP_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<result>
  <list>
    <corp_code>00126380</corp_code>
    <corp_name>Samsung</corp_name>
    <stock_code>005930</stock_code>
  </list>
  <list>
    <corp_code>00164779</corp_code>
    <corp_name>SK Hynix</corp_name>
    <stock_code>000660</stock_code>
  </list>
  <list>
    <corp_code>00999999</corp_code>
    <corp_name>Unlisted</corp_name>
    <stock_code> </stock_code>
  </list>
</result>
"""


def test_require_dart_api_key_reads_env_without_exposing_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(DART_API_KEY_ENV, raising=False)
    with pytest.raises(RuntimeError, match="DART_API_KEY"):
        require_dart_api_key()
    monkeypatch.setenv(DART_API_KEY_ENV, "test-key-value")
    assert require_dart_api_key() == "test-key-value"


def test_parse_corp_code_xml_accepts_raw_and_zip() -> None:
    expected = {"005930": "00126380", "000660": "00164779"}
    assert parse_corp_code_xml(CORP_XML) == expected

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("CORPCODE.xml", CORP_XML)
    assert parse_corp_code_xml(buffer.getvalue()) == expected

    with pytest.raises(ValueError):
        parse_corp_code_xml(b"<result></result>")


def test_parse_fnltt_rows_computes_operating_income_and_debt_ratio() -> None:
    rows = [
        {"account_nm": "영업이익", "account_id": "dart_OperatingIncomeLoss",
         "thstrm_amount": "(1,234)"},
        {"account_nm": "부채총계", "account_id": "ifrs-full_Liabilities",
         "thstrm_amount": "10,000"},
        {"account_nm": "자본총계", "account_id": "ifrs-full_Equity",
         "thstrm_amount": "5,000"},
    ]
    record = parse_fnltt_rows(rows, code="005930", rcept_dt="20230315")
    assert record is not None
    assert record.code == "005930"
    assert record.available_date == date(2023, 3, 15)
    assert record.operating_income == pytest.approx(-1234.0)
    assert record.debt_ratio == pytest.approx(200.0)

    explicit = [
        {"account_nm": "영업이익",
         "account_id": "ifrs-full_ProfitLossFromOperatingActivities",
         "thstrm_amount": "500"},
        {"account_nm": "부채비율", "thstrm_amount": "150.5%"},
    ]
    explicit_record = parse_fnltt_rows(explicit, code="000660", rcept_dt="20221231")
    assert explicit_record is not None
    assert explicit_record.debt_ratio == pytest.approx(150.5)

    zero_equity = [
        {"account_nm": "영업이익", "thstrm_amount": "1"},
        {"account_nm": "부채총계", "thstrm_amount": "10"},
        {"account_nm": "자본총계", "thstrm_amount": "0"},
    ]
    zero_record = parse_fnltt_rows(zero_equity, code="A", rcept_dt="20230101")
    assert zero_record is not None
    assert zero_record.debt_ratio == CAPITAL_IMPAIRED_DEBT_RATIO

    assert parse_fnltt_rows([], code="A", rcept_dt="20230101") is None
    with pytest.raises(ValueError):
        parse_fnltt_rows(rows, code="A", rcept_dt="bad-date")


def test_negative_equity_becomes_finite_capital_impairment_ratio() -> None:
    rows = [
        {"account_nm": "영업이익", "thstrm_amount": "100"},
        {"account_nm": "부채총계", "thstrm_amount": "10,000"},
        {"account_nm": "자본총계", "thstrm_amount": "-5,000"},
    ]
    record = parse_fnltt_rows(rows, code="005930", rcept_dt="20230315")
    assert record is not None
    assert record.debt_ratio == CAPITAL_IMPAIRED_DEBT_RATIO
    assert math.isfinite(record.debt_ratio)
    assert record.debt_ratio > MAX_DEBT_RATIO


def test_parse_fnltt_rows_prefers_requested_financial_statement() -> None:
    rows = [
        {"fs_div": "OFS", "account_nm": "영업이익", "thstrm_amount": "100"},
        {"fs_div": "CFS", "account_nm": "영업이익", "thstrm_amount": "200"},
        {"fs_div": "CFS", "account_nm": "부채비율", "thstrm_amount": "50"},
    ]
    record = parse_fnltt_rows(rows, code="A", rcept_dt="20230315", fs_div="CFS")
    assert record is not None
    assert record.operating_income == pytest.approx(200.0)
    assert record.debt_ratio == pytest.approx(50.0)

    fallback = parse_fnltt_rows(rows, code="A", rcept_dt="20230315", fs_div="SFS")
    assert fallback is not None
    assert fallback.operating_income == pytest.approx(100.0)


def test_export_pit_records_json_is_loader_compatible(tmp_path: Path) -> None:
    records = [
        PitFundamentalRecord("005930", date(2023, 3, 15), 100.0, 200.0),
        PitFundamentalRecord("000660", date(2023, 3, 16), None, None),
    ]
    out = export_pit_records_json(records, tmp_path / "nested" / "pit.json")
    raw = json.loads(out.read_text(encoding="utf-8"))
    assert raw[0] == {
        "code": "005930",
        "available_date": "2023-03-15",
        "operating_income": 100.0,
        "debt_ratio": 200.0,
    }
    assert raw[1]["operating_income"] is None


def test_collect_dart_pit_uses_injected_offline_callbacks() -> None:
    calls: list[tuple[str, str, str]] = []

    def fetch_accounts(
        corp_code: str, year: str, reprt_code: str
    ) -> list[dict[str, str]]:
        calls.append((corp_code, year, reprt_code))
        return [
            {"account_nm": "영업이익", "thstrm_amount": "100"},
            {"account_nm": "부채총계", "thstrm_amount": "100"},
            {"account_nm": "자본총계", "thstrm_amount": "100"},
        ]

    records = collect_dart_pit_for_codes(
        ["005930", "999999"],
        fetch_corp_map=lambda: CORP_XML,
        fetch_accounts=fetch_accounts,
        rcept_dt_by_code={"005930": "20230315"},
        year="2022",
        reprt_code="11012",
    )
    assert len(records) == 1
    assert records[0].code == "005930"
    assert records[0].debt_ratio == pytest.approx(100.0)
    assert calls == [("00126380", "2022", "11012")]

    with pytest.raises((TypeError, ValueError)):
        collect_dart_pit_for_codes(
            ["005930"],
            fetch_corp_map=lambda: CORP_XML,
            fetch_accounts=fetch_accounts,
            rcept_dt_by_code=cast("Mapping[str, str]", "20230315"),
            year="2022",
        )
    with pytest.raises(ValueError):
        collect_dart_pit_for_codes(
            ["005930"],
            fetch_corp_map=lambda: CORP_XML,
            fetch_accounts=fetch_accounts,
            rcept_dt_by_code={"005930": "20230315"},
            year="",
        )


def test_normalize_kis_investor_rows_sorts_and_derives_net_sum() -> None:
    rows = [
        {"stck_bsop_date": "20230104", "frgn_ntby_tr_pbmn": "1,000",
         "orgn_ntby_tr_pbmn": "-500"},
        {"stck_bsop_date": "20230103", "frgn_ntby_tr_pbmn": "300",
         "orgn_ntby_tr_pbmn": "200"},
    ]
    frame = normalize_kis_investor_rows(rows)
    assert list(frame.columns) == ["foreign_net", "inst_net", "net_sum"]
    assert frame.index.is_monotonic_increasing
    assert frame.loc["2023-01-03", "net_sum"] == pytest.approx(500.0)
    assert frame.loc["2023-01-04", "net_sum"] == pytest.approx(500.0)

    with pytest.raises(ValueError, match="frgn_ntby_tr_pbmn"):
        normalize_kis_investor_rows(
            [{"stck_bsop_date": "20230103", "orgn_ntby_tr_pbmn": "1"}]
        )


def test_fetch_kis_investor_flow_uses_and_writes_cache(tmp_path: Path) -> None:
    calls: list[tuple[str, str, str]] = []

    def fetch_rows(ticker: str, start: str, end: str) -> list[dict[str, str]]:
        calls.append((ticker, start, end))
        return [
            {"stck_bsop_date": "20230103", "frgn_ntby_tr_pbmn": "100",
             "orgn_ntby_tr_pbmn": "200"},
        ]

    cache_dir = str(tmp_path / "flow")
    first = fetch_kis_investor_flow(
        "005930", "20230101", "20230131", fetch_rows=fetch_rows, cache_dir=cache_dir
    )
    second = fetch_kis_investor_flow(
        "005930", "20230101", "20230131", fetch_rows=fetch_rows, cache_dir=cache_dir
    )
    assert len(calls) == 1
    pd.testing.assert_frame_equal(first, second)
    cached = load_or_flow_cache(
        "005930", "20230101", "20230131", cache_dir=cache_dir
    )
    assert cached is not None
    pd.testing.assert_frame_equal(first, cached)


def test_fetch_kis_investor_flow_does_not_cache_empty_result(
    tmp_path: Path,
) -> None:
    cache_dir = tmp_path / "empty-flow"
    out = fetch_kis_investor_flow(
        "005930",
        "20230101",
        "20230131",
        fetch_rows=lambda _ticker, _start, _end: [],
        cache_dir=str(cache_dir),
    )
    assert out.empty
    assert list(cache_dir.glob("*.pkl")) == []
