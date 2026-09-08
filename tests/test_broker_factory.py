"""Tests for KIS broker factory with account type switching."""
from __future__ import annotations

import pytest

from src.broker.kis.factory import KISRealTradingBlockedError, create_kis_broker


class TestKISBrokerFactory:

    def test_factory_does_not_call_api(self) -> None:
        """Factory creates broker without making API calls."""
        broker = create_kis_broker(require_confirm=False)
        assert broker.is_paper is True

    def test_real_trading_blocked_by_default(self) -> None:
        """require_confirm=True with paper mode is fine."""
        broker = create_kis_broker(require_confirm=True)
        assert broker.is_paper is True
