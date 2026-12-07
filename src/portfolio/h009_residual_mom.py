"""H-009 PIT_MCap Top-150 분기 CAPM 잔차 모멘텀 + 레짐 조건부 114800 베타헤지 + 130730 스윕 엔진."""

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
from src.portfolio.h007_canary_riskparity import waterfill_capped_weights
from src.rule_engine.exit import ExitReason

DEFAULT_INVERSE_ETF = "114800"
DEFAULT_CASH_ETF = "130730"
DEFAULT_BENCHMARK_ETF = "102110"
DEFAULT_TOP_N_MCAP = 150
DEFAULT_MIN_ADTV20_KRW = 2_000_000_000.0
DEFAULT_REG_LOOKBACK = 252
DEFAULT_SKIP_DAYS = 21
DEFAULT_MIN_REG_DAYS = 200
DEFAULT_TOP_K = 15
DEFAULT_BUFFER_RANK = 25
DEFAULT_EQUITY_BUDGET = 0.60
DEFAULT_MAX_STOCK_WEIGHT = 0.08
DEFAULT_VOL_LOOKBACK = 60
DEFAULT_VOL_FLOOR = 0.05
DEFAULT_STOCK_REBALANCE_DAYS = 60
DEFAULT_HEDGE_REBALANCE_DAYS = 20
DEFAULT_REGIME_MA_DAYS = 120
DEFAULT_BETA_LOOKBACK = 60
DEFAULT_BETA_MIN = 0.30
DEFAULT_BETA_MAX = 1.80
DEFAULT_ETF_NO_TRADE_BAND = 0.05
DEFAULT_CAPITAL = 50_000_000
DEFAULT_COMMISSION_RATE = 0.00015
DEFAULT_SLIPPAGE_RATE = 0.002

TRADING_DAYS_PER_YEAR = 252.0
ADTV_LOOKBACK = 20
MIN_VOL_RETURNS = 20
FALLBACK_ANNUAL_VOL = 0.30
MIN_LOOKBACK = 2
MIN_BENCH_VAR = 1e-12
MIN_RESID_STD = 1e-8
FULL_WEIGHT = 1.0


@dataclass(frozen=True, slots=True)
class H009EngineConfig:
    """H-009 분기 잔차 모멘텀 + 레짐 조건부 인버스 헤지 백테스트 엔진 설정."""

    inverse_etf: str = DEFAULT_INVERSE_ETF
    cash_etf: str = DEFAULT_CASH_ETF
    benchmark_etf: str = DEFAULT_BENCHMARK_ETF
    top_n_mcap: int = DEFAULT_TOP_N_MCAP
    min_adtv20_krw: float = DEFAULT_MIN_ADTV20_KRW
    reg_lookback: int = DEFAULT_REG_LOOKBACK
    skip_days: int = DEFAULT_SKIP_DAYS
    min_reg_days: int = DEFAULT_MIN_REG_DAYS
    top_k: int = DEFAULT_TOP_K
    buffer_rank: int = DEFAULT_BUFFER_RANK
    equity_budget: float = DEFAULT_EQUITY_BUDGET
    max_stock_weight: float = DEFAULT_MAX_STOCK_WEIGHT
    vol_lookback: int = DEFAULT_VOL_LOOKBACK
    vol_floor: float = DEFAULT_VOL_FLOOR
    stock_rebalance_days: int = DEFAULT_STOCK_REBALANCE_DAYS
    hedge_rebalance_days: int = DEFAULT_HEDGE_REBALANCE_DAYS
    regime_ma_days: int = DEFAULT_REGIME_MA_DAYS
    beta_lookback: int = DEFAULT_BETA_LOOKBACK
    beta_min: float = DEFAULT_BETA_MIN
    beta_max: float = DEFAULT_BETA_MAX
    etf_no_trade_band: float = DEFAULT_ETF_NO_TRADE_BAND
    capital: int = DEFAULT_CAPITAL
    commission_rate: float = DEFAULT_COMMISSION_RATE
    slippage_rate: float = DEFAULT_SLIPPAGE_RATE
    cost_multiplier: float = 1.0
    enable_bear_hedge: bool = True

    def __post_init__(self) -> None:
        self._validate_universe()
        self._validate_signal_params()
        self._validate_portfolio_params()
        self._validate_execution_params()

    def _validate_universe(self) -> None:
        """ETF 식별자 및 시가총액·유동성 필터 파라미터를 검증한다."""
        if not self.inverse_etf or not self.cash_etf or not self.benchmark_etf:
            raise ValueError("ETF tickers must be non-empty")
        if self.inverse_etf == self.cash_etf:
            raise ValueError("inverse_etf and cash_etf must be distinct")
        if self.top_n_mcap < 1:
            raise ValueError("top_n_mcap must be at least 1")
        if not math.isfinite(self.min_adtv20_krw) or self.min_adtv20_krw < 0.0:
            raise ValueError("min_adtv20_krw must be finite and non-negative")

    def _validate_signal_params(self) -> None:
        """CAPM 잔차 회귀·레짐·베타 추정 파라미터를 검증한다."""
        if self.reg_lookback < MIN_LOOKBACK:
            raise ValueError("reg_lookback must be at least 2")
        if self.skip_days < 0:
            raise ValueError("skip_days must be non-negative")
        if self.min_reg_days < MIN_LOOKBACK or self.min_reg_days > self.reg_lookback:
            raise ValueError("min_reg_days must be in [2, reg_lookback]")
        if self.min_reg_days <= self.skip_days + 1:
            raise ValueError("min_reg_days must be greater than skip_days + 1")
        if self.regime_ma_days < 1:
            raise ValueError("regime_ma_days must be at least 1")
        if self.beta_lookback < MIN_LOOKBACK:
            raise ValueError("beta_lookback must be at least 2")
        if not math.isfinite(self.beta_min) or not math.isfinite(self.beta_max):
            raise ValueError("beta_min and beta_max must be finite")
        if self.beta_min <= 0.0 or self.beta_min > self.beta_max:
            raise ValueError("beta bounds must satisfy 0 < beta_min <= beta_max")

    def _validate_portfolio_params(self) -> None:
        """종목 수·버퍼·주식 예산·변동성 가중 파라미터를 검증한다."""
        if self.top_k < 1:
            raise ValueError("top_k must be at least 1")
        if self.buffer_rank < self.top_k:
            raise ValueError("buffer_rank must be greater than or equal to top_k")
        if not math.isfinite(self.equity_budget) or not 0.0 < self.equity_budget <= FULL_WEIGHT:
            raise ValueError("equity_budget must be in (0.0, 1.0]")
        if (
            not math.isfinite(self.max_stock_weight)
            or not 0.0 < self.max_stock_weight <= FULL_WEIGHT
        ):
            raise ValueError("max_stock_weight must be in (0.0, 1.0]")
        if self.vol_lookback < MIN_LOOKBACK:
            raise ValueError("vol_lookback must be at least 2")
        if not math.isfinite(self.vol_floor) or self.vol_floor <= 0.0:
            raise ValueError("vol_floor must be finite and positive")

    def _validate_execution_params(self) -> None:
        """리밸런싱 주기·자본금·거래비용 파라미터를 검증한다."""
        if self.stock_rebalance_days < 1:
            raise ValueError("stock_rebalance_days must be at least 1")
        if self.hedge_rebalance_days < 1:
            raise ValueError("hedge_rebalance_days must be at least 1")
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
    rebalance_stocks: bool


@dataclass(frozen=True, slots=True)
class _ExecContext:
    """체결 루프에서 공유하는 가격 캐시·ETF 집합·엔진 설정."""

    open_map: Mapping[str, Mapping[date, int]]
    close_map: Mapping[str, Mapping[date, int]]
    etf_codes: frozenset[str]
    config: H009EngineConfig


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
            "stock_rebalance_count": 0,
            "hedge_rebalance_count": 0,
            "bear_regime_checks": 0,
            "skipped_limit_up": 0,
            "skipped_halted": 0,
            "stock_trades": 0,
            "etf_trades": 0,
        }
    )


def _resolve_col(df: pd.DataFrame, col: str) -> str | None:
    """대소문자 무관 가격·거래량 컬럼명을 조회한다."""
    if col in df.columns:
        return col
    cap = col.capitalize()
    return cap if cap in df.columns else None


def _ensure_normalized(frame: pd.DataFrame) -> pd.DataFrame:
    """이미 정규화된 DatetimeIndex 프레임은 재복사 없이 반환하고, 미정규화 프레임만 정규화한다."""
    idx = frame.index
    if (
        isinstance(idx, pd.DatetimeIndex)
        and idx.tz is None
        and idx.is_monotonic_increasing
        and not idx.has_duplicates
        and idx.is_normalized
    ):
        return frame
    return normalize_datetime_frame_index(frame)


def build_normalized_price_cache(
    frames: Mapping[str, pd.DataFrame],
) -> dict[str, pd.DataFrame]:
    """가격 DataFrame 맵을 백테스트 진입 시 1회 일괄 정규화해 캐싱한다."""
    return {code: _ensure_normalized(df) for code, df in frames.items()}


def _slice_up_to(frame: pd.DataFrame | None, as_of: date) -> pd.DataFrame:
    """기준일 이하 구간을 O(log N) 이진 탐색으로 엄격 인과 절단한다."""
    if frame is None or frame.empty:
        return pd.DataFrame()
    norm = _ensure_normalized(frame)
    if norm.empty:
        return norm
    end_pos = int(norm.index.searchsorted(pd.Timestamp(as_of), side="right"))
    return norm.iloc[:end_pos]


def _extract_valid_closes(frame: pd.DataFrame | None, as_of: date) -> pd.Series:
    """기준일 이하 유효 양수 종가 시계열을 엄격 인과적으로 추출한다."""
    sliced = _slice_up_to(frame, as_of)
    if sliced.empty:
        return pd.Series(dtype=float)
    close_col = _resolve_col(sliced, "close")
    if close_col is None:
        return pd.Series(dtype=float)
    closes = pd.to_numeric(sliced[close_col], errors="coerce")
    vals = closes.to_numpy(dtype=float)
    mask = np.isfinite(vals) & (vals > 0.0)
    if not bool(mask.any()):
        return pd.Series(dtype=float)
    return pd.Series(vals[mask], index=sliced.index[mask], dtype=float)


def _passes_adtv20_filter(
    frame: pd.DataFrame | None,
    as_of: date,
    min_adtv20_krw: float,
) -> bool:
    """기준일 당일 유효 활성 바 존재 및 최근 20바 평균 거래대금(ADTV20) 필터를 검증한다."""
    sliced = _slice_up_to(frame, as_of)
    if sliced.empty:
        return False
    # 상장폐지·합병·당일 거래정지 종목 이월 스코어링 방지를 위해 as_of 당일 유효 바를 요구한다.
    if pd.Timestamp(sliced.index[-1]).date() != as_of:
        return False
    open_col = _resolve_col(sliced, "open")
    close_col = _resolve_col(sliced, "close")
    vol_col = _resolve_col(sliced, "volume")
    if open_col is None or close_col is None or vol_col is None:
        return False

    opens = pd.to_numeric(sliced[open_col], errors="coerce").to_numpy(dtype=float)
    closes = pd.to_numeric(sliced[close_col], errors="coerce").to_numpy(dtype=float)
    vols = pd.to_numeric(sliced[vol_col], errors="coerce").to_numpy(dtype=float)
    as_of_open = float(opens[-1])
    as_of_close = float(closes[-1])
    if (
        not math.isfinite(as_of_open)
        or as_of_open <= 0.0
        or not math.isfinite(as_of_close)
        or as_of_close <= 0.0
    ):
        return False

    valid = np.isfinite(closes) & (closes > 0.0) & np.isfinite(vols) & (vols >= 0.0)
    if int(valid.sum()) < ADTV_LOOKBACK:
        return False
    turnover = closes[valid][-ADTV_LOOKBACK:] * vols[valid][-ADTV_LOOKBACK:]
    adtv20 = float(np.mean(turnover))
    return math.isfinite(adtv20) and adtv20 >= min_adtv20_krw


def compute_residual_momentum_scores(
    stock_prices: Mapping[str, pd.DataFrame],
    benchmark_df: pd.DataFrame,
    candidate_codes: Sequence[str],
    as_of: date,
    config: H009EngineConfig,
) -> dict[str, float]:
    """벤치마크 대비 CAPM 회귀 잔차 모멘텀(최근 skip_days 제외) 점수를 인과적으로 산출한다."""
    bench_closes = _extract_valid_closes(benchmark_df, as_of)
    if len(bench_closes) < config.min_reg_days + 1:
        return {}

    bench_ret = bench_closes.pct_change().dropna()
    bench_ret = bench_ret[np.isfinite(bench_ret)]
    bench_tail = bench_ret.iloc[-config.reg_lookback :]
    if len(bench_tail) < config.min_reg_days or len(bench_tail) <= config.skip_days + 1:
        return {}

    scores: dict[str, float] = {}
    bench_idx = bench_tail.index

    for code in dict.fromkeys(candidate_codes):
        frame = stock_prices.get(code)
        if frame is None or frame.empty:
            continue
        if not _passes_adtv20_filter(frame, as_of, config.min_adtv20_krw):
            continue

        stock_closes = _extract_valid_closes(frame, as_of)
        if len(stock_closes) < config.min_reg_days + 1:
            continue
        stock_ret = stock_closes.pct_change().dropna()
        stock_ret = stock_ret[np.isfinite(stock_ret)]

        aligned_idx = bench_idx.intersection(stock_ret.index)
        n_obs = len(aligned_idx)
        if n_obs < config.min_reg_days or n_obs <= config.skip_days + 1:
            continue

        x = bench_tail.loc[aligned_idx].to_numpy(dtype=float)
        y = stock_ret.loc[aligned_idx].to_numpy(dtype=float)
        var_x = float(np.var(x, ddof=1))
        if not math.isfinite(var_x) or var_x <= MIN_BENCH_VAR:
            continue

        x_mean = float(np.mean(x))
        y_mean = float(np.mean(y))
        cov_xy = float(np.dot(x - x_mean, y - y_mean) / (n_obs - 1))
        beta = cov_xy / var_x
        alpha = y_mean - beta * x_mean
        eps = y - (alpha + beta * x)

        eps_win = eps[: -config.skip_days] if config.skip_days > 0 else eps
        std_e = float(np.std(eps_win, ddof=1))
        if not math.isfinite(std_e) or std_e <= MIN_RESID_STD:
            continue

        score = float(eps_win.sum() / (math.sqrt(len(eps_win)) * std_e))
        if math.isfinite(score):
            scores[code] = score

    return scores


def is_bear_regime(
    benchmark_df: pd.DataFrame,
    as_of: date,
    regime_ma_days: int,
) -> bool:
    """벤치마크 종가가 최근 ``regime_ma_days`` 이동평균 미만인지 인과적으로 판정한다."""
    if regime_ma_days < 1:
        return False
    bench_closes = _extract_valid_closes(benchmark_df, as_of)
    if len(bench_closes) < regime_ma_days:
        return False
    tail = bench_closes.iloc[-regime_ma_days:].to_numpy(dtype=float)
    return bool(tail[-1] < float(np.mean(tail)))


def _compute_annualized_vol(
    frame: pd.DataFrame | None,
    as_of: date,
    vol_lookback: int,
    vol_floor: float,
) -> float:
    """기준일 이하 최근 ``vol_lookback``일 수익률의 연환산 변동성을 인과적으로 산출한다."""
    closes = _extract_valid_closes(frame, as_of)
    if len(closes) < MIN_VOL_RETURNS + 1:
        return max(FALLBACK_ANNUAL_VOL, vol_floor)
    rets = closes.pct_change().dropna()
    rets = rets[np.isfinite(rets)]
    tail = rets.iloc[-vol_lookback:].to_numpy(dtype=float)
    if len(tail) < MIN_VOL_RETURNS:
        return max(FALLBACK_ANNUAL_VOL, vol_floor)
    daily_std = float(np.std(tail, ddof=1))
    if not math.isfinite(daily_std):
        return max(FALLBACK_ANNUAL_VOL, vol_floor)
    return max(daily_std * math.sqrt(TRADING_DAYS_PER_YEAR), vol_floor)


def select_h009_stock_targets(
    scores: Mapping[str, float],
    held_stocks: set[str],
    stock_prices: Mapping[str, pd.DataFrame],
    as_of: date,
    config: H009EngineConfig,
) -> dict[str, float]:
    """양수 잔차 모멘텀 종목 중 순위 버퍼를 적용해 상위 종목을 선정하고 역변동성 가중한다."""
    positive_scores: dict[str, float] = {
        code: float(val)
        for code, val in scores.items()
        if math.isfinite(float(val)) and float(val) > 0.0
    }
    if not positive_scores:
        return {}

    ranked = sorted(positive_scores, key=lambda code: (positive_scores[code], code), reverse=True)
    rank_map = {code: idx + 1 for idx, code in enumerate(ranked)}

    kept_held = [
        code for code in ranked if code in held_stocks and rank_map[code] <= config.buffer_rank
    ]
    selected: list[str] = kept_held[: config.top_k]
    selected_set = set(selected)

    if len(selected) < config.top_k:
        for code in ranked:
            if code in selected_set:
                continue
            selected.append(code)
            selected_set.add(code)
            if len(selected) >= config.top_k:
                break

    if not selected:
        return {}

    inv_vol: dict[str, float] = {}
    for code in selected:
        sigma_i = _compute_annualized_vol(
            stock_prices.get(code),
            as_of,
            config.vol_lookback,
            config.vol_floor,
        )
        inv_vol[code] = 1.0 / sigma_i

    inv_sum = sum(inv_vol.values())
    if inv_sum <= 0.0:
        return {}

    w_rel = {code: val / inv_sum for code, val in inv_vol.items()}
    unit_cap = min(FULL_WEIGHT, config.max_stock_weight / config.equity_budget)
    w_unit = waterfill_capped_weights(w_rel, unit_cap)
    return {code: w * config.equity_budget for code, w in w_unit.items()}


def _compute_rolling_market_beta(  # noqa: PLR0913, PLR0917
    asset_df: pd.DataFrame | None,
    benchmark_df: pd.DataFrame,
    as_of: date,
    beta_lookback: int,
    beta_min: float,
    beta_max: float,
) -> float:
    """벤치마크 대비 개별주의 롤링 시장 베타를 기준일 이하로 인과 추정·클리핑한다."""
    fallback = float(np.clip(1.0, beta_min, beta_max))
    if asset_df is None or beta_lookback < MIN_LOOKBACK:
        return fallback

    asset_closes = _extract_valid_closes(asset_df, as_of)
    bench_closes = _extract_valid_closes(benchmark_df, as_of)
    aligned_idx = asset_closes.index.intersection(bench_closes.index)
    if len(aligned_idx) < MIN_LOOKBACK + 1:
        return fallback

    asset_ret = asset_closes.loc[aligned_idx].pct_change().dropna()
    bench_ret = bench_closes.loc[aligned_idx].pct_change().dropna()
    ret_idx = asset_ret.index.intersection(bench_ret.index)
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
    if not math.isfinite(var_b) or var_b <= MIN_BENCH_VAR:
        return fallback
    cov_ab = float(np.cov(r_a, r_b, ddof=1)[0, 1])
    if not math.isfinite(cov_ab):
        return fallback

    return float(np.clip(cov_ab / var_b, beta_min, beta_max))


def compute_h009_etf_targets(
    held_stock_weights: Mapping[str, float],
    stock_prices: Mapping[str, pd.DataFrame],
    benchmark_df: pd.DataFrame,
    as_of: date,
    config: H009EngineConfig,
) -> tuple[float, float]:
    """보유 주식 비중과 하락장 레짐 여부에 따라 ``(w_inverse, w_cash)`` 목표 비중을 산출한다."""
    valid_weights: dict[str, float] = {
        code: float(w)
        for code, w in held_stock_weights.items()
        if math.isfinite(float(w)) and float(w) > 0.0
    }
    eq_sum = sum(valid_weights.values())
    avail = max(0.0, FULL_WEIGHT - eq_sum)

    if (
        config.enable_bear_hedge
        and eq_sum > 0.0
        and is_bear_regime(benchmark_df, as_of, config.regime_ma_days)
    ):
        port_beta = 0.0
        for code, weight in valid_weights.items():
            beta_i = _compute_rolling_market_beta(
                stock_prices.get(code),
                benchmark_df,
                as_of,
                config.beta_lookback,
                config.beta_min,
                config.beta_max,
            )
            port_beta += weight * beta_i
        w_inv = min(max(0.0, port_beta), avail)
    else:
        w_inv = 0.0

    w_cash = max(0.0, avail - w_inv)
    return w_inv, w_cash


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
        norm = _ensure_normalized(frame)
        days_arr = norm.index.date
        open_col = _resolve_col(norm, "open")
        close_col = _resolve_col(norm, "close")
        opens: dict[date, int] = {}
        closes: dict[date, int] = {}
        if open_col is not None:
            o_vals = pd.to_numeric(norm[open_col], errors="coerce").to_numpy(dtype=float)
            valid_o = np.isfinite(o_vals) & (o_vals > 0.0)
            for d_val, px in zip(days_arr[valid_o], o_vals[valid_o], strict=True):
                opens[d_val] = round(float(px))
        if close_col is not None:
            c_vals = pd.to_numeric(norm[close_col], errors="coerce").to_numpy(dtype=float)
            valid_c = np.isfinite(c_vals) & (c_vals > 0.0)
            for d_val, px in zip(days_arr[valid_c], c_vals[valid_c], strict=True):
                closes[d_val] = round(float(px))
        open_map[code] = opens
        close_map[code] = closes
    return open_map, close_map


def _cost_model_for(exec_day: date, *, is_etf: bool, config: H009EngineConfig) -> CostModel:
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


def _execute_sell(state: _SimState, order: _SellOrder, config: H009EngineConfig) -> None:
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
    """신규 진입 개별주의 거래정지·시가 상한가를 점검해 매수 계획을 수립한다."""
    if not pending.rebalance_stocks:
        return []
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

    inv_cash_needed = inv_buy.quantity * inv_buy.buy_price if inv_buy is not None else 0
    total_buy_needed = sum(b.quantity * b.buy_price for b in planned_stocks) + inv_cash_needed
    _fund_from_cash_etf(state, total_buy_needed, exec_day, ctx)

    for order in planned_stocks:
        affordable = min(order.quantity, state.cash // order.buy_price)
        if affordable > 0:
            _execute_buy(
                state,
                _BuyOrder(order.code, affordable, order.raw_open, order.buy_price, is_etf=False),
                exec_day,
            )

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


def _held_stock_market_weights(
    state: _SimState,
    etf_codes: frozenset[str],
    total_equity: float,
) -> dict[str, float]:
    """당일 종가 기준 보유 개별주의 시가 비중 딕셔너리를 반환한다."""
    if total_equity <= 0.0:
        return {}
    weights: dict[str, float] = {}
    for code, holding in state.holdings.items():
        if code in etf_codes or code in state.pending_sells:
            continue
        weights[code] = (holding.quantity * holding.last_valid_close) / total_equity
    return weights


def _schedule_stock_rebalance(  # noqa: PLR0913, PLR0917
    state: _SimState,
    day: date,
    norm_stocks: Mapping[str, pd.DataFrame],
    norm_benchmark: pd.DataFrame,
    universe_by_day: Mapping[date, Sequence[str]],
    scores_by_day: Mapping[date, Mapping[str, float]] | None,
    etf_codes: frozenset[str],
    cfg: H009EngineConfig,
) -> None:
    """분기 주식 리밸런싱 및 ETF 헤지·현금스윕 목표 비중을 ``D``일 종가 기준으로 예약한다."""
    state.diagnostics["stock_rebalance_count"] += 1
    state.diagnostics["bear_regime_checks"] += 1
    if scores_by_day is not None:
        scores = dict(scores_by_day.get(day, {}))
    else:
        candidates = universe_by_day.get(day, ())
        scores = compute_residual_momentum_scores(
            norm_stocks,
            norm_benchmark,
            candidates,
            day,
            cfg,
        )
    held_stocks = {
        code for code in state.holdings if code not in etf_codes and code not in state.pending_sells
    }
    stock_targets = select_h009_stock_targets(scores, held_stocks, norm_stocks, day, cfg)
    for code in held_stocks:
        if stock_targets.get(code, 0.0) <= 0.0:
            state.pending_sells.add(code)

    w_inv, w_cash = compute_h009_etf_targets(
        stock_targets,
        norm_stocks,
        norm_benchmark,
        day,
        cfg,
    )
    targets = dict(stock_targets)
    targets[cfg.inverse_etf] = w_inv
    targets[cfg.cash_etf] = w_cash
    state.pending_rebalance = _PendingRebalance(
        target_weights=targets,
        signal_day=day,
        rebalance_stocks=True,
    )


def _schedule_hedge_rebalance(  # noqa: PLR0913, PLR0917
    state: _SimState,
    day: date,
    total_equity: float,
    norm_stocks: Mapping[str, pd.DataFrame],
    norm_benchmark: pd.DataFrame,
    etf_codes: frozenset[str],
    cfg: H009EngineConfig,
) -> None:
    """분기 내 20거래일 레짐 점검 시 보유 주식을 유지한 채 ETF 헤지·현금 비중만 예약한다."""
    state.diagnostics["hedge_rebalance_count"] += 1
    state.diagnostics["bear_regime_checks"] += 1
    held_stock_weights = _held_stock_market_weights(state, etf_codes, total_equity)
    w_inv, w_cash = compute_h009_etf_targets(
        held_stock_weights,
        norm_stocks,
        norm_benchmark,
        day,
        cfg,
    )
    state.pending_rebalance = _PendingRebalance(
        target_weights={cfg.inverse_etf: w_inv, cfg.cash_etf: w_cash},
        signal_day=day,
        rebalance_stocks=False,
    )


def run_h009_backtest(  # noqa: PLR0913, PLR0917
    stock_prices: Mapping[str, pd.DataFrame],
    universe_by_day: Mapping[date, Sequence[str]],
    inverse_df: pd.DataFrame,
    cash_df: pd.DataFrame,
    benchmark_df: pd.DataFrame,
    days: Sequence[date],
    config: H009EngineConfig | None = None,
    *,
    scores_by_day: Mapping[date, Mapping[str, float]] | None = None,
) -> BacktestOutput:
    """H-009 분기 잔차 모멘텀 + 레짐 조건부 114800 헤지 + 130730 스윕 전략을 시뮬레이션한다."""
    cfg = config or H009EngineConfig()
    sorted_days = sorted(days)
    if not sorted_days:
        return empty_output(cfg.capital)

    # 진입 시 1회만 일괄 정규화해 리밸런싱마다 반복 복사를 방지한다.
    norm_stocks = build_normalized_price_cache(stock_prices)
    norm_inverse = _ensure_normalized(inverse_df)
    norm_cash = _ensure_normalized(cash_df)
    norm_benchmark = _ensure_normalized(benchmark_df)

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
        total_equity = float(state.cash + pos_val)
        equity.append(total_equity)
        invested.append(float(pos_val))

        if day_idx >= len(sorted_days) - 1:
            continue

        if day_idx % cfg.stock_rebalance_days == 0:
            _schedule_stock_rebalance(
                state,
                day,
                norm_stocks,
                norm_benchmark,
                universe_by_day,
                scores_by_day,
                etf_codes,
                cfg,
            )
        elif day_idx % cfg.hedge_rebalance_days == 0:
            _schedule_hedge_rebalance(
                state,
                day,
                total_equity,
                norm_stocks,
                norm_benchmark,
                etf_codes,
                cfg,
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
