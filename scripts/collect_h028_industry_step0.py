"""H-028 Step0 KIS 업종분류 수집기(ADR-038 준수).

- 대상: `data/exports/h028_industry_targets.json`의 고정 종목 리스트(276개).
- API: KIS `inquire-price` (`FHKST01010100`)의 `bstp_kor_isnm`(현재 업종분류).
- 모든 HTTP 시도는 `KisCallGate` 경유(간격·지터·일일 20,000 상한·쿨다운).
- 체크포인트 원자 저장·재개, 종료 후 JSON + SHA-256 manifest 생성.
- 시크릿은 `.env`에서만 읽고 로그·산출물에 기록하지 않는다.
- 현재 업종분류는 PIT가 아니므로 Step0 진단 문서에 한계를 명시한다.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import structlog
from dotenv import load_dotenv

from src.collector.kis_gate import KisBlockedError, KisCallGate, KisDailyCapError

KST = timezone(timedelta(hours=9))
KIS_TR_PRICE = "FHKST01010100"
KIS_PRICE_PATH = "/uapi/domestic-stock/v1/quotations/inquire-price"
TOKEN_PATH = "/oauth2/tokenP"
PAPER_BASE_URL = "https://openapivts.koreainvestment.com:29443"
DEFAULT_TARGETS = Path("data/exports/h028_industry_targets.json")
DEFAULT_OUT = Path("data/exports/h028_industry_map_kis.json")
DEFAULT_MANIFEST = Path("data/exports/h028_industry_map_kis.manifest.json")
DEFAULT_STATE = Path("data/kis_call_state.json")
MAX_RETRIES = 3
TOKEN_RATE_LIMIT_WAIT_S = 65.0
HTTP_OK = 200
HTTP_TOO_MANY_REQUESTS = 429
HTTP_SERVER_ERROR_MIN = 500
HTTP_SERVER_ERROR_MAX = 600
logger = structlog.get_logger(__name__)


def _atomic_write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp")
    try:
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=1, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1_048_576), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_industry(payload: object) -> str | None:
    """KIS inquire-price 응답에서 업종명(`bstp_kor_isnm`)만 추출한다."""
    if not isinstance(payload, dict):
        return None
    output = payload.get("output")
    if not isinstance(output, dict):
        return None
    raw = output.get("bstp_kor_isnm")
    if raw is None:
        return None
    text = str(raw).strip()
    return text or None


def _load_checkpoint(path: Path) -> dict[str, Any]:
    """기존 체크포인트를 읽거나 빈 체크포인트를 반환한다."""
    base: dict[str, Any] = {
        "schema_version": 1,
        "source": "KIS inquire-price FHKST01010100",
        "note": "current industry classification (not PIT)",
        "mapped": {},
        "errors": {},
    }
    if not path.is_file():
        return base
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return base
    if not isinstance(raw, dict):
        return base
    mapped = raw.get("mapped")
    errors = raw.get("errors")
    if isinstance(mapped, dict):
        base["mapped"] = {str(k): str(v) for k, v in mapped.items()}
    if isinstance(errors, dict):
        base["errors"] = {str(k): str(v) for k, v in errors.items()}
    return base


def _gate_call_counts(state_path: Path) -> tuple[int, int]:
    """게이트 상태에서 오늘 호출 수와 일일 상한을 읽는다(비밀값 없음)."""
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0, 20_000
    today = datetime.now(KST).date().isoformat()
    if str(raw.get("day")) != today:
        return 0, 20_000
    return int(raw.get("calls", 0)), 20_000


def _build_checkpoint(
    *,
    targets: Sequence[str],
    mapped: Mapping[str, str],
    errors: Mapping[str, str],
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "source": "KIS inquire-price FHKST01010100",
        "note": "current industry classification (not PIT); collected for H-028 Step0",
        "as_of": datetime.now(KST).date().isoformat(),
        "target_count": len(targets),
        "mapped_count": len(mapped),
        "error_count": len(errors),
        "coverage": round(len(mapped) / max(1, len(targets)), 4),
        "targets": list(targets),
        "mapped": dict(sorted(mapped.items())),
        "errors": dict(sorted(errors.items())),
    }


async def _issue_token(
    client: httpx.AsyncClient,
    gate: KisCallGate,
    *,
    base_url: str,
    appkey: str,
    appsecret: str,
) -> str:
    """KisCallGate 경유로 KIS 액세스 토큰을 발급한다(토큰 값 미로그)."""
    for attempt in range(2):
        await gate.acquire()
        try:
            response = await client.post(
                f"{base_url}{TOKEN_PATH}",
                json={"grant_type": "client_credentials", "appkey": appkey, "appsecret": appsecret},
                timeout=20.0,
            )
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("kis_token_http_error", attempt=attempt + 1, error=type(exc).__name__)
            if attempt == 0:
                await asyncio.sleep(1.0)
                continue
            raise RuntimeError("KIS token request failed") from exc
        if (
            response.status_code == HTTP_OK
            and isinstance(payload, dict)
            and payload.get("access_token")
        ):
            return str(payload["access_token"])
        msg_cd = ""
        if isinstance(payload, dict):
            msg_cd = str(payload.get("msg_cd") or payload.get("error_code") or "")
        if response.status_code == HTTP_TOO_MANY_REQUESTS or msg_cd == "EGW00201":
            gate.record_throttle()
            raise RuntimeError(f"KIS token throttled: status={response.status_code} code={msg_cd}")
        if msg_cd == "EGW00133" and attempt == 0:
            logger.warning("kis_token_rate_limit", wait_s=TOKEN_RATE_LIMIT_WAIT_S)
            await asyncio.sleep(TOKEN_RATE_LIMIT_WAIT_S)
            continue
        if response.status_code in (401, 403) or msg_cd in {"EGW00103", "EGW00104"}:
            gate.record_block()
            raise KisBlockedError(f"KIS auth blocked: status={response.status_code} code={msg_cd}")
        raise RuntimeError(f"KIS token failed: status={response.status_code} code={msg_cd}")
    raise RuntimeError("KIS token failed")


async def _fetch_industry(  # noqa: PLR0913
    client: httpx.AsyncClient,
    gate: KisCallGate,
    *,
    base_url: str,
    token: str,
    appkey: str,
    appsecret: str,
    code: str,
) -> tuple[str | None, str]:
    """단일 종목 업종명을 조회한다. 모든 시도는 gate.acquire()를 경유한다."""
    last_status = "unknown"
    for attempt in range(MAX_RETRIES):
        await gate.acquire()
        try:
            response = await client.get(
                f"{base_url}{KIS_PRICE_PATH}",
                headers={
                    "authorization": f"Bearer {token}",
                    "appkey": appkey,
                    "appsecret": appsecret,
                    "tr_id": KIS_TR_PRICE,
                    "custtype": "P",
                },
                params={"fid_cond_mrkt_div_code": "J", "fid_input_iscd": code},
                timeout=20.0,
            )
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            last_status = f"http_error:{type(exc).__name__}"
            logger.warning(
                "kis_industry_http_error",
                code=code,
                attempt=attempt + 1,
                error=type(exc).__name__,
            )
            if attempt + 1 < MAX_RETRIES:
                await asyncio.sleep(0.5 * (2**attempt))
            continue
        msg_cd = str(payload.get("msg_cd") or "") if isinstance(payload, dict) else ""
        if response.status_code == HTTP_OK:
            industry = _extract_industry(payload)
            if industry:
                return industry, "ok"
            return None, "empty_industry"
        if response.status_code == HTTP_TOO_MANY_REQUESTS or msg_cd == "EGW00201":
            gate.record_throttle()
            raise KisBlockedError(f"KIS throttle: status={response.status_code} code={msg_cd}")
        if msg_cd == "EGW00133":
            gate.record_throttle(TOKEN_RATE_LIMIT_WAIT_S)
            raise KisBlockedError(f"KIS token rate limit: code={msg_cd}")
        if response.status_code in (401, 403) or msg_cd in {"EGW00103", "EGW00104"}:
            gate.record_block()
            raise KisBlockedError(f"KIS auth blocked: status={response.status_code} code={msg_cd}")
        last_status = f"status_{response.status_code}:{msg_cd}"
        if (
            HTTP_SERVER_ERROR_MIN <= response.status_code < HTTP_SERVER_ERROR_MAX
            and attempt + 1 < MAX_RETRIES
        ):
            await asyncio.sleep(0.5 * (2**attempt))
            continue
        break
    return None, last_status


async def _run(args: argparse.Namespace) -> int:  # noqa: PLR0915
    if args.env.is_file():
        load_dotenv(args.env)
    base_url = (os.environ.get("KIS_BASE_URL") or PAPER_BASE_URL).rstrip("/")
    appkey = os.environ.get("KIS_APP_KEY", "").strip()
    appsecret = os.environ.get("KIS_APP_SECRET", "").strip()
    if not appkey or not appsecret:
        raise SystemExit("KIS_APP_KEY and KIS_APP_SECRET must be configured in .env")

    targets = json.loads(args.targets.read_text(encoding="utf-8"))
    if not isinstance(targets, list) or not targets:
        raise SystemExit("targets JSON must be a non-empty list")
    target_list = sorted({str(code).strip() for code in targets if str(code).strip()})
    if len(target_list) != len(targets):
        raise SystemExit("targets contain duplicates or empty values")

    checkpoint = _load_checkpoint(args.out)
    target_set = set(target_list)
    mapped = {code: value for code, value in checkpoint["mapped"].items() if code in target_set}
    errors = {
        code: value
        for code, value in checkpoint["errors"].items()
        if code in target_set and code not in mapped
    }
    pending = [code for code in target_list if code not in mapped]

    calls_before, daily_cap = _gate_call_counts(args.state_path)
    estimated_calls = 1 + len(pending) * MAX_RETRIES
    if args.dry_run:
        logger.info(
            "h028_industry_dry_run",
            targets=len(target_list),
            pending=len(pending),
            estimated_calls=estimated_calls,
            calls_before=calls_before,
            daily_cap=daily_cap,
        )
        return 0
    if calls_before + estimated_calls > daily_cap:
        raise SystemExit(
            f"KIS daily cap insufficient: calls_before={calls_before}, "
            f"estimated_calls={estimated_calls}, daily_cap={daily_cap}"
        )

    gate = KisCallGate(state_path=args.state_path)
    logger.info(
        "h028_industry_start",
        targets=len(target_list),
        pending=len(pending),
        calls_before=calls_before,
        daily_cap=daily_cap,
    )
    stopped = False
    async with httpx.AsyncClient() as client:
        token = await _issue_token(
            client, gate, base_url=base_url, appkey=appkey, appsecret=appsecret
        )
        for index, code in enumerate(pending):
            try:
                industry, status = await _fetch_industry(
                    client,
                    gate,
                    base_url=base_url,
                    token=token,
                    appkey=appkey,
                    appsecret=appsecret,
                    code=code,
                )
            except (KisBlockedError, KisDailyCapError) as exc:
                logger.warning("h028_industry_stop", reason=type(exc).__name__, code=code)
                stopped = True
                break
            if industry:
                mapped[code] = industry
                errors.pop(code, None)
            else:
                errors[code] = status
            if (index + 1) % 20 == 0 or index + 1 == len(pending):
                _atomic_write_json(
                    args.out,
                    _build_checkpoint(targets=target_list, mapped=mapped, errors=errors),
                )
                logger.info(
                    "h028_industry_progress",
                    done=index + 1,
                    pending=len(pending),
                    mapped=len(mapped),
                    errors=len(errors),
                )

    payload = _build_checkpoint(targets=target_list, mapped=mapped, errors=errors)
    calls_after, _ = _gate_call_counts(args.state_path)
    payload["call_counts"] = {
        "before": calls_before,
        "after": calls_after,
        "daily_cap": daily_cap,
        "estimated_max": estimated_calls,
        "stopped_early": stopped,
    }
    payload["gate_state_path"] = str(args.state_path)
    _atomic_write_json(args.out, payload)
    manifest = {
        "schema_version": 1,
        "as_of": datetime.now(KST).isoformat(),
        "api": f"KIS {KIS_TR_PRICE} {KIS_PRICE_PATH}",
        "targets_file": str(args.targets),
        "targets_sha256": _sha256_file(args.targets),
        "output_file": str(args.out),
        "output_sha256": _sha256_file(args.out),
        "target_count": len(target_list),
        "mapped_count": len(mapped),
        "error_count": len(errors),
        "coverage": payload["coverage"],
        "call_counts": payload["call_counts"],
    }
    _atomic_write_json(args.manifest, manifest)
    logger.info(
        "h028_industry_complete",
        mapped=len(mapped),
        errors=len(errors),
        coverage=payload["coverage"],
        calls_after=calls_after,
        stopped=stopped,
    )
    return 0


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Collect H-028 KIS industry map (ADR-038)")
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--targets", type=Path, default=DEFAULT_TARGETS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--state-path", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
