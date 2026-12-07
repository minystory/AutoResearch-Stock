"""OpenDART 분기·연간 PIT 재무 파서, SUE_OP 서프라이즈 및 H-004 패널 빌더."""

from __future__ import annotations

import json
import math
from bisect import bisect_left, bisect_right
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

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
from src.collector.investor_flow import normalize_datetime_frame_index

DEFAULT_REBALANCE_MONTH_DAYS: tuple[str, ...] = ("04-01", "05-16", "08-16", "11-16")
DEFAULT_PIT_EQUITY_TOP_N = 200
DEFAULT_MIN_ADTV20 = 2_000_000_000.0
DEFAULT_MAX_DEBT_RATIO = 250.0
DEFAULT_FRESHNESS_TRADING_DAYS = 65
DEFAULT_FLOW_WINDOW = 20
DEFAULT_FLOW_EXCLUDE_QUANTILE = 0.20
DEFAULT_FLOW_UNIT_SCALE = 1_000_000.0

PERIOD_ORDER: dict[str, int] = {
    "11013": 1,
    "11012": 2,
    "11014": 3,
    "11011": 4,
}

_STOCK_CODE_LEN = 6
_RCEPT_NO_LEN = 14
_PCT_SCALE = 100.0
_MIN_CALENDAR_DAYS = 2
_INCOME_STATEMENT_DIVS: frozenset[str] = frozenset({"IS", "CIS"})


@dataclass(frozen=True, slots=True)
class QuarterlyPitRecord:
    """OpenDART 분기·연간 공시 시점(`available_date`) PIT 재무 레코드."""

    code: str
    bsns_year: int
    reprt_code: str
    fs_div: str
    rcept_no: str
    available_date: date
    operating_income: float | None
    operating_income_prev: float | None
    operating_income_add: float | None
    operating_income_prev_add: float | None
    equity: float | None
    liabilities: float | None
    debt_ratio: float | None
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
            "operating_income": self.operating_income,
            "operating_income_prev": self.operating_income_prev,
            "operating_income_add": self.operating_income_add,
            "operating_income_prev_add": self.operating_income_prev_add,
            "equity": self.equity,
            "liabilities": self.liabilities,
            "debt_ratio": self.debt_ratio,
            "currency": self.currency,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> QuarterlyPitRecord:
        """딕셔너리에서 ``QuarterlyPitRecord``를 복원한다."""
        raw_avail = str(payload["available_date"])
        return cls(
            code=str(payload["code"]).strip(),
            bsns_year=int(payload["bsns_year"]),
            reprt_code=str(payload["reprt_code"]).strip(),
            fs_div=str(payload["fs_div"]).strip(),
            rcept_no=str(payload["rcept_no"]).strip(),
            available_date=date.fromisoformat(raw_avail),
            operating_income=_opt_float(payload.get("operating_income")),
            operating_income_prev=_opt_float(payload.get("operating_income_prev")),
            operating_income_add=_opt_float(payload.get("operating_income_add")),
            operating_income_prev_add=_opt_float(payload.get("operating_income_prev_add")),
            equity=_opt_float(payload.get("equity")),
            liabilities=_opt_float(payload.get("liabilities")),
            debt_ratio=_opt_float(payload.get("debt_ratio")),
            currency=str(payload.get("currency") or "KRW").strip(),
        )


@dataclass(frozen=True, slots=True)
class H004PreparedPanels:
    """H-004 검증·백테스트에 전달할 유니버스 및 ``SUE_OP`` 패널 묶음."""

    pit_equity_universe: dict[date, list[str]]
    eligible_universe: dict[date, list[str]]
    pure_pead_universe: dict[date, list[str]]
    sue_op_panel: pd.DataFrame
    pure_pead_panel: pd.DataFrame
    flow_coverage: float


def _opt_float(val: object) -> float | None:
    """None이 아닌 유한 실수를 float로 변환하며, 비정상 값은 None을 반환한다."""
    if val is None:
        return None
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        num = float(val)
        return num if math.isfinite(num) else None
    try:
        num = float(str(val))
    except ValueError:
        return None
    return num if math.isfinite(num) else None


def _parse_rcept_date(rcept_no: str) -> date | None:
    """14자리 접수번호 앞 8자리에서 공시 접수일을 파싱한다."""
    token = rcept_no.strip()
    if len(token) != _RCEPT_NO_LEN or not (token.isascii() and token.isdigit()):
        return None
    try:
        return date(int(token[0:4]), int(token[4:6]), int(token[6:8]))
    except ValueError:
        return None


def _pick_metric_row(
    rows: Sequence[Mapping[str, Any]],
    account_names: tuple[str, ...],
    account_ids: tuple[str, ...],
    preferred_sj_divs: AbstractSet[str],
) -> Mapping[str, Any] | None:
    """계정명·account_id와 재무제표 구분 우선순위(IS/CIS 또는 BS)에 맞는 행을 찾는다."""
    candidates = [
        row
        for row in rows
        if str(row.get("account_nm", "")).strip() in account_names
        or (account_ids and str(row.get("account_id", "")).strip() in account_ids)
    ]
    if not candidates:
        return None
    for row in candidates:
        if str(row.get("sj_div", "")).strip() in preferred_sj_divs:
            return row
    return candidates[0]


def _extract_group_record(
    key: tuple[str, int, str, str],
    rows: Sequence[Mapping[str, Any]],
) -> QuarterlyPitRecord | None:
    """단일 `(code, bsns_year, reprt_code, fs_div)` 그룹 행을 PIT 레코드로 변환한다."""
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

    oi_row = _pick_metric_row(
        latest_rows, OPERATING_INCOME_NAMES, OPERATING_INCOME_IDS, _INCOME_STATEMENT_DIVS
    )
    eq_row = _pick_metric_row(latest_rows, EQUITY_NAMES, EQUITY_IDS, {"BS"})
    liab_row = _pick_metric_row(latest_rows, LIABILITY_NAMES, LIABILITY_IDS, {"BS"})

    oi = _parse_amount(oi_row.get("thstrm_amount")) if oi_row is not None else None
    oi_prev = _parse_amount(oi_row.get("frmtrm_amount")) if oi_row is not None else None
    oi_add = _parse_amount(oi_row.get("thstrm_add_amount")) if oi_row is not None else None
    oi_prev_add = _parse_amount(oi_row.get("frmtrm_add_amount")) if oi_row is not None else None

    equity = _parse_amount(eq_row.get("thstrm_amount")) if eq_row is not None else None
    liabilities = _parse_amount(liab_row.get("thstrm_amount")) if liab_row is not None else None

    debt_ratio: float | None = None
    if equity is not None and equity <= 0.0:
        debt_ratio = CAPITAL_IMPAIRED_DEBT_RATIO
    elif liabilities is not None and equity is not None and equity > 0.0:
        debt_ratio = (liabilities / equity) * _PCT_SCALE

    if oi is None and oi_add is None and equity is None and debt_ratio is None:
        return None

    return QuarterlyPitRecord(
        code=code,
        bsns_year=bsns_year,
        reprt_code=reprt_code,
        fs_div=fs_div,
        rcept_no=rcept_no,
        available_date=avail,
        operating_income=oi,
        operating_income_prev=oi_prev,
        operating_income_add=oi_add,
        operating_income_prev_add=oi_prev_add,
        equity=equity,
        liabilities=liabilities,
        debt_ratio=debt_ratio,
        currency="KRW",
    )


def parse_multi_acnt_rows(rows: Sequence[Mapping[str, Any]]) -> list[QuarterlyPitRecord]:
    """OpenDART ``fnlttMultiAcnt`` / 재무제표 원시 행 목록을 PIT 레코드로 변환한다."""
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

    results: list[QuarterlyPitRecord] = []
    for key in sorted(grouped):
        rec = _extract_group_record(key, grouped[key])
        if rec is not None:
            results.append(rec)
    return results


def load_quarterly_pit_records(
    path: Path, *, end: date | None = None
) -> list[QuarterlyPitRecord]:
    """JSON 파일에서 분기·연간 PIT 레코드를 적재하며 ``end`` 지정 시 인과 절단한다."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    raw_items = payload.get("records", []) if isinstance(payload, dict) else payload
    records: list[QuarterlyPitRecord] = []
    for item in raw_items:
        rec = QuarterlyPitRecord.from_dict(item)
        if end is None or rec.available_date <= end:
            records.append(rec)
    return records


def resolve_quarterly_rebalance_dates(
    days: Sequence[date],
    month_days: Sequence[str] = DEFAULT_REBALANCE_MONTH_DAYS,
) -> list[date]:
    """공시 마감 기준월일(``MM-DD``)을 당해 직후 첫 거래일(최종 봉 제외)로 매핑한다."""
    sorted_days = sorted(set(days))
    if len(sorted_days) < _MIN_CALENDAR_DAYS:
        return []
    tradeable = sorted_days[:-1]
    start_day = sorted_days[0]
    chosen: set[date] = set()
    for year in range(start_day.year, sorted_days[-1].year + 1):
        for md in month_days:
            mm_str, dd_str = md.split("-")
            target = date(year, int(mm_str), int(dd_str))
            if target < start_day:
                continue
            pos = bisect_left(tradeable, target)
            if pos < len(tradeable) and tradeable[pos].year == year:
                chosen.add(tradeable[pos])
    return sorted(chosen)


def _record_priority_key(rec: QuarterlyPitRecord) -> tuple[int, int, date, int, str]:
    """최신 기간·공시일·CFS 우선·접수번호 내림차순 비교를 위한 정렬 키를 반환한다."""
    return (
        rec.bsns_year,
        PERIOD_ORDER.get(rec.reprt_code, 0),
        rec.available_date,
        1 if rec.fs_div == "CFS" else 0,
        rec.rcept_no,
    )


def _index_records_by_code(
    records: Sequence[QuarterlyPitRecord],
) -> dict[str, list[QuarterlyPitRecord]]:
    """종목별 분기·연간 PIT 레코드를 우선순위 오름차순으로 정렬해 인덱싱한다."""
    grouped: dict[str, list[QuarterlyPitRecord]] = {}
    for rec in records:
        grouped.setdefault(rec.code, []).append(rec)
    for rec_list in grouped.values():
        rec_list.sort(key=_record_priority_key)
    return grouped


def _latest_record_as_of(
    code_records: Sequence[QuarterlyPitRecord],
    signal_day: date,
    *,
    require_equity: bool = False,
) -> QuarterlyPitRecord | None:
    """기준일 이하 가장 최신 정기공시(또는 자본총계 보유 공시)를 선택한다."""
    for rec in reversed(code_records):
        if rec.available_date > signal_day:
            continue
        if require_equity and (rec.equity is None or rec.equity <= 0.0):
            continue
        return rec
    return None


def _lookup_period_record(
    code_records: Sequence[QuarterlyPitRecord],
    bsns_year: int,
    reprt_code: str,
    fs_div: str,
    signal_day: date,
) -> QuarterlyPitRecord | None:
    """동일 회계연도·분기·연결구분(``fs_div``) 중 기준일 이하 최신 공시를 찾는다."""
    for rec in reversed(code_records):
        if rec.available_date > signal_day:
            continue
        if (
            rec.bsns_year == bsns_year
            and rec.reprt_code == reprt_code
            and rec.fs_div == fs_div
        ):
            return rec
    return None


def compute_pit_equity_top_n_universe(
    records: Sequence[QuarterlyPitRecord],
    days: Sequence[date],
    *,
    top_n: int = DEFAULT_PIT_EQUITY_TOP_N,
    valid_codes: AbstractSet[str] | None = None,
) -> dict[date, list[str]]:
    """일자별 PIT 자본총계(``equity > 0``) 상위 ``top_n`` 보통주 유니버스를 산출한다."""
    by_code = _index_records_by_code(records)
    allowed = (
        [c for c in sorted(by_code) if valid_codes is None or c in valid_codes]
    )
    universe: dict[date, list[str]] = {}
    for day in days:
        ranked: list[tuple[float, str]] = []
        for code in allowed:
            rec = _latest_record_as_of(by_code[code], day, require_equity=True)
            if rec is not None and rec.equity is not None:
                ranked.append((rec.equity, code))
        ranked.sort(key=lambda pair: (-pair[0], pair[1]))
        universe[day] = [code for _, code in ranked[:top_n]]
    return universe


@dataclass(frozen=True, slots=True)
class SueOpOptions:
    """``SUE_OP`` 계산 시 재무 건전성·신선도 임계치 묶음."""

    max_debt_ratio: float = DEFAULT_MAX_DEBT_RATIO
    freshness_trading_days: int = DEFAULT_FRESHNESS_TRADING_DAYS


def _diff_pairs(
    cur_total: float | None,
    prev_total: float | None,
    cur_prior: float | None,
    prev_prior: float | None,
) -> tuple[float, float] | None:
    """누적 차분(`당기 - 직전누적`)으로 단독 분기 당기·전년동기 값을 산출한다."""
    if None in (cur_total, prev_total, cur_prior, prev_prior):
        return None
    assert cur_total is not None
    assert prev_total is not None
    assert cur_prior is not None
    assert prev_prior is not None
    return cur_total - cur_prior, prev_total - prev_prior


def _resolve_standalone_oi_pair(
    latest: QuarterlyPitRecord,
    code_records: Sequence[QuarterlyPitRecord],
    signal_day: date,
) -> tuple[float, float] | None:
    """동일 ``fs_div`` 기준으로 당분기 단독 영업이익 및 전년동기 영업이익을 산출한다."""
    result: tuple[float, float] | None = None
    has_standalone = (
        latest.operating_income is not None and latest.operating_income_prev is not None
    )
    if latest.reprt_code == "11013":
        if has_standalone:
            assert latest.operating_income is not None
            assert latest.operating_income_prev is not None
            result = (latest.operating_income, latest.operating_income_prev)
    elif latest.reprt_code in {"11012", "11014"}:
        if has_standalone:
            assert latest.operating_income is not None
            assert latest.operating_income_prev is not None
            result = (latest.operating_income, latest.operating_income_prev)
        else:
            prior_code = "11013" if latest.reprt_code == "11012" else "11012"
            prior = _lookup_period_record(
                code_records, latest.bsns_year, prior_code, latest.fs_div, signal_day
            )
            if prior is not None:
                prior_cur = (
                    prior.operating_income
                    if prior_code == "11013"
                    else prior.operating_income_add
                )
                prior_prev = (
                    prior.operating_income_prev
                    if prior_code == "11013"
                    else prior.operating_income_prev_add
                )
                result = _diff_pairs(
                    latest.operating_income_add,
                    latest.operating_income_prev_add,
                    prior_cur,
                    prior_prev,
                )
    elif has_standalone:
        q3 = _lookup_period_record(
            code_records, latest.bsns_year, "11014", latest.fs_div, signal_day
        )
        if q3 is not None:
            result = _diff_pairs(
                latest.operating_income,
                latest.operating_income_prev,
                q3.operating_income_add,
                q3.operating_income_prev_add,
            )
    return result


def _is_filing_fresh(
    available_date: date,
    signal_day: date,
    sorted_calendar: Sequence[date] | None,
    max_trading_days: int,
) -> bool:
    """공시일이 기준일 이하이며 허용 거래일 수 이내의 신선한 공시인지 판정한다."""
    if available_date > signal_day:
        return False
    if sorted_calendar:
        if available_date < sorted_calendar[0]:
            end_cal = min(signal_day, sorted_calendar[0])
            pre_days = int(np.busday_count(available_date.isoformat(), end_cal.isoformat()))
            in_cal = (
                max(0, bisect_right(sorted_calendar, signal_day) - 1)
                if signal_day >= sorted_calendar[0]
                else 0
            )
            elapsed = pre_days + in_cal
        else:
            elapsed = bisect_right(sorted_calendar, signal_day) - bisect_right(
                sorted_calendar, available_date
            )
    else:
        elapsed = (signal_day - available_date).days
    return 0 <= elapsed <= max_trading_days


def _score_single_code(
    code_records: Sequence[QuarterlyPitRecord],
    signal_day: date,
    *,
    sorted_calendar: Sequence[date] | None,
    options: SueOpOptions,
) -> float | None:
    """단일 종목의 기준일 ``SUE_OP`` 스코어를 산출하며 조건 미달 시 None을 반환한다."""
    latest = _latest_record_as_of(code_records, signal_day)
    if (
        latest is None
        or not _is_filing_fresh(
            latest.available_date, signal_day, sorted_calendar, options.freshness_trading_days
        )
        or latest.equity is None
        or latest.equity <= 0.0
        or latest.debt_ratio is None
        or not (0.0 <= latest.debt_ratio <= options.max_debt_ratio)
    ):
        return None

    oi_pair = _resolve_standalone_oi_pair(latest, code_records, signal_day)
    if oi_pair is None or oi_pair[0] <= 0.0 or oi_pair[0] <= oi_pair[1]:
        return None

    sue_op = (oi_pair[0] - oi_pair[1]) / latest.equity
    return sue_op if math.isfinite(sue_op) and sue_op > 0.0 else None


def compute_sue_op_snapshot(
    records: Sequence[QuarterlyPitRecord],
    signal_day: date,
    *,
    candidate_codes: Sequence[str] | None = None,
    trading_calendar: Sequence[date] | None = None,
    options: SueOpOptions | None = None,
) -> dict[str, float]:
    """기준일 시점 적격 후보 종목의 분기 영업이익 서프라이즈 ``SUE_OP`` 딕셔너리를 산출한다."""
    return _compute_sue_op_from_index(
        _index_records_by_code(records),
        signal_day,
        candidate_codes=candidate_codes,
        sorted_cal=sorted(set(trading_calendar)) if trading_calendar is not None else None,
        options=options or SueOpOptions(),
    )


def _compute_sue_op_from_index(
    indexed_records: Mapping[str, Sequence[QuarterlyPitRecord]],
    signal_day: date,
    *,
    candidate_codes: Sequence[str] | None,
    sorted_cal: Sequence[date] | None,
    options: SueOpOptions,
) -> dict[str, float]:
    """사전 인덱싱된 레코드로 ``SUE_OP`` 스냅샷을 계산한다."""
    targets = candidate_codes if candidate_codes is not None else sorted(indexed_records)
    out: dict[str, float] = {}
    for code in targets:
        rec_list = indexed_records.get(code)
        if not rec_list:
            continue
        score = _score_single_code(
            rec_list, signal_day, sorted_calendar=sorted_cal, options=options
        )
        if score is not None:
            out[code] = score
    return out


@dataclass(frozen=True, slots=True)
class _PreparedStockCache:
    """단일 종목의 정규화 거래일·연속거래·ADTV20·수급 시계열 캐시."""

    price_dates: pd.DatetimeIndex
    clean_window: dict[date, bool]
    adtv20: dict[date, float]
    flow_dates: frozenset[pd.Timestamp]
    flow_net_by_ts: dict[pd.Timestamp, float]


def _extract_flow_series(flow: pd.DataFrame | None) -> pd.Series | None:
    """수급 프레임에서 일자별 합산 순매수 대금 시계열을 추출한다."""
    if flow is None or flow.empty:
        return None
    norm = normalize_datetime_frame_index(flow)
    if "net_sum" in norm.columns:
        raw = norm["net_sum"]
    elif {"foreign_net", "inst_net"} <= set(norm.columns):
        raw = pd.to_numeric(norm["foreign_net"], errors="coerce") + pd.to_numeric(
            norm["inst_net"], errors="coerce"
        )
    else:
        return None
    series = pd.to_numeric(raw, errors="coerce").dropna()
    return series.astype(float) if not series.empty else None


def _build_stock_cache_map(
    prices: Mapping[str, pd.DataFrame],
    flows: Mapping[str, pd.DataFrame],
    *,
    flow_window: int,
) -> dict[str, _PreparedStockCache]:
    """가격·수급 프레임을 종목별 1회 사전 정규화해 고속 조회 캐시를 만든다."""
    cache: dict[str, _PreparedStockCache] = {}
    for code, frame in prices.items():
        if frame.empty:
            continue
        norm = normalize_datetime_frame_index(frame)
        if not {"open", "close", "volume"} <= set(norm.columns):
            continue
        opens = pd.to_numeric(norm["open"], errors="coerce").astype(float)
        closes = pd.to_numeric(norm["close"], errors="coerce").astype(float)
        vols = pd.to_numeric(norm["volume"], errors="coerce").astype(float)

        valid_bar = (
            np.isfinite(opens)
            & np.isfinite(closes)
            & np.isfinite(vols)
            & (opens > 0.0)
            & (closes > 0.0)
            & (vols >= 0.0)
        )
        clean_s = (
            valid_bar.rolling(flow_window, min_periods=flow_window).sum() >= flow_window
        )
        adtv_s = (closes * vols).rolling(flow_window, min_periods=flow_window).mean()

        clean_map = {
            pd.Timestamp(ts).date(): bool(val)
            for ts, val in zip(norm.index, clean_s.to_numpy(dtype=bool), strict=True)
        }
        adtv_map = {
            pd.Timestamp(ts).date(): float(val)
            for ts, val in zip(norm.index, adtv_s.to_numpy(dtype=float), strict=True)
            if math.isfinite(float(val))
        }

        flow_s = _extract_flow_series(flows.get(code))
        if flow_s is not None:
            flow_map = {
                pd.Timestamp(ts): float(val)
                for ts, val in zip(flow_s.index, flow_s.to_numpy(dtype=float), strict=True)
                if math.isfinite(float(val))
            }
            flow_dates = frozenset(flow_map)
        else:
            flow_map = {}
            flow_dates = frozenset()

        cache[code] = _PreparedStockCache(
            price_dates=pd.DatetimeIndex(norm.index),
            clean_window=clean_map,
            adtv20=adtv_map,
            flow_dates=flow_dates,
            flow_net_by_ts=flow_map,
        )
    return cache


def _trailing_flow_sum(
    stock_cache: _PreparedStockCache,
    day: date,
    flow_window: int,
) -> float | None:
    """기준일 이하 최근 ``flow_window`` 거래일의 합산 순매수를 구한다(결측 시 None)."""
    pos = int(stock_cache.price_dates.searchsorted(pd.Timestamp(day), side="right"))
    if pos < flow_window:
        return None
    trailing = stock_cache.price_dates[pos - flow_window : pos]
    total = 0.0
    for ts in trailing:
        val = stock_cache.flow_net_by_ts.get(pd.Timestamp(ts))
        if val is None:
            return None
        total += val
    return total


def _has_contiguous_market_bars(
    stock_cache: _PreparedStockCache,
    day: date,
    market_cal: Sequence[date],
    window: int,
) -> bool:
    """종목이 기준일 이하 최근 ``window`` 시장 거래일 동안 결측 봉 없이 연속 거래됐는지 판정한다."""
    if not stock_cache.clean_window.get(day, False):
        return False
    m_pos = bisect_right(market_cal, day)
    if m_pos < window or market_cal[m_pos - 1] != day:
        return False
    s_pos = int(stock_cache.price_dates.searchsorted(pd.Timestamp(day), side="right"))
    if s_pos < window:
        return False
    actual = [pd.Timestamp(ts).date() for ts in stock_cache.price_dates[s_pos - window : s_pos]]
    return actual == list(market_cal[m_pos - window : m_pos])


@dataclass(frozen=True, slots=True)
class _FlowFilterParams:
    """수급 하위 분위(``Q1``) 배제 필터 내부 파라미터."""

    flow_window: int
    flow_exclude_quantile: float
    flow_unit_scale: float


def _filter_q1_flow_exclusion(
    pead_scores: Mapping[str, float],
    stock_cache_map: Mapping[str, _PreparedStockCache],
    day: date,
    params: _FlowFilterParams,
) -> list[str]:
    """``FlowIntensity20`` 하위 분위(``Q1``) 및 수급 누락 종목을 배제한 적격 목록을 돌려준다."""
    intensities: dict[str, float] = {}
    for code in sorted(pead_scores):
        sc = stock_cache_map.get(code)
        if sc is None:
            continue
        adtv = sc.adtv20.get(day)
        if adtv is None or adtv <= 0.0:
            continue
        net_sum = _trailing_flow_sum(sc, day, params.flow_window)
        if net_sum is None:
            continue
        intensities[code] = (net_sum * params.flow_unit_scale) / adtv

    if not intensities:
        return []
    if len(intensities) == 1:
        return [code for code, val in intensities.items() if val > 0.0]

    cutoff = float(np.quantile(list(intensities.values()), params.flow_exclude_quantile))
    return sorted(code for code, val in intensities.items() if val > cutoff)


def build_h004_panels(  # noqa: PLR0913 — H-004 사전 등록 피처·유니버스 파라미터 계약
    *,
    prices: Mapping[str, pd.DataFrame],
    days: Sequence[date],
    rebalance_days: Sequence[date],
    records: Sequence[QuarterlyPitRecord],
    flows: Mapping[str, pd.DataFrame],
    pit_equity_top_n: int = DEFAULT_PIT_EQUITY_TOP_N,
    min_adtv20: float = DEFAULT_MIN_ADTV20,
    max_debt_ratio: float = DEFAULT_MAX_DEBT_RATIO,
    freshness_trading_days: int = DEFAULT_FRESHNESS_TRADING_DAYS,
    flow_window: int = DEFAULT_FLOW_WINDOW,
    flow_exclude_quantile: float = DEFAULT_FLOW_EXCLUDE_QUANTILE,
    flow_unit_scale: float = DEFAULT_FLOW_UNIT_SCALE,
) -> H004PreparedPanels:
    """PIT 자본총계 상위 N · 유동성 · ``SUE_OP`` · ``Q1`` 투매 배제를 결합한 패널을 생성한다."""
    sorted_cal = sorted(set(days))
    sorted_rebal = sorted(set(rebalance_days))
    valid_codes = frozenset(prices.keys())

    indexed_recs = _index_records_by_code(records)
    stock_cache_map = _build_stock_cache_map(prices, flows, flow_window=flow_window)
    end_bound = sorted_cal[-1] if sorted_cal else (sorted_rebal[-1] if sorted_rebal else None)
    cal_dates = set(sorted_cal)
    for stock_cache in stock_cache_map.values():
        cal_dates.update(stock_cache.clean_window)
    freshness_cal = sorted(d for d in cal_dates if end_bound is None or d <= end_bound)
    pit_top_n = compute_pit_equity_top_n_universe(
        records, sorted_rebal, top_n=pit_equity_top_n, valid_codes=valid_codes
    )
    sue_opts = SueOpOptions(
        max_debt_ratio=max_debt_ratio,
        freshness_trading_days=freshness_trading_days,
    )
    flow_params = _FlowFilterParams(
        flow_window=flow_window,
        flow_exclude_quantile=flow_exclude_quantile,
        flow_unit_scale=flow_unit_scale,
    )

    eligible_uni: dict[date, list[str]] = {}
    pure_pead_uni: dict[date, list[str]] = {}
    daily_cov_ratios: list[float] = []
    rebal_scores_filtered: dict[date, dict[str, float]] = {}
    rebal_scores_pure: dict[date, dict[str, float]] = {}
    all_pure_codes: set[str] = set()

    for day in sorted_rebal:
        top_codes = pit_top_n.get(day, [])
        if top_codes:
            covered = sum(
                1
                for c in top_codes
                if c in stock_cache_map
                and _trailing_flow_sum(stock_cache_map[c], day, flow_window) is not None
            )
            daily_cov_ratios.append(covered / len(top_codes))

        liquid_codes = [
            c
            for c in top_codes
            if (sc := stock_cache_map.get(c)) is not None
            and _has_contiguous_market_bars(sc, day, freshness_cal, flow_window)
            and sc.adtv20.get(day, 0.0) >= min_adtv20
        ]
        pead_scores = _compute_sue_op_from_index(
            indexed_recs,
            day,
            candidate_codes=liquid_codes,
            sorted_cal=freshness_cal,
            options=sue_opts,
        )
        pure_codes = sorted(pead_scores)
        filtered_codes = _filter_q1_flow_exclusion(
            pead_scores, stock_cache_map, day, flow_params
        )
        pure_pead_uni[day] = pure_codes
        eligible_uni[day] = filtered_codes
        rebal_scores_pure[day] = {c: pead_scores[c] for c in pure_codes}
        rebal_scores_filtered[day] = {c: pead_scores[c] for c in filtered_codes}
        all_pure_codes.update(pure_codes)

    panel_index = pd.DatetimeIndex([pd.Timestamp(d) for d in sorted_rebal])
    sorted_cols = sorted(all_pure_codes)
    pure_panel = pd.DataFrame(float("nan"), index=panel_index, columns=sorted_cols, dtype=float)
    filtered_panel = pd.DataFrame(
        float("nan"), index=panel_index, columns=sorted_cols, dtype=float
    )
    for day in sorted_rebal:
        ts = pd.Timestamp(day)
        for code, val in rebal_scores_pure[day].items():
            pure_panel.loc[ts, code] = val
        for code, val in rebal_scores_filtered[day].items():
            filtered_panel.loc[ts, code] = val

    flow_cov = sum(daily_cov_ratios) / len(daily_cov_ratios) if daily_cov_ratios else 0.0
    return H004PreparedPanels(
        pit_equity_universe=pit_top_n,
        eligible_universe=eligible_uni,
        pure_pead_universe=pure_pead_uni,
        sue_op_panel=filtered_panel,
        pure_pead_panel=pure_panel,
        flow_coverage=flow_cov,
    )
