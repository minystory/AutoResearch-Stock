"""통합 자본 풀(Unified Capital Pool) 하이브리드 포트폴리오 백테스트 엔진.

코어 ETF(역변동성·추세 방어·미사용 위성 예산 스윕)와 위성 단면 모멘텀 주식을
단일 KRW 현금 풀에서 통합 집행한다. 리밸런싱 신호는 ``D``일 종가로 산출하고
체결은 ``D+1``일 시가로 수행하며, 거래정지·상한가·국내 연도별 매도세(ETF 면세)와
``±5%p`` 무매매 밴드 및 안전자산 비례 매도 스윕을 반영한다.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Literal

import pandas as pd

from src.backtest.engine import CostModel
from src.backtest.kr_guard import get_sell_tax_rate, is_open_limit_up
from src.backtest.summary import (
    BacktestOutput,
    TradeRecord,
    build_equity_curve,
    compute_summary,
    empty_output,
)
from src.portfolio.hybrid_core import HybridCoreConfig, compute_core_target_weights
from src.rule_engine.exit import ExitReason

_VALID_MODES: tuple[str, ...] = ("static", "defended", "hybrid")
_VALID_WEIGHT_SCHEMES: tuple[str, ...] = ("inv_vol", "equal")
_MIN_VOL_OBSERVATIONS = 2


@dataclass(frozen=True, slots=True)
class HybridBacktestConfig:
    """통합 자본 풀 하이브리드 백테스트 설정."""

    capital: int = 50_000_000
    rebalance_days: int = 20
    rebalance_dates: frozenset[date] | None = None
    no_trade_band: float = 0.05
    satellite_max_weight: float = 0.30
    satellite_top_k: int = 10
    satellite_buffer_rank: int = 25
    satellite_weight_scheme: Literal["inv_vol", "equal"] = "inv_vol"
    vol_lookback: int = 20
    cost: CostModel = field(default_factory=CostModel)
    sell_tax_multiplier: float = 1.0
    core_config: HybridCoreConfig = field(default_factory=HybridCoreConfig)

    def __post_init__(self) -> None:
        if self.capital <= 0:
            raise ValueError("capital must be > 0")
        if self.rebalance_days < 1:
            raise ValueError("rebalance_days must be >= 1")
        if not 0.0 <= self.no_trade_band <= 1.0:
            raise ValueError("no_trade_band must be between 0.0 and 1.0")
        if not 0.0 <= self.satellite_max_weight <= 1.0:
            raise ValueError("satellite_max_weight must be between 0.0 and 1.0")
        if self.satellite_top_k < 1:
            raise ValueError("satellite_top_k must be >= 1")
        if self.satellite_buffer_rank < 1:
            raise ValueError("satellite_buffer_rank must be >= 1")
        if self.satellite_weight_scheme not in _VALID_WEIGHT_SCHEMES:
            raise ValueError(
                f"Unsupported satellite_weight_scheme: {self.satellite_weight_scheme!r}"
            )
        if self.vol_lookback < _MIN_VOL_OBSERVATIONS:
            raise ValueError("vol_lookback must be >= 2")
        if not math.isfinite(self.sell_tax_multiplier) or self.sell_tax_multiplier < 0.0:
            raise ValueError("sell_tax_multiplier must be finite and >= 0.0")


@dataclass(frozen=True, slots=True)
class _MarketContext:
    """백테스트 실행 중 불변으로 공유되는 시장 데이터·설정 컨텍스트."""

    etf_prices: Mapping[str, pd.DataFrame]
    stock_prices: Mapping[str, pd.DataFrame]
    stock_universe: Mapping[date, list[str]]
    satellite_panel: pd.DataFrame | None
    regime_exposure: Mapping[date, float] | None
    cfg: HybridBacktestConfig
    core_cfg: HybridCoreConfig
    mode: Literal["static", "defended", "hybrid"]


@dataclass(slots=True)
class _Holding:
    """보유 포지션 상태(수량·평단·진입일·직전 유효 종가·ETF 여부)."""

    code: str
    quantity: int
    entry_price: int
    entry_date: date
    last_valid_close: int
    is_etf: bool


@dataclass(slots=True)
class _PendingRebalance:
    """``D``일 종가 신호에서 산출되어 ``D+1``일 시가에 집행할 주문 묶음."""

    sat_target_sum: float
    sat_buys: list[str]
    sat_weights: dict[str, float]
    core_buys: dict[str, float]


@dataclass(frozen=True, slots=True)
class _PlannedBuy:
    """사전 검증을 통과해 ``D+1`` 시가에 체결 예정인 위성 매수 주문."""

    code: str
    quantity: int
    raw_open: int
    buy_price: int


@dataclass(frozen=True, slots=True)
class _SellOrder:
    """매도 체결 요청 정보."""

    code: str
    quantity: int
    raw_price: int
    sell_day: date


@dataclass(slots=True)
class _PortfolioState:
    """시뮬레이션 진행 중 변경되는 포트폴리오·체결·진단 상태."""

    cash: int
    fees: int = 0
    holdings: dict[str, _Holding] = field(default_factory=dict)
    pending_stock_sells: list[str] = field(default_factory=list)
    pending_core_sells: dict[str, float] = field(default_factory=dict)
    pending_rebalance: _PendingRebalance | None = None
    trades: list[TradeRecord] = field(default_factory=list)
    diagnostics: dict[str, int] = field(
        default_factory=lambda: {
            "price_exceeds_slot_skips": 0,
            "cash_shortfall_skips": 0,
            "skipped_limit_up": 0,
            "skipped_halted": 0,
            "rebalance_count": 0,
        }
    )


def _resolve_col(df: pd.DataFrame, col: str) -> str | None:
    """대소문자를 구분하지 않고 가격 컬럼명을 조회한다."""
    if col in df.columns:
        return col
    cap = col.capitalize()
    return cap if cap in df.columns else None


def _extract_price(df: pd.DataFrame | None, day: date, col: str) -> int | None:
    """특정 거래일의 양수 시가/종가를 정수로 반환하며 결측·0원봉이면 ``None``을 반환한다."""
    if df is None or df.empty:
        return None
    col_name = _resolve_col(df, col)
    if col_name is None:
        return None
    ts = pd.Timestamp(day)
    if ts not in df.index:
        return None
    raw_val = df.at[ts, col_name] if df.index.is_unique else df.loc[[ts], col_name].iloc[0]
    if pd.isna(raw_val):
        return None
    fval = float(raw_val)
    if not math.isfinite(fval) or fval <= 0.0:
        return None
    px = round(fval)
    return px if px > 0 else None


def _latest_valid_close(df: pd.DataFrame | None, day: date) -> int | None:
    """기준일 이하의 가장 최근 양수 종가를 반환한다."""
    if df is None or df.empty:
        return None
    col_name = _resolve_col(df, "close")
    if col_name is None:
        return None
    window = df.loc[: pd.Timestamp(day), col_name]
    numeric = pd.to_numeric(window, errors="coerce").dropna()
    positive = numeric[numeric > 0.0]
    if positive.empty:
        return None
    px = round(float(positive.iloc[-1]))
    return px if px > 0 else None


def _extract_row_and_prev_close(
    df: pd.DataFrame | None,
    day: date,
) -> tuple[pd.Series, float] | None:
    """``D+1`` 일봉과 직전 유효 종가를 함께 조회해 시가 상한가 판정에 전달한다."""
    if df is None or df.empty:
        return None
    open_col = _resolve_col(df, "open")
    close_col = _resolve_col(df, "close")
    if open_col is None or close_col is None:
        return None
    ts = pd.Timestamp(day)
    if ts not in df.index:
        return None
    prev = df.loc[df.index < ts, close_col]
    prev_num = pd.to_numeric(prev, errors="coerce").dropna()
    prev_pos = prev_num[prev_num > 0.0]
    if prev_pos.empty:
        return None
    row = df.loc[[ts]].iloc[0]
    if open_col != "open":
        row = row.rename({open_col: "open"})
    return row, float(prev_pos.iloc[-1])


def _sell_cost_model(
    base: CostModel,
    sell_day: date,
    *,
    is_etf: bool,
    sell_tax_multiplier: float = 1.0,
) -> CostModel:
    """매도 연도와 ETF 여부에 따라 거래세(스트레스 배수 포함)를 반영한 원가 모형을 생성한다."""
    tax_rate = get_sell_tax_rate(sell_day.year, is_etf=is_etf) * sell_tax_multiplier
    if tax_rate == base.tax_rate_sell:
        return base
    return CostModel(
        commission_rate=base.commission_rate,
        tax_rate_sell=tax_rate,
        slippage_rate=base.slippage_rate,
    )


def _execute_sell(
    state: _PortfolioState,
    order: _SellOrder,
    base_cost: CostModel,
    *,
    sell_tax_multiplier: float = 1.0,
) -> None:
    """지정 수량을 매도 체결하고 거래 비용·현금·실현 거래 기록을 갱신한다."""
    held = state.holdings.get(order.code)
    if held is None or order.quantity <= 0:
        return
    actual_qty = min(order.quantity, held.quantity)
    if actual_qty <= 0:
        return

    sell_model = _sell_cost_model(
        base_cost,
        order.sell_day,
        is_etf=held.is_etf,
        sell_tax_multiplier=sell_tax_multiplier,
    )
    sell_price = sell_model.sell_cost(order.raw_price)
    state.fees += (order.raw_price - sell_price) * actual_qty
    state.cash += sell_price * actual_qty
    state.trades.append(
        TradeRecord(
            code=order.code,
            entry_date=held.entry_date,
            exit_date=order.sell_day,
            entry_price=held.entry_price,
            exit_price=sell_price,
            exit_reason=ExitReason.TIME_STOP,
            return_pct=round((sell_price / held.entry_price - 1.0) * 100.0, 2),
            profit_krw=(sell_price - held.entry_price) * actual_qty,
        )
    )
    held.quantity -= actual_qty
    if held.quantity <= 0:
        del state.holdings[order.code]


def _execute_buy(
    state: _PortfolioState,
    buy: _PlannedBuy,
    buy_day: date,
    *,
    is_etf: bool,
) -> None:
    """지정 수량을 매수 체결하고 기존 포지션이 있으면 가중평균 평단으로 병합한다."""
    if buy.quantity <= 0:
        return
    state.fees += (buy.buy_price - buy.raw_open) * buy.quantity
    state.cash -= buy.buy_price * buy.quantity

    held = state.holdings.get(buy.code)
    if held is not None:
        new_qty = held.quantity + buy.quantity
        weighted_entry = round(
            (held.entry_price * held.quantity + buy.buy_price * buy.quantity) / new_qty
        )
        held.quantity = new_qty
        held.entry_price = weighted_entry
        held.last_valid_close = buy.raw_open
        return

    state.holdings[buy.code] = _Holding(
        code=buy.code,
        quantity=buy.quantity,
        entry_price=buy.buy_price,
        entry_date=buy_day,
        last_valid_close=buy.raw_open,
        is_etf=is_etf,
    )


def _position_open_value(state: _PortfolioState, ctx: _MarketContext, day: date) -> int:
    """당일 시가 기준 보유 자산 평가액을 계산한다(거래정지 시 직전 유효 종가 유지)."""
    total = 0
    for code, held in state.holdings.items():
        prices = ctx.etf_prices if held.is_etf else ctx.stock_prices
        open_px = _extract_price(prices.get(code), day, "open")
        px = open_px if open_px is not None else held.last_valid_close
        total += px * held.quantity
    return total


def _mark_to_market_close(state: _PortfolioState, ctx: _MarketContext, day: date) -> int:
    """당일 종가 기준 일일 MTM을 수행하며 유효 종가가 없으면 직전 유효 종가를 유지한다."""
    total = 0
    for code, held in state.holdings.items():
        prices = ctx.etf_prices if held.is_etf else ctx.stock_prices
        close_px = _extract_price(prices.get(code), day, "close")
        if close_px is not None:
            held.last_valid_close = close_px
            total += close_px * held.quantity
        else:
            total += held.last_valid_close * held.quantity
    return total


def _single_asset_inv_vol(
    df: pd.DataFrame | None,
    ts: pd.Timestamp,
    vol_lookback: int,
) -> float | None:
    """단일 종목의 기준일 이하 역변동성(``1 / std``)을 계산하며 부족 시 ``None``을 반환한다."""
    if df is None or df.empty:
        return None
    close_col = _resolve_col(df, "close")
    if close_col is None:
        return None
    window = pd.to_numeric(df.loc[:ts, close_col], errors="coerce").dropna()
    window = window[window > 0.0]
    if len(window) <= vol_lookback:
        return None
    returns = window.pct_change().tail(vol_lookback).dropna()
    if len(returns) < _MIN_VOL_OBSERVATIONS:
        return None
    vol = float(returns.std())
    if not math.isfinite(vol) or vol <= 0.0:
        return None
    return 1.0 / vol


def _compute_inv_vol_shares(
    prices: Mapping[str, pd.DataFrame],
    codes: list[str],
    signal_day: date,
    vol_lookback: int,
) -> dict[str, float]:
    """신호일 이하 종가 기준 역변동성 정규화 비중(합계 1.0)을 산출한다."""
    if not codes:
        return {}
    equal_shares = dict.fromkeys(codes, 1.0 / len(codes))
    ts = pd.Timestamp(signal_day)
    inv_vols: dict[str, float] = {}

    for code in codes:
        inv_vol = _single_asset_inv_vol(prices.get(code), ts, vol_lookback)
        if inv_vol is None:
            return equal_shares
        inv_vols[code] = inv_vol

    total_inv_vol = sum(inv_vols.values())
    if not math.isfinite(total_inv_vol) or total_inv_vol <= 0.0:
        return equal_shares
    return {code: val / total_inv_vol for code, val in inv_vols.items()}


def _resolve_regime_scale(
    regime_exposure: Mapping[date, float] | None,
    signal_day: date,
) -> float:
    """레짐 노출 계수를 조회하고 ``[0.0, 1.0]`` 유한값인지 검증한다."""
    if regime_exposure is None:
        return 1.0
    scale = float(regime_exposure.get(signal_day, 1.0))
    if not math.isfinite(scale) or not 0.0 <= scale <= 1.0:
        raise ValueError("regime_exposure values must be finite in [0.0, 1.0]")
    return scale


def _queue_all_stocks_for_exit(state: _PortfolioState) -> None:
    """현재 보유 중인 모든 위성 주식을 대기 매도 큐에 추가한다."""
    for code, held in state.holdings.items():
        if not held.is_etf and code not in state.pending_stock_sells:
            state.pending_stock_sells.append(code)


def _plan_satellite_rebalance(
    state: _PortfolioState,
    ctx: _MarketContext,
    signal_day: date,
) -> tuple[float, list[str], dict[str, float]]:
    """리밸런싱 기준일 ``D``의 위성 목표 비중과 매수·매도 대기열을 산출한다."""
    if ctx.mode != "hybrid" or ctx.satellite_panel is None:
        _queue_all_stocks_for_exit(state)
        return 0.0, [], {}

    regime_scale = _resolve_regime_scale(ctx.regime_exposure, signal_day)
    if regime_scale <= 0.0:
        _queue_all_stocks_for_exit(state)
        return 0.0, [], {}

    ts = pd.Timestamp(signal_day)
    if ts not in ctx.satellite_panel.index:
        _queue_all_stocks_for_exit(state)
        return 0.0, [], {}

    scores = ctx.satellite_panel.loc[ts].dropna()
    members = list(
        dict.fromkeys(c for c in ctx.stock_universe.get(signal_day, []) if c in scores.index)
    )
    ranked = sorted(members, key=lambda c: float(scores.loc[c]), reverse=True)
    if not ranked:
        _queue_all_stocks_for_exit(state)
        return 0.0, [], {}

    rank_of = {code: idx + 1 for idx, code in enumerate(ranked)}
    held_stocks = [
        code
        for code, held in state.holdings.items()
        if not held.is_etf and code not in state.pending_stock_sells
    ]
    kept = [
        code
        for code in held_stocks
        if code in rank_of and rank_of[code] <= ctx.cfg.satellite_buffer_rank
    ]
    newcomers = [code for code in ranked if code not in state.holdings]
    slots_left = max(0, ctx.cfg.satellite_top_k - len(kept))
    selected = kept + newcomers[:slots_left]

    for code in held_stocks:
        if code not in selected and code not in state.pending_stock_sells:
            state.pending_stock_sells.append(code)

    if not selected:
        return 0.0, [], {}

    fill_ratio = min(1.0, len(selected) / ctx.cfg.satellite_top_k)
    sat_target_sum = ctx.cfg.satellite_max_weight * regime_scale * fill_ratio
    if ctx.cfg.satellite_weight_scheme == "inv_vol":
        rel_weights = _compute_inv_vol_shares(
            ctx.stock_prices, selected, signal_day, ctx.cfg.vol_lookback
        )
    else:
        rel_weights = dict.fromkeys(selected, 1.0 / len(selected))

    sat_weights = {code: sat_target_sum * rel_weights[code] for code in selected}
    avg_slot_weight = sat_target_sum / len(selected)
    for code in newcomers:
        sat_weights.setdefault(code, avg_slot_weight)

    return sat_target_sum, newcomers, sat_weights


def _plan_core_rebalance(
    state: _PortfolioState,
    ctx: _MarketContext,
    signal_day: date,
    nav_d: float,
    sat_target_sum: float,
) -> dict[str, float]:
    """코어 ETF 목표 비중과 무매매 밴드(``±5%p``)를 비교해 매도·매수 주문을 큐잉한다."""
    core_targets = compute_core_target_weights(
        ctx.etf_prices,
        signal_day,
        config=ctx.core_cfg,
        satellite_target_weight=sat_target_sum,
        mode=ctx.mode,
    )
    core_buys: dict[str, float] = {}

    for code, target in core_targets.items():
        held = state.holdings.get(code)
        cur_qty = held.quantity if held is not None else 0
        if held is not None:
            close_px = _extract_price(ctx.etf_prices.get(code), signal_day, "close")
            px = close_px if close_px is not None else held.last_valid_close
            cur_val = cur_qty * px
        else:
            cur_val = 0
        cur_weight = (cur_val / nav_d) if nav_d > 0.0 else 0.0

        if target <= 0.0:
            if cur_qty > 0:
                state.pending_core_sells[code] = 0.0
            continue

        if cur_weight - target >= ctx.cfg.no_trade_band:
            state.pending_core_sells[code] = target
        elif cur_qty == 0 or target - cur_weight >= ctx.cfg.no_trade_band:
            state.pending_core_sells.pop(code, None)
            core_buys[code] = target
        else:
            state.pending_core_sells.pop(code, None)

    for code, held in state.holdings.items():
        if held.is_etf and code not in core_targets:
            state.pending_core_sells[code] = 0.0

    return core_buys


def _execute_pending_sells(
    state: _PortfolioState,
    ctx: _MarketContext,
    exec_day: date,
    open_nav: int,
) -> None:
    """대기 중인 위성·코어 매도 주문을 집행하며 거래정지 종목은 재개 시점까지 유지한다."""
    remaining_stock_sells: list[str] = []
    for code in state.pending_stock_sells:
        held = state.holdings.get(code)
        if held is None:
            continue
        raw_open = _extract_price(ctx.stock_prices.get(code), exec_day, "open")
        if raw_open is None:
            state.diagnostics["skipped_halted"] += 1
            remaining_stock_sells.append(code)
            continue
        _execute_sell(
            state,
            _SellOrder(code, held.quantity, raw_open, exec_day),
            ctx.cfg.cost,
            sell_tax_multiplier=ctx.cfg.sell_tax_multiplier,
        )
    state.pending_stock_sells = remaining_stock_sells

    remaining_core_sells: dict[str, float] = {}
    for code, target_weight in state.pending_core_sells.items():
        held = state.holdings.get(code)
        if held is None:
            continue
        raw_open = _extract_price(ctx.etf_prices.get(code), exec_day, "open")
        if raw_open is None:
            state.diagnostics["skipped_halted"] += 1
            remaining_core_sells[code] = target_weight
            continue
        if target_weight <= 0.0:
            sell_qty = held.quantity
        else:
            excess_krw = held.quantity * raw_open - target_weight * open_nav
            sell_qty = min(held.quantity, int(excess_krw // raw_open)) if excess_krw > 0 else 0
        if sell_qty > 0:
            _execute_sell(
                state,
                _SellOrder(code, sell_qty, raw_open, exec_day),
                ctx.cfg.cost,
                sell_tax_multiplier=ctx.cfg.sell_tax_multiplier,
            )
    state.pending_core_sells = remaining_core_sells


def _plan_executable_satellite_buys(
    state: _PortfolioState,
    ctx: _MarketContext,
    exec_day: date,
    open_nav: int,
    pending: _PendingRebalance,
) -> list[_PlannedBuy]:
    """``D+1`` 시가 기준으로 거래정지·상한가·슬롯초과를 걸러 집행 가능한 위성 매수를 확정한다."""
    held_stocks = [c for c, h in state.holdings.items() if not h.is_etf]
    held_stock_val = sum(
        (
            _extract_price(ctx.stock_prices.get(c), exec_day, "open")
            or state.holdings[c].last_valid_close
        )
        * state.holdings[c].quantity
        for c in held_stocks
    )
    remaining_budget = max(0.0, pending.sat_target_sum * open_nav - held_stock_val)
    planned: list[_PlannedBuy] = []

    for code in pending.sat_buys:
        if code in state.holdings or len(held_stocks) + len(planned) >= ctx.cfg.satellite_top_k:
            continue
        df = ctx.stock_prices.get(code)
        raw_open = _extract_price(df, exec_day, "open")
        if raw_open is None:
            state.diagnostics["skipped_halted"] += 1
            continue
        row_and_prev = _extract_row_and_prev_close(df, exec_day)
        if row_and_prev is not None and is_open_limit_up(row_and_prev[0], row_and_prev[1]):
            state.diagnostics["skipped_limit_up"] += 1
            continue

        buy_price = ctx.cfg.cost.buy_cost(raw_open)
        weight = pending.sat_weights.get(code, 0.0)
        slot_krw = min(weight * open_nav, remaining_budget)
        desired_qty = int(slot_krw // buy_price) if buy_price > 0 else 0
        if desired_qty <= 0 or buy_price > slot_krw:
            state.diagnostics["price_exceeds_slot_skips"] += 1
            continue

        planned.append(_PlannedBuy(code, desired_qty, raw_open, buy_price))
        remaining_budget = max(0.0, remaining_budget - desired_qty * buy_price)

    return planned


def _sweep_safe_havens_for_cash(
    state: _PortfolioState,
    ctx: _MarketContext,
    exec_day: date,
    needed_cash: int,
) -> None:
    """위성 매수 현금이 부족하면 ``±5%p`` 밴드와 무관하게 안전자산 ETF만 비례 매도한다."""
    shortfall = needed_cash - state.cash
    if shortfall <= 0:
        return

    tradable: list[tuple[str, int, int, int]] = []
    for code in ctx.core_cfg.safe_haven_etfs:
        held = state.holdings.get(code)
        raw_open = _extract_price(ctx.etf_prices.get(code), exec_day, "open")
        if held is None or held.quantity <= 0 or raw_open is None:
            continue
        sell_price = _sell_cost_model(
            ctx.cfg.cost,
            exec_day,
            is_etf=True,
            sell_tax_multiplier=ctx.cfg.sell_tax_multiplier,
        ).sell_cost(raw_open)
        if sell_price > 0:
            tradable.append((code, raw_open, sell_price, held.quantity * raw_open))

    total_val = sum(val for _, _, _, val in tradable)
    if total_val <= 0:
        return

    for code, raw_open, sell_price, val in tradable:
        held = state.holdings.get(code)
        if held is None:
            continue
        qty = min(held.quantity, math.ceil((shortfall * (val / total_val)) / sell_price))
        _execute_sell(
            state,
            _SellOrder(code, qty, raw_open, exec_day),
            ctx.cfg.cost,
            sell_tax_multiplier=ctx.cfg.sell_tax_multiplier,
        )

    for code, raw_open, sell_price, _ in tradable:
        if state.cash >= needed_cash:
            break
        held = state.holdings.get(code)
        if held is None:
            continue
        extra_qty = min(held.quantity, math.ceil((needed_cash - state.cash) / sell_price))
        _execute_sell(
            state,
            _SellOrder(code, extra_qty, raw_open, exec_day),
            ctx.cfg.cost,
            sell_tax_multiplier=ctx.cfg.sell_tax_multiplier,
        )


def _execute_satellite_buys(
    state: _PortfolioState,
    planned_buys: list[_PlannedBuy],
    exec_day: date,
) -> None:
    """확정된 위성 매수 주문을 가용 현금 한도 내에서 집행한다."""
    for buy in planned_buys:
        if buy.buy_price <= 0 or buy.quantity <= 0:
            state.diagnostics["price_exceeds_slot_skips"] += 1
            continue
        affordable_qty = state.cash // buy.buy_price
        if affordable_qty <= 0:
            state.diagnostics["cash_shortfall_skips"] += 1
            continue
        qty = min(buy.quantity, affordable_qty)
        _execute_buy(
            state,
            _PlannedBuy(buy.code, qty, buy.raw_open, buy.buy_price),
            exec_day,
            is_etf=False,
        )


def _execute_core_buys(
    state: _PortfolioState,
    ctx: _MarketContext,
    exec_day: date,
    open_nav: int,
    core_buys: Mapping[str, float],
) -> None:
    """위성 집행 후 남은 현금으로 과소 비중 코어 ETF를 매수한다."""
    for code, target_weight in core_buys.items():
        raw_open = _extract_price(ctx.etf_prices.get(code), exec_day, "open")
        if raw_open is None:
            state.diagnostics["skipped_halted"] += 1
            continue
        buy_price = ctx.cfg.cost.buy_cost(raw_open)
        held = state.holdings.get(code)
        cur_val = held.quantity * raw_open if held is not None else 0
        alloc_krw = max(0.0, target_weight * open_nav - cur_val)
        desired_qty = int(alloc_krw // buy_price) if buy_price > 0 else 0
        if desired_qty <= 0 or buy_price > alloc_krw:
            state.diagnostics["price_exceeds_slot_skips"] += 1
            continue
        affordable_qty = state.cash // buy_price
        if affordable_qty <= 0:
            state.diagnostics["cash_shortfall_skips"] += 1
            continue
        qty = min(desired_qty, affordable_qty)
        _execute_buy(
            state,
            _PlannedBuy(code, qty, raw_open, buy_price),
            exec_day,
            is_etf=True,
        )


def _execute_day_orders(
    state: _PortfolioState,
    ctx: _MarketContext,
    exec_day: date,
) -> None:
    """``D+1`` 시가에서 매도 -> 안전자산 스윕 -> 위성 매수 -> 코어 매수를 순차 집행한다."""
    open_nav = state.cash + _position_open_value(state, ctx, exec_day)
    if state.pending_stock_sells or state.pending_core_sells:
        _execute_pending_sells(state, ctx, exec_day, open_nav)

    pending = state.pending_rebalance
    state.pending_rebalance = None
    if pending is None:
        return

    planned_sat = _plan_executable_satellite_buys(state, ctx, exec_day, open_nav, pending)
    needed_cash = sum(buy.quantity * buy.buy_price for buy in planned_sat)
    if needed_cash > state.cash:
        _sweep_safe_havens_for_cash(state, ctx, exec_day, needed_cash)

    _execute_satellite_buys(state, planned_sat, exec_day)
    _execute_core_buys(state, ctx, exec_day, open_nav, pending.core_buys)


def _liquidate_remaining_positions(
    state: _PortfolioState,
    ctx: _MarketContext,
    last_day: date,
) -> None:
    """백테스트 종료일에 잔여 포지션을 최종 유효 종가로 전량 청산한다."""
    for code in tuple(sorted(state.holdings)):
        held = state.holdings[code]
        prices = ctx.etf_prices if held.is_etf else ctx.stock_prices
        close_px = _latest_valid_close(prices.get(code), last_day) or held.last_valid_close
        _execute_sell(
            state,
            _SellOrder(code, held.quantity, close_px, last_day),
            ctx.cfg.cost,
            sell_tax_multiplier=ctx.cfg.sell_tax_multiplier,
        )


def run_hybrid_backtest(  # noqa: PLR0913 — 태스크 명세 공개 시그니처 유지
    etf_prices: Mapping[str, pd.DataFrame],
    stock_prices: Mapping[str, pd.DataFrame],
    stock_universe: Mapping[date, list[str]],
    satellite_panel: pd.DataFrame | None,
    days: Sequence[date],
    *,
    config: HybridBacktestConfig | None = None,
    regime_exposure: Mapping[date, float] | None = None,
    mode: Literal["static", "defended", "hybrid"] = "hybrid",
) -> BacktestOutput:
    """단일 현금 풀 기반 코어+위성 하이브리드 포트폴리오 백테스트를 실행한다."""
    if mode not in _VALID_MODES:
        raise ValueError(f"Unsupported mode: {mode!r}")

    cfg = config if config is not None else HybridBacktestConfig()
    sorted_days = sorted(days)
    if not sorted_days:
        return empty_output(cfg.capital)

    core_cfg = (
        replace(cfg.core_config, max_satellite_weight=cfg.satellite_max_weight)
        if cfg.core_config.max_satellite_weight != cfg.satellite_max_weight
        else cfg.core_config
    )
    ctx = _MarketContext(
        etf_prices=etf_prices,
        stock_prices=stock_prices,
        stock_universe=stock_universe,
        satellite_panel=satellite_panel,
        regime_exposure=regime_exposure,
        cfg=cfg,
        core_cfg=core_cfg,
        mode=mode,
    )
    state = _PortfolioState(cash=cfg.capital)
    equity: list[float] = [float(cfg.capital)]
    invested_track: list[float] = [0.0]

    for pos, day in enumerate(sorted_days):
        if pos > 0:
            _execute_day_orders(state, ctx, day)

        if pos == 0:
            nav_day = float(state.cash)
        else:
            pos_val = _mark_to_market_close(state, ctx, day)
            nav_day = float(state.cash + pos_val)
            equity.append(nav_day)
            invested_track.append(float(pos_val))

        is_rebalance_day = (
            day in cfg.rebalance_dates
            if cfg.rebalance_dates is not None
            else pos % cfg.rebalance_days == 0
        )
        if is_rebalance_day and pos + 1 < len(sorted_days):
            state.diagnostics["rebalance_count"] += 1
            sat_target_sum, sat_buys, sat_weights = _plan_satellite_rebalance(state, ctx, day)
            core_buys = _plan_core_rebalance(state, ctx, day, nav_day, sat_target_sum)
            state.pending_rebalance = _PendingRebalance(
                sat_target_sum=sat_target_sum,
                sat_buys=sat_buys,
                sat_weights=sat_weights,
                core_buys=core_buys,
            )

    last_day = sorted_days[-1]
    _liquidate_remaining_positions(state, ctx, last_day)
    final_pos_val = _mark_to_market_close(state, ctx, last_day)
    equity[-1] = float(state.cash + final_pos_val)
    invested_track[-1] = float(final_pos_val)

    summary = compute_summary(equity, state.trades, sorted_days, cfg.capital, total_fees=state.fees)
    return BacktestOutput(
        summary=summary,
        equity_curve=build_equity_curve(sorted_days, equity),
        trades=state.trades,
        invested=tuple(invested_track),
        diagnostics=state.diagnostics,
    )
