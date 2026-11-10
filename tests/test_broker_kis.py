"""
Tests for src.broker.kis — KIS client and broker.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from src.broker.base import OrderStatusKind
from src.broker.kis.broker import KISBroker, _parse_balance, _parse_position
from src.broker.kis.client import (
    _TR_IDS,
    KISApiError,
    KISClient,
)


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


class TestKISClientTrRouting:
    """Task 6 (RT-02): per-account-type TR routing (신TR generation)."""

    @staticmethod
    def _ok_response() -> AsyncMock:
        mock_resp = AsyncMock()
        mock_resp.is_success = True
        mock_resp.json = lambda: {}
        return mock_resp

    @pytest.mark.asyncio
    async def test_place_order_real_buy_uses_tttc0012u(self) -> None:
        client = KISClient("k", "s", "real")
        with patch.object(
            httpx.AsyncClient, "post", new=AsyncMock(return_value=self._ok_response())
        ) as mock_post:
            await client.place_order("1234567801", "tok", "005930", 10, 50000, is_buy=True)
        kwargs = mock_post.call_args.kwargs
        assert kwargs["headers"]["tr_id"] == "TTTC0012U"
        assert kwargs["json"]["EXCG_ID_DVSN_CD"] == "KRX"

    @pytest.mark.asyncio
    async def test_place_order_real_sell_uses_tttc0011u(self) -> None:
        client = KISClient("k", "s", "real")
        with patch.object(
            httpx.AsyncClient, "post", new=AsyncMock(return_value=self._ok_response())
        ) as mock_post:
            await client.place_order("1234567801", "tok", "005930", 10, 50000, is_buy=False)
        kwargs = mock_post.call_args.kwargs
        assert kwargs["headers"]["tr_id"] == "TTTC0011U"

    @pytest.mark.asyncio
    async def test_place_order_paper_uses_vttc_new_tr(self) -> None:
        client = KISClient("k", "s", "paper")
        with patch.object(
            httpx.AsyncClient, "post", new=AsyncMock(return_value=self._ok_response())
        ) as mock_post:
            await client.place_order("1234567801", "tok", "005930", 10, 50000, is_buy=True)
        buy_kwargs = mock_post.call_args.kwargs
        assert buy_kwargs["headers"]["tr_id"] == "VTTC0012U"
        assert buy_kwargs["json"]["EXCG_ID_DVSN_CD"] == "KRX"
        with patch.object(
            httpx.AsyncClient, "post", new=AsyncMock(return_value=self._ok_response())
        ) as mock_post:
            await client.place_order("1234567801", "tok", "005930", 10, 50000, is_buy=False)
        sell_kwargs = mock_post.call_args.kwargs
        assert sell_kwargs["headers"]["tr_id"] == "VTTC0011U"

    @pytest.mark.asyncio
    async def test_place_order_exch_override(self) -> None:
        client = KISClient("k", "s", "real")
        with patch.object(
            httpx.AsyncClient, "post", new=AsyncMock(return_value=self._ok_response())
        ) as mock_post:
            await client.place_order(
                "1234567801", "tok", "005930", 10, 50000, is_buy=True, exch="NXT"
            )
        kwargs = mock_post.call_args.kwargs
        assert kwargs["json"]["EXCG_ID_DVSN_CD"] == "NXT"
        assert kwargs["headers"]["tr_id"] == "TTTC0012U"

    @pytest.mark.asyncio
    async def test_place_order_invalid_exch_rejected(self) -> None:
        client = KISClient("k", "s", "real")
        with pytest.raises(ValueError, match="unknown exchange"):
            await client.place_order(
                "1234567801", "tok", "005930", 10, 50000, is_buy=True, exch="XXX"
            )

    @pytest.mark.asyncio
    async def test_get_balance_tr_id_per_account_type(self) -> None:
        real = KISClient("k", "s", "real")
        with patch.object(
            httpx.AsyncClient, "get", new=AsyncMock(return_value=self._ok_response())
        ) as mock_get:
            await real.get_balance("1234567801", "tok")
        assert mock_get.call_args.kwargs["headers"]["tr_id"] == "TTTC8434R"

        paper = KISClient("k", "s", "paper")
        with patch.object(
            httpx.AsyncClient, "get", new=AsyncMock(return_value=self._ok_response())
        ) as mock_get:
            await paper.get_balance("1234567801", "tok")
        assert mock_get.call_args.kwargs["headers"]["tr_id"] == "VTTC8434R"

    def test_invalid_account_type_rejected(self) -> None:
        with pytest.raises(ValueError, match="unknown account_type"):
            KISClient("k", "s", "demo")

    def test_tr_ids_map_holds_cancel_entries_for_task8(self) -> None:
        assert _TR_IDS["real"]["cancel"] == "TTTC0013U"
        assert _TR_IDS["paper"]["cancel"] == "VTTC0013U"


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


class TestRaiseOnErrorRtCd:
    """Task 7 (RT-03): client rejects non-"0" rt_cd even on HTTP 200."""

    @staticmethod
    def _http_ok(payload: dict) -> AsyncMock:
        mock_resp = AsyncMock()
        mock_resp.is_success = True
        mock_resp.json = lambda: payload
        return mock_resp

    @pytest.mark.asyncio
    async def test_rt_cd_nonzero_raises(self) -> None:
        client = KISClient("k", "s", "paper")
        payload = {"rt_cd": "1", "msg_cd": "APBK0910", "msg1": "주문 실패", "output": {}}
        with (
            patch.object(
                httpx.AsyncClient, "post", new=AsyncMock(return_value=self._http_ok(payload))
            ),
            pytest.raises(KISApiError),
        ):
            await client.place_order("1234567801", "tok", "005930", 10, 50000, is_buy=True)

    @pytest.mark.asyncio
    async def test_rt_cd_zero_passes(self) -> None:
        client = KISClient("k", "s", "paper")
        payload = {"rt_cd": "0", "msg1": "정상", "output": {"ODNO": "1"}}
        with patch.object(
            httpx.AsyncClient, "post", new=AsyncMock(return_value=self._http_ok(payload))
        ):
            raw = await client.place_order("1234567801", "tok", "005930", 10, 50000, is_buy=True)
        assert raw["rt_cd"] == "0"


class TestRtCdAndOrderTracking:
    """Task 7 (RT-03): rt_cd rejection maps to REJECTED; success is tracked PENDING."""

    @staticmethod
    def _http_ok(payload: dict) -> AsyncMock:
        mock_resp = AsyncMock()
        mock_resp.is_success = True
        mock_resp.json = lambda: payload
        return mock_resp

    @pytest.mark.asyncio
    async def test_place_buy_order_rejected_on_rt_cd_nonzero(self) -> None:
        broker = KISBroker("k", "s", "1234567801", "paper")
        payload = {"rt_cd": "1", "msg_cd": "APBK0910", "msg1": "주문 실패", "output": {}}
        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ),
            patch.object(
                httpx.AsyncClient, "post", new=AsyncMock(return_value=self._http_ok(payload))
            ),
        ):
            result = await broker.place_buy_order("005930", 10, 50000)
        assert result.status == OrderStatusKind.REJECTED

    @pytest.mark.asyncio
    async def test_place_sell_order_rejected_on_rt_cd_nonzero(self) -> None:
        broker = KISBroker("k", "s", "1234567801", "paper")
        payload = {"rt_cd": "7", "msg_cd": "APBK0670", "msg1": "매도 실패", "output": {}}
        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ),
            patch.object(
                httpx.AsyncClient, "post", new=AsyncMock(return_value=self._http_ok(payload))
            ),
        ):
            result = await broker.place_sell_order("005930", 10, 50000)
        assert result.status == OrderStatusKind.REJECTED

    @pytest.mark.asyncio
    async def test_successful_order_tracked_pending(self) -> None:
        broker = KISBroker("k", "s", "1234567801", "paper")
        payload = {
            "rt_cd": "0",
            "msg_cd": "APBK0013",
            "msg1": "주문 성공",
            "output": {"KRX_FWDG_ORD_ORGNO": "00950", "ODNO": "0001234567", "ORD_TMD": "123456"},
        }
        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ),
            patch.object(
                httpx.AsyncClient, "post", new=AsyncMock(return_value=self._http_ok(payload))
            ),
        ):
            result = await broker.place_buy_order("005930", 10, 50000)
        assert result.status == OrderStatusKind.PENDING
        assert result.order_id == "0001234567"
        assert await broker.get_order_status("0001234567") == OrderStatusKind.PENDING
        orders = await broker.get_today_orders()
        assert [o.order_id for o in orders] == ["0001234567"]

    @pytest.mark.asyncio
    async def test_missing_odno_rejected_without_recording(self) -> None:
        broker = KISBroker("k", "s", "1234567801", "paper")
        payload = {"rt_cd": "0", "msg_cd": "APBK0013", "msg1": "ok", "output": {}}
        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ),
            patch.object(
                httpx.AsyncClient, "post", new=AsyncMock(return_value=self._http_ok(payload))
            ),
        ):
            result = await broker.place_buy_order("005930", 10, 50000)
        assert result.status == OrderStatusKind.REJECTED
        assert await broker.get_today_orders() == []
