"""
Tests for src.broker.kis — KIS client and broker.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from src.broker.kis.broker import KISBroker, _parse_balance, _parse_position
from src.broker.kis.client import KISClient


class TestKISClient:
    """Tests for KIS API client."""

    @pytest.mark.asyncio
    async def test_ensure_token_fetches_new(self) -> None:
        client = KISClient("key", "secret", "paper")
        mock_resp = AsyncMock()
        mock_resp.is_success = True
        mock_resp.json = lambda: {"access_token": "tok-123", "expires_in": 86400}
        mock_http = AsyncMock()
        mock_http.post.return_value = mock_resp
        client._http = mock_http

        token = await client.ensure_token()
        assert token == "tok-123"

    @pytest.mark.asyncio
    async def test_ensure_token_reuses_valid(self) -> None:
        client = KISClient("key", "secret", "paper")
        mock_resp = AsyncMock()
        mock_resp.is_success = True
        mock_resp.json = lambda: {"access_token": "tok-first", "expires_in": 86400}
        mock_http = AsyncMock()
        mock_http.post.return_value = mock_resp
        client._http = mock_http

        await client.ensure_token()
        token = await client.ensure_token()
        assert mock_http.post.call_count == 1
        assert token == "tok-first"


class TestParseBalance:
    """Tests for KIS balance response parsing."""

    def test_parses_valid_response(self) -> None:
        raw = {"output2": [{"dnca_tot_amt": "10000000", "nass_amt": "5000000", "tot_evlu_amt": "12000000"}]}
        b = _parse_balance(raw)
        assert b.total_krw == 10000000
        assert b.available_krw == 5000000

    def test_empty_output_returns_zero(self) -> None:
        b = _parse_balance({"output2": []})
        assert b.total_krw == 0


class TestParsePosition:
    """Tests for position parsing."""

    def test_parses_single_position(self) -> None:
        item = {
            "pdno": "005930",
            "prdt_name": "Samsung",
            "hldg_qty": "10",
            "pchs_avg_pric": "50000",
            "prpr": "55000",
            "evlu_pfls_amt": "50000",
            "evlu_pfls_rt": "10.0",
        }
        p = _parse_position(item)
        assert p.code == "005930"
        assert p.quantity == 10
        assert p.avg_price == 50000


class TestKISBroker:
    """Tests for KISBroker."""

    def test_is_paper_flag(self) -> None:
        b = KISBroker("k", "s", "12345678-01", "paper")
        assert b.is_paper is True

    def test_is_real_flag(self) -> None:
        b = KISBroker("k", "s", "12345678-01", "real")
        assert b.is_paper is False

    @pytest.mark.asyncio
    async def test_get_balance_mocked(self) -> None:
        broker = KISBroker("k", "s", "12345678-01", "paper")
        with patch.object(broker._client, "ensure_token", AsyncMock(return_value="tok")):
            with patch.object(broker._client, "get_balance", AsyncMock(return_value={
                "output2": [{"dnca_tot_amt": "5000000", "tot_evlu_amt": "5000000"}]
            })):
                balance = await broker.get_balance()
                assert balance.total_krw == 5000000
