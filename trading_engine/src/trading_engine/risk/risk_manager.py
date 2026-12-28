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
from decimal import ROUND_FLOOR, Decimal

from trading_engine.common import Money, Side
from trading_engine.risk.risk_calculations import (
    calculate_cash_limit,
    calculate_order_limit,
    calculate_participation_limit,
    calculate_position_limit,
    calculate_sector_limit,
    calculate_total_investment_limit,
    check_daily_loss,
    resolve_drawdown_scale,
)
from trading_engine.risk.risk_models import (
    RiskCheckRequest,
    RiskConfig,
    RiskDecision,
    RiskDecisionType,
    RiskMetrics,
    RiskReason,
)


def _floor_qty(budget: Decimal, price: Decimal) -> Decimal:
    """예산/가격을 정수 주식 수량으로 내림한다 (KRX 1주 단위 체결)."""
    if budget <= 0 or price <= 0:
        return Decimal("0")
    return (budget / price).to_integral_value(rounding=ROUND_FLOOR)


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

        # Stage 6: Daily Loss Limit (§15) & Drawdown Halt — 신규 매수만 차단, 매도는 허용
        dd_scale = Decimal("1")
        if request.order.side == Side.BUY:
            if not self._check_daily_loss(request, reasons):
                return self._reject(request, reasons)
            dd_scale = resolve_drawdown_scale(
                request.portfolio.drawdown,
                dd_throttle_pct=self._config.dd_throttle_pct,
                dd_throttle_scale=self._config.dd_throttle_scale,
                dd_halt_pct=self._config.dd_halt_pct,
            )
            if dd_scale <= Decimal("0"):
                reasons.append(
                    RiskReason(
                        code="DRAWDOWN_HALT",
                        message="포트폴리오 낙폭 한도 도달 — 신규 매수 차단",
                        severity="ERROR",
                        value=request.portfolio.drawdown,
                        limit=self._config.dd_halt_pct,
                    )
                )
                return self._reject(request, reasons)

        # Stage 3~5, 7~8: 한도 계산
        limits = self._calculate_limits(request, reasons, dd_scale=dd_scale)

        # 수량 결정
        approved_qty = min(
            request.order.quantity,
            limits["cash_limit_qty"],
            limits["position_limit_qty"],
            limits["order_limit_qty"],
            limits["total_invest_limit_qty"],
            limits["position_count_ok_qty"],
            limits["participation_limit_qty"],
            limits["sector_limit_qty"],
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
        self,
        request: RiskCheckRequest,
        reasons: list[RiskReason],
        *,
        dd_scale: Money = Decimal("1"),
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
                "participation_limit_qty": order.quantity,
                "sector_limit_qty": order.quantity,
            }

        # 매수 주문: 전체 한도 적용 (낙폭 감속 시 position/order/total/sector 상한 연동 축소)
        cash_available = calculate_cash_limit(portfolio.cash, cfg.min_cash_pct, equity)
        cash_limit_qty = _floor_qty(cash_available, order.estimated_price)

        current_pos_value = (
            order.current_symbol_exposure
            if order.current_symbol_exposure is not None
            else portfolio.total_exposure
        )
        pos_remaining = calculate_position_limit(
            equity, current_pos_value, cfg.max_position_pct * dd_scale
        )
        position_limit_qty = _floor_qty(pos_remaining, order.estimated_price)

        order_cap = calculate_order_limit(equity, cfg.max_order_pct * dd_scale)
        order_limit_qty = _floor_qty(order_cap, order.estimated_price)

        total_remaining = calculate_total_investment_limit(
            equity, portfolio.total_exposure, cfg.max_total_invested_pct * dd_scale
        )
        total_invest_limit_qty = _floor_qty(total_remaining, order.estimated_price)

        if portfolio.position_count >= cfg.max_positions:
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

        participation_limit_qty = self._calc_participation_limit_qty(request, reasons)
        sector_limit_qty = self._calc_sector_limit_qty(request, reasons, dd_scale=dd_scale)

        return {
            "cash_limit_qty": cash_limit_qty,
            "position_limit_qty": position_limit_qty,
            "order_limit_qty": order_limit_qty,
            "total_invest_limit_qty": total_invest_limit_qty,
            "position_count_ok_qty": position_count_ok_qty,
            "participation_limit_qty": participation_limit_qty,
            "sector_limit_qty": sector_limit_qty,
        }

    def _calc_participation_limit_qty(
        self, request: RiskCheckRequest, reasons: list[RiskReason]
    ) -> Money:
        cfg = self._config
        order = request.order
        if cfg.max_participation_pct is None:
            return order.quantity
        adtv = request.market.adtv_20
        if adtv is not None and adtv > Decimal("0"):
            cap_val = calculate_participation_limit(adtv, cfg.max_participation_pct)
            return _floor_qty(cap_val, order.estimated_price)
        if adtv is not None or cfg.fail_closed_on_missing_adtv:
            reasons.append(
                RiskReason(
                    code="MISSING_OR_ZERO_ADTV",
                    message="거래대금(ADTV) 결측/0 이하 — 유동성 안전 차단",
                    severity="WARN",
                    value=adtv,
                    limit=cfg.max_participation_pct,
                )
            )
            return Decimal("0")
        return order.quantity

    def _calc_sector_limit_qty(
        self,
        request: RiskCheckRequest,
        reasons: list[RiskReason],
        *,
        dd_scale: Money,
    ) -> Money:
        cfg = self._config
        order = request.order
        if cfg.max_sector_pct is None and cfg.max_sector_positions is None:
            return order.quantity
        sector_key = order.sector.strip() or "UNKNOWN"
        is_new_symbol = (order.current_symbol_exposure or Decimal("0")) <= Decimal("0")
        if (
            cfg.max_sector_positions is not None
            and is_new_symbol
            and request.portfolio.sector_counts.get(sector_key, 0) >= cfg.max_sector_positions
        ):
            reasons.append(
                RiskReason(
                    code="MAX_SECTOR_POSITIONS",
                    message=f"섹터 최대 종목 수 도달({sector_key}): {cfg.max_sector_positions}",
                    severity="WARN",
                )
            )
            return Decimal("0")
        if cfg.max_sector_pct is not None:
            curr_val = request.portfolio.sector_exposures.get(sector_key, Decimal("0"))
            sec_rem = calculate_sector_limit(
                request.portfolio.equity, curr_val, cfg.max_sector_pct * dd_scale
            )
            return _floor_qty(sec_rem, order.estimated_price)
        return order.quantity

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
