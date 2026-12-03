"""DART `document.xml` 원문 XML 파서(폴백).

XBRL(`fnlttXbrl.xml`)이 없는 2015~2020년 일부 공시를 위해, 사업보고서
원문의 `요약재무정보` 표에서 영업이익·부채총계·자본총계를 읽는다.
DART 원문은 CP949로 저장되거나 헤더와 다른 인코딩을 쓰고, 본문에
이스케이프되지 않은 `<`/`&`가 섞여 있어 정리 후 파싱한다.
"""

from __future__ import annotations

import io
import math
import re
import zipfile
from dataclasses import replace
from xml.etree import ElementTree

from src.dart.store import AsFiledMetricInput
from src.dart.xbrl import CAPITAL_IMPAIRED_DEBT_RATIO

_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_BARE_AMP = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9A-Fa-f]+);)")
_UNKNOWN_ENTITY = re.compile(r"&[A-Za-z][A-Za-z0-9]+;")
_BARE_LT = re.compile(r"<(?![A-Za-z_/!?])")
_XML_DECLARATION = re.compile(r"<\?xml[^>]*\?>")

_CELL_TAGS = {"TD", "TH", "TE", "TU"}
_SUMMARY_TITLE = "요약재무정보"
_UNIT_PATTERN = re.compile(r"단위\s*[:\uff1a]?\s*(천원|백만원|원)")
_UNIT_MULTIPLIERS = {"원": 1.0, "천원": 1_000.0, "백만원": 1_000_000.0}
_DEFAULT_UNIT = 1_000.0
_AMOUNT_PATTERN = re.compile(r"^\(?-?(?:\d{1,3}(?:,\d{3})+|\d{1,15})\)?$")


def _local(tag: str) -> str:
    """네임스페이스를 제거한 태그 이름."""
    return tag.rsplit("}", 1)[-1]


def decode_dart_xml(raw: bytes) -> str:
    """DART 원문 바이트를 UTF-8 → CP949 순서로 디코드한다."""
    for encoding in ("utf-8", "cp949"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def sanitize_dart_xml(text: str) -> str:
    """XML 선언·제어문자·비정형 엔티티·본문 `<`를 정리한다."""
    text = _XML_DECLARATION.sub("", text, count=1)
    text = _INVALID_XML.sub("", text)
    text = _UNKNOWN_ENTITY.sub(" ", text)
    text = _BARE_AMP.sub("&amp;", text)
    return _BARE_LT.sub("&lt;", text)


def _parse_amount(text: str) -> float | None:
    """표 셀 숫자를 float로 바꾼다(괄호 음수, `-` 결측, 병합 셀 거부)."""
    cleaned = text.strip().replace(" ", "")
    if not cleaned or cleaned in {"-", "\u2013", "\u2014"}:
        return None
    if not _AMOUNT_PATTERN.fullmatch(cleaned):
        return None
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    if negative:
        cleaned = cleaned[1:-1]
    try:
        value = float(cleaned.replace(",", ""))
    except ValueError:
        return None
    return -value if negative else value


def _row_cells(row: ElementTree.Element) -> list[str]:
    """`TR`의 직계 셀 텍스트를 순서대로 돌려준다."""
    return ["".join((child.text or "").split()) for child in row if _local(child.tag) in _CELL_TAGS]


def _summary_tables(
    root: ElementTree.Element,
) -> list[tuple[str, list[list[str]], float]]:
    """`요약재무정보` 표를 (직전 TITLE, 행 목록, 단위 배수)로 돌려준다."""
    tables: list[tuple[str, list[list[str]], float]] = []
    last_title = ""
    for element in root.iter():
        text = (element.text or "").strip()
        if _local(element.tag) == "TITLE":
            last_title = text or last_title
        if _local(element.tag) != "TABLE":
            continue
        rows = [_row_cells(row) for row in element.iter() if _local(row.tag) == "TR"]
        rows = [row for row in rows if any(row)]
        if not rows:
            continue
        joined = " ".join(cell for row in rows for cell in row)
        if _SUMMARY_TITLE in last_title or (
            "부채총계" in joined and "자본총계" in joined and "영업이익" in joined
        ):
            table_unit = _DEFAULT_UNIT
            match = _UNIT_PATTERN.search(joined)
            if match:
                table_unit = _UNIT_MULTIPLIERS[match.group(1)]
            tables.append((last_title, rows, table_unit))
    return tables


def _row_value(rows: list[list[str]], labels: tuple[str, ...]) -> float | None:
    """라벨이 정확히 일치하는 첫 행의 당기 값을 돌려준다.

    병합 셀로 라벨이 여러 개 붙은 행은 정확 일치하지 않으므로 제외한다.
    """
    for row in rows:
        if row and row[0].replace(" ", "") in labels:
            return _first_value(row)
    return None


def _first_value(row: list[str] | None, column: int = 1) -> float | None:
    """행의 지정 열(기본 당기) 값을 숫자로 읽는다."""
    if row is None or len(row) <= column:
        return None
    return _parse_amount(row[column])


def _table_metrics(rows: list[list[str]], fs_div: str, unit: float) -> AsFiledMetricInput | None:
    """표 하나에서 CFS/OFS 지표를 뽑아 KRW로 환산한다."""
    operating_income = _row_value(rows, ("영업이익", "영업이익(손실)"))
    liabilities = _row_value(rows, ("부채총계",))
    equity = _row_value(rows, ("자본총계",))
    if operating_income is None and liabilities is None and equity is None:
        return None
    debt_ratio: float | None = None
    if equity is not None and equity <= 0.0:
        debt_ratio = CAPITAL_IMPAIRED_DEBT_RATIO
    elif liabilities is not None and equity:
        debt_ratio = liabilities / equity * 100.0
    return AsFiledMetricInput(
        rcept_no="",
        fs_div=fs_div,
        operating_income=(None if operating_income is None else round(operating_income * unit)),
        liabilities=None if liabilities is None else round(liabilities * unit),
        equity=None if equity is None else round(equity * unit),
        debt_ratio=debt_ratio,
        parse_method=f"dart_xml_unit_{int(unit)}",
    )


def scale_with_reference(
    metric: AsFiledMetricInput,
    reference: dict[str, float | None],
) -> AsFiledMetricInput:
    """restated 값과의 자릿수 비율로 단위 배수를 보정한다.

    원문 표의 단위 표기가 오염된 경우(원/천원/백만원 혼동) 값의 자릿수만
    맞추기 위한 보조 수단이다. 비율이 10배 이상 어긋나면 보정하지 않는다.
    """
    ratios: list[float] = []
    for field in ("operating_income", "liabilities", "equity"):
        doc_value = getattr(metric, field)
        ref_value = reference.get(field)
        if doc_value and ref_value and doc_value != 0 and ref_value != 0:
            ratios.append(float(ref_value) / float(doc_value))
    if not ratios:
        return metric
    ratios.sort()
    median = ratios[len(ratios) // 2]
    if median <= 0:
        return metric
    scales = (1.0, 1_000.0, 1_000_000.0)
    scale = min(scales, key=lambda candidate: abs(math.log10(median / candidate)))
    if abs(math.log10(median / scale)) > 1.0:
        return metric
    return replace(
        metric,
        operating_income=(
            None if metric.operating_income is None else round(metric.operating_income * scale)
        ),
        liabilities=(None if metric.liabilities is None else round(metric.liabilities * scale)),
        equity=None if metric.equity is None else round(metric.equity * scale),
        parse_method=f"dart_xml_scaled_{int(scale)}",
    )


def parse_dart_document_zip(zip_bytes: bytes, *, rcept_no: str) -> list[AsFiledMetricInput]:
    """사업보고서 원문 ZIP에서 CFS/OFS 지표를 파싱한다.

    요약재무정보 표가 2개면 순서대로 CFS/OFS로 본다(2015~2020 관행).
    1개면 직전 TITLE의 `연결`/`별도` 표기로 판정하고, 없으면 OFS로 둔다.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            names = archive.namelist()
            main_name = next(
                (name for name in names if name.rstrip("/").endswith(f"{rcept_no}.xml")),
                None,
            )
            if main_name is None:
                candidates = [name for name in names if name.lower().endswith(".xml")]
                if not candidates:
                    raise ValueError("xml file not found in zip")
                main_name = max(candidates, key=lambda name: len(archive.read(name)))
            raw = archive.read(main_name)
    except zipfile.BadZipFile as exc:
        raise ValueError("invalid dart document zip") from exc

    try:
        root = ElementTree.fromstring(sanitize_dart_xml(decode_dart_xml(raw)))
    except ElementTree.ParseError as exc:
        raise ValueError("invalid dart document xml") from exc

    tables = _summary_tables(root)
    if not tables:
        raise ValueError("summary financial table not found")

    metrics: list[AsFiledMetricInput] = []
    for index, (title, rows, unit) in enumerate(tables[:2]):
        if index == 0:
            fs_div = "CFS"
        elif "별도" in title or "OFS" in title.upper():
            fs_div = "OFS"
        else:
            fs_div = "OFS"
        if len(tables) == 1:
            fs_div = "CFS" if "연결" in title else "OFS"
        metric = _table_metrics(rows, fs_div, unit)
        if metric is not None:
            metrics.append(metric)
    if not metrics:
        raise ValueError("summary table has no metrics")
    return metrics
