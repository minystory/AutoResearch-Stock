"""
AutoResearchStock — KIS (Korea Investment & Securities) OpenAPI client.

Handles authentication, token refresh, and low-level REST calls.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

logger = logging.getLogger("autoresearchstock.broker.kis")

KIS_REAL_BASE = "https://openapi.koreainvestment.com:9443"
KIS_PAPER_BASE = "https://openapivts.koreainvestment.com:29443"

# Per-account-type TR IDs (신TR generation; 구TRs deprecated per KIS portal).
# Task 8 consumes the "cancel" entry.
_TR_IDS: dict[str, dict[str, str]] = {
    "paper": {
        "balance": "VTTC8434R",
        "buy": "VTTC0012U",
        "sell": "VTTC0011U",
        "cancel": "VTTC0013U",
    },
    "real": {
        "balance": "TTTC8434R",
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
    ) -> None:
        if account_type not in _TR_IDS:
            raise ValueError(f"unknown account_type: {account_type!r}")
        self._app_key = app_key
        self._app_secret = app_secret
        self._base = KIS_PAPER_BASE if account_type == "paper" else KIS_REAL_BASE
        self._tr_ids = _TR_IDS[account_type]
        self._http = httpx.AsyncClient(timeout=15.0)
        self._token: _Token | None = None

    async def ensure_token(self) -> str:
        """Return a valid access token, refreshing if expired."""
        now = datetime.now(UTC)
        if self._token is not None and self._token.expires_at > now:
            return self._token.access_token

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
        token = data.get("access_token", "")
        expires_in = data.get("expires_in", 86400)
        self._token = _Token(token, now + timedelta(seconds=expires_in - 60))
        return self._token.access_token

    async def get_balance(self, account: str, token: str) -> dict[str, Any]:
        """GET /uapi/domestic-stock/v1/trading/inquire-balance"""
        resp = await self._http.get(
            f"{self._base}/uapi/domestic-stock/v1/trading/inquire-balance",
            params={
                "CANO": account[:8],
                "ACNT_PRDT_CD": account[8:],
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
        resp = await self._http.post(
            f"{self._base}/uapi/domestic-stock/v1/trading/order-cash",
            json={
                "CANO": account[:8],
                "ACNT_PRDT_CD": account[8:],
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
        resp = await self._http.post(
            f"{self._base}/uapi/domestic-stock/v1/trading/order-rvsecncl",
            json={
                "CANO": account[:8],
                "ACNT_PRDT_CD": account[8:],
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

    def _raise_on_error(self, resp: httpx.Response, context: str) -> None:
        if resp.is_success:
            data = resp.json()
            # KIS convention: rt_cd "0" = success; anything else is a rejection
            # even on HTTP 200. Missing rt_cd (e.g. token flow) means no verdict.
            if isinstance(data, dict) and str(data.get("rt_cd", "0")) != "0":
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
        if resp.content:
            msg = body.get("msg1", getattr(resp, "text", ""))
        else:
            msg = getattr(resp, "reason_phrase", "")
        raise KISApiError(f"KIS {context} failed [{resp.status_code}]: {msg}")
