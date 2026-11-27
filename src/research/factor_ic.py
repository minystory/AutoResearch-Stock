"""Rank IC 및 5분위 스프레드 Fast-Fail 하네스.

신호 스코어의 순수 예측력을 백테스트 전에 거른다. 미래 수익률은
D일 종가 스코어에 대해 D+1 시가 진입 → D+1+H 종가 청산으로 계산해
룩어헤드를 원천 차단한다.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd

from src.backtest.kr_guard import is_limit_up

FAST_FAIL_MIN_ABS_IC = 0.02
FAST_FAIL_MIN_ABS_T_STAT = 2.0
TRADING_DAYS_PER_YEAR = 252
MIN_QUINTILE_GROUPS = 2


@dataclass(frozen=True, slots=True)
class HorizonIcMetrics:
    """단일 보유 기간의 횡단면 예측력 집계."""

    horizon: int
    days_evaluated: int
    mean_ic: float
    ic_std: float
    ic_ir: float
    ic_t_stat: float
    q5_minus_q1_bps: float


@dataclass(frozen=True, slots=True)
class FactorIcReport:
    """팩터 전체 기간 집계와 Fast-Fail 판정."""

    factor_name: str
    horizons: tuple[HorizonIcMetrics, ...]
    passed_fast_fail: bool


def compute_forward_returns(
    prices: dict[str, pd.DataFrame], horizon: int
) -> pd.DataFrame:
    """D일 스코어용 미래 수익률(D+1 시가 → D+1+H 종가)을 계산한다.

    D+1 봉이 없거나 D+1+H 봉이 없으면 NaN이다. D+1 시가가 0 이하(거래정지)이거나
    D+1 종가가 상한가이면 실제 매수 불가이므로 NaN 처리한다.
    """
    series: dict[str, pd.Series] = {}
    for code, df in prices.items():
        values: dict[pd.Timestamp, float] = {}
        closes = df["close"]
        opens = df["open"]
        for i in range(len(df)):
            entry_pos = i + 1
            exit_pos = i + 1 + horizon
            if exit_pos >= len(df):
                continue
            entry_open = float(opens.iloc[entry_pos])
            if entry_open <= 0:
                values[df.index[i]] = float("nan")
                continue
            if is_limit_up(df.iloc[entry_pos], float(closes.iloc[i])):
                values[df.index[i]] = float("nan")
                continue
            exit_close = float(closes.iloc[exit_pos])
            values[df.index[i]] = exit_close / entry_open - 1.0
        series[code] = pd.Series(values)
    return pd.DataFrame(series).sort_index()


def _quintile_spread_bps(scores: pd.Series, rets: pd.Series) -> float | None:
    """당일 5분위 스프레드(Q5 - Q1, bps). 분위 불가 시 None."""
    ranks = scores.rank()
    try:
        groups = pd.qcut(ranks, 5, labels=False, duplicates="drop")
    except ValueError:
        return None
    if groups.nunique() < MIN_QUINTILE_GROUPS:
        return None
    excess = rets - rets.mean()
    top = excess[groups == groups.max()].mean()
    bottom = excess[groups == groups.min()].mean()
    if pd.isna(top) or pd.isna(bottom):
        return None
    return float((top - bottom) * 10_000.0)


def _summarize(horizon: int, ics: list[float], spreads: list[float]) -> HorizonIcMetrics:
    """일별 IC·스프레드 목록을 집계한다. 표본 부족 시 0.0으로 fail-closed."""
    n = len(ics)
    if n == 0:
        return HorizonIcMetrics(horizon, 0, 0.0, 0.0, 0.0, 0.0, 0.0)
    mean_ic = sum(ics) / n
    if n > 1:
        variance = sum((v - mean_ic) ** 2 for v in ics) / (n - 1)
        ic_std = math.sqrt(variance)
    else:
        ic_std = 0.0
    ic_ir = mean_ic / ic_std * math.sqrt(TRADING_DAYS_PER_YEAR) if ic_std > 0 else 0.0
    ic_t_stat = mean_ic / (ic_std / math.sqrt(n)) if ic_std > 0 else 0.0
    spread = sum(spreads) / len(spreads) if spreads else 0.0
    return HorizonIcMetrics(horizon, n, mean_ic, ic_std, ic_ir, ic_t_stat, spread)


def evaluate_factor_ic(
    factor_name: str,
    factor_panel: pd.DataFrame,
    prices: dict[str, pd.DataFrame],
    *,
    horizons: tuple[int, ...] = (1, 5, 10, 20),
    min_cross_section: int = 10,
) -> FactorIcReport:
    """팩터 패널의 횡단면 Rank IC를 기간별로 집계한다.

    일자별 교집합 종목이 `min_cross_section` 미만이거나 스코어·수익률
    표준편차가 0이면 해당 일자를 건너뛴다(NaN 전파 없음).
    """
    results: list[HorizonIcMetrics] = []
    for horizon in horizons:
        forward = compute_forward_returns(prices, horizon)
        ics: list[float] = []
        spreads: list[float] = []
        for day in factor_panel.index:
            ts = pd.Timestamp(day)
            if ts not in forward.index:
                continue
            scores = factor_panel.loc[day].dropna()
            rets = forward.loc[ts].dropna()
            common = scores.index.intersection(rets.index)
            if len(common) < min_cross_section:
                continue
            score_vec = scores.loc[common].astype(float)
            ret_vec = rets.loc[common].astype(float)
            if score_vec.std() == 0 or ret_vec.std() == 0:
                continue
            ic = float(score_vec.rank().corr(ret_vec.rank()))
            if pd.isna(ic):
                continue
            ics.append(ic)
            spread = _quintile_spread_bps(score_vec, ret_vec)
            if spread is not None:
                spreads.append(spread)
        results.append(_summarize(horizon, ics, spreads))
    passed = any(
        abs(m.mean_ic) >= FAST_FAIL_MIN_ABS_IC
        and abs(m.ic_t_stat) >= FAST_FAIL_MIN_ABS_T_STAT
        for m in results
    )
    return FactorIcReport(factor_name, tuple(results), passed)
