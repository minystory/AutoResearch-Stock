"""
AutoResearchStock — KIS (Korea Investment & Securities) OpenAPI client.

Handles authentication, token refresh, and low-level REST calls.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from src.collector.kis_gate import KisCallGate

logger = logging.getLogger("autoresearchstock.broker.kis")

KST = timezone(timedelta(hours=9))
KIS_REAL_BASE = "https://openapi.koreainvestment.com:9443"
KIS_PAPER_BASE = "https://openapivts.koreainvestment.com:29443"

# 계좌 유형별 신TR ID 매핑 (구TR: TTTC8001R/VTTC8001R → 신TR: TTTC0081R/VTTC0081R)
_TR_IDS: dict[str, dict[str, str]] = {
    "paper": {
        "balance": "VTTC8434R",
        "orderable_cash": "VTTC8908R",
        "daily_orders": "VTTC0081R",
        "buy": "VTTC0012U",
        "sell": "VTTC0011U",
        "cancel": "VTTC0013U",
    },
    "real": {
        "balance": "TTTC8434R",
        "orderable_cash": "TTTC8908R",
        "daily_orders": "TTTC0081R",
        "buy": "TTTC0012U",
        "sell": "TTTC0011U",
        "cancel": "TTTC0013U",
    },
}

# Allowed EXCG_ID_DVSN_CD values (KIS order-cash spec: KRX/NXT/SOR).
_EXCHANGES = frozenset({"KRX", "NXT", "SOR"})

# ORD_DVSN for order-cash: "00" = 지정가 (limit). Phase 1 is limit-only —
# "01" (시장가/market) is never sent, so a missing price is a caller error.
_ORD_DVSN_LIMIT = "00"


def _split_account(account: str) -> tuple[str, str]:
    """하이픈 유무와 관계없이 계좌번호를 (CANO 8자리, ACNT_PRDT_CD 2자리)로 분리한다."""
    cleaned = account.replace("-", "")
    return cleaned[:8], cleaned[8:] or "01"


class KISApiError(RuntimeError):
    """Raised when the KIS API returns an error."""


@dataclass
class _Token:
    access_token: str
    expires_at: datetime


class KISClient:
    """Low-level HTTP client for KIS OpenAPI."""

    def __init__(
        self,
        app_key: str,
        app_secret: str,
        account_type: str = "paper",
        *,
        gate: KisCallGate | None = None,
        token_cache_path: Path | None = None,
    ) -> None:
        if account_type not in _TR_IDS:
            raise ValueError(f"unknown account_type: {account_type!r}")
        self._app_key = app_key
        self._app_secret = app_secret
        self._account_type = account_type
        self._base = KIS_PAPER_BASE if account_type == "paper" else KIS_REAL_BASE
        self._tr_ids = _TR_IDS[account_type]
        self._http = httpx.AsyncClient(timeout=15.0)
        self._token: _Token | None = None
        self._token_lock = asyncio.Lock()
        self._gate = gate
        self._token_cache_path = token_cache_path

    def _load_cached_token(self, now: datetime) -> _Token | None:
        if self._token_cache_path is None:
            return None
        try:
            raw = json.loads(self._token_cache_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return None
            if raw.get("account_type") != self._account_type:
                return None
            token = str(raw.get("access_token", ""))
            expires_at = datetime.fromisoformat(str(raw["expires_at"]))
            if token and expires_at > now:
                return _Token(token, expires_at)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None
        return None

    def _save_cached_token(self, token: _Token) -> None:
        if self._token_cache_path is None:
            return
        try:
            self._token_cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._token_cache_path.with_name(
                f".{self._token_cache_path.name}.{os.getpid()}.tmp"
            )
            payload = {
                "account_type": self._account_type,
                "access_token": token.access_token,
                "expires_at": token.expires_at.isoformat(),
            }
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            with contextlib.suppress(OSError):
                tmp.chmod(0o600)
            tmp.replace(self._token_cache_path)
        except OSError:
            logger.warning("KIS token cache write failed; continuing with memory cache")

    async def _acquire_gate(self) -> None:
        if self._gate is not None:
            await self._gate.acquire()

    async def ensure_token(self) -> str:
        """유효한 접근 토큰을 반환한다 (동시성 락 + 선택적 파일 캐시로 EGW00133 방지)."""
        async with self._token_lock:
            now = datetime.now(UTC)
            if self._token is not None and self._token.expires_at > now:
                return self._token.access_token
            cached = self._load_cached_token(now)
            if cached is not None:
                self._token = cached
                return cached.access_token

            await self._acquire_gate()
            resp = await self._http.post(
                f"{self._base}/oauth2/tokenP",
                json={
                    "grant_type": "client_credentials",
                    "appkey": self._app_key,
                    "appsecret": self._app_secret,
                },
            )
            self._raise_on_error(resp, "token")
            data = resp.json()
            if not isinstance(data, dict):
                raise KISApiError("KIS token response must be a JSON object")
            token = str(data.get("access_token") or "")
            if not token:
                raise KISApiError("KIS token response missing access_token")
            expires_in = int(data.get("expires_in", 86400))
            self._token = _Token(token, now + timedelta(seconds=max(60, expires_in - 60)))
            self._save_cached_token(self._token)
            return self._token.access_token

    async def get_balance(self, account: str, token: str) -> dict[str, Any]:
        """GET /uapi/domestic-stock/v1/trading/inquire-balance"""
        cano, prdt = _split_account(account)
        await self._acquire_gate()
        resp = await self._http.get(
            f"{self._base}/uapi/domestic-stock/v1/trading/inquire-balance",
            params={
                "CANO": cano,
                "ACNT_PRDT_CD": prdt,
                "AFHR_FLPR_YN": "N",
                "OFL_YN": "",
                "INQR_DVSN": "02",
                "UNPR_DVSN": "01",
                "FUND_STTL_ICLD_YN": "N",
                "FNCG_AMT_AUTO_RDPT_YN": "N",
                "PRCS_DVSN": "00",
                "CTX_AREA_FK100": "",
                "CTX_AREA_NK100": "",
            },
            headers={
                "authorization": f"Bearer {token}",
                "appkey": self._app_key,
                "appsecret": self._app_secret,
                "tr_id": self._tr_ids["balance"],
            },
        )
        self._raise_on_error(resp, "balance")
        data: dict[str, Any] = resp.json()
        return data

    async def get_orderable_cash(
        self,
        account: str,
        token: str,
        code: str,
        price: int,
        ord_dvsn: str = _ORD_DVSN_LIMIT,
    ) -> dict[str, Any]:
        """GET /uapi/domestic-stock/v1/trading/inquire-psbl-order (주문가능현금 조회)."""
        cano, prdt = _split_account(account)
        await self._acquire_gate()
        resp = await self._http.get(
            f"{self._base}/uapi/domestic-stock/v1/trading/inquire-psbl-order",
            params={
                "CANO": cano,
                "ACNT_PRDT_CD": prdt,
                "PDNO": code,
                "ORD_UNPR": str(price),
                "ORD_DVSN": ord_dvsn,
                "CMA_EVLU_AMT_ICLD_YN": "N",
                "OVRS_ICLD_YN": "N",
            },
            headers={
                "authorization": f"Bearer {token}",
                "appkey": self._app_key,
                "appsecret": self._app_secret,
                "tr_id": self._tr_ids["orderable_cash"],
            },
        )
        self._raise_on_error(resp, "orderable_cash")
        data: dict[str, Any] = resp.json()
        return data

    async def get_today_orders(
        self,
        account: str,
        token: str,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """GET /uapi/domestic-stock/v1/trading/inquire-daily-ccld (일별 주문체결 조회)."""
        today_ymd = datetime.now(KST).strftime("%Y%m%d")
        cano, prdt = _split_account(account)
        await self._acquire_gate()
        resp = await self._http.get(
            f"{self._base}/uapi/domestic-stock/v1/trading/inquire-daily-ccld",
            params={
                "CANO": cano,
                "ACNT_PRDT_CD": prdt,
                "INQR_STRT_DT": start_date or today_ymd,
                "INQR_END_DT": end_date or today_ymd,
                "SLL_BUY_DVSN_CD": "00",
                "INQR_DVSN": "00",
                "PDNO": "",
                "CCLD_DVSN": "00",
                "ORD_GNO_BRNO": "",
                "ODNO": "",
                "INQR_DVSN_3": "00",
                "INQR_DVSN_1": "",
                "CTX_AREA_FK100": "",
                "CTX_AREA_NK100": "",
            },
            headers={
                "authorization": f"Bearer {token}",
                "appkey": self._app_key,
                "appsecret": self._app_secret,
                "tr_id": self._tr_ids["daily_orders"],
            },
        )
        self._raise_on_error(resp, "daily_orders")
        data: dict[str, Any] = resp.json()
        return data

    async def place_order(
        self,
        account: str,
        token: str,
        code: str,
        qty: int,
        price: int | None,
        is_buy: bool,
        exch: str = "KRX",
    ) -> dict[str, Any]:
        """POST /uapi/domestic-stock/v1/trading/order-cash"""
        if price is None:
            raise ValueError("price required: market orders not supported")
        if exch not in _EXCHANGES:
            raise ValueError(f"unknown exchange: {exch!r}")
        tr_id = self._tr_ids["buy"] if is_buy else self._tr_ids["sell"]
        cano, prdt = _split_account(account)
        await self._acquire_gate()
        resp = await self._http.post(
            f"{self._base}/uapi/domestic-stock/v1/trading/order-cash",
            json={
                "CANO": cano,
                "ACNT_PRDT_CD": prdt,
                "PDNO": code,
                "ORD_DVSN": _ORD_DVSN_LIMIT,  # 지정가 (limit-only; "01" 시장가 미지원)
                "ORD_QTY": str(qty),
                "ORD_UNPR": str(price),
                "EXCG_ID_DVSN_CD": exch,
            },
            headers={
                "authorization": f"Bearer {token}",
                "appkey": self._app_key,
                "appsecret": self._app_secret,
                "tr_id": tr_id,
                # NOTE: hashkey header intentionally omitted — KIS lists it as
                # optional for order-cash (orders accepted without it).
            },
        )
        self._raise_on_error(resp, "order")
        order_data: dict[str, Any] = resp.json()
        return order_data

    async def cancel_order(
        self,
        account: str,
        token: str,
        krx_fwdg_ord_orgno: str,
        orgn_odno: str,
        qty: int,
        price: int | None,
        exch: str = "KRX",
    ) -> dict[str, Any]:
        """POST /uapi/domestic-stock/v1/trading/order-rvsecncl (full cancel)."""
        if exch not in _EXCHANGES:
            raise ValueError(f"unknown exchange: {exch!r}")
        cano, prdt = _split_account(account)
        await self._acquire_gate()
        resp = await self._http.post(
            f"{self._base}/uapi/domestic-stock/v1/trading/order-rvsecncl",
            json={
                "CANO": cano,
                "ACNT_PRDT_CD": prdt,
                "KRX_FWDG_ORD_ORGNO": krx_fwdg_ord_orgno,
                "ORGN_ODNO": orgn_odno,
                "ORD_DVSN": _ORD_DVSN_LIMIT,  # 지정가 (matches place_order)
                "RVSE_CNCL_DVSN_CD": "02",  # 취소
                "ORD_QTY": str(qty),
                "ORD_UNPR": str(price or 0),
                "QTY_ALL_ORD_YN": "Y",  # 전량 취소
                "EXCG_ID_DVSN_CD": exch,
            },
            headers={
                "authorization": f"Bearer {token}",
                "appkey": self._app_key,
                "appsecret": self._app_secret,
                "tr_id": self._tr_ids["cancel"],
                # NOTE: hashkey header intentionally omitted — KIS lists it
                # as optional (orders accepted without it; Task 7 verdict).
            },
        )
        self._raise_on_error(resp, "cancel")
        cancel_data: dict[str, Any] = resp.json()
        return cancel_data

    async def close(self) -> None:
        await self._http.aclose()

    def _record_api_error_in_gate(self, status_code: int, msg_cd: str) -> None:
        if self._gate is None:
            return
        if status_code == 429 or msg_cd == "EGW00201":  # noqa: PLR2004
            self._gate.record_throttle()
        elif msg_cd == "EGW00133":
            self._gate.record_block(seconds=60.0)

    def _raise_on_error(self, resp: httpx.Response, context: str) -> None:
        if resp.is_success:
            try:
                data = resp.json()
            except ValueError as exc:
                raise KISApiError(
                    f"KIS {context} returned invalid JSON [{resp.status_code}]"
                ) from exc
            # KIS 규약: rt_cd == "0"이면 성공, 그 외에는 HTTP 200이어도 거부로 처리
            if isinstance(data, dict) and str(data.get("rt_cd", "0")) != "0":
                msg_cd = str(data.get("msg_cd", ""))
                self._record_api_error_in_gate(resp.status_code, msg_cd)
                raise KISApiError(
                    f"KIS {context} rejected [rt_cd={data.get('rt_cd')}]: {data.get('msg1', '')}"
                )
            return
        try:
            body = resp.json()
        except (ValueError, AttributeError):
            body = None
        if not isinstance(body, dict):
            body = {}
        msg_cd = str(body.get("msg_cd", ""))
        self._record_api_error_in_gate(resp.status_code, msg_cd)
        if resp.content:
            msg = body.get("msg1", getattr(resp, "text", ""))
        else:
            msg = getattr(resp, "reason_phrase", "")
        raise KISApiError(f"KIS {context} failed [{resp.status_code}]: {msg}")
