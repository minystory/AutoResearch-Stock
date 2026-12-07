"""H-003 KRX 상장 크로스-에셋 ETF 연속 TSMOM + 공분산 변동성 타게팅 엔진 및 백테스터."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import cast

import numpy as np
import pandas as pd

from src.backtest.engine import CostModel
from src.backtest.kr_guard import get_sell_tax_rate
from src.backtest.summary import (
    BacktestOutput,
    TradeRecord,
    build_equity_curve,
    compute_summary,
    empty_output,
)
from src.collector.investor_flow import normalize_datetime_frame_index
from src.rule_engine.exit import ExitReason

DEFAULT_TREND_ETFS: tuple[str, ...] = (
    "069500",
    "143850",
    "152380",
    "132030",
    "138230",
)
DEFAULT_CASH_ETF = "130730"
DEFAULT_LOOKBACKS: tuple[int, ...] = (21, 63, 126, 252)
DEFAULT_VOL_LOOKBACK = 60
DEFAULT_VOL_FLOOR = 0.03
DEFAULT_TARGET_VOL = 0.08
DEFAULT_MAX_SINGLE_WEIGHT = 0.40
DEFAULT_CAPITAL = 50_000_000
DEFAULT_REBALANCE_DAYS = 20
DEFAULT_NO_TRADE_BAND = 0.05
DEFAULT_COMMISSION_RATE = 0.00015
DEFAULT_SLIPPAGE_RATE = 0.002

TRADING_DAYS_PER_YEAR = 252.0
MIN_VOL_LOOKBACK = 2
MIN_COV_ROWS = 2
FULL_WEIGHT = 1.0


@dataclass(frozen=True, slots=True)
class CrossAssetConfig:
    """크로스-에셋 멀티-호라이즌 추세·공분산 변동성 타게팅 설정."""

    trend_etfs: tuple[str, ...] = DEFAULT_TREND_ETFS
    cash_etf: str = DEFAULT_CASH_ETF
    momentum_lookbacks: tuple[int, ...] = DEFAULT_LOOKBACKS
    use_excess_over_cash: bool = True
    vol_lookback: int = DEFAULT_VOL_LOOKBACK
    vol_floor: float = DEFAULT_VOL_FLOOR
    target_vol: float = DEFAULT_TARGET_VOL
    max_single_weight: float = DEFAULT_MAX_SINGLE_WEIGHT

    def __post_init__(self) -> None:
        if not self.trend_etfs:
            raise ValueError("trend_etfs must not be empty")
        if self.cash_etf in self.trend_etfs:
            raise ValueError("cash_etf must not be included in trend_etfs")
        if not self.momentum_lookbacks or any(lb < 1 for lb in self.momentum_lookbacks):
            raise ValueError("momentum_lookbacks must contain positive integers")
        if self.vol_lookback < MIN_VOL_LOOKBACK:
            raise ValueError("vol_lookback must be at least 2")
        if not math.isfinite(self.vol_floor) or self.vol_floor <= 0.0:
            raise ValueError("vol_floor must be positive")
        if not math.isfinite(self.target_vol) or self.target_vol <= 0.0:
            raise ValueError("target_vol must be positive")
        if (
            not math.isfinite(self.max_single_weight)
            or not 0.0 < self.max_single_weight <= FULL_WEIGHT
        ):
            raise ValueError("max_single_weight must be in (0.0, 1.0]")


@dataclass(frozen=True, slots=True)
class EtfBacktestConfig:
    """ETF 전용 백테스트 체결·리밸런싱·비용 설정."""

    capital: int = DEFAULT_CAPITAL
    rebalance_days: int = DEFAULT_REBALANCE_DAYS
    no_trade_band: float = DEFAULT_NO_TRADE_BAND
    cost: CostModel = field(
        default_factory=lambda: CostModel(
            commission_rate=DEFAULT_COMMISSION_RATE,
            tax_rate_sell=0.0,
            slippage_rate=DEFAULT_SLIPPAGE_RATE,
        )
    )
    cash_etf: str = DEFAULT_CASH_ETF

    def __post_init__(self) -> None:
        if self.capital <= 0:
            raise ValueError("capital must be positive")
        if self.rebalance_days < 1:
            raise ValueError("rebalance_days must be at least 1")
        if (
            not math.isfinite(self.no_trade_band)
            or not 0.0 <= self.no_trade_band <= FULL_WEIGHT
        ):
            raise ValueError("no_trade_band must be between 0.0 and 1.0")


@dataclass(slots=True)
class _Holding:
    """보유 중인 ETF 포지션 상태."""

    code: str
    quantity: int
    entry_price: int
    entry_date: date
    last_valid_close: int


@dataclass(slots=True)
class _PendingOrders:
    """``D``일 종가 신호에서 산출된 ``D+1``일 시가 집행 대기 주문."""

    buys: dict[str, float]


@dataclass(frozen=True, slots=True)
class _PlannedBuy:
    """사전 검증을 통과한 ETF 매수 주문."""

    code: str
    quantity: int
    raw_open: int
    buy_price: int


@dataclass(slots=True)
class _SimState:
    """ETF 백테스트 진행 중 갱신되는 포트폴리오·체결·진단 상태."""

    cash: int
    fees: int = 0
    holdings: dict[str, _Holding] = field(default_factory=dict)
    pending_sells: dict[str, float] = field(default_factory=dict)
    pending_orders: _PendingOrders | None = None
    trades: list[TradeRecord] = field(default_factory=list)
    diagnostics: dict[str, int] = field(
        default_factory=lambda: {
            "price_exceeds_slot_skips": 0,
            "cash_shortfall_skips": 0,
            "skipped_halted": 0,
            "rebalance_count": 0,
        }
    )


def _resolve_col(df: pd.DataFrame, col: str) -> str | None:
    """대소문자 무관 가격 컬럼명을 조회한다."""
    if col in df.columns:
        return col
    cap = col.capitalize()
    return cap if cap in df.columns else None


def _extract_valid_close_series(
    prices: Mapping[str, pd.DataFrame],
    ticker: str,
    signal_day: date,
) -> tuple[pd.Series, bool]:
    """기준일 이하 유효 양수 종가 시계열과 당일 정상 거래(open>0, close>0) 여부를 반환한다."""
    frame = prices.get(ticker)
    if frame is None or frame.empty:
        return pd.Series(dtype=float), False
    norm = normalize_datetime_frame_index(frame)
    close_col = _resolve_col(norm, "close")
    open_col = _resolve_col(norm, "open")
    if close_col is None:
        return pd.Series(dtype=float), False

    cutoff = pd.Timestamp(signal_day)
    sliced = norm.loc[norm.index <= cutoff]
    if sliced.empty:
        return pd.Series(dtype=float), False

    closes = pd.to_numeric(sliced[close_col], errors="coerce").dropna()
    valid_closes = closes[np.isfinite(closes) & (closes > 0.0)].astype(float)

    day_valid = False
    if cutoff in sliced.index:
        c_val = float(pd.to_numeric(sliced.loc[cutoff, close_col], errors="coerce"))
        o_val = (
            float(pd.to_numeric(sliced.loc[cutoff, open_col], errors="coerce"))
            if open_col is not None
            else c_val
        )
        day_valid = (
            math.isfinite(c_val)
            and c_val > 0.0
            and math.isfinite(o_val)
            and o_val > 0.0
        )
    return valid_closes, day_valid


def compute_excess_tsmom_strengths(
    prices: Mapping[str, pd.DataFrame],
    signal_day: date,
    config: CrossAssetConfig | None = None,
) -> dict[str, float]:
    """단기자금 ETF 대비 4-지평 연속 초과수익 TSMOM 추세 강도(`0.00~1.00`)를 산출한다."""
    cfg = config or CrossAssetConfig()
    required_bars = max(cfg.momentum_lookbacks) + 1
    strengths = dict.fromkeys(cfg.trend_etfs, 0.0)

    cash_closes = pd.Series(dtype=float)
    if cfg.use_excess_over_cash:
        cash_closes, cash_ok = _extract_valid_close_series(
            prices, cfg.cash_etf, signal_day
        )
        if not cash_ok or len(cash_closes) < required_bars:
            return strengths

    for code in cfg.trend_etfs:
        closes, day_ok = _extract_valid_close_series(prices, code, signal_day)
        if not day_ok or len(closes) < required_bars:
            continue
        last_close = float(closes.iloc[-1])
        hits = 0
        for lookback in cfg.momentum_lookbacks:
            past_close = float(closes.iloc[-1 - lookback])
            if past_close <= 0.0:
                continue
            asset_ret = (last_close / past_close) - 1.0
            benchmark_ret = 0.0
            if cfg.use_excess_over_cash:
                c_last = float(cash_closes.iloc[-1])
                c_past = float(cash_closes.iloc[-1 - lookback])
                if c_past <= 0.0:
                    continue
                benchmark_ret = (c_last / c_past) - 1.0
            if math.isfinite(asset_ret) and math.isfinite(benchmark_ret) and (
                asset_ret > benchmark_ret
            ):
                hits += 1
        strengths[code] = hits / len(cfg.momentum_lookbacks)

    return strengths


def _compute_cov_matrix(
    returns_by_code: Mapping[str, pd.Series],
    valid_codes: Sequence[str],
    sigmas: Mapping[str, float],
    vol_lookback: int,
) -> np.ndarray:
    """60거래일 연환산 공분산 행렬을 산출하며 데이터 부족 시 대각 행렬로 안전 폴백한다."""
    diag = np.diag([sigmas[code] ** 2 for code in valid_codes])
    if len(valid_codes) == 1:
        return diag
    frame = pd.DataFrame(
        {code: returns_by_code[code].tail(vol_lookback) for code in valid_codes}
    ).dropna()
    if len(frame) < MIN_COV_ROWS:
        return diag
    cov_ann = frame.cov().to_numpy(dtype=float) * TRADING_DAYS_PER_YEAR
    if cov_ann.shape != (len(valid_codes), len(valid_codes)) or not bool(
        np.isfinite(cov_ann).all()
    ):
        return diag
    for idx, code in enumerate(valid_codes):
        cov_ann[idx, idx] = max(cov_ann[idx, idx], sigmas[code] ** 2)
    return cast(np.ndarray, cov_ann)


def _collect_valid_vol_stats(
    prices: Mapping[str, pd.DataFrame],
    signal_day: date,
    cfg: CrossAssetConfig,
) -> tuple[list[str], dict[str, pd.Series], dict[str, float]]:
    """추세 ETF별 유효 수익률 시계열과 60일 연환산 변동성을 수집한다."""
    returns_by_code: dict[str, pd.Series] = {}
    sigmas: dict[str, float] = {}
    valid_codes: list[str] = []
    for code in cfg.trend_etfs:
        closes, day_ok = _extract_valid_close_series(prices, code, signal_day)
        if not day_ok:
            continue
        rets = closes.pct_change().dropna()
        if len(rets) < cfg.vol_lookback:
            continue
        daily_std = float(rets.tail(cfg.vol_lookback).std())
        if not math.isfinite(daily_std):
            continue
        returns_by_code[code] = rets
        sigmas[code] = max(daily_std * math.sqrt(TRADING_DAYS_PER_YEAR), cfg.vol_floor)
        valid_codes.append(code)
    return valid_codes, returns_by_code, sigmas


def compute_cross_asset_weights(
    prices: Mapping[str, pd.DataFrame],
    signal_day: date,
    *,
    config: CrossAssetConfig | None = None,
    strengths_override: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """연속 추세 강도와 60일 공분산 Ex-Ante 변동성 타게팅 목표 비중을 계산한다."""
    cfg = config or CrossAssetConfig()
    if strengths_override is not None:
        strengths = {
            code: min(1.0, max(0.0, float(strengths_override.get(code, 0.0))))
            for code in cfg.trend_etfs
        }
    else:
        strengths = compute_excess_tsmom_strengths(prices, signal_day, cfg)

    valid_codes, returns_by_code, sigmas = _collect_valid_vol_stats(
        prices, signal_day, cfg
    )
    weights = dict.fromkeys(cfg.trend_etfs, 0.0)
    if not valid_codes:
        weights[cfg.cash_etf] = FULL_WEIGHT
        return weights

    denom = sum(1.0 / sigmas[code] for code in valid_codes)
    w_base = {
        code: (strengths[code] / sigmas[code]) / denom for code in valid_codes
    }
    w_vec = np.array([w_base[code] for code in valid_codes], dtype=float)
    sum_base = float(w_vec.sum())
    if sum_base <= 0.0:
        weights[cfg.cash_etf] = FULL_WEIGHT
        return weights

    cov_ann = _compute_cov_matrix(returns_by_code, valid_codes, sigmas, cfg.vol_lookback)
    sigma_p = math.sqrt(max(0.0, float(w_vec @ cov_ann @ w_vec)))
    if not math.isfinite(sigma_p) or sigma_p <= 0.0:
        weights[cfg.cash_etf] = FULL_WEIGHT
        return weights

    scale = min(FULL_WEIGHT / sum_base, cfg.target_vol / sigma_p)
    total_risk = 0.0
    for code in valid_codes:
        capped = min(cfg.max_single_weight * strengths[code], scale * w_base[code])
        weights[code] = max(0.0, capped)
        total_risk += weights[code]

    if total_risk > FULL_WEIGHT:
        norm_factor = FULL_WEIGHT / total_risk
        for code in valid_codes:
            weights[code] *= norm_factor
        total_risk = FULL_WEIGHT

    weights[cfg.cash_etf] = max(0.0, FULL_WEIGHT - total_risk)
    return weights


def _build_int_price_cache(
    etf_prices: Mapping[str, pd.DataFrame],
) -> tuple[dict[str, dict[date, int]], dict[str, dict[date, int]]]:
    """모든 ETF 시가·종가를 자정 날짜별 양수 정수 룩업 테이블로 사전 변환한다."""
    opens: dict[str, dict[date, int]] = {}
    closes: dict[str, dict[date, int]] = {}
    for code, frame in etf_prices.items():
        if frame.empty:
            opens[code] = {}
            closes[code] = {}
            continue
        norm = normalize_datetime_frame_index(frame)
        o_col = _resolve_col(norm, "open")
        c_col = _resolve_col(norm, "close")
        code_opens: dict[date, int] = {}
        code_closes: dict[date, int] = {}
        for ts in norm.index:
            day = pd.Timestamp(ts).date()
            if o_col is not None:
                o_raw = pd.to_numeric(norm.loc[ts, o_col], errors="coerce")
                if pd.notna(o_raw) and math.isfinite(float(o_raw)) and float(o_raw) > 0.0:
                    px_o = round(float(o_raw))
                    if px_o > 0:
                        code_opens[day] = px_o
            if c_col is not None:
                c_raw = pd.to_numeric(norm.loc[ts, c_col], errors="coerce")
                if pd.notna(c_raw) and math.isfinite(float(c_raw)) and float(c_raw) > 0.0:
                    px_c = round(float(c_raw))
                    if px_c > 0:
                        code_closes[day] = px_c
        opens[code] = code_opens
        closes[code] = code_closes
    return opens, closes


def _etf_sell_cost(base_cost: CostModel, sell_day: date) -> CostModel:
    """ETF 전용 매도 비용 모델(매도세 0.0 강제)을 반환한다."""
    tax_rate = get_sell_tax_rate(sell_day.year, is_etf=True)
    if tax_rate == base_cost.tax_rate_sell:
        return base_cost
    return CostModel(
        commission_rate=base_cost.commission_rate,
        tax_rate_sell=tax_rate,
        slippage_rate=base_cost.slippage_rate,
    )


@dataclass(frozen=True, slots=True)
class _SellRequest:
    """ETF 매도 체결 요청 정보."""

    code: str
    quantity: int
    raw_price: int
    sell_day: date


def _execute_sell_qty(
    state: _SimState,
    req: _SellRequest,
    base_cost: CostModel,
) -> None:
    """ETF 매도 수량을 비과세 비용 모델로 체결한다."""
    held = state.holdings.get(req.code)
    if held is None or req.quantity <= 0:
        return
    actual_qty = min(req.quantity, held.quantity)
    if actual_qty <= 0:
        return
    sell_model = _etf_sell_cost(base_cost, req.sell_day)
    sell_price = sell_model.sell_cost(req.raw_price)
    state.fees += (req.raw_price - sell_price) * actual_qty
    state.cash += sell_price * actual_qty
    state.trades.append(
        TradeRecord(
            code=req.code,
            entry_date=held.entry_date,
            exit_date=req.sell_day,
            entry_price=held.entry_price,
            exit_price=sell_price,
            exit_reason=ExitReason.TIME_STOP,
            return_pct=round((sell_price / held.entry_price - 1.0) * 100.0, 2),
            profit_krw=(sell_price - held.entry_price) * actual_qty,
        )
    )
    held.quantity -= actual_qty
    if held.quantity <= 0:
        del state.holdings[req.code]


def _execute_buy_order(state: _SimState, buy: _PlannedBuy, buy_day: date) -> None:
    """ETF 매수 주문을 체결하고 평균 단가를 갱신한다."""
    if buy.quantity <= 0:
        return
    state.fees += (buy.buy_price - buy.raw_open) * buy.quantity
    state.cash -= buy.buy_price * buy.quantity
    held = state.holdings.get(buy.code)
    if held is not None:
        new_qty = held.quantity + buy.quantity
        held.entry_price = round(
            (held.entry_price * held.quantity + buy.buy_price * buy.quantity) / new_qty
        )
        held.quantity = new_qty
        held.last_valid_close = buy.raw_open
        return
    state.holdings[buy.code] = _Holding(
        code=buy.code,
        quantity=buy.quantity,
        entry_price=buy.buy_price,
        entry_date=buy_day,
        last_valid_close=buy.raw_open,
    )


def _mark_to_market(
    state: _SimState,
    price_map: Mapping[str, Mapping[date, int]],
    day: date,
) -> int:
    """평가일 보유 ETF 합산 가치를 계산한다."""
    total = 0
    for code, held in state.holdings.items():
        px = price_map.get(code, {}).get(day)
        if px is not None:
            held.last_valid_close = px
            total += held.quantity * px
        else:
            total += held.quantity * held.last_valid_close
    return total


def _queue_rebalance_orders(
    state: _SimState,
    targets: Mapping[str, float],
    close_map: Mapping[str, Mapping[date, int]],
    signal_day: date,
    no_trade_band: float,
) -> None:
    """종가 목표 비중과 무매매 밴드를 비교해 ``D+1`` 시가 매도·매수 주문을 큐잉한다."""
    nav_d = float(state.cash + _mark_to_market(state, close_map, signal_day))
    buys: dict[str, float] = {}
    for code in sorted(state.holdings):
        if code not in targets:
            state.pending_sells[code] = 0.0

    for code, target in sorted(targets.items()):
        held = state.holdings.get(code)
        cur_qty = held.quantity if held is not None else 0
        if held is not None:
            px = close_map.get(code, {}).get(signal_day, held.last_valid_close)
            cur_val = cur_qty * px
        else:
            cur_val = 0
        cur_weight = (cur_val / nav_d) if nav_d > 0.0 else 0.0

        if target <= 0.0:
            if cur_qty > 0:
                state.pending_sells[code] = 0.0
            continue
        if cur_weight - target >= no_trade_band:
            state.pending_sells[code] = target
        elif cur_qty == 0 or target - cur_weight >= no_trade_band:
            state.pending_sells.pop(code, None)
            buys[code] = target
        else:
            state.pending_sells.pop(code, None)

    state.pending_orders = _PendingOrders(buys=buys)


def _run_pending_sells(
    state: _SimState,
    open_map: Mapping[str, Mapping[date, int]],
    exec_day: date,
    cfg: EtfBacktestConfig,
    open_nav: int,
) -> None:
    """대기 중인 ETF 매도 주문을 시가에 집행하며 거래정지 종목은 이연한다."""
    deferred: dict[str, float] = {}
    for code, target_w in sorted(state.pending_sells.items()):
        held = state.holdings.get(code)
        if held is None:
            continue
        raw_open = open_map.get(code, {}).get(exec_day)
        if raw_open is None:
            state.diagnostics["skipped_halted"] += 1
            deferred[code] = target_w
            continue
        if target_w <= 0.0:
            sell_qty = held.quantity
        else:
            excess = held.quantity * raw_open - target_w * open_nav
            sell_qty = min(held.quantity, int(excess // raw_open)) if excess > 0 else 0
        if sell_qty > 0:
            _execute_sell_qty(
                state, _SellRequest(code, sell_qty, raw_open, exec_day), cfg.cost
            )
    state.pending_sells = deferred


def _plan_single_buy(
    state: _SimState,
    code: str,
    raw_open: int | None,
    alloc_target_krw: float,
    cost: CostModel,
) -> _PlannedBuy | None:
    """단일 ETF 매수 가능 수량을 검증·산출한다."""
    if raw_open is None:
        state.diagnostics["skipped_halted"] += 1
        return None
    buy_px = cost.buy_cost(raw_open)
    held = state.holdings.get(code)
    cur_val = held.quantity * raw_open if held is not None else 0
    alloc_krw = max(0.0, alloc_target_krw - cur_val)
    desired_qty = int(alloc_krw // buy_px) if buy_px > 0 else 0
    if desired_qty <= 0 or buy_px > alloc_krw:
        state.diagnostics["price_exceeds_slot_skips"] += 1
        return None
    return _PlannedBuy(code, desired_qty, raw_open, buy_px)


def _sweep_cash_for_buys(
    state: _SimState,
    open_map: Mapping[str, Mapping[date, int]],
    exec_day: date,
    cfg: EtfBacktestConfig,
    needed_cash: int,
) -> None:
    """위험 ETF 매수 자금이 부족할 때 단기자금 ETF를 필요 수량만큼 우선 매도한다."""
    if needed_cash <= state.cash or cfg.cash_etf not in state.holdings:
        return
    cash_open = open_map.get(cfg.cash_etf, {}).get(exec_day)
    if cash_open is None:
        return
    sell_px = _etf_sell_cost(cfg.cost, exec_day).sell_cost(cash_open)
    if sell_px > 0:
        need_qty = math.ceil((needed_cash - state.cash) / sell_px)
        _execute_sell_qty(
            state,
            _SellRequest(cfg.cash_etf, need_qty, cash_open, exec_day),
            cfg.cost,
        )


def _execute_day_orders(
    state: _SimState,
    open_map: Mapping[str, Mapping[date, int]],
    exec_day: date,
    cfg: EtfBacktestConfig,
) -> None:
    """``D+1`` 시가에서 매도 -> 현금 스윕 확보 -> 위험 ETF 매수 -> 단기자금 매수를 순차 집행한다."""
    open_nav = state.cash + _mark_to_market(state, open_map, exec_day)
    if state.pending_sells:
        _run_pending_sells(state, open_map, exec_day, cfg, open_nav)

    pending = state.pending_orders
    state.pending_orders = None
    if pending is None:
        return

    risk_buys: list[_PlannedBuy] = []
    for code, target_w in sorted(pending.buys.items()):
        if code == cfg.cash_etf:
            continue
        planned = _plan_single_buy(
            state,
            code,
            open_map.get(code, {}).get(exec_day),
            target_w * open_nav,
            cfg.cost,
        )
        if planned is not None:
            risk_buys.append(planned)

    needed_cash = sum(buy.quantity * buy.buy_price for buy in risk_buys)
    if cfg.cash_etf not in pending.buys:
        _sweep_cash_for_buys(state, open_map, exec_day, cfg, needed_cash)

    for buy in risk_buys:
        affordable = state.cash // buy.buy_price
        if affordable <= 0:
            state.diagnostics["cash_shortfall_skips"] += 1
            continue
        qty = min(buy.quantity, affordable)
        _execute_buy_order(
            state, _PlannedBuy(buy.code, qty, buy.raw_open, buy.buy_price), exec_day
        )

    if cfg.cash_etf in pending.buys:
        cash_planned = _plan_single_buy(
            state,
            cfg.cash_etf,
            open_map.get(cfg.cash_etf, {}).get(exec_day),
            pending.buys[cfg.cash_etf] * open_nav,
            cfg.cost,
        )
        if cash_planned is not None:
            affordable = state.cash // cash_planned.buy_price
            if affordable <= 0:
                state.diagnostics["cash_shortfall_skips"] += 1
                return
            _execute_buy_order(
                state,
                _PlannedBuy(
                    cfg.cash_etf,
                    min(cash_planned.quantity, affordable),
                    cash_planned.raw_open,
                    cash_planned.buy_price,
                ),
                exec_day,
            )


def run_etf_portfolio_backtest(
    etf_prices: Mapping[str, pd.DataFrame],
    days: Sequence[date],
    *,
    weight_fn: Callable[[date], dict[str, float]],
    config: EtfBacktestConfig | None = None,
) -> BacktestOutput:
    """ETF 크로스-에셋 목표 비중 함수를 ``D`` 종가 산출 · ``D+1`` 시가 체결로 시뮬레이션한다."""
    cfg = config or EtfBacktestConfig()
    sorted_days = sorted(days)
    if not sorted_days:
        return empty_output(cfg.capital)

    open_map, close_map = _build_int_price_cache(etf_prices)
    state = _SimState(cash=cfg.capital)
    equity: list[float] = []
    invested_track: list[float] = []

    for day_idx, day in enumerate(sorted_days):
        if day_idx > 0 and (state.pending_sells or state.pending_orders is not None):
            _execute_day_orders(state, open_map, day, cfg)

        pos_val = _mark_to_market(state, close_map, day)
        equity.append(float(state.cash + pos_val))
        invested_track.append(float(pos_val))

        is_rebalance_day = day_idx % cfg.rebalance_days == 0
        if is_rebalance_day and day_idx < len(sorted_days) - 1:
            state.diagnostics["rebalance_count"] += 1
            targets = weight_fn(day)
            _queue_rebalance_orders(
                state, targets, close_map, day, cfg.no_trade_band
            )

    last_day = sorted_days[-1]
    for code in tuple(sorted(state.holdings)):
        held = state.holdings[code]
        close_px = close_map.get(code, {}).get(last_day, held.last_valid_close)
        _execute_sell_qty(
            state,
            _SellRequest(code, held.quantity, close_px, last_day),
            cfg.cost,
        )
    equity[-1] = float(state.cash)
    invested_track[-1] = 0.0

    summary = compute_summary(
        equity, state.trades, sorted_days, cfg.capital, total_fees=state.fees
    )
    return BacktestOutput(
        summary=summary,
        equity_curve=build_equity_curve(sorted_days, equity),
        trades=state.trades,
        invested=tuple(invested_track),
        diagnostics=state.diagnostics,
    )
