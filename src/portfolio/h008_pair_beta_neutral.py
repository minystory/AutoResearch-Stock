"""H-008 KRX 보통주-우선주 괴리 롱 + 114800 인버스 베타중립 헤지 + 130730 단기자금 스윕 엔진."""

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
from src.rule_engine.exit import ExitReason

DEFAULT_PAIRS: tuple[tuple[str, str], ...] = (
    ("005930", "005935"),
    ("005380", "005387"),
    ("051910", "051915"),
    ("051900", "051905"),
    ("090430", "090435"),
    ("066570", "066575"),
    ("000810", "000815"),
    ("010950", "010955"),
    ("096770", "096775"),
    ("006400", "006405"),
    ("097950", "097955"),
)
DEFAULT_INVERSE_ETF = "114800"
DEFAULT_CASH_ETF = "130730"
DEFAULT_BENCHMARK_ETF = "102110"
DEFAULT_Z_LOOKBACK = 120
DEFAULT_ENTRY_Z = -1.0
DEFAULT_EXIT_Z = 0.0
DEFAULT_MAX_POSITIONS = 5
DEFAULT_SLOT_WEIGHT = 0.10
DEFAULT_BETA_LOOKBACK = 60
DEFAULT_BETA_MIN = 0.30
DEFAULT_BETA_MAX = 1.80
DEFAULT_REBALANCE_DAYS = 10
DEFAULT_ETF_NO_TRADE_BAND = 0.03
DEFAULT_CAPITAL = 50_000_000
DEFAULT_COMMISSION_RATE = 0.00015
DEFAULT_SLIPPAGE_RATE = 0.002

PAIR_LEN = 2
MIN_LOOKBACK = 2
MIN_Z_STD = 1e-6
MIN_BENCH_VAR = 1e-12
FULL_WEIGHT = 1.0


@dataclass(frozen=True, slots=True)
class H008EngineConfig:
    """H-008 보통주-우선주 괴리 베타중립 백테스트 엔진 설정."""

    pairs: tuple[tuple[str, str], ...] = DEFAULT_PAIRS
    inverse_etf: str = DEFAULT_INVERSE_ETF
    cash_etf: str = DEFAULT_CASH_ETF
    benchmark_etf: str = DEFAULT_BENCHMARK_ETF
    z_lookback: int = DEFAULT_Z_LOOKBACK
    entry_z: float = DEFAULT_ENTRY_Z
    exit_z: float = DEFAULT_EXIT_Z
    max_positions: int = DEFAULT_MAX_POSITIONS
    slot_weight: float = DEFAULT_SLOT_WEIGHT
    beta_lookback: int = DEFAULT_BETA_LOOKBACK
    beta_min: float = DEFAULT_BETA_MIN
    beta_max: float = DEFAULT_BETA_MAX
    rebalance_days: int = DEFAULT_REBALANCE_DAYS
    etf_no_trade_band: float = DEFAULT_ETF_NO_TRADE_BAND
    capital: int = DEFAULT_CAPITAL
    commission_rate: float = DEFAULT_COMMISSION_RATE
    slippage_rate: float = DEFAULT_SLIPPAGE_RATE
    cost_multiplier: float = 1.0
    enable_inverse_hedge: bool = True

    def __post_init__(self) -> None:
        self._validate_universe()
        self._validate_signal_params()
        self._validate_execution_params()

    def _validate_universe(self) -> None:
        """페어 유니버스와 ETF 식별자의 유효성·고유성을 검증한다."""
        if not self.pairs:
            raise ValueError("pairs must be non-empty")
        seen_prefs: set[str] = set()
        for pair in self.pairs:
            if len(pair) != PAIR_LEN:
                raise ValueError("each pair must contain exactly (common, pref)")
            common, pref = pair
            if not common or not pref or common == pref:
                raise ValueError("pair codes must be non-empty and distinct")
            if pref in seen_prefs:
                raise ValueError(f"duplicate preferred code in pairs: {pref}")
            seen_prefs.add(pref)
        if not self.inverse_etf or not self.cash_etf or not self.benchmark_etf:
            raise ValueError("ETF tickers must be non-empty")
        if self.inverse_etf == self.cash_etf:
            raise ValueError("inverse_etf and cash_etf must be distinct")
        if self.inverse_etf in seen_prefs or self.cash_etf in seen_prefs:
            raise ValueError("ETF tickers must not collide with preferred stock codes")

    def _validate_signal_params(self) -> None:
        """Z-score·히스테리시스·베타 추정 파라미터 범위를 검증한다."""
        if self.z_lookback < MIN_LOOKBACK:
            raise ValueError("z_lookback must be at least 2")
        if not math.isfinite(self.entry_z) or not math.isfinite(self.exit_z):
            raise ValueError("entry_z and exit_z must be finite")
        if self.entry_z >= self.exit_z:
            raise ValueError("entry_z must be strictly less than exit_z")
        if self.max_positions < 1:
            raise ValueError("max_positions must be at least 1")
        if not math.isfinite(self.slot_weight) or not 0.0 < self.slot_weight <= FULL_WEIGHT:
            raise ValueError("slot_weight must be in (0.0, 1.0]")
        if self.beta_lookback < MIN_LOOKBACK:
            raise ValueError("beta_lookback must be at least 2")
        if not math.isfinite(self.beta_min) or not math.isfinite(self.beta_max):
            raise ValueError("beta_min and beta_max must be finite")
        if self.beta_min <= 0.0 or self.beta_min > self.beta_max:
            raise ValueError("beta bounds must satisfy 0 < beta_min <= beta_max")

    def _validate_execution_params(self) -> None:
        """리밸런싱·자본금·거래비용 파라미터 범위를 검증한다."""
        if self.rebalance_days < 1:
            raise ValueError("rebalance_days must be at least 1")
        if (
            not math.isfinite(self.etf_no_trade_band)
            or not 0.0 <= self.etf_no_trade_band <= FULL_WEIGHT
        ):
            raise ValueError("etf_no_trade_band must be in [0.0, 1.0]")
        if self.capital <= 0:
            raise ValueError("capital must be positive")
        if not math.isfinite(self.commission_rate) or self.commission_rate < 0.0:
            raise ValueError("commission_rate must be non-negative")
        if not math.isfinite(self.slippage_rate) or self.slippage_rate < 0.0:
            raise ValueError("slippage_rate must be non-negative")
        if not math.isfinite(self.cost_multiplier) or self.cost_multiplier <= 0.0:
            raise ValueError("cost_multiplier must be positive")


@dataclass(slots=True)
class _Holding:
    """보유 포지션의 내부 가변 상태."""

    code: str
    entry_date: date
    entry_price: int
    quantity: int
    last_valid_close: int


@dataclass(frozen=True, slots=True)
class _BuyOrder:
    """체결 전 검증을 통과한 매수 주문."""

    code: str
    quantity: int
    raw_open: int
    buy_price: int
    is_etf: bool


@dataclass(frozen=True, slots=True)
class _SellOrder:
    """매도 주문 파라미터."""

    code: str
    quantity: int
    raw_price: int
    exec_day: date
    is_etf: bool


@dataclass(frozen=True, slots=True)
class _PendingRebalance:
    """``D``일 종가 신호에서 생성되어 ``D+1``일 시가에 집행될 목표 비중."""

    target_weights: dict[str, float]
    signal_day: date


@dataclass(frozen=True, slots=True)
class _ExecContext:
    """체결 루프에서 공유하는 가격 캐시·ETF 집합·엔진 설정."""

    open_map: Mapping[str, Mapping[date, int]]
    close_map: Mapping[str, Mapping[date, int]]
    etf_codes: frozenset[str]
    config: H008EngineConfig


@dataclass(slots=True)
class _SimState:
    """백테스트 진행 중 갱신되는 현금·포지션·거래·진단 상태."""

    cash: int
    fees: int = 0
    holdings: dict[str, _Holding] = field(default_factory=dict)
    pending_sells: set[str] = field(default_factory=set)
    pending_rebalance: _PendingRebalance | None = None
    trades: list[TradeRecord] = field(default_factory=list)
    diagnostics: dict[str, int] = field(
        default_factory=lambda: {
            "rebalance_count": 0,
            "skipped_limit_up": 0,
            "skipped_halted": 0,
            "stock_trades": 0,
            "etf_trades": 0,
        }
    )


def _resolve_col(df: pd.DataFrame, col: str) -> str | None:
    """대소문자 무관 가격 컬럼명을 조회한다."""
    if col in df.columns:
        return col
    cap = col.capitalize()
    return cap if cap in df.columns else None


def _extract_valid_closes(frame: pd.DataFrame | None, as_of: date) -> pd.Series:
    """기준일 이하 유효 양수 종가 시계열을 엄격 인과적으로 추출한다."""
    if frame is None or frame.empty:
        return pd.Series(dtype=float)
    norm = normalize_datetime_frame_index(frame)
    close_col = _resolve_col(norm, "close")
    if close_col is None:
        return pd.Series(dtype=float)
    sliced = norm.loc[norm.index <= pd.Timestamp(as_of)]
    if sliced.empty:
        return pd.Series(dtype=float)
    closes = pd.to_numeric(sliced[close_col], errors="coerce").dropna()
    valid = closes[np.isfinite(closes) & (closes > 0.0)].astype(float)
    return valid.sort_index()


def compute_pair_dislocation_zscores(
    stock_prices: Mapping[str, pd.DataFrame],
    as_of: date,
    pairs: Sequence[tuple[str, str]],
    z_lookback: int,
) -> dict[str, float]:
    """보통주-우선주 로그가격비율의 롤링 괴리 Z-score를 기준일 이하로 인과 산출한다."""
    if z_lookback < MIN_LOOKBACK:
        raise ValueError("z_lookback must be at least 2")

    zscores: dict[str, float] = {}
    for common, pref in pairs:
        common_closes = _extract_valid_closes(stock_prices.get(common), as_of)
        pref_closes = _extract_valid_closes(stock_prices.get(pref), as_of)
        if common_closes.empty or pref_closes.empty:
            continue

        aligned_idx = common_closes.index.intersection(pref_closes.index).sort_values()
        if len(aligned_idx) < z_lookback:
            continue

        tail_idx = aligned_idx[-z_lookback:]
        c_vals = common_closes.loc[tail_idx].to_numpy(dtype=float)
        p_vals = pref_closes.loc[tail_idx].to_numpy(dtype=float)
        window = np.log(p_vals / c_vals)
        std = float(np.std(window, ddof=1))
        if not math.isfinite(std) or std <= MIN_Z_STD:
            continue

        mean = float(np.mean(window))
        z_val = float((window[-1] - mean) / std)
        if math.isfinite(z_val):
            zscores[pref] = z_val

    return zscores


def compute_rolling_market_beta(  # noqa: PLR0913, PLR0917
    asset_df: pd.DataFrame,
    benchmark_df: pd.DataFrame,
    as_of: date,
    beta_lookback: int,
    beta_min: float,
    beta_max: float,
) -> float:
    """벤치마크 대비 자산의 롤링 시장 베타를 기준일 이하로 인과 추정·클리핑한다."""
    fallback = float(np.clip(1.0, beta_min, beta_max))
    if beta_lookback < MIN_LOOKBACK:
        return fallback

    asset_closes = _extract_valid_closes(asset_df, as_of)
    bench_closes = _extract_valid_closes(benchmark_df, as_of)
    aligned_idx = asset_closes.index.intersection(bench_closes.index).sort_values()
    if len(aligned_idx) < MIN_LOOKBACK + 1:
        return fallback

    asset_ret = asset_closes.loc[aligned_idx].pct_change().dropna()
    bench_ret = bench_closes.loc[aligned_idx].pct_change().dropna()
    ret_idx = asset_ret.index.intersection(bench_ret.index).sort_values()
    tail_idx = ret_idx[-beta_lookback:]

    min_obs = max(MIN_LOOKBACK, beta_lookback // 2)
    r_a = asset_ret.loc[tail_idx].to_numpy(dtype=float)
    r_b = bench_ret.loc[tail_idx].to_numpy(dtype=float)
    finite_mask = np.isfinite(r_a) & np.isfinite(r_b)
    r_a = r_a[finite_mask]
    r_b = r_b[finite_mask]
    if len(r_a) < min_obs:
        return fallback

    var_b = float(np.var(r_b, ddof=1))
    cov_ab = float(np.cov(r_a, r_b, ddof=1)[0, 1]) if var_b > MIN_BENCH_VAR else math.nan
    if not math.isfinite(var_b) or var_b <= MIN_BENCH_VAR or not math.isfinite(cov_ab):
        return fallback

    return float(np.clip(cov_ab / var_b, beta_min, beta_max))


def select_h008_target_weights(  # noqa: PLR0913, PLR0917
    zscores: Mapping[str, float],
    held_prefs: set[str],
    stock_prices: Mapping[str, pd.DataFrame],
    benchmark_df: pd.DataFrame,
    as_of: date,
    config: H008EngineConfig,
) -> dict[str, float]:
    """히스테리시스 괴리 선별·롤링 베타중립 헤지·무레버리지 정규화로 목표 비중을 산출한다."""
    all_prefs = [pref for _, pref in config.pairs]
    qualifying: list[str] = []

    for pref in sorted(held_prefs):
        z_val = zscores.get(pref)
        if z_val is None or not math.isfinite(z_val) or z_val < config.exit_z:
            # 거래정지·결측으로 Z-score가 누락된 보유 종목은 패닉 청산을 방지하기 위해 유지한다.
            qualifying.append(pref)

    for pref in all_prefs:
        if pref in held_prefs:
            continue
        z_val = zscores.get(pref)
        if z_val is not None and math.isfinite(z_val) and z_val <= config.entry_z:
            qualifying.append(pref)

    qualifying.sort(key=lambda code: (zscores.get(code, 0.0), code))
    active_prefs = qualifying[: config.max_positions]
    exited_prefs = held_prefs - set(active_prefs)

    weights: dict[str, float] = dict.fromkeys(sorted(exited_prefs), 0.0)
    if not active_prefs:
        weights[config.inverse_etf] = 0.0
        weights[config.cash_etf] = FULL_WEIGHT
        return weights

    w_eq: dict[str, float] = dict.fromkeys(active_prefs, config.slot_weight)
    if config.enable_inverse_hedge:
        default_beta = float(np.clip(1.0, config.beta_min, config.beta_max))
        w_inv = 0.0
        for pref in active_prefs:
            asset_df = stock_prices.get(pref)
            beta_p = (
                compute_rolling_market_beta(
                    asset_df,
                    benchmark_df,
                    as_of,
                    config.beta_lookback,
                    config.beta_min,
                    config.beta_max,
                )
                if asset_df is not None
                else default_beta
            )
            w_inv += w_eq[pref] * beta_p
    else:
        w_inv = 0.0

    gross = sum(w_eq.values()) + w_inv
    if gross > FULL_WEIGHT:
        scale = FULL_WEIGHT / gross
        w_eq = {pref: w * scale for pref, w in w_eq.items()}
        w_inv *= scale

    w_cash = max(0.0, FULL_WEIGHT - sum(w_eq.values()) - w_inv)
    weights.update(w_eq)
    weights[config.inverse_etf] = w_inv
    weights[config.cash_etf] = w_cash
    return weights


def _build_int_price_cache(
    frames: Mapping[str, pd.DataFrame],
) -> tuple[dict[str, dict[date, int]], dict[str, dict[date, int]]]:
    """각 종목의 일별 유효 양수 시가·종가를 정수 딕셔너리로 캐싱한다."""
    open_map: dict[str, dict[date, int]] = {}
    close_map: dict[str, dict[date, int]] = {}
    for code, frame in frames.items():
        if frame.empty:
            open_map[code] = {}
            close_map[code] = {}
            continue
        open_col = _resolve_col(frame, "open")
        close_col = _resolve_col(frame, "close")
        opens: dict[date, int] = {}
        closes: dict[date, int] = {}
        for ts, row in frame.iterrows():
            day = pd.Timestamp(ts).date()
            if open_col is not None:
                o_val = float(pd.to_numeric(row[open_col], errors="coerce"))
                if math.isfinite(o_val) and o_val > 0.0:
                    opens[day] = round(o_val)
            if close_col is not None:
                c_val = float(pd.to_numeric(row[close_col], errors="coerce"))
                if math.isfinite(c_val) and c_val > 0.0:
                    closes[day] = round(c_val)
        open_map[code] = opens
        close_map[code] = closes
    return open_map, close_map


def _cost_model_for(exec_day: date, *, is_etf: bool, config: H008EngineConfig) -> CostModel:
    """자산 유형(ETF/개별주)과 체결 연도에 맞는 거래비용·법정 매도세 모델을 생성한다."""
    return CostModel(
        commission_rate=config.commission_rate * config.cost_multiplier,
        tax_rate_sell=get_sell_tax_rate(exec_day.year, is_etf=is_etf),
        slippage_rate=config.slippage_rate * config.cost_multiplier,
    )


def _buy_exec_price(raw_price: int, cost: CostModel) -> int:
    """매수 수수료·슬리피지를 반영한 체결 단가를 반환한다."""
    return max(raw_price, cost.buy_cost(raw_price))


def _sell_exec_price(raw_price: int, cost: CostModel) -> int:
    """매도 수수료·슬리피지·거래세를 반영한 체결 단가를 반환한다."""
    return max(1, min(raw_price, cost.sell_cost(raw_price)))


def _execute_sell(state: _SimState, order: _SellOrder, config: H008EngineConfig) -> None:
    """보유 포지션의 전부 또는 일부를 매도하고 세금·수수료·거래 기록을 갱신한다."""
    holding = state.holdings.get(order.code)
    if holding is None or order.quantity <= 0:
        return
    sell_qty = min(order.quantity, holding.quantity)
    cost = _cost_model_for(order.exec_day, is_etf=order.is_etf, config=config)
    sell_price = _sell_exec_price(order.raw_price, cost)
    state.cash += sell_price * sell_qty
    state.fees += (order.raw_price - sell_price) * sell_qty
    profit_krw = (sell_price - holding.entry_price) * sell_qty
    return_pct = (
        round((sell_price / holding.entry_price - 1.0) * 100.0, 2)
        if holding.entry_price > 0
        else 0.0
    )
    state.trades.append(
        TradeRecord(
            code=order.code,
            entry_date=holding.entry_date,
            exit_date=order.exec_day,
            entry_price=holding.entry_price,
            exit_price=sell_price,
            exit_reason=ExitReason.TREND_EXHAUST,
            return_pct=return_pct,
            profit_krw=profit_krw,
        )
    )
    state.diagnostics["etf_trades" if order.is_etf else "stock_trades"] += 1

    remaining = holding.quantity - sell_qty
    if remaining <= 0:
        del state.holdings[order.code]
    else:
        holding.quantity = remaining


def _execute_buy(state: _SimState, order: _BuyOrder, exec_day: date) -> None:
    """정수 주수 매수를 집행하고 신규 진입 또는 평균단가 가산 보유 상태를 갱신한다."""
    if order.quantity <= 0:
        return
    state.cash -= order.buy_price * order.quantity
    state.fees += (order.buy_price - order.raw_open) * order.quantity
    existing = state.holdings.get(order.code)
    if existing is None:
        state.holdings[order.code] = _Holding(
            code=order.code,
            entry_date=exec_day,
            entry_price=order.buy_price,
            quantity=order.quantity,
            last_valid_close=order.raw_open,
        )
    else:
        total_qty = existing.quantity + order.quantity
        weighted_cost = existing.entry_price * existing.quantity + order.buy_price * order.quantity
        existing.entry_price = round(weighted_cost / total_qty)
        existing.quantity = total_qty
        existing.last_valid_close = order.raw_open
    state.diagnostics["etf_trades" if order.is_etf else "stock_trades"] += 1


def _open_equity_value(
    state: _SimState,
    open_map: Mapping[str, Mapping[date, int]],
    exec_day: date,
) -> float:
    """체결일 시가(결측 시 직전 유효 종가) 기준 포트폴리오 평가액을 계산한다."""
    pos_val = 0
    for code, holding in state.holdings.items():
        px = open_map.get(code, {}).get(exec_day, holding.last_valid_close)
        pos_val += holding.quantity * px
    return float(state.cash + pos_val)


def _last_close_up_to(close_series_map: Mapping[date, int], as_of: date) -> int | None:
    """기준일 이하 가장 최근 유효 종가를 조회한다."""
    if as_of in close_series_map:
        return close_series_map[as_of]
    prior_days = [d for d in close_series_map if d <= as_of]
    if not prior_days:
        return None
    return close_series_map[max(prior_days)]


def _process_pending_sells(state: _SimState, ctx: _ExecContext, exec_day: date) -> None:
    """대기 매도 주문을 시가에 우선 체결하며, 거래정지·결측 종목은 다음 거래일로 이연한다."""
    for code in sorted(state.pending_sells):
        holding = state.holdings.get(code)
        if holding is None:
            state.pending_sells.discard(code)
            continue
        raw_open = ctx.open_map.get(code, {}).get(exec_day)
        if raw_open is None:
            state.diagnostics["skipped_halted"] += 1
            continue
        _execute_sell(
            state,
            _SellOrder(
                code=code,
                quantity=holding.quantity,
                raw_price=raw_open,
                exec_day=exec_day,
                is_etf=(code in ctx.etf_codes),
            ),
            ctx.config,
        )
        state.pending_sells.discard(code)


def _plan_stock_buys(
    state: _SimState,
    pending: _PendingRebalance,
    exec_day: date,
    open_equity: float,
    ctx: _ExecContext,
) -> list[_BuyOrder]:
    """신규 진입 우선주의 거래정지·시가 상한가를 점검해 매수 계획을 수립한다."""
    planned: list[_BuyOrder] = []
    stock_cost = _cost_model_for(exec_day, is_etf=False, config=ctx.config)
    for code in sorted(pending.target_weights):
        if code in ctx.etf_codes or code in state.holdings:
            continue
        target_w = pending.target_weights[code]
        if target_w <= 0.0:
            continue
        raw_open = ctx.open_map.get(code, {}).get(exec_day)
        if raw_open is None:
            state.diagnostics["skipped_halted"] += 1
            continue
        prev_close = _last_close_up_to(ctx.close_map.get(code, {}), pending.signal_day)
        if prev_close is not None and is_open_limit_up(
            pd.Series({"open": float(raw_open)}),
            float(prev_close),
        ):
            state.diagnostics["skipped_limit_up"] += 1
            continue
        buy_price = _buy_exec_price(raw_open, stock_cost)
        qty = int((target_w * open_equity) // buy_price)
        if qty > 0:
            planned.append(
                _BuyOrder(
                    code=code,
                    quantity=qty,
                    raw_open=raw_open,
                    buy_price=buy_price,
                    is_etf=False,
                )
            )
    return planned


def _prepare_inverse_adjustment(
    state: _SimState,
    inv_target_w: float,
    exec_day: date,
    open_equity: float,
    ctx: _ExecContext,
) -> _BuyOrder | None:
    """인버스 ETF 전량청산·축소를 선행 집행하고, 확대가 필요하면 매수 계획을 반환한다."""
    inv_code = ctx.config.inverse_etf
    inv_open = ctx.open_map.get(inv_code, {}).get(exec_day)
    inv_holding = state.holdings.get(inv_code)
    inv_cur_w = (
        (inv_holding.quantity * (inv_open or inv_holding.last_valid_close)) / open_equity
        if inv_holding is not None
        else 0.0
    )

    if inv_target_w == 0.0 and inv_holding is not None:
        if inv_open is None:
            state.diagnostics["skipped_halted"] += 1
            state.pending_sells.add(inv_code)
        else:
            _execute_sell(
                state,
                _SellOrder(inv_code, inv_holding.quantity, inv_open, exec_day, is_etf=True),
                ctx.config,
            )
        return None

    if abs(inv_target_w - inv_cur_w) < ctx.config.etf_no_trade_band:
        return None
    if inv_open is None:
        state.diagnostics["skipped_halted"] += 1
        return None

    if inv_target_w < inv_cur_w and inv_holding is not None:
        target_qty = int((inv_target_w * open_equity) // inv_open)
        sell_qty = max(0, inv_holding.quantity - target_qty)
        if sell_qty > 0:
            _execute_sell(
                state,
                _SellOrder(inv_code, sell_qty, inv_open, exec_day, is_etf=True),
                ctx.config,
            )
        return None

    if inv_target_w > inv_cur_w:
        inv_cost = _cost_model_for(exec_day, is_etf=True, config=ctx.config)
        inv_buy_price = _buy_exec_price(inv_open, inv_cost)
        cur_qty = inv_holding.quantity if inv_holding is not None else 0
        target_qty = int((inv_target_w * open_equity) // inv_buy_price)
        add_qty = max(0, target_qty - cur_qty)
        if add_qty > 0:
            return _BuyOrder(inv_code, add_qty, inv_open, inv_buy_price, is_etf=True)
    return None


def _fund_from_cash_etf(
    state: _SimState,
    total_buy_needed: int,
    exec_day: date,
    ctx: _ExecContext,
) -> None:
    """매수 재원이 부족할 때 130730(ETF 매도세 0%)을 필요 수량만큼 매도해 현금을 조달한다."""
    cash_code = ctx.config.cash_etf
    cash_holding = state.holdings.get(cash_code)
    if total_buy_needed <= state.cash or cash_holding is None:
        return
    cash_open = ctx.open_map.get(cash_code, {}).get(exec_day)
    if cash_open is None:
        state.diagnostics["skipped_halted"] += 1
        return
    cash_cost = _cost_model_for(exec_day, is_etf=True, config=ctx.config)
    cash_sell_price = _sell_exec_price(cash_open, cash_cost)
    shortfall = total_buy_needed - state.cash
    sell_qty = min(cash_holding.quantity, math.ceil(shortfall / cash_sell_price))
    if sell_qty > 0:
        _execute_sell(
            state,
            _SellOrder(cash_code, sell_qty, cash_open, exec_day, is_etf=True),
            ctx.config,
        )


def _sweep_residual_cash(
    state: _SimState,
    exec_day: date,
    open_equity: float,
    ctx: _ExecContext,
) -> None:
    """잔여 현금 비중이 무거래 밴드 이상이면 130730 단기자금 ETF로 스윕한다."""
    cash_code = ctx.config.cash_etf
    cash_open = ctx.open_map.get(cash_code, {}).get(exec_day)
    if cash_open is None or open_equity <= 0.0:
        return
    if state.cash / open_equity < ctx.config.etf_no_trade_band:
        return
    cash_cost = _cost_model_for(exec_day, is_etf=True, config=ctx.config)
    cash_buy_price = _buy_exec_price(cash_open, cash_cost)
    sweep_qty = state.cash // cash_buy_price
    if sweep_qty > 0:
        _execute_buy(
            state,
            _BuyOrder(cash_code, sweep_qty, cash_open, cash_buy_price, is_etf=True),
            exec_day,
        )


def _execute_rebalance_open(state: _SimState, ctx: _ExecContext, exec_day: date) -> None:
    """``D+1`` 시가에 매도 -> 조달 -> 주식·인버스 매수 -> 단기자금 스윕 순으로 집행한다."""
    # 1. 대기 매도(이연 매도 포함) 최우선 체결
    _process_pending_sells(state, ctx, exec_day)

    pending = state.pending_rebalance
    if pending is None:
        return
    state.pending_rebalance = None

    open_equity = _open_equity_value(state, ctx.open_map, exec_day)
    if open_equity <= 0.0:
        return

    inv_target_w = pending.target_weights.get(ctx.config.inverse_etf, 0.0)
    inv_buy = _prepare_inverse_adjustment(state, inv_target_w, exec_day, open_equity, ctx)
    planned_stocks = _plan_stock_buys(state, pending, exec_day, open_equity, ctx)

    # 2. 매수 재원 부족 시 130730(매도세 0%) 매도 조달
    inv_cash_needed = inv_buy.quantity * inv_buy.buy_price if inv_buy is not None else 0
    total_buy_needed = sum(b.quantity * b.buy_price for b in planned_stocks) + inv_cash_needed
    _fund_from_cash_etf(state, total_buy_needed, exec_day, ctx)

    # 3. 개별주(우선주) 매수 체결
    for order in planned_stocks:
        affordable = min(order.quantity, state.cash // order.buy_price)
        if affordable > 0:
            _execute_buy(
                state,
                _BuyOrder(order.code, affordable, order.raw_open, order.buy_price, is_etf=False),
                exec_day,
            )

    # 4. 인버스 ETF 매수 체결
    if inv_buy is not None:
        affordable_inv = min(inv_buy.quantity, state.cash // inv_buy.buy_price)
        if affordable_inv > 0:
            _execute_buy(
                state,
                _BuyOrder(
                    inv_buy.code,
                    affordable_inv,
                    inv_buy.raw_open,
                    inv_buy.buy_price,
                    is_etf=True,
                ),
                exec_day,
            )

    # 5. 잔여 현금 130730 스윕
    _sweep_residual_cash(state, exec_day, open_equity, ctx)


def _mark_to_market(
    state: _SimState,
    close_map: Mapping[str, Mapping[date, int]],
    day: date,
) -> int:
    """당일 종가(결측·정지 시 직전 유효 종가) 기준으로 보유 자산 평가액을 산출한다."""
    total = 0
    for code, holding in state.holdings.items():
        close_px = close_map.get(code, {}).get(day)
        if close_px is not None:
            holding.last_valid_close = close_px
        total += holding.quantity * holding.last_valid_close
    return total


def run_h008_backtest(  # noqa: PLR0913, PLR0917
    stock_prices: Mapping[str, pd.DataFrame],
    inverse_df: pd.DataFrame,
    cash_df: pd.DataFrame,
    benchmark_df: pd.DataFrame,
    days: Sequence[date],
    config: H008EngineConfig | None = None,
    *,
    zscores_by_day: Mapping[date, Mapping[str, float]] | None = None,
) -> BacktestOutput:
    """H-008 괴리 롱 + 114800 베타헤지 + 130730 스윕 전략을 시뮬레이션한다."""
    cfg = config or H008EngineConfig()
    sorted_days = sorted(days)
    if not sorted_days:
        return empty_output(cfg.capital)

    norm_stocks: dict[str, pd.DataFrame] = {
        code: normalize_datetime_frame_index(df) for code, df in stock_prices.items()
    }
    norm_inverse = normalize_datetime_frame_index(inverse_df)
    norm_cash = normalize_datetime_frame_index(cash_df)
    norm_benchmark = normalize_datetime_frame_index(benchmark_df)

    all_frames: dict[str, pd.DataFrame] = dict(norm_stocks)
    all_frames[cfg.inverse_etf] = norm_inverse
    all_frames[cfg.cash_etf] = norm_cash

    open_map, close_map = _build_int_price_cache(all_frames)
    etf_codes = frozenset({cfg.inverse_etf, cfg.cash_etf})
    ctx = _ExecContext(open_map=open_map, close_map=close_map, etf_codes=etf_codes, config=cfg)
    state = _SimState(cash=cfg.capital)

    equity: list[float] = []
    invested: list[float] = []

    for day_idx, day in enumerate(sorted_days):
        if day_idx > 0 and (state.pending_sells or state.pending_rebalance is not None):
            _execute_rebalance_open(state, ctx, day)

        pos_val = _mark_to_market(state, close_map, day)
        equity.append(float(state.cash + pos_val))
        invested.append(float(pos_val))

        is_rebalance_day = day_idx % cfg.rebalance_days == 0
        if is_rebalance_day and day_idx < len(sorted_days) - 1:
            state.diagnostics["rebalance_count"] += 1
            if zscores_by_day is not None:
                zscores = dict(zscores_by_day.get(day, {}))
            else:
                zscores = compute_pair_dislocation_zscores(
                    norm_stocks,
                    day,
                    cfg.pairs,
                    cfg.z_lookback,
                )
            held_prefs = {
                code
                for code in state.holdings
                if code not in etf_codes and code not in state.pending_sells
            }
            targets = select_h008_target_weights(
                zscores,
                held_prefs,
                norm_stocks,
                norm_benchmark,
                day,
                cfg,
            )
            for code in held_prefs:
                if targets.get(code, 0.0) <= 0.0:
                    state.pending_sells.add(code)
            state.pending_rebalance = _PendingRebalance(
                target_weights=targets,
                signal_day=day,
            )

    # 최종 거래일 종가 전량 청산 (개별주 법정 매도세 / ETF 0% 세율 동일 적용)
    last_day = sorted_days[-1]
    for code in tuple(sorted(state.holdings)):
        holding = state.holdings[code]
        close_px = close_map.get(code, {}).get(last_day, holding.last_valid_close)
        _execute_sell(
            state,
            _SellOrder(
                code=code,
                quantity=holding.quantity,
                raw_price=close_px,
                exec_day=last_day,
                is_etf=(code in etf_codes),
            ),
            cfg,
        )
    equity[-1] = float(state.cash)
    invested[-1] = 0.0

    summary = compute_summary(
        equity,
        state.trades,
        sorted_days,
        cfg.capital,
        total_fees=state.fees,
    )
    return BacktestOutput(
        summary=summary,
        equity_curve=build_equity_curve(sorted_days, equity),
        trades=state.trades,
        invested=tuple(invested),
        diagnostics=state.diagnostics,
    )
