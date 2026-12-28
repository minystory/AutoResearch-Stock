"""Risk Manager — 도메인 모델.

04_RISK_MANAGER.md §4~§5 근거.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum

from trading_engine.common import Money, Side
from trading_engine.portfolio.portfolio_snapshot import PortfolioSnapshot


class RiskDecisionType(Enum):
    APPROVE = "APPROVE"
    REDUCE = "REDUCE"
    REJECT = "REJECT"


@dataclass
class ProposedOrder:
    """전략이 제안한 주문 (04_RISK_MANAGER §4.1)."""

    symbol: str
    side: Side
    quantity: Money
    estimated_price: Money
    signal_id: str = ""
    strategy_id: str = ""
    timestamp: datetime | None = None
    current_symbol_exposure: Money | None = None
    sector: str = ""


@dataclass
class MarketSnapshot:
    """리스트 검사용 시장 데이터 (04_RISK_MANAGER §4.3)."""

    symbol: str
    last_price: Money
    daily_volume: Money = Decimal("0")
    average_volume: Money = Decimal("0")
    volatility: Money | None = None
    market_status: str = "NORMAL"
    adtv_20: Money | None = None


@dataclass
class RiskConfig:
    """위험 관리 설정 (04_RISK_MANAGER §11).

    모든 금액·비율 값은 Decimal. 확장 방어막 한도는 기본값 None(비활성)으로 0-diff 유지.
    """

    max_position_pct: Money = Decimal("0.20")
    max_total_invested_pct: Money = Decimal("0.95")
    min_cash_pct: Money = Decimal("0.05")
    max_positions: int = 10
    max_daily_loss_pct: Money = Decimal("0.03")
    max_order_pct: Money = Decimal("0.10")
    max_participation_pct: Money | None = None
    fail_closed_on_missing_adtv: bool = True
    dd_throttle_pct: Money | None = None
    dd_throttle_scale: Money = Decimal("0.5")
    dd_halt_pct: Money | None = None
    max_sector_pct: Money | None = None
    max_sector_positions: int | None = None


@dataclass
class RiskReason:
    """위험 결정 사유 (04_RISK_MANAGER §18)."""

    code: str
    message: str
    severity: str = "INFO"
    value: Money | None = None
    limit: Money | None = None


@dataclass
class RiskMetrics:
    """위험 지표."""

    approved_quantity: Money = Decimal("0")
    cash_available: Money = Decimal("0")
    current_exposure_pct: Money = Decimal("0")
    position_count: int = 0


@dataclass
class RiskDecision:
    """위험 검사 최종 결정 (04_RISK_MANAGER §5)."""

    approved: bool
    approved_quantity: Money
    original_quantity: Money
    decision: RiskDecisionType
    reasons: list[RiskReason] = field(default_factory=list)
    metrics: RiskMetrics = field(default_factory=RiskMetrics)
    timestamp: datetime | None = None


@dataclass
class RiskCheckRequest:
    """위험 검사 요청 (04_RISK_MANAGER §4)."""

    order: ProposedOrder
    portfolio: PortfolioSnapshot
    market: MarketSnapshot
    risk_config: RiskConfig
