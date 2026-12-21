"""Risk Manager — 9-stage 위험 검사 파이프라인.

04_RISK_MANAGER.md §6~§27 근거.

Pipeline 순서:
1. Input Validation
2. Market Status Check
3. Cash / Buying Power
4. Position Limit
5. Portfolio Concentration
6. Daily Loss Limit
7. Order Size Limit
8. Total Investment Limit
9. Final Decision
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from trading_engine.common import Money, Side
from trading_engine.risk.risk_calculations import (
    calculate_cash_limit,
    calculate_order_limit,
    calculate_position_limit,
    calculate_total_investment_limit,
    check_daily_loss,
)
from trading_engine.risk.risk_models import (
    RiskCheckRequest,
    RiskConfig,
    RiskDecision,
    RiskDecisionType,
    RiskMetrics,
    RiskReason,
)


class RiskManager:
    """9-stage 위험 검사 파이프라인 (04_RISK_MANAGER §2, §6)."""

    def __init__(
        self,
        config: RiskConfig | None = None,
        start_of_day_equity: Money | None = None,
    ) -> None:
        self._config = config or RiskConfig()
        self._start_of_day_equity = start_of_day_equity

    @property
    def config(self) -> RiskConfig:
        """설정된 RiskConfig를 반환한다."""
        return self._config

    @property
    def max_positions(self) -> int:
        """설정된 최대 동시 보유 포지션 수를 반환한다."""
        return self._config.max_positions

    @property
    def start_of_day_equity(self) -> Money | None:
        """일일 손실 한도 기준 자산을 반환한다."""
        return self._start_of_day_equity

    def set_start_of_day_equity(self, equity: Money | None) -> None:
        """당일 일일 손실 한도 기준 자산을 갱신한다."""
        self._start_of_day_equity = equity

    def evaluate(self, request: RiskCheckRequest) -> RiskDecision:
        reasons: list[RiskReason] = []

        # Stage 1: Input Validation (§7)
        if not self._validate_input(request, reasons):
            return self._reject(request, reasons)

        # Stage 2: Market Status (§8)
        if not self._check_market(request, reasons):
            return self._reject(request, reasons)

        # Stage 6: Daily Loss Limit (§15) — 신규 매수만 차단, 매도는 허용
        if request.order.side == Side.BUY:  # noqa: SIM102
            if not self._check_daily_loss(request, reasons):
                return self._reject(request, reasons)

        # Stage 3~5, 7~8: 한도 계산
        limits = self._calculate_limits(request, reasons)

        # 수량 결정
        approved_qty = min(
            request.order.quantity,
            limits["cash_limit_qty"],
            limits["position_limit_qty"],
            limits["order_limit_qty"],
            limits["total_invest_limit_qty"],
            limits["position_count_ok_qty"],
        )

        if approved_qty <= 0:
            reasons.append(
                RiskReason(
                    code="ALL_LIMITS_EXCEEDED",
                    message="모든 한도 초과로 주문 불가",
                    severity="WARN",
                )
            )
            return self._reject(request, reasons)

        decision_type = (
            RiskDecisionType.APPROVE
            if approved_qty >= request.order.quantity
            else RiskDecisionType.REDUCE
        )

        estimated_value = approved_qty * request.order.estimated_price
        exposure_pct = (
            estimated_value / request.portfolio.equity
            if request.portfolio.equity > 0
            else Decimal("0")
        )

        return RiskDecision(
            approved=decision_type != RiskDecisionType.REJECT,
            approved_quantity=approved_qty,
            original_quantity=request.order.quantity,
            decision=decision_type,
            reasons=reasons,
            metrics=RiskMetrics(
                approved_quantity=approved_qty,
                cash_available=request.portfolio.cash,
                current_exposure_pct=exposure_pct,
                position_count=request.portfolio.position_count,
            ),
            timestamp=datetime.now(),  # noqa: DTZ005
        )

    # ------------------------------------------------------------------
    # Stage 1: Input Validation
    # ------------------------------------------------------------------

    def _validate_input(
        self, request: RiskCheckRequest, reasons: list[RiskReason]
    ) -> bool:
        order = request.order
        valid = True

        if order.quantity <= 0:
            reasons.append(
                RiskReason(
                    code="INVALID_QUANTITY",
                    message=f"잘못된 수량: {order.quantity}",
                    severity="ERROR",
                )
            )
            valid = False

        if order.estimated_price <= 0:
            reasons.append(
                RiskReason(
                    code="INVALID_PRICE",
                    message=f"잘못된 가격: {order.estimated_price}",
                    severity="ERROR",
                )
            )
            valid = False

        if request.portfolio.equity <= 0:
            reasons.append(
                RiskReason(
                    code="NO_EQUITY",
                    message="자산 없음",
                    severity="ERROR",
                )
            )
            valid = False

        return valid

    # ------------------------------------------------------------------
    # Stage 2: Market Status
    # ------------------------------------------------------------------

    def _check_market(
        self, request: RiskCheckRequest, reasons: list[RiskReason]
    ) -> bool:
        if request.market.market_status != "NORMAL":
            reasons.append(
                RiskReason(
                    code="MARKET_NOT_NORMAL",
                    message=f"시장 상태 비정상: {request.market.market_status}",
                    severity="ERROR",
                )
            )
            return False
        return True

    # ------------------------------------------------------------------
    # Stage 6: Daily Loss Limit (§15)
    # ------------------------------------------------------------------

    def _check_daily_loss(
        self, request: RiskCheckRequest, reasons: list[RiskReason]
    ) -> bool:
        if self._start_of_day_equity is None:
            return True

        if check_daily_loss(
            current_equity=request.portfolio.equity,
            start_equity=self._start_of_day_equity,
            max_loss_pct=self._config.max_daily_loss_pct,
        ):
            reasons.append(
                RiskReason(
                    code="DAILY_LOSS_LIMIT",
                    message="일일 손실 한도 도달 — 신규 매수 제한",
                    severity="ERROR",
                    value=request.portfolio.equity,
                    limit=self._start_of_day_equity,
                )
            )
            return False
        return True

    # ------------------------------------------------------------------
    # 한도 계산 (§9~§16)
    # ------------------------------------------------------------------

    def _calculate_limits(
        self, request: RiskCheckRequest, reasons: list[RiskReason]
    ) -> dict[str, Money]:
        order = request.order
        portfolio = request.portfolio
        equity = portfolio.equity
        cfg = self._config
        is_buy = order.side == Side.BUY

        # 매도 주문: 현금·투자한도 제한 없음 (매도는 현금 증가, exposure 감소)
        if not is_buy:
            return {
                "cash_limit_qty": order.quantity,
                "position_limit_qty": order.quantity,
                "order_limit_qty": order.quantity,
                "total_invest_limit_qty": order.quantity,
                "position_count_ok_qty": order.quantity,
            }

        # 매수 주문: 전체 한도 적용
        # Cash limit
        cash_available = calculate_cash_limit(
            portfolio.cash, cfg.min_cash_pct, equity
        )
        cash_limit_qty = (
            cash_available / order.estimated_price
            if order.estimated_price > 0
            else Decimal("0")
        )

        # Position limit (§10): 종목별 보유액이 전달되면 해당 종목 기준으로 한도를 계산한다.
        current_pos_value = (
            order.current_symbol_exposure
            if order.current_symbol_exposure is not None
            else portfolio.total_exposure
        )
        pos_remaining = calculate_position_limit(
            equity, current_pos_value, cfg.max_position_pct
        )
        position_limit_qty = (
            pos_remaining / order.estimated_price
            if order.estimated_price > 0
            else Decimal("0")
        )

        # Order size limit (§16)
        order_cap = calculate_order_limit(equity, cfg.max_order_pct)
        order_limit_qty = (
            order_cap / order.estimated_price
            if order.estimated_price > 0
            else Decimal("0")
        )

        # Total investment limit (§13)
        total_remaining = calculate_total_investment_limit(
            equity, portfolio.total_exposure, cfg.max_total_invested_pct
        )
        total_invest_limit_qty = (
            total_remaining / order.estimated_price
            if order.estimated_price > 0
            else Decimal("0")
        )

        # Max position count (§14)
        if (
            portfolio.position_count >= cfg.max_positions
            and order.side == Side.BUY
        ):
            reasons.append(
                RiskReason(
                    code="MAX_POSITIONS",
                    message=f"최대 포지션 수 도달: {cfg.max_positions}",
                    severity="WARN",
                )
            )
            position_count_ok_qty = Decimal("0")
        else:
            position_count_ok_qty = order.quantity

        return {
            "cash_limit_qty": cash_limit_qty,
            "position_limit_qty": position_limit_qty,
            "order_limit_qty": order_limit_qty,
            "total_invest_limit_qty": total_invest_limit_qty,
            "position_count_ok_qty": position_count_ok_qty,
        }

    # ------------------------------------------------------------------
    # Decision helpers
    # ------------------------------------------------------------------

    def _reject(
        self, request: RiskCheckRequest, reasons: list[RiskReason]
    ) -> RiskDecision:
        return RiskDecision(
            approved=False,
            approved_quantity=Decimal("0"),
            original_quantity=request.order.quantity,
            decision=RiskDecisionType.REJECT,
            reasons=reasons,
            metrics=RiskMetrics(
                cash_available=request.portfolio.cash,
                position_count=request.portfolio.position_count,
            ),
            timestamp=datetime.now(),  # noqa: DTZ005
        )
