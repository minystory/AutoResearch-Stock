"""하이브리드 코어 ETF 역변동성 배분, 추세 방어 및 안전자산 스윕 모듈."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Literal

import pandas as pd

CORE_RISK_ETFS: tuple[str, ...] = ("069500", "143850", "152380", "132030")
SAFE_HAVEN_ETFS: tuple[str, ...] = ("130730", "138230")
REGIME_ETF: str = "102110"

_VALID_MODES: tuple[str, ...] = ("static", "defended", "hybrid")
_MIN_VOL_LOOKBACK = 2


@dataclass(frozen=True, slots=True)
class HybridCoreConfig:
    """하이브리드 코어 ETF 목표 비중 산출을 위한 사전 등록 설정."""

    vol_lookback: int = 60
    trend_mom_days: int = 120
    trend_ma_days: int = 200
    max_satellite_weight: float = 0.30
    risk_etfs: tuple[str, ...] = CORE_RISK_ETFS
    safe_haven_etfs: tuple[str, ...] = SAFE_HAVEN_ETFS

    def __post_init__(self) -> None:
        if self.vol_lookback < _MIN_VOL_LOOKBACK:
            raise ValueError("vol_lookback must be >= 2")
        if self.trend_mom_days < 1:
            raise ValueError("trend_mom_days must be >= 1")
        if self.trend_ma_days < 1:
            raise ValueError("trend_ma_days must be >= 1")
        if not 0.0 <= self.max_satellite_weight <= 1.0:
            raise ValueError("max_satellite_weight must be between 0.0 and 1.0")
        if not self.risk_etfs:
            raise ValueError("risk_etfs must not be empty")
        if not self.safe_haven_etfs:
            raise ValueError("safe_haven_etfs must not be empty")


def _slice_closes_upto(
    prices: Mapping[str, pd.DataFrame],
    ticker: str,
    signal_day: date,
) -> pd.Series:
    """기준일(signal_day) 이하의 유효한 종가 시계열만 미래참조 없이 절단한다."""
    frame = prices.get(ticker)
    if frame is None or frame.empty:
        return pd.Series(dtype=float)

    if "close" in frame.columns:
        close_col = "close"
    elif "Close" in frame.columns:
        close_col = "Close"
    else:
        return pd.Series(dtype=float)

    raw_series = frame[close_col]
    if not isinstance(raw_series.index, pd.DatetimeIndex) or raw_series.index.tz is not None:
        idx = pd.DatetimeIndex(pd.to_datetime(raw_series.index, errors="coerce"))
        if idx.tz is not None:
            idx = idx.tz_convert("Asia/Seoul").tz_localize(None)
        valid_idx = ~idx.isna()
        if not bool(valid_idx.any()):
            return pd.Series(dtype=float)
        raw_series = pd.Series(raw_series.to_numpy()[valid_idx], index=idx[valid_idx])

    if not raw_series.index.is_monotonic_increasing:
        raw_series = raw_series.sort_index()

    sliced = raw_series.loc[: pd.Timestamp(signal_day)]
    numeric = pd.to_numeric(sliced, errors="coerce").dropna()
    return numeric[numeric > 0.0].astype(float)


def _compute_inverse_vol_shares(
    closes_by_etf: Mapping[str, pd.Series],
    risk_etfs: tuple[str, ...],
    vol_lookback: int,
) -> dict[str, float]:
    """60일 일간 수익률 표준편차 기반 역변동성 정규화 비중을 계산한다.

    어느 한 위험 ETF라도 변동성 계산 이력이 부족하거나 표준편차가 0 이하이면
    전 위험 ETF 동일 비중으로 안전 폴백한다.
    """
    equal_share = 1.0 / len(risk_etfs)
    inv_vols: dict[str, float] = {}

    for code in risk_etfs:
        closes = closes_by_etf[code]
        returns = closes.pct_change().dropna()
        if len(returns) < vol_lookback:
            return dict.fromkeys(risk_etfs, equal_share)
        vol = float(returns.tail(vol_lookback).std())
        if not math.isfinite(vol) or vol <= 0.0:
            return dict.fromkeys(risk_etfs, equal_share)
        inv_vols[code] = 1.0 / vol

    total_inv_vol = sum(inv_vols.values())
    if not math.isfinite(total_inv_vol) or total_inv_vol <= 0.0:
        return dict.fromkeys(risk_etfs, equal_share)
    return {code: val / total_inv_vol for code, val in inv_vols.items()}


def _is_trend_intact(
    closes: pd.Series,
    trend_mom_days: int,
    trend_ma_days: int,
) -> bool:
    """120일 누적 수익률 > 0 및 종가 >= MA200 추세 유지 여부를 판정한다.

    이력이 부족하면 안전자산으로 대피(False)한다.
    """
    required_bars = max(trend_ma_days, trend_mom_days + 1)
    if len(closes) < required_bars:
        return False

    last_close = float(closes.iloc[-1])
    past_close = float(closes.iloc[-1 - trend_mom_days])
    if not (math.isfinite(last_close) and math.isfinite(past_close)) or past_close <= 0.0:
        return False

    mom_return = (last_close / past_close) - 1.0
    if not math.isfinite(mom_return) or mom_return <= 0.0:
        return False

    ma_value = float(closes.tail(trend_ma_days).mean())
    return math.isfinite(ma_value) and last_close >= ma_value


def compute_core_target_weights(
    prices: Mapping[str, pd.DataFrame],
    signal_day: date,
    *,
    config: HybridCoreConfig | None = None,
    satellite_target_weight: float = 0.0,
    mode: Literal["static", "defended", "hybrid"] = "hybrid",
) -> dict[str, float]:
    """기준일(signal_day) 종가 기준 하이브리드 코어 ETF 목표 비중을 산출한다.

    - static: 위성 목표를 무시하고 5개 자산군 동일 비중(위험 ETF 각 0.20, 안전자산 합 0.20) 반환.
    - defended: 전체 자본(1.0)에 60일 역변동성·추세 방어(120일 수익률<=0 또는 종가<MA200)를 적용해
      탈락 비중을 안전자산 ETF로 균등 이동.
    - hybrid: 코어 위험 예산(1.0 - max_satellite_weight)에 추세 방어를 적용하고,
      미사용 위성 예산((1.0 - core_base_budget) - clamped_satellite_weight)을 안전자산에 스윕.
    """
    if mode not in _VALID_MODES:
        raise ValueError(f"Unsupported core mode: {mode!r}")
    if not math.isfinite(satellite_target_weight):
        raise ValueError("satellite_target_weight must be finite")

    cfg = config if config is not None else HybridCoreConfig()

    if mode == "static":
        bucket_weight = 1.0 / (len(cfg.risk_etfs) + 1)
        safe_weight = bucket_weight / len(cfg.safe_haven_etfs)
        static_weights = dict.fromkeys(cfg.risk_etfs, bucket_weight)
        for code in cfg.safe_haven_etfs:
            static_weights[code] = safe_weight
        return static_weights

    core_base_budget = 1.0 - cfg.max_satellite_weight if mode == "hybrid" else 1.0
    max_satellite_budget = 1.0 - core_base_budget
    clamped_satellite = min(max(0.0, float(satellite_target_weight)), max_satellite_budget)
    sweep_budget = max(0.0, max_satellite_budget - clamped_satellite)

    closes_by_etf = {code: _slice_closes_upto(prices, code, signal_day) for code in cfg.risk_etfs}
    inv_vol_shares = _compute_inverse_vol_shares(closes_by_etf, cfg.risk_etfs, cfg.vol_lookback)

    weights: dict[str, float] = {}
    defended_budget = 0.0
    for code in cfg.risk_etfs:
        base_weight = core_base_budget * inv_vol_shares[code]
        if _is_trend_intact(closes_by_etf[code], cfg.trend_mom_days, cfg.trend_ma_days):
            weights[code] = base_weight
        else:
            weights[code] = 0.0
            defended_budget += base_weight

    safe_haven_total = defended_budget + sweep_budget
    per_safe_haven = safe_haven_total / len(cfg.safe_haven_etfs)
    for code in cfg.safe_haven_etfs:
        weights[code] = per_safe_haven

    return weights
