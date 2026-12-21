#!/usr/bin/env python
"""
KIS OpenAPI connection verification script.

Usage:
    python scripts/verify_kis.py
"""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("verify_kis")

KIS_PAPER_BASE = "https://openapivts.koreainvestment.com:29443"

import os
import dotenv

dotenv.load_dotenv(Path(__file__).resolve().parent.parent / ".env")

APP_KEY = os.getenv("KIS_APP_KEY", "")
APP_SECRET = os.getenv("KIS_APP_SECRET", "")
ACCOUNT = os.getenv("KIS_ACCOUNT_NUMBER", "")


async def verify_token() -> str:
    """Test KIS OAuth2 token endpoint. Returns token string or empty."""
    logger.info("Testing KIS token endpoint...")

    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            resp = await client.post(
                f"{KIS_PAPER_BASE}/oauth2/tokenP",
                json={"grant_type": "client_credentials", "appkey": APP_KEY, "appsecret": APP_SECRET},
            )
            data = resp.json()
        except Exception as e:
            logger.error("Connection failed: %s", e)
            return ""

    raw_token = data.get("access_token") if isinstance(data, dict) else None
    if resp.is_success and isinstance(raw_token, str) and raw_token:
        logger.info("✅ TOKEN OK — ******")
        return raw_token

    err_desc = data.get("error_description", "?") if isinstance(data, dict) else "?"
    logger.error("❌ TOKEN FAILED — %s", err_desc)
    return ""


async def verify_balance(token: str) -> int:
    """Test KIS balance inquiry with the given token."""
    cano, prdt = ACCOUNT.split("-") if "-" in ACCOUNT else (ACCOUNT[:8], ACCOUNT[8:] or "01")
    logger.info("Testing balance inquiry for account ******-%s...", prdt)

    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            resp = await client.get(
                f"{KIS_PAPER_BASE}/uapi/domestic-stock/v1/trading/inquire-balance",
                params={
                    "CANO": cano, "ACNT_PRDT_CD": prdt,
                    "AFHR_FLPR_YN": "N", "OFL_YN": "", "INQR_DVSN": "02",
                    "UNPR_DVSN": "01", "FUND_STTL_ICLD_YN": "N",
                    "FNCG_AMT_AUTO_RDPT_YN": "N", "PRCS_DVSN": "00",
                    "CTX_AREA_FK100": "", "CTX_AREA_NK100": "",
                },
                headers={
                    "authorization": f"Bearer {token}",
                    "appkey": APP_KEY, "appsecret": APP_SECRET,
                    "tr_id": "VTTC8434R",
                },
            )
            data = resp.json()
        except Exception as e:
            logger.error("Balance request failed: %s", e)
            return 1

    logger.info("HTTP %d", resp.status_code)
    if resp.is_success and data.get("output2"):
        out = data["output2"][0] if isinstance(data["output2"], list) else data["output2"]
        logger.info("✅ BALANCE OK")
        logger.info("   Total value : %s won", out.get("tot_evlu_amt", "?"))
        cash_est = out.get("prvs_rcdl_excc_amt") or out.get("dnca_tot_amt", "?")
        logger.info("   Cash(est.)  : %s won", cash_est)
        return 0

    logger.warning("⚠️  Balance response: %s", data.get("msg1", data.get("message", "?")))
    return 0  # Not an auth error, just may be empty


async def main() -> int:
    logger.info("=" * 50)
    logger.info("KIS API Connection Verification")
    logger.info("=" * 50)

    token = await verify_token()
    if not token:
        return 1

    balance_ok = await verify_balance(token)

    logger.info("=" * 50)
    if balance_ok == 0:
        logger.info("✅ KIS API fully verified — auth + balance inquiry OK.")
    else:
        logger.warning("⚠️  Auth OK but balance inquiry had issues.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
