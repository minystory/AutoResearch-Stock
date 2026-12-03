"""DART `fnlttXbrl.xml` XBRL 인스턴스 파서.

`fnlttXbrl.xml`은 접수번호(`rcept_no`)별 원공시 XBRL을 ZIP으로 돌려준다.
컨텍스트의 기간·연결/별도 차원을 읽어 영업이익·부채총계·자본총계를
CFS/OFS별로 뽑는다. Phase 1의 `fnlttSinglAcntAll`(restated)과 달리
원공시 시점 값을 복원하는 것이 목적이다.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from datetime import date
from xml.etree import ElementTree

from src.dart.store import AsFiledMetricInput

CAPITAL_IMPAIRED_DEBT_RATIO = 1_000_000.0

_OPERATING_INCOME_NAMES = ("OperatingIncomeLoss", "ProfitLossFromOperatingActivities")
_LIABILITY_NAMES = ("Liabilities",)
_EQUITY_NAMES = ("Equity",)
_CONSOLIDATION_AXIS = "ConsolidatedAndSeparateFinancialStatementsAxis"
_CONSOLIDATED_MEMBER = "ConsolidatedMember"
_SEPARATE_MEMBER = "SeparateMember"
_CURRENT_PREFIX = "CFY"


def _local(tag: str) -> str:
    """네임스페이스를 제거한 태그/이름을 돌려준다."""
    return tag.rsplit("}", 1)[-1]


def _parse_date(value: str | None) -> date | None:
    """`YYYY-MM-DD` 문자열을 date로 파싱한다."""
    text = (value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _parse_amount(value: str | None) -> float | None:
    """XBRL 숫자 문자열을 float로 바꾼다(괄호는 음수, `-`는 결측)."""
    text = (value or "").strip().replace(",", "").replace(" ", "")
    if not text or text in {"-", "—"}:
        return None
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    try:
        amount = float(text)
    except ValueError:
        return None
    return -amount if negative else amount


@dataclass(frozen=True, slots=True)
class _Context:
    """XBRL 컨텍스트의 기간·차원 정보."""

    context_id: str
    start: date | None
    end: date | None
    instant: date | None
    dimensions: tuple[tuple[str, str], ...]


def _read_contexts(root: ElementTree.Element) -> dict[str, _Context]:
    """컨텍스트 id별 기간·차원 정보를 읽는다."""
    contexts: dict[str, _Context] = {}
    for element in root.iter():
        if _local(element.tag) != "context":
            continue
        context_id = element.attrib.get("id", "")
        start = end = instant = None
        dimensions: list[tuple[str, str]] = []
        for node in element.iter():
            name = _local(node.tag)
            if name == "startDate":
                start = _parse_date(node.text)
            elif name == "endDate":
                end = _parse_date(node.text)
            elif name == "instant":
                instant = _parse_date(node.text)
            elif name == "explicitMember":
                dimension = node.attrib.get("dimension", "").rsplit(":", 1)[-1]
                member = (node.text or "").strip().rsplit(":", 1)[-1]
                dimensions.append((dimension, member))
        contexts[context_id] = _Context(
            context_id=context_id,
            start=start,
            end=end,
            instant=instant,
            dimensions=tuple(dimensions),
        )
    return contexts


def _current_period_end(contexts: dict[str, _Context]) -> date | None:
    """당기(`CFY`) 기간 종료일을 고른다. 없으면 전체 duration 최댓값."""
    candidates = [
        context.end
        for context in contexts.values()
        if context.end is not None
        and context.start is not None
        and _CURRENT_PREFIX in context.context_id
    ]
    if not candidates:
        candidates = [
            context.end
            for context in contexts.values()
            if context.end is not None and context.start is not None
        ]
    if not candidates:
        return None
    return max(candidate for candidate in candidates if candidate is not None)


def _is_fs_context(context: _Context, member: str, period_end: date) -> bool:
    """해당 연결/별도 차원만 가진 당기 컨텍스트인지 판정한다."""
    if period_end not in {context.end, context.instant}:
        return False
    other_dimensions = [
        dimension for dimension, _ in context.dimensions if _CONSOLIDATION_AXIS not in dimension
    ]
    if other_dimensions:
        return False
    return any(value == member for _, value in context.dimensions)


def _facts_by_name(root: ElementTree.Element) -> dict[str, list[tuple[str, float]]]:
    """숫자 fact를 계정명별로 모은다."""
    facts: dict[str, list[tuple[str, float]]] = {}
    for element in root.iter():
        name = _local(element.tag)
        if name in {"context", "unit", "schemaRef", "explicitMember", "scenario"}:
            continue
        amount = _parse_amount(element.text)
        if amount is None:
            continue
        context_ref = element.attrib.get("contextRef")
        if not context_ref:
            continue
        facts.setdefault(name, []).append((context_ref, amount))
    return facts


def _pick_fact(  # noqa: PLR0913 — 컨텍스트 선택 조건 묶음
    facts: dict[str, list[tuple[str, float]]],
    names: tuple[str, ...],
    contexts: dict[str, _Context],
    *,
    member: str,
    period_end: date,
    instant: bool,
) -> float | None:
    """주어진 컨텍스트 조건에 맞는 첫 fact 값을 돌려준다."""
    for name in names:
        for context_ref, amount in facts.get(name, []):
            context = contexts.get(context_ref)
            if context is None:
                continue
            if instant and context.instant != period_end:
                continue
            if not instant and context.end != period_end:
                continue
            if not _is_fs_context(context, member, period_end):
                continue
            return amount
    return None


def parse_xbrl_zip(zip_bytes: bytes) -> list[AsFiledMetricInput]:
    """XBRL ZIP에서 CFS/OFS 지표를 파싱한다.

    Raises:
        ValueError: ZIP에 XBRL이 없거나 XML이 깨졌을 때.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            name = next(
                (item for item in archive.namelist() if item.lower().endswith(".xbrl")),
                None,
            )
            if name is None:
                raise ValueError("xbrl file not found in zip")
            root = ElementTree.fromstring(archive.read(name))
    except zipfile.BadZipFile as exc:
        raise ValueError("invalid xbrl zip") from exc
    except ElementTree.ParseError as exc:
        raise ValueError("invalid xbrl xml") from exc

    contexts = _read_contexts(root)
    period_end = _current_period_end(contexts)
    if period_end is None:
        raise ValueError("xbrl period end not found")
    facts = _facts_by_name(root)

    metrics: list[AsFiledMetricInput] = []
    for fs_div, member in (
        ("CFS", _CONSOLIDATED_MEMBER),
        ("OFS", _SEPARATE_MEMBER),
    ):
        operating_income = _pick_fact(
            facts,
            _OPERATING_INCOME_NAMES,
            contexts,
            member=member,
            period_end=period_end,
            instant=False,
        )
        liabilities = _pick_fact(
            facts,
            _LIABILITY_NAMES,
            contexts,
            member=member,
            period_end=period_end,
            instant=True,
        )
        equity = _pick_fact(
            facts,
            _EQUITY_NAMES,
            contexts,
            member=member,
            period_end=period_end,
            instant=True,
        )
        if operating_income is None and liabilities is None and equity is None:
            continue
        debt_ratio: float | None = None
        if equity is not None and equity <= 0.0:
            debt_ratio = CAPITAL_IMPAIRED_DEBT_RATIO
        elif liabilities is not None and equity:
            debt_ratio = liabilities / equity * 100.0
        metrics.append(
            AsFiledMetricInput(
                rcept_no="",
                fs_div=fs_div,
                operating_income=(
                    None if operating_income is None else round(operating_income)
                ),
                liabilities=None if liabilities is None else round(liabilities),
                equity=None if equity is None else round(equity),
                debt_ratio=debt_ratio,
                parse_method="xbrl",
            )
        )
    if not metrics:
        raise ValueError("xbrl has no CFS/OFS facts")
    return metrics
