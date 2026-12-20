"""H-004 Step 0: OpenDART 분기 재무(``fnlttMultiAcnt``) 및 KIS 수급 보충 CLI."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import sqlalchemy as sa
from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import create_async_engine

from scripts.backfill_pit_flow import (
    DEFAULT_FLOW_BARS,
    DEFAULT_MAX_GAP_DAYS,
    DEFAULT_WARMUP_DAYS,
    DELISTED_GRACE_DAYS,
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
from scripts.compare_kmomentum_s003 import trading_days
from src.collector.dart_pit import require_dart_api_key
from src.collector.dart_quarterly_pit import (
    DEFAULT_PIT_EQUITY_TOP_N,
    PERIOD_ORDER,
    QuarterlyPitRecord,
    compute_pit_equity_top_n_universe,
    load_quarterly_pit_records,
    parse_multi_acnt_rows,
    resolve_quarterly_rebalance_dates,
)
from src.collector.dart_quota import (
    DEFAULT_DART_CALL_LEDGER,
    DEFAULT_OPEN_DART_DAILY_CAP,
    DailyCallLedger,
    opendart_guard,
)
from src.collector.investor_flow import load_flow_cache_slice
from src.collector.kis_gate import KisCallGate
from src.dart.collector import OPENDART_BASE_URL, DartApiError, DartQuotaApiError
from src.dart.rate_limit import DartRateLimitError
from src.dart.store import normalize_async_db_url

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

logger = logging.getLogger("autoresearchstock.collect_h004_step0")

DEFAULT_MIN_DART_COVERAGE = 0.95
DEFAULT_MIN_FLOW_COVERAGE = 0.98
DEFAULT_SEED_TOP_N = 300
DEFAULT_START_YEAR = 2015
DEFAULT_END_YEAR = 2023
MAX_MULTI_ACNT_CORPS = 100
REPRT_CODES_ALL: tuple[str, ...] = ("11013", "11012", "11014", "11011")

_HTTP_TOO_MANY_REQUESTS = 429
_HTTP_SERVER_ERR_MIN = 500
_MAX_HTTP_RETRIES = 4
_DEFAULT_DART_PACE_S = 0.50
_MAX_FALLBACK_SINGL_CALLS = 2_500
_FIRST_QUARTERLY_YEAR = 2016
_ROUND_DECIMALS = 4

BatchFetcher = Callable[[list[str], int, str], Awaitable[Mapping[str, Any]]]


@dataclass(frozen=True, slots=True)
class FilingEventKey:
    """OpenDART 정기공시 이벤트 고유 식별 키."""

    stock_code: str
    bsns_year: int
    reprt_code: str


@dataclass(frozen=True, slots=True)
class _DbSeedBundle:
    """PostgreSQL ``dart`` 스키마에서 추출한 시드 종목·공시 이벤트·보조 연간 PIT 묶음."""

    seed_codes: list[str]
    corp_by_stock: dict[str, str]
    events: list[FilingEventKey]
    annual_backups: list[QuarterlyPitRecord]


def _chunk_list(items: Sequence[str], size: int) -> list[list[str]]:
    """시퀀스를 ``size`` 크기 청크 리스트로 분할한다."""
    return [list(items[idx : idx + size]) for idx in range(0, len(items), size)]


def _dedupe_quarterly_records(records: Sequence[QuarterlyPitRecord]) -> list[QuarterlyPitRecord]:
    """`(code, year, reprt_code, fs_div)` 기준으로 최신 접수본 1건만 보존해 정렬한다."""
    by_key: dict[tuple[str, int, str, str], QuarterlyPitRecord] = {}
    for rec in records:
        key = (rec.code, rec.bsns_year, rec.reprt_code, rec.fs_div)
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
            r.fs_div,
            r.available_date,
            r.rcept_no,
        ),
    )


async def collect_quarterly_batches(
    *,
    corp_codes: Sequence[str],
    years: Sequence[int],
    reprt_codes: Sequence[str],
    as_of: date,
    fetch_batch: BatchFetcher,
) -> list[QuarterlyPitRecord]:
    """``fnlttMultiAcnt`` 배치를 100개사 단위로 순회 수집하고 ``as_of`` 인과 절단한다."""
    chunks = _chunk_list(list(dict.fromkeys(corp_codes)), MAX_MULTI_ACNT_CORPS)
    collected: list[QuarterlyPitRecord] = []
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
                    for rec in parse_multi_acnt_rows(rows):
                        if rec.available_date <= as_of:
                            collected.append(rec)
    return _dedupe_quarterly_records(collected)


def compute_dart_quarterly_coverage(
    records: Sequence[QuarterlyPitRecord],
    events: Sequence[FilingEventKey],
    *,
    pit_top_codes: AbstractSet[str],
    as_of: date,
) -> float:
    """PIT 상위군 정기공시 이벤트 대비 유효 재무(자본총계·영업이익) 보유율을 계산한다."""
    target_events = {
        (ev.stock_code, ev.bsns_year, ev.reprt_code)
        for ev in events
        if ev.stock_code in pit_top_codes
    }
    if not target_events:
        return 0.0
    valid_keys = {
        (rec.code, rec.bsns_year, rec.reprt_code)
        for rec in records
        if rec.available_date <= as_of
        and rec.equity is not None
        and rec.operating_income is not None
    }
    matched = len(target_events & valid_keys)
    return matched / len(target_events)


def save_dart_quarterly_export(
    records: Sequence[QuarterlyPitRecord],
    *,
    out_path: Path,
    as_of: date,
    coverage: float,
    min_coverage: float = DEFAULT_MIN_DART_COVERAGE,
) -> tuple[str, Path]:
    """커버리지 기준(95%)을 검증한 뒤 분기 PIT JSON과 SHA-256 매니페스트를 원자 저장한다."""
    if coverage < min_coverage:
        raise SystemExit(
            f"DART quarterly coverage {coverage:.4f} below {min_coverage:.2f}"
        )
    ordered = _dedupe_quarterly_records(records)
    raw_bytes = (
        json.dumps(
            [rec.to_dict() for rec in ordered],
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")
    digest = hashlib.sha256(raw_bytes).hexdigest()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_json = out_path.with_suffix(".json.tmp")
    try:
        tmp_json.write_bytes(raw_bytes)
        tmp_json.replace(out_path)
    except BaseException:
        tmp_json.unlink(missing_ok=True)
        raise

    manifest_path = out_path.with_suffix(".manifest.json")
    manifest = {
        "schema_version": "1",
        "source": "opendart_fnlttMultiAcnt",
        "as_of": as_of.isoformat(),
        "record_count": len(ordered),
        "code_count": len({rec.code for rec in ordered}),
        "coverage": round(coverage, 6),
        "sha256": digest,
    }
    tmp_manifest = manifest_path.with_suffix(".json.tmp")
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    try:
        tmp_manifest.write_bytes(manifest_bytes)
        tmp_manifest.replace(manifest_path)
    except BaseException:
        tmp_manifest.unlink(missing_ok=True)
        raise
    return digest, manifest_path


def plan_h004_flow_backfill(
    *,
    prices: Mapping[str, pd.DataFrame],
    records: Sequence[QuarterlyPitRecord],
    rebalance_days: Sequence[date],
    flow_cache_dir: Path,
    pit_equity_top_n: int = DEFAULT_PIT_EQUITY_TOP_N,
) -> FlowBackfillPlan:
    """인과적 PIT 자본총계 상위 N 리밸런싱 일자 기준 누락 20일 수급 구간을 산출한다."""
    sorted_rebal = sorted(set(rebalance_days))
    if not sorted_rebal:
        return FlowBackfillPlan(0, 0, 0, 0, 1.0, 1.0, {})

    common_prices = {c: df for c, df in prices.items() if is_krx_common_stock_code(c)}
    pit_uni = compute_pit_equity_top_n_universe(
        records,
        sorted_rebal,
        top_n=pit_equity_top_n,
        valid_codes=frozenset(common_prices),
    )
    all_codes = sorted({code for members in pit_uni.values() for code in members})
    if not all_codes:
        return FlowBackfillPlan(0, 0, 0, 0, 1.0, 1.0, {})

    slice_start = sorted_rebal[0] - timedelta(days=DEFAULT_WARMUP_DAYS)
    slice_end = sorted_rebal[-1]
    price_dates_by_code = {
        code: _normalize_price_dates(common_prices[code]) for code in all_codes
    }
    flow_dates_by_code: dict[str, frozenset[pd.Timestamp]] = {}
    for code in all_codes:
        sliced = load_flow_cache_slice(
            code, slice_start, slice_end, cache_dir=str(flow_cache_dir)
        )
        flow_dates_by_code[code] = (
            frozenset(sliced.index) if sliced is not None and not sliced.empty else frozenset()
        )

    uncovered: dict[str, list[date]] = {}
    coverages: list[float] = []
    for day in sorted_rebal:
        members = pit_uni.get(day, [])
        if not members:
            continue
        covered_cnt = 0
        for code in members:
            if _is_ticker_covered_on_day(
                price_dates_by_code[code],
                flow_dates_by_code[code],
                day,
                required_bars=DEFAULT_FLOW_BARS,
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
                warmup_days=DEFAULT_WARMUP_DAYS,
                max_gap_days=DEFAULT_MAX_GAP_DAYS,
            )
        )
        missing_spans[code] = spans
        estimated_calls += sum(_estimate_span_calls(s, e) for s, e in spans)
        if price_dates_by_code[code][-1].date() < delisted_cutoff:
            delisted_missing += 1

    avg_cov = sum(coverages) / len(coverages) if coverages else 1.0
    min_cov = min(coverages) if coverages else 1.0
    return FlowBackfillPlan(
        unique_pit_codes=len(all_codes),
        missing_codes=len(missing_spans),
        delisted_missing_codes=delisted_missing,
        estimated_calls=estimated_calls,
        avg_daily_coverage=avg_cov,
        min_daily_coverage=min_cov,
        missing_spans=missing_spans,
    )


@dataclass(frozen=True, slots=True)
class _SeedQueryConfig:
    """Postgres 시드 조회 범위 설정."""

    start_year: int
    end_year: int
    seed_top_n: int
    as_of: date


async def _load_seed_from_db(
    db_url: str,
    common_codes: AbstractSet[str],
    query_cfg: _SeedQueryConfig,
) -> _DbSeedBundle:
    """PostgreSQL ``dart`` 스키마에서 시드 상위 자본총계 종목·공시 이벤트·보조 연간 PIT를 읽는다."""
    eng = create_async_engine(normalize_async_db_url(db_url))
    q_start = max(_FIRST_QUARTERLY_YEAR, query_cfg.start_year)
    annual_params = {
        "y0": query_cfg.start_year,
        "y1": query_cfg.end_year,
        "as_of": query_cfg.as_of,
    }
    event_params = {
        "y0": query_cfg.start_year,
        "q_start": q_start,
        "y1": query_cfg.end_year,
        "as_of": query_cfg.as_of,
    }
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

    corp_by_stock = {
        str(sc).strip(): str(cc).strip() for sc, cc in corp_rows if sc and cc
    }
    by_year_eq: dict[int, dict[str, tuple[float, str]]] = {}
    backups_by_key: dict[tuple[str, int, str], QuarterlyPitRecord] = {}
    for yr, sc, fs_div, rcept_no, rcept_dt, oi, eq, liab, dr in annual_rows:
        code = str(sc).strip()
        if code not in common_codes:
            continue
        fs = str(fs_div).strip()
        if eq is not None:
            prev = by_year_eq.setdefault(int(yr), {}).get(code)
            if prev is None or (prev[1] != "CFS" and fs == "CFS"):
                by_year_eq[int(yr)][code] = (float(eq), fs)
        backups_by_key[(code, int(yr), fs)] = QuarterlyPitRecord(
            code=code,
            bsns_year=int(yr),
            reprt_code="11011",
            fs_div=fs,
            rcept_no=str(rcept_no).strip(),
            available_date=rcept_dt,
            operating_income=float(oi) if oi is not None else None,
            operating_income_prev=None,
            operating_income_add=None,
            operating_income_prev_add=None,
            equity=float(eq) if eq is not None else None,
            liabilities=float(liab) if liab is not None else None,
            debt_ratio=float(dr) if dr is not None else None,
        )

    seed_set: set[str] = set()
    for cmap in by_year_eq.values():
        ranked = sorted(cmap.items(), key=lambda kv: kv[1][0], reverse=True)[
            : query_cfg.seed_top_n
        ]
        seed_set.update(c for c, _ in ranked)

    seed_codes = sorted(c for c in seed_set if c in corp_by_stock)
    events = [
        FilingEventKey(str(sc).strip(), int(yr), str(rc).strip())
        for sc, yr, rc in event_rows
        if str(sc).strip() in seed_set
    ]
    return _DbSeedBundle(
        seed_codes=seed_codes,
        corp_by_stock=corp_by_stock,
        events=events,
        annual_backups=list(backups_by_key.values()),
    )


async def _request_opendart_json(
    client: httpx.AsyncClient,
    endpoint: str,
    params: Mapping[str, Any],
) -> dict[str, Any]:
    """OpenDART JSON 엔드포인트를 지수 백오프 재시도로 안전 조회한다."""
    for attempt in range(_MAX_HTTP_RETRIES):
        try:
            resp = await client.get(f"{OPENDART_BASE_URL}/{endpoint}", params=params, timeout=30.0)
            if resp.status_code == _HTTP_TOO_MANY_REQUESTS:
                raise DartRateLimitError()
            if resp.status_code >= _HTTP_SERVER_ERR_MIN and attempt + 1 < _MAX_HTTP_RETRIES:
                await asyncio.sleep(1.0 * (2**attempt))
                continue
            return dict(resp.json())
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning(
                "OpenDART 요청 일시 오류 endpoint=%s attempt=%d type=%s",
                endpoint,
                attempt + 1,
                type(exc).__name__,
            )
            if attempt + 1 < _MAX_HTTP_RETRIES:
                await asyncio.sleep(1.0 * (2**attempt))
            else:
                return {"status": "999", "message": "HTTP retry exhausted"}
    return {"status": "999", "message": "HTTP retry exhausted"}


async def _fallback_single_accounts(
    client: httpx.AsyncClient,
    *,
    api_key: str,
    missing_keys: Sequence[FilingEventKey],
    corp_by_stock: Mapping[str, str],
    as_of: date,
) -> list[QuarterlyPitRecord]:
    """배치 누락/후행 정정 건을 ``fnlttSinglAcntAll``(CFS->OFS)로 제한 보충한다."""
    out: list[QuarterlyPitRecord] = []
    calls = 0
    for item in missing_keys:
        if calls >= _MAX_FALLBACK_SINGL_CALLS:
            break
        corp_code = corp_by_stock.get(item.stock_code)
        if not corp_code:
            continue
        for fs_div in ("CFS", "OFS"):
            if calls >= _MAX_FALLBACK_SINGL_CALLS:
                break
            calls += 1
            payload = await _request_opendart_json(
                client,
                "fnlttSinglAcntAll.json",
                {
                    "crtfc_key": api_key,
                    "corp_code": corp_code,
                    "bsns_year": item.bsns_year,
                    "reprt_code": item.reprt_code,
                    "fs_div": fs_div,
                },
            )
            status = str(payload.get("status", "")).strip()
            if status == "020":
                raise DartQuotaApiError("020", "OpenDART daily quota exceeded")
            if pace := _DEFAULT_DART_PACE_S:
                await asyncio.sleep(pace)
            if status != "000":
                continue
            rows = payload.get("list") or []
            enriched = [
                {
                    **row,
                    "stock_code": item.stock_code,
                    "bsns_year": row.get("bsns_year", item.bsns_year),
                    "reprt_code": row.get("reprt_code", item.reprt_code),
                    "fs_div": row.get("fs_div", fs_div),
                }
                for row in rows
                if isinstance(row, Mapping)
            ]
            parsed = [r for r in parse_multi_acnt_rows(enriched) if r.available_date <= as_of]
            if parsed:
                out.extend(parsed)
                if parsed[0].operating_income is not None and parsed[0].equity is not None:
                    break
    return out


def _enrich_annual_prev_from_backups(
    records: Sequence[QuarterlyPitRecord],
) -> list[QuarterlyPitRecord]:
    """직전 연도 인과 공시(``available_date <=``)로 빈 ``operating_income_prev``를 보강한다."""
    annual_oi: dict[tuple[str, int, str], list[tuple[date, float]]] = {}
    for rec in records:
        if rec.reprt_code == "11011" and rec.operating_income is not None:
            annual_oi.setdefault((rec.code, rec.bsns_year, rec.fs_div), []).append(
                (rec.available_date, rec.operating_income)
            )
    for items in annual_oi.values():
        items.sort(key=lambda pair: pair[0])

    updated: list[QuarterlyPitRecord] = []
    for rec in records:
        prev_candidates = [
            pair
            for pair in annual_oi.get((rec.code, rec.bsns_year - 1, rec.fs_div), ())
            if pair[0] <= rec.available_date
        ]
        if (
            rec.reprt_code == "11011"
            and rec.operating_income_prev is None
            and prev_candidates
        ):
            updated.append(
                QuarterlyPitRecord(
                    code=rec.code,
                    bsns_year=rec.bsns_year,
                    reprt_code=rec.reprt_code,
                    fs_div=rec.fs_div,
                    rcept_no=rec.rcept_no,
                    available_date=rec.available_date,
                    operating_income=rec.operating_income,
                    operating_income_prev=prev_candidates[-1][1],
                    operating_income_add=rec.operating_income_add,
                    operating_income_prev_add=rec.operating_income_prev_add,
                    equity=rec.equity,
                    liabilities=rec.liabilities,
                    debt_ratio=rec.debt_ratio,
                    currency=rec.currency,
                )
            )
        else:
            updated.append(rec)
    return updated


async def _run_dart_stage(args: argparse.Namespace, as_of: date) -> dict[str, object]:
    """Step 0-A: OpenDART ``fnlttMultiAcnt`` 분기 재무 수집·보충 및 매니페스트 저장."""
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    api_key = require_dart_api_key()
    db_url = os.environ.get("DART_DB_URL") or os.environ.get("DB_URL") or ""
    if not db_url:
        raise SystemExit("DART_DB_URL or DB_URL is required for Step 0-A")

    common_codes = {
        path.stem
        for path in Path(args.stock_data).glob("*.pkl")
        if is_krx_common_stock_code(path.stem)
    }
    seed = await _load_seed_from_db(
        db_url,
        common_codes,
        _SeedQueryConfig(
            start_year=args.start_year,
            end_year=args.end_year,
            seed_top_n=args.seed_top_n,
            as_of=as_of,
        ),
    )
    corp_codes = [seed.corp_by_stock[c] for c in seed.seed_codes]
    q_years = list(range(max(_FIRST_QUARTERLY_YEAR, args.start_year), args.end_year + 1))

    async with httpx.AsyncClient() as client:

        async def _fetch_batch(chunk: list[str], yr: int, rc: str) -> dict[str, Any]:
            payload = await _request_opendart_json(
                client,
                "fnlttMultiAcnt.json",
                {
                    "crtfc_key": api_key,
                    "corp_code": ",".join(chunk),
                    "bsns_year": yr,
                    "reprt_code": rc,
                },
            )
            await asyncio.sleep(_DEFAULT_DART_PACE_S)
            return payload

        recs: list[QuarterlyPitRecord] = []
        if args.start_year < _FIRST_QUARTERLY_YEAR <= args.end_year + 1:
            recs.extend(
                await collect_quarterly_batches(
                    corp_codes=corp_codes,
                    years=[_FIRST_QUARTERLY_YEAR - 1],
                    reprt_codes=("11011",),
                    as_of=as_of,
                    fetch_batch=_fetch_batch,
                )
            )
        if q_years:
            recs.extend(
                await collect_quarterly_batches(
                    corp_codes=corp_codes,
                    years=q_years,
                    reprt_codes=REPRT_CODES_ALL,
                    as_of=as_of,
                    fetch_batch=_fetch_batch,
                )
            )

        # 2024년 이후 정정된 11011 연간 행은 Postgres as-of 백업으로 복원
        have_multi = {
            (r.code, r.bsns_year, r.reprt_code, r.fs_div)
            for r in recs
            if r.equity is not None and r.operating_income is not None
        }
        merged = list(recs)
        for bak in seed.annual_backups:
            if (bak.code, bak.bsns_year, bak.reprt_code, bak.fs_div) not in have_multi:
                merged.append(bak)
        merged = _enrich_annual_prev_from_backups(_dedupe_quarterly_records(merged))

        pit_top200_uni = compute_pit_equity_top_n_universe(
            merged,
            [date(yr, 5, 16) for yr in range(max(2016, args.start_year + 1), args.end_year + 1)],
            top_n=DEFAULT_PIT_EQUITY_TOP_N,
            valid_codes=common_codes,
        )
        pit_top200_codes = {c for members in pit_top200_uni.values() for c in members}
        have_valid = {
            (r.code, r.bsns_year, r.reprt_code)
            for r in merged
            if r.available_date <= as_of
            and r.equity is not None
            and r.operating_income is not None
        }
        missing_ev = [
            ev
            for ev in seed.events
            if ev.stock_code in pit_top200_codes
            and (ev.stock_code, ev.bsns_year, ev.reprt_code) not in have_valid
        ]
        if missing_ev:
            logger.info("Step 0-A 단건 보충 대상 이벤트 수=%d", len(missing_ev))
            extra = await _fallback_single_accounts(
                client,
                api_key=api_key,
                missing_keys=missing_ev,
                corp_by_stock=seed.corp_by_stock,
                as_of=as_of,
            )
            merged = _enrich_annual_prev_from_backups(_dedupe_quarterly_records(merged + extra))

    coverage = compute_dart_quarterly_coverage(
        merged, seed.events, pit_top_codes=pit_top200_codes, as_of=as_of
    )
    digest, manifest_path = save_dart_quarterly_export(
        merged, out_path=args.out_dart, as_of=as_of, coverage=coverage
    )
    return {
        "seed_codes": len(seed.seed_codes),
        "pit_top200_codes": len(pit_top200_codes),
        "record_count": len(merged),
        "coverage": round(coverage, _ROUND_DECIMALS),
        "out_dart": str(args.out_dart),
        "manifest_path": str(manifest_path),
        "sha256": digest,
    }


def _run_flow_stage(args: argparse.Namespace, start: date, end: date) -> dict[str, object]:
    """Step 0-B: PIT 자본총계 상위 200 대상 KIS 누락 수급 계획·백필 및 매니페스트 생성."""
    if not Path(args.out_dart).exists():
        raise SystemExit(f"Quarterly DART PIT file not found: {args.out_dart}")
    records = load_quarterly_pit_records(Path(args.out_dart), end=end)
    prices = _load_common_stock_prices(Path(args.stock_data))
    cal_days = [day for day in trading_days(prices) if start <= day <= end]
    rebal_days = resolve_quarterly_rebalance_dates(cal_days)

    plan = plan_h004_flow_backfill(
        prices=prices,
        records=records,
        rebalance_days=rebal_days,
        flow_cache_dir=Path(args.flow_cache),
        pit_equity_top_n=DEFAULT_PIT_EQUITY_TOP_N,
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

                async def _fetch(c: str, s: date, e: date) -> list[dict[str, Any]]:
                    return await _fetch_kis_span(ctx, c, s, e)

                return await backfill_missing_spans(
                    plan, out_dir=Path(args.flow_cache), fetch_span=_fetch
                )

        summary["backfill"] = asyncio.run(_run_kis())
    else:
        summary["backfill"] = {"saved_files": 0, "stopped_reason": None}

    post_plan = plan_h004_flow_backfill(
        prices=prices,
        records=records,
        rebalance_days=rebal_days,
        flow_cache_dir=Path(args.flow_cache),
        pit_equity_top_n=DEFAULT_PIT_EQUITY_TOP_N,
    )
    summary["post_avg_coverage"] = round(post_plan.avg_daily_coverage, _ROUND_DECIMALS)
    if post_plan.avg_daily_coverage < DEFAULT_MIN_FLOW_COVERAGE:
        raise SystemExit(
            f"PIT flow coverage {post_plan.avg_daily_coverage:.4f} below "
            f"{DEFAULT_MIN_FLOW_COVERAGE:.2f}"
        )
    manifest_sha = write_flow_manifest(Path(args.flow_cache), Path(args.out_flow_manifest))
    summary["manifest_path"] = str(args.out_flow_manifest)
    summary["manifest_sha256"] = manifest_sha
    return summary


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """CLI 인자를 파싱한다."""
    parser = argparse.ArgumentParser(description="H-004 Step 0 DART 분기 PIT 및 KIS 수급 백필")
    parser.add_argument("--stage", choices=("dart", "flow", "all"), default="all")
    parser.add_argument("--stock-data", type=Path, default=Path("data/shared_cache/krx_stocks_v3"))
    parser.add_argument("--flow-cache", type=Path, default=Path("data/flow_cache_oos"))
    parser.add_argument("--start", default="2016-05-16")
    parser.add_argument("--end", default="2023-12-31")
    parser.add_argument("--start-year", type=int, default=DEFAULT_START_YEAR)
    parser.add_argument("--end-year", type=int, default=DEFAULT_END_YEAR)
    parser.add_argument("--seed-top-n", type=int, default=DEFAULT_SEED_TOP_N)
    parser.add_argument(
        "--out-dart",
        type=Path,
        default=Path("data/exports/dart_pit_quarterly_h004_is.json"),
    )
    parser.add_argument(
        "--out-flow-manifest",
        type=Path,
        default=Path("data/exports/flow_cache_h004_is_manifest.json"),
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
    if args.stage in {"dart", "all"}:
        output["dart"] = asyncio.run(_run_dart_stage(args, end))
    if args.stage in {"flow", "all"}:
        output["flow"] = _run_flow_stage(args, start, end)
    return output


def main(argv: Sequence[str] | None = None) -> None:
    """Step 0 분기 DART PIT 및 KIS 수급 백필 엔트리포인트(OpenDART 18,000 가드)."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    args = _parse_args(argv)
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if not args.dry_run and args.stage in {"dart", "all"}:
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
