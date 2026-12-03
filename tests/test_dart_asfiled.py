"""as-filed Phase 1.5 대상 산정·원문 다운로드 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

import io
import zipfile
from datetime import date
from pathlib import Path

import httpx
import pytest

from src.dart.asfiled import (
    AsFiledTarget,
    build_asfiled_targets,
    collect_asfiled_documents,
)
from src.dart.collector import DartNoDataError, OpenDartClient
from src.dart.store import AnnualFilingEvent, DartStore, make_dart_engine
from src.dart.xbrl import parse_xbrl_zip


def _xbrl_zip() -> bytes:
    """CFS/OFS 컨텍스트를 가진 최소 XBRL ZIP을 만든다."""
    contexts = []
    facts = []
    for _fs_div, member, income, liabilities, equity in (
        ("CFS", "ConsolidatedMember", "1000", "500", "2000"),
        ("OFS", "SeparateMember", "900", "400", "1800"),
    ):
        duration = f"CFY2020dFY_{member}"
        instant = f"CFY2020eFY_{member}"
        contexts.append(
            f'<context id="{duration}"><entity><identifier scheme="x">001</identifier>'
            f"</entity><period><startDate>2020-01-01</startDate>"
            f"<endDate>2020-12-31</endDate></period><scenario>"
            f'<xbrldi:explicitMember dimension="ifrs-full:ConsolidatedAndSeparate'
            f'FinancialStatementsAxis">ifrs-full:{member}</xbrldi:explicitMember>'
            f"</scenario></context>"
        )
        contexts.append(
            f'<context id="{instant}"><entity><identifier scheme="x">001</identifier>'
            f"</entity><period><instant>2020-12-31</instant></period><scenario>"
            f'<xbrldi:explicitMember dimension="ifrs-full:ConsolidatedAndSeparate'
            f'FinancialStatementsAxis">ifrs-full:{member}</xbrldi:explicitMember>'
            f"</scenario></context>"
        )
        facts.append(
            f'<ifrs-full:OperatingIncomeLoss contextRef="{duration}" unitRef="KRW">'
            f"{income}</ifrs-full:OperatingIncomeLoss>"
        )
        facts.append(
            f'<ifrs-full:Liabilities contextRef="{instant}" unitRef="KRW">'
            f"{liabilities}</ifrs-full:Liabilities>"
        )
        facts.append(
            f'<ifrs-full:Equity contextRef="{instant}" unitRef="KRW">{equity}</ifrs-full:Equity>'
        )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<xbrl xmlns="http://www.xbrl.org/2003/instance" '
        'xmlns:ifrs-full="http://xbrl.ifrs.org/taxonomy/2019-03-27/ifrs-full" '
        'xmlns:xbrldi="http://xbrl.org/2006/xbrldi">'
        + "".join(contexts)
        + "".join(facts)
        + "</xbrl>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("sample.xbrl", xml)
    return buffer.getvalue()


def test_parse_xbrl_zip_extracts_cfs_and_ofs() -> None:
    metrics = parse_xbrl_zip(_xbrl_zip())

    assert [metric.fs_div for metric in metrics] == ["CFS", "OFS"]
    cfs = metrics[0]
    assert cfs.operating_income == 1000
    assert cfs.liabilities == 500
    assert cfs.equity == 2000
    assert cfs.debt_ratio == pytest.approx(25.0)
    ofs = metrics[1]
    assert ofs.debt_ratio == pytest.approx(400 / 1800 * 100)


def _event(  # noqa: PLR0913 — 테스트 입력 묶음
    rcept_no: str,
    rcept_dt: date,
    *,
    corp_code: str = "00126380",
    stock_code: str | None = "005930",
    bsns_year: int = 2020,
    report_code: str = "11011",
    report_nm: str = "사업보고서",
    is_correction: bool = False,
) -> AnnualFilingEvent:
    return AnnualFilingEvent(
        rcept_no=rcept_no,
        corp_code=corp_code,
        stock_code=stock_code,
        rcept_dt=rcept_dt,
        bsns_year=bsns_year,
        reprt_code=report_code,
        report_nm=report_nm,
        is_correction=is_correction,
    )


def test_build_asfiled_targets_uses_original_of_substantive_group() -> None:
    events = [
        _event("20210315000001", date(2021, 3, 15)),
        _event(
            "20210601000002",
            date(2021, 6, 1),
            report_nm="[기재정정] 사업보고서",
            is_correction=True,
        ),
        _event("20220315000003", date(2022, 3, 15), corp_code="00000002", stock_code="000002"),
        _event(
            "20210901000004",
            date(2021, 9, 1),
            corp_code="00000003",
            stock_code="000003",
            bsns_year=2021,
            report_nm="[첨부정정] 사업보고서",
            is_correction=True,
        ),
    ]

    targets = build_asfiled_targets(events)

    assert len(targets) == 1
    target = targets[0]
    assert target.rcept_no == "20210315000001"
    assert target.correction_count == 1
    assert target.stock_code == "005930"


async def test_fetch_document_zip_returns_zip_and_masks_key() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("document.xml", "<xml/>")
    payload = buffer.getvalue()

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as raw_client:
        client = OpenDartClient("SECRET", client=raw_client)
        content, source_url = await client.fetch_document_zip("20210315000001")

    assert content == payload
    assert "SECRET" not in source_url
    assert "crtfc_key" not in source_url


@pytest.mark.parametrize("status", ["013", "014"])
async def test_fetch_document_zip_raises_no_data_on_empty_status(status: str) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": status, "message": "no data"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as raw_client:
        client = OpenDartClient("SECRET", client=raw_client)
        with pytest.raises(DartNoDataError):
            await client.fetch_document_zip("20210315000001")


class _FakeClient:
    """`fetch_xbrl_zip`만 흉내 내는 테스트 더블."""

    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.calls = 0

    async def fetch_xbrl_zip(self, rcept_no: str, reprt_code: str) -> tuple[bytes, str]:
        self.calls += 1
        return (
            self.payload,
            f"https://opendart.fss.or.kr/api/fnlttXbrl.xml?rcept_no={rcept_no}"
            f"&reprt_code={reprt_code}",
        )


async def _make_store(tmp_path: Path) -> DartStore:
    engine = make_dart_engine(f"sqlite+aiosqlite:///{tmp_path}/dart.db")
    store = DartStore(engine, schema=None)
    await store.create_tables_for_test()
    return store


async def test_collect_asfiled_documents_persists_status_and_raw(tmp_path: Path) -> None:
    store = await _make_store(tmp_path)
    target = AsFiledTarget(
        rcept_no="20210315000001",
        corp_code="00126380",
        stock_code="005930",
        bsns_year=2020,
        reprt_code="11011",
        rcept_dt=date(2021, 3, 15),
        correction_count=1,
    )
    payload = _xbrl_zip()
    client = _FakeClient(payload)

    stats = await collect_asfiled_documents(
        store,
        client,  # type: ignore[arg-type]
        [target],
        call_date=date(2026, 12, 3),
        max_requests=10,
        raw_dir=tmp_path / "raw",
    )

    assert stats.requested == 1
    assert stats.success == 1
    assert stats.quota_used == 1
    assert (tmp_path / "raw" / f"{target.rcept_no}.zip").read_bytes() == payload
    assert await store.get_asfiled_document_statuses([target.rcept_no]) == {
        target.rcept_no: "success"
    }
    metrics = await store.get_asfiled_metrics(target.rcept_no)
    assert [metric.fs_div for metric in metrics] == ["CFS", "OFS"]
    assert metrics[0].operating_income == 1000

    second = await collect_asfiled_documents(
        store,
        client,  # type: ignore[arg-type]
        [target],
        call_date=date(2026, 12, 3),
        max_requests=10,
    )
    assert second.requested == 0
    assert client.calls == 1
