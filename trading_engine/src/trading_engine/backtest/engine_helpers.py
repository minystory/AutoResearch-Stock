"""백테스트 엔진 순수 헬퍼.

주문 수량 계산, 리스크 스냅샷 변환, 유니버스 통계 산출을 담당한다.
"""

from __future__ import annotations

from decimal import Decimal
from statistics import median

from trading_engine.common import Money
from trading_engine.portfolio.portfolio_snapshot import PortfolioSnapshot
from trading_engine.strategy.market_state import RegimeGate

RiskPortfolioSnapshot = PortfolioSnapshot

__all__ = [
    "RiskPortfolioSnapshot",
    "_build_universe_stats",
    "_resolve_buy_qty",
    "_resolve_slot_qty",
    "_to_risk_snapshot",
]


def _resolve_buy_qty(regime: RegimeGate | None) -> Decimal:
    """레짐 게이트의 진입 허용 여부와 최대 총노출 비율을 반영해 기본 주문 수량을 계산한다."""
    if regime is None:
        return Decimal("10")
    if not regime.allow_new_entry or regime.max_gross_exposure <= 0.0:
        return Decimal("0")
    scale = Decimal(str(min(1.0, max(0.0, regime.max_gross_exposure))))
    return (Decimal("10") * scale).to_integral_value()


def _resolve_slot_qty(
    snapshot: PortfolioSnapshot,
    price: Money,
    slot_count: int,
    regime: RegimeGate | None,
) -> Decimal:
    """슬롯 수(1/5/10 등) 기준 예산을 주문 가능 주식 수(정수)로 환산한다."""
    if price <= 0 or slot_count < 1:
        return Decimal("0")
    if regime is not None and (
        not regime.allow_new_entry or regime.max_gross_exposure <= 0.0
    ):
        return Decimal("0")
    scale = (
        Decimal(str(min(1.0, max(0.0, regime.max_gross_exposure))))
        if regime is not None
        else Decimal("1")
    )
    budget = min(snapshot.equity / Decimal(slot_count), snapshot.cash) * scale
    # 체결 슬리피지·수수료 여유(약 0.3%)를 남겨 현금 부족으로 주문이 누락되지 않게 한다.
    qty = int(budget / (price * Decimal("1.003")))
    return Decimal(max(0, qty))


def _to_risk_snapshot(ps: PortfolioSnapshot) -> RiskPortfolioSnapshot:
    return RiskPortfolioSnapshot(
        timestamp=ps.timestamp,
        cash=ps.cash,
        equity=ps.equity,
        realized_pnl=ps.realized_pnl,
        unrealized_pnl=ps.unrealized_pnl,
        total_exposure=ps.total_exposure,
        position_count=ps.position_count,
        peak_equity=ps.peak_equity,
        drawdown=ps.drawdown,
        sector_exposures=dict(ps.sector_exposures),
        sector_counts=dict(ps.sector_counts),
    )


def _build_universe_stats(  # noqa: PLR0913
    daily_universe_counts: list[int],
    daily_buy_signal_counts: list[int],
    *,
    gap_skipped_count: int = 0,
    limit_down_skipped_count: int = 0,
    cash_skipped_count: int = 0,
    delisted_forced_exits: int = 0,
) -> dict[str, float | int]:
    """일별 유니버스 및 매수 신호 발생 기업수 요약 통계를 산출한다."""
    if not daily_universe_counts:
        return {
            "universe_days": 0,
            "avg_daily_universe": 0.0,
            "median_daily_universe": 0.0,
            "min_daily_universe": 0,
            "max_daily_universe": 0,
            "zero_universe_days": 0,
            "avg_daily_buy_signals": 0.0,
            "gap_skipped_count": gap_skipped_count,
            "limit_down_skipped_count": limit_down_skipped_count,
            "cash_skipped_count": cash_skipped_count,
            "delisted_forced_exits": delisted_forced_exits,
        }
    n_days = len(daily_universe_counts)
    avg_buy = (
        round(sum(daily_buy_signal_counts) / len(daily_buy_signal_counts), 2)
        if daily_buy_signal_counts
        else 0.0
    )
    return {
        "universe_days": n_days,
        "avg_daily_universe": round(sum(daily_universe_counts) / n_days, 2),
        "median_daily_universe": round(float(median(daily_universe_counts)), 1),
        "min_daily_universe": min(daily_universe_counts),
        "max_daily_universe": max(daily_universe_counts),
        "zero_universe_days": sum(1 for c in daily_universe_counts if c == 0),
        "avg_daily_buy_signals": avg_buy,
        "gap_skipped_count": gap_skipped_count,
        "limit_down_skipped_count": limit_down_skipped_count,
        "cash_skipped_count": cash_skipped_count,
        "delisted_forced_exits": delisted_forced_exits,
    }
