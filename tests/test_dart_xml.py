"""DART `document.xml` 폴백 파서 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

import io
import zipfile

import pytest

from src.dart.dart_xml import parse_dart_document_zip


def _document_zip(rcept_no: str = "20150629000211") -> bytes:
    rows = (
        "<TR><TD>구분</TD><TD>제1기</TD></TR>"
        "<TR><TD>부채총계</TD><TD>500</TD></TR>"
        "<TR><TD>자본총계</TD><TD>2,000</TD></TR>"
        "<TR><TD>영업이익(손실)</TD><TD>(1,000)</TD></TR>"
    )
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        "<DOCUMENT><TITLE>1. 요약재무정보</TITLE><P>(단위: 천원)</P>"
        f"<TABLE>{rows}</TABLE>"
        "<TITLE>1. 요약재무정보</TITLE><TABLE>"
        "<TR><TD>구분</TD><TD>제1기</TD></TR>"
        "<TR><TD>부채총계</TD><TD>400</TD></TR>"
        "<TR><TD>자본총계</TD><TD>1,800</TD></TR>"
        "<TR><TD>영업이익(손실)</TD><TD>900</TD></TR>"
        "</TABLE>"
        "<P><이사ㆍ감사 전체의 보수현황></P>"
        "</DOCUMENT>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(f"{rcept_no}.xml", xml.encode("cp949"))
    return buffer.getvalue()


def test_parse_dart_document_zip_reads_summary_tables() -> None:
    metrics = parse_dart_document_zip(_document_zip(), rcept_no="20150629000211")

    assert [metric.fs_div for metric in metrics] == ["CFS", "OFS"]
    cfs = metrics[0]
    assert cfs.operating_income == -1_000_000
    assert cfs.liabilities == 500_000
    assert cfs.equity == 2_000_000
    assert cfs.debt_ratio == 25.0
    assert cfs.parse_method == "dart_xml_unit_1000"
    assert metrics[1].operating_income == 900_000


def test_parse_dart_document_zip_requires_summary_table() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("20150629000211.xml", "<DOCUMENT><P>none</P></DOCUMENT>")

    with pytest.raises(ValueError, match="summary"):
        parse_dart_document_zip(buffer.getvalue(), rcept_no="20150629000211")
