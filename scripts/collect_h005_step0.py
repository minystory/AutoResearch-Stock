"""H-005 Step 0 데이터 수집 CLI: OpenDART QMJ 재무 · 보통주 주식총수 · KIS 원주가 · 60일 수급."""

from __future__ import annotations

import argparse
import asyncio
import calendar
import hashlib
import itertools
import json
import logging
import math
import os
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import sqlalchemy as sa
from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import create_async_engine

from scripts.backfill_pit_flow import (
    DEFAULT_MAX_GAP_DAYS,
    DELISTED_GRACE_DAYS,
    HTTP_AUTH_BLOCKED,
    HTTP_TOO_MANY_REQUESTS,
    MAX_RETRIES,
    TOKEN_RATE_LIMIT_WAIT_S,
    FlowBackfillPlan,
    _estimate_span_calls,
    _fetch_kis_span,
    _is_ticker_covered_on_day,
    _KisFetchContext,
    _load_common_stock_prices,
    _normalize_price_dates,
    _resolve_kis_base_url,
    _resolve_kis_token,
    backfill_missing_spans,
    is_krx_common_stock_code,
    merge_date_spans,
    write_flow_manifest,
)
from scripts.collect_h004_step0 import (
    _FIRST_QUARTERLY_YEAR,
    DEFAULT_MIN_DART_COVERAGE,
    DEFAULT_MIN_FLOW_COVERAGE,
    MAX_MULTI_ACNT_CORPS,
    REPRT_CODES_ALL,
    FilingEventKey,
    _chunk_list,
)
from scripts.compare_kmomentum_s003 import trading_days
from src.collector.dart_pit import require_dart_api_key
from src.collector.dart_qmj_pit import (
    DEFAULT_FLOW_WINDOW,
    DEFAULT_MIN_ADTV20,
    DEFAULT_PIT_MCAP_TOP_N,
    QmjPitRecord,
    ShareCountPitRecord,
    compute_pit_mcap_universe,
    load_qmj_pit_records,
    load_share_count_records,
    parse_qmj_multi_acnt_rows,
    parse_stock_totqy_rows,
)
from src.collector.dart_quarterly_pit import PERIOD_ORDER, resolve_quarterly_rebalance_dates
from src.collector.dart_quota import (
    DEFAULT_DART_CALL_LEDGER,
    DEFAULT_OPEN_DART_DAILY_CAP,
    DailyCallLedger,
    opendart_guard,
)
from src.collector.investor_flow import load_flow_cache_slice, normalize_datetime_frame_index
from src.collector.kis_gate import KisBlockedError, KisCallGate, KisDailyCapError
from src.dart.collector import DartApiError, DartQuotaApiError
from src.dart.rate_limit import AsyncRateLimiter, DartRateLimitError
from src.dart.store import normalize_async_db_url

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

logger = logging.getLogger("autoresearchstock.collect_h005_step0")

DEFAULT_MIN_QMJ_COVERAGE = DEFAULT_MIN_DART_COVERAGE
DEFAULT_EQ_TOP_N = 400
DEFAULT_ADTV_TOP_N = 100
DEFAULT_MIN_ADTV_QUARTERS = 2
DEFAULT_START_YEAR = 2015
DEFAULT_END_YEAR = 2023
DEFAULT_FLOW_WARMUP_DAYS = 100

SPLIT_RATIO_TOLERANCE = 0.005
SHARES_CAPITAL_JUMP_THRESHOLD = 1.5
_SHARES_CHECKPOINT_INTERVAL = 200
_QMJ_FALLBACK_CHECKPOINT_INTERVAL = 200
_PROVISIONAL_MCAP_TOP_N = 250
_MAX_QMJ_FALLBACK_CALLS = 3_000
_DART_CONCURRENCY = 1
_DART_RATE_PER_SEC = 2.0
_DART_JITTER_MAX_S = 0.15
_DART_MAX_HTTP_RETRIES = 6
_DART_BACKOFF_BASE_S = 2.0
_DART_MAX_BACKOFF_S = 30.0
_DART_TIMEOUT_S = 30.0
_HTTP_TOO_MANY_REQUESTS = 429
_HTTP_SERVER_ERR_MIN = 500
OPENDART_BASE_URL = "https://opendart.fss.or.kr/api"
_KIS_TR_PRICE = "FHKST03010100"

_ADTV20_WINDOW = 20
_DATE_TOKEN_LEN = 8
_KIS_MAX_ROWS_PER_CALL = 100
_MIN_ADJ_SHARE_RATIO_COUNT = 2
_PCT_SCALE = 100.0
_RATIO_EPSILON = 1e-9
_ROUND_DECIMALS = 4
_ROUND_COVERAGE_DECIMALS = 6
_BACKOFF_BASE_S = 0.5

BatchFetcher = Callable[[list[str], int, str], Awaitable[Mapping[str, Any]]]
SingleAcntFetcher = Callable[[str, int, str, str], Awaitable[Mapping[str, Any]]]
TotqyFetcher = Callable[[str, int, str], Awaitable[Mapping[str, Any]]]


@dataclass(frozen=True, slots=True)
class _H005SeedBundle:
    """PostgreSQL ``dart`` 스키마와 가격 캐시에서 구축한 H-005 시드·이벤트·BS 백업 묶음."""

    seed_codes: list[str]
    corp_by_stock: dict[str, str]
    events: list[FilingEventKey]
    annual_bs_backups: list[QmjPitRecord]


def _atomic_write_bytes(path: Path, raw_bytes: bytes) -> None:
    """임시 파일 경유 원자적 교체로 바이트 데이터를 저장한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp")
    try:
        tmp_path.write_bytes(raw_bytes)
        tmp_path.replace(path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _atomic_write_json(path: Path, payload: object, *, indent: int = 2) -> str:
    """JSON 직렬화 후 원자적으로 저장하고 SHA-256 다이제스트를 반환한다."""
    raw_bytes = (
        json.dumps(payload, ensure_ascii=False, indent=indent, allow_nan=False) + "\n"
    ).encode("utf-8")
    digest = hashlib.sha256(raw_bytes).hexdigest()
    _atomic_write_bytes(path, raw_bytes)
    return digest


def _parse_date_value(raw: object) -> date:
    """DB 또는 JSON 날짜 값을 ``date`` 객체로 정규화한다."""
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    return date.fromisoformat(str(raw).strip()[:10])


def _parse_yyyymmdd(raw: object) -> date | None:
    """8자리 ``YYYYMMDD`` 토큰을 ``date``로 변환하며 유효하지 않으면 None을 반환한다."""
    token = str(raw or "").strip()
    if len(token) != _DATE_TOKEN_LEN or not token.isdigit():
        return None
    try:
        return date(int(token[:4]), int(token[4:6]), int(token[6:8]))
    except ValueError:
        return None


def _parse_positive_price(raw: object) -> float | None:
    """가격 문자열/숫자를 유한 양수 실수로 파싱한다."""
    if raw is None or isinstance(raw, bool):
        return None
    text = str(raw).strip().replace(",", "").replace(" ", "")
    if not text:
        return None
    try:
        val = float(text)
    except ValueError:
        return None
    if not math.isfinite(val) or val <= 0.0:
        return None
    return val


def _get_positive_close_map(df: pd.DataFrame | None) -> dict[date, float]:
    """일봉 DataFrame에서 양수 종가 맵(``date -> close``)을 추출한다."""
    if df is None or df.empty or "close" not in df.columns:
        return {}
    norm = normalize_datetime_frame_index(df)
    if norm.empty:
        return {}
    closes = pd.to_numeric(norm["close"], errors="coerce").astype(float)
    out: dict[date, float] = {}
    for ts, val in zip(norm.index, closes.to_numpy(dtype=float), strict=True):
        if math.isfinite(val) and val > 0.0:
            out[pd.Timestamp(ts).date()] = float(val)
    return out


def _compute_adtv20_map(df: pd.DataFrame) -> dict[date, float]:
    """일봉 DataFrame에서 20거래일 평균 거래대금(``ADTV20``) 맵을 계산한다."""
    if df.empty or "close" not in df.columns or "volume" not in df.columns:
        return {}
    norm = normalize_datetime_frame_index(df)
    if norm.empty:
        return {}
    closes = pd.to_numeric(norm["close"], errors="coerce").astype(float)
    vols = pd.to_numeric(norm["volume"], errors="coerce").astype(float)
    valid = np.isfinite(closes) & (closes > 0.0) & np.isfinite(vols) & (vols >= 0.0)
    turnover = (closes * vols).where(valid)
    adtv20 = turnover.rolling(_ADTV20_WINDOW, min_periods=_ADTV20_WINDOW).mean()
    out: dict[date, float] = {}
    for ts, val in zip(norm.index, adtv20.to_numpy(dtype=float), strict=True):
        if math.isfinite(val):
            out[pd.Timestamp(ts).date()] = float(val)
    return out


def _resolve_calendar_days(
    market_file: Path | None,
    prices: Mapping[str, pd.DataFrame],
    start: date,
    end: date,
) -> list[date]:
    """시장 벤치마크 ETF 또는 주식 캐시에서 ``[start, end]`` 거래일 목록을 구한다."""
    if market_file is not None and market_file.exists():
        market_df = pd.read_pickle(market_file)
        if isinstance(market_df, pd.DataFrame) and not market_df.empty:
            norm = normalize_datetime_frame_index(market_df)
            days = sorted(
                {
                    pd.Timestamp(ts).date()
                    for ts in norm.index
                    if start <= pd.Timestamp(ts).date() <= end
                }
            )
            if days:
                return days
    return [day for day in trading_days(dict(prices)) if start <= day <= end]


def select_h005_seed_codes(  # noqa: PLR0913 — H-005 시드 선정 인자 계약
    *,
    annual_equity_by_year: Mapping[int, Mapping[str, float]],
    prices: Mapping[str, pd.DataFrame],
    rebalance_days: Sequence[date],
    common_codes: AbstractSet[str],
    corp_codes: AbstractSet[str] | None = None,
    eq_top_n: int = DEFAULT_EQ_TOP_N,
    adtv_top_n: int = DEFAULT_ADTV_TOP_N,
    min_adtv_quarters: int = DEFAULT_MIN_ADTV_QUARTERS,
    min_adtv20: float = DEFAULT_MIN_ADTV20,
) -> list[str]:
    """연간 자본총계 상위 ``eq_top_n``과 분기 ADTV20 상위 ``adtv_top_n`` 합집합 시드를 산출한다."""
    eq_top_set: set[str] = set()
    eq_limit = max(0, eq_top_n)
    for code_map in annual_equity_by_year.values():
        filtered = [(float(eq), code) for code, eq in code_map.items() if code in common_codes]
        filtered.sort(key=lambda item: (-item[0], item[1]))
        eq_top_set.update(code for _, code in filtered[:eq_limit])

    adtv20_by_code = {
        code: _compute_adtv20_map(df) for code, df in prices.items() if code in common_codes
    }
    appearances: dict[str, int] = {}
    adtv_limit = max(0, adtv_top_n)
    for day in sorted(set(rebalance_days)):
        day_candidates = [
            (adtv, code)
            for code, adtv_map in adtv20_by_code.items()
            if (adtv := adtv_map.get(day)) is not None and adtv >= min_adtv20
        ]
        day_candidates.sort(key=lambda item: (-item[0], item[1]))
        for _, code in day_candidates[:adtv_limit]:
            appearances[code] = appearances.get(code, 0) + 1

    adtv_hi_set = {
        code for code, count in appearances.items() if count >= max(1, min_adtv_quarters)
    }
    union_set = (eq_top_set | adtv_hi_set) & set(common_codes)
    if corp_codes is not None:
        union_set &= set(corp_codes)
    return sorted(union_set)


async def _load_h005_seed_from_db(  # noqa: PLR0913 — Task 2 DB 시드 로딩 계약
    db_url: str,
    common_codes: AbstractSet[str],
    prices: Mapping[str, pd.DataFrame],
    rebalance_days: Sequence[date],
    *,
    start_year: int = DEFAULT_START_YEAR,
    end_year: int = DEFAULT_END_YEAR,
    as_of: date,
    eq_top_n: int = DEFAULT_EQ_TOP_N,
    adtv_top_n: int = DEFAULT_ADTV_TOP_N,
    min_adtv_quarters: int = DEFAULT_MIN_ADTV_QUARTERS,
) -> _H005SeedBundle:
    """PostgreSQL ``dart`` 스키마에서 H-005 시드 종목·공시 이벤트·인과 BS 백업을 적재한다."""
    eng = create_async_engine(normalize_async_db_url(db_url))
    q_start = max(_FIRST_QUARTERLY_YEAR, start_year)
    annual_params = {"y0": start_year, "y1": end_year, "as_of": as_of}
    event_params = {"y0": start_year, "q_start": q_start, "y1": end_year, "as_of": as_of}
    try:
        async with eng.connect() as conn:
            corp_rows = (
                await conn.execute(
                    sa.text(
                        "SELECT stock_code, corp_code FROM dart.corp_code "
                        "WHERE stock_code IS NOT NULL"
                    )
                )
            ).fetchall()
            annual_rows = (
                await conn.execute(
                    sa.text(
                        "SELECT f.bsns_year, f.stock_code, f.fs_div, f.rcept_no, f.rcept_dt, "
                        "       m.operating_income, m.equity, m.liabilities, m.debt_ratio "
                        "FROM dart.filing f "
                        "JOIN dart.pit_metric m ON m.filing_id = f.filing_id "
                        "WHERE f.reprt_code = '11011' "
                        "  AND f.bsns_year BETWEEN :y0 AND :y1 "
                        "  AND f.rcept_dt <= :as_of "
                        "  AND m.equity > 0 "
                        "  AND f.stock_code IS NOT NULL "
                        "ORDER BY f.rcept_dt ASC, f.rcept_no ASC"
                    ),
                    annual_params,
                )
            ).fetchall()
            event_rows = (
                await conn.execute(
                    sa.text(
                        "SELECT DISTINCT stock_code, bsns_year, reprt_code "
                        "FROM dart.filing_event "
                        "WHERE ( "
                        "    (bsns_year = 2015 AND :y0 <= 2015 AND reprt_code = '11011') "
                        "    OR (bsns_year BETWEEN :q_start AND :y1 "
                        "        AND reprt_code IN ('11011', '11012', '11013', '11014')) "
                        ") "
                        "  AND rcept_dt <= :as_of "
                        "  AND stock_code IS NOT NULL"
                    ),
                    event_params,
                )
            ).fetchall()
    finally:
        await eng.dispose()

    corp_by_stock = {str(sc).strip(): str(cc).strip() for sc, cc in corp_rows if sc and cc}
    by_year_eq_fs: dict[int, dict[str, tuple[float, str]]] = {}
    backups_by_key: dict[tuple[str, int, str], QmjPitRecord] = {}
    for yr, sc, fs_div, rcept_no, rcept_dt, oi, eq, liab, dr in annual_rows:
        code = str(sc).strip()
        if code not in common_codes:
            continue
        fs = str(fs_div).strip()
        year_int = int(yr)
        eq_val = float(eq) if eq is not None else None
        liab_val = float(liab) if liab is not None else None
        if eq_val is not None:
            prev_eq = by_year_eq_fs.setdefault(year_int, {}).get(code)
            if prev_eq is None or fs == "CFS" or prev_eq[1] != "CFS":
                by_year_eq_fs[year_int][code] = (eq_val, fs)

        assets_val = (eq_val + liab_val) if (eq_val is not None and liab_val is not None) else None
        debt_val: float | None = float(dr) if dr is not None else None
        if debt_val is None and eq_val is not None and eq_val > 0.0 and liab_val is not None:
            debt_val = (liab_val / eq_val) * _PCT_SCALE

        backups_by_key[(code, year_int, fs)] = QmjPitRecord(
            code=code,
            bsns_year=year_int,
            reprt_code="11011",
            fs_div=fs,
            rcept_no=str(rcept_no).strip(),
            available_date=_parse_date_value(rcept_dt),
            assets=assets_val,
            liabilities=liab_val,
            equity=eq_val,
            debt_ratio=debt_val,
            revenue=None,
            revenue_prev=None,
            revenue_add=None,
            revenue_prev_add=None,
            operating_income=float(oi) if oi is not None else None,
            operating_income_prev=None,
            operating_income_add=None,
            operating_income_prev_add=None,
            net_income=None,
            net_income_prev=None,
            net_income_add=None,
            net_income_prev_add=None,
        )

    annual_equity_by_year = {
        yr: {code: val for code, (val, _) in cmap.items()} for yr, cmap in by_year_eq_fs.items()
    }
    seed_codes = select_h005_seed_codes(
        annual_equity_by_year=annual_equity_by_year,
        prices=prices,
        rebalance_days=rebalance_days,
        common_codes=common_codes,
        corp_codes=set(corp_by_stock),
        eq_top_n=eq_top_n,
        adtv_top_n=adtv_top_n,
        min_adtv_quarters=min_adtv_quarters,
    )
    seed_set = set(seed_codes)
    events = sorted(
        {
            FilingEventKey(str(sc).strip(), int(yr), str(rc).strip())
            for sc, yr, rc in event_rows
            if str(sc).strip() in seed_set
        },
        key=lambda ev: (ev.stock_code, ev.bsns_year, PERIOD_ORDER.get(ev.reprt_code, 0)),
    )
    return _H005SeedBundle(
        seed_codes=seed_codes,
        corp_by_stock=corp_by_stock,
        events=events,
        annual_bs_backups=list(backups_by_key.values()),
    )


def _qmj_completeness(rec: QmjPitRecord) -> int:
    """동일 접수번호 충돌 시 누락이 적은 완전한 QMJ 레코드를 우선하기 위한 필드 수."""
    fields = (rec.assets, rec.equity, rec.operating_income, rec.net_income, rec.revenue)
    return sum(val is not None for val in fields)


def dedupe_qmj_records(records: Sequence[QmjPitRecord]) -> list[QmjPitRecord]:
    """`(code, bsns_year, reprt_code, fs_div)` 기준 최신 공시 1건을 남기고 결정적 정렬한다."""
    by_key: dict[tuple[str, int, str, str], QmjPitRecord] = {}
    for rec in records:
        key = (rec.code, rec.bsns_year, rec.reprt_code, rec.fs_div)
        prev = by_key.get(key)
        if prev is None or (
            rec.available_date,
            rec.rcept_no,
            _qmj_completeness(rec),
        ) > (
            prev.available_date,
            prev.rcept_no,
            _qmj_completeness(prev),
        ):
            by_key[key] = rec
    return sorted(
        by_key.values(),
        key=lambda r: (
            r.code,
            r.bsns_year,
            PERIOD_ORDER.get(r.reprt_code, 0),
            r.fs_div,
            r.available_date,
            r.rcept_no,
        ),
    )


def _latest_non_none(
    causal_prevs: Sequence[QmjPitRecord],
    attr: str,
) -> float | None:
    """인과적 직전 공시 목록에서 지정 필드의 최신 유효 실수를 반환한다."""
    for prev in reversed(causal_prevs):
        val = getattr(prev, attr)
        if val is not None:
            return float(val)
    return None


def _apply_causal_prev_fields(
    rec: QmjPitRecord,
    causal_prevs: Sequence[QmjPitRecord],
) -> QmjPitRecord:
    """단일 연간 QMJ 레코드의 빈 전기 항목을 인과적 직전 연도 공시로 채운다."""
    oi_prev = (
        rec.operating_income_prev
        if rec.operating_income_prev is not None
        else _latest_non_none(causal_prevs, "operating_income")
    )
    ni_prev = (
        rec.net_income_prev
        if rec.net_income_prev is not None
        else _latest_non_none(causal_prevs, "net_income")
    )
    rev_prev = (
        rec.revenue_prev
        if rec.revenue_prev is not None
        else _latest_non_none(causal_prevs, "revenue")
    )
    if (
        oi_prev == rec.operating_income_prev
        and ni_prev == rec.net_income_prev
        and rev_prev == rec.revenue_prev
    ):
        return rec
    return QmjPitRecord(
        code=rec.code,
        bsns_year=rec.bsns_year,
        reprt_code=rec.reprt_code,
        fs_div=rec.fs_div,
        rcept_no=rec.rcept_no,
        available_date=rec.available_date,
        assets=rec.assets,
        liabilities=rec.liabilities,
        equity=rec.equity,
        debt_ratio=rec.debt_ratio,
        revenue=rec.revenue,
        revenue_prev=rev_prev,
        revenue_add=rec.revenue_add,
        revenue_prev_add=rec.revenue_prev_add,
        operating_income=rec.operating_income,
        operating_income_prev=oi_prev,
        operating_income_add=rec.operating_income_add,
        operating_income_prev_add=rec.operating_income_prev_add,
        net_income=rec.net_income,
        net_income_prev=ni_prev,
        net_income_add=rec.net_income_add,
        net_income_prev_add=rec.net_income_prev_add,
        currency=rec.currency,
    )


def enrich_qmj_annual_prev_causal(records: Sequence[QmjPitRecord]) -> list[QmjPitRecord]:
    """``11011`` 연간 레코드의 빈 전기 항목을 인과적 직전 연도 ``11011`` 공시로 보강한다."""
    annual_by_key: dict[tuple[str, int, str], list[QmjPitRecord]] = {}
    for rec in records:
        if rec.reprt_code == "11011":
            annual_by_key.setdefault((rec.code, rec.bsns_year, rec.fs_div), []).append(rec)
    for items in annual_by_key.values():
        items.sort(key=lambda r: (r.available_date, r.rcept_no))

    updated: list[QmjPitRecord] = []
    for rec in records:
        if rec.reprt_code != "11011" or None not in (
            rec.operating_income_prev,
            rec.net_income_prev,
            rec.revenue_prev,
        ):
            updated.append(rec)
            continue
        causal_prevs = [
            prev
            for prev in annual_by_key.get((rec.code, rec.bsns_year - 1, rec.fs_div), ())
            if prev.available_date <= rec.available_date
        ]
        updated.append(_apply_causal_prev_fields(rec, causal_prevs) if causal_prevs else rec)
    return updated


async def collect_qmj_batches(
    *,
    corp_codes: Sequence[str],
    years: Sequence[int],
    reprt_codes: Sequence[str],
    as_of: date,
    fetch_batch: BatchFetcher,
) -> list[QmjPitRecord]:
    """``fnlttMultiAcnt`` 100개사 배치 순회로 QMJ 레코드를 수집하고 ``as_of``로 절단한다."""
    chunks = _chunk_list(list(dict.fromkeys(corp_codes)), MAX_MULTI_ACNT_CORPS)
    collected: list[QmjPitRecord] = []
    for year in years:
        for reprt_code in reprt_codes:
            for chunk in chunks:
                payload = await fetch_batch(chunk, year, reprt_code)
                status = str(payload.get("status", "")).strip()
                if status == "020":
                    raise DartQuotaApiError("020", "OpenDART daily quota exceeded")
                if status == "013":
                    continue
                if status and status != "000":
                    raise DartApiError(status, str(payload.get("message", "OpenDART API error")))
                rows = payload.get("list") or []
                if isinstance(rows, Sequence):
                    enriched_rows = [
                        {
                            **row,
                            "bsns_year": str(row.get("bsns_year") or "").strip() or year,
                            "reprt_code": str(row.get("reprt_code") or "").strip() or reprt_code,
                        }
                        for row in rows
                        if isinstance(row, Mapping)
                    ]
                    for rec in parse_qmj_multi_acnt_rows(enriched_rows):
                        if rec.available_date <= as_of:
                            collected.append(rec)
    return dedupe_qmj_records(collected)


def _is_valid_qmj_record(rec: QmjPitRecord, as_of: date) -> bool:
    """커버리지 기준 핵심 QMJ 4개 항목이 ``as_of`` 이전에 모두 존재하는지 검사한다."""
    return (
        rec.available_date <= as_of
        and rec.assets is not None
        and rec.equity is not None
        and rec.operating_income is not None
        and rec.net_income is not None
    )


def compute_dart_qmj_coverage(
    records: Sequence[QmjPitRecord],
    events: Sequence[FilingEventKey],
    *,
    target_codes: AbstractSet[str],
    as_of: date,
) -> float:
    """대상 종목 공시 이벤트 대비 유효 QMJ 재무(자산·자본·영업이익·순이익) 보유율을 계산한다."""
    target_events = {
        (ev.stock_code, ev.bsns_year, ev.reprt_code)
        for ev in events
        if ev.stock_code in target_codes
    }
    if not target_events:
        return 0.0
    valid_keys = {
        (rec.code, rec.bsns_year, rec.reprt_code)
        for rec in records
        if _is_valid_qmj_record(rec, as_of)
    }
    return len(target_events & valid_keys) / len(target_events)


def _event_token(code: str, year: int, reprt_code: str) -> str:
    """체크포인트 직렬화용 공시 이벤트 문자열 키를 만든다."""
    return f"{code}|{year}|{reprt_code}"


def _parse_event_token(token: str) -> tuple[str, int, str] | None:
    """체크포인트 이벤트 문자열 키를 `(code, year, reprt_code)`로 복원한다."""
    parts = token.split("|")
    if len(parts) != 3:  # noqa: PLR2004 — code|year|reprt_code 3토큰 고정 형식
        return None
    try:
        return (parts[0].strip(), int(parts[1]), parts[2].strip())
    except ValueError:
        return None


def _load_qmj_fallback_checkpoint(
    checkpoint_path: Path,
    as_of: date,
) -> tuple[set[tuple[str, int, str]], list[QmjPitRecord]]:
    """단건 QMJ 폴백 체크포인트에서 완료 키와 기수집 레코드를 복원한다."""
    if not checkpoint_path.exists():
        return set(), []
    payload = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        return set(), []
    completed: set[tuple[str, int, str]] = set()
    for raw_key in payload.get("completed_keys", []):
        if isinstance(raw_key, str):
            parsed_key = _parse_event_token(raw_key)
            if parsed_key is not None:
                completed.add(parsed_key)
    restored: list[QmjPitRecord] = []
    for item in payload.get("records", []):
        if isinstance(item, Mapping):
            rec = QmjPitRecord.from_dict(item)
            if rec.available_date <= as_of:
                restored.append(rec)
    return completed, restored


def _save_qmj_fallback_checkpoint(
    checkpoint_path: Path,
    completed: AbstractSet[tuple[str, int, str]],
    records: Sequence[QmjPitRecord],
) -> None:
    """단건 QMJ 폴백 진행 상태를 원자적으로 체크포인트에 저장한다."""
    deduped = dedupe_qmj_records(records)
    payload = {
        "completed_keys": sorted(_event_token(c, y, rc) for c, y, rc in completed),
        "records": [rec.to_dict() for rec in deduped],
    }
    _atomic_write_json(checkpoint_path, payload)


@dataclass(slots=True)
class _QmjFallbackRunner:
    """``fnlttSinglAcntAll`` 단건 QMJ 폴백·체크포인트 상태를 관리하는 내부 실행기."""

    corp_by_stock: Mapping[str, str]
    as_of: date
    checkpoint_path: Path
    fetch_single: SingleAcntFetcher
    max_calls: int
    checkpoint_interval: int
    concurrency: int
    completed: set[tuple[str, int, str]]
    extra_records: list[QmjPitRecord]
    calls_used: int = 0
    calls_since_save: int = 0
    dirty: bool = False

    async def _fetch_one(
        self,
        item: FilingEventKey,
        sem: asyncio.Semaphore,
        lock: asyncio.Lock,
    ) -> None:
        corp_code = self.corp_by_stock[item.stock_code]
        async with sem:
            for fs_div in ("CFS", "OFS"):
                async with lock:
                    if self.calls_used >= self.max_calls:
                        return
                    self.calls_used += 1
                    self.calls_since_save += 1
                payload = await self.fetch_single(
                    corp_code, item.bsns_year, item.reprt_code, fs_div
                )
                status = str(payload.get("status", "")).strip()
                if status == "020":
                    raise DartQuotaApiError("020", "OpenDART daily quota exceeded")
                if status in {"", "013"}:
                    continue
                if status != "000":
                    raise DartApiError(status, str(payload.get("message", "OpenDART API error")))
                rows = payload.get("list") or []
                if not isinstance(rows, Sequence):
                    continue
                enriched = [
                    {
                        **row,
                        "stock_code": item.stock_code,
                        "bsns_year": str(row.get("bsns_year") or "").strip() or item.bsns_year,
                        "reprt_code": str(row.get("reprt_code") or "").strip() or item.reprt_code,
                        "fs_div": str(row.get("fs_div") or "").strip() or fs_div,
                    }
                    for row in rows
                    if isinstance(row, Mapping)
                ]
                parsed = [
                    r for r in parse_qmj_multi_acnt_rows(enriched) if r.available_date <= self.as_of
                ]
                if parsed:
                    async with lock:
                        self.extra_records.extend(parsed)
                        self.dirty = True
                    if any(_is_valid_qmj_record(r, self.as_of) for r in parsed):
                        break
            async with lock:
                self.completed.add((item.stock_code, item.bsns_year, item.reprt_code))
                self.dirty = True

    async def run(self, pending: Sequence[FilingEventKey]) -> None:
        """누락 이벤트를 병렬 상한 내에서 조회하고 주기적으로 체크포인트를 저장한다."""
        sem = asyncio.Semaphore(max(1, self.concurrency))
        lock = asyncio.Lock()
        batch_size = max(1, self.concurrency)
        for idx in range(0, len(pending), batch_size):
            if self.calls_used >= self.max_calls:
                break
            batch = pending[idx : idx + batch_size]
            results = await asyncio.gather(
                *(self._fetch_one(item, sem, lock) for item in batch),
                return_exceptions=True,
            )
            for res in results:
                if isinstance(res, BaseException):
                    raise res
            if self.calls_since_save >= self.checkpoint_interval:
                self.flush()

    def flush(self) -> None:
        """변경 사항이 있을 때 단건 QMJ 체크포인트를 원자 저장한다."""
        if self.dirty or self.calls_since_save > 0:
            _save_qmj_fallback_checkpoint(self.checkpoint_path, self.completed, self.extra_records)
            self.calls_since_save = 0
            self.dirty = False


async def _fallback_qmj_single_accounts(  # noqa: PLR0913 — 단건 QMJ 폴백·체크포인트 계약
    *,
    missing_keys: Sequence[FilingEventKey],
    corp_by_stock: Mapping[str, str],
    as_of: date,
    checkpoint_path: Path,
    fetch_single: SingleAcntFetcher,
    max_calls: int = _MAX_QMJ_FALLBACK_CALLS,
    checkpoint_interval: int = _QMJ_FALLBACK_CHECKPOINT_INTERVAL,
    concurrency: int = 1,
) -> list[QmjPitRecord]:
    """누락 QMJ 이벤트를 ``fnlttSinglAcntAll``(CFS->OFS)로 보충하며 체크포인트 재개를 지원한다."""
    completed, extra_records = _load_qmj_fallback_checkpoint(checkpoint_path, as_of)
    pending = [
        item
        for item in missing_keys
        if (item.stock_code, item.bsns_year, item.reprt_code) not in completed
        and item.stock_code in corp_by_stock
    ]
    if not pending:
        return dedupe_qmj_records(extra_records)

    runner = _QmjFallbackRunner(
        corp_by_stock=corp_by_stock,
        as_of=as_of,
        checkpoint_path=checkpoint_path,
        fetch_single=fetch_single,
        max_calls=max_calls,
        checkpoint_interval=checkpoint_interval,
        concurrency=concurrency,
        completed=completed,
        extra_records=extra_records,
    )
    try:
        await runner.run(pending)
    finally:
        runner.flush()

    return dedupe_qmj_records(extra_records)


def save_qmj_export(
    records: Sequence[QmjPitRecord],
    *,
    out_path: Path,
    as_of: date,
    coverage: float,
    min_coverage: float = DEFAULT_MIN_QMJ_COVERAGE,
) -> tuple[str, Path]:
    """QMJ 커버리지를 검증한 뒤 QMJ PIT JSON과 매니페스트를 원자적으로 저장한다."""
    if coverage < min_coverage:
        raise SystemExit(f"DART QMJ coverage {coverage:.4f} below {min_coverage:.2f}")
    ordered = dedupe_qmj_records(records)
    digest = _atomic_write_json(out_path, [rec.to_dict() for rec in ordered])
    manifest_path = out_path.with_suffix(".manifest.json")
    manifest = {
        "schema_version": "1",
        "source": "opendart_fnlttMultiAcnt_qmj",
        "as_of": as_of.isoformat(),
        "record_count": len(ordered),
        "code_count": len({rec.code for rec in ordered}),
        "coverage": round(coverage, _ROUND_COVERAGE_DECIMALS),
        "sha256": digest,
    }
    _atomic_write_json(manifest_path, manifest)
    return digest, manifest_path


async def _request_h005_opendart_json(
    client: httpx.AsyncClient,
    endpoint: str,
    params: Mapping[str, Any],
    *,
    max_retries: int = _DART_MAX_HTTP_RETRIES,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> dict[str, Any]:
    """OpenDART JSON 요청을 지수 백오프로 재시도하며 소진 시 ``DartApiError``를 던진다."""
    url = f"{OPENDART_BASE_URL}/{endpoint}"
    attempts = max(1, max_retries)
    for attempt in range(attempts):
        try:
            resp = await client.get(url, params=params, timeout=_DART_TIMEOUT_S)
            if resp.status_code == _HTTP_TOO_MANY_REQUESTS:
                raise DartRateLimitError()
            if resp.status_code >= _HTTP_SERVER_ERR_MIN:
                if hasattr(resp, "request"):
                    raise httpx.HTTPStatusError(
                        f"HTTP {resp.status_code}",
                        request=resp.request,
                        response=resp,
                    )
                raise httpx.HTTPError(f"HTTP {resp.status_code}")
            raw = resp.json()
            if not isinstance(raw, Mapping):
                raise ValueError("OpenDART response is not a JSON object")
            payload = dict(raw)
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning(
                "OpenDART 요청 일시 오류 endpoint=%s attempt=%d type=%s",
                endpoint,
                attempt + 1,
                type(exc).__name__,
            )
            if attempt + 1 < attempts:
                delay = min(_DART_MAX_BACKOFF_S, _DART_BACKOFF_BASE_S * (2**attempt))
                await sleep_fn(delay)
                continue
            raise DartApiError("HTTP", "OpenDART HTTP retry exhausted") from None

        if str(payload.get("status", "")).strip() == "020":
            raise DartQuotaApiError("020", "OpenDART daily quota exceeded")
        return payload

    raise DartApiError("HTTP", "OpenDART HTTP retry exhausted")


async def _load_or_collect_qmj_batches(  # noqa: PLR0913 — 배치 캐시 지문·수집 계약
    *,
    cache_path: Path,
    corp_codes: Sequence[str],
    start_year: int,
    end_year: int,
    as_of: date,
    fetch_batch: BatchFetcher,
) -> list[QmjPitRecord]:
    """지문이 일치하는 배치 캐시를 재사용하거나 ``fnlttMultiAcnt`` 배치를 수집해 캐시한다."""
    fingerprint: dict[str, object] = {
        "as_of": as_of.isoformat(),
        "start_year": start_year,
        "end_year": end_year,
        "corp_codes_sha256": hashlib.sha256(
            ",".join(sorted(set(corp_codes))).encode("utf-8")
        ).hexdigest(),
    }
    if cache_path.exists():
        try:
            cached_raw = json.loads(cache_path.read_text(encoding="utf-8"))
            if (
                isinstance(cached_raw, Mapping)
                and all(cached_raw.get(k) == v for k, v in fingerprint.items())
                and isinstance(cached_raw.get("records"), list)
                and all(isinstance(item, Mapping) for item in cached_raw["records"])
            ):
                restored = [QmjPitRecord.from_dict(item) for item in cached_raw["records"]]
                return dedupe_qmj_records([r for r in restored if r.available_date <= as_of])
        except (OSError, ValueError, TypeError, KeyError) as exc:
            logger.warning(
                "QMJ 배치 캐시 적재 실패로 재수집합니다 path=%s type=%s",
                cache_path.name,
                type(exc).__name__,
            )

    recs: list[QmjPitRecord] = []
    if start_year < _FIRST_QUARTERLY_YEAR <= end_year + 1:
        recs.extend(
            await collect_qmj_batches(
                corp_codes=corp_codes,
                years=[_FIRST_QUARTERLY_YEAR - 1],
                reprt_codes=("11011",),
                as_of=as_of,
                fetch_batch=fetch_batch,
            )
        )
    q_years = list(range(max(_FIRST_QUARTERLY_YEAR, start_year), end_year + 1))
    if q_years:
        recs.extend(
            await collect_qmj_batches(
                corp_codes=corp_codes,
                years=q_years,
                reprt_codes=REPRT_CODES_ALL,
                as_of=as_of,
                fetch_batch=fetch_batch,
            )
        )
    deduped = dedupe_qmj_records(recs)
    _atomic_write_json(
        cache_path,
        {**fingerprint, "records": [r.to_dict() for r in deduped]},
    )
    return deduped


async def _run_qmj_stage(args: argparse.Namespace, as_of: date) -> dict[str, object]:
    """Step 0-A1: OpenDART ``fnlttMultiAcnt``·단건 보충으로 QMJ 재무 PIT를 저장한다."""
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    db_url = os.environ.get("DART_DB_URL") or os.environ.get("DB_URL") or ""
    if not db_url:
        raise SystemExit("DART_DB_URL or DB_URL is required for Step 0-A1")

    prices = _load_common_stock_prices(Path(args.stock_data))
    common_codes = set(prices)
    start_dt = date.fromisoformat(args.start)
    cal_days = _resolve_calendar_days(Path(args.market_file), prices, start_dt, as_of)
    rebal_days = resolve_quarterly_rebalance_dates(cal_days)
    seed = await _load_h005_seed_from_db(
        db_url,
        common_codes,
        prices,
        rebal_days,
        start_year=args.start_year,
        end_year=args.end_year,
        as_of=as_of,
        eq_top_n=args.eq_top_n,
        adtv_top_n=args.adtv_top_n,
        min_adtv_quarters=args.min_adtv_quarters,
    )
    if args.dry_run:
        return {
            "seed_codes": len(seed.seed_codes),
            "events": len(seed.events),
            "dry_run": True,
        }

    api_key = require_dart_api_key()
    corp_codes = [seed.corp_by_stock[c] for c in seed.seed_codes]
    sem = asyncio.Semaphore(_DART_CONCURRENCY)

    async with httpx.AsyncClient(limits=httpx.Limits(max_keepalive_connections=0)) as client:
        limiter = AsyncRateLimiter(
            rate_per_sec=_DART_RATE_PER_SEC,
            jitter_max=_DART_JITTER_MAX_S,
        )

        async def _fetch_batch(chunk: list[str], yr: int, rc: str) -> dict[str, Any]:
            async with sem:
                await limiter.wait()
                return await _request_h005_opendart_json(
                    client,
                    "fnlttMultiAcnt.json",
                    {
                        "crtfc_key": api_key,
                        "corp_code": ",".join(chunk),
                        "bsns_year": yr,
                        "reprt_code": rc,
                    },
                )

        async def _fetch_single(corp_code: str, yr: int, rc: str, fs_div: str) -> dict[str, Any]:
            await limiter.wait()
            return await _request_h005_opendart_json(
                client,
                "fnlttSinglAcntAll.json",
                {
                    "crtfc_key": api_key,
                    "corp_code": corp_code,
                    "bsns_year": yr,
                    "reprt_code": rc,
                    "fs_div": fs_div,
                },
            )

        batch_cache_path = Path(args.out_qmj).with_name(".h005_qmj_batch_cache.json")
        recs = await _load_or_collect_qmj_batches(
            cache_path=batch_cache_path,
            corp_codes=corp_codes,
            start_year=args.start_year,
            end_year=args.end_year,
            as_of=as_of,
            fetch_batch=_fetch_batch,
        )

        valid_multi_keys = {
            (r.code, r.bsns_year, r.reprt_code, r.fs_div)
            for r in recs
            if _is_valid_qmj_record(r, as_of)
        }
        merged = list(recs)
        for bak in seed.annual_bs_backups:
            if (bak.code, bak.bsns_year, bak.reprt_code, bak.fs_div) not in valid_multi_keys:
                merged.append(bak)
        merged = enrich_qmj_annual_prev_causal(dedupe_qmj_records(merged))

        have_valid = {
            (r.code, r.bsns_year, r.reprt_code) for r in merged if _is_valid_qmj_record(r, as_of)
        }
        missing_ev = [
            ev
            for ev in seed.events
            if (ev.stock_code, ev.bsns_year, ev.reprt_code) not in have_valid
        ]
        if missing_ev:
            logger.info("Step 0-A1 단건 QMJ 보충 대상=%d", len(missing_ev))
            checkpoint_path = Path(args.out_qmj).with_name(".h005_qmj_fallback_cache.json")
            extra = await _fallback_qmj_single_accounts(
                missing_keys=missing_ev,
                corp_by_stock=seed.corp_by_stock,
                as_of=as_of,
                checkpoint_path=checkpoint_path,
                fetch_single=_fetch_single,
                max_calls=_MAX_QMJ_FALLBACK_CALLS,
                checkpoint_interval=_QMJ_FALLBACK_CHECKPOINT_INTERVAL,
                concurrency=_DART_CONCURRENCY,
            )
            merged = enrich_qmj_annual_prev_causal(dedupe_qmj_records(merged + extra))

    coverage = compute_dart_qmj_coverage(
        merged,
        seed.events,
        target_codes=set(seed.seed_codes),
        as_of=as_of,
    )
    digest, manifest_path = save_qmj_export(
        merged,
        out_path=Path(args.out_qmj),
        as_of=as_of,
        coverage=coverage,
        min_coverage=DEFAULT_MIN_QMJ_COVERAGE,
    )
    return {
        "seed_codes": len(seed.seed_codes),
        "events": len(seed.events),
        "record_count": len(merged),
        "coverage": round(coverage, _ROUND_DECIMALS),
        "out_qmj": str(args.out_qmj),
        "manifest_path": str(manifest_path),
        "sha256": digest,
    }


def resolve_unadjusted_rebalance_closes(
    adj_df: pd.DataFrame,
    monthly_rows: Sequence[Mapping[str, Any]],
    daily_rows_by_month: Mapping[str, Sequence[Mapping[str, Any]]],
    rebalance_days: Sequence[date],
) -> tuple[dict[date, float], set[str]]:
    """월별 원주가 비율로 안정 월을 복원하고 비율 변동 월만 일별 조회 대상으로 표시한다."""
    adj_close_by_day = _get_positive_close_map(adj_df)

    month_latest: dict[str, tuple[date, float]] = {}
    for row in monthly_rows:
        obs_day = _parse_yyyymmdd(row.get("stck_bsop_date"))
        unadj_px = _parse_positive_price(row.get("stck_clpr"))
        if obs_day is None or unadj_px is None:
            continue
        adj_px = adj_close_by_day.get(obs_day)
        if adj_px is None or adj_px <= 0.0:
            continue
        ym = obs_day.strftime("%Y%m")
        prev_obs = month_latest.get(ym)
        if prev_obs is None or obs_day > prev_obs[0]:
            month_latest[ym] = (obs_day, unadj_px / adj_px)

    month_ratio = {ym: ratio for ym, (_, ratio) in month_latest.items()}

    daily_by_month: dict[str, dict[date, float]] = {}
    for ym, rows in daily_rows_by_month.items():
        day_map = daily_by_month.setdefault(ym, {})
        for row in rows:
            obs_day = _parse_yyyymmdd(row.get("stck_bsop_date"))
            unadj_px = _parse_positive_price(row.get("stck_clpr"))
            if obs_day is not None and unadj_px is not None:
                day_map[obs_day] = unadj_px

    resolved_by_day: dict[date, float] = {}
    months_needing_daily: set[str] = set()
    for day in sorted(set(rebalance_days)):
        cur_ym = day.strftime("%Y%m")
        exact_daily = daily_by_month.get(cur_ym, {}).get(day)
        if exact_daily is not None:
            resolved_by_day[day] = exact_daily
            continue

        adj_px = adj_close_by_day.get(day)
        if adj_px is None or adj_px <= 0.0:
            continue

        prev_ym = (day.replace(day=1) - timedelta(days=1)).strftime("%Y%m")
        r_cur = month_ratio.get(cur_ym)
        r_prev = month_ratio.get(prev_ym)
        if (
            r_cur is not None
            and r_prev is not None
            and abs(r_cur - r_prev) / max(r_cur, _RATIO_EPSILON) <= SPLIT_RATIO_TOLERANCE
        ):
            resolved_by_day[day] = round(adj_px * r_cur, _ROUND_DECIMALS)
        else:
            months_needing_daily.add(cur_ym)

    return resolved_by_day, months_needing_daily


def has_unadjusted_split_risk(
    share_records: Sequence[ShareCountPitRecord],
    qmj_records: Sequence[QmjPitRecord] = (),
) -> bool:
    """보통주 주식수 시계열의 1.5배 이상 급변 여부를 검사해 액면분할·병합 위험을 차단한다."""
    del qmj_records
    if len(share_records) < _MIN_ADJ_SHARE_RATIO_COUNT:
        return False
    ordered = sorted(
        share_records,
        key=lambda r: (
            r.bsns_year,
            PERIOD_ORDER.get(r.reprt_code, 0),
            r.available_date,
            r.rcept_no,
        ),
    )
    for prev_rec, cur_rec in itertools.pairwise(ordered):
        r1 = prev_rec.common_shares
        r2 = cur_rec.common_shares
        if r1 <= 0.0 or r2 <= 0.0:
            return True
        if max(r2 / r1, r1 / r2) >= SHARES_CAPITAL_JUMP_THRESHOLD:
            return True
    return False


def _share_dedupe_key(rec: ShareCountPitRecord) -> tuple[str, int, str]:
    """주식총수 중복 제거 고유 키."""
    return (rec.code, rec.bsns_year, rec.reprt_code)


def _dedupe_share_records(records: Sequence[ShareCountPitRecord]) -> list[ShareCountPitRecord]:
    """`(code, bsns_year, reprt_code)` 기준 최신 접수본만 유지하고 결정적 정렬한다."""
    by_key: dict[tuple[str, int, str], ShareCountPitRecord] = {}
    for rec in records:
        key = _share_dedupe_key(rec)
        prev = by_key.get(key)
        if prev is None or (rec.available_date, rec.rcept_no) > (
            prev.available_date,
            prev.rcept_no,
        ):
            by_key[key] = rec
    return sorted(
        by_key.values(),
        key=lambda r: (
            r.code,
            r.bsns_year,
            PERIOD_ORDER.get(r.reprt_code, 0),
            r.available_date,
            r.rcept_no,
        ),
    )


def _load_share_checkpoint(
    checkpoint_path: Path,
    as_of: date,
) -> tuple[set[tuple[str, int, str]], dict[tuple[str, int, str], ShareCountPitRecord]]:
    """``stockTotqySttus`` 2패스 체크포인트에서 완료 키와 기수집 레코드를 복원한다."""
    if not checkpoint_path.exists():
        return set(), {}
    payload = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        return set(), {}
    completed: set[tuple[str, int, str]] = set()
    for raw_key in payload.get("completed_keys", []):
        if isinstance(raw_key, str):
            parsed = _parse_event_token(raw_key)
            if parsed is not None:
                completed.add(parsed)
    by_key: dict[tuple[str, int, str], ShareCountPitRecord] = {}
    for item in payload.get("records", []):
        if isinstance(item, Mapping):
            rec = ShareCountPitRecord.from_dict(item)
            if rec.available_date <= as_of:
                by_key[_share_dedupe_key(rec)] = rec
    return completed, by_key


def _save_share_checkpoint(
    checkpoint_path: Path,
    completed: AbstractSet[tuple[str, int, str]],
    records_by_key: Mapping[tuple[str, int, str], ShareCountPitRecord],
) -> None:
    """``stockTotqySttus`` 진행 상태를 원자적 JSON 체크포인트로 저장한다."""
    ordered = _dedupe_share_records(list(records_by_key.values()))
    payload = {
        "completed_keys": sorted(_event_token(c, y, rc) for c, y, rc in completed),
        "records": [rec.to_dict() for rec in ordered],
    }
    _atomic_write_json(checkpoint_path, payload)


@dataclass(slots=True)
class _SharePassRunner:
    """``stockTotqySttus`` 2패스 조회·체크포인트 상태를 관리하는 내부 실행기."""

    corp_by_stock: Mapping[str, str]
    as_of: date
    checkpoint_path: Path
    fetch_totqy: TotqyFetcher
    checkpoint_interval: int
    concurrency: int
    completed: set[tuple[str, int, str]]
    records_by_key: dict[tuple[str, int, str], ShareCountPitRecord]
    calls_since_save: int = 0
    dirty: bool = False

    async def _query_one(
        self,
        ev: FilingEventKey,
        sem: asyncio.Semaphore,
        lock: asyncio.Lock,
    ) -> None:
        corp_code = self.corp_by_stock.get(ev.stock_code)
        if not corp_code:
            return
        async with sem:
            payload = await self.fetch_totqy(corp_code, ev.bsns_year, ev.reprt_code)
        status = str(payload.get("status", "")).strip()
        if status == "020":
            raise DartQuotaApiError("020", "OpenDART daily quota exceeded")
        if status not in {"", "000", "013"}:
            raise DartApiError(status, str(payload.get("message", "OpenDART API error")))
        rows = payload.get("list") or []
        parsed_rows: list[ShareCountPitRecord] = []
        if status == "000" and isinstance(rows, Sequence):
            parsed_rows = [
                rec
                for rec in parse_stock_totqy_rows(
                    rows,
                    stock_code=ev.stock_code,
                    bsns_year=ev.bsns_year,
                    reprt_code=ev.reprt_code,
                )
                if rec.available_date <= self.as_of
            ]
        async with lock:
            for rec in parsed_rows:
                key = _share_dedupe_key(rec)
                prev = self.records_by_key.get(key)
                if prev is None or (rec.available_date, rec.rcept_no) > (
                    prev.available_date,
                    prev.rcept_no,
                ):
                    self.records_by_key[key] = rec
            self.completed.add((ev.stock_code, ev.bsns_year, ev.reprt_code))
            self.calls_since_save += 1
            self.dirty = True

    async def run_pass(self, events_to_query: Sequence[FilingEventKey]) -> None:
        """완료되지 않은 이벤트 목록만 순회 조회하며 주기적으로 체크포인트를 저장한다."""
        pending = [
            ev
            for ev in events_to_query
            if (ev.stock_code, ev.bsns_year, ev.reprt_code) not in self.completed
            and ev.stock_code in self.corp_by_stock
        ]
        if not pending:
            return
        sem = asyncio.Semaphore(max(1, self.concurrency))
        lock = asyncio.Lock()
        batch_size = max(1, self.concurrency)
        for idx in range(0, len(pending), batch_size):
            batch = pending[idx : idx + batch_size]
            results = await asyncio.gather(
                *(self._query_one(ev, sem, lock) for ev in batch),
                return_exceptions=True,
            )
            for res in results:
                if isinstance(res, BaseException):
                    raise res
            if self.calls_since_save >= self.checkpoint_interval:
                self.flush()

    def flush(self) -> None:
        """변경 사항이 있을 때 체크포인트를 원자 저장하고 카운터를 초기화한다."""
        if self.dirty or self.calls_since_save > 0:
            _save_share_checkpoint(self.checkpoint_path, self.completed, self.records_by_key)
            self.calls_since_save = 0
            self.dirty = False


async def collect_share_counts_two_pass(  # noqa: PLR0913 — Task 2 2패스 주식총수 수집 계약
    *,
    seed_events: Sequence[FilingEventKey],
    corp_by_stock: Mapping[str, str],
    unadjusted_closes: Mapping[str, Mapping[date, float]],
    rebalance_days: Sequence[date],
    as_of: date,
    checkpoint_path: Path,
    fetch_totqy: TotqyFetcher,
    provisional_top_n: int = _PROVISIONAL_MCAP_TOP_N,
    checkpoint_interval: int = _SHARES_CHECKPOINT_INTERVAL,
    concurrency: int = 1,
) -> list[ShareCountPitRecord]:
    """Pass 1(``11011``) -> 잠정 ``PIT_MCap`` 상위 N -> Pass 2(분기) 순으로 주식총수를 수집한다."""
    unique_events = sorted(
        set(seed_events),
        key=lambda ev: (ev.stock_code, ev.bsns_year, PERIOD_ORDER.get(ev.reprt_code, 0)),
    )
    completed, records_by_key = _load_share_checkpoint(checkpoint_path, as_of)
    runner = _SharePassRunner(
        corp_by_stock=corp_by_stock,
        as_of=as_of,
        checkpoint_path=checkpoint_path,
        fetch_totqy=fetch_totqy,
        checkpoint_interval=checkpoint_interval,
        concurrency=concurrency,
        completed=completed,
        records_by_key=records_by_key,
    )
    try:
        pass1_events = [ev for ev in unique_events if ev.reprt_code == "11011"]
        await runner.run_pass(pass1_events)

        prov_snap = compute_pit_mcap_universe(
            [r for r in records_by_key.values() if r.reprt_code == "11011"],
            unadjusted_closes,
            rebalance_days,
            top_n=provisional_top_n,
        )
        prov_top_codes = {code for members in prov_snap.top_n_universe.values() for code in members}
        pass2_events = [
            ev
            for ev in unique_events
            if ev.reprt_code in {"11013", "11012", "11014"} and ev.stock_code in prov_top_codes
        ]
        await runner.run_pass(pass2_events)
    finally:
        runner.flush()

    return _dedupe_share_records(list(records_by_key.values()))


async def _fetch_kis_price_rows_once(
    ctx: _KisFetchContext,
    ticker: str,
    span_start: date,
    span_end: date,
    *,
    period_div: str,
) -> list[dict[str, Any]]:
    """KIS ``FHKST03010100`` 단일 기간 창을 ``FID_ORG_ADJ_PRC='1'``(원주가)로 조회한다."""
    payload: dict[str, Any] = {}
    for attempt in range(MAX_RETRIES):
        await ctx.gate.acquire()
        try:
            response = await ctx.client.get(
                f"{ctx.base_url}/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice",
                headers={
                    "authorization": f"Bearer {ctx.token}",
                    "appkey": ctx.appkey,
                    "appsecret": ctx.appsecret,
                    "tr_id": _KIS_TR_PRICE,
                    "custtype": "P",
                },
                params={
                    "FID_COND_MRKT_DIV_CODE": "J",
                    "FID_INPUT_ISCD": ticker,
                    "FID_INPUT_DATE_1": span_start.strftime("%Y%m%d"),
                    "FID_INPUT_DATE_2": span_end.strftime("%Y%m%d"),
                    "FID_PERIOD_DIV_CODE": period_div,
                    "FID_ORG_ADJ_PRC": "1",
                },
                timeout=30.0,
            )
            payload = dict(response.json())
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning(
                "KIS 원주가 요청 일시 오류 ticker=%s period=%s attempt=%d type=%s",
                ticker,
                period_div,
                attempt + 1,
                type(exc).__name__,
            )
            if attempt + 1 < MAX_RETRIES:
                await asyncio.sleep(_BACKOFF_BASE_S * (2**attempt))
                continue
            raise RuntimeError(
                f"KIS unadjusted price HTTP error for {ticker} ({period_div})"
            ) from exc

        msg_cd = payload.get("msg_cd")
        if response.status_code == HTTP_TOO_MANY_REQUESTS or msg_cd == "EGW00201":
            ctx.gate.record_throttle()
            continue
        if msg_cd == "EGW00133":
            ctx.gate.record_throttle(TOKEN_RATE_LIMIT_WAIT_S)
            continue
        if response.status_code in HTTP_AUTH_BLOCKED or msg_cd in {"EGW00103", "EGW00104"}:
            ctx.gate.record_block()
            raise KisBlockedError(str(msg_cd))
        break

    if payload.get("rt_cd") != "0":
        raise RuntimeError(
            f"KIS unadjusted price API error for {ticker} ({period_div}): "
            f"rt_cd={payload.get('rt_cd')!r} msg_cd={payload.get('msg_cd')!r}"
        )
    return [row for row in (payload.get("output2") or []) if isinstance(row, dict)]


async def _fetch_kis_monthly_range(
    ctx: _KisFetchContext,
    ticker: str,
    range_start: date,
    range_end: date,
) -> list[dict[str, Any]]:
    """KIS 월봉 100행 상한에 대비해 필요 시 역순 페이지네이션으로 월간 원주가를 조회한다."""
    rows_by_date: dict[str, dict[str, Any]] = {}
    cur_end = range_end
    while cur_end >= range_start:
        batch = await _fetch_kis_price_rows_once(ctx, ticker, range_start, cur_end, period_div="M")
        if not batch:
            break
        earliest: date | None = None
        for row in batch:
            tok = str(row.get("stck_bsop_date", "")).strip()
            obs = _parse_yyyymmdd(tok)
            if obs is None or not (range_start <= obs <= range_end):
                continue
            rows_by_date[tok] = row
            if earliest is None or obs < earliest:
                earliest = obs
        if len(batch) < _KIS_MAX_ROWS_PER_CALL or earliest is None or earliest <= range_start:
            break
        cur_end = earliest - timedelta(days=1)
    return [rows_by_date[k] for k in sorted(rows_by_date)]


def _read_cached_price_rows(path: Path) -> list[dict[str, Any]]:
    """캐시된 KIS 원주가 JSON 파일에서 행 리스트를 읽는다."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, Mapping) and isinstance(raw.get("rows"), list):
        return [item for item in raw["rows"] if isinstance(item, dict)]
    return []


async def _fetch_kis_unadjusted_for_stocks(  # noqa: PLR0913 — KIS 원주가 캐시·조회 묶음
    *,
    ctx: _KisFetchContext,
    codes: Sequence[str],
    prices: Mapping[str, pd.DataFrame],
    rebalance_days: Sequence[date],
    raw_price_cache: Path,
    monthly_start: date,
    end: date,
) -> tuple[dict[str, dict[date, float]], set[str]]:
    """시드 종목의 KIS 월간·필요 월 일간 무수정 원주가를 캐시 우선으로 수집한다."""
    raw_price_cache.mkdir(parents=True, exist_ok=True)
    unadj_closes: dict[str, dict[date, float]] = {}
    kis_empty_codes: set[str] = set()

    for code in sorted(set(codes)):
        adj_df = prices.get(code)
        if adj_df is None or adj_df.empty:
            continue
        monthly_path = raw_price_cache / f"{code}_m.json"
        if monthly_path.exists():
            monthly_rows = _read_cached_price_rows(monthly_path)
        else:
            monthly_rows = await _fetch_kis_monthly_range(ctx, code, monthly_start, end)
            _atomic_write_json(monthly_path, monthly_rows)

        if not monthly_rows:
            kis_empty_codes.add(code)
            continue

        daily_by_month: dict[str, list[dict[str, Any]]] = {}
        for daily_path in sorted(raw_price_cache.glob(f"{code}_d_*.json")):
            ym = daily_path.stem.rsplit("_", 1)[-1]
            daily_by_month[ym] = _read_cached_price_rows(daily_path)

        resolved, months_needed = resolve_unadjusted_rebalance_closes(
            adj_df,
            monthly_rows,
            daily_by_month,
            rebalance_days,
        )
        fetched_any = False
        for ym in sorted(months_needed):
            daily_path = raw_price_cache / f"{code}_d_{ym}.json"
            if daily_path.exists():
                daily_by_month[ym] = _read_cached_price_rows(daily_path)
                continue
            yr, mo = int(ym[:4]), int(ym[4:6])
            month_start = date(yr, mo, 1)
            month_end = min(end, date(yr, mo, calendar.monthrange(yr, mo)[1]))
            rows = await _fetch_kis_price_rows_once(
                ctx, code, month_start, month_end, period_div="D"
            )
            _atomic_write_json(daily_path, rows)
            daily_by_month[ym] = rows
            fetched_any = True

        if fetched_any:
            resolved, _ = resolve_unadjusted_rebalance_closes(
                adj_df,
                monthly_rows,
                daily_by_month,
                rebalance_days,
            )
        if resolved:
            unadj_closes[code] = resolved

    return unadj_closes, kis_empty_codes


def save_pit_mcap_export(  # noqa: PLR0913 — PIT 시가총액 저장 계약
    *,
    share_records: Sequence[ShareCountPitRecord],
    unadjusted_closes: Mapping[str, Mapping[date, float]],
    seed_codes: Sequence[str],
    rebalance_days: Sequence[date],
    out_path: Path,
    as_of: date,
    coverage: float,
    delisted_fallback_codes: int,
    min_coverage: float = DEFAULT_MIN_DART_COVERAGE,
) -> tuple[str, Path]:
    """PIT 시가총액 커버리지를 검증하고 원주가·주식총수 JSON 및 매니페스트를 원자 저장한다."""
    if coverage < min_coverage:
        raise SystemExit(f"PIT market cap coverage {coverage:.4f} below {min_coverage:.2f}")
    ordered_shares = _dedupe_share_records(share_records)
    serialized_closes = {
        code: {day.isoformat(): float(px) for day, px in sorted(day_map.items())}
        for code, day_map in sorted(unadjusted_closes.items())
    }
    payload = {
        "schema_version": "1",
        "as_of": as_of.isoformat(),
        "seed_codes": sorted(set(seed_codes)),
        "coverage": round(coverage, _ROUND_COVERAGE_DECIMALS),
        "share_records": [rec.to_dict() for rec in ordered_shares],
        "unadjusted_closes": serialized_closes,
    }
    digest = _atomic_write_json(out_path, payload)
    manifest_path = out_path.with_suffix(".manifest.json")
    manifest = {
        "schema_version": "1",
        "as_of": as_of.isoformat(),
        "sha256": digest,
        "coverage": round(coverage, _ROUND_COVERAGE_DECIMALS),
        "code_count": len({rec.code for rec in ordered_shares}),
        "rebalance_dates": len(sorted(set(rebalance_days))),
        "delisted_fallback_codes": delisted_fallback_codes,
    }
    _atomic_write_json(manifest_path, manifest)
    return digest, manifest_path


async def _run_mcap_stage(
    args: argparse.Namespace,
    start: date,
    end: date,
) -> dict[str, object]:
    """Step 0-A2: OpenDART 보통주 총수 2패스 + KIS 무수정 원주가로 PIT 시가총액을 산출한다."""
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    db_url = os.environ.get("DART_DB_URL") or os.environ.get("DB_URL") or ""
    if not db_url:
        raise SystemExit("DART_DB_URL or DB_URL is required for Step 0-A2")

    prices = _load_common_stock_prices(Path(args.stock_data))
    common_codes = set(prices)
    cal_days = _resolve_calendar_days(Path(args.market_file), prices, start, end)
    rebal_days = resolve_quarterly_rebalance_dates(cal_days)
    seed = await _load_h005_seed_from_db(
        db_url,
        common_codes,
        prices,
        rebal_days,
        start_year=args.start_year,
        end_year=args.end_year,
        as_of=end,
        eq_top_n=args.eq_top_n,
        adtv_top_n=args.adtv_top_n,
        min_adtv_quarters=args.min_adtv_quarters,
    )
    if args.dry_run:
        return {
            "seed_codes": len(seed.seed_codes),
            "rebalance_dates": len(rebal_days),
            "dry_run": True,
        }

    api_key = require_dart_api_key()
    base_url = _resolve_kis_base_url()
    token, appkey, appsecret = _resolve_kis_token(base_url)
    gate = KisCallGate()

    monthly_start = date(start.year - 1, 12, 1) if start.month == 1 else date(start.year, 1, 1)
    try:
        async with httpx.AsyncClient() as kis_client:
            ctx = _KisFetchContext(
                client=kis_client,
                gate=gate,
                base_url=base_url,
                token=token,
                appkey=appkey,
                appsecret=appsecret,
            )
            unadj_closes, kis_empty_codes = await _fetch_kis_unadjusted_for_stocks(
                ctx=ctx,
                codes=seed.seed_codes,
                prices=prices,
                rebalance_days=rebal_days,
                raw_price_cache=Path(args.raw_price_cache),
                monthly_start=monthly_start,
                end=end,
            )
    except (KisBlockedError, KisDailyCapError) as exc:
        raise SystemExit(f"KIS unadjusted price fetch halted cleanly: {exc}") from exc

    qmj_records: list[QmjPitRecord] = []
    if Path(args.out_qmj).exists():
        qmj_records = load_qmj_pit_records(Path(args.out_qmj), end=end)
    qmj_by_code: dict[str, list[QmjPitRecord]] = {}
    for qrec in qmj_records:
        qmj_by_code.setdefault(qrec.code, []).append(qrec)

    totqy_checkpoint = Path(args.out_mcap).with_name(".h005_stock_totqy_cache.json")
    async with httpx.AsyncClient(limits=httpx.Limits(max_keepalive_connections=0)) as dart_client:
        limiter = AsyncRateLimiter(
            rate_per_sec=_DART_RATE_PER_SEC,
            jitter_max=_DART_JITTER_MAX_S,
        )

        async def _fetch_totqy(corp_code: str, yr: int, rc: str) -> dict[str, Any]:
            await limiter.wait()
            return await _request_h005_opendart_json(
                dart_client,
                "stockTotqySttus.json",
                {
                    "crtfc_key": api_key,
                    "corp_code": corp_code,
                    "bsns_year": yr,
                    "reprt_code": rc,
                },
            )

        share_records = await collect_share_counts_two_pass(
            seed_events=seed.events,
            corp_by_stock=seed.corp_by_stock,
            unadjusted_closes=unadj_closes,
            rebalance_days=rebal_days,
            as_of=end,
            checkpoint_path=totqy_checkpoint,
            fetch_totqy=_fetch_totqy,
            provisional_top_n=_PROVISIONAL_MCAP_TOP_N,
            checkpoint_interval=_SHARES_CHECKPOINT_INTERVAL,
            concurrency=_DART_CONCURRENCY,
        )

    shares_by_code: dict[str, list[ShareCountPitRecord]] = {}
    for srec in share_records:
        shares_by_code.setdefault(srec.code, []).append(srec)

    delisted_fallback_codes = 0
    for code in sorted(kis_empty_codes):
        code_shares = shares_by_code.get(code, ())
        if has_unadjusted_split_risk(code_shares, qmj_by_code.get(code, ())):
            continue
        adj_close_map = _get_positive_close_map(prices.get(code))
        fallback_map = {
            day: adj_close_map[day]
            for day in rebal_days
            if day in adj_close_map and adj_close_map[day] > 0.0
        }
        if fallback_map:
            unadj_closes[code] = fallback_map
            delisted_fallback_codes += 1

    seed_set = set(seed.seed_codes)
    adj_close_maps = {code: _get_positive_close_map(prices.get(code)) for code in seed_set}
    active_seed_by_day: dict[date, set[str]] = {
        day: {code for code in seed_set if day in adj_close_maps.get(code, {})}
        for day in rebal_days
    }
    snapshot = compute_pit_mcap_universe(
        share_records,
        unadj_closes,
        rebal_days,
        top_n=DEFAULT_PIT_MCAP_TOP_N,
        valid_codes=common_codes,
        active_codes_by_day=active_seed_by_day,
    )
    digest, manifest_path = save_pit_mcap_export(
        share_records=share_records,
        unadjusted_closes=unadj_closes,
        seed_codes=seed.seed_codes,
        rebalance_days=rebal_days,
        out_path=Path(args.out_mcap),
        as_of=end,
        coverage=snapshot.coverage,
        delisted_fallback_codes=delisted_fallback_codes,
        min_coverage=DEFAULT_MIN_DART_COVERAGE,
    )
    return {
        "seed_codes": len(seed.seed_codes),
        "share_records": len(share_records),
        "rebalance_dates": len(rebal_days),
        "delisted_fallback_codes": delisted_fallback_codes,
        "coverage": round(snapshot.coverage, _ROUND_DECIMALS),
        "out_mcap": str(args.out_mcap),
        "manifest_path": str(manifest_path),
        "sha256": digest,
    }


def _load_mcap_export_payload(
    path: Path,
    *,
    end: date,
) -> tuple[list[ShareCountPitRecord], dict[str, dict[date, float]], set[str] | None]:
    """``pit_mcap_h005_is.json``에서 주식총수·원주가·시드 코드를 ``end`` 인과 절단으로 적재한다."""
    share_records = load_share_count_records(path, end=end)
    raw = json.loads(path.read_text(encoding="utf-8"))
    unadj_closes: dict[str, dict[date, float]] = {}
    raw_closes = raw.get("unadjusted_closes", {}) if isinstance(raw, Mapping) else {}
    if isinstance(raw_closes, Mapping):
        for code, day_map in raw_closes.items():
            if not isinstance(day_map, Mapping):
                continue
            parsed_days: dict[date, float] = {}
            for day_iso, px_raw in day_map.items():
                obs_day = date.fromisoformat(str(day_iso))
                px = _parse_positive_price(px_raw)
                if obs_day <= end and px is not None:
                    parsed_days[obs_day] = px
            if parsed_days:
                unadj_closes[str(code).strip()] = parsed_days
    raw_seed = raw.get("seed_codes") if isinstance(raw, Mapping) else None
    seed_codes = (
        {str(code).strip() for code in raw_seed if str(code).strip()}
        if isinstance(raw_seed, list)
        else None
    )
    return share_records, unadj_closes, seed_codes


def plan_h005_flow_backfill(  # noqa: PLR0913 — Task 2 수급 백필 계획 계약
    *,
    prices: Mapping[str, pd.DataFrame],
    share_records: Sequence[ShareCountPitRecord],
    unadjusted_closes: Mapping[str, Mapping[date, float]],
    rebalance_days: Sequence[date],
    flow_cache_dir: Path,
    pit_mcap_top_n: int = DEFAULT_PIT_MCAP_TOP_N,
    seed_codes: AbstractSet[str] | None = None,
) -> FlowBackfillPlan:
    """PIT 시가총액 상위 N 리밸런싱 일자 기준 최근 60거래일 수급 누락 구간을 계획한다."""
    sorted_rebal = sorted(set(rebalance_days))
    if not sorted_rebal:
        return FlowBackfillPlan(0, 0, 0, 0, 0.0, 0.0, {})

    common_prices = {
        code: df
        for code, df in prices.items()
        if is_krx_common_stock_code(code) and (seed_codes is None or code in seed_codes)
    }
    if not common_prices:
        return FlowBackfillPlan(0, 0, 0, 0, 0.0, 0.0, {})

    close_maps = {code: _get_positive_close_map(df) for code, df in common_prices.items()}
    active_codes_by_day: dict[date, set[str]] = {
        day: {code for code, cmap in close_maps.items() if day in cmap} for day in sorted_rebal
    }
    mcap_snap = compute_pit_mcap_universe(
        share_records,
        unadjusted_closes,
        sorted_rebal,
        top_n=pit_mcap_top_n,
        valid_codes=frozenset(common_prices),
        active_codes_by_day=active_codes_by_day,
    )
    all_codes = sorted({code for members in mcap_snap.top_n_universe.values() for code in members})
    if not all_codes:
        return FlowBackfillPlan(0, 0, 0, 0, 0.0, 0.0, {})

    slice_start = sorted_rebal[0] - timedelta(days=DEFAULT_FLOW_WARMUP_DAYS)
    slice_end = sorted_rebal[-1]
    price_dates_by_code = {code: _normalize_price_dates(common_prices[code]) for code in all_codes}
    flow_dates_by_code: dict[str, frozenset[pd.Timestamp]] = {}
    for code in all_codes:
        sliced = load_flow_cache_slice(code, slice_start, slice_end, cache_dir=str(flow_cache_dir))
        flow_dates_by_code[code] = (
            frozenset(sliced.index) if sliced is not None and not sliced.empty else frozenset()
        )

    uncovered: dict[str, list[date]] = {}
    coverages: list[float] = []
    for day in sorted_rebal:
        members = mcap_snap.top_n_universe.get(day, [])
        if not members:
            continue
        covered_cnt = 0
        for code in members:
            if _is_ticker_covered_on_day(
                price_dates_by_code[code],
                flow_dates_by_code[code],
                day,
                required_bars=DEFAULT_FLOW_WINDOW,
            ):
                covered_cnt += 1
            else:
                uncovered.setdefault(code, []).append(day)
        coverages.append(covered_cnt / len(members))

    missing_spans: dict[str, tuple[tuple[date, date], ...]] = {}
    delisted_missing = 0
    estimated_calls = 0
    delisted_cutoff = sorted_rebal[-1] - timedelta(days=DELISTED_GRACE_DAYS)
    for code, miss_days in sorted(uncovered.items()):
        spans = tuple(
            merge_date_spans(
                miss_days,
                warmup_days=DEFAULT_FLOW_WARMUP_DAYS,
                max_gap_days=DEFAULT_MAX_GAP_DAYS,
            )
        )
        missing_spans[code] = spans
        estimated_calls += sum(_estimate_span_calls(s, e) for s, e in spans)
        if not price_dates_by_code[code].empty and (
            price_dates_by_code[code][-1].date() < delisted_cutoff
        ):
            delisted_missing += 1

    avg_cov = sum(coverages) / len(coverages) if coverages else 0.0
    min_cov = min(coverages) if coverages else 0.0
    return FlowBackfillPlan(
        unique_pit_codes=len(all_codes),
        missing_codes=len(missing_spans),
        delisted_missing_codes=delisted_missing,
        estimated_calls=estimated_calls,
        avg_daily_coverage=avg_cov,
        min_daily_coverage=min_cov,
        missing_spans=missing_spans,
    )


def _run_flow_stage(args: argparse.Namespace, start: date, end: date) -> dict[str, object]:
    """Step 0-B: PIT 시가총액 상위 150 종목 60거래일 수급 백필 및 매니페스트 저장."""
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    mcap_path = Path(args.out_mcap)
    if not mcap_path.exists():
        raise SystemExit(f"PIT MCap export file not found: {mcap_path}")

    share_records, unadj_closes, seed_codes = _load_mcap_export_payload(mcap_path, end=end)
    prices = _load_common_stock_prices(Path(args.stock_data))
    cal_days = _resolve_calendar_days(Path(args.market_file), prices, start, end)
    rebal_days = resolve_quarterly_rebalance_dates(cal_days)
    if not rebal_days:
        raise SystemExit("No quarterly rebalance dates resolved for Step 0-B")

    plan = plan_h005_flow_backfill(
        prices=prices,
        share_records=share_records,
        unadjusted_closes=unadj_closes,
        rebalance_days=rebal_days,
        flow_cache_dir=Path(args.flow_cache),
        pit_mcap_top_n=DEFAULT_PIT_MCAP_TOP_N,
        seed_codes=seed_codes,
    )
    summary: dict[str, object] = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "rebalance_dates": len(rebal_days),
        "unique_pit_codes": plan.unique_pit_codes,
        "missing_codes": plan.missing_codes,
        "delisted_missing_codes": plan.delisted_missing_codes,
        "estimated_calls": plan.estimated_calls,
        "avg_daily_coverage": round(plan.avg_daily_coverage, _ROUND_DECIMALS),
        "min_daily_coverage": round(plan.min_daily_coverage, _ROUND_DECIMALS),
        "dry_run": bool(args.dry_run),
    }
    if args.dry_run:
        return summary

    if plan.unique_pit_codes == 0:
        raise SystemExit("PIT MCap universe is empty for Step 0-B")

    if plan.missing_codes > 0:
        base_url = _resolve_kis_base_url()
        token, appkey, appsecret = _resolve_kis_token(base_url)
        gate = KisCallGate()

        async def _run_kis() -> dict[str, object]:
            async with httpx.AsyncClient() as client:
                ctx = _KisFetchContext(
                    client=client,
                    gate=gate,
                    base_url=base_url,
                    token=token,
                    appkey=appkey,
                    appsecret=appsecret,
                )

                async def _fetch(code: str, span_s: date, span_e: date) -> list[dict[str, Any]]:
                    return await _fetch_kis_span(ctx, code, span_s, span_e)

                return await backfill_missing_spans(
                    plan, out_dir=Path(args.flow_cache), fetch_span=_fetch
                )

        summary["backfill"] = asyncio.run(_run_kis())
    else:
        summary["backfill"] = {"saved_files": 0, "stopped_reason": None}

    post_plan = plan_h005_flow_backfill(
        prices=prices,
        share_records=share_records,
        unadjusted_closes=unadj_closes,
        rebalance_days=rebal_days,
        flow_cache_dir=Path(args.flow_cache),
        pit_mcap_top_n=DEFAULT_PIT_MCAP_TOP_N,
        seed_codes=seed_codes,
    )
    summary["post_avg_coverage"] = round(post_plan.avg_daily_coverage, _ROUND_DECIMALS)
    if post_plan.unique_pit_codes == 0 or post_plan.avg_daily_coverage < DEFAULT_MIN_FLOW_COVERAGE:
        raise SystemExit(
            f"PIT flow coverage {post_plan.avg_daily_coverage:.4f} below "
            f"{DEFAULT_MIN_FLOW_COVERAGE:.2f} (codes={post_plan.unique_pit_codes})"
        )
    manifest_sha = write_flow_manifest(Path(args.flow_cache), Path(args.out_flow_manifest))
    summary["manifest_path"] = str(args.out_flow_manifest)
    summary["manifest_sha256"] = manifest_sha
    return summary


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """CLI 인자를 파싱한다."""
    parser = argparse.ArgumentParser(
        description="H-005 Step 0 QMJ 재무 · PIT 시가총액 · 60일 수급 데이터 수집 CLI"
    )
    parser.add_argument("--stage", choices=("qmj", "mcap", "flow", "all"), default="all")
    parser.add_argument("--stock-data", type=Path, default=Path("data/shared_cache/krx_stocks_v3"))
    parser.add_argument(
        "--market-file", type=Path, default=Path("data/shared_cache/krx_etf/102110.pkl")
    )
    parser.add_argument("--flow-cache", type=Path, default=Path("data/flow_cache_oos"))
    parser.add_argument(
        "--raw-price-cache", type=Path, default=Path("data/raw_price_cache_h005_is")
    )
    parser.add_argument("--start", default="2016-05-16")
    parser.add_argument("--end", default="2023-12-31")
    parser.add_argument("--start-year", type=int, default=DEFAULT_START_YEAR)
    parser.add_argument("--end-year", type=int, default=DEFAULT_END_YEAR)
    parser.add_argument("--eq-top-n", type=int, default=DEFAULT_EQ_TOP_N)
    parser.add_argument("--adtv-top-n", type=int, default=DEFAULT_ADTV_TOP_N)
    parser.add_argument("--min-adtv-quarters", type=int, default=DEFAULT_MIN_ADTV_QUARTERS)
    parser.add_argument(
        "--out-qmj",
        type=Path,
        default=Path("data/exports/dart_pit_qmj_h005_is.json"),
    )
    parser.add_argument(
        "--out-mcap",
        type=Path,
        default=Path("data/exports/pit_mcap_h005_is.json"),
    )
    parser.add_argument(
        "--out-flow-manifest",
        type=Path,
        default=Path("data/exports/flow_cache_h005_is_manifest.json"),
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--dart-daily-cap",
        type=int,
        default=DEFAULT_OPEN_DART_DAILY_CAP,
        help="OpenDART 일일 안전 호출 상한(기본 18,000, 프로젝트 수집 규칙)",
    )
    parser.add_argument(
        "--dart-call-ledger",
        type=Path,
        default=DEFAULT_DART_CALL_LEDGER,
        help="OpenDART 일일 호출 원장 JSON 경로",
    )
    parser.add_argument(
        "--dart-prior-calls",
        type=int,
        default=0,
        help="같은 날 선행 OpenDART 호출 누적 수(원장 시드)",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def _execute_stages(args: argparse.Namespace, start: date, end: date) -> dict[str, object]:
    """선택한 Step 0 단계를 실행하고 요약 딕셔너리를 반환한다."""
    output: dict[str, object] = {}
    if args.stage in {"qmj", "all"}:
        output["qmj"] = asyncio.run(_run_qmj_stage(args, end))
    if args.stage in {"mcap", "all"}:
        output["mcap"] = asyncio.run(_run_mcap_stage(args, start, end))
    if args.stage in {"flow", "all"}:
        output["flow"] = _run_flow_stage(args, start, end)
    return output


def main(argv: Sequence[str] | None = None) -> None:
    """H-005 Step 0 데이터 수집 엔트리포인트(OpenDART 일일 18,000 가드 적용)."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    args = _parse_args(argv)
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if start > end:
        raise SystemExit(f"Invalid date range: start ({start}) > end ({end})")
    if not args.dry_run and args.stage in {"qmj", "mcap", "all"}:
        ledger = DailyCallLedger(
            args.dart_call_ledger,
            daily_cap=args.dart_daily_cap,
            seed_calls=args.dart_prior_calls,
        )
        logger.info(
            "OpenDART 일일 호출 가드 활성: 기존=%d 한도=%d 원장=%s",
            ledger.calls,
            ledger.daily_cap,
            ledger.path,
        )
        try:
            with opendart_guard(ledger):
                output = _execute_stages(args, start, end)
        except DartQuotaApiError as exc:
            logger.error("OpenDART 일일 호출 상한 도달로 중단: %s", exc)
            raise SystemExit(3) from exc
        except DartRateLimitError as exc:
            logger.error("OpenDART 429 요청 제한으로 중단: %s", exc)
            raise SystemExit(4) from exc
        logger.info(
            "OpenDART 일일 호출 완료: 누적=%d/%d", ledger.calls, ledger.daily_cap
        )
    else:
        output = _execute_stages(args, start, end)
    sys.stdout.write(json.dumps(output, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
