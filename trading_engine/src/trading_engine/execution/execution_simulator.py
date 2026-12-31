"""Execution Simulator — OrderIntent를 Fill로 변환 (시가 상한가·연도별 세율 지원).

03_EXECUTION_SIMULATOR.md §1~§37 근거.

핵심 규칙:
- Signal(Day N Close) → Fill(Day N+1 Open) — Same-bar execution 금지
- 결정론적: 같은 입력 → 같은 출력
- 초기 버전: MARKET 주문만, Full Fill or Rejected
"""

from __future__ import annotations

from decimal import Decimal

from trading_engine.common import ExecutionStatus, Fill, Side
from trading_engine.execution.cost_model import (
    CostModel,
    calculate_fee,
    calculate_slippage_price,
    calculate_tax,
    krx_lower_limit_price,
    round_price_to_krx_tick,
)
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent

_LIMIT_UP_THRESHOLD = Decimal("0.299")
OPEN_GAP_REJECTION_PREFIX = "시가 갭 과열 진입 차단"
LIMIT_UP_REJECTION_PREFIX = "시가 상한가 진입 차단"
LIMIT_DOWN_REJECTION_PREFIX = "시가 하한가 매도 불가"
ZERO_VOLUME_REJECTION_PREFIX = "거래량 0 체결 불가"


class ExecutionSimulator:
    """백테스트용 주문 체결 시뮬레이터 (03_EXECUTION_SIMULATOR §18).

    OrderIntent → ExecutionResult (Fill or Rejected)
    Portfolio를 직접 변경하지 않는다 — Fill만 반환.
    """

    def __init__(
        self,
        cost_model: CostModel | None = None,
        *,
        block_limit_down_sell: bool = False,
        block_zero_volume: bool = False,
        require_locked_high_eq_open: bool = True,
    ) -> None:
        self._cost_model = cost_model or CostModel()
        self._processed_orders: set[str] = set()
        self._block_limit_down_sell = block_limit_down_sell
        self._block_zero_volume = block_zero_volume
        self._require_locked_high_eq_open = require_locked_high_eq_open

    @property
    def cost_model(self) -> CostModel:
        """설정된 CostModel을 반환한다."""
        return self._cost_model

    def execute(  # noqa: PLR0911, PLR0913
        self,
        order: OrderIntent,
        bar: ExecutionBar,
        *,
        prev_close: Decimal | None = None,
        max_open_gap_pct: Decimal | None = None,
        block_limit_down_sell: bool | None = None,
        block_zero_volume: bool | None = None,
    ) -> tuple[ExecutionStatus, Fill | None, str | None]:
        """주문을 체결하여 (status, fill, reason)을 반환한다.

        결정론적 실행 (§28): 같은 입력 → 항상 같은 결과.
        """
        if max_open_gap_pct is not None and max_open_gap_pct < Decimal("0"):
            raise ValueError(f"max_open_gap_pct는 0 이상이어야 합니다: {max_open_gap_pct}")
        # 중복 주문 검증 (§25)
        if order.order_id in self._processed_orders:
            return (
                ExecutionStatus.REJECTED,
                None,
                f"중복 주문: {order.order_id}",
            )

        # 수량 검증 (§16)
        if order.quantity <= 0:
            return (
                ExecutionStatus.REJECTED,
                None,
                f"잘못된 수량: {order.quantity}",
            )

        # 시장 가격·거래량 검증 (§16)
        market_price = bar.open
        if market_price <= 0:
            return (
                ExecutionStatus.REJECTED,
                None,
                f"유효하지 않은 시장가: {market_price}",
            )

        blk_zv = self._block_zero_volume if block_zero_volume is None else block_zero_volume
        if blk_zv and bar.volume <= 0:
            return (
                ExecutionStatus.REJECTED,
                None,
                f"{ZERO_VOLUME_REJECTION_PREFIX}: volume={bar.volume}",
            )

        is_buy = order.side == Side.BUY
        blk_ld = (
            self._block_limit_down_sell
            if block_limit_down_sell is None
            else block_limit_down_sell
        )

        # D+1 시가 상한가·갭 과열 진입 및 점하한가 매도 락 가드 (전일 종가가 전달된 경우)
        if prev_close is not None and prev_close > 0:
            open_gap = market_price / prev_close - Decimal("1")
            if is_buy:
                if open_gap >= _LIMIT_UP_THRESHOLD:
                    return (
                        ExecutionStatus.REJECTED,
                        None,
                        f"{LIMIT_UP_REJECTION_PREFIX}: open={market_price}, "
                        f"prev_close={prev_close}",
                    )
                if max_open_gap_pct is not None and open_gap > max_open_gap_pct:
                    return (
                        ExecutionStatus.REJECTED,
                        None,
                        f"{OPEN_GAP_REJECTION_PREFIX}: gap={open_gap:.4f}, "
                        f"limit={max_open_gap_pct}",
                    )
            elif blk_ld:
                exact_lower = krx_lower_limit_price(
                    prev_close,
                    year=bar.timestamp.year,
                    is_etf=order.symbol in self._cost_model.etf_symbols,
                )
                is_locked = market_price <= exact_lower and (
                    not self._require_locked_high_eq_open or bar.high <= market_price
                )
                if is_locked:
                    return (
                        ExecutionStatus.REJECTED,
                        None,
                        f"{LIMIT_DOWN_REJECTION_PREFIX}: open={market_price}, "
                        f"lower_limit={exact_lower}, high={bar.high}, prev_close={prev_close}",
                    )

        # 체결 가격 = 다음날 시가 + 슬리피지 (+ 선택적 KRX 호가단위 라운딩)
        execution_price = calculate_slippage_price(
            market_price=market_price,
            side_is_buy=is_buy,
            slippage_rate=self._cost_model.slippage_rate,
        )
        if self._cost_model.round_to_krx_tick:
            execution_price = round_price_to_krx_tick(
                execution_price,
                side_is_buy=is_buy,
                year=bar.timestamp.year,
                is_etf=order.symbol in self._cost_model.etf_symbols,
            )

        gross_value = execution_price * order.quantity

        # 수수료 (§10)
        fee = calculate_fee(gross_value, self._cost_model.fee_rate)

        # 거래세 (§11 — 연도별 세율 및 ETF 면세 지원)
        tax_rate = self._cost_model.resolve_tax_rate(bar.timestamp.year, symbol=order.symbol)
        tax = calculate_tax(gross_value, tax_rate, is_sell=not is_buy)

        # 슬리피지 금액 (시장가와의 차이)
        slippage_amount = abs(execution_price - market_price) * order.quantity

        fill = Fill(
            fill_id=f"fill-{order.order_id}",
            order_id=order.order_id,
            symbol=order.symbol,
            side=order.side,
            quantity=order.quantity,
            price=execution_price,
            gross_value=gross_value,
            fee=fee,
            tax=tax,
            slippage=slippage_amount,
            timestamp=bar.timestamp,
        )

        self._processed_orders.add(order.order_id)
        return (ExecutionStatus.FILLED, fill, None)
