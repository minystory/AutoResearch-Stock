"""H-006 2계층 공분산 변동성 타게팅 개별주 + 130730 단기자금 집행 엔진."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date

import numpy as np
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
from src.collector.investor_flow import normalize_datetime_frame_index
from src.regime.state_machine import RegimePhase, RegimeStateMachine, scan_regimes
from src.rule_engine.exit import ExitReason

_TRADING_DAYS_PER_YEAR = 252.0
_MIN_VOL_OBSERVATIONS = 2
_MIN_COV_COMMON_ROWS = 20
_FULL_SCALE = 1.0
_NEUTRAL_SCALE = 0.5
_BEARISH_SCALE = 0.0
_OHLCV_LOWER_MAP: dict[str, str] = {
    "open": "open",
    "high": "high",
    "low": "low",
    "close": "close",
    "volume": "volume",
}


@dataclass(frozen=True, slots=True)
class StockVolTargetConfig:
    """개별주 바스켓 + 130730 단기자금 공분산 변동성 타게팅 백테스트 설정."""

    capital: int = 100_000_000
    top_k: int = 15
    buffer_rank: int = 25
    alpha_rebalance_dates: frozenset[date] = frozenset()
    vol_rebalance_days: int = 20
    vol_lookback: int = 60
    target_vol: float = 0.10
    vol_floor: float = 0.05
    enable_vol_target: bool = True
    exposure_deadband: float = 0.10
    quarterly_trim_band: float = 0.02
    cash_sweep_band: float = 0.05
    cash_etf: str = "130730"
    cost: CostModel = field(default_factory=CostModel)
    sell_tax_multiplier: float = 1.0

    def __post_init__(self) -> None:
        if self.capital <= 0:
            raise ValueError("capital must be > 0")
        if self.top_k < 1:
            raise ValueError("top_k must be >= 1")
        if self.buffer_rank < 1:
            raise ValueError("buffer_rank must be >= 1")
        if self.vol_rebalance_days < 1:
            raise ValueError("vol_rebalance_days must be >= 1")
        if self.vol_lookback < _MIN_VOL_OBSERVATIONS:
            raise ValueError("vol_lookback must be >= 2")
        if not math.isfinite(self.target_vol) or self.target_vol <= 0.0:
            raise ValueError("target_vol must be finite and > 0")
        if not math.isfinite(self.vol_floor) or self.vol_floor <= 0.0:
            raise ValueError("vol_floor must be finite and > 0")
        for field_name, val in (
            ("exposure_deadband", self.exposure_deadband),
            ("quarterly_trim_band", self.quarterly_trim_band),
            ("cash_sweep_band", self.cash_sweep_band),
        ):
            if not math.isfinite(val) or not 0.0 <= val <= _FULL_SCALE:
                raise ValueError(f"{field_name} must be finite in [0.0, 1.0]")
        if not math.isfinite(self.sell_tax_multiplier) or self.sell_tax_multiplier < 0.0:
            raise ValueError("sell_tax_multiplier must be finite and >= 0.0")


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
class _PendingOrder:
    """``D``일 종가 신호에서 산출되어 ``D+1``일 시가에 집행할 목표 비중·승계 정보."""

    target_stock_weights: dict[str, float]
    newcomers: list[str]
    cascade_candidates: list[str]
    trim_band: float
    force_cash_sweep: bool


@dataclass(frozen=True, slots=True)
class _PlannedBuy:
    """사전 검증을 통과해 ``D+1`` 시가에 체결 예정인 매수 주문."""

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


@dataclass(frozen=True, slots=True)
class _ExecContext:
    """특정 체결일(``D+1``)의 시가 NAV와 대기 주문을 묶어 전달하는 스냅샷."""

    exec_day: date
    open_nav: int
    pending: _PendingOrder


@dataclass(frozen=True, slots=True)
class _MarketContext:
    """백테스트 중 불변으로 공유되는 정규화 가격·유니버스·점수·설정 컨텍스트."""

    etf_prices: Mapping[str, pd.DataFrame]
    stock_prices: Mapping[str, pd.DataFrame]
    stock_universe: Mapping[date, list[str]]
    score_panel: pd.DataFrame
    cfg: StockVolTargetConfig
    regime_scale_by_day: Mapping[date, float] | None


@dataclass(slots=True)
class _PortfolioState:
    """시뮬레이션 진행 중 갱신되는 현금·보유·대기 매도·거래내역·진단 지표."""

    cash: int
    fees: int = 0
    holdings: dict[str, _Holding] = field(default_factory=dict)
    pending_full_sells: list[str] = field(default_factory=list)
    pending_order: _PendingOrder | None = None
    trades: list[TradeRecord] = field(default_factory=list)
    diagnostics: dict[str, int] = field(
        default_factory=lambda: {
            "price_exceeds_slot_skips": 0,
            "cash_shortfall_skips": 0,
            "skipped_limit_up": 0,
            "skipped_halted": 0,
            "rebalance_count": 0,
            "vol_resize_count": 0,
        }
    )


def _ensure_normalized_frame(df: pd.DataFrame) -> pd.DataFrame:
    """이미 자정 기준 정렬·유일 DatetimeIndex인 경우 복사 없이 반환한다."""
    if df.empty:
        return df
    idx = df.index
    if (
        isinstance(idx, pd.DatetimeIndex)
        and idx.tz is None
        and not idx.hasnans
        and idx.is_monotonic_increasing
        and idx.is_unique
        and idx.equals(idx.normalize())
    ):
        return df
    return normalize_datetime_frame_index(df)


def _resolve_col(df: pd.DataFrame, col: str) -> str | None:
    """대소문자 무관하게 가격 컬럼명을 탐색한다."""
    if col in df.columns:
        return col
    cap = col.capitalize()
    if cap in df.columns:
        return cap
    target = col.lower()
    for name in df.columns:
        if str(name).lower() == target:
            return str(name)
    return None


def _extract_positive_close_series(
    df: pd.DataFrame | None,
    signal_day: date,
) -> pd.Series:
    """기준일 이하 양수·유한 종가 시계열을 추출한다."""
    if df is None or df.empty:
        return pd.Series(dtype=float)
    norm = _ensure_normalized_frame(df)
    if norm.empty:
        return pd.Series(dtype=float)
    close_col = _resolve_col(norm, "close")
    if close_col is None:
        return pd.Series(dtype=float)
    sliced = norm.loc[: pd.Timestamp(signal_day), close_col]
    numeric = pd.to_numeric(sliced, errors="coerce").dropna()
    valid = numeric[np.isfinite(numeric) & (numeric > 0.0)]
    return valid.astype(float)


def _extract_returns_window(
    df: pd.DataFrame | None,
    signal_day: date,
    vol_lookback: int,
) -> pd.Series:
    """기준일 이하 양수 종가로부터 최근 ``vol_lookback`` 일간 수익률을 산출한다."""
    closes = _extract_positive_close_series(df, signal_day)
    if len(closes) < _MIN_VOL_OBSERVATIONS:
        return pd.Series(dtype=float)
    rets = closes.pct_change(fill_method=None).tail(vol_lookback).dropna()
    if rets.empty:
        return pd.Series(dtype=float)
    return rets[np.isfinite(rets)].astype(float)


def _diagonal_fallback_vol(
    returns_by_code: Mapping[str, pd.Series],
    norm_weights: Mapping[str, float],
    codes: Sequence[str],
    vol_floor: float,
) -> float:
    """표본 공분산 퇴화·부족 시 결정론적 대각 분산 기반 연환산 변동성을 계산한다."""
    floor_daily_var = (vol_floor / math.sqrt(_TRADING_DAYS_PER_YEAR)) ** 2
    diag_var = 0.0
    for code in codes:
        ret = returns_by_code[code]
        var_i = floor_daily_var
        if len(ret) >= _MIN_VOL_OBSERVATIONS:
            std = float(ret.std(ddof=1))
            if math.isfinite(std) and std > 0.0:
                var_i = std**2
        diag_var += (norm_weights[code] ** 2) * var_i
    if not math.isfinite(diag_var) or diag_var <= 0.0:
        return vol_floor
    return max(vol_floor, math.sqrt(_TRADING_DAYS_PER_YEAR * diag_var))


def compute_basket_realized_vol(
    stock_prices: Mapping[str, pd.DataFrame],
    rel_weights: Mapping[str, float],
    signal_day: date,
    *,
    vol_lookback: int = 60,
    vol_floor: float = 0.05,
) -> float:
    """개별주 바스켓의 표본 공분산 기반 연환산 실현 변동성을 산출한다."""
    pos_weights: dict[str, float] = {}
    for code, raw_w in rel_weights.items():
        w_val = float(raw_w)
        if math.isfinite(w_val) and w_val > 0.0:
            pos_weights[code] = w_val

    if not pos_weights:
        return vol_floor

    total_w = sum(pos_weights.values())
    if not math.isfinite(total_w) or total_w <= 0.0:
        return vol_floor

    codes = sorted(pos_weights)
    norm_weights = {c: pos_weights[c] / total_w for c in codes}
    returns_by_code = {
        c: _extract_returns_window(stock_prices.get(c), signal_day, vol_lookback) for c in codes
    }

    if len(codes) == 1:
        ret = returns_by_code[codes[0]]
        if len(ret) >= _MIN_VOL_OBSERVATIONS:
            std = float(ret.std(ddof=1))
            if math.isfinite(std) and std > 0.0:
                return max(vol_floor, std * math.sqrt(_TRADING_DAYS_PER_YEAR))
        return vol_floor

    if all(not returns_by_code[c].empty for c in codes):
        aligned = pd.concat(
            {c: returns_by_code[c] for c in codes},
            axis=1,
            join="inner",
        ).dropna(how="any")
        if len(aligned) >= _MIN_COV_COMMON_ROWS:
            sigma_mat = aligned[codes].cov(ddof=1).to_numpy(dtype=float)
            w_vec = np.array([norm_weights[c] for c in codes], dtype=float)
            port_var = float(w_vec @ sigma_mat @ w_vec)
            if (
                sigma_mat.shape == (len(codes), len(codes))
                and bool(np.isfinite(sigma_mat).all())
                and math.isfinite(port_var)
                and port_var > 0.0
            ):
                return max(vol_floor, math.sqrt(_TRADING_DAYS_PER_YEAR * port_var))

    return _diagonal_fallback_vol(returns_by_code, norm_weights, codes, vol_floor)


def _prepare_regime_market_frame(market: pd.DataFrame) -> pd.DataFrame:
    """레짐 상태기계 입력용 시장 OHLCV 컬럼 소문자화 및 인덱스 정규화를 수행한다."""
    if market.empty:
        return pd.DataFrame()
    work = _ensure_normalized_frame(market)
    if work.empty:
        return pd.DataFrame()

    rename_map: dict[str, str] = {}
    existing_lower = {str(c) for c in work.columns}
    for col in work.columns:
        low = str(col).lower()
        if low in _OHLCV_LOWER_MAP and str(col) != low and low not in existing_lower:
            rename_map[str(col)] = low
    if rename_map:
        work = work.rename(columns=rename_map)

    if "close" not in work.columns:
        return pd.DataFrame()

    work = work.copy()
    work["close"] = pd.to_numeric(work["close"], errors="coerce")
    valid_mask = work["close"].notna() & np.isfinite(work["close"]) & (work["close"] > 0.0)
    work = work.loc[valid_mask]
    if work.empty:
        return work

    # RegimeStateMachine.evaluate 내부 compute_metrics가 high/low/volume 컬럼을 요구하므로 보완한다.
    if "high" not in work.columns:
        work["high"] = work["close"]
    if "low" not in work.columns:
        work["low"] = work["close"]
    if "volume" not in work.columns:
        work["volume"] = 1.0
    return work


def compute_h006_regime_scale(  # noqa: PLR0913 — 태스크 명세 공개 시그니처 유지
    market: pd.DataFrame,
    days: Sequence[date],
    *,
    ma_window: int = 200,
    buffer: float = 0.02,
    confirm: int = 2,
    min_stay: int = 5,
    trend_window: int = 60,
) -> dict[date, float]:
    """``RegimePhase`` 5상태와 60일 지수 모멘텀으로 일별 노출 스케일(1.0/0.5/0.0)을 산출한다."""
    if not days:
        return {}

    work_mkt = _prepare_regime_market_frame(market)
    if work_mkt.empty:
        return dict.fromkeys(days, _NEUTRAL_SCALE)

    machine = RegimeStateMachine(
        ma_window=ma_window,
        buffer=buffer,
        confirm=confirm,
        min_stay=min_stay,
    )
    states = scan_regimes(work_mkt, days, machine=machine)

    out: dict[date, float] = {}
    for day in days:
        state = states.get(day)
        if state is None or state.phase in {RegimePhase.TRANSITION, RegimePhase.RANGE}:
            out[day] = _NEUTRAL_SCALE
            continue
        if state.phase == RegimePhase.BEARISH:
            out[day] = _BEARISH_SCALE
            continue
        # BULLISH_STRONG / BULLISH_WEAK: 60거래일 추세 방향이 음수이면 0.5로 감속한다.
        closes = work_mkt.loc[: pd.Timestamp(day), "close"]
        scale = _FULL_SCALE
        if len(closes) >= trend_window + 1:
            last_close = float(closes.iloc[-1])
            past_close = float(closes.iloc[-(trend_window + 1)])
            ret_60 = last_close / past_close - 1.0 if past_close > 0.0 else math.nan
            if not math.isfinite(ret_60) or ret_60 < 0.0:
                scale = _NEUTRAL_SCALE
        out[day] = scale
    return out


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
    """기준일 이하의 가장 최근 양수 종가를 정수로 반환한다."""
    closes = _extract_positive_close_series(df, day)
    if closes.empty:
        return None
    px = round(float(closes.iloc[-1]))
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
    prev_pos = prev_num[np.isfinite(prev_num) & (prev_num > 0.0)]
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
    """매도 연도·ETF 여부·거래세 스트레스 배수를 반영한 원가 모형을 생성한다."""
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
    """지정 수량을 매도 체결하고 비용·현금·실현 거래 기록을 갱신한다."""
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
    ret_pct = (
        round((sell_price / held.entry_price - 1.0) * 100.0, 2) if held.entry_price > 0 else 0.0
    )
    state.trades.append(
        TradeRecord(
            code=order.code,
            entry_date=held.entry_date,
            exit_date=order.sell_day,
            entry_price=held.entry_price,
            exit_price=sell_price,
            exit_reason=ExitReason.TIME_STOP,
            return_pct=ret_pct,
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
    """지정 수량을 매수 체결하고 기존 보유분이 있으면 가중평균 평단으로 병합한다."""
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
        is_etf=is_etf,
    )


def _position_open_value(state: _PortfolioState, ctx: _MarketContext, day: date) -> int:
    """당일 시가 기준 보유 자산 평가액을 산출한다(거래정지 시 직전 유효 종가 유지)."""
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
    signal_day: date,
    vol_lookback: int,
) -> float | None:
    """단일 종목의 기준일 이하 역변동성(``1 / std``)을 산출하며 부족·0변동성 시 ``None`` 반환."""
    closes = _extract_positive_close_series(df, signal_day)
    if len(closes) <= vol_lookback:
        return None
    returns = closes.pct_change(fill_method=None).tail(vol_lookback).dropna()
    returns = returns[np.isfinite(returns)]
    if len(returns) < _MIN_VOL_OBSERVATIONS:
        return None
    vol = float(returns.std(ddof=1))
    if not math.isfinite(vol) or vol <= 0.0:
        return None
    return 1.0 / vol


def _compute_inv_vol_shares(
    stock_prices: Mapping[str, pd.DataFrame],
    codes: Sequence[str],
    signal_day: date,
    vol_lookback: int,
) -> dict[str, float]:
    """선택 바스켓 내 역변동성 정규화 상대 비중(합계 1.0)을 계산하며 부족 시 동일 비중 폴백."""
    if not codes:
        return {}
    equal_shares = dict.fromkeys(codes, 1.0 / len(codes))
    inv_vols: dict[str, float] = {}
    for code in codes:
        inv_vol = _single_asset_inv_vol(stock_prices.get(code), signal_day, vol_lookback)
        if inv_vol is None:
            return equal_shares
        inv_vols[code] = inv_vol

    total_inv_vol = sum(inv_vols.values())
    if not math.isfinite(total_inv_vol) or total_inv_vol <= 0.0:
        return equal_shares
    return {code: val / total_inv_vol for code, val in inv_vols.items()}


def _resolve_regime_scale(
    regime_scale_by_day: Mapping[date, float] | None,
    signal_day: date,
) -> float:
    """레짐 노출 스케일을 조회하고 ``[0.0, 1.0]`` 유한값인지 검증한다."""
    if regime_scale_by_day is None:
        return _FULL_SCALE
    scale = float(regime_scale_by_day.get(signal_day, _FULL_SCALE))
    if not math.isfinite(scale) or not 0.0 <= scale <= _FULL_SCALE:
        raise ValueError("regime_scale_by_day values must be finite in [0.0, 1.0]")
    return scale


def _queue_all_stocks_for_exit(state: _PortfolioState) -> None:
    """보유 중인 모든 비ETF 주식을 대기 전량 매도 큐에 추가한다."""
    for code, held in state.holdings.items():
        if not held.is_etf and code not in state.pending_full_sells:
            state.pending_full_sells.append(code)


def _liquidation_pending_order(state: _PortfolioState, trim_band: float) -> _PendingOrder:
    """모든 비ETF 주식을 전량 매도 예약하고 130730 100% 스윕 주문을 생성한다."""
    _queue_all_stocks_for_exit(state)
    return _PendingOrder(
        target_stock_weights={},
        newcomers=[],
        cascade_candidates=[],
        trim_band=trim_band,
        force_cash_sweep=True,
    )


def _plan_alpha_rebalance(
    state: _PortfolioState,
    ctx: _MarketContext,
    signal_day: date,
) -> _PendingOrder:
    """계층 1(분기 알파 리밸런싱) 목표 비중·교체·승계 후보를 산출한다."""
    state.diagnostics["rebalance_count"] += 1
    s_regime = _resolve_regime_scale(ctx.regime_scale_by_day, signal_day)
    ts = pd.Timestamp(signal_day)
    if s_regime <= 0.0 or ctx.score_panel.empty or ts not in ctx.score_panel.index:
        return _liquidation_pending_order(state, ctx.cfg.quarterly_trim_band)

    row_scores = ctx.score_panel.loc[ts]
    valid_scores: dict[str, float] = {}
    for code in dict.fromkeys(ctx.stock_universe.get(signal_day, [])):
        if code == ctx.cfg.cash_etf or code not in row_scores.index:
            continue
        raw_score = row_scores.loc[code]
        if pd.isna(raw_score):
            continue
        fscore = float(raw_score)
        if math.isfinite(fscore):
            valid_scores[code] = fscore

    # 점수 내림차순, 동점 시 종목코드 오름차순으로 결정론적 순위를 산출한다.
    ranked = sorted(valid_scores, key=lambda c: (-valid_scores[c], c))
    if not ranked:
        return _liquidation_pending_order(state, ctx.cfg.quarterly_trim_band)

    rank_of = {code: idx + 1 for idx, code in enumerate(ranked)}
    held_stocks = [
        code
        for code, held in state.holdings.items()
        if not held.is_etf and code not in state.pending_full_sells
    ]
    kept = [
        code for code in held_stocks if code in rank_of and rank_of[code] <= ctx.cfg.buffer_rank
    ]
    unheld_ranked = [code for code in ranked if code not in state.holdings]
    slots_left = max(0, ctx.cfg.top_k - len(kept))
    newcomers = unheld_ranked[:slots_left]
    cascade_candidates = unheld_ranked[slots_left:]
    selected = kept + newcomers

    for code in held_stocks:
        if code not in selected and code not in state.pending_full_sells:
            state.pending_full_sells.append(code)

    if not selected:
        return _liquidation_pending_order(state, ctx.cfg.quarterly_trim_band)

    rel_weights = _compute_inv_vol_shares(
        ctx.stock_prices, selected, signal_day, ctx.cfg.vol_lookback
    )
    if ctx.cfg.enable_vol_target:
        sigma = compute_basket_realized_vol(
            ctx.stock_prices,
            rel_weights,
            signal_day,
            vol_lookback=ctx.cfg.vol_lookback,
            vol_floor=ctx.cfg.vol_floor,
        )
        s_vol = min(_FULL_SCALE, ctx.cfg.target_vol / sigma)
    else:
        s_vol = _FULL_SCALE

    breadth = min(_FULL_SCALE, len(selected) / float(ctx.cfg.top_k))
    e_target = min(_FULL_SCALE, s_vol * s_regime * breadth)
    target_stock_weights = {code: e_target * rel_weights[code] for code in selected}
    return _PendingOrder(
        target_stock_weights=target_stock_weights,
        newcomers=newcomers,
        cascade_candidates=cascade_candidates,
        trim_band=ctx.cfg.quarterly_trim_band,
        force_cash_sweep=False,
    )


def _plan_vol_risk_check(
    state: _PortfolioState,
    ctx: _MarketContext,
    signal_day: date,
    nav_day: float,
) -> _PendingOrder | None:
    """계층 2(중간 20거래일 위험 점검) 노출 이탈 여부를 판정하고 비례 리사이징을 예약한다."""
    active_held = [
        code
        for code, held in state.holdings.items()
        if not held.is_etf and code not in state.pending_full_sells
    ]
    if not active_held:
        # 보유 주식이 없으면 신규 매수 없이 유휴 현금 >= cash_sweep_band 일 때만 스윕한다.
        if nav_day > 0.0 and (state.cash / nav_day) >= ctx.cfg.cash_sweep_band:
            return _PendingOrder(
                target_stock_weights={},
                newcomers=[],
                cascade_candidates=[],
                trim_band=0.0,
                force_cash_sweep=True,
            )
        return None

    s_regime = _resolve_regime_scale(ctx.regime_scale_by_day, signal_day)
    if s_regime <= 0.0:
        state.diagnostics["rebalance_count"] += 1
        state.diagnostics["vol_resize_count"] += 1
        return _liquidation_pending_order(state, trim_band=0.0)

    cur_vals: dict[str, float] = {}
    for code in active_held:
        held = state.holdings[code]
        close_px = _extract_price(ctx.stock_prices.get(code), signal_day, "close")
        px = close_px if close_px is not None else held.last_valid_close
        cur_vals[code] = float(held.quantity * px)

    total_stock_val = sum(cur_vals.values())
    if total_stock_val <= 0.0 or nav_day <= 0.0:
        return None

    e_current = total_stock_val / nav_day
    cur_rel_weights = {code: cur_vals[code] / total_stock_val for code in active_held}
    if ctx.cfg.enable_vol_target:
        sigma = compute_basket_realized_vol(
            ctx.stock_prices,
            cur_rel_weights,
            signal_day,
            vol_lookback=ctx.cfg.vol_lookback,
            vol_floor=ctx.cfg.vol_floor,
        )
        s_vol = min(_FULL_SCALE, ctx.cfg.target_vol / sigma)
    else:
        s_vol = _FULL_SCALE

    breadth = min(_FULL_SCALE, len(active_held) / float(ctx.cfg.top_k))
    e_target = min(_FULL_SCALE, s_vol * s_regime * breadth)
    if abs(e_target - e_current) < ctx.cfg.exposure_deadband:
        return None

    state.diagnostics["rebalance_count"] += 1
    state.diagnostics["vol_resize_count"] += 1
    target_stock_weights = {code: e_target * cur_rel_weights[code] for code in active_held}
    return _PendingOrder(
        target_stock_weights=target_stock_weights,
        newcomers=[],
        cascade_candidates=[],
        trim_band=0.0,
        force_cash_sweep=True,
    )


def _execute_pending_full_sells(
    state: _PortfolioState,
    ctx: _MarketContext,
    exec_day: date,
) -> None:
    """탈락·청산 대상 주식을 전량 매도하며 거래정지 종목은 재개일까지 이연한다."""
    remaining: list[str] = []
    for code in state.pending_full_sells:
        held = state.holdings.get(code)
        if held is None:
            continue
        raw_open = _extract_price(ctx.stock_prices.get(code), exec_day, "open")
        if raw_open is None:
            state.diagnostics["skipped_halted"] += 1
            remaining.append(code)
            continue
        _execute_sell(
            state,
            _SellOrder(code, held.quantity, raw_open, exec_day),
            ctx.cfg.cost,
            sell_tax_multiplier=ctx.cfg.sell_tax_multiplier,
        )
    state.pending_full_sells = remaining


def _execute_kept_partial_sells(
    state: _PortfolioState,
    ctx: _MarketContext,
    exec_day: date,
    open_nav: int,
    pending: _PendingOrder,
) -> set[str]:
    """유지 보유 종목 중 목표 비중을 초과한 물량을 부분 매도한다."""
    halted_codes: set[str] = set()
    if open_nav <= 0:
        return halted_codes

    for code in sorted(pending.target_stock_weights):
        held = state.holdings.get(code)
        if held is None or held.is_etf:
            continue
        target_val = pending.target_stock_weights[code] * float(open_nav)
        raw_open = _extract_price(ctx.stock_prices.get(code), exec_day, "open")
        if raw_open is None:
            est_val = float(held.quantity * held.last_valid_close)
            if est_val > target_val and abs(est_val - target_val) / float(open_nav) >= (
                pending.trim_band
            ):
                state.diagnostics["skipped_halted"] += 1
                halted_codes.add(code)
            continue

        cur_val = float(held.quantity * raw_open)
        if cur_val > target_val and abs(cur_val - target_val) / float(open_nav) >= (
            pending.trim_band
        ):
            sell_qty = min(held.quantity, int((cur_val - target_val) // raw_open))
            if sell_qty > 0:
                _execute_sell(
                    state,
                    _SellOrder(code, sell_qty, raw_open, exec_day),
                    ctx.cfg.cost,
                    sell_tax_multiplier=ctx.cfg.sell_tax_multiplier,
                )
    return halted_codes


def _plan_kept_topups(
    state: _PortfolioState,
    ctx: _MarketContext,
    exec_ctx: _ExecContext,
    halted_in_sells: set[str],
) -> list[_PlannedBuy]:
    """유지 보유 종목 중 목표 비중 미달분 추매 주문을 산출한다."""
    planned: list[_PlannedBuy] = []
    if exec_ctx.open_nav <= 0:
        return planned

    exec_day = exec_ctx.exec_day
    open_nav = exec_ctx.open_nav
    pending = exec_ctx.pending
    for code in sorted(pending.target_stock_weights):
        held = state.holdings.get(code)
        if held is None or held.is_etf or code in halted_in_sells:
            continue
        target_val = pending.target_stock_weights[code] * float(open_nav)
        df = ctx.stock_prices.get(code)
        raw_open = _extract_price(df, exec_day, "open")
        if raw_open is None:
            est_val = float(held.quantity * held.last_valid_close)
            if est_val < target_val and abs(est_val - target_val) / float(open_nav) >= (
                pending.trim_band
            ):
                state.diagnostics["skipped_halted"] += 1
            continue

        cur_val = float(held.quantity * raw_open)
        if cur_val >= target_val or abs(cur_val - target_val) / float(open_nav) < pending.trim_band:
            continue

        row_and_prev = _extract_row_and_prev_close(df, exec_day)
        if row_and_prev is not None and is_open_limit_up(row_and_prev[0], row_and_prev[1]):
            state.diagnostics["skipped_limit_up"] += 1
            continue

        buy_price = ctx.cfg.cost.buy_cost(raw_open)
        if buy_price <= 0:
            continue
        buy_qty = int((target_val - cur_val) // buy_price)
        if buy_qty > 0:
            planned.append(_PlannedBuy(code, buy_qty, raw_open, buy_price))
    return planned


def _plan_newcomer_buys_with_cascade(
    state: _PortfolioState,
    ctx: _MarketContext,
    exec_ctx: _ExecContext,
    already_planned: set[str],
) -> list[_PlannedBuy]:
    """신규 편입 종목을 계획하되 시가 상한가·거래정지 시 승계 후보로 대체한다."""
    planned: list[_PlannedBuy] = []
    exec_day = exec_ctx.exec_day
    open_nav = exec_ctx.open_nav
    pending = exec_ctx.pending
    if open_nav <= 0 or not pending.newcomers:
        return planned

    cascade_pool = list(pending.cascade_candidates)
    cascade_idx = 0

    def _pop_cascade() -> str | None:
        nonlocal cascade_idx
        while cascade_idx < len(cascade_pool):
            cand = cascade_pool[cascade_idx]
            cascade_idx += 1
            if cand not in state.holdings and cand not in already_planned:
                return cand
        return None

    for orig_code in pending.newcomers:
        slot_weight = pending.target_stock_weights.get(orig_code, 0.0)
        if slot_weight <= 0.0:
            continue
        target_val = slot_weight * float(open_nav)

        cand: str | None = orig_code
        if cand in state.holdings or cand in already_planned:
            cand = _pop_cascade()

        while cand is not None:
            df = ctx.stock_prices.get(cand)
            raw_open = _extract_price(df, exec_day, "open")
            if raw_open is None:
                state.diagnostics["skipped_halted"] += 1
                cand = _pop_cascade()
                continue
            row_and_prev = _extract_row_and_prev_close(df, exec_day)
            if row_and_prev is not None and is_open_limit_up(row_and_prev[0], row_and_prev[1]):
                state.diagnostics["skipped_limit_up"] += 1
                cand = _pop_cascade()
                continue

            buy_price = ctx.cfg.cost.buy_cost(raw_open)
            desired_qty = int(target_val // buy_price) if buy_price > 0 else 0
            if desired_qty <= 0 or buy_price > target_val:
                state.diagnostics["price_exceeds_slot_skips"] += 1
                break

            planned.append(_PlannedBuy(cand, desired_qty, raw_open, buy_price))
            already_planned.add(cand)
            break

    return planned


def _sell_cash_etf_for_shortfall(
    state: _PortfolioState,
    ctx: _MarketContext,
    exec_day: date,
    needed_cash: int,
) -> None:
    """주식 매수 자금 부족분만큼만 단기자금 ETF(130730)를 비과세 선매도한다."""
    shortfall = needed_cash - state.cash
    if shortfall <= 0:
        return
    held_etf = state.holdings.get(ctx.cfg.cash_etf)
    if held_etf is None or held_etf.quantity <= 0:
        return
    etf_open = _extract_price(ctx.etf_prices.get(ctx.cfg.cash_etf), exec_day, "open")
    if etf_open is None:
        state.diagnostics["skipped_halted"] += 1
        return
    sell_price = _sell_cost_model(
        ctx.cfg.cost,
        exec_day,
        is_etf=True,
        sell_tax_multiplier=ctx.cfg.sell_tax_multiplier,
    ).sell_cost(etf_open)
    if sell_price <= 0:
        return
    sell_qty = min(held_etf.quantity, math.ceil(shortfall / sell_price))
    if sell_qty > 0:
        _execute_sell(
            state,
            _SellOrder(ctx.cfg.cash_etf, sell_qty, etf_open, exec_day),
            ctx.cfg.cost,
            sell_tax_multiplier=ctx.cfg.sell_tax_multiplier,
        )


def _sweep_remaining_cash_etf(
    state: _PortfolioState,
    ctx: _MarketContext,
    exec_day: date,
    open_nav: int,
    pending: _PendingOrder,
) -> None:
    """주식 체결 후 잔여 현금·초과 ETF를 ``130730`` 목표 평가액에 맞춰 스윕한다."""
    if open_nav <= 0:
        return
    actual_stock_val = 0
    for code, held in state.holdings.items():
        if held.is_etf:
            continue
        open_px = _extract_price(ctx.stock_prices.get(code), exec_day, "open")
        px = open_px if open_px is not None else held.last_valid_close
        actual_stock_val += px * held.quantity

    target_etf_val = max(0.0, float(open_nav - actual_stock_val))
    held_etf = state.holdings.get(ctx.cfg.cash_etf)
    etf_open = _extract_price(ctx.etf_prices.get(ctx.cfg.cash_etf), exec_day, "open")
    cur_etf_px = (
        etf_open if etf_open is not None else (held_etf.last_valid_close if held_etf else 0)
    )
    cur_etf_val = held_etf.quantity * cur_etf_px if held_etf is not None else 0

    diff_ratio = abs(float(cur_etf_val) - target_etf_val) / float(open_nav)
    if not pending.force_cash_sweep and diff_ratio < ctx.cfg.cash_sweep_band:
        return

    if etf_open is None:
        if ctx.cfg.cash_etf in ctx.etf_prices:
            state.diagnostics["skipped_halted"] += 1
        return

    if target_etf_val > float(cur_etf_val):
        buy_price = ctx.cfg.cost.buy_cost(etf_open)
        if buy_price <= 0:
            return
        desired_qty = int((target_etf_val - float(cur_etf_val)) // buy_price)
        affordable_qty = state.cash // buy_price
        qty = min(desired_qty, affordable_qty)
        if qty > 0:
            _execute_buy(
                state,
                _PlannedBuy(ctx.cfg.cash_etf, qty, etf_open, buy_price),
                exec_day,
                is_etf=True,
            )
    elif float(cur_etf_val) > target_etf_val and held_etf is not None:
        excess = float(cur_etf_val) - target_etf_val
        sell_qty = min(held_etf.quantity, int(excess // etf_open))
        if sell_qty > 0:
            _execute_sell(
                state,
                _SellOrder(ctx.cfg.cash_etf, sell_qty, etf_open, exec_day),
                ctx.cfg.cost,
                sell_tax_multiplier=ctx.cfg.sell_tax_multiplier,
            )


def _execute_day_orders(
    state: _PortfolioState,
    ctx: _MarketContext,
    exec_day: date,
) -> None:
    """``D+1`` 시가에서 전량매도·부분감량·추매·신규·ETF 스윕을 순차 집행한다."""
    open_nav = state.cash + _position_open_value(state, ctx, exec_day)
    if state.pending_full_sells:
        _execute_pending_full_sells(state, ctx, exec_day)

    pending = state.pending_order
    state.pending_order = None
    if pending is None:
        return

    exec_ctx = _ExecContext(exec_day=exec_day, open_nav=open_nav, pending=pending)
    halted_in_sells = _execute_kept_partial_sells(state, ctx, exec_day, open_nav, pending)
    planned_buys = _plan_kept_topups(state, ctx, exec_ctx, halted_in_sells)
    already_planned = {buy.code for buy in planned_buys}
    planned_buys.extend(_plan_newcomer_buys_with_cascade(state, ctx, exec_ctx, already_planned))

    needed_cash = sum(buy.quantity * buy.buy_price for buy in planned_buys)
    if needed_cash > state.cash:
        _sell_cash_etf_for_shortfall(state, ctx, exec_day, needed_cash)

    for buy in planned_buys:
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

    _sweep_remaining_cash_etf(state, ctx, exec_day, open_nav, pending)


def _liquidate_remaining_positions(
    state: _PortfolioState,
    ctx: _MarketContext,
    last_day: date,
) -> None:
    """백테스트 종료일에 잔여 주식·ETF 포지션을 최신 유효 종가로 전량 청산한다."""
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


def run_h006_backtest(  # noqa: PLR0913 — 태스크 명세 공개 시그니처 유지
    etf_prices: Mapping[str, pd.DataFrame],
    stock_prices: Mapping[str, pd.DataFrame],
    stock_universe: Mapping[date, list[str]],
    score_panel: pd.DataFrame,
    days: Sequence[date],
    *,
    config: StockVolTargetConfig | None = None,
    regime_scale_by_day: Mapping[date, float] | None = None,
) -> BacktestOutput:
    """2계층(분기 알파 + 20일 공분산 변동성 타게팅) 개별주 + 130730 백테스트를 실행한다."""
    cfg = config if config is not None else StockVolTargetConfig()
    sorted_days = sorted(dict.fromkeys(days))
    if not sorted_days:
        return empty_output(cfg.capital)

    ctx = _MarketContext(
        etf_prices={k: _ensure_normalized_frame(v) for k, v in etf_prices.items()},
        stock_prices={k: _ensure_normalized_frame(v) for k, v in stock_prices.items()},
        stock_universe=stock_universe,
        score_panel=_ensure_normalized_frame(score_panel) if not score_panel.empty else score_panel,
        cfg=cfg,
        regime_scale_by_day=regime_scale_by_day,
    )
    state = _PortfolioState(cash=cfg.capital)
    equity: list[float] = [float(cfg.capital)]
    invested_track: list[float] = [0.0]

    for pos, day in enumerate(sorted_days):
        if pos > 0 and (state.pending_full_sells or state.pending_order is not None):
            _execute_day_orders(state, ctx, day)

        if pos == 0:
            nav_day = float(state.cash)
        else:
            pos_val = _mark_to_market_close(state, ctx, day)
            nav_day = float(state.cash + pos_val)
            equity.append(nav_day)
            invested_track.append(float(pos_val))

        if pos + 1 >= len(sorted_days):
            continue

        is_alpha_day = day in cfg.alpha_rebalance_dates
        if is_alpha_day:
            state.pending_order = _plan_alpha_rebalance(state, ctx, day)
        elif pos % cfg.vol_rebalance_days == 0:
            state.pending_order = _plan_vol_risk_check(state, ctx, day, nav_day)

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
