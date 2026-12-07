"""Step 0: PIT 유동성 상위 100 보통주 KIS 수급 누락 구간 인벤토리 및 병합 백필 CLI."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import math
import os
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
from dotenv import load_dotenv

from scripts.compare_kmomentum_s003 import trading_days
from scripts.run_edge_discovery import load_pit_records
from src.collector.investor_flow import (
    PitFundamentalRecord,
    _cache_path,
    load_flow_cache_slice,
)
from src.collector.kis_flow import DATE_COLUMN, normalize_kis_investor_rows
from src.collector.kis_gate import KisBlockedError, KisCallGate, KisDailyCapError
from src.collector.pit_universe_db import build_liquidity_pit_universe
from src.portfolio.hybrid_core import CORE_RISK_ETFS, REGIME_ETF, SAFE_HAVEN_ETFS

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

logger = logging.getLogger("autoresearchstock.backfill_pit_flow")

KRX_COMMON_CODE_LEN = 6
DEFAULT_TOP_N = 100
DEFAULT_MIN_ADTV20 = 10_000_000_000.0
DEFAULT_MAX_DEBT_RATIO = 200.0
DEFAULT_WARMUP_DAYS = 45
DEFAULT_MAX_GAP_DAYS = 60
DEFAULT_FLOW_BARS = 20
KIS_WINDOW_DAYS = 30
DATE_TOKEN_LEN = 8
MAX_RETRIES = 3
HTTP_TOO_MANY_REQUESTS = 429
HTTP_AUTH_BLOCKED = (401, 403)
TOKEN_REFRESH_MARGIN_S = 300.0
TOKEN_TTL_S = 23 * 3600.0
TOKEN_RATE_LIMIT_WAIT_S = 65.0
DELISTED_GRACE_DAYS = 30
PAPER_BASE_URL = "https://openapivts.koreainvestment.com:29443"
ETF_CONTAMINATION_BLOCKLIST: frozenset[str] = frozenset(
    (*CORE_RISK_ETFS, *SAFE_HAVEN_ETFS, REGIME_ETF)
)

SpanFetcher = Callable[[str, date, date], Awaitable[Sequence[Mapping[str, Any]]]]


@dataclass(frozen=True, slots=True)
class FlowBackfillPlan:
    """PIT 보통주 유니버스의 수급 보유 현황 및 누락 구간 백필 계획."""

    unique_pit_codes: int
    missing_codes: int
    delisted_missing_codes: int
    estimated_calls: int
    avg_daily_coverage: float
    min_daily_coverage: float
    missing_spans: dict[str, tuple[tuple[date, date], ...]]


def is_krx_common_stock_code(code: str) -> bool:
    """6자리 숫자 보통주(끝자리 ``0``)이며 코어 ETF 블록리스트가 아닌지 판정한다."""
    return (
        len(code) == KRX_COMMON_CODE_LEN
        and code.isdigit()
        and code.endswith("0")
        and code not in ETF_CONTAMINATION_BLOCKLIST
    )


def merge_date_spans(
    days: Sequence[date],
    *,
    warmup_days: int = DEFAULT_WARMUP_DAYS,
    max_gap_days: int = DEFAULT_MAX_GAP_DAYS,
) -> list[tuple[date, date]]:
    """출현 일자 목록에 워밍업을 앞당겨 붙이고 인접 구간(``<= max_gap_days``)을 병합한다."""
    if not days:
        return []
    unique_days = sorted(set(days))
    spans: list[tuple[date, date]] = []
    cur_start = unique_days[0] - timedelta(days=warmup_days)
    cur_end = unique_days[0]
    for day in unique_days[1:]:
        if (day - cur_end).days <= max_gap_days:
            cur_end = day
        else:
            spans.append((cur_start, cur_end))
            cur_start = day - timedelta(days=warmup_days)
            cur_end = day
    spans.append((cur_start, cur_end))
    return spans


def _normalize_price_dates(df: pd.DataFrame) -> pd.DatetimeIndex:
    """일봉 DataFrame 인덱스를 tz-naive 자정 기준 DatetimeIndex로 변환한다."""
    idx = pd.to_datetime(df.index, errors="coerce")
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Seoul").tz_localize(None)
    return pd.DatetimeIndex(idx[~idx.isna()]).normalize().sort_values()


def _estimate_span_calls(span_start: date, span_end: date) -> int:
    """30일 윈도 기준 KIS 호출 횟수를 추정한다."""
    calendar_days = max(1, (span_end - span_start).days + 1)
    return math.ceil(calendar_days / KIS_WINDOW_DAYS)


def _is_ticker_covered_on_day(
    price_dates: pd.DatetimeIndex,
    flow_dates: frozenset[pd.Timestamp],
    day: date,
    *,
    required_bars: int = DEFAULT_FLOW_BARS,
) -> bool:
    """기준일 이하 최근 ``required_bars`` 거래일이 수급 캐시에 모두 있는지 O(log N)으로 확인한다."""
    if not flow_dates:
        return False
    pos = int(price_dates.searchsorted(pd.Timestamp(day), side="right"))
    if pos < required_bars:
        return False
    trailing = price_dates[pos - required_bars : pos]
    return all(bar_ts in flow_dates for bar_ts in trailing)


def _measure_uncovered_days(
    eligible_universe: Mapping[date, Sequence[str]],
    sorted_days: Sequence[date],
    price_dates_by_code: Mapping[str, pd.DatetimeIndex],
    flow_dates_by_code: Mapping[str, frozenset[pd.Timestamp]],
) -> tuple[dict[str, list[date]], list[float]]:
    """일자별 수급 미보유 종목 목록과 일별 커버리지 비율을 집계한다."""
    uncovered: dict[str, list[date]] = {}
    coverages: list[float] = []
    for day in sorted_days:
        day_codes = eligible_universe.get(day, ())
        if not day_codes:
            continue
        covered_cnt = 0
        for code in day_codes:
            if _is_ticker_covered_on_day(
                price_dates_by_code[code], flow_dates_by_code[code], day
            ):
                covered_cnt += 1
            else:
                uncovered.setdefault(code, []).append(day)
        coverages.append(covered_cnt / len(day_codes))
    return uncovered, coverages


def plan_missing_flow_spans(  # noqa: PLR0913 — PIT 수급 인벤토리 사전 등록 계약
    prices: Mapping[str, pd.DataFrame],
    pit_records: Sequence[PitFundamentalRecord],
    days: Sequence[date],
    *,
    flow_cache_dir: Path,
    top_n: int = DEFAULT_TOP_N,
    min_adtv20: float = DEFAULT_MIN_ADTV20,
    max_debt_ratio: float = DEFAULT_MAX_DEBT_RATIO,
    warmup_days: int = DEFAULT_WARMUP_DAYS,
    max_gap_days: int = DEFAULT_MAX_GAP_DAYS,
) -> FlowBackfillPlan:
    """PIT 유동성 상위 100 보통주 전체의 일별 수급 커버리지와 누락 구간을 산정한다."""
    del pit_records, max_debt_ratio
    sorted_days = sorted(days)
    if not sorted_days:
        return FlowBackfillPlan(0, 0, 0, 0, 1.0, 1.0, {})

    common_prices = {c: df for c, df in prices.items() if is_krx_common_stock_code(c)}
    liq_universe = build_liquidity_pit_universe(
        common_prices, sorted_days, top_n=top_n, min_adtv20=min_adtv20
    )
    all_codes = sorted({c for codes in liq_universe.values() for c in codes})
    if not all_codes:
        return FlowBackfillPlan(0, 0, 0, 0, 1.0, 1.0, {})

    slice_start = sorted_days[0] - timedelta(days=warmup_days)
    slice_end = sorted_days[-1]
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

    uncovered, daily_coverages = _measure_uncovered_days(
        liq_universe, sorted_days, price_dates_by_code, flow_dates_by_code
    )

    missing_spans: dict[str, tuple[tuple[date, date], ...]] = {}
    delisted_missing = 0
    estimated_calls = 0
    delisted_cutoff = sorted_days[-1] - timedelta(days=DELISTED_GRACE_DAYS)
    for code, miss_days in sorted(uncovered.items()):
        spans = tuple(
            merge_date_spans(miss_days, warmup_days=warmup_days, max_gap_days=max_gap_days)
        )
        missing_spans[code] = spans
        estimated_calls += sum(_estimate_span_calls(s, e) for s, e in spans)
        if price_dates_by_code[code][-1].date() < delisted_cutoff:
            delisted_missing += 1

    avg_cov = sum(daily_coverages) / len(daily_coverages) if daily_coverages else 1.0
    min_cov = min(daily_coverages) if daily_coverages else 1.0
    return FlowBackfillPlan(
        unique_pit_codes=len(all_codes),
        missing_codes=len(missing_spans),
        delisted_missing_codes=delisted_missing,
        estimated_calls=estimated_calls,
        avg_daily_coverage=avg_cov,
        min_daily_coverage=min_cov,
        missing_spans=missing_spans,
    )


def _resolve_kis_base_url() -> str:
    """환경변수 또는 모의투자 기본 KIS 도메인을 반환한다."""
    configured = os.environ.get("KIS_BASE_URL", "").strip()
    return configured or PAPER_BASE_URL


def _resolve_kis_token(base_url: str) -> tuple[str, str, str]:
    """환경변수에서 KIS 키를 읽어 토큰을 발급받거나 임시 캐시에서 재사용한다."""
    appkey = os.environ.get("KIS_APP_KEY", "").strip()
    appsecret = os.environ.get("KIS_APP_SECRET", "").strip()
    if not appkey or not appsecret:
        raise RuntimeError("KIS_APP_KEY and KIS_APP_SECRET must be configured")

    token_cache = Path(tempfile.gettempdir()) / "autoresearchstock_kis_token_cache.json"
    if token_cache.exists():
        try:
            cached = json.loads(token_cache.read_text(encoding="utf-8"))
            if (
                cached.get("appkey") == appkey
                and float(cached.get("expires_at", 0.0)) > time.time() + TOKEN_REFRESH_MARGIN_S
            ):
                return str(cached["token"]), appkey, appsecret
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.debug("KIS 토큰 캐시 재사용 불가: %s", exc)

    for attempt in range(2):
        try:
            response = httpx.post(
                f"{base_url}/oauth2/tokenP",
                json={"grant_type": "client_credentials", "appkey": appkey, "appsecret": appsecret},
                timeout=20.0,
            )
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("KIS 토큰 요청 일시 오류 attempt=%d: %s", attempt + 1, exc)
            if attempt == 0:
                time.sleep(1.0)
                continue
            raise RuntimeError(f"KIS token request failed: {exc}") from exc
        if payload.get("access_token"):
            token = str(payload["access_token"])
            token_cache.write_text(
                json.dumps(
                    {
                        "appkey": appkey,
                        "token": token,
                        "expires_at": time.time() + TOKEN_TTL_S,
                    }
                ),
                encoding="utf-8",
            )
            return token, appkey, appsecret
        if payload.get("error_code") == "EGW00133" and attempt == 0:
            logger.warning("KIS 토큰 발급 제한으로 65초 대기합니다.")
            time.sleep(TOKEN_RATE_LIMIT_WAIT_S)
            continue
        raise RuntimeError(f"KIS token failed: {payload.get('error_code')}")
    raise RuntimeError("KIS token failed")


@dataclass(frozen=True, slots=True)
class _KisFetchContext:
    """KIS 수급 API 호출에 공유되는 클라이언트·게이트·인증 컨텍스트."""

    client: httpx.AsyncClient
    gate: KisCallGate
    base_url: str
    token: str
    appkey: str
    appsecret: str


async def _fetch_kis_window(
    ctx: _KisFetchContext,
    ticker: str,
    anchor: date,
) -> list[dict[str, Any]]:
    """KIS 종목별 투자자매매동향 일별 API(FHPTJ04160001) 단일 30일 윈도를 조회한다."""
    payload: dict[str, Any] = {}
    for attempt in range(MAX_RETRIES):
        await ctx.gate.acquire()
        try:
            response = await ctx.client.get(
                f"{ctx.base_url}/uapi/domestic-stock/v1/quotations/investor-trade-by-stock-daily",
                headers={
                    "authorization": f"Bearer {ctx.token}",
                    "appkey": ctx.appkey,
                    "appsecret": ctx.appsecret,
                    "tr_id": "FHPTJ04160001",
                    "custtype": "P",
                },
                params={
                    "FID_COND_MRKT_DIV_CODE": "J",
                    "FID_INPUT_ISCD": ticker,
                    "FID_INPUT_DATE_1": anchor.strftime("%Y%m%d"),
                    "FID_ORG_ADJ_PRC": "",
                    "FID_ETC_CLS_CODE": "",
                },
                timeout=30.0,
            )
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning(
                "KIS 수급 요청 일시 오류 ticker=%s anchor=%s attempt=%d: %s",
                ticker,
                anchor,
                attempt + 1,
                exc,
            )
            if attempt + 1 < MAX_RETRIES:
                await asyncio.sleep(0.5 * (2**attempt))
            continue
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
        logger.warning(
            "KIS 수급 조회 실패 ticker=%s anchor=%s code=%s",
            ticker,
            anchor,
            payload.get("msg_cd"),
        )
        return []
    return list(payload.get("output2") or [])


async def _fetch_kis_span(
    ctx: _KisFetchContext,
    ticker: str,
    span_start: date,
    span_end: date,
) -> list[dict[str, Any]]:
    """구간 ``[span_start, span_end]``를 30일 윈도로 역순 순회하며 수급 행을 수집한다."""
    rows: dict[str, dict[str, Any]] = {}
    anchor = span_end
    while anchor >= span_start:
        window = await _fetch_kis_window(ctx, ticker, anchor)
        for row in window:
            raw_date = str(row.get(DATE_COLUMN, ""))
            if len(raw_date) != DATE_TOKEN_LEN or not raw_date.isdigit():
                continue
            row_date = date(int(raw_date[:4]), int(raw_date[4:6]), int(raw_date[6:8]))
            if span_start <= row_date <= span_end:
                rows[raw_date] = row
        anchor -= timedelta(days=KIS_WINDOW_DAYS)
    return list(rows.values())


async def backfill_missing_spans(
    plan: FlowBackfillPlan,
    *,
    out_dir: Path,
    fetch_span: SpanFetcher,
) -> dict[str, object]:
    """누락 구간을 순회하며 pkl 캐시로 저장하고 일일 한도/차단 시 안전하게 중단한다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    saved_files = 0
    skipped_files = 0
    empty_spans = 0
    total_rows = 0
    stopped_reason: str | None = None

    for code, spans in sorted(plan.missing_spans.items()):
        for span_start, span_end in spans:
            target_path = _cache_path(
                str(out_dir), code, span_start.strftime("%Y%m%d"), span_end.strftime("%Y%m%d")
            )
            if target_path.exists():
                skipped_files += 1
                continue
            try:
                rows = await fetch_span(code, span_start, span_end)
            except KisDailyCapError:
                stopped_reason = "daily_cap"
                break
            except KisBlockedError:
                stopped_reason = "blocked"
                break
            frame = normalize_kis_investor_rows(rows)
            if frame.empty:
                empty_spans += 1
                continue
            tmp_path = target_path.with_suffix(".pkl.tmp")
            try:
                frame.to_pickle(tmp_path)
                tmp_path.replace(target_path)
            except BaseException:
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
                raise
            saved_files += 1
            total_rows += len(frame)
        if stopped_reason is not None:
            break

    return {
        "saved_files": saved_files,
        "skipped_files": skipped_files,
        "empty_spans": empty_spans,
        "total_rows": total_rows,
        "stopped_reason": stopped_reason,
    }


def write_flow_manifest(cache_dir: Path, out_path: Path) -> str:
    """수급 캐시 디렉터리의 결정적 파일 체크섬 매니페스트를 작성하고 SHA-256을 반환한다."""
    files_meta: list[dict[str, object]] = []
    for path in sorted(cache_dir.glob("*.pkl")):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        files_meta.append(
            {
                "name": path.name,
                "bytes": path.stat().st_size,
                "file_sha256": digest,
            }
        )
    canonical = json.dumps(
        {"file_count": len(files_meta), "files": files_meta},
        sort_keys=True,
        separators=(",", ":"),
    )
    overall_sha = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    payload = {
        "schema_version": "1",
        "cache_dir": str(cache_dir),
        "file_count": len(files_meta),
        "sha256": overall_sha,
        "files": files_meta,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return overall_sha


def _load_common_stock_prices(stock_dir: Path) -> dict[str, pd.DataFrame]:
    """주식 캐시 디렉터리에서 KRX 보통주 pkl만 적재한다."""
    prices: dict[str, pd.DataFrame] = {}
    for path in sorted(stock_dir.glob("*.pkl")):
        code = path.stem
        if not is_krx_common_stock_code(code):
            continue
        frame = pd.read_pickle(path)
        if isinstance(frame, pd.DataFrame) and not frame.empty:
            prices[code] = frame
    return prices


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """CLI 인자를 파싱한다."""
    parser = argparse.ArgumentParser(description="Step 0 PIT 보통주 KIS 수급 백필 CLI")
    parser.add_argument("--stock-data", type=Path, required=True, help="주식 pkl 캐시 디렉터리")
    parser.add_argument("--pit-file", type=Path, required=True, help="DART PIT JSON 경로")
    parser.add_argument("--flow-cache", type=Path, required=True, help="수급 pkl 캐시 디렉터리")
    parser.add_argument("--start", default="2016-04-01", help="평가 시작일 (YYYY-MM-DD)")
    parser.add_argument("--end", default="2023-12-31", help="평가 종료일 (YYYY-MM-DD)")
    parser.add_argument("--top-n", type=int, default=DEFAULT_TOP_N)
    parser.add_argument("--min-adtv20", type=float, default=DEFAULT_MIN_ADTV20)
    parser.add_argument("--max-debt-ratio", type=float, default=DEFAULT_MAX_DEBT_RATIO)
    parser.add_argument("--dry-run", action="store_true", help="API 호출 없이 인벤토리만 출력")
    parser.add_argument(
        "--manifest-out",
        type=Path,
        default=Path("data/exports/flow_cache_h002_is_manifest.json"),
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """PIT 수급 인벤토리 산정 후(dry-run 제외) 누락 구간 KIS 백필 및 매니페스트를 생성한다."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    args = _parse_args(argv)
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    prices = _load_common_stock_prices(args.stock_data)
    days = [day for day in trading_days(prices) if start <= day <= end]
    pit_records = load_pit_records(str(args.pit_file))

    plan = plan_missing_flow_spans(
        prices,
        pit_records,
        days,
        flow_cache_dir=args.flow_cache,
        top_n=args.top_n,
        min_adtv20=args.min_adtv20,
        max_debt_ratio=args.max_debt_ratio,
    )
    summary: dict[str, object] = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "unique_pit_codes": plan.unique_pit_codes,
        "missing_codes": plan.missing_codes,
        "delisted_missing_codes": plan.delisted_missing_codes,
        "estimated_calls": plan.estimated_calls,
        "avg_daily_coverage": round(plan.avg_daily_coverage, 4),
        "min_daily_coverage": round(plan.min_daily_coverage, 4),
        "dry_run": bool(args.dry_run),
    }
    if args.dry_run:
        sys.stdout.write(json.dumps(summary, ensure_ascii=False) + "\n")
        return

    if plan.missing_codes > 0:
        base_url = _resolve_kis_base_url()
        token, appkey, appsecret = _resolve_kis_token(base_url)
        gate = KisCallGate()

        async def _run() -> dict[str, object]:
            async with httpx.AsyncClient() as client:
                ctx = _KisFetchContext(
                    client=client,
                    gate=gate,
                    base_url=base_url,
                    token=token,
                    appkey=appkey,
                    appsecret=appsecret,
                )

                async def _fetch(
                    code: str, span_start: date, span_end: date
                ) -> list[dict[str, Any]]:
                    return await _fetch_kis_span(ctx, code, span_start, span_end)

                return await backfill_missing_spans(
                    plan, out_dir=args.flow_cache, fetch_span=_fetch
                )

        summary["backfill"] = asyncio.run(_run())
    else:
        summary["backfill"] = {
            "saved_files": 0,
            "skipped_files": 0,
            "empty_spans": 0,
            "total_rows": 0,
            "stopped_reason": None,
        }

    manifest_sha = write_flow_manifest(args.flow_cache, args.manifest_out)
    summary["manifest_path"] = str(args.manifest_out)
    summary["manifest_sha256"] = manifest_sha
    sys.stdout.write(json.dumps(summary, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
