"""
AutoResearchStock — KIS OpenAPI broker implementing BrokerAdapter.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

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


def _parse_balance(raw: dict[str, Any]) -> Balance:
    output2 = raw.get("output2", [])
    if isinstance(output2, dict):
        output2 = [output2]
    output = output2[0] if output2 else {}
    total = int(output.get("dnca_tot_amt", 0))
    available = int(output.get("nass_amt", total))
    value = int(output.get("tot_evlu_amt", total))
    return Balance(total_krw=total, available_krw=available, total_value_krw=value)


def _parse_position(item: dict[str, Any]) -> Position:
    return Position(
        code=item.get("pdno", ""),
        name=item.get("prdt_name", ""),
        quantity=int(item.get("hldg_qty", 0)),
        avg_price=int(float(item.get("pchs_avg_pric", 0))),
        current_price=int(float(item.get("prpr", 0))),
        profit_krw=int(float(item.get("evlu_pfls_amt", 0))),
        profit_pct=float(item.get("evlu_pfls_rt", 0)),
    )


def _parse_order_result(raw: dict[str, Any], side: OrderSide) -> OrderResult:
    output = raw.get("output", {})
    if not isinstance(output, dict):
        output = {}
    # KIS order-cash replies use uppercase keys (ODNO/ORD_TMD); accept
    # lowercase as well for forward tolerance.
    odno = str(output.get("ODNO") or output.get("odno") or "")
    if not odno:
        raise KISApiError(f"KIS order rejected: missing odno (msg={raw.get('msg1', '')})")
    return OrderResult(
        order_id=odno,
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
            raise

    async def get_positions(self) -> list[Position]:
        token = await self._client.ensure_token()
        raw = await self._client.get_balance(self._account, token)
        output1 = raw.get("output1", [])
        if isinstance(output1, dict):
            output1 = [output1]
        return [_parse_position(item) for item in output1]

    async def place_buy_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        if price is None:
            raise ValueError("price required: market orders not supported")
        token = await self._client.ensure_token()
        order_price = price
        try:
            raw = await self._client.place_order(
                self._account, token, code, qty, order_price, is_buy=True
            )
            result = _parse_order_result(raw, OrderSide.BUY)
            output = raw.get("output", {})
            if not isinstance(output, dict):
                output = {}
            self._orders.append(
                Order(
                    order_id=result.order_id,
                    code=code,
                    side=OrderSide.BUY,
                    quantity=qty,
                    price=price,
                    filled_quantity=0,
                    status=OrderStatusKind.PENDING,
                    created_at=datetime.now(UTC),
                    krx_fwdg_ord_orgno=str(output.get("KRX_FWDG_ORD_ORGNO") or ""),
                )
            )
            return result
        except KISApiError as e:
            return OrderResult(
                "", code, OrderSide.BUY, qty, price, OrderStatusKind.REJECTED, str(e)
            )

    async def place_sell_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        if price is None:
            raise ValueError("price required: market orders not supported")
        token = await self._client.ensure_token()
        order_price = price
        try:
            raw = await self._client.place_order(
                self._account, token, code, qty, order_price, is_buy=False
            )
            result = _parse_order_result(raw, OrderSide.SELL)
            output = raw.get("output", {})
            if not isinstance(output, dict):
                output = {}
            self._orders.append(
                Order(
                    order_id=result.order_id,
                    code=code,
                    side=OrderSide.SELL,
                    quantity=qty,
                    price=price,
                    filled_quantity=0,
                    status=OrderStatusKind.PENDING,
                    created_at=datetime.now(UTC),
                    krx_fwdg_ord_orgno=str(output.get("KRX_FWDG_ORD_ORGNO") or ""),
                )
            )
            return result
        except KISApiError as e:
            return OrderResult(
                "", code, OrderSide.SELL, qty, price, OrderStatusKind.REJECTED, str(e)
            )

    async def cancel_order(self, order_id: str, exch: str = "KRX") -> bool:
        pos = next(
            (
                i
                for i, o in enumerate(self._orders)
                if o.order_id == order_id and o.status == OrderStatusKind.PENDING
            ),
            None,
        )
        if pos is None:
            return False
        o = self._orders[pos]
        token = await self._client.ensure_token()
        try:
            await self._client.cancel_order(
                self._account,
                token,
                o.krx_fwdg_ord_orgno,
                o.order_id,
                o.quantity,
                o.price,
                exch=exch,
            )
        except KISApiError:
            logger.exception("Failed to cancel KIS order %s", order_id)
            return False
        self._orders[pos] = Order(
            order_id=o.order_id,
            code=o.code,
            side=o.side,
            quantity=o.quantity,
            price=o.price,
            filled_quantity=o.filled_quantity,
            status=OrderStatusKind.CANCELLED,
            created_at=o.created_at,
            krx_fwdg_ord_orgno=o.krx_fwdg_ord_orgno,
        )
        return True

    async def get_order_status(self, order_id: str) -> OrderStatusKind:
        for o in self._orders:
            if o.order_id == order_id:
                return o.status
        return OrderStatusKind.REJECTED

    async def get_today_orders(self) -> list[Order]:
        return self._orders

    async def close(self) -> None:
        await self._client.close()
