"""Rank IC 및 5분위 스프레드 Fast-Fail 하네스.

신호 스코어의 순수 예측력을 백테스트 전에 거른다. 미래 수익률은
D일 종가 스코어에 대해 D+1 시가 진입 → D+1+H 종가 청산으로 계산해
룩어헤드를 원천 차단한다.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import pandas as pd

from src.backtest.kr_guard import is_limit_up, is_open_limit_up

FAST_FAIL_MIN_ABS_IC = 0.02
FAST_FAIL_MIN_ABS_T_STAT = 2.0
TRADING_DAYS_PER_YEAR = 252
MIN_QUINTILE_GROUPS = 2
MIN_MONO_GROUPS = 3
MIN_HAC_OBSERVATIONS = 2
LimitUpMode = Literal["close", "open"]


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
    hac_t_stat: float = 0.0
    monotonicity: float = 0.0


@dataclass(frozen=True, slots=True)
class FactorIcReport:
    """팩터 전체 기간 집계와 Fast-Fail 판정."""

    factor_name: str
    horizons: tuple[HorizonIcMetrics, ...]
    passed_fast_fail: bool


def compute_forward_returns(
    prices: dict[str, pd.DataFrame],
    horizon: int,
    *,
    limit_up_mode: LimitUpMode = "close",
) -> pd.DataFrame:
    """D일 스코어용 미래 수익률(D+1 시가 → D+1+H 종가)을 계산한다.

    D+1 봉이 없거나 D+1+H 봉이 없으면 NaN이다. D+1 시가가 0 이하(거래정지)이거나
    D+1 진입이 상한가로 차단되면 실제 매수 불가이므로 NaN 처리한다.
    ``limit_up_mode="close"``는 기존 D+1 종가 기준 판정을 유지하고,
    ``"open"``은 D+1 시가 기준 판정으로 룩어헤드를 제거한다.
    """
    if limit_up_mode not in ("close", "open"):
        raise ValueError(f"unsupported limit_up_mode: {limit_up_mode}")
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
            entry_row = df.iloc[entry_pos]
            prev_close = float(closes.iloc[i])
            blocked = (
                is_open_limit_up(entry_row, prev_close)
                if limit_up_mode == "open"
                else is_limit_up(entry_row, prev_close)
            )
            if blocked:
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


def _newey_west_t_stat(values: Sequence[float], max_lag: int) -> float:
    """Newey-West(Bartlett) HAC 보정 t-통계량을 계산한다.

    겹치는 미래 수익률(H=5/10/20)로 일별 IC가 양의 자기상관을 가지면
    순수 i.i.d. t-통계량은 과대추정된다. 장기분산
    ``omega^2 = gamma0 + 2 * sum(w_l * gamma_l)``을 사용해 보정한다.
    표본 부족·상수열·비양수 장기분산은 0.0으로 fail-closed 한다.
    """
    n = len(values)
    if n < MIN_HAC_OBSERVATIONS:
        return 0.0
    mean = sum(values) / n
    deviations = [value - mean for value in values]
    gamma0 = sum(dev * dev for dev in deviations) / n
    if gamma0 <= 0.0:
        return 0.0
    lag = min(max(0, max_lag), n - 2)
    omega = gamma0
    for offset in range(1, lag + 1):
        gamma = (
            sum(
                deviations[pos] * deviations[pos - offset]
                for pos in range(offset, n)
            )
            / n
        )
        weight = 1.0 - offset / (lag + 1)
        omega += 2.0 * weight * gamma
    if omega <= 0.0:
        # 음의 자기공분산이 누적된 경우 표본분산으로 안전하게 후퇴한다.
        omega = gamma0
    if omega <= 0.0:
        return 0.0
    return float(mean / math.sqrt(omega / n))


def _quintile_monotonicity(scores: pd.Series, rets: pd.Series) -> float | None:
    """당일 5분위 평균수익률의 단조성(Spearman)을 계산한다.

    분위 그룹이 3개 미만이거나 상관이 계산 불가하면 None을 돌려준다.
    """
    ranks = scores.rank()
    try:
        groups = pd.qcut(ranks, 5, labels=False, duplicates="drop")
    except ValueError:
        return None
    if groups.nunique() < MIN_MONO_GROUPS:
        return None
    mean_by_group = rets.groupby(groups).mean().sort_index()
    if len(mean_by_group) < MIN_MONO_GROUPS:
        return None
    group_idx = pd.Series(
        [float(index) for index in mean_by_group.index],
        index=mean_by_group.index,
    )
    correlation = mean_by_group.rank().corr(group_idx.rank())
    if pd.isna(correlation):
        return None
    return float(correlation)


def _hac_max_lag(horizon: int, n: int) -> int:
    """겹치는 MA(horizon-1) 수익률을 보정하는 HAC 최대 시차.

    H=1은 자기상관이 없으므로 0, H>1은 이론적 겹침(2*(H-1))과
    표본 크기 기반 Newey-West 규칙을 함께 고려한다. n<=2는 0이다.
    """
    if n <= MIN_HAC_OBSERVATIONS or horizon <= 1:
        return 0
    data_dependent = int(4.0 * (n / 100.0) ** (2.0 / 9.0))
    return min(n - 2, max(2 * (horizon - 1), data_dependent))


def _summarize(
    horizon: int,
    ics: list[float],
    spreads: list[float],
    monotonicities: list[float],
) -> HorizonIcMetrics:
    """일별 IC·스프레드·단조성 목록을 집계한다. 표본 부족 시 0.0."""
    n = len(ics)
    if n == 0:
        return HorizonIcMetrics(horizon, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    mean_ic = sum(ics) / n
    if n > 1:
        variance = sum((v - mean_ic) ** 2 for v in ics) / (n - 1)
        ic_std = math.sqrt(variance)
    else:
        ic_std = 0.0
    ic_ir = mean_ic / ic_std * math.sqrt(TRADING_DAYS_PER_YEAR) if ic_std > 0 else 0.0
    ic_t_stat = mean_ic / (ic_std / math.sqrt(n)) if ic_std > 0 else 0.0
    hac_t_stat = _newey_west_t_stat(
        ics, max_lag=_hac_max_lag(horizon, n)
    )
    spread = sum(spreads) / len(spreads) if spreads else 0.0
    monotonicity = (
        sum(monotonicities) / len(monotonicities) if monotonicities else 0.0
    )
    return HorizonIcMetrics(
        horizon,
        n,
        mean_ic,
        ic_std,
        ic_ir,
        ic_t_stat,
        spread,
        hac_t_stat,
        monotonicity,
    )


def evaluate_factor_ic(  # noqa: PLR0913 — 기존 공개 계약 유지
    factor_name: str,
    factor_panel: pd.DataFrame,
    prices: dict[str, pd.DataFrame],
    *,
    horizons: tuple[int, ...] = (1, 5, 10, 20),
    min_cross_section: int = 10,
    expected_sign: int = 0,
    use_hac: bool = False,
    limit_up_mode: LimitUpMode = "close",
) -> FactorIcReport:
    """팩터 패널의 횡단면 Rank IC를 기간별로 집계한다.

    일자별 교집합 종목이 `min_cross_section` 미만이거나 스코어·수익률
    표준편차가 0이면 해당 일자를 건너뛴다(NaN 전파 없음).
    기본값(``expected_sign=0, use_hac=False``)은 기존 iid t-통계량과
    절댓값 기준 Fast-Fail을 그대로 유지한다. ``use_hac=True``이면
    Newey-West HAC t-통계량과 사전 등록 방향(``expected_sign``)을 쓴다.
    """
    if expected_sign not in (-1, 0, 1):
        raise ValueError("expected_sign must be one of -1, 0, 1")
    results: list[HorizonIcMetrics] = []
    for horizon in horizons:
        forward = compute_forward_returns(
            prices, horizon, limit_up_mode=limit_up_mode
        )
        ics: list[float] = []
        spreads: list[float] = []
        monotonicities: list[float] = []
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
            monotonicity = _quintile_monotonicity(score_vec, ret_vec)
            if monotonicity is not None:
                monotonicities.append(monotonicity)
        results.append(_summarize(horizon, ics, spreads, monotonicities))
    def _uses_threshold(metrics: HorizonIcMetrics) -> bool:
        t_stat = metrics.hac_t_stat if use_hac else metrics.ic_t_stat
        if expected_sign == 1:
            return (
                metrics.mean_ic >= FAST_FAIL_MIN_ABS_IC
                and t_stat >= FAST_FAIL_MIN_ABS_T_STAT
            )
        if expected_sign == -1:
            return (
                metrics.mean_ic <= -FAST_FAIL_MIN_ABS_IC
                and t_stat <= -FAST_FAIL_MIN_ABS_T_STAT
            )
        return (
            abs(metrics.mean_ic) >= FAST_FAIL_MIN_ABS_IC
            and abs(t_stat) >= FAST_FAIL_MIN_ABS_T_STAT
        )

    passed = any(_uses_threshold(metrics) for metrics in results)
    return FactorIcReport(factor_name, tuple(results), passed)
