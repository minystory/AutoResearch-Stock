"""
AutoResearchStock — KIS OpenAPI broker implementing BrokerAdapter.
"""
from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx

from src.broker.base import (
    Balance,
    Order,
    OrderResult,
    OrderSide,
    OrderStatusKind,
    Position,
    Quote,
)
from src.broker.kis.client import KST, KISApiError, KISClient
from src.collector.kis_gate import KisCallGate

logger = logging.getLogger("autoresearchstock.broker.kis")


def _parse_balance(raw: dict[str, Any]) -> Balance:
    """inquire-balance 응답을 파싱한다.

    nass_amt는 순자산총액(주식평가+예수금)이므로 available_krw에 쓰지 않고,
    가수도정산금액(prvs_rcdl_excc_amt) → 예수금총액(dnca_tot_amt) 순으로 보수적 fallback 한다.
    정확한 주문가능현금은 get_orderable_cash() (inquire-psbl-order)를 사용한다.
    """
    output2 = raw.get("output2", [])
    if isinstance(output2, dict):
        output2 = [output2]
    output = output2[0] if output2 else {}
    total = int(float(output.get("dnca_tot_amt", 0) or 0))
    available_raw = output.get("prvs_rcdl_excc_amt")
    available = int(float(available_raw)) if available_raw not in (None, "") else total
    value = int(float(output.get("tot_evlu_amt", total) or total))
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


def _parse_order_result(
    raw: dict[str, Any],
    side: OrderSide,
    *,
    code: str = "",
    qty: int = 0,
    price: int | None = None,
) -> OrderResult:
    """KIS order-cash 응답을 파싱한다.

    order-cash output은 KRX_FWDG_ORD_ORGNO/ODNO/ORD_TMD만 반환하므로
    호출자가 전달한 code/qty/price를 우선 사용한다.
    """
    output = raw.get("output", {})
    if not isinstance(output, dict):
        output = {}
    odno = str(output.get("ODNO") or output.get("odno") or "")
    if not odno:
        raise KISApiError(f"KIS order rejected: missing odno (msg={raw.get('msg1', '')})")
    resolved_code = code or str(output.get("PDNO") or output.get("pdno") or "")
    raw_qty = output.get("ORD_QTY") or output.get("ord_qty")
    resolved_qty = qty if qty > 0 else int(raw_qty or 0)
    raw_price = output.get("ORD_UNPR") or output.get("ord_unpr")
    resolved_price = price if price is not None else (int(raw_price) if raw_price else None)
    return OrderResult(
        order_id=odno,
        code=resolved_code,
        side=side,
        quantity=resolved_qty,
        price=resolved_price,
        status=OrderStatusKind.PENDING,
        message=raw.get("msg1", ""),
    )


def _parse_daily_order(item: dict[str, Any]) -> Order:
    """KIS inquire-daily-ccld 단건 응답을 Order로 변환한다."""
    odno = str(item.get("odno") or item.get("ODNO") or "")
    code = str(item.get("pdno") or item.get("PDNO") or "")
    side_cd = str(item.get("sll_buy_dvsn_cd") or "")
    side = OrderSide.SELL if side_cd == "01" else OrderSide.BUY
    qty = int(float(item.get("ord_qty", 0) or 0))
    filled_qty = int(float(item.get("tot_ccld_qty", 0) or 0))
    price_raw = item.get("ord_unpr")
    price = int(float(price_raw)) if price_raw not in (None, "", "0", 0) else None
    filled_amt_raw = item.get("tot_ccld_amt")
    filled_amount = (
        int(float(filled_amt_raw)) if filled_amt_raw not in (None, "", "0", 0) else 0
    )
    avg_px_raw = item.get("avg_prvs")
    if avg_px_raw not in (None, "", "0", 0):
        avg_fill_price: int | None = int(float(avg_px_raw))
    elif filled_qty > 0 and filled_amount > 0:
        avg_fill_price = filled_amount // filled_qty
    else:
        avg_fill_price = None
    orgno = str(item.get("ord_gno_brno") or item.get("krx_fwdg_ord_orgno") or "")
    cncl_yn = str(item.get("cncl_yn") or "").upper()
    cncl_cfrm_qty = int(float(item.get("cncl_cfrm_qty", 0) or 0))
    rmn_qty_raw = item.get("rmn_qty")
    rmn_qty = (
        int(float(rmn_qty_raw)) if rmn_qty_raw not in (None, "") else max(0, qty - filled_qty)
    )
    if cncl_yn == "Y" or (cncl_cfrm_qty > 0 and rmn_qty == 0):
        status = OrderStatusKind.CANCELLED
    elif qty > 0 and filled_qty >= qty:
        status = OrderStatusKind.FILLED
    elif filled_qty > 0:
        status = OrderStatusKind.PARTIAL
    else:
        status = OrderStatusKind.PENDING
    return Order(
        order_id=odno,
        code=code,
        side=side,
        quantity=qty,
        price=price,
        filled_quantity=filled_qty,
        status=status,
        created_at=datetime.now(UTC),
        krx_fwdg_ord_orgno=orgno,
        avg_fill_price=avg_fill_price,
        filled_amount=filled_amount,
    )


def _parse_quote(code: str, raw: dict[str, Any]) -> Quote:
    """inquire-price 응답을 Quote 스냅샷으로 변환한다."""
    output = raw.get("output", {})
    if not isinstance(output, dict):
        output = {}
    cur_px = int(float(output.get("stck_prpr", 0) or 0))
    open_raw = output.get("stck_oprc")
    open_px = int(float(open_raw)) if open_raw not in (None, "", "0", 0) else cur_px
    prev_px = int(float(output.get("stck_sdpr", 0) or 0))
    upper_px = int(float(output.get("stck_mxpr", 0) or 0))
    lower_px = int(float(output.get("stck_llam", 0) or 0))
    vol = int(float(output.get("acml_vol", 0) or 0))
    return Quote(
        code=code,
        current_price=cur_px,
        open_price=open_px,
        prev_close=prev_px,
        upper_limit=upper_px,
        lower_limit=lower_px,
        volume=vol,
    )


class KISBroker:
    """BrokerAdapter implementation using KIS OpenAPI.

    Usage:
        broker = KISBroker(app_key, app_secret, account, account_type="paper")
        balance = await broker.get_balance()
        result = await broker.place_buy_order("005930", 10, 50000)
    """

    def __init__(  # noqa: PLR0913
        self,
        app_key: str,
        app_secret: str,
        account_number: str,
        account_type: str = "paper",
        *,
        gate: KisCallGate | None = None,
        token_cache_path: Path | None = None,
        preserve_memory_on_empty: bool = True,
    ) -> None:
        self._client = KISClient(
            app_key,
            app_secret,
            account_type,
            gate=gate,
            token_cache_path=token_cache_path,
        )
        self._account = account_number
        self._type = account_type
        self._orders: list[Order] = []
        self._orders_date: date | None = None
        self._preserve_memory_on_empty = preserve_memory_on_empty

    def _today_kst(self) -> date:
        return datetime.now(KST).date()

    def _reset_orders_if_new_day(self) -> None:
        today = self._today_kst()
        if self._orders_date is not None and self._orders_date != today:
            self._orders.clear()
        self._orders_date = today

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

    async def get_balance_and_positions(self) -> tuple[Balance, list[Position]]:
        """단일 inquire-balance 호출로 잔고와 보유 포지션을 함께 파싱한다."""
        token = await self._client.ensure_token()
        try:
            raw = await self._client.get_balance(self._account, token)
            balance = _parse_balance(raw)
            output1 = raw.get("output1", [])
            if isinstance(output1, dict):
                output1 = [output1]
            positions = [_parse_position(item) for item in output1]
            return balance, positions
        except KISApiError:
            logger.exception("Failed to fetch KIS balance and positions")
            raise

    async def get_orderable_cash(self, code: str, price: int) -> int:
        """inquire-psbl-order TR로 실제 주문가능현금을 조회한다."""
        token = await self._client.ensure_token()
        raw = await self._client.get_orderable_cash(self._account, token, code, price)
        output = raw.get("output", {})
        if not isinstance(output, dict):
            return 0
        val = output.get("ord_psbl_cash") or output.get("nrcvb_buy_amt") or 0
        return int(float(val))

    async def get_quote(self, code: str) -> Quote:
        """inquire-price TR로 종목 현재가·시가·상하한가를 조회한다."""
        token = await self._client.ensure_token()
        raw = await self._client.get_current_price(token, code)
        return _parse_quote(code, raw)

    async def place_buy_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        if price is None:
            raise ValueError("price required: market orders not supported")
        self._reset_orders_if_new_day()
        token = await self._client.ensure_token()
        order_price = price
        try:
            raw = await self._client.place_order(
                self._account, token, code, qty, order_price, is_buy=True
            )
            result = _parse_order_result(raw, OrderSide.BUY, code=code, qty=qty, price=price)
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
        except (httpx.TimeoutException, httpx.HTTPError, OSError) as exc:
            # 전송 이후 타임아웃/네트워크 오류는 접수 여부 미확인(UNKNOWN)으로 반환한다.
            logger.exception("Buy order transport error for %s (status UNKNOWN)", code)
            return OrderResult(
                "",
                code,
                OrderSide.BUY,
                qty,
                price,
                OrderStatusKind.UNKNOWN,
                f"network_error: {type(exc).__name__}",
            )

    async def place_sell_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult:
        if price is None:
            raise ValueError("price required: market orders not supported")
        self._reset_orders_if_new_day()
        token = await self._client.ensure_token()
        order_price = price
        try:
            raw = await self._client.place_order(
                self._account, token, code, qty, order_price, is_buy=False
            )
            result = _parse_order_result(raw, OrderSide.SELL, code=code, qty=qty, price=price)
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
        except (httpx.TimeoutException, httpx.HTTPError, OSError) as exc:
            # 전송 이후 타임아웃/네트워크 오류는 접수 여부 미확인(UNKNOWN)으로 반환한다.
            logger.exception("Sell order transport error for %s (status UNKNOWN)", code)
            return OrderResult(
                "",
                code,
                OrderSide.SELL,
                qty,
                price,
                OrderStatusKind.UNKNOWN,
                f"network_error: {type(exc).__name__}",
            )

    async def cancel_order(self, order_id: str, exch: str = "KRX") -> bool:
        """PENDING 또는 PARTIAL 주문의 미체결 잔량을 취소한다 (호출 전 당일 체결 동기화)."""
        cancellable = (OrderStatusKind.PENDING, OrderStatusKind.PARTIAL)
        await self.get_today_orders()
        pos = next(
            (i for i, o in enumerate(self._orders) if o.order_id == order_id),
            None,
        )
        if pos is None or self._orders[pos].status not in cancellable:
            return False
        o = self._orders[pos]
        remaining_qty = max(0, o.quantity - o.filled_quantity)
        if remaining_qty <= 0:
            return False
        token = await self._client.ensure_token()
        try:
            await self._client.cancel_order(
                self._account,
                token,
                o.krx_fwdg_ord_orgno,
                o.order_id,
                remaining_qty,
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
        """일별 주문체결 API를 동기화해 주문 상태를 반환한다."""
        orders = await self.get_today_orders()
        for o in orders:
            if o.order_id == order_id:
                return o.status
        return OrderStatusKind.REJECTED

    async def get_today_orders(self) -> list[Order]:
        """KIS inquire-daily-ccld API에서 당일 주문/체결 내역을 동기화해 복사본으로 반환한다."""
        self._reset_orders_if_new_day()
        token = await self._client.ensure_token()
        raw = await self._client.get_today_orders(self._account, token)
        output1 = raw.get("output1", [])
        if isinstance(output1, dict):
            output1 = [output1]
        # 단위 테스트 목 응답(output1: [])에서 메모리 주문 추적을 유지하려면 True를 사용한다.
        # 실전 경로(create_kis_broker)는 False로 설정해 API 응답을 정본으로 동기화한다.
        if output1:
            known_orgno = {o.order_id: o.krx_fwdg_ord_orgno for o in self._orders}
            synced: list[Order] = []
            for item in output1:
                parsed = _parse_daily_order(item)
                if not parsed.krx_fwdg_ord_orgno and parsed.order_id in known_orgno:
                    parsed = Order(
                        order_id=parsed.order_id,
                        code=parsed.code,
                        side=parsed.side,
                        quantity=parsed.quantity,
                        price=parsed.price,
                        filled_quantity=parsed.filled_quantity,
                        status=parsed.status,
                        created_at=parsed.created_at,
                        krx_fwdg_ord_orgno=known_orgno[parsed.order_id],
                        avg_fill_price=parsed.avg_fill_price,
                        filled_amount=parsed.filled_amount,
                    )
                synced.append(parsed)
            self._orders = synced
        elif not self._preserve_memory_on_empty:
            self._orders = []
        return list(self._orders)

    async def close(self) -> None:
        await self._client.close()
