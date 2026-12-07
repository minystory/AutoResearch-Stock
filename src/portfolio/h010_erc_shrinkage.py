"""H-010 KRX ETF 장기 추세 + Ledoit-Wolf 수축 공분산 ERC + 변동성 타게팅 엔진."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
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

DEFAULT_ASSET_ETFS: tuple[str, ...] = (
    "069500",
    "143850",
    "152380",
    "132030",
    "138230",
)
DEFAULT_CASH_ETF = "130730"
DEFAULT_BENCHMARK_ETF = "102110"
DEFAULT_TREND_LOOKBACK = 252
DEFAULT_MA_DAYS = 200
DEFAULT_COV_LOOKBACK = 120
DEFAULT_VOL_FLOOR = 0.03
DEFAULT_MAX_SINGLE_WEIGHT = 0.45
DEFAULT_TARGET_VOL = 0.08
DEFAULT_CAPITAL = 50_000_000
DEFAULT_REBALANCE_DAYS = 20
DEFAULT_NO_TRADE_BAND = 0.08
DEFAULT_COMMISSION_RATE = 0.00015
DEFAULT_SLIPPAGE_RATE = 0.002

TRADING_DAYS_PER_YEAR = 252.0
MIN_LOOKBACK = 2
MIN_COV_ROWS = 2
SQUARE_NDIM = 2
FULL_WEIGHT = 1.0
MIN_FROBENIUS_NORM_SQ = 1e-18
MIN_VAR_EPS = 1e-18
MIN_EIG_RIDGE = 1e-10
ERC_CONVERGENCE_TOL = 1e-10
ERC_MAX_SWEEPS = 500
CAP_TOL = 1e-9
WEIGHT_EPS = 1e-12


@dataclass(frozen=True, slots=True)
class H010PortfolioConfig:
    """H-010 장기 추세 필터 · Ledoit-Wolf ERC · 변동성 타게팅 포트폴리오 설정."""

    asset_etfs: tuple[str, ...] = DEFAULT_ASSET_ETFS
    cash_etf: str = DEFAULT_CASH_ETF
    benchmark_etf: str = DEFAULT_BENCHMARK_ETF
    trend_lookback: int = DEFAULT_TREND_LOOKBACK
    ma_days: int = DEFAULT_MA_DAYS
    cov_lookback: int = DEFAULT_COV_LOOKBACK
    vol_floor: float = DEFAULT_VOL_FLOOR
    max_single_weight: float = DEFAULT_MAX_SINGLE_WEIGHT
    target_vol: float = DEFAULT_TARGET_VOL

    def __post_init__(self) -> None:
        if not self.asset_etfs:
            raise ValueError("asset_etfs must not be empty")
        if len(set(self.asset_etfs)) != len(self.asset_etfs):
            raise ValueError("asset_etfs must contain unique codes")
        if self.cash_etf in self.asset_etfs:
            raise ValueError("cash_etf must not be included in asset_etfs")
        if self.trend_lookback < MIN_LOOKBACK:
            raise ValueError("trend_lookback must be at least 2")
        if self.ma_days < MIN_LOOKBACK:
            raise ValueError("ma_days must be at least 2")
        if self.cov_lookback < MIN_LOOKBACK:
            raise ValueError("cov_lookback must be at least 2")
        if not math.isfinite(self.vol_floor) or self.vol_floor <= 0.0:
            raise ValueError("vol_floor must be positive")
        if (
            not math.isfinite(self.max_single_weight)
            or not 0.0 < self.max_single_weight <= FULL_WEIGHT
        ):
            raise ValueError("max_single_weight must be in (0.0, 1.0]")
        if not math.isfinite(self.target_vol) or self.target_vol <= 0.0:
            raise ValueError("target_vol must be positive")


def _resolve_col(df: pd.DataFrame, col: str) -> str | None:
    """대소문자 무관 가격 컬럼명을 조회한다."""
    if col in df.columns:
        return col
    cap = col.capitalize()
    return cap if cap in df.columns else None


def _extract_valid_closes(
    etf_prices: Mapping[str, pd.DataFrame],
    ticker: str,
    as_of: date,
) -> tuple[pd.Series, bool]:
    """``as_of`` 이하 유효 양수 종가 시계열과 최신 바 유효 여부를 반환한다."""
    frame = etf_prices.get(ticker)
    if frame is None or frame.empty:
        return pd.Series(dtype=float), False

    norm = normalize_datetime_frame_index(frame)
    close_col = _resolve_col(norm, "close")
    if close_col is None or norm.empty:
        return pd.Series(dtype=float), False

    cutoff = pd.Timestamp(as_of)
    sliced = norm.loc[norm.index <= cutoff]
    if sliced.empty:
        return pd.Series(dtype=float), False

    # 최신 인과 바가 거래정지·결측·비양수 종가이면 활성 판단을 차단한다.
    last_close_raw = pd.to_numeric(sliced.iloc[-1][close_col], errors="coerce")
    latest_bar_valid = (
        pd.notna(last_close_raw)
        and math.isfinite(float(last_close_raw))
        and float(last_close_raw) > 0.0
    )

    closes = pd.to_numeric(sliced[close_col], errors="coerce").dropna()
    valid_closes = closes[np.isfinite(closes) & (closes > 0.0)].astype(float)
    return valid_closes, latest_bar_valid


def compute_long_term_trend_flags(
    etf_prices: Mapping[str, pd.DataFrame],
    as_of: date,
    config: H010PortfolioConfig | None = None,
) -> dict[str, bool]:
    """``252d > 130730`` 초과수익 및 ``close >= MA200`` 장기 추세 필터를 엄격 인과 평가한다."""
    cfg = config or H010PortfolioConfig()
    flags = dict.fromkeys(cfg.asset_etfs, False)
    cash_required = cfg.trend_lookback + 1
    asset_required = max(cfg.trend_lookback + 1, cfg.ma_days)

    cash_closes, cash_latest_ok = _extract_valid_closes(etf_prices, cfg.cash_etf, as_of)
    if not cash_latest_ok or len(cash_closes) < cash_required:
        return flags

    cash_last = float(cash_closes.iloc[-1])
    cash_past = float(cash_closes.iloc[-1 - cfg.trend_lookback])
    if cash_past <= 0.0 or not math.isfinite(cash_last) or not math.isfinite(cash_past):
        return flags
    cash_ret = (cash_last / cash_past) - 1.0
    if not math.isfinite(cash_ret):
        return flags

    for code in cfg.asset_etfs:
        closes, latest_ok = _extract_valid_closes(etf_prices, code, as_of)
        if not latest_ok or len(closes) < asset_required:
            continue

        last_close = float(closes.iloc[-1])
        past_close = float(closes.iloc[-1 - cfg.trend_lookback])
        if past_close <= 0.0:
            continue

        asset_ret = (last_close / past_close) - 1.0
        ma_val = float(closes.iloc[-cfg.ma_days :].mean())
        if not math.isfinite(asset_ret) or not math.isfinite(ma_val):
            continue

        excess_ret_ok = asset_ret > cash_ret
        ma_ok = last_close >= ma_val
        flags[code] = bool(excess_ret_ok and ma_ok)

    return flags


def ledoit_wolf_shrinkage_cov(
    returns_matrix: np.ndarray,
    *,
    annualize_factor: float = TRADING_DAYS_PER_YEAR,
    vol_floor: float = DEFAULT_VOL_FLOOR,
) -> tuple[np.ndarray, float]:
    """Ledoit-Wolf(2004) scaled-identity 해석적 수축 공분산 행렬과 수축강도를 산출한다."""
    arr = np.asarray(returns_matrix, dtype=float)
    if arr.ndim != SQUARE_NDIM:
        raise ValueError("returns_matrix must be a 2D array")
    t_obs, n_assets = arr.shape
    if t_obs < MIN_COV_ROWS or n_assets < 1:
        raise ValueError("returns_matrix must have T >= 2 and N >= 1")
    if not bool(np.isfinite(arr).all()):
        raise ValueError("returns_matrix must contain only finite values")
    if not math.isfinite(annualize_factor) or annualize_factor <= 0.0:
        raise ValueError("annualize_factor must be positive")
    if not math.isfinite(vol_floor) or vol_floor <= 0.0:
        raise ValueError("vol_floor must be positive")

    centered = arr - arr.mean(axis=0, keepdims=True)
    sample_cov = (centered.T @ centered) / float(t_obs)
    unbiased_scale = float(t_obs) / float(t_obs - 1)
    floor_var = vol_floor * vol_floor

    if n_assets == 1:
        var_ann = max(float(sample_cov[0, 0]) * annualize_factor * unbiased_scale, floor_var)
        return np.array([[var_ann]], dtype=float), 0.0

    mu = float(np.trace(sample_cov)) / float(n_assets)
    target_mat = mu * np.eye(n_assets, dtype=float)
    d2 = float(np.sum((sample_cov - target_mat) ** 2))

    if d2 <= MIN_FROBENIUS_NORM_SQ:
        delta = 1.0
    else:
        sq_centered = centered * centered
        phi_mat = (sq_centered.T @ sq_centered) / float(t_obs) - (sample_cov * sample_cov)
        phi = float(np.sum(phi_mat))
        delta = min(1.0, max(0.0, (phi / float(t_obs)) / d2))

    sigma_daily = delta * target_mat + (1.0 - delta) * sample_cov
    sigma_ann = sigma_daily * annualize_factor * unbiased_scale
    sigma_ann = 0.5 * (sigma_ann + sigma_ann.T)

    diag = np.diag(sigma_ann)
    if bool(np.any(diag < floor_var)):
        np.fill_diagonal(sigma_ann, np.maximum(diag, floor_var))

    # 극단적 퇴화 입력(예: 이진 대칭 수익률로 delta=0 & 공선성)에서도 양정치성을 보장한다.
    min_eig = float(np.linalg.eigvalsh(sigma_ann)[0])
    if min_eig < MIN_EIG_RIDGE:
        sigma_ann = sigma_ann + (MIN_EIG_RIDGE - min_eig) * np.eye(n_assets, dtype=float)

    return sigma_ann, float(delta)


def _solve_unconstrained_spinu_erc(cov: np.ndarray) -> np.ndarray:
    """Spinu(2013) 순환 좌표하강법으로 비제약 동일위험기여도 비중을 계산한다."""
    n_assets = cov.shape[0]
    if n_assets == 1:
        return np.array([FULL_WEIGHT], dtype=float)

    b_val = 1.0 / float(n_assets)
    x = 1.0 / np.sqrt(np.diag(cov))
    port_std = math.sqrt(max(MIN_VAR_EPS, float(x @ cov @ x)))
    x = x / port_std

    for _ in range(ERC_MAX_SWEEPS):
        for j in range(n_assets):
            c_jj = float(cov[j, j])
            alpha = float(cov[j] @ x) - c_jj * float(x[j])
            disc = math.sqrt(max(0.0, alpha * alpha + 4.0 * c_jj * b_val))
            # alpha 부호에 따라 유효숫자 소실 없는 근의 공식을 선택한다.
            if alpha >= 0.0:
                x[j] = (2.0 * b_val) / (alpha + disc)
            else:
                x[j] = (-alpha + disc) / (2.0 * c_jj)

        weights = x / float(np.sum(x))
        sigma_p = math.sqrt(max(MIN_VAR_EPS, float(weights @ cov @ weights)))
        rc = (weights * (cov @ weights)) / sigma_p
        if float(np.max(rc) - np.min(rc)) < ERC_CONVERGENCE_TOL:
            return weights

    return x / float(np.sum(x))


def solve_capped_erc_weights(
    cov_matrix: np.ndarray,
    max_single_weight: float = DEFAULT_MAX_SINGLE_WEIGHT,
) -> np.ndarray:
    """박스 상한(``0 <= w_i <= max_single_weight``) ERC 비중을 반복 클리핑·재최적화로 산출한다."""
    cov = np.asarray(cov_matrix, dtype=float)
    if cov.ndim != SQUARE_NDIM or cov.shape[0] == 0 or cov.shape[0] != cov.shape[1]:
        raise ValueError("cov_matrix must be a non-empty square 2D array")
    if not bool(np.isfinite(cov).all()):
        raise ValueError("cov_matrix must contain only finite values")
    if not math.isfinite(max_single_weight) or not 0.0 < max_single_weight <= FULL_WEIGHT:
        raise ValueError("max_single_weight must be in (0.0, 1.0]")

    cov = 0.5 * (cov + cov.T)
    if bool(np.any(np.diag(cov) <= 0.0)):
        raise ValueError("cov_matrix diagonal must be strictly positive")

    n_assets = cov.shape[0]
    weights = np.zeros(n_assets, dtype=float)
    uncapped = list(range(n_assets))
    remaining = FULL_WEIGHT

    for _ in range(n_assets + 1):
        if not uncapped or remaining <= WEIGHT_EPS:
            break
        sub_cov = cov[np.ix_(uncapped, uncapped)]
        sub_w = _solve_unconstrained_spinu_erc(sub_cov) * remaining
        if float(np.max(sub_w)) <= max_single_weight + CAP_TOL:
            capped_sub = np.minimum(sub_w, max_single_weight)
            for local_idx, asset_idx in enumerate(uncapped):
                weights[asset_idx] = float(capped_sub[local_idx])
            break

        next_uncapped: list[int] = []
        for local_idx, asset_idx in enumerate(uncapped):
            if float(sub_w[local_idx]) >= max_single_weight:
                weights[asset_idx] = max_single_weight
                remaining = max(0.0, remaining - max_single_weight)
            else:
                next_uncapped.append(asset_idx)
        uncapped = next_uncapped

    return weights


def _cap_and_normalize_override(
    raw_weights: np.ndarray,
    max_single_weight: float,
) -> np.ndarray:
    """외부 치환 비중을 단일 상한 제약 하에서 정규화·워터필 배분한다."""
    n_assets = len(raw_weights)
    weights = np.zeros(n_assets, dtype=float)
    uncapped = list(range(n_assets))
    remaining = FULL_WEIGHT

    for _ in range(n_assets + 1):
        if not uncapped or remaining <= WEIGHT_EPS:
            break
        sub_raw = raw_weights[uncapped]
        sub_sum = float(np.sum(sub_raw))
        if sub_sum <= 0.0:
            break
        sub_w = (sub_raw / sub_sum) * remaining
        if float(np.max(sub_w)) <= max_single_weight + CAP_TOL:
            capped_sub = np.minimum(sub_w, max_single_weight)
            for local_idx, asset_idx in enumerate(uncapped):
                weights[asset_idx] = float(capped_sub[local_idx])
            break

        next_uncapped: list[int] = []
        for local_idx, asset_idx in enumerate(uncapped):
            if float(sub_w[local_idx]) >= max_single_weight:
                weights[asset_idx] = max_single_weight
                remaining = max(0.0, remaining - max_single_weight)
            else:
                next_uncapped.append(asset_idx)
        uncapped = next_uncapped

    return weights


def _extract_aligned_returns(
    etf_prices: Mapping[str, pd.DataFrame],
    active: Sequence[str],
    as_of: date,
    cov_lookback: int,
) -> np.ndarray | None:
    """활성 자산 집합의 최근 ``cov_lookback`` 거래일 정렬 일간 수익률 행렬을 반환한다."""
    returns_by_code: dict[str, pd.Series] = {}
    for code in active:
        closes, latest_ok = _extract_valid_closes(etf_prices, code, as_of)
        if not latest_ok or len(closes) < MIN_COV_ROWS + 1:
            return None
        rets = closes.pct_change().dropna()
        rets = rets[np.isfinite(rets)]
        if len(rets) < MIN_COV_ROWS:
            return None
        returns_by_code[code] = rets

    aligned = pd.DataFrame({code: returns_by_code[code] for code in active}).dropna()
    aligned = aligned.tail(cov_lookback)
    if len(aligned) < MIN_COV_ROWS:
        return None
    return cast(np.ndarray, aligned.to_numpy(dtype=float))


def compute_h010_weights(
    etf_prices: Mapping[str, pd.DataFrame],
    as_of: date,
    config: H010PortfolioConfig | None = None,
    *,
    active_override: Sequence[str] | None = None,
    weights_override: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """H-010 장기 추세 · Ledoit-Wolf ERC · 변동성 타게팅(8%) 목표 비중을 계산한다."""
    cfg = config or H010PortfolioConfig()
    weights = dict.fromkeys(cfg.asset_etfs, 0.0)

    if active_override is not None:
        override_set = set(active_override)
        active = [code for code in cfg.asset_etfs if code in override_set]
    else:
        flags = compute_long_term_trend_flags(etf_prices, as_of, cfg)
        active = [code for code in cfg.asset_etfs if flags.get(code, False)]

    if not active:
        weights[cfg.cash_etf] = FULL_WEIGHT
        return weights

    ret_matrix = _extract_aligned_returns(etf_prices, active, as_of, cfg.cov_lookback)
    if ret_matrix is None:
        weights[cfg.cash_etf] = FULL_WEIGHT
        return weights

    sigma_ann, _ = ledoit_wolf_shrinkage_cov(
        ret_matrix,
        annualize_factor=TRADING_DAYS_PER_YEAR,
        vol_floor=cfg.vol_floor,
    )

    if weights_override is not None:
        raw_vals = [float(weights_override.get(code, 0.0)) for code in active]
        if any(not math.isfinite(v) for v in raw_vals):
            weights[cfg.cash_etf] = FULL_WEIGHT
            return weights
        raw_arr = np.maximum(0.0, np.array(raw_vals, dtype=float))
        if float(np.sum(raw_arr)) <= 0.0:
            weights[cfg.cash_etf] = FULL_WEIGHT
            return weights
        w_erc = _cap_and_normalize_override(raw_arr, cfg.max_single_weight)
    else:
        w_erc = solve_capped_erc_weights(sigma_ann, cfg.max_single_weight)

    sigma_p = math.sqrt(max(0.0, float(w_erc @ sigma_ann @ w_erc)))
    if not math.isfinite(sigma_p):
        weights[cfg.cash_etf] = FULL_WEIGHT
        return weights

    lam = min(FULL_WEIGHT, cfg.target_vol / max(sigma_p, cfg.vol_floor))
    total_risk = 0.0
    for idx, code in enumerate(active):
        alloc = max(0.0, float(lam * w_erc[idx]))
        weights[code] = alloc
        total_risk += alloc

    weights[cfg.cash_etf] = max(0.0, FULL_WEIGHT - total_risk)
    return weights


def build_h010_backtest_config(
    *,
    capital: int = DEFAULT_CAPITAL,
    rebalance_days: int = DEFAULT_REBALANCE_DAYS,
    no_trade_band: float = DEFAULT_NO_TRADE_BAND,
    cost: CostModel | None = None,
    cash_etf: str = DEFAULT_CASH_ETF,
) -> EtfBacktestConfig:
    """H-010 ETF 포트폴리오 백테스트 체결·비용(매도세 0.0) 설정을 생성한다."""
    resolved_cost = cost or CostModel(
        commission_rate=DEFAULT_COMMISSION_RATE,
        tax_rate_sell=0.0,
        slippage_rate=DEFAULT_SLIPPAGE_RATE,
    )
    return EtfBacktestConfig(
        capital=capital,
        rebalance_days=rebalance_days,
        no_trade_band=no_trade_band,
        cost=resolved_cost,
        cash_etf=cash_etf,
    )


def run_h010_backtest(
    etf_prices: Mapping[str, pd.DataFrame],
    days: Sequence[date],
    *,
    portfolio_config: H010PortfolioConfig | None = None,
    backtest_config: EtfBacktestConfig | None = None,
    weight_fn: Callable[[date], dict[str, float]] | None = None,
) -> BacktestOutput:
    """H-010 장기 추세 + Ledoit-Wolf ERC + 변동성 타게팅 백테스트를 실행한다."""
    p_cfg = portfolio_config or H010PortfolioConfig()
    b_cfg = backtest_config or build_h010_backtest_config(cash_etf=p_cfg.cash_etf)
    resolver = weight_fn or (lambda day: compute_h010_weights(etf_prices, day, p_cfg))
    return run_etf_portfolio_backtest(
        etf_prices,
        days,
        weight_fn=resolver,
        config=b_cfg,
    )
