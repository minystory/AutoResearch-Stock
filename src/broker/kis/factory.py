"""
AutoResearchStock — KIS broker factory with environment-based switching.

Aligned with KIS OpenAPI guide: 모의투자(paper)와 실전투자(real)는
동일한 API를 사용하며, URL과 계좌번호만 다릅니다.
`KIS_ACCOUNT_TYPE=real` 하나로 전환됩니다.
"""
from __future__ import annotations

import logging
from pathlib import Path

from src.broker.kis.broker import KISBroker
from src.collector.kis_gate import KisCallGate
from src.core.settings import get_settings

logger = logging.getLogger("autoresearchstock.broker.factory")


class KISRealTradingBlockedError(RuntimeError):
    """Raised when real trading is blocked by safety guard."""


def create_kis_broker(
    require_confirm: bool = True,
    *,
    gate: KisCallGate | None = None,
    token_cache_path: Path | None = None,
    preserve_memory_on_empty: bool = False,
    account_type_override: str | None = None,
) -> KISBroker:
    """Create a KISBroker configured from application settings.

    Args:
        require_confirm: If True (default), raises error when
            KIS_ACCOUNT_TYPE=real without explicit confirmation.
            Set to False only for production deployment.
        gate: Optional KisCallGate for rate limiting and throttle backoff.
        token_cache_path: Optional JSON file path for OAuth token reuse.

    Returns:
        Configured KISBroker instance.

    Raises:
        KISRealTradingBlockedError: If real trading is enabled
            without require_confirm=False.
        ValueError: If required KIS credentials are missing.
    """
    settings = get_settings()

    if not settings.kis_app_key:
        raise ValueError("KIS_APP_KEY is not configured in .env")
    if not settings.kis_app_secret:
        raise ValueError("KIS_APP_SECRET is not configured in .env")
    if not settings.kis_account_number:
        raise ValueError("KIS_ACCOUNT_NUMBER is not configured in .env")

    account_type = (
        account_type_override.strip().lower()
        if account_type_override is not None and account_type_override.strip()
        else settings.kis_account_type
    )

    if account_type == "real" and require_confirm:
        raise KISRealTradingBlockedError(
            "실전투자(real) 모드가 감지되었습니다. "
            "require_confirm=False로 명시적 승인이 필요합니다."
        )

    broker = KISBroker(
        app_key=settings.kis_app_key,
        app_secret=settings.kis_app_secret,
        account_number=settings.kis_account_number,
        account_type=account_type,
        gate=gate,
        token_cache_path=token_cache_path,
        preserve_memory_on_empty=preserve_memory_on_empty,
    )

    logger.info(
        "KIS broker created: type=%s account=%s",
        account_type,
        settings.kis_account_number[:4] + "******",
    )
    return broker
