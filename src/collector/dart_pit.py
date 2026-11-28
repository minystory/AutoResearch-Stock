"""OpenDART PIT 재무 수집기 (pykrx 비의존).

공시 접수일(`rcept_dt`)을 `available_date`로 사용해 룩어헤드를 막는다.
네트워크 호출은 주입식 콜백으로 분리해 테스트가 100% 오프라인으로
동작한다. API 키는 환경변수에서만 읽고 절대 출력하지 않는다.
"""
from __future__ import annotations

import io
import json
import os
import zipfile
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from src.collector.investor_flow import PitFundamentalRecord

DART_API_KEY_ENV = "DART_API_KEY"
DART_DATE_LENGTH = 8
OPERATING_INCOME_NAMES = ("영업이익", "영업이익(손실)")
OPERATING_INCOME_IDS = (
    "ifrs-full_ProfitLossFromOperatingActivities",
    "dart_OperatingIncomeLoss",
)
LIABILITY_NAMES = ("부채총계",)
LIABILITY_IDS = ("ifrs-full_Liabilities", "dart_TotalLiabilities")
EQUITY_NAMES = ("자본총계",)
EQUITY_IDS = ("ifrs-full_Equity", "dart_TotalStockholdersEquity")


def require_dart_api_key() -> str:
    """환경변수에서 DART API 키를 읽고, 없으면 loud 실패한다."""
    value = os.environ.get(DART_API_KEY_ENV, "").strip()
    if not value:
        raise RuntimeError(
            f"{DART_API_KEY_ENV} is required for OpenDART collection"
        )
    return value


def _xml_bytes(payload: bytes) -> bytes:
    """원시 XML 또는 CORPCODE.xml을 담은 zip 바이트에서 XML을 꺼낸다."""
    if not zipfile.is_zipfile(io.BytesIO(payload)):
        return payload
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        for name in archive.namelist():
            if Path(name).name.upper() == "CORPCODE.XML":
                return archive.read(name)
    raise ValueError("zip does not contain CORPCODE.xml")


def parse_corp_code_xml(xml_bytes_or_zip: bytes) -> dict[str, str]:
    """OpenDART CORPCODE.xml을 ``stock_code -> corp_code``로 파싱한다."""
    root = ElementTree.fromstring(_xml_bytes(xml_bytes_or_zip))
    mapping: dict[str, str] = {}
    for item in root.iter("list"):
        stock_code = (item.findtext("stock_code") or "").strip()
        corp_code = (item.findtext("corp_code") or "").strip()
        if not stock_code or not corp_code:
            continue
        mapping[stock_code] = corp_code
    if not mapping:
        raise ValueError("CORPCODE.xml contains no listed stock codes")
    return mapping


def _parse_amount(value: object) -> float | None:
    """DART 금액 문자열을 float로 변환한다(콤마·괄호·공백 허용)."""
    if value is None:
        return None
    text = str(value).strip().replace(",", "").replace(" ", "")
    if not text or text in {"-", "N/A"}:
        return None
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1]
    if text.startswith("△"):
        negative = True
        text = text[1:]
    text = text.rstrip("%")
    try:
        number = float(text)
    except ValueError:
        return None
    return -number if negative else number


def _row_matches(
    row: Mapping[str, Any],
    *,
    names: Sequence[str],
    account_ids: Sequence[str],
) -> bool:
    """계정명 또는 account_id가 후보와 일치하는지 판정한다."""
    name = str(row.get("account_nm", "")).strip()
    account_id = str(row.get("account_id", "")).strip()
    return name in names or account_id in account_ids


def _find_amount(
    rows: Sequence[Mapping[str, Any]],
    *,
    names: Sequence[str],
    account_ids: Sequence[str],
) -> float | None:
    """후보 계정의 첫 유효 금액을 찾는다."""
    for row in rows:
        if not _row_matches(row, names=names, account_ids=account_ids):
            continue
        amount = _parse_amount(row.get("thstrm_amount"))
        if amount is not None:
            return amount
    return None


def parse_fnltt_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    code: str,
    rcept_dt: str,
) -> PitFundamentalRecord | None:
    """DART 재무제표 행을 PIT 레코드로 변환한다.

    영업이익과 부채비율(부채총계/자본총계 x 100 또는 명시 부채비율)을
    파싱한다. 둘 다 없으면 None을 돌려준다.
    """
    if not rows:
        return None
    try:
        if len(rcept_dt) != DART_DATE_LENGTH:
            raise ValueError
        available_date = date(
            int(rcept_dt[0:4]), int(rcept_dt[4:6]), int(rcept_dt[6:8])
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid rcept_dt: {rcept_dt!r}") from exc

    operating_income = _find_amount(
        rows,
        names=OPERATING_INCOME_NAMES,
        account_ids=OPERATING_INCOME_IDS,
    )
    debt_ratio = _find_amount(rows, names=("부채비율",), account_ids=())
    if debt_ratio is None:
        liabilities = _find_amount(
            rows, names=LIABILITY_NAMES, account_ids=LIABILITY_IDS
        )
        equity = _find_amount(rows, names=EQUITY_NAMES, account_ids=EQUITY_IDS)
        if liabilities is not None and equity is not None and equity != 0.0:
            debt_ratio = liabilities / equity * 100.0
    if operating_income is None and debt_ratio is None:
        return None
    return PitFundamentalRecord(
        code=code,
        available_date=available_date,
        operating_income=operating_income,
        debt_ratio=debt_ratio,
    )


def export_pit_records_json(
    records: Sequence[PitFundamentalRecord], out_path: Path
) -> Path:
    """`run_edge_discovery.py::load_pit_records` 호환 JSON을 쓴다."""
    payload = [
        {
            "code": record.code,
            "available_date": record.available_date.isoformat(),
            "operating_income": record.operating_income,
            "debt_ratio": record.debt_ratio,
        }
        for record in records
    ]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(payload, indent=1, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return out_path


def collect_dart_pit_for_codes(  # noqa: PLR0913 — 주입식 콜백 계약
    codes: Sequence[str],
    *,
    fetch_corp_map: Callable[[], bytes | Mapping[str, str]],
    fetch_accounts: Callable[[str, str], Sequence[Mapping[str, Any]]],
    rcept_dt: str | Mapping[str, str],
    year: int | str = "",
    api_key: str | None = None,
) -> list[PitFundamentalRecord]:
    """주입식 콜백으로 종목별 PIT 레코드를 수집한다(오프라인 테스트 가능)."""
    del api_key  # 실제 호출 콜백이 키를 소유한다. 여기서는 값은 사용하지 않는다.
    raw_map = fetch_corp_map()
    corp_map = raw_map if isinstance(raw_map, Mapping) else parse_corp_code_xml(raw_map)
    records: list[PitFundamentalRecord] = []
    for code in codes:
        corp_code = corp_map.get(code)
        if not corp_code:
            continue
        receipt = rcept_dt.get(code) if isinstance(rcept_dt, Mapping) else rcept_dt
        if not receipt:
            continue
        rows = fetch_accounts(corp_code, str(year))
        record = parse_fnltt_rows(rows, code=code, rcept_dt=receipt)
        if record is not None:
            records.append(record)
    return records
