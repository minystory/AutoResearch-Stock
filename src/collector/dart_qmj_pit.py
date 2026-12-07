"""OpenDART QMJ 확장 재무 · 보통주 주식총수 PIT 파서 · 무수정 원주가 시가총액 · H-005 패널 빌더."""

from __future__ import annotations

import json
import math
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from statistics import NormalDist
from typing import Any, Literal

import numpy as np
import pandas as pd

from src.collector.dart_pit import (
    CAPITAL_IMPAIRED_DEBT_RATIO,
    EQUITY_IDS,
    EQUITY_NAMES,
    LIABILITY_IDS,
    LIABILITY_NAMES,
    OPERATING_INCOME_IDS,
    OPERATING_INCOME_NAMES,
    _parse_amount,
)
from src.collector.dart_quarterly_pit import (
    PERIOD_ORDER,
    _build_stock_cache_map,
    _diff_pairs,
    _has_contiguous_market_bars,
    _is_filing_fresh,
    _opt_float,
    _parse_rcept_date,
    _pick_metric_row,
    _PreparedStockCache,
    resolve_quarterly_rebalance_dates,
)
from src.collector.investor_flow import normalize_datetime_frame_index

DEFAULT_REBALANCE_MONTH_DAYS: tuple[str, ...] = ("04-01", "05-16", "08-16", "11-16")
DEFAULT_PIT_MCAP_TOP_N = 150
DEFAULT_MIN_ADTV20 = 2_000_000_000.0
DEFAULT_MAX_DEBT_RATIO = 250.0
DEFAULT_FRESHNESS_TRADING_DAYS = 65
DEFAULT_FLOW_WINDOW = 60
DEFAULT_FLOW_EXCLUDE_QUANTILE = 0.25
DEFAULT_FLOW_UNIT_SCALE = 1_000_000.0
DEFAULT_QMJ_WINSOR_LIMITS: tuple[float, float] = (0.01, 0.99)
MIN_EARN_VOL_QUARTERS = 4
MAX_EARN_VOL_QUARTERS = 8

ASSETS_NAMES: tuple[str, ...] = ("자산총계",)
ASSETS_IDS: tuple[str, ...] = ("ifrs-full_Assets", "dart_TotalAssets")
REVENUE_NAMES: tuple[str, ...] = ("매출액", "수익(매출액)", "영업수익")
REVENUE_IDS: tuple[str, ...] = ("ifrs-full_Revenue", "dart_Revenue")
NET_INCOME_NAMES: tuple[str, ...] = (
    "당기순이익",
    "당기순이익(손실)",
    "연결당기순이익",
    "분기순이익",
    "반기순이익",
    "분기순이익(손실)",
    "반기순이익(손실)",
)
NET_INCOME_IDS: tuple[str, ...] = (
    "ifrs-full_ProfitLoss",
    "ifrs-full_ProfitLossAttributableToOwnersOfParent",
)

_STOCK_CODE_LEN = 6
_PCT_SCALE = 100.0
_ADTV20_WINDOW = 20
_MIN_VOL_RETURNS = 2
_MIN_CROSS_SECTION_SIZE = 2
_PILLAR_COUNT = 3.0
_HALF_WEIGHT = 0.5
_INCOME_STATEMENT_DIVS: frozenset[str] = frozenset({"IS", "CIS"})
_QUARTERLY_REPRT_CODES: frozenset[str] = frozenset({"11013", "11012", "11014"})
_REQUIRED_QMJ_METRICS: tuple[str, ...] = (
    "roe",
    "roa_op",
    "neg_lev",
    "neg_vol60",
    "d_roa_op",
)
_ALL_QMJ_METRICS: tuple[str, ...] = (*_REQUIRED_QMJ_METRICS, "neg_earn_vol")

__all__ = [
    "ASSETS_IDS",
    "ASSETS_NAMES",
    "CAPITAL_IMPAIRED_DEBT_RATIO",
    "DEFAULT_FLOW_EXCLUDE_QUANTILE",
    "DEFAULT_FLOW_UNIT_SCALE",
    "DEFAULT_FLOW_WINDOW",
    "DEFAULT_FRESHNESS_TRADING_DAYS",
    "DEFAULT_MAX_DEBT_RATIO",
    "DEFAULT_MIN_ADTV20",
    "DEFAULT_PIT_MCAP_TOP_N",
    "DEFAULT_QMJ_WINSOR_LIMITS",
    "DEFAULT_REBALANCE_MONTH_DAYS",
    "MAX_EARN_VOL_QUARTERS",
    "MIN_EARN_VOL_QUARTERS",
    "NET_INCOME_IDS",
    "NET_INCOME_NAMES",
    "PERIOD_ORDER",
    "REVENUE_IDS",
    "REVENUE_NAMES",
    "H005PreparedPanels",
    "PitMcapSnapshot",
    "QmjPitRecord",
    "ShareCountPitRecord",
    "build_h005_panels",
    "compute_cross_sectional_qmj_scores",
    "compute_pit_mcap_universe",
    "compute_ttm_metrics",
    "load_qmj_pit_records",
    "load_share_count_records",
    "parse_qmj_multi_acnt_rows",
    "parse_stock_totqy_rows",
    "resolve_quarterly_rebalance_dates",
]


@dataclass(frozen=True, slots=True)
class QmjPitRecord:
    """OpenDART 분기·연간 공시 시점(``available_date``) QMJ 확장 재무 PIT 레코드."""

    code: str
    bsns_year: int
    reprt_code: str
    fs_div: str
    rcept_no: str
    available_date: date
    assets: float | None
    liabilities: float | None
    equity: float | None
    debt_ratio: float | None
    revenue: float | None
    revenue_prev: float | None
    revenue_add: float | None
    revenue_prev_add: float | None
    operating_income: float | None
    operating_income_prev: float | None
    operating_income_add: float | None
    operating_income_prev_add: float | None
    net_income: float | None
    net_income_prev: float | None
    net_income_add: float | None
    net_income_prev_add: float | None
    currency: str = "KRW"

    def to_dict(self) -> dict[str, object]:
        """JSON 직렬화 가능한 딕셔너리로 변환한다."""
        return {
            "code": self.code,
            "bsns_year": self.bsns_year,
            "reprt_code": self.reprt_code,
            "fs_div": self.fs_div,
            "rcept_no": self.rcept_no,
            "available_date": self.available_date.isoformat(),
            "assets": self.assets,
            "liabilities": self.liabilities,
            "equity": self.equity,
            "debt_ratio": self.debt_ratio,
            "revenue": self.revenue,
            "revenue_prev": self.revenue_prev,
            "revenue_add": self.revenue_add,
            "revenue_prev_add": self.revenue_prev_add,
            "operating_income": self.operating_income,
            "operating_income_prev": self.operating_income_prev,
            "operating_income_add": self.operating_income_add,
            "operating_income_prev_add": self.operating_income_prev_add,
            "net_income": self.net_income,
            "net_income_prev": self.net_income_prev,
            "net_income_add": self.net_income_add,
            "net_income_prev_add": self.net_income_prev_add,
            "currency": self.currency,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> QmjPitRecord:
        """딕셔너리에서 ``QmjPitRecord``를 복원한다."""
        return cls(
            code=str(payload["code"]).strip(),
            bsns_year=int(payload["bsns_year"]),
            reprt_code=str(payload["reprt_code"]).strip(),
            fs_div=str(payload["fs_div"]).strip(),
            rcept_no=str(payload["rcept_no"]).strip(),
            available_date=date.fromisoformat(str(payload["available_date"])),
            assets=_opt_float(payload.get("assets")),
            liabilities=_opt_float(payload.get("liabilities")),
            equity=_opt_float(payload.get("equity")),
            debt_ratio=_opt_float(payload.get("debt_ratio")),
            revenue=_opt_float(payload.get("revenue")),
            revenue_prev=_opt_float(payload.get("revenue_prev")),
            revenue_add=_opt_float(payload.get("revenue_add")),
            revenue_prev_add=_opt_float(payload.get("revenue_prev_add")),
            operating_income=_opt_float(payload.get("operating_income")),
            operating_income_prev=_opt_float(payload.get("operating_income_prev")),
            operating_income_add=_opt_float(payload.get("operating_income_add")),
            operating_income_prev_add=_opt_float(payload.get("operating_income_prev_add")),
            net_income=_opt_float(payload.get("net_income")),
            net_income_prev=_opt_float(payload.get("net_income_prev")),
            net_income_add=_opt_float(payload.get("net_income_add")),
            net_income_prev_add=_opt_float(payload.get("net_income_prev_add")),
            currency=str(payload.get("currency") or "KRW").strip(),
        )


@dataclass(frozen=True, slots=True)
class ShareCountPitRecord:
    """OpenDART ``stockTotqySttus`` 보통주 발행주식총수 PIT 레코드."""

    code: str
    bsns_year: int
    reprt_code: str
    rcept_no: str
    available_date: date
    common_shares: float
    distb_shares: float | None = None
    treasury_shares: float | None = None

    def to_dict(self) -> dict[str, object]:
        """JSON 직렬화 가능한 딕셔너리로 변환한다."""
        return {
            "code": self.code,
            "bsns_year": self.bsns_year,
            "reprt_code": self.reprt_code,
            "rcept_no": self.rcept_no,
            "available_date": self.available_date.isoformat(),
            "common_shares": self.common_shares,
            "distb_shares": self.distb_shares,
            "treasury_shares": self.treasury_shares,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ShareCountPitRecord:
        """딕셔너리에서 ``ShareCountPitRecord``를 복원한다."""
        common_shares = _opt_float(payload.get("common_shares"))
        if common_shares is None or common_shares <= 0.0:
            raise ValueError(f"invalid common_shares in payload: {payload.get('common_shares')!r}")
        return cls(
            code=str(payload["code"]).strip(),
            bsns_year=int(payload["bsns_year"]),
            reprt_code=str(payload["reprt_code"]).strip(),
            rcept_no=str(payload["rcept_no"]).strip(),
            available_date=date.fromisoformat(str(payload["available_date"])),
            common_shares=common_shares,
            distb_shares=_opt_float(payload.get("distb_shares")),
            treasury_shares=_opt_float(payload.get("treasury_shares")),
        )


@dataclass(frozen=True, slots=True)
class PitMcapSnapshot:
    """일자별 PIT 시가총액 매핑, 상위 N 유니버스 및 커버리지 요약."""

    mcap_by_day: dict[date, dict[str, float]]
    top_n_universe: dict[date, list[str]]
    coverage: float


@dataclass(frozen=True, slots=True)
class H005PreparedPanels:
    """H-005 검증·백테스트에 전달할 PIT 시가총액·QMJ 스코어 패널 묶음."""

    pit_mcap_universe: dict[date, list[str]]
    eligible_universe: dict[date, list[str]]
    pure_qmj_universe: dict[date, list[str]]
    qmj_panel: pd.DataFrame
    pure_qmj_panel: pd.DataFrame
    mcap_coverage: float
    flow_coverage: float


def _parse_finite_amount(value: object) -> float | None:
    """DART 금액 문자열을 유한 실수로 변환하며 비정상 값은 None을 반환한다."""
    parsed = _parse_amount(value)
    if parsed is None or not math.isfinite(parsed):
        return None
    return parsed


def _extract_thstrm(row: Mapping[str, Any] | None) -> float | None:
    """단일 행에서 ``thstrm_amount``를 유한 실수로 꺼낸다."""
    return _parse_finite_amount(row.get("thstrm_amount")) if row is not None else None


def _extract_flow_amounts(
    row: Mapping[str, Any] | None,
) -> tuple[float | None, float | None, float | None, float | None]:
    """손익 행에서 (당기, 전기, 당기누적, 전기누적) 금액을 추출한다."""
    if row is None:
        return (None, None, None, None)
    return (
        _parse_finite_amount(row.get("thstrm_amount")),
        _parse_finite_amount(row.get("frmtrm_amount")),
        _parse_finite_amount(row.get("thstrm_add_amount")),
        _parse_finite_amount(row.get("frmtrm_add_amount")),
    )


def _extract_qmj_group_record(
    key: tuple[str, int, str, str],
    rows: Sequence[Mapping[str, Any]],
) -> QmjPitRecord | None:
    """단일 `(code, bsns_year, reprt_code, fs_div)` 그룹 행을 ``QmjPitRecord``로 변환한다."""
    code, bsns_year, reprt_code, fs_div = key
    dated_rows: list[tuple[date, str, Mapping[str, Any]]] = []
    for row in rows:
        token = str(row.get("rcept_no", "")).strip()
        parsed_day = _parse_rcept_date(token)
        if parsed_day is not None:
            dated_rows.append((parsed_day, token, row))
    if not dated_rows:
        return None

    avail, rcept_no, _ = max(dated_rows, key=lambda item: (item[0], item[1]))
    latest_rows = [row for _, token, row in dated_rows if token == rcept_no]

    currencies = {
        str(row.get("currency", "KRW") or "KRW").strip()
        for row in latest_rows
        if row.get("currency")
    }
    if currencies and "KRW" not in currencies:
        return None

    assets_row = _pick_metric_row(latest_rows, ASSETS_NAMES, ASSETS_IDS, {"BS"})
    eq_row = _pick_metric_row(latest_rows, EQUITY_NAMES, EQUITY_IDS, {"BS"})
    liab_row = _pick_metric_row(latest_rows, LIABILITY_NAMES, LIABILITY_IDS, {"BS"})

    rev_row = _pick_metric_row(latest_rows, REVENUE_NAMES, REVENUE_IDS, _INCOME_STATEMENT_DIVS)
    oi_row = _pick_metric_row(
        latest_rows, OPERATING_INCOME_NAMES, OPERATING_INCOME_IDS, _INCOME_STATEMENT_DIVS
    )
    ni_row = _pick_metric_row(latest_rows, NET_INCOME_NAMES, NET_INCOME_IDS, _INCOME_STATEMENT_DIVS)

    assets = _extract_thstrm(assets_row)
    equity = _extract_thstrm(eq_row)
    liabilities = _extract_thstrm(liab_row)

    rev, rev_prev, rev_add, rev_prev_add = _extract_flow_amounts(rev_row)
    oi, oi_prev, oi_add, oi_prev_add = _extract_flow_amounts(oi_row)
    ni, ni_prev, ni_add, ni_prev_add = _extract_flow_amounts(ni_row)

    debt_ratio: float | None = None
    if equity is not None and equity <= 0.0:
        debt_ratio = CAPITAL_IMPAIRED_DEBT_RATIO
    elif liabilities is not None and equity is not None and equity > 0.0:
        debt_ratio = (liabilities / equity) * _PCT_SCALE

    if assets is None and equity is None and oi is None and ni is None:
        return None

    return QmjPitRecord(
        code=code,
        bsns_year=bsns_year,
        reprt_code=reprt_code,
        fs_div=fs_div,
        rcept_no=rcept_no,
        available_date=avail,
        assets=assets,
        liabilities=liabilities,
        equity=equity,
        debt_ratio=debt_ratio,
        revenue=rev,
        revenue_prev=rev_prev,
        revenue_add=rev_add,
        revenue_prev_add=rev_prev_add,
        operating_income=oi,
        operating_income_prev=oi_prev,
        operating_income_add=oi_add,
        operating_income_prev_add=oi_prev_add,
        net_income=ni,
        net_income_prev=ni_prev,
        net_income_add=ni_add,
        net_income_prev_add=ni_prev_add,
        currency="KRW",
    )


def parse_qmj_multi_acnt_rows(rows: Sequence[Mapping[str, Any]]) -> list[QmjPitRecord]:
    """OpenDART ``fnlttMultiAcnt`` / 단일계정 행 목록을 QMJ 확장 PIT 레코드로 변환한다."""
    grouped: dict[tuple[str, int, str, str], list[Mapping[str, Any]]] = {}
    for row in rows:
        code = str(row.get("stock_code", "")).strip()
        reprt_code = str(row.get("reprt_code", "")).strip()
        fs_div = str(row.get("fs_div", "")).strip()
        if (
            len(code) != _STOCK_CODE_LEN
            or not (code.isascii() and code.isdigit())
            or reprt_code not in PERIOD_ORDER
            or fs_div not in {"CFS", "OFS"}
        ):
            continue
        try:
            bsns_year = int(str(row.get("bsns_year", "")).strip())
        except ValueError:
            continue
        grouped.setdefault((code, bsns_year, reprt_code, fs_div), []).append(row)

    results: list[QmjPitRecord] = []
    for key in sorted(grouped):
        rec = _extract_qmj_group_record(key, grouped[key])
        if rec is not None:
            results.append(rec)
    return results


def _is_common_stock_se(raw_se: object) -> bool:
    """OpenDART ``stockTotqySttus``의 ``se`` 라벨이 보통주(의결권 있는 주식)인지 판별한다."""
    normalized = "".join(str(raw_se or "").split())
    if not normalized or normalized == "계":
        return False
    excluded = (
        "우선주",
        "우선",
        "종류주",
        "전환주",
        "상환주",
        "기타주",
        "없는",
        "없음",
        "무의결권",
        "제한",
        "배제",
        "합계",
        "소계",
        "총계",
        "비고",
    )
    if any(token in normalized for token in excluded):
        return False
    return "보통주" in normalized or ("의결권" in normalized and "있는" in normalized)


def parse_stock_totqy_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    stock_code: str,
    bsns_year: int,
    reprt_code: str,
) -> list[ShareCountPitRecord]:
    """OpenDART ``stockTotqySttus.json`` 응답 행에서 보통주 발행주식총수 레코드를 추출한다."""
    code = stock_code.strip()
    if (
        len(code) != _STOCK_CODE_LEN
        or not (code.isascii() and code.isdigit())
        or reprt_code not in PERIOD_ORDER
    ):
        return []

    candidates: list[tuple[date, str, ShareCountPitRecord]] = []
    for row in rows:
        if not _is_common_stock_se(row.get("se")):
            continue
        token = str(row.get("rcept_no", "")).strip()
        avail = _parse_rcept_date(token)
        if avail is None:
            continue
        common_shares = _parse_finite_amount(row.get("istc_totqy"))
        if common_shares is None or common_shares <= 0.0:
            continue
        distb_shares = _parse_finite_amount(row.get("distb_stock_co"))
        treasury_shares = _parse_finite_amount(row.get("tesstk_co"))
        candidates.append(
            (
                avail,
                token,
                ShareCountPitRecord(
                    code=code,
                    bsns_year=bsns_year,
                    reprt_code=reprt_code,
                    rcept_no=token,
                    available_date=avail,
                    common_shares=common_shares,
                    distb_shares=distb_shares,
                    treasury_shares=treasury_shares,
                ),
            )
        )

    if not candidates:
        return []
    _, _, latest_rec = max(candidates, key=lambda item: (item[0], item[1]))
    return [latest_rec]


def load_qmj_pit_records(path: Path, *, end: date | None = None) -> list[QmjPitRecord]:
    """JSON 파일에서 QMJ PIT 레코드를 적재하며 ``end`` 지정 시 인과 절단한다."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    raw_items: object = payload.get("records", []) if isinstance(payload, dict) else payload
    if not isinstance(raw_items, list):
        return []
    records: list[QmjPitRecord] = []
    for item in raw_items:
        rec = QmjPitRecord.from_dict(item)
        if end is None or rec.available_date <= end:
            records.append(rec)
    return records


def load_share_count_records(path: Path, *, end: date | None = None) -> list[ShareCountPitRecord]:
    """JSON 파일에서 보통주 주식총수 PIT 레코드를 적재하며 ``end`` 지정 시 인과 절단한다."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    raw_items: object
    if isinstance(payload, dict):
        raw_items = (
            payload["share_records"] if "share_records" in payload else payload.get("records", [])
        )
    else:
        raw_items = payload
    if not isinstance(raw_items, list):
        return []
    records: list[ShareCountPitRecord] = []
    for item in raw_items:
        rec = ShareCountPitRecord.from_dict(item)
        if end is None or rec.available_date <= end:
            records.append(rec)
    return records


def _share_sort_key(rec: ShareCountPitRecord) -> tuple[int, int, date, str]:
    """주식총수 레코드 우선순위 정렬 키를 반환한다."""
    return (
        rec.bsns_year,
        PERIOD_ORDER.get(rec.reprt_code, 0),
        rec.available_date,
        rec.rcept_no,
    )


def _latest_share_as_of(
    code_shares: Sequence[ShareCountPitRecord],
    signal_day: date,
) -> ShareCountPitRecord | None:
    """기준일 이하 가장 최신 보통주 주식총수 레코드를 선택한다."""
    for rec in reversed(code_shares):
        if rec.available_date <= signal_day:
            return rec
    return None


def compute_pit_mcap_universe(  # noqa: PLR0913 — H-005 PIT 시총 산출 계약
    share_records: Sequence[ShareCountPitRecord],
    unadjusted_prices: Mapping[str, Mapping[date, float]],
    rebalance_days: Sequence[date],
    *,
    top_n: int = DEFAULT_PIT_MCAP_TOP_N,
    valid_codes: AbstractSet[str] | None = None,
    active_codes_by_day: Mapping[date, AbstractSet[str]] | None = None,
) -> PitMcapSnapshot:
    """무수정 원주가와 PIT 보통주 총수를 결합해 일자별 PIT 시가총액 상위 N을 산출한다."""
    shares_by_code: dict[str, list[ShareCountPitRecord]] = {}
    for rec in share_records:
        shares_by_code.setdefault(rec.code, []).append(rec)
    for rec_list in shares_by_code.values():
        rec_list.sort(key=_share_sort_key)

    sorted_days = sorted(set(rebalance_days))
    mcap_by_day: dict[date, dict[str, float]] = {}
    top_n_universe: dict[date, list[str]] = {}
    daily_coverages: list[float] = []
    limit = max(top_n, 0)

    for day in sorted_days:
        if active_codes_by_day is not None:
            day_active = active_codes_by_day.get(day, set())
            candidate_codes = sorted(
                code for code in day_active if valid_codes is None or code in valid_codes
            )
        else:
            candidate_codes = sorted(
                code
                for code, px_map in unadjusted_prices.items()
                if (valid_codes is None or code in valid_codes)
                and (px := px_map.get(day)) is not None
                and math.isfinite(px)
                and px > 0.0
            )

        mcap_map: dict[str, float] = {}
        for code in candidate_codes:
            share_rec = _latest_share_as_of(shares_by_code.get(code, ()), day)
            unadj_px = unadjusted_prices.get(code, {}).get(day)
            if (
                share_rec is not None
                and unadj_px is not None
                and math.isfinite(unadj_px)
                and unadj_px > 0.0
                and math.isfinite(share_rec.common_shares)
                and share_rec.common_shares > 0.0
            ):
                mcap_map[code] = float(unadj_px) * float(share_rec.common_shares)

        daily_cov = len(mcap_map) / len(candidate_codes) if candidate_codes else 0.0
        daily_coverages.append(daily_cov)
        ranked = sorted(mcap_map.items(), key=lambda item: (-item[1], item[0]))[:limit]
        mcap_by_day[day] = mcap_map
        top_n_universe[day] = [code for code, _ in ranked]

    overall_coverage = sum(daily_coverages) / len(daily_coverages) if daily_coverages else 0.0
    return PitMcapSnapshot(
        mcap_by_day=mcap_by_day,
        top_n_universe=top_n_universe,
        coverage=overall_coverage,
    )


def _qmj_sort_key(rec: QmjPitRecord) -> tuple[int, int, date, int, str]:
    """QMJ 재무 레코드의 최신 기간·공시일·CFS 우선·접수번호 정렬 키를 반환한다."""
    return (
        rec.bsns_year,
        PERIOD_ORDER.get(rec.reprt_code, 0),
        rec.available_date,
        1 if rec.fs_div == "CFS" else 0,
        rec.rcept_no,
    )


def _index_qmj_records_by_code(records: Sequence[QmjPitRecord]) -> dict[str, list[QmjPitRecord]]:
    """종목별 QMJ PIT 레코드를 우선순위 오름차순으로 정렬해 인덱싱한다."""
    grouped: dict[str, list[QmjPitRecord]] = {}
    for rec in records:
        grouped.setdefault(rec.code, []).append(rec)
    for rec_list in grouped.values():
        rec_list.sort(key=_qmj_sort_key)
    return grouped


def _lookup_qmj_period(
    code_records: Sequence[QmjPitRecord],
    bsns_year: int,
    reprt_code: str,
    fs_div: str,
    signal_day: date,
) -> QmjPitRecord | None:
    """동일 회계연도·분기·연결구분(``fs_div``) 중 기준일 이하 최신 공시를 찾는다."""
    for rec in reversed(code_records):
        if rec.available_date > signal_day:
            continue
        if rec.bsns_year == bsns_year and rec.reprt_code == reprt_code and rec.fs_div == fs_div:
            return rec
    return None


def _metric_quad(
    rec: QmjPitRecord,
    field: Literal["operating_income", "net_income"],
) -> tuple[float | None, float | None, float | None, float | None]:
    """지정 손익 항목의 `(당기, 전기, 당기누적, 전기누적)` 4튜플을 반환한다."""
    if field == "operating_income":
        return (
            rec.operating_income,
            rec.operating_income_prev,
            rec.operating_income_add,
            rec.operating_income_prev_add,
        )
    return (
        rec.net_income,
        rec.net_income_prev,
        rec.net_income_add,
        rec.net_income_prev_add,
    )


def _resolve_ttm_value(
    rec: QmjPitRecord,
    field: Literal["operating_income", "net_income"],
    same_fs_records: Sequence[QmjPitRecord],
    signal_day: date,
) -> float | None:
    """동일 ``fs_div`` 회계 항등식으로 12개월 TTM 손익을 산출한다."""
    cur, prev, cur_add, prev_add = _metric_quad(rec, field)
    result: float | None = None
    if rec.reprt_code == "11011":
        if cur is not None and math.isfinite(cur):
            result = float(cur)
        return result

    if rec.reprt_code in _QUARTERLY_REPRT_CODES:
        fy_prev = _lookup_qmj_period(
            same_fs_records, rec.bsns_year - 1, "11011", rec.fs_div, signal_day
        )
        fy_val = _metric_quad(fy_prev, field)[0] if fy_prev is not None else None
        ytd_cur = (
            (cur_add if cur_add is not None else cur) if rec.reprt_code == "11013" else cur_add
        )
        ytd_prev = (
            (prev_add if prev_add is not None else prev) if rec.reprt_code == "11013" else prev_add
        )
        if (
            fy_val is not None
            and ytd_cur is not None
            and ytd_prev is not None
            and math.isfinite(fy_val)
            and math.isfinite(ytd_cur)
            and math.isfinite(ytd_prev)
        ):
            ttm = fy_val + ytd_cur - ytd_prev
            if math.isfinite(ttm):
                result = float(ttm)
    return result


def _q1_cur_or_add(rec: QmjPitRecord) -> float | None:
    """1분기 레코드에서 당기 단독(또는 누적) 영업이익을 반환한다."""
    return rec.operating_income if rec.operating_income is not None else rec.operating_income_add


def _q1_prev_or_add(rec: QmjPitRecord) -> float | None:
    """1분기 레코드에서 전기 단독(또는 누적) 영업이익을 반환한다."""
    return (
        rec.operating_income_prev
        if rec.operating_income_prev is not None
        else rec.operating_income_prev_add
    )


def _resolve_standalone_oi_pair(
    latest: QmjPitRecord,
    same_fs_records: Sequence[QmjPitRecord],
    signal_day: date,
) -> tuple[float, float] | None:
    """초반 분기 폴백용 당분기·전년동기 단독 영업이익 쌍을 산출한다."""
    result: tuple[float, float] | None = None
    if latest.reprt_code == "11013":
        cur = _q1_cur_or_add(latest)
        prev = _q1_prev_or_add(latest)
        if cur is not None and prev is not None:
            result = (cur, prev)
    elif latest.reprt_code in {"11012", "11014"}:
        if latest.operating_income is not None and latest.operating_income_prev is not None:
            result = (latest.operating_income, latest.operating_income_prev)
        else:
            prior_code = "11013" if latest.reprt_code == "11012" else "11012"
            prior = _lookup_qmj_period(
                same_fs_records, latest.bsns_year, prior_code, latest.fs_div, signal_day
            )
            if prior is not None:
                prior_cur = (
                    _q1_cur_or_add(prior) if prior_code == "11013" else prior.operating_income_add
                )
                prior_prev = (
                    _q1_prev_or_add(prior)
                    if prior_code == "11013"
                    else prior.operating_income_prev_add
                )
                result = _diff_pairs(
                    latest.operating_income_add,
                    latest.operating_income_prev_add,
                    prior_cur,
                    prior_prev,
                )
    elif latest.operating_income is not None and latest.operating_income_prev is not None:
        q3 = _lookup_qmj_period(
            same_fs_records, latest.bsns_year, "11014", latest.fs_div, signal_day
        )
        if q3 is not None:
            result = _diff_pairs(
                latest.operating_income,
                latest.operating_income_prev,
                q3.operating_income_add,
                q3.operating_income_prev_add,
            )
    return result


def _resolve_standalone_single_oi(
    rec: QmjPitRecord,
    same_fs_records: Sequence[QmjPitRecord],
    signal_day: date,
) -> float | None:
    """이익변동성 산출용 단일 분기 단독 영업이익을 계산한다."""
    result: float | None = None
    if rec.reprt_code == "11013":
        val = _q1_cur_or_add(rec)
        if val is not None and math.isfinite(val):
            result = float(val)
    elif rec.reprt_code in {"11012", "11014"}:
        if rec.operating_income is not None and math.isfinite(rec.operating_income):
            result = float(rec.operating_income)
        elif rec.operating_income_add is not None and math.isfinite(rec.operating_income_add):
            prior_code = "11013" if rec.reprt_code == "11012" else "11012"
            prior = _lookup_qmj_period(
                same_fs_records, rec.bsns_year, prior_code, rec.fs_div, signal_day
            )
            prior_add = (
                (_q1_cur_or_add(prior) if prior_code == "11013" else prior.operating_income_add)
                if prior is not None
                else None
            )
            if prior_add is not None and math.isfinite(prior_add):
                result = float(rec.operating_income_add - prior_add)
    elif rec.operating_income is not None and math.isfinite(rec.operating_income):
        q3 = _lookup_qmj_period(same_fs_records, rec.bsns_year, "11014", rec.fs_div, signal_day)
        if (
            q3 is not None
            and q3.operating_income_add is not None
            and math.isfinite(q3.operating_income_add)
        ):
            result = float(rec.operating_income - q3.operating_income_add)
    return result


def _resolve_d_roa_op(
    latest: QmjPitRecord,
    oi_ttm: float,
    same_fs_records: Sequence[QmjPitRecord],
    signal_day: date,
) -> float | None:
    """1년 전 TTM 기반 ``d_roa_op``를 우선 계산하고 초반 분기에는 단독 YoY 폴백을 적용한다."""
    assert latest.assets is not None and latest.assets > 0.0
    oi_ttm_prev: float | None = None
    if latest.reprt_code == "11011":
        if latest.operating_income_prev is not None and math.isfinite(latest.operating_income_prev):
            oi_ttm_prev = float(latest.operating_income_prev)
        else:
            fy_prev = _lookup_qmj_period(
                same_fs_records, latest.bsns_year - 1, "11011", latest.fs_div, signal_day
            )
            if (
                fy_prev is not None
                and fy_prev.operating_income is not None
                and math.isfinite(fy_prev.operating_income)
            ):
                oi_ttm_prev = float(fy_prev.operating_income)
    else:
        prev_year_rec = _lookup_qmj_period(
            same_fs_records, latest.bsns_year - 1, latest.reprt_code, latest.fs_div, signal_day
        )
        if prev_year_rec is not None:
            oi_ttm_prev = _resolve_ttm_value(
                prev_year_rec, "operating_income", same_fs_records, signal_day
            )

    if oi_ttm_prev is not None and math.isfinite(oi_ttm_prev):
        val = (oi_ttm - oi_ttm_prev) / latest.assets
        return float(val) if math.isfinite(val) else None

    pair = _resolve_standalone_oi_pair(latest, same_fs_records, signal_day)
    if pair is None:
        return None
    fallback = (pair[0] - pair[1]) / latest.assets
    return float(fallback) if math.isfinite(fallback) else None


def _compute_neg_earn_vol(
    latest: QmjPitRecord,
    same_fs_records: Sequence[QmjPitRecord],
    signal_day: date,
) -> float | None:
    """최근 최대 8개 인과 분기의 단독 ``ROA_OP`` 표준편차 음수(4개 이상 시)를 반환한다."""
    latest_period_key = (latest.bsns_year, PERIOD_ORDER.get(latest.reprt_code, 0))
    by_period: dict[tuple[int, int], QmjPitRecord] = {}
    for rec in same_fs_records:
        if rec.available_date > signal_day:
            continue
        p_ord = PERIOD_ORDER.get(rec.reprt_code, 0)
        if p_ord <= 0:
            continue
        pkey = (rec.bsns_year, p_ord)
        if pkey <= latest_period_key:
            by_period[pkey] = rec

    recent_quarters = [by_period[pkey] for pkey in sorted(by_period)[-MAX_EARN_VOL_QUARTERS:]]
    roa_vals: list[float] = []
    for rec in recent_quarters:
        if rec.assets is None or not math.isfinite(rec.assets) or rec.assets <= 0.0:
            continue
        oi_q = _resolve_standalone_single_oi(rec, same_fs_records, signal_day)
        if oi_q is not None and math.isfinite(oi_q):
            roa_vals.append(oi_q / rec.assets)

    if len(roa_vals) < MIN_EARN_VOL_QUARTERS:
        return None
    neg_std = -float(np.std(roa_vals, ddof=1))
    return neg_std if math.isfinite(neg_std) else None


def compute_ttm_metrics(
    code_records: Sequence[QmjPitRecord],
    signal_day: date,
    *,
    sorted_calendar: Sequence[date] | None,
    max_debt_ratio: float = DEFAULT_MAX_DEBT_RATIO,
    freshness_trading_days: int = DEFAULT_FRESHNESS_TRADING_DAYS,
) -> dict[str, float] | None:
    """단일 종목의 기준일 TTM QMJ 원시 지표를 인과·신선도·동일 ``fs_div`` 규칙으로 산출한다."""
    ordered = sorted(code_records, key=_qmj_sort_key)
    latest: QmjPitRecord | None = None
    for rec in reversed(ordered):
        if rec.available_date <= signal_day:
            latest = rec
            break

    if (
        latest is None
        or not _is_filing_fresh(
            latest.available_date, signal_day, sorted_calendar, freshness_trading_days
        )
        or latest.equity is None
        or not math.isfinite(latest.equity)
        or latest.equity <= 0.0
        or latest.assets is None
        or not math.isfinite(latest.assets)
        or latest.assets <= 0.0
        or latest.debt_ratio is None
        or not math.isfinite(latest.debt_ratio)
        or not (0.0 <= latest.debt_ratio <= max_debt_ratio)
    ):
        return None

    same_fs_records = [
        rec for rec in ordered if rec.fs_div == latest.fs_div and rec.available_date <= signal_day
    ]
    oi_ttm = _resolve_ttm_value(latest, "operating_income", same_fs_records, signal_day)
    ni_ttm = _resolve_ttm_value(latest, "net_income", same_fs_records, signal_day)
    if oi_ttm is None or not math.isfinite(oi_ttm) or oi_ttm <= 0.0:
        return None
    if ni_ttm is None or not math.isfinite(ni_ttm):
        return None

    d_roa_op = _resolve_d_roa_op(latest, oi_ttm, same_fs_records, signal_day)
    if d_roa_op is None or not math.isfinite(d_roa_op):
        return None

    roe = float(ni_ttm / latest.equity)
    roa_op = float(oi_ttm / latest.assets)
    neg_lev = float(-latest.debt_ratio)
    if not (math.isfinite(roe) and math.isfinite(roa_op) and math.isfinite(neg_lev)):
        return None

    metrics: dict[str, float] = {
        "roe": roe,
        "roa_op": roa_op,
        "neg_lev": neg_lev,
        "d_roa_op": d_roa_op,
    }
    neg_earn_vol = _compute_neg_earn_vol(latest, same_fs_records, signal_day)
    if neg_earn_vol is not None:
        metrics["neg_earn_vol"] = neg_earn_vol
    return metrics


def _rank_z_score(
    values_by_code: Mapping[str, float],
    winsor_limits: tuple[float, float],
) -> dict[str, float]:
    """단일 지표의 횡단면 윈저라이징 후 평균순위 표준정규 Rank Z-Score를 계산한다."""
    n = len(values_by_code)
    if n == 0:
        return {}
    if n < _MIN_CROSS_SECTION_SIZE:
        return dict.fromkeys(values_by_code, 0.0)

    series = pd.Series(values_by_code, dtype=float)
    low_q, high_q = winsor_limits
    clipped = series.clip(
        lower=float(series.quantile(low_q)),
        upper=float(series.quantile(high_q)),
    )
    ranks = clipped.rank(method="average")
    norm = NormalDist()
    z_raw = np.array([norm.inv_cdf(float(r) / (n + 1.0)) for r in ranks], dtype=float)
    std = float(np.std(z_raw, ddof=0))
    if not math.isfinite(std) or std <= 0.0:
        return {str(code): 0.0 for code in series.index}
    mean = float(np.mean(z_raw))
    z_norm = (z_raw - mean) / std
    return {str(code): float(val) for code, val in zip(series.index, z_norm, strict=True)}


def compute_cross_sectional_qmj_scores(
    raw_metrics_by_code: Mapping[str, Mapping[str, float]],
    *,
    winsor_limits: tuple[float, float] = DEFAULT_QMJ_WINSOR_LIMITS,
) -> dict[str, float]:
    """수익성·안전성·성장성 3대 기둥 횡단면 Rank Z-Score로 복합 ``QMJ_Score``를 산출한다."""
    if not raw_metrics_by_code:
        return {}

    z_by_metric: dict[str, dict[str, float]] = {}
    for metric in _ALL_QMJ_METRICS:
        metric_vals = {
            code: float(vals[metric])
            for code, vals in sorted(raw_metrics_by_code.items())
            if metric in vals and math.isfinite(vals[metric])
        }
        z_by_metric[metric] = _rank_z_score(metric_vals, winsor_limits)

    scores: dict[str, float] = {}
    earn_vol_z = z_by_metric.get("neg_earn_vol", {})
    for code in sorted(raw_metrics_by_code):
        if any(code not in z_by_metric[m] for m in _REQUIRED_QMJ_METRICS):
            continue
        p_z = _HALF_WEIGHT * (z_by_metric["roe"][code] + z_by_metric["roa_op"][code])
        safety_vals = [z_by_metric["neg_lev"][code], z_by_metric["neg_vol60"][code]]
        if code in earn_vol_z:
            safety_vals.append(earn_vol_z[code])
        s_z = sum(safety_vals) / float(len(safety_vals))
        g_z = z_by_metric["d_roa_op"][code]
        scores[code] = (p_z + s_z + g_z) / _PILLAR_COUNT
    return scores


@dataclass(frozen=True, slots=True)
class _QmjStockCache:
    """``_PreparedStockCache``에 ADTV20·ADTV60·60일 변동성·유효종가일을 결합한 캐시."""

    base: _PreparedStockCache
    adtv20: dict[date, float]
    adtv60: dict[date, float]
    vol60: dict[date, float]
    valid_close_dates: frozenset[date]


@dataclass(frozen=True, slots=True)
class _FlowFilterParams60:
    """60일 수급 하위 분위(``Q1``) 및 유동성 배제 필터 내부 파라미터."""

    flow_window: int
    flow_exclude_quantile: float
    flow_unit_scale: float
    min_adtv20: float


def _build_qmj_stock_cache_map(
    prices: Mapping[str, pd.DataFrame],
    flows: Mapping[str, pd.DataFrame],
    *,
    flow_window: int,
) -> dict[str, _QmjStockCache]:
    """기존 ``_build_stock_cache_map``을 재사용해 H-005용 ADTV20/60·vol60 캐시를 생성한다."""
    base_map = _build_stock_cache_map(prices, flows, flow_window=flow_window)
    ret_window = flow_window - 1
    out: dict[str, _QmjStockCache] = {}
    for code, base in base_map.items():
        norm = normalize_datetime_frame_index(prices[code])
        closes = pd.to_numeric(norm["close"], errors="coerce").astype(float)
        vols = pd.to_numeric(norm["volume"], errors="coerce").astype(float)

        adtv20_s = (closes * vols).rolling(_ADTV20_WINDOW, min_periods=_ADTV20_WINDOW).mean()
        adtv20_map = {
            pd.Timestamp(ts).date(): float(val)
            for ts, val in zip(norm.index, adtv20_s.to_numpy(dtype=float), strict=True)
            if math.isfinite(float(val))
        }

        valid_closes = closes.where(np.isfinite(closes) & (closes > 0.0))
        valid_close_dates = frozenset(
            pd.Timestamp(ts).date()
            for ts, val in zip(norm.index, valid_closes.to_numpy(dtype=float), strict=True)
            if math.isfinite(float(val))
        )

        vol60_map: dict[date, float] = {}
        if ret_window >= _MIN_VOL_RETURNS:
            daily_ret = valid_closes.pct_change(fill_method=None)
            vol_s = daily_ret.rolling(ret_window, min_periods=ret_window).std(ddof=1)
            vol60_map = {
                pd.Timestamp(ts).date(): float(val)
                for ts, val in zip(norm.index, vol_s.to_numpy(dtype=float), strict=True)
                if math.isfinite(float(val))
            }

        out[code] = _QmjStockCache(
            base=base,
            adtv20=adtv20_map,
            adtv60=base.adtv20,
            vol60=vol60_map,
            valid_close_dates=valid_close_dates,
        )
    return out


def _trailing_market_flow_sum(
    stock_cache: _PreparedStockCache,
    day: date,
    market_cal: Sequence[date],
    flow_window: int,
) -> float | None:
    """시장 달력 직전 ``flow_window`` 거래일의 합산 순매수를 구한다(1일이라도 결측 시 None)."""
    m_pos = bisect_right(market_cal, day)
    if m_pos < flow_window or market_cal[m_pos - 1] != day:
        return None
    trailing_days = market_cal[m_pos - flow_window : m_pos]
    total = 0.0
    for bar_day in trailing_days:
        val = stock_cache.flow_net_by_ts.get(pd.Timestamp(bar_day))
        if val is None or not math.isfinite(val):
            return None
        total += val
    return total


def _filter_q1_flow_exclusion_60d(
    qmj_scores: Mapping[str, float],
    stock_cache_map: Mapping[str, _QmjStockCache],
    day: date,
    market_cal: Sequence[date],
    params: _FlowFilterParams60,
) -> list[str]:
    """``FlowIntensity60`` 하위 분위(``Q1``) 및 수급 누락 종목을 배제한 적격 목록을 돌려준다."""
    intensities: dict[str, float] = {}
    for code in sorted(qmj_scores):
        sc = stock_cache_map.get(code)
        if sc is None:
            continue
        adtv60 = sc.adtv60.get(day)
        if adtv60 is None or not math.isfinite(adtv60) or adtv60 <= 0.0:
            continue
        net_sum = _trailing_market_flow_sum(sc.base, day, market_cal, params.flow_window)
        if net_sum is None:
            continue
        intensities[code] = (net_sum * params.flow_unit_scale) / adtv60

    if not intensities:
        return []
    if len(intensities) == 1:
        return [code for code, val in intensities.items() if val > 0.0]

    cutoff = float(np.quantile(list(intensities.values()), params.flow_exclude_quantile))
    return sorted(code for code, val in intensities.items() if val > cutoff)


def _select_liquid_codes(
    top_codes: Sequence[str],
    stock_cache_map: Mapping[str, _QmjStockCache],
    day: date,
    freshness_cal: Sequence[date],
    params: _FlowFilterParams60,
) -> list[str]:
    """연속 거래일·ADTV20·ADTV60·60일 변동성 조건을 통과한 유동성 종목을 추린다."""
    liquid: list[str] = []
    for code in top_codes:
        sc = stock_cache_map.get(code)
        if sc is None:
            continue
        if (
            _has_contiguous_market_bars(sc.base, day, freshness_cal, params.flow_window)
            and sc.adtv20.get(day, 0.0) >= params.min_adtv20
            and sc.adtv60.get(day, 0.0) > 0.0
            and math.isfinite(sc.vol60.get(day, float("nan")))
        ):
            liquid.append(code)
    return liquid


def build_h005_panels(  # noqa: PLR0913 — H-005 사전 등록 피처·유니버스 파라미터 계약
    *,
    prices: Mapping[str, pd.DataFrame],
    unadjusted_prices: Mapping[str, Mapping[date, float]],
    days: Sequence[date],
    rebalance_days: Sequence[date],
    qmj_records: Sequence[QmjPitRecord],
    share_records: Sequence[ShareCountPitRecord],
    flows: Mapping[str, pd.DataFrame],
    pit_mcap_top_n: int = DEFAULT_PIT_MCAP_TOP_N,
    min_adtv20: float = DEFAULT_MIN_ADTV20,
    max_debt_ratio: float = DEFAULT_MAX_DEBT_RATIO,
    freshness_trading_days: int = DEFAULT_FRESHNESS_TRADING_DAYS,
    flow_window: int = DEFAULT_FLOW_WINDOW,
    flow_exclude_quantile: float = DEFAULT_FLOW_EXCLUDE_QUANTILE,
    flow_unit_scale: float = DEFAULT_FLOW_UNIT_SCALE,
    winsor_limits: tuple[float, float] = DEFAULT_QMJ_WINSOR_LIMITS,
) -> H005PreparedPanels:
    """PIT 시가총액 상위 N · 연속거래 · QMJ 복합 Z-Score · 60일 ``Q1`` 투매 배제 패널을 생성한다."""
    sorted_cal = sorted(set(days))
    sorted_rebal = sorted(set(rebalance_days))

    indexed_recs = _index_qmj_records_by_code(qmj_records)
    stock_cache_map = _build_qmj_stock_cache_map(prices, flows, flow_window=flow_window)

    end_bound = sorted_cal[-1] if sorted_cal else (sorted_rebal[-1] if sorted_rebal else None)
    cal_dates = set(sorted_cal)
    for sc in stock_cache_map.values():
        cal_dates.update(sc.base.clean_window)
    freshness_cal = sorted(d for d in cal_dates if end_bound is None or d <= end_bound)

    active_codes_by_day: dict[date, set[str]] = {
        day: {code for code, sc in stock_cache_map.items() if day in sc.valid_close_dates}
        for day in sorted_rebal
    }
    mcap_snap = compute_pit_mcap_universe(
        share_records,
        unadjusted_prices,
        sorted_rebal,
        top_n=pit_mcap_top_n,
        valid_codes=frozenset(stock_cache_map),
        active_codes_by_day=active_codes_by_day,
    )
    flow_params = _FlowFilterParams60(
        flow_window=flow_window,
        flow_exclude_quantile=flow_exclude_quantile,
        flow_unit_scale=flow_unit_scale,
        min_adtv20=min_adtv20,
    )

    eligible_uni: dict[date, list[str]] = {}
    pure_qmj_uni: dict[date, list[str]] = {}
    daily_cov_ratios: list[float] = []
    rebal_scores_filtered: dict[date, dict[str, float]] = {}
    rebal_scores_pure: dict[date, dict[str, float]] = {}
    all_pure_codes: set[str] = set()

    for day in sorted_rebal:
        top_codes = mcap_snap.top_n_universe.get(day, [])
        if top_codes:
            covered = sum(
                1
                for c in top_codes
                if c in stock_cache_map
                and _trailing_market_flow_sum(
                    stock_cache_map[c].base, day, freshness_cal, flow_window
                )
                is not None
            )
            daily_cov_ratios.append(covered / len(top_codes))

        liquid_codes = _select_liquid_codes(
            top_codes,
            stock_cache_map,
            day,
            freshness_cal,
            flow_params,
        )

        raw_metrics: dict[str, dict[str, float]] = {}
        for c in liquid_codes:
            rec_list = indexed_recs.get(c)
            if not rec_list:
                continue
            metrics = compute_ttm_metrics(
                rec_list,
                day,
                sorted_calendar=freshness_cal,
                max_debt_ratio=max_debt_ratio,
                freshness_trading_days=freshness_trading_days,
            )
            if metrics is None:
                continue
            metrics["neg_vol60"] = -stock_cache_map[c].vol60[day]
            raw_metrics[c] = metrics

        qmj_scores = compute_cross_sectional_qmj_scores(
            raw_metrics,
            winsor_limits=winsor_limits,
        )
        pure_codes = sorted(qmj_scores)
        filtered_codes = _filter_q1_flow_exclusion_60d(
            qmj_scores,
            stock_cache_map,
            day,
            freshness_cal,
            flow_params,
        )
        pure_qmj_uni[day] = pure_codes
        eligible_uni[day] = filtered_codes
        rebal_scores_pure[day] = {c: qmj_scores[c] for c in pure_codes}
        rebal_scores_filtered[day] = {c: qmj_scores[c] for c in filtered_codes}
        all_pure_codes.update(pure_codes)

    panel_index = pd.DatetimeIndex([pd.Timestamp(d) for d in sorted_rebal])
    sorted_cols = sorted(all_pure_codes)
    pure_panel = pd.DataFrame(float("nan"), index=panel_index, columns=sorted_cols, dtype=float)
    qmj_panel = pd.DataFrame(float("nan"), index=panel_index, columns=sorted_cols, dtype=float)
    for day in sorted_rebal:
        ts = pd.Timestamp(day)
        for code, val in rebal_scores_pure[day].items():
            pure_panel.loc[ts, code] = val
        for code, val in rebal_scores_filtered[day].items():
            qmj_panel.loc[ts, code] = val

    flow_cov = sum(daily_cov_ratios) / len(daily_cov_ratios) if daily_cov_ratios else 0.0
    return H005PreparedPanels(
        pit_mcap_universe=mcap_snap.top_n_universe,
        eligible_universe=eligible_uni,
        pure_qmj_universe=pure_qmj_uni,
        qmj_panel=qmj_panel,
        pure_qmj_panel=pure_panel,
        mcap_coverage=mcap_snap.coverage,
        flow_coverage=flow_cov,
    )
