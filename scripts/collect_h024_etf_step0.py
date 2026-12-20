"""H-024 KRX 섹터·스타일 ETF Step0 IS 일봉 수집(KIS `KisCallGate`, OOS 봉인).

- 수집 기간: `2015-01-02 ~ 2023-12-31` (IS 전용, 종료일 초과 데이터 저장 금지).
- 후보군: 국내 주식형 광의·섹터·스타일 ETF 사전 후보 목록(수익률 기반 선택 금지).
- KIS `FHKST03010100` 일봉(`FID_ORG_ADJ_PRC="0"` 수정주가, `FID_PERIOD_DIV_CODE="D"`)
  을 100행 페이지네이션으로 조회하고 `KisCallGate`(간격·지터·일일 20,000 상한·쿨다운)를
  모든 시도에 적용한다.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import structlog

from scripts.backfill_pit_flow import (
    HTTP_AUTH_BLOCKED,
    HTTP_TOO_MANY_REQUESTS,
    MAX_RETRIES,
    TOKEN_RATE_LIMIT_WAIT_S,
    _resolve_kis_base_url,
    _resolve_kis_token,
)
from src.collector.investor_flow import normalize_datetime_frame_index
from src.collector.kis_gate import KisBlockedError, KisCallGate, KisDailyCapError

KIS_TR_PRICE = "FHKST03010100"
PAGE_ROWS = 100
DEFAULT_START = date(2015, 1, 2)
DEFAULT_END = date(2023, 12, 31)
DEFAULT_OUT_DIR = Path("data/shared_cache/krx_etf_h024_is")
DEFAULT_MANIFEST = Path("data/exports/h024_etf_step0_manifest.json")
IS_SEAL_END = date(2023, 12, 31)
BACKOFF_BASE_S = 0.5
DATE_TOKEN_LEN = 8
REQUIRED_COLUMNS = ("open", "high", "low", "close", "volume")
logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class EtfCandidate:
    """H-024 후보 ETF 메타데이터."""

    code: str
    name: str
    category: str


# Step0 사전 후보군(상장일·유동성 필터 전; 수익률/과거 성과로 선택하지 않음).
CANDIDATES: tuple[EtfCandidate, ...] = (
    EtfCandidate("069500", "KODEX 200", "broad"),
    EtfCandidate("102110", "TIGER 200", "broad"),
    EtfCandidate("229200", "KODEX 코스닥150", "broad"),
    EtfCandidate("091160", "KODEX 반도체", "sector"),
    EtfCandidate("091170", "KODEX 은행", "sector"),
    EtfCandidate("091180", "KODEX 자동차", "sector"),
    EtfCandidate("102960", "KODEX 기계장비", "sector"),
    EtfCandidate("102970", "KODEX 증권", "sector"),
    EtfCandidate("117460", "KODEX 에너지화학", "sector"),
    EtfCandidate("117680", "KODEX 철강", "sector"),
    EtfCandidate("117700", "KODEX 건설", "sector"),
    EtfCandidate("140700", "KODEX 보험", "sector"),
    EtfCandidate("140710", "KODEX 운송", "sector"),
    EtfCandidate("139220", "TIGER 200 건설", "sector"),
    EtfCandidate("139230", "TIGER 200 중공업", "sector"),
    EtfCandidate("139240", "TIGER 200 철강소재", "sector"),
    EtfCandidate("139250", "TIGER 200 에너지화학", "sector"),
    EtfCandidate("139260", "TIGER 200 IT", "sector"),
    EtfCandidate("139270", "TIGER 200 금융", "sector"),
    EtfCandidate("139280", "TIGER 경기방어", "sector"),
    EtfCandidate("139290", "TIGER 200 경기소비재", "sector"),
    EtfCandidate("227540", "TIGER 200 헬스케어", "sector"),
    EtfCandidate("227550", "TIGER 200 산업재", "sector"),
    EtfCandidate("227560", "TIGER 200 생활소비재", "sector"),
    EtfCandidate("104530", "KOSEF 고배당", "style"),
    EtfCandidate("161510", "ARIRANG 고배당주", "style"),
    EtfCandidate("147970", "TIGER 모멘텀", "style"),
    EtfCandidate("174350", "TIGER 로우볼", "style"),
    EtfCandidate("143460", "KINDEX 밸류대형", "style"),
    EtfCandidate("145850", "TREX 펀더멘탈 200", "style"),
    EtfCandidate("227570", "TIGER 우량가치", "style"),
    EtfCandidate("210780", "TIGER 코스피고배당", "style"),
    EtfCandidate("211560", "TIGER 배당성장", "style"),
    EtfCandidate("211900", "KODEX 배당성장", "style"),
    EtfCandidate("192720", "파워 고배당저변동성", "style"),
    EtfCandidate("215620", "흥국 S&P코리아로우볼", "style"),
    EtfCandidate("226980", "KODEX 200 중소형", "style"),
)


def _atomic_write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp")
    try:
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _parse_yyyymmdd(token: object) -> date | None:
    text = str(token or "").strip()
    if len(text) != DATE_TOKEN_LEN or not text.isdigit():
        return None
    try:
        return date(int(text[:4]), int(text[4:6]), int(text[6:8]))
    except ValueError:
        return None


def _parse_positive_float(raw: object, *, allow_zero: bool = False) -> float | None:
    if raw is None:
        return None
    try:
        value = float(str(raw).replace(",", "").strip())
    except ValueError:
        return None
    if not (value >= 0.0 if allow_zero else value > 0.0):
        return None
    return value


def normalize_kis_daily_rows(
    rows: list[dict[str, Any]],
    *,
    start: date,
    end: date,
) -> pd.DataFrame:
    """KIS `output2` 일봉 행을 정렬된 OHLCV DataFrame으로 변환한다."""
    parsed: dict[pd.Timestamp, dict[str, float]] = {}
    for row in rows:
        day = _parse_yyyymmdd(row.get("stck_bsop_date"))
        if day is None or not (start <= day <= end):
            continue
        open_px = _parse_positive_float(row.get("stck_oprc"))
        high_px = _parse_positive_float(row.get("stck_hgpr"))
        low_px = _parse_positive_float(row.get("stck_lwpr"))
        close_px = _parse_positive_float(row.get("stck_clpr"))
        volume = _parse_positive_float(row.get("acml_vol"), allow_zero=True)
        if (
            open_px is None
            or high_px is None
            or low_px is None
            or close_px is None
            or volume is None
        ):
            continue
        parsed[pd.Timestamp(day)] = {
            "open": float(open_px),
            "high": float(high_px),
            "low": float(low_px),
            "close": float(close_px),
            "volume": float(volume),
        }
    if not parsed:
        return pd.DataFrame(columns=list(REQUIRED_COLUMNS), dtype=float)
    frame = pd.DataFrame.from_dict(parsed, orient="index").sort_index()
    frame.index.name = "date"
    return frame[list(REQUIRED_COLUMNS)].astype(float)


async def _fetch_price_page(  # noqa: PLR0913 — KIS 요청 컨텍스트 인자 묶음
    client: httpx.AsyncClient,
    gate: KisCallGate,
    *,
    base_url: str,
    token: str,
    appkey: str,
    appsecret: str,
    ticker: str,
    start: date,
    end: date,
) -> list[dict[str, Any]]:
    """단일 KIS 일봉 페이지(최대 100거래일)를 조회한다. 모든 재시도는 gate 경유."""
    payload: dict[str, Any] = {}
    for attempt in range(MAX_RETRIES):
        await gate.acquire()
        try:
            response = await client.get(
                f"{base_url}/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice",
                headers={
                    "authorization": f"Bearer {token}",
                    "appkey": appkey,
                    "appsecret": appsecret,
                    "tr_id": KIS_TR_PRICE,
                    "custtype": "P",
                },
                params={
                    "FID_COND_MRKT_DIV_CODE": "J",
                    "FID_INPUT_ISCD": ticker,
                    "FID_INPUT_DATE_1": start.strftime("%Y%m%d"),
                    "FID_INPUT_DATE_2": end.strftime("%Y%m%d"),
                    "FID_PERIOD_DIV_CODE": "D",
                    "FID_ORG_ADJ_PRC": "0",
                },
                timeout=30.0,
            )
            payload = dict(response.json())
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning(
                "h024_kis_price_retry",
                ticker=ticker,
                attempt=attempt + 1,
                error_type=type(exc).__name__,
            )
            if attempt + 1 < MAX_RETRIES:
                await asyncio.sleep(BACKOFF_BASE_S * (2**attempt))
                continue
            raise RuntimeError(f"KIS daily price HTTP error for {ticker}") from exc
        msg_cd = payload.get("msg_cd")
        if response.status_code == HTTP_TOO_MANY_REQUESTS or msg_cd == "EGW00201":
            gate.record_throttle()
            continue
        if msg_cd == "EGW00133":
            gate.record_throttle(TOKEN_RATE_LIMIT_WAIT_S)
            continue
        if response.status_code in HTTP_AUTH_BLOCKED or msg_cd in {"EGW00103", "EGW00104"}:
            gate.record_block()
            raise KisBlockedError(str(msg_cd))
        break
    if payload.get("rt_cd") != "0":
        raise RuntimeError(
            f"KIS daily price API error for {ticker}: "
            f"rt_cd={payload.get('rt_cd')!r} msg_cd={payload.get('msg_cd')!r}"
        )
    return [row for row in (payload.get("output2") or []) if isinstance(row, dict)]


async def fetch_daily_rows(  # noqa: PLR0913 — KIS 요청 컨텍스트 인자 묶음
    client: httpx.AsyncClient,
    gate: KisCallGate,
    *,
    base_url: str,
    token: str,
    appkey: str,
    appsecret: str,
    ticker: str,
    start: date,
    end: date,
) -> list[dict[str, Any]]:
    """100행 상한을 역순 페이지네이션으로 순회해 일봉 전체를 수집한다."""
    rows_by_date: dict[str, dict[str, Any]] = {}
    cur_end = end
    while cur_end >= start:
        batch = await _fetch_price_page(
            client,
            gate,
            base_url=base_url,
            token=token,
            appkey=appkey,
            appsecret=appsecret,
            ticker=ticker,
            start=start,
            end=cur_end,
        )
        if not batch:
            break
        earliest: date | None = None
        for row in batch:
            token_date = str(row.get("stck_bsop_date", "")).strip()
            obs = _parse_yyyymmdd(token_date)
            if obs is None or not (start <= obs <= cur_end):
                continue
            rows_by_date[token_date] = row
            if earliest is None or obs < earliest:
                earliest = obs
        if len(batch) < PAGE_ROWS or earliest is None or earliest <= start:
            break
        cur_end = earliest - timedelta(days=1)
    return [rows_by_date[key] for key in sorted(rows_by_date)]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1_048_576), b""):
            h.update(chunk)
    return h.hexdigest()


async def collect(  # noqa: PLR0913 — 수집 실행 옵션 묶음
    candidates: list[EtfCandidate],
    *,
    out_dir: Path,
    manifest_path: Path,
    start: date,
    end: date,
    gate: KisCallGate,
) -> dict[str, Any]:
    """후보 ETF 일봉을 수집하고 IS 봉인·무결성 검사를 수행한다."""
    if end > IS_SEAL_END:
        raise SystemExit(f"H-024 Step0 collection is IS-sealed: end {end} > {IS_SEAL_END}")
    base_url = _resolve_kis_base_url()
    token, appkey, appsecret = _resolve_kis_token(base_url)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "hypothesis_id": "H-024",
        "stage": "step0_is",
        "source": "kis_fhkst03010100_daily_adj0",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "is_seal_end": IS_SEAL_END.isoformat(),
        "symbols": {},
        "missing": [],
        "errors": [],
    }
    async with httpx.AsyncClient() as client:
        for cand in candidates:
            try:
                rows = await fetch_daily_rows(
                    client,
                    gate,
                    base_url=base_url,
                    token=token,
                    appkey=appkey,
                    appsecret=appsecret,
                    ticker=cand.code,
                    start=start,
                    end=end,
                )
            except KisBlockedError as exc:
                manifest["errors"].append({"code": cand.code, "error": f"blocked:{exc}"})
                break
            except KisDailyCapError as exc:
                manifest["errors"].append({"code": cand.code, "error": f"daily_cap:{exc}"})
                break
            except RuntimeError as exc:
                manifest["errors"].append({"code": cand.code, "error": str(exc)})
                logger.warning("h024_etf_fetch_error", code=cand.code, error=str(exc))
                continue
            frame = normalize_kis_daily_rows(rows, start=start, end=end)
            if frame.empty:
                manifest["missing"].append(cand.code)
                logger.info("h024_etf_empty", code=cand.code, name=cand.name)
                continue
            norm = normalize_datetime_frame_index(frame)
            if norm.empty or norm.index.max().date() > IS_SEAL_END:
                manifest["errors"].append({"code": cand.code, "error": "oos_or_empty"})
                continue
            path = out_dir / f"{cand.code}.pkl"
            norm.to_pickle(path)
            manifest["symbols"][cand.code] = {
                "name": cand.name,
                "category": cand.category,
                "rows": len(norm),
                "first": norm.index.min().date().isoformat(),
                "last": norm.index.max().date().isoformat(),
                "sha256": _sha256_file(path),
            }
            logger.info(
                "h024_etf_saved",
                code=cand.code,
                name=cand.name,
                rows=len(norm),
                first=norm.index.min().date().isoformat(),
                last=norm.index.max().date().isoformat(),
            )
    manifest["collected_count"] = len(manifest["symbols"])
    manifest["kis_gate_calls_today"] = gate._load().get("calls", 0)  # noqa: SLF001
    _atomic_write_json(manifest_path, manifest)
    return manifest


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Collect H-024 candidate ETF IS daily data")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--start", default=DEFAULT_START.isoformat())
    parser.add_argument("--end", default=DEFAULT_END.isoformat())
    parser.add_argument("--codes", default="", help="comma-separated subset for targeted fetch")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    subset = {c.strip() for c in args.codes.split(",") if c.strip()}
    candidates = [c for c in CANDIDATES if not subset or c.code in subset]
    if not candidates:
        raise SystemExit("no matching candidates")
    gate = KisCallGate()
    manifest = asyncio.run(
        collect(
            candidates,
            out_dir=args.out_dir,
            manifest_path=args.manifest,
            start=start,
            end=end,
            gate=gate,
        )
    )
    sys.stdout.write(
        json.dumps(
            {
                "collected": manifest["collected_count"],
                "missing": manifest["missing"],
                "errors": manifest["errors"],
                "kis_gate_calls_today": manifest["kis_gate_calls_today"],
            },
            ensure_ascii=False,
        )
        + "\n"
    )


if __name__ == "__main__":
    main(sys.argv[1:])
