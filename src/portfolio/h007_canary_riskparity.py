"""H-007 KRX 5대 매크로 ETF 13612W 초과모멘텀 + 카나리아 브레드스 리스크패리티 엔진."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import cast

import numpy as np
import pandas as pd

from src.backtest.engine import CostModel
from src.backtest.summary import BacktestOutput
from src.collector.investor_flow import normalize_datetime_frame_index
from src.portfolio.cross_asset_voltarget import (
    EtfBacktestConfig,
    run_etf_portfolio_backtest,
)

DEFAULT_TREND_ETFS: tuple[str, ...] = (
    "069500",
    "143850",
    "152380",
    "132030",
    "138230",
)
DEFAULT_CANARY_ETFS: tuple[str, ...] = (
    "069500",
    "143850",
    "152380",
)
DEFAULT_CASH_ETF = "130730"
DEFAULT_LOOKBACKS: tuple[int, ...] = (21, 63, 126, 252)
DEFAULT_LOOKBACK_WEIGHTS: tuple[float, ...] = (12.0, 4.0, 2.0, 1.0)
DEFAULT_VOL_LOOKBACK = 60
DEFAULT_VOL_FLOOR = 0.03
DEFAULT_TARGET_VOL = 0.08
DEFAULT_MAX_SINGLE_WEIGHT = 0.50
DEFAULT_NO_TRADE_BAND = 0.08
DEFAULT_REBALANCE_DAYS = 20
DEFAULT_CAPITAL = 50_000_000
DEFAULT_COMMISSION_RATE = 0.00015
DEFAULT_SLIPPAGE_RATE = 0.002

TRADING_DAYS_PER_YEAR = 252.0
MIN_VOL_LOOKBACK = 2
MIN_COV_ROWS = 2
FULL_WEIGHT = 1.0
CANARY_MIN_BUDGET = 0.25
CANARY_MAX_REDUCTION = 0.75
WATERFILL_TOL = 1e-12


@dataclass(frozen=True, slots=True)
class H007PortfolioConfig:
    """H-007 13612W 초과모멘텀·카나리아 브레드스·리스크패리티 포트폴리오 설정."""

    trend_etfs: tuple[str, ...] = DEFAULT_TREND_ETFS
    canary_etfs: tuple[str, ...] = DEFAULT_CANARY_ETFS
    cash_etf: str = DEFAULT_CASH_ETF
    momentum_lookbacks: tuple[int, ...] = DEFAULT_LOOKBACKS
    momentum_weights: tuple[float, ...] = DEFAULT_LOOKBACK_WEIGHTS
    vol_lookback: int = DEFAULT_VOL_LOOKBACK
    vol_floor: float = DEFAULT_VOL_FLOOR
    target_vol: float = DEFAULT_TARGET_VOL
    max_single_weight: float = DEFAULT_MAX_SINGLE_WEIGHT

    def __post_init__(self) -> None:
        self._validate_universe()
        self._validate_parameters()

    def _validate_universe(self) -> None:
        """추세·카나리아·현금 ETF 유니버스 설정을 검증한다."""
        if not self.trend_etfs or len(set(self.trend_etfs)) != len(self.trend_etfs):
            raise ValueError("trend_etfs must be non-empty and unique")
        if not self.canary_etfs or len(set(self.canary_etfs)) != len(self.canary_etfs):
            raise ValueError("canary_etfs must be non-empty and unique")
        if not set(self.canary_etfs).issubset(self.trend_etfs):
            raise ValueError("canary_etfs must be a subset of trend_etfs")
        if not self.cash_etf or self.cash_etf in self.trend_etfs:
            raise ValueError("cash_etf must be non-empty and not in trend_etfs")

    def _validate_parameters(self) -> None:
        """모멘텀·변동성·비중 상한 수치 파라미터를 검증한다."""
        if not self.momentum_lookbacks or any(lb < 1 for lb in self.momentum_lookbacks):
            raise ValueError("momentum_lookbacks must contain positive integers")
        if len(self.momentum_weights) != len(self.momentum_lookbacks):
            raise ValueError("momentum_weights must have the same length as momentum_lookbacks")
        if any(not math.isfinite(w) or w <= 0.0 for w in self.momentum_weights):
            raise ValueError("momentum_weights must all be finite and positive")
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


def _resolve_col(df: pd.DataFrame, col: str) -> str | None:
    """대소문자 무관 가격 컬럼명을 조회한다."""
    if col in df.columns:
        return col
    cap = col.capitalize()
    return cap if cap in df.columns else None


def _extract_valid_close_series(
    etf_prices: Mapping[str, pd.DataFrame],
    ticker: str,
    as_of: date,
) -> tuple[pd.Series, bool]:
    """기준일 이하 유효 양수 종가 시계열과 당일 정상 거래 여부를 인과적으로 반환한다."""
    frame = etf_prices.get(ticker)
    if frame is None or frame.empty:
        return pd.Series(dtype=float), False

    norm = normalize_datetime_frame_index(frame)
    close_col = _resolve_col(norm, "close")
    open_col = _resolve_col(norm, "open")
    if close_col is None:
        return pd.Series(dtype=float), False

    cutoff = pd.Timestamp(as_of)
    sliced = norm.loc[norm.index <= cutoff]
    if sliced.empty:
        return pd.Series(dtype=float), False

    closes = pd.to_numeric(sliced[close_col], errors="coerce").dropna()
    valid_closes = closes[np.isfinite(closes) & (closes > 0.0)].astype(float)

    day_valid = False
    if cutoff in sliced.index:
        c_raw = sliced.loc[cutoff, close_col]
        c_val = float(pd.to_numeric(c_raw, errors="coerce"))
        if open_col is not None:
            o_raw = sliced.loc[cutoff, open_col]
            o_val = float(pd.to_numeric(o_raw, errors="coerce"))
        else:
            o_val = c_val
        day_valid = (
            math.isfinite(c_val)
            and c_val > 0.0
            and math.isfinite(o_val)
            and o_val > 0.0
        )
    return valid_closes, day_valid


def compute_13612w_excess_scores(
    etf_prices: Mapping[str, pd.DataFrame],
    as_of: date,
    config: H007PortfolioConfig | None = None,
) -> dict[str, float]:
    """단기자금 ETF 대비 13612W 가중 초과모멘텀 점수를 인과적으로 산출한다."""
    cfg = config or H007PortfolioConfig()
    scores = dict.fromkeys(cfg.trend_etfs, 0.0)
    required_bars = max(cfg.momentum_lookbacks) + 1
    weight_sum = sum(cfg.momentum_weights)

    cash_closes, cash_ok = _extract_valid_close_series(etf_prices, cfg.cash_etf, as_of)
    if not cash_ok or len(cash_closes) < required_bars:
        return scores

    c_last = float(cash_closes.iloc[-1])
    if not math.isfinite(c_last) or c_last <= 0.0:
        return scores

    for code in cfg.trend_etfs:
        closes, day_ok = _extract_valid_close_series(etf_prices, code, as_of)
        if not day_ok or len(closes) < required_bars:
            continue
        last_close = float(closes.iloc[-1])
        if not math.isfinite(last_close) or last_close <= 0.0:
            continue

        weighted_excess = 0.0
        valid_all = True
        for lookback, weight in zip(
            cfg.momentum_lookbacks, cfg.momentum_weights, strict=True
        ):
            past_close = float(closes.iloc[-1 - lookback])
            c_past = float(cash_closes.iloc[-1 - lookback])
            if (
                not math.isfinite(past_close)
                or past_close <= 0.0
                or not math.isfinite(c_past)
                or c_past <= 0.0
            ):
                valid_all = False
                break
            excess_ret = (last_close / past_close) - (c_last / c_past)
            if not math.isfinite(excess_ret):
                valid_all = False
                break
            weighted_excess += weight * excess_ret

        if valid_all:
            score = weighted_excess / weight_sum
            if math.isfinite(score):
                scores[code] = score

    return scores


def compute_canary_risk_budget(
    scores: Mapping[str, float],
    canary_etfs: Sequence[str] = DEFAULT_CANARY_ETFS,
) -> float:
    """카나리아 ETF 중 음수/영점 점수 개수에 따른 총 위험 예산 B(D)를 반환한다."""
    if not canary_etfs:
        raise ValueError("canary_etfs must not be empty")
    negative_count = sum(1 for code in canary_etfs if scores.get(code, 0.0) <= 0.0)
    budget = FULL_WEIGHT - CANARY_MAX_REDUCTION * (negative_count / len(canary_etfs))
    return max(CANARY_MIN_BUDGET, min(FULL_WEIGHT, budget))


def waterfill_capped_weights(
    raw_weights: Mapping[str, float],
    max_single_weight: float,
) -> dict[str, float]:
    """단일 자산 상한 초과분을 미상한 활성 자산에 비례 재배분하는 반복 워터필링을 수행한다."""
    if (
        not math.isfinite(max_single_weight)
        or not 0.0 < max_single_weight <= FULL_WEIGHT
    ):
        raise ValueError("max_single_weight must be in (0.0, 1.0]")
    if not raw_weights:
        return {}

    result = dict.fromkeys(raw_weights, 0.0)
    uncapped: dict[str, float] = {
        code: float(val)
        for code, val in raw_weights.items()
        if math.isfinite(float(val)) and float(val) > 0.0
    }
    if not uncapped:
        return result

    remaining_budget = FULL_WEIGHT
    while uncapped and remaining_budget > 0.0:
        uncapped_sum = sum(uncapped.values())
        if uncapped_sum <= 0.0:
            break
        tentative = {
            code: remaining_budget * (val / uncapped_sum)
            for code, val in uncapped.items()
        }
        over_cap = [
            code
            for code, weight in tentative.items()
            if weight > max_single_weight + WATERFILL_TOL
        ]
        if not over_cap:
            for code, weight in tentative.items():
                result[code] = weight
            break
        for code in over_cap:
            result[code] = max_single_weight
            remaining_budget = max(0.0, remaining_budget - max_single_weight)
            del uncapped[code]

    return result


def _collect_active_vol_stats(
    etf_prices: Mapping[str, pd.DataFrame],
    active_codes: Sequence[str],
    as_of: date,
    cfg: H007PortfolioConfig,
) -> tuple[list[str], dict[str, pd.Series], dict[str, float]]:
    """활성 추세 ETF별 60거래일 일간 수익률과 연환산 변동성을 인과적으로 수집한다."""
    valid_codes: list[str] = []
    returns_by_code: dict[str, pd.Series] = {}
    sigmas: dict[str, float] = {}

    for code in active_codes:
        closes, day_ok = _extract_valid_close_series(etf_prices, code, as_of)
        if not day_ok:
            continue
        rets = closes.pct_change().dropna()
        if len(rets) < cfg.vol_lookback:
            continue
        tail_rets = rets.tail(cfg.vol_lookback)
        daily_std = float(tail_rets.std(ddof=1))
        if not math.isfinite(daily_std):
            continue
        valid_codes.append(code)
        returns_by_code[code] = tail_rets
        sigmas[code] = max(daily_std * math.sqrt(TRADING_DAYS_PER_YEAR), cfg.vol_floor)

    return valid_codes, returns_by_code, sigmas


def _compute_annualized_cov_matrix(
    returns_by_code: Mapping[str, pd.Series],
    valid_codes: Sequence[str],
    sigmas: Mapping[str, float],
    vol_lookback: int,
) -> np.ndarray:
    """활성 자산 60일 연환산 표본 공분산 행렬을 산출하며 부족 시 대각 행렬로 폴백한다."""
    diag = np.diag([sigmas[code] ** 2 for code in valid_codes])
    if len(valid_codes) == 1:
        return diag

    frame = pd.DataFrame(
        {code: returns_by_code[code].tail(vol_lookback) for code in valid_codes}
    ).dropna()
    if len(frame) < MIN_COV_ROWS:
        return diag

    cov_ann = frame.cov(ddof=1).to_numpy(dtype=float) * TRADING_DAYS_PER_YEAR
    if cov_ann.shape != (len(valid_codes), len(valid_codes)) or not bool(
        np.isfinite(cov_ann).all()
    ):
        return diag

    for idx, code in enumerate(valid_codes):
        cov_ann[idx, idx] = max(cov_ann[idx, idx], sigmas[code] ** 2)
    return cast(np.ndarray, cov_ann)


def compute_h007_weights(
    etf_prices: Mapping[str, pd.DataFrame],
    as_of: date,
    config: H007PortfolioConfig | None = None,
    *,
    scores_override: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """H-007 카나리아 리스크 예산 + 활성 집합 워터필링 + 공분산 변동성 타게팅 비중을 계산한다."""
    cfg = config or H007PortfolioConfig()
    if scores_override is not None:
        scores: dict[str, float] = {}
        for code in cfg.trend_etfs:
            raw_val = float(scores_override.get(code, 0.0))
            scores[code] = raw_val if math.isfinite(raw_val) else 0.0
    else:
        scores = compute_13612w_excess_scores(etf_prices, as_of, cfg)

    weights = dict.fromkeys(cfg.trend_etfs, 0.0)
    active_codes = [code for code in cfg.trend_etfs if scores.get(code, 0.0) > 0.0]
    if not active_codes:
        weights[cfg.cash_etf] = FULL_WEIGHT
        return weights

    canary_budget = compute_canary_risk_budget(scores, cfg.canary_etfs)
    valid_active, returns_by_code, sigmas = _collect_active_vol_stats(
        etf_prices, active_codes, as_of, cfg
    )
    if not valid_active:
        weights[cfg.cash_etf] = FULL_WEIGHT
        return weights

    # 비활성 자산을 제외한 활성 집합 내부에서만 역변동성 정규화(데드 분모 누수 차단)
    inv_vol = {code: 1.0 / sigmas[code] for code in valid_active}
    inv_vol_sum = sum(inv_vol.values())
    w_rel = {code: inv_vol[code] / inv_vol_sum for code in valid_active}
    w_cap = waterfill_capped_weights(w_rel, cfg.max_single_weight)

    if len(valid_active) == 1:
        only_code = valid_active[0]
        sigma_p = w_cap[only_code] * sigmas[only_code]
    else:
        cov_ann = _compute_annualized_cov_matrix(
            returns_by_code, valid_active, sigmas, cfg.vol_lookback
        )
        w_vec = np.array([w_cap[code] for code in valid_active], dtype=float)
        sigma_p = math.sqrt(max(0.0, float(w_vec @ cov_ann @ w_vec)))

    if not math.isfinite(sigma_p):
        weights[cfg.cash_etf] = FULL_WEIGHT
        return weights

    lam = min(canary_budget, cfg.target_vol / max(sigma_p, cfg.vol_floor), FULL_WEIGHT)
    total_risk = 0.0
    for code in valid_active:
        risk_w = max(0.0, lam * w_cap[code])
        weights[code] = risk_w
        total_risk += risk_w

    weights[cfg.cash_etf] = max(0.0, FULL_WEIGHT - total_risk)
    return weights


def build_h007_backtest_config(
    *,
    capital: int = DEFAULT_CAPITAL,
    rebalance_days: int = DEFAULT_REBALANCE_DAYS,
    no_trade_band: float = DEFAULT_NO_TRADE_BAND,
    cost: CostModel | None = None,
    cash_etf: str = DEFAULT_CASH_ETF,
) -> EtfBacktestConfig:
    """H-007 기본 체결·비용 설정(매도세 0.0 강제)을 생성한다."""
    effective_cost = cost or CostModel(
        commission_rate=DEFAULT_COMMISSION_RATE,
        tax_rate_sell=0.0,
        slippage_rate=DEFAULT_SLIPPAGE_RATE,
    )
    return EtfBacktestConfig(
        capital=capital,
        rebalance_days=rebalance_days,
        no_trade_band=no_trade_band,
        cost=effective_cost,
        cash_etf=cash_etf,
    )


def run_h007_backtest(
    etf_prices: Mapping[str, pd.DataFrame],
    days: Sequence[date],
    *,
    portfolio_config: H007PortfolioConfig | None = None,
    backtest_config: EtfBacktestConfig | None = None,
    scores_by_day: Mapping[date, Mapping[str, float]] | None = None,
) -> BacktestOutput:
    """H-007 카나리아 리스크패리티 전략을 ETF 전용 백테스터로 시뮬레이션한다."""
    p_cfg = portfolio_config or H007PortfolioConfig()
    b_cfg = backtest_config or build_h007_backtest_config(cash_etf=p_cfg.cash_etf)

    def _weight_fn(signal_day: date) -> dict[str, float]:
        override = scores_by_day.get(signal_day) if scores_by_day is not None else None
        return compute_h007_weights(
            etf_prices,
            signal_day,
            p_cfg,
            scores_override=override,
        )

    return run_etf_portfolio_backtest(
        etf_prices,
        days,
        weight_fn=_weight_fn,
        config=b_cfg,
    )
