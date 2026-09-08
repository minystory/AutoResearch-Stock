"""
AutoResearchStock — KIS OpenAPI broker implementing BrokerAdapter.
"""
from __future__ import annotations

import logging

from src.broker.base import (
    Balance,
    Order,
    OrderResult,
    OrderSide,
    OrderStatusKind,
    Position,
)
from src.broker.kis.client import KISApiError, KISClient

logger = logging.getLogger("autoresearchstock.broker.kis")


def _parse_balance(raw: dict) -> Balance:
    output2 = raw.get("output2", [])
    if isinstance(output2, dict):
        output2 = [output2]
    output = output2[0] if output2 else {}
    total = int(output.get("dnca_tot_amt", 0))
    available = int(output.get("nass_amt", total))
    value = int(output.get("tot_evlu_amt", total))
    return Balance(total_krw=total, available_krw=available, total_value_krw=value)


def _parse_position(item: dict) -> Position:
    return Position(
        code=item.get("pdno", ""),
        name=item.get("prdt_name", ""),
        quantity=int(item.get("hldg_qty", 0)),
        avg_price=int(float(item.get("pchs_avg_pric", 0))),
        current_price=int(float(item.get("prpr", 0))),
        profit_krw=int(float(item.get("evlu_pfls_amt", 0))),
        profit_pct=float(item.get("evlu_pfls_rt", 0)),
    )


def _parse_order_result(raw: dict, side: OrderSide) -> OrderResult:
    output = raw.get("output", {})
    return OrderResult(
        order_id=output.get("odno", ""),
        code=output.get("pdno", ""),
        side=side,
        quantity=int(output.get("ord_qty", 0)),
        price=int(output.get("ord_unpr", 0)) if output.get("ord_unpr") else None,
        status=OrderStatusKind.PENDING,
        message=raw.get("msg1", ""),
    )


class KISBroker:
    """BrokerAdapter implementation using KIS OpenAPI.

    Usage:
        broker = KISBroker(app_key, app_secret, account, account_type="paper")
        balance = await broker.get_balance()
        result = await broker.place_buy_order("005930", 10, 50000)
    """

    def __init__(
        self,
        app_key: str,
        app_secret: str,
        account_number: str,
        account_type: str = "paper",
    ) -> None:
        self._client = KISClient(app_key, app_secret, account_type)
        self._account = account_number
        self._type = account_type
        self._orders: list[Order] = []

    @property
    def is_paper(self) -> bool:
        return self._type == "paper"

    async def get_balance(self) -> Balance:
        token = await self._client.ensure_token()
        try:
            raw = await self._client.get_balance(self._account, token)
            return _parse_balance(raw)
        except KISApiError:
            logger.exception("Failed to fetch KIS balance")
            return Balance(0, 0, 0)

    async def get_positions(self) -> list[Position]:
        token = await self._client.ensure_token()
        try:
            raw = await self._client.get_balance(self._account, token)
        except KISApiError:
            return []
        output1 = raw.get("output1", [])
        if isinstance(output1, dict):
            output1 = [output1]
        return [_parse_position(item) for item in output1]

    async def place_buy_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        token = await self._client.ensure_token()
        order_price = price or 0
        try:
            raw = await self._client.place_order(
                self._account, token, code, qty, order_price, is_buy=True
            )
            return _parse_order_result(raw, OrderSide.BUY)
        except KISApiError as e:
            return OrderResult("", code, OrderSide.BUY, qty, price, OrderStatusKind.REJECTED, str(e))

    async def place_sell_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        token = await self._client.ensure_token()
        order_price = price or 0
        try:
            raw = await self._client.place_order(
                self._account, token, code, qty, order_price, is_buy=False
            )
            return _parse_order_result(raw, OrderSide.SELL)
        except KISApiError as e:
            return OrderResult("", code, OrderSide.SELL, qty, price, OrderStatusKind.REJECTED, str(e))

    async def cancel_order(self, order_id: str) -> bool:
        # KIS cancel order requires separate API; stub for now
        logger.warning("KIS cancel_order not yet implemented")
        return False

    async def get_order_status(self, order_id: str) -> OrderStatusKind:
        for o in self._orders:
            if o.order_id == order_id:
                return o.status
        return OrderStatusKind.REJECTED

    async def get_today_orders(self) -> list[Order]:
        return self._orders

    async def close(self) -> None:
        await self._client.close()
