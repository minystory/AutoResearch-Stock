"""
AutoResearchStock — KIS (Korea Investment & Securities) OpenAPI client.

Handles authentication, token refresh, and low-level REST calls.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

logger = logging.getLogger("autoresearchstock.broker.kis")

KIS_REAL_BASE = "https://openapi.koreainvestment.com:9443"
KIS_PAPER_BASE = "https://openapivts.koreainvestment.com:29443"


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
        self._app_key = app_key
        self._app_secret = app_secret
        self._base = KIS_PAPER_BASE if account_type == "paper" else KIS_REAL_BASE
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

    async def get_balance(self, account: str, token: str) -> dict:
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
                "tr_id": "VTTC8434R",
            },
        )
        self._raise_on_error(resp, "balance")
        return resp.json()

    async def place_order(
        self, account: str, token: str, code: str, qty: int, price: int, is_buy: bool
    ) -> dict:
        """POST /uapi/domestic-stock/v1/trading/order-cash"""
        tr_id = "VTTC0802U" if is_buy else "VTTC0801U"
        resp = await self._http.post(
            f"{self._base}/uapi/domestic-stock/v1/trading/order-cash",
            json={
                "CANO": account[:8],
                "ACNT_PRDT_CD": account[8:],
                "PDNO": code,
                "ORD_DVSN": "00",  # 지정가
                "ORD_QTY": str(qty),
                "ORD_UNPR": str(price),
            },
            headers={
                "authorization": f"Bearer {token}",
                "appkey": self._app_key,
                "appsecret": self._app_secret,
                "tr_id": tr_id,
            },
        )
        self._raise_on_error(resp, "order")
        return resp.json()

    async def close(self) -> None:
        await self._http.aclose()

    def _raise_on_error(self, resp: httpx.Response, context: str) -> None:
        if resp.is_success:
            return
        msg = resp.json().get("msg1", resp.text) if resp.content else resp.reason_phrase
        raise KISApiError(f"KIS {context} failed [{resp.status_code}]: {msg}")
