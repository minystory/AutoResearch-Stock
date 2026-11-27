"""엣지 스트레스 게이트: 플라시보·비용 2배·지터·잔여 알파 4중 판정.

후보 전략을 실전 투입 전에 무작위 기준·가혹 비용·파라미터 지터·시장
베타 제거 잔여 알파로 검증한다. 4개 게이트 전건 통과만 승격 자격을 준다.
"""
from __future__ import annotations

import random
import statistics
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import pandas as pd

from src.backtest.engine import (
    COMMISSION_RATE,
    SLIPPAGE_RATE,
    TAX_RATE_SELL,
    CostModel,
)
from src.backtest.kr_guard import get_sell_tax_rate, is_limit_up
from src.backtest.summary import (
    BacktestOutput,
    TradeRecord,
    compute_summary,
)
from src.research.attribution import AttributionError, decompose_returns
from src.rule_engine.exit import ExitReason

PLACEBO_SEEDS = (7, 17, 29, 43, 59)
COST_MULTIPLIER = 2.0
PLACEBO_CAPITAL = 10_000_000
ALPHA_T_STAT_MIN = 2.0


@dataclass(frozen=True, slots=True)
class EdgeStressReport:
    """4중 스트레스 게이트 판정 결과."""

    strategy: str
    beats_placebo: bool
    cost_2x_positive: bool
    jitter_stable: bool
    residual_alpha_ok: bool
    passed: bool
    details: dict[str, object]


def _sell_cost_for_year(base: CostModel, year: int, year_tax_table: bool) -> CostModel:
    """연도별 매도세 적용 원가 모형(미사용 시 기본 모형)."""
    if not year_tax_table:
        return base
    rate = get_sell_tax_rate(year)
    if rate == base.tax_rate_sell:
        return base
    return CostModel(
        commission_rate=base.commission_rate,
        tax_rate_sell=rate,
        slippage_rate=base.slippage_rate,
    )


def run_placebo_baseline(
    prices: dict[str, pd.DataFrame],
    universe: dict[date, list[str]],
    *,
    entry_prob: float,
    hold_days: int,
    seeds: tuple[int, ...] = PLACEBO_SEEDS,
    cost: CostModel | None = None,
    year_tax_table: bool = True,
) -> dict[str, float]:
    """동일 회전율 무작위 진입 기준선의 중앙값 Sharpe·순수익률.

    D일 종가 판정 → D+1 시가 매수(상한가·0원봉 제외) → 진입+H일 종가 청산.
    `seeds` 고정 시 완전 결정적이다.
    """
    cost = cost or CostModel()
    days = sorted(universe)
    sharpes: list[float] = []
    nets: list[float] = []
    for seed in seeds:
        rng = random.Random(seed)
        cash = float(PLACEBO_CAPITAL)
        holding: tuple[str, int, int, int] | None = None
        pending: tuple[str, int] | None = None
        trades: list[TradeRecord] = []
        fees = 0
        equity = [float(PLACEBO_CAPITAL)]
        for pos, day in enumerate(days):
            if pending is not None and pos > 0:
                code, buy_idx = pending
                pending = None
                df = prices.get(code)
                if df is not None and pd.Timestamp(day) in df.index:
                    raw = int(df.loc[[pd.Timestamp(day)]]["open"].iloc[0])
                    if raw > 0:
                        prev = df[df.index < pd.Timestamp(day)]
                        if not prev.empty and not is_limit_up(
                            df.loc[[pd.Timestamp(day)]].iloc[0], float(prev["close"].iloc[-1])
                        ):
                            buy_price = cost.buy_cost(raw)
                            qty = int(cash // buy_price) if buy_price > 0 else 0
                            if qty > 0:
                                fees += (buy_price - raw) * qty
                                cash -= buy_price * qty
                                exit_idx = buy_idx + hold_days
                                holding = (code, qty, buy_price, exit_idx)
            if holding is not None and pos >= holding[3]:
                code, qty, entry_price, _ = holding
                holding = None
                df = prices.get(code)
                if df is not None and pd.Timestamp(day) in df.index:
                    raw = int(df.loc[[pd.Timestamp(day)]]["close"].iloc[-1])
                    if raw > 0:
                        sell_price = _sell_cost_for_year(
                            cost, day.year, year_tax_table
                        ).sell_cost(raw)
                        fees += (raw - sell_price) * qty
                        cash += sell_price * qty
                        trades.append(
                            TradeRecord(
                                code=code,
                                entry_date=days[buy_idx],
                                exit_date=day,
                                entry_price=entry_price,
                                exit_price=sell_price,
                                exit_reason=ExitReason.TIME_STOP,
                                return_pct=round((sell_price / entry_price - 1.0) * 100, 2),
                                profit_krw=(sell_price - entry_price) * qty,
                            )
                        )
            if holding is None and pending is None and pos + 1 < len(days):
                candidates = sorted(universe.get(day, []))
                if candidates and rng.random() < entry_prob:
                    pending = (rng.choice(candidates), pos + 1)
            held_value = 0
            if holding is not None:
                df = prices.get(holding[0])
                if df is not None and pd.Timestamp(day) in df.index:
                    held_value = int(df.loc[[pd.Timestamp(day)]]["close"].iloc[0]) * holding[1]
                else:
                    held_value = holding[2] * holding[1]
            equity.append(float(cash + held_value))
        summary = compute_summary(equity, trades, days, PLACEBO_CAPITAL, total_fees=fees)
        sharpes.append(summary.sharpe_ratio)
        nets.append(summary.net_return_pct)
    if not sharpes:
        return {"median_sharpe": 0.0, "median_net_return_pct": 0.0}
    return {
        "median_sharpe": float(statistics.median(sharpes)),
        "median_net_return_pct": float(statistics.median(nets)),
    }


def evaluate_edge_stress(
    strategy: str,
    base_output: BacktestOutput,
    market: pd.DataFrame,
    *,
    runner_with_cost: Callable[[CostModel], BacktestOutput],
    jitter_outputs: Sequence[BacktestOutput],
    placebo_summary: Mapping[str, float],
) -> EdgeStressReport:
    """4중 게이트를 평가한다. 전건 충족 시에만 passed=True."""
    base = base_output.summary
    beats = (
        base.sharpe_ratio > placebo_summary["median_sharpe"]
        and base.net_return_pct > placebo_summary["median_net_return_pct"]
    )
    two_x = CostModel(
        commission_rate=COMMISSION_RATE * COST_MULTIPLIER,
        tax_rate_sell=TAX_RATE_SELL,
        slippage_rate=SLIPPAGE_RATE * COST_MULTIPLIER,
    )
    cost_out = runner_with_cost(two_x)
    cost_ok = cost_out.summary.net_return_pct > 0
    jitter_ok = len(jitter_outputs) > 0 and all(
        out.summary.total_profit_krw > 0 and out.summary.total_trades > 0
        for out in jitter_outputs
    )
    alpha_value: float | None = None
    alpha_t: float | None = None
    alpha_error: str | None = None
    try:
        strat_rets = base_output.equity_curve["equity"].pct_change().dropna()
        market_close = market["close"]
        market_by_date = {
            pd.Timestamp(ts).date(): float(price)
            for ts, price in zip(market_close.index, market_close, strict=True)
        }
        common = [d for d in strat_rets.index if d in market_by_date]
        s_vals = [float(strat_rets.loc[d]) for d in common]
        m_series = pd.Series([market_by_date[d] for d in common])
        m_vals = m_series.pct_change().dropna().tolist()
        s_vals = s_vals[-len(m_vals) :] if m_vals else []
        result = decompose_returns(s_vals, {"market": m_vals})
        alpha_value = result.alpha_annualized
        alpha_t = result.alpha_t_stat
    except (AttributionError, ValueError, KeyError) as exc:
        alpha_error = str(exc)
    alpha_ok = (
        alpha_value is not None
        and alpha_value > 0
        and (alpha_t or 0.0) >= ALPHA_T_STAT_MIN
    )
    details: dict[str, object] = {
        "median_sharpe": placebo_summary["median_sharpe"],
        "median_net_return_pct": placebo_summary["median_net_return_pct"],
        "cost_2x_net_return_pct": cost_out.summary.net_return_pct,
        "jitter_profits": [out.summary.total_profit_krw for out in jitter_outputs],
        "alpha_annualized": alpha_value,
        "alpha_t_stat": alpha_t,
        "alpha_error": alpha_error,
    }
    passed = beats and cost_ok and jitter_ok and alpha_ok
    return EdgeStressReport(
        strategy=strategy,
        beats_placebo=beats,
        cost_2x_positive=cost_ok,
        jitter_stable=jitter_ok,
        residual_alpha_ok=alpha_ok,
        passed=passed,
        details=details,
    )
