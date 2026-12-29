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
    _ORD_DVSN_LIMIT,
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
        raw = {
            "output2": [
                {
                    "dnca_tot_amt": "10000000",
                    "prvs_rcdl_excc_amt": "8000000",
                    "nass_amt": "15000000",
                    "tot_evlu_amt": "12000000",
                }
            ]
        }
        b = _parse_balance(raw)
        assert b.total_krw == 10000000
        # nass_amt(순자산) 대신 prvs_rcdl_excc_amt(가수도정산금액)를 사용한다.
        assert b.available_krw == 8000000
        assert b.total_value_krw == 12000000

    def test_falls_back_to_dnca_tot_amt_without_prvs(self) -> None:
        raw = {"output2": [{"dnca_tot_amt": "10000000", "nass_amt": "99000000"}]}
        b = _parse_balance(raw)
        assert b.available_krw == 10000000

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
            patch.object(
                httpx.AsyncClient,
                "get",
                new=AsyncMock(return_value=self._http_ok({"rt_cd": "0", "output1": []})),
            ),
        ):
            result = await broker.place_buy_order("005930", 10, 50000)
            assert result.status == OrderStatusKind.PENDING
            assert result.code == "005930"
            assert result.quantity == 10
            assert result.price == 50000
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
            patch.object(
                httpx.AsyncClient,
                "get",
                new=AsyncMock(return_value=self._http_ok({"rt_cd": "0", "output1": []})),
            ),
        ):
            result = await broker.place_buy_order("005930", 10, 50000)
            assert result.status == OrderStatusKind.REJECTED
            assert await broker.get_today_orders() == []


class TestCancelOrder:
    """Task 8 (RT-03): cancel via POST order-rvsecncl."""

    @staticmethod
    def _http_ok(payload: dict) -> AsyncMock:
        mock_resp = AsyncMock()
        mock_resp.is_success = True
        mock_resp.json = lambda: payload
        return mock_resp

    @staticmethod
    def _place_payload() -> dict:
        return {
            "rt_cd": "0",
            "msg_cd": "APBK0013",
            "msg1": "주문 성공",
            "output": {
                "KRX_FWDG_ORD_ORGNO": "00950",
                "ODNO": "0001234567",
                "ORD_TMD": "123456",
            },
        }

    @staticmethod
    def _cancel_payload() -> dict:
        return {
            "rt_cd": "0",
            "msg_cd": "APBK0013",
            "msg1": "취소 성공",
            "output": {"KRX_FWDG_ORD_ORGNO": "00950", "ODNO": "0001234568"},
        }

    @pytest.mark.asyncio
    async def test_cancel_pending_order_marks_cancelled(self) -> None:
        broker = KISBroker("k", "s", "1234567801", "paper")
        place_resp = self._http_ok(self._place_payload())
        cancel_resp = self._http_ok(self._cancel_payload())
        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ),
            patch.object(
                httpx.AsyncClient,
                "post",
                new=AsyncMock(side_effect=[place_resp, cancel_resp]),
            ) as mock_post,
            patch.object(
                httpx.AsyncClient,
                "get",
                new=AsyncMock(return_value=self._http_ok({"rt_cd": "0", "output1": []})),
            ),
        ):
            result = await broker.place_buy_order("005930", 10, 50000)
            assert result.status == OrderStatusKind.PENDING
            assert await broker.cancel_order("0001234567") is True
            assert await broker.get_order_status("0001234567") == OrderStatusKind.CANCELLED
        cancel_kwargs = mock_post.call_args.kwargs
        cancel_url = mock_post.call_args.args[0]
        assert cancel_url.endswith("/uapi/domestic-stock/v1/trading/order-rvsecncl")
        assert cancel_kwargs["headers"]["tr_id"] == "VTTC0013U"
        body = cancel_kwargs["json"]
        assert body["KRX_FWDG_ORD_ORGNO"] == "00950"
        assert body["ORGN_ODNO"] == "0001234567"
        assert body["RVSE_CNCL_DVSN_CD"] == "02"
        assert body["QTY_ALL_ORD_YN"] == "Y"
        assert body["ORD_DVSN"] == "00"
        assert body["ORD_QTY"] == "10"
        assert body["EXCG_ID_DVSN_CD"] == "KRX"

    @pytest.mark.asyncio
    async def test_cancel_unknown_order_returns_false_without_api_call(self) -> None:
        broker = KISBroker("k", "s", "1234567801", "paper")
        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ),
            patch.object(
                httpx.AsyncClient,
                "post",
                new=AsyncMock(return_value=self._http_ok(self._cancel_payload())),
            ) as mock_post,
            patch.object(
                httpx.AsyncClient,
                "get",
                new=AsyncMock(return_value=self._http_ok({"rt_cd": "0", "output1": []})),
            ),
        ):
            assert await broker.cancel_order("0009999999") is False
        assert mock_post.call_count == 0

    @pytest.mark.asyncio
    async def test_cancel_rejected_on_rt_cd_nonzero(self) -> None:
        broker = KISBroker("k", "s", "1234567801", "paper")
        rejected = {"rt_cd": "1", "msg_cd": "APBK0910", "msg1": "취소 실패", "output": {}}
        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ),
            patch.object(
                httpx.AsyncClient,
                "post",
                new=AsyncMock(
                    side_effect=[self._http_ok(self._place_payload()), self._http_ok(rejected)]
                ),
            ),
            patch.object(
                httpx.AsyncClient,
                "get",
                new=AsyncMock(return_value=self._http_ok({"rt_cd": "0", "output1": []})),
            ),
        ):
            await broker.place_buy_order("005930", 10, 50000)
            assert await broker.cancel_order("0001234567") is False
            assert await broker.get_order_status("0001234567") == OrderStatusKind.PENDING

    @pytest.mark.asyncio
    async def test_cancel_real_account_uses_tttc0013u(self) -> None:
        broker = KISBroker("k", "s", "1234567801", "real")
        place_resp = self._http_ok(self._place_payload())
        cancel_resp = self._http_ok(self._cancel_payload())
        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ),
            patch.object(
                httpx.AsyncClient,
                "post",
                new=AsyncMock(side_effect=[place_resp, cancel_resp]),
            ) as mock_post,
            patch.object(
                httpx.AsyncClient,
                "get",
                new=AsyncMock(return_value=self._http_ok({"rt_cd": "0", "output1": []})),
            ),
        ):
            await broker.place_buy_order("005930", 10, 50000)
            assert await broker.cancel_order("0001234567") is True
        assert mock_post.call_args.kwargs["headers"]["tr_id"] == "TTTC0013U"

    @pytest.mark.asyncio
    async def test_cancel_invalid_exch_rejected(self) -> None:
        broker = KISBroker("k", "s", "1234567801", "paper")
        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ),
            patch.object(
                httpx.AsyncClient,
                "post",
                new=AsyncMock(return_value=self._http_ok(self._place_payload())),
            ),
            patch.object(
                httpx.AsyncClient,
                "get",
                new=AsyncMock(return_value=self._http_ok({"rt_cd": "0", "output1": []})),
            ),
        ):
            await broker.place_buy_order("005930", 10, 50000)
            with pytest.raises(ValueError, match="unknown exchange"):
                await broker.cancel_order("0001234567", exch="XXX")


class TestPricelessOrderRejected:
    """Task 10 (RT-08): priceless orders raise before any HTTP call (limit-only)."""

    @staticmethod
    def _ok_response() -> AsyncMock:
        mock_resp = AsyncMock()
        mock_resp.is_success = True
        mock_resp.json = lambda: {}
        return mock_resp

    @pytest.mark.asyncio
    async def test_place_order_price_none_raises_without_http(self) -> None:
        client = KISClient("k", "s", "paper")
        with (
            patch.object(
                httpx.AsyncClient, "post", new=AsyncMock(return_value=self._ok_response())
            ) as mock_post,
            pytest.raises(ValueError, match="price required"),
        ):
            await client.place_order("1234567801", "tok", "005930", 10, None, is_buy=True)
        assert mock_post.call_count == 0

    @pytest.mark.asyncio
    async def test_place_order_sends_limit_dvsn(self) -> None:
        client = KISClient("k", "s", "paper")
        with patch.object(
            httpx.AsyncClient, "post", new=AsyncMock(return_value=self._ok_response())
        ) as mock_post:
            await client.place_order("1234567801", "tok", "005930", 10, 50000, is_buy=True)
        assert mock_post.call_args.kwargs["json"]["ORD_DVSN"] == _ORD_DVSN_LIMIT == "00"

    @pytest.mark.asyncio
    async def test_place_buy_order_price_none_raises(self) -> None:
        broker = KISBroker("k", "s", "1234567801", "paper")
        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ) as mock_token,
            pytest.raises(ValueError, match="price required"),
        ):
            await broker.place_buy_order("005930", 10, None)
        assert mock_token.call_count == 0

    @pytest.mark.asyncio
    async def test_place_sell_order_price_none_raises(self) -> None:
        broker = KISBroker("k", "s", "1234567801", "paper")
        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ) as mock_token,
            pytest.raises(ValueError, match="price required"),
        ):
            await broker.place_sell_order("005930", 10, None)
        assert mock_token.call_count == 0


class TestBalancePositionErrorPropagation:
    """Task 9 (RT-04): balance/position lookup failures propagate (fail closed)."""

    @pytest.mark.asyncio
    async def test_get_balance_propagates_kis_api_error(self) -> None:
        broker = KISBroker("k", "s", "1234567801", "paper")
        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ),
            patch(
                "src.broker.kis.client.KISClient.get_balance",
                new=AsyncMock(side_effect=KISApiError("balance boom")),
            ),
            pytest.raises(KISApiError),
        ):
            await broker.get_balance()

    @pytest.mark.asyncio
    async def test_get_positions_propagates_kis_api_error(self) -> None:
        broker = KISBroker("k", "s", "1234567801", "paper")
        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ),
            patch(
                "src.broker.kis.client.KISClient.get_balance",
                new=AsyncMock(side_effect=KISApiError("positions boom")),
            ),
            pytest.raises(KISApiError),
        ):
            await broker.get_positions()


class TestRaiseOnErrorNonJsonBody:
    """Item 2 (I2a): HTTP error with a non-JSON body raises KISApiError."""

    @staticmethod
    def _http_error_non_json() -> AsyncMock:
        mock_resp = AsyncMock()
        mock_resp.is_success = False
        mock_resp.status_code = 503
        mock_resp.content = b"<html>Service Unavailable</html>"
        mock_resp.text = "<html>Service Unavailable</html>"
        mock_resp.reason_phrase = "Service Unavailable"

        def _boom() -> dict:
            raise ValueError("No JSON object could be decoded")

        mock_resp.json = _boom
        return mock_resp

    def test_non_json_body_raises_kis_api_error(self) -> None:
        client = KISClient("k", "s", "paper")
        with pytest.raises(KISApiError, match="503"):
            client._raise_on_error(self._http_error_non_json(), "balance")


class TestKISPaginationAndDayRollover:
    """Phase L2: 연속조회(tr_cont) 페이지네이션 및 익일 메모리 주문 초기화 검증."""

    @staticmethod
    def _paged_resp(payload: dict, tr_cont: str = "") -> AsyncMock:
        mock_resp = AsyncMock()
        mock_resp.is_success = True
        mock_resp.status_code = 200
        mock_resp.headers = {"tr_cont": tr_cont}
        mock_resp.json = lambda: payload
        return mock_resp

    @pytest.mark.asyncio
    async def test_get_balance_and_today_orders_paginate_with_tr_cont(self) -> None:
        client = KISClient("k", "s", "paper")
        bal_p1 = self._paged_resp(
            {
                "rt_cd": "0",
                "output1": [{"pdno": "005930", "hldg_qty": "10"}],
                "output2": [{"dnca_tot_amt": "10000000"}],
                "ctx_area_fk100": "FK1",
                "ctx_area_nk100": "NK1",
            },
            tr_cont="M",
        )
        bal_p2 = self._paged_resp(
            {
                "rt_cd": "0",
                "output1": [{"pdno": "000660", "hldg_qty": "5"}],
                "output2": [{"dnca_tot_amt": "10000000"}],
                "ctx_area_fk100": "",
                "ctx_area_nk100": "",
            },
            tr_cont="D",
        )
        expected_pages = 2
        with patch.object(
            httpx.AsyncClient, "get", new=AsyncMock(side_effect=[bal_p1, bal_p2])
        ) as mock_get:
            merged = await client.get_balance("1234567801", "tok")
        assert mock_get.call_count == expected_pages
        assert mock_get.call_args_list[1].kwargs["headers"]["tr_cont"] == "N"
        assert mock_get.call_args_list[1].kwargs["params"]["CTX_AREA_FK100"] == "FK1"
        assert mock_get.call_args_list[1].kwargs["params"]["CTX_AREA_NK100"] == "NK1"
        assert [r["pdno"] for r in merged["output1"]] == ["005930", "000660"]

        ord_p1 = self._paged_resp(
            {
                "rt_cd": "0",
                "output1": [{"odno": "001", "pdno": "005930"}],
                "ctx_area_fk100": "OFK1",
                "ctx_area_nk100": "ONK1",
            },
            tr_cont="F",
        )
        ord_p2 = self._paged_resp(
            {
                "rt_cd": "0",
                "output1": [{"odno": "002", "pdno": "000660"}],
                "ctx_area_fk100": "",
                "ctx_area_nk100": "",
            },
            tr_cont="D",
        )
        with patch.object(
            httpx.AsyncClient, "get", new=AsyncMock(side_effect=[ord_p1, ord_p2])
        ) as mock_get:
            merged_ord = await client.get_today_orders("1234567801", "tok")
        assert mock_get.call_count == expected_pages
        assert mock_get.call_args_list[1].kwargs["headers"]["tr_cont"] == "N"
        assert mock_get.call_args_list[1].kwargs["params"]["CTX_AREA_FK100"] == "OFK1"
        assert [r["odno"] for r in merged_ord["output1"]] == ["001", "002"]

    @pytest.mark.asyncio
    async def test_get_today_orders_clears_stale_orders_on_new_kst_date(self) -> None:
        from datetime import date  # noqa: PLC0415

        broker = KISBroker("k", "s", "1234567801", "paper")
        place_ok = self._paged_resp(
            {
                "rt_cd": "0",
                "msg1": "ok",
                "output": {"ODNO": "0001234567", "KRX_FWDG_ORD_ORGNO": "06010"},
            }
        )
        empty_orders = self._paged_resp({"rt_cd": "0", "output1": []})
        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ),
            patch.object(httpx.AsyncClient, "post", new=AsyncMock(return_value=place_ok)),
            patch.object(httpx.AsyncClient, "get", new=AsyncMock(return_value=empty_orders)),
            patch.object(broker, "_today_kst", return_value=date(2023, 5, 2)),
        ):
            await broker.place_buy_order("005930", 10, 50000)
            same_day = await broker.get_today_orders()
            assert len(same_day) == 1

        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ),
            patch.object(httpx.AsyncClient, "get", new=AsyncMock(return_value=empty_orders)),
            patch.object(broker, "_today_kst", return_value=date(2023, 5, 3)),
        ):
            next_day = await broker.get_today_orders()
            assert next_day == []

    @pytest.mark.asyncio
    async def test_pagination_handles_uppercase_tr_cont_and_warns_on_max_pages(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        import logging  # noqa: PLC0415

        from src.broker.kis.client import _MAX_PAGES  # noqa: PLC0415

        client = KISClient("k", "s", "paper")
        upper_p1 = AsyncMock()
        upper_p1.is_success = True
        upper_p1.status_code = 200
        upper_p1.headers = {"TR_CONT": "M"}
        upper_p1.json = lambda: {
            "rt_cd": "0",
            "output1": [{"pdno": "005930", "hldg_qty": "1"}],
            "output2": [{"dnca_tot_amt": "1000000"}],
            "ctx_area_fk100": "FK",
            "ctx_area_nk100": "NK",
        }
        with (
            caplog.at_level(logging.WARNING),
            patch.object(httpx.AsyncClient, "get", new=AsyncMock(return_value=upper_p1)) as m_get,
        ):
            merged = await client.get_balance("1234567801", "tok")

        assert m_get.call_count == _MAX_PAGES
        assert len(merged["output1"]) == _MAX_PAGES
        assert "pagination truncated" in caplog.text


class TestKISQuoteApi:
    """KIS 시가/현재가 조회 API(FHKST01010100) 및 Quote 파싱 검증."""

    @pytest.mark.asyncio
    async def test_get_current_price_and_broker_get_quote(self) -> None:
        from src.broker.base import Quote  # noqa: PLC0415

        payload = {
            "rt_cd": "0",
            "output": {
                "stck_prpr": "71500",
                "stck_oprc": "71000",
                "stck_sdpr": "70000",
                "stck_mxpr": "91000",
                "stck_llam": "49000",
                "acml_vol": "1234567",
            },
        }
        mock_resp = AsyncMock()
        mock_resp.is_success = True
        mock_resp.status_code = 200
        mock_resp.json = lambda: payload

        client = KISClient("k", "s", "paper")
        with patch.object(
            httpx.AsyncClient, "get", new=AsyncMock(return_value=mock_resp)
        ) as mock_get:
            raw = await client.get_current_price("tok", "005930")

        assert raw["rt_cd"] == "0"
        call_url = mock_get.call_args.args[0]
        assert call_url.endswith("/uapi/domestic-stock/v1/quotations/inquire-price")
        assert mock_get.call_args.kwargs["headers"]["tr_id"] == "FHKST01010100"
        assert mock_get.call_args.kwargs["params"] == {
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_INPUT_ISCD": "005930",
        }

        broker = KISBroker("k", "s", "1234567801", "paper")
        with (
            patch(
                "src.broker.kis.client.KISClient.ensure_token",
                new=AsyncMock(return_value="tok"),
            ),
            patch.object(httpx.AsyncClient, "get", new=AsyncMock(return_value=mock_resp)),
        ):
            quote = await broker.get_quote("005930")

        assert quote == Quote(
            code="005930",
            current_price=71_500,
            open_price=71_000,
            prev_close=70_000,
            upper_limit=91_000,
            lower_limit=49_000,
            volume=1_234_567,
        )
