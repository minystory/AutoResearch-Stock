"""포트폴리오 목표 비중 기반 2-Pass 정기 리밸런싱 플래너."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_FLOOR, Decimal

from trading_engine.common import Side
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.portfolio.portfolio_snapshot import PortfolioSnapshot
from trading_engine.portfolio.position import Position
from trading_engine.risk.risk_manager import RiskManager
from trading_engine.risk.risk_models import (
    MarketSnapshot,
    ProposedOrder,
    RiskCheckRequest,
)
from trading_engine.strategy_def.schemas import RebalanceDefinition

_MAX_COST_BUFFER = Decimal("0.2")
_WEIGHT_QUANT = Decimal("0.000001")


@dataclass(frozen=True)
class RebalanceConfig:
    """정기 리밸런싱 주기, 밴드 및 수익 추세주 보호 설정."""

    cadence_bars: int | None = 20
    no_trade_band: Decimal = Decimal("0.05")
    cost_buffer_pct: Decimal = Decimal("0.003")
    min_trade_value: Decimal = Decimal("0")
    allow_non_rebalance_exits: bool = True
    protect_profitable_uptrend: bool = False
    trim_protected_above_max_pct: bool = True
    max_position_pct: Decimal | None = None

    def __post_init__(self) -> None:
        if self.cadence_bars is not None and self.cadence_bars < 1:
            raise ValueError(f"cadence_bars는 1 이상이어야 합니다: {self.cadence_bars}")
        if not (Decimal("0") <= self.no_trade_band < Decimal("1")):
            raise ValueError(f"no_trade_band는 [0, 1) 범위여야 합니다: {self.no_trade_band}")
        if not (Decimal("0") <= self.cost_buffer_pct < _MAX_COST_BUFFER):
            raise ValueError(
                f"cost_buffer_pct는 [0, 0.2) 범위여야 합니다: {self.cost_buffer_pct}"
            )
        if self.min_trade_value < Decimal("0"):
            raise ValueError(f"min_trade_value는 0 이상이어야 합니다: {self.min_trade_value}")
        if self.max_position_pct is not None and not (
            Decimal("0") < self.max_position_pct <= Decimal("1")
        ):
            raise ValueError(
                f"max_position_pct는 (0, 1] 범위여야 합니다: {self.max_position_pct}"
            )


@dataclass(frozen=True)
class RebalanceRequest:
    """리밸런싱 주문 산출 입력 컨텍스트."""

    ts: datetime
    snapshot: PortfolioSnapshot
    positions: Sequence[Position]
    target_weights: Mapping[str, Decimal]
    get_bar: Callable[[str, datetime], ExecutionBar]
    risk_manager: RiskManager
    config: RebalanceConfig = RebalanceConfig()
    uptrend_symbols: AbstractSet[str] | None = None
    sector_map: Mapping[str, str] | None = None
    get_sector: Callable[[str], str] | None = None
    get_adtv_20: Callable[[str, datetime], Decimal | None] | None = None


@dataclass(frozen=True)
class RebalancePlan:
    """리밸런싱 차분 주문 계획 (SELL 먼저, BUY 나중)."""

    sell_orders: list[tuple[OrderIntent, str]]
    buy_orders: list[OrderIntent]
    protected_symbols: list[str]
    locked_value: Decimal


@dataclass
class _ProjectedState:
    cash: Decimal
    exposure: Decimal
    position_count: int
    qty_by_symbol: dict[str, Decimal]
    sector_exposures: dict[str, Decimal]
    sector_counts: dict[str, int]


@dataclass(frozen=True)
class _PlannerContext:
    ts: datetime
    snapshot: PortfolioSnapshot
    prices: Mapping[str, Decimal]
    tradable_symbols: AbstractSet[str]
    positions_by_sym: Mapping[str, Position]
    protected: AbstractSet[str]
    final_weights: Mapping[str, Decimal]
    max_pos_pct: Decimal
    config: RebalanceConfig
    risk_manager: RiskManager
    sector_raw_by_sym: Mapping[str, str]
    adtv_by_sym: Mapping[str, Decimal | None]


def _floor_shares(value: Decimal, unit_price: Decimal) -> Decimal:
    if value <= Decimal("0") or unit_price <= Decimal("0"):
        return Decimal("0")
    return (value / unit_price).to_integral_value(rounding=ROUND_FLOOR)


def _validate_target_weights(weights: Mapping[str, Decimal]) -> None:
    total = Decimal("0")
    for sym, w in weights.items():
        if w < Decimal("0"):
            raise ValueError(f"목표 비중은 0 이상이어야 합니다: {sym}={w}")
        total += w
    if total > Decimal("1") + Decimal("1e-9"):
        raise ValueError(f"목표 비중 합계는 1.0을 초과할 수 없습니다: {total}")


def _resolve_market_state(
    symbols: AbstractSet[str],
    ts: datetime,
    get_bar: Callable[[str, datetime], ExecutionBar],
    positions_by_sym: Mapping[str, Position],
) -> tuple[dict[str, Decimal], set[str]]:
    prices: dict[str, Decimal] = {}
    tradable: set[str] = set()
    for sym in symbols:
        bar = get_bar(sym, ts)
        pos = positions_by_sym.get(sym)
        if bar.close > Decimal("0"):
            prices[sym] = bar.close
            if bar.volume > Decimal("0"):
                tradable.add(sym)
        elif pos is not None and pos.current_price > Decimal("0"):
            prices[sym] = pos.current_price
        else:
            prices[sym] = Decimal("0")
    return prices, tradable


def _identify_protected(
    positions: Sequence[Position],
    prices: Mapping[str, Decimal],
    uptrend_symbols: AbstractSet[str] | None,
    config: RebalanceConfig,
) -> set[str]:
    if not config.protect_profitable_uptrend:
        return set()
    if uptrend_symbols is None:
        raise ValueError("protect_profitable_uptrend=True 시 uptrend_symbols가 필요합니다.")
    protected: set[str] = set()
    for pos in positions:
        if pos.quantity <= Decimal("0") or pos.symbol not in uptrend_symbols:
            continue
        px = prices.get(pos.symbol, Decimal("0"))
        if px > Decimal("0") and px > pos.average_entry_price:
            protected.add(pos.symbol)
    return protected


def _compute_effective_weights(
    request: RebalanceRequest,
    positions_by_sym: Mapping[str, Position],
    prices: Mapping[str, Decimal],
    protected: AbstractSet[str],
    max_pos_pct: Decimal,
) -> tuple[dict[str, Decimal], Decimal]:
    raw_weights = request.target_weights
    equity = request.snapshot.equity
    if not protected or equity <= Decimal("0"):
        return {s: w for s, w in raw_weights.items() if w > Decimal("0")}, Decimal("0")

    locked_weight = Decimal("0")
    locked_value = Decimal("0")
    cap = max_pos_pct if request.config.trim_protected_above_max_pct else Decimal("1")
    for sym in sorted(protected):
        pos = positions_by_sym[sym]
        val = pos.quantity * prices[sym]
        locked_weight += min(val / equity, cap)
        locked_value += min(val, equity * cap)

    total_gross_raw = sum(raw_weights.values(), Decimal("0"))
    non_protected = {
        s: w for s, w in raw_weights.items() if s not in protected and w > Decimal("0")
    }
    non_prot_sum = sum(non_protected.values(), Decimal("0"))
    remaining_budget = max(Decimal("0"), total_gross_raw - locked_weight)

    final_weights: dict[str, Decimal] = {}
    if non_prot_sum > Decimal("0") and remaining_budget > Decimal("0"):
        scale = remaining_budget / non_prot_sum
        for sym, w in non_protected.items():
            final_weights[sym] = w * scale
    return final_weights, locked_value


def _plan_sell_pass(ctx: _PlannerContext, proj: _ProjectedState) -> list[tuple[OrderIntent, str]]:
    sell_orders: list[tuple[OrderIntent, str]] = []
    equity = ctx.snapshot.equity
    for sym in sorted(ctx.positions_by_sym):
        pos = ctx.positions_by_sym[sym]
        px = ctx.prices.get(sym, Decimal("0"))
        if sym not in ctx.tradable_symbols or px <= Decimal("0") or equity <= Decimal("0"):
            continue

        w_curr = (pos.quantity * px) / equity
        sell_qty = Decimal("0")
        reason = "rebalance_trim"

        if sym in ctx.protected:
            if ctx.config.trim_protected_above_max_pct and w_curr > ctx.max_pos_pct:
                cap_qty = _floor_shares(equity * ctx.max_pos_pct, px)
                sell_qty = max(Decimal("0"), pos.quantity - cap_qty)
                reason = "rebalance_cap_trim"
        else:
            w_target = ctx.final_weights.get(sym, Decimal("0"))
            if w_target == Decimal("0"):
                sell_qty = pos.quantity
                reason = "rebalance_exit"
            elif w_curr - w_target > ctx.config.no_trade_band:
                target_qty = _floor_shares(equity * w_target, px)
                candidate = max(Decimal("0"), pos.quantity - target_qty)
                if candidate >= Decimal("1") and candidate * px >= ctx.config.min_trade_value:
                    sell_qty = candidate

        if sell_qty < Decimal("1"):
            continue
        sell_qty = min(sell_qty, pos.quantity)
        order = OrderIntent(
            order_id=f"{sym}-RS-{ctx.ts.isoformat()}",
            symbol=sym,
            side=Side.SELL,
            quantity=sell_qty,
        )
        sell_orders.append((order, reason))
        gross = sell_qty * px
        proj.cash += gross * (Decimal("1") - ctx.config.cost_buffer_pct)
        proj.exposure = max(Decimal("0"), proj.exposure - gross)
        proj.qty_by_symbol[sym] = pos.quantity - sell_qty
        sec_key = ctx.sector_raw_by_sym.get(sym, "").strip() or "UNKNOWN"
        proj.sector_exposures[sec_key] = max(
            Decimal("0"), proj.sector_exposures.get(sec_key, Decimal("0")) - gross
        )
        if proj.qty_by_symbol[sym] <= Decimal("0"):
            proj.position_count = max(0, proj.position_count - 1)
            proj.sector_counts[sec_key] = max(0, proj.sector_counts.get(sec_key, 0) - 1)
    return sell_orders


def _plan_buy_pass(ctx: _PlannerContext, proj: _ProjectedState) -> list[OrderIntent]:
    buy_orders: list[OrderIntent] = []
    equity = ctx.snapshot.equity
    ordered_targets = sorted(
        (
            (s, w)
            for s, w in ctx.final_weights.items()
            if s not in ctx.protected and w > Decimal("0")
        ),
        key=lambda item: (-item[1], item[0]),
    )
    buy_unit_factor = Decimal("1") + ctx.config.cost_buffer_pct

    for sym, w_target in ordered_targets:
        px = ctx.prices.get(sym, Decimal("0"))
        if sym not in ctx.tradable_symbols or px <= Decimal("0") or equity <= Decimal("0"):
            continue
        curr_qty = proj.qty_by_symbol.get(sym, Decimal("0"))
        curr_val = curr_qty * px
        if w_target - (curr_val / equity) <= ctx.config.no_trade_band:
            continue

        target_qty = _floor_shares(equity * w_target, px * buy_unit_factor)
        delta_qty = target_qty - curr_qty
        if delta_qty < Decimal("1") or delta_qty * px < ctx.config.min_trade_value:
            continue

        proj_snap = PortfolioSnapshot(
            timestamp=ctx.snapshot.timestamp,
            cash=max(Decimal("0"), proj.cash),
            equity=equity,
            realized_pnl=ctx.snapshot.realized_pnl,
            unrealized_pnl=ctx.snapshot.unrealized_pnl,
            total_exposure=proj.exposure,
            position_count=proj.position_count,
            peak_equity=ctx.snapshot.peak_equity,
            drawdown=ctx.snapshot.drawdown,
            sector_exposures=dict(proj.sector_exposures),
            sector_counts=dict(proj.sector_counts),
        )
        raw_sec = ctx.sector_raw_by_sym.get(sym, "")
        decision = ctx.risk_manager.evaluate(
            RiskCheckRequest(
                order=ProposedOrder(
                    symbol=sym,
                    side=Side.BUY,
                    quantity=delta_qty,
                    estimated_price=px,
                    current_symbol_exposure=curr_val,
                    sector=raw_sec,
                ),
                portfolio=proj_snap,
                market=MarketSnapshot(
                    symbol=sym,
                    last_price=px,
                    adtv_20=ctx.adtv_by_sym.get(sym),
                ),
                risk_config=ctx.risk_manager.config,
            )
        )
        if not decision.approved or decision.approved_quantity < Decimal("1"):
            continue

        approved_qty = decision.approved_quantity
        buy_orders.append(
            OrderIntent(
                order_id=f"{sym}-RB-{ctx.ts.isoformat()}",
                symbol=sym,
                side=Side.BUY,
                quantity=approved_qty,
            )
        )
        is_new = curr_qty <= Decimal("0")
        added_val = approved_qty * px
        proj.cash = max(Decimal("0"), proj.cash - added_val * buy_unit_factor)
        proj.exposure += added_val
        proj.qty_by_symbol[sym] = curr_qty + approved_qty
        sec_key = raw_sec.strip() or "UNKNOWN"
        proj.sector_exposures[sec_key] = (
            proj.sector_exposures.get(sec_key, Decimal("0")) + added_val
        )
        if is_new:
            proj.position_count += 1
            proj.sector_counts[sec_key] = proj.sector_counts.get(sec_key, 0) + 1
    return buy_orders


def _resolve_sector_raw(sym: str, request: RebalanceRequest) -> str:
    if request.get_sector is not None:
        return request.get_sector(sym)
    if request.sector_map is not None:
        return request.sector_map.get(sym, "")
    return ""


def plan_rebalance_orders(request: RebalanceRequest) -> RebalancePlan:
    """목표 비중 대비 2-Pass 차분 주문(SELL 우선 -> BUY 나중)을 생성한다."""
    _validate_target_weights(request.target_weights)
    positions_by_sym = {p.symbol: p for p in request.positions if p.quantity > Decimal("0")}
    all_symbols = set(positions_by_sym) | set(request.target_weights)
    prices, tradable_symbols = _resolve_market_state(
        all_symbols, request.ts, request.get_bar, positions_by_sym
    )
    max_pos_pct = (
        request.config.max_position_pct
        if request.config.max_position_pct is not None
        else request.risk_manager.config.max_position_pct
    )

    protected = _identify_protected(
        positions=request.positions,
        prices=prices,
        uptrend_symbols=request.uptrend_symbols,
        config=request.config,
    )
    final_weights, locked_value = _compute_effective_weights(
        request, positions_by_sym, prices, protected, max_pos_pct
    )
    sector_raw_by_sym = {sym: _resolve_sector_raw(sym, request) for sym in all_symbols}
    adtv_by_sym: dict[str, Decimal | None] = (
        {sym: request.get_adtv_20(sym, request.ts) for sym in request.target_weights}
        if request.get_adtv_20 is not None
        else {}
    )
    init_sec_exp: dict[str, Decimal] = {}
    init_sec_cnt: dict[str, int] = {}
    for sym, pos in positions_by_sym.items():
        sec_key = sector_raw_by_sym[sym].strip() or "UNKNOWN"
        px = prices.get(sym, pos.current_price)
        init_sec_exp[sec_key] = init_sec_exp.get(sec_key, Decimal("0")) + pos.quantity * px
        init_sec_cnt[sec_key] = init_sec_cnt.get(sec_key, 0) + 1

    proj = _ProjectedState(
        cash=request.snapshot.cash,
        exposure=request.snapshot.total_exposure,
        position_count=request.snapshot.position_count,
        qty_by_symbol={s: p.quantity for s, p in positions_by_sym.items()},
        sector_exposures=init_sec_exp,
        sector_counts=init_sec_cnt,
    )
    ctx = _PlannerContext(
        ts=request.ts,
        snapshot=request.snapshot,
        prices=prices,
        tradable_symbols=tradable_symbols,
        positions_by_sym=positions_by_sym,
        protected=protected,
        final_weights=final_weights,
        max_pos_pct=max_pos_pct,
        config=request.config,
        risk_manager=request.risk_manager,
        sector_raw_by_sym=sector_raw_by_sym,
        adtv_by_sym=adtv_by_sym,
    )
    sell_orders = _plan_sell_pass(ctx, proj)
    buy_orders = _plan_buy_pass(ctx, proj)
    return RebalancePlan(
        sell_orders=sell_orders,
        buy_orders=buy_orders,
        protected_symbols=sorted(protected),
        locked_value=locked_value,
    )


def rebalance_config_from_definition(defn: RebalanceDefinition) -> RebalanceConfig:
    """선언형 RebalanceDefinition을 엔진 RebalanceConfig로 변환한다."""
    return RebalanceConfig(
        cadence_bars=defn.cadence_bars,
        no_trade_band=Decimal(str(defn.no_trade_band)),
        cost_buffer_pct=Decimal(str(defn.cost_buffer_pct)),
        min_trade_value=Decimal(str(defn.min_trade_value)),
        allow_non_rebalance_exits=defn.allow_non_rebalance_exits,
        protect_profitable_uptrend=defn.protect_profitable_uptrend,
        trim_protected_above_max_pct=defn.trim_protected_above_max_pct,
        max_position_pct=(
            Decimal(str(defn.max_position_pct)) if defn.max_position_pct is not None else None
        ),
    )


def build_equal_target_weights(
    ranked_symbols: Sequence[str],
    *,
    max_gross_exposure: float = 1.0,
    allow_new_entry: bool = True,
    max_position_pct: float | None = None,
    min_cash_pct: float = 0.0,
) -> dict[str, Decimal]:
    """선별된 랭킹 후보에 대해 레짐·현금·종목 상한을 반영한 균등 목표 비중을 산출한다."""
    if not allow_new_entry or not ranked_symbols:
        return {}
    exp = Decimal(str(min(1.0, max(0.0, max_gross_exposure))))
    cash_floor = Decimal(str(min(1.0, max(0.0, min_cash_pct))))
    gross_cap = max(Decimal("0"), min(exp, Decimal("1") - cash_floor))
    if gross_cap <= Decimal("0"):
        return {}

    per_slot = gross_cap / Decimal(len(ranked_symbols))
    if max_position_pct is not None:
        per_slot = min(per_slot, Decimal(str(max(0.0, max_position_pct))))
    per_slot = per_slot.quantize(_WEIGHT_QUANT, rounding=ROUND_FLOOR)
    if per_slot <= Decimal("0"):
        return {}
    return dict.fromkeys(ranked_symbols, per_slot)
