"""단면 모멘텀 리밸런서: Top-K + 턴오버 버퍼.

D일 종가 스코어 순위로 목표 바스켓을 산정하고 D+1 시가에 체결한다.
기존 보유 종목이 버퍼 순위 이내면 매도하지 않고 유지해 회전율을 억제한다.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from src.backtest.engine import CostModel
from src.backtest.kr_guard import get_sell_tax_rate, is_limit_up
from src.backtest.summary import (
    BacktestOutput,
    TradeRecord,
    build_equity_curve,
    compute_summary,
    empty_output,
)
from src.rule_engine.exit import ExitReason


@dataclass
class _Holding:
    """보유 포지션(수량·평단·진입일)."""

    quantity: int
    entry_price: int
    entry_date: date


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


def run_cross_sectional_backtest(
    prices: dict[str, pd.DataFrame],
    universe: dict[date, list[str]],
    score_panel: pd.DataFrame,
    *,
    top_k: int = 10,
    buffer_rank: int = 25,
    rebalance_days: int = 10,
    capital: int = 10_000_000,
    cost: CostModel | None = None,
    year_tax_table: bool = True,
) -> BacktestOutput:
    """스코어 패널 기반 단면 리밸런싱 백테스트."""
    cost = cost or CostModel()
    days = sorted(universe)
    if not days:
        return empty_output(capital)

    cash = capital
    holdings: dict[str, _Holding] = {}
    trades: list[TradeRecord] = []
    fees = 0
    equity: list[float] = [float(capital)]
    invested_track: list[float] = [0.0]
    pending_sells: list[str] = []
    pending_buys: list[str] = []

    def position_value(day: date) -> int:
        total = 0
        for code, held in holdings.items():
            df = prices.get(code)
            if df is not None and pd.Timestamp(day) in df.index:
                total += int(df.loc[[pd.Timestamp(day)]]["close"].iloc[0]) * held.quantity
            else:
                total += held.entry_price * held.quantity
        return total

    def execute(day: date) -> None:
        """전일 결정된 D+1 체결을 수행한다(상한가·0원봉 제외)."""
        nonlocal cash, fees
        for code in pending_sells:
            holding = holdings.pop(code, None)
            if holding is None:
                continue
            df = prices.get(code)
            if df is None or pd.Timestamp(day) not in df.index:
                holdings[code] = holding
                continue
            raw = int(df.loc[[pd.Timestamp(day)]]["open"].iloc[0])
            if raw <= 0:
                holdings[code] = holding
                continue
            sell_price = _sell_cost_for_year(cost, day.year, year_tax_table).sell_cost(raw)
            fees += (raw - sell_price) * holding.quantity
            cash += sell_price * holding.quantity
            trades.append(
                TradeRecord(
                    code=code,
                    entry_date=holding.entry_date,
                    exit_date=day,
                    entry_price=holding.entry_price,
                    exit_price=sell_price,
                    exit_reason=ExitReason.TIME_STOP,
                    return_pct=round((sell_price / holding.entry_price - 1.0) * 100, 2),
                    profit_krw=(sell_price - holding.entry_price) * holding.quantity,
                )
            )
        pending_sells.clear()
        for code in pending_buys:
            if code in holdings or len(holdings) >= top_k:
                continue
            df = prices.get(code)
            if df is None or pd.Timestamp(day) not in df.index:
                continue
            raw = int(df.loc[[pd.Timestamp(day)]]["open"].iloc[0])
            if raw <= 0:
                continue
            ts = pd.Timestamp(day)
            prev = df[df.index < ts]
            if prev.empty or is_limit_up(df.loc[[ts]].iloc[0], float(prev["close"].iloc[-1])):
                continue
            buy_price = cost.buy_cost(raw)
            notional = int(equity[-1] // top_k)
            qty = min(notional // buy_price, cash // buy_price) if buy_price > 0 else 0
            if qty <= 0:
                continue
            fees += (buy_price - raw) * qty
            cash -= buy_price * qty
            holdings[code] = _Holding(qty, buy_price, day)
        pending_buys.clear()

    rebalance_days_set = {days[i] for i in range(0, len(days), rebalance_days)}
    for pos, day in enumerate(days):
        if pos > 0 and (pending_sells or pending_buys):
            execute(day)
        if day in rebalance_days_set and pos + 1 < len(days):
            ts = pd.Timestamp(day)
            if ts in score_panel.index:
                scores = score_panel.loc[ts].dropna()
                members = [c for c in universe.get(day, []) if c in scores.index]
                ranked = sorted(members, key=lambda c: float(scores.loc[c]), reverse=True)
                rank_of = {code: rank + 1 for rank, code in enumerate(ranked)}
                kept = [
                    code
                    for code in holdings
                    if code in rank_of and rank_of[code] <= buffer_rank
                ]
                newcomers = [code for code in ranked if code not in holdings]
                target = kept + newcomers[: max(0, top_k - len(kept))]
                pending_sells.extend(code for code in holdings if code not in target)
                # 선호 순서 전체를 전달하고 집행 시점에 슬롯·현금 기준으로 채운다.
                # D+1에 체결 불가(상한가·0원봉) 종목은 건너뛰고 다음 순위가 승계한다.
                pending_buys.extend(code for code in newcomers if code not in pending_buys)
        if pos == 0:
            continue
        equity.append(float(cash + position_value(day)))
        invested_track.append(float(position_value(day)))

    last = days[-1]
    liquidated: set[str] = set()
    for code, held in sorted(holdings.items()):
        df_close = _last_close(prices.get(code), last)
        if df_close is None:
            continue
        sell_price = _sell_cost_for_year(cost, last.year, year_tax_table).sell_cost(df_close)
        fees += (df_close - sell_price) * held.quantity
        cash += sell_price * held.quantity
        trades.append(
            TradeRecord(
                code=code,
                entry_date=held.entry_date,
                exit_date=last,
                entry_price=held.entry_price,
                exit_price=sell_price,
                exit_reason=ExitReason.TIME_STOP,
                return_pct=round((sell_price / held.entry_price - 1.0) * 100, 2),
                profit_krw=(sell_price - held.entry_price) * held.quantity,
            )
        )
        liquidated.add(code)
    for code in liquidated:
        del holdings[code]
    equity[-1] = float(cash + position_value(last))
    invested_track[-1] = float(position_value(last))

    summary = compute_summary(equity, trades, days, capital, total_fees=fees)
    return BacktestOutput(
        summary=summary,
        equity_curve=build_equity_curve(days, equity),
        trades=trades,
        invested=tuple(invested_track),
    )


def _last_close(df: pd.DataFrame | None, last: date) -> int | None:
    """최종일 이전 최종 종가(없으면 None)."""
    if df is None:
        return None
    window = df[df.index <= pd.Timestamp(last)]
    if window.empty:
        return None
    return int(window["close"].iloc[-1])
