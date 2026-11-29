"""단면 모멘텀 리밸런서: Top-K + 턴오버 버퍼.

D일 종가 스코어 순위로 목표 바스켓을 산정하고 D+1 시가에 체결한다.
기존 보유 종목이 버퍼 순위 이내면 매도하지 않고 유지해 회전율을 억제한다.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Literal

import pandas as pd

from src.backtest.engine import CostModel
from src.backtest.kr_guard import get_sell_tax_rate, is_limit_up, is_open_limit_up
from src.backtest.summary import (
    BacktestOutput,
    TradeRecord,
    build_equity_curve,
    compute_summary,
    empty_output,
)
from src.rule_engine.exit import ExitReason

MIN_VOL_OBSERVATIONS = 2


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


def _equal_weights(codes: list[str]) -> dict[str, float]:
    """대상 종목 동일가중(합계 1.0)."""
    if not codes:
        return {}
    weight = 1.0 / len(codes)
    return dict.fromkeys(codes, weight)


def _inverse_vol_weights(  # noqa: PLR0911 — 입력 결측마다 동일가중 후퇴
    prices: dict[str, pd.DataFrame],
    codes: list[str],
    signal_day: date,
    vol_lookback: int,
) -> dict[str, float]:
    """신호일까지의 변동성 역수 가중치(룩어헤드 없음).

    관측치 부족·0 변동성·비유한 값이 하나라도 있으면 동일가중으로
    안전하게 후퇴한다.
    """
    if not codes:
        return {}
    if vol_lookback < MIN_VOL_OBSERVATIONS:
        return _equal_weights(codes)
    ts = pd.Timestamp(signal_day)
    volatilities: dict[str, float] = {}
    for code in codes:
        df = prices.get(code)
        if df is None:
            return _equal_weights(codes)
        window = df.loc[:ts]
        if len(window) <= vol_lookback:
            return _equal_weights(codes)
        returns = window["close"].pct_change().tail(vol_lookback).dropna()
        if len(returns) < MIN_VOL_OBSERVATIONS:
            return _equal_weights(codes)
        volatility = float(returns.std())
        if not math.isfinite(volatility) or volatility <= 0.0:
            return _equal_weights(codes)
        volatilities[code] = volatility
    inverse = {code: 1.0 / vol for code, vol in volatilities.items()}
    total = sum(inverse.values())
    if total <= 0.0:
        return _equal_weights(codes)
    return {code: value / total for code, value in inverse.items()}


def _open_mark_value(
    prices: dict[str, pd.DataFrame],
    holdings: Mapping[str, _Holding],
    day: date,
) -> float:
    """당일 시가 기준 보유 평가액(시가 없으면 진입가)."""
    ts = pd.Timestamp(day)
    total = 0.0
    for code, held in holdings.items():
        df = prices.get(code)
        if df is not None and ts in df.index:
            raw = int(df.loc[[ts]]["open"].iloc[0])
            if raw > 0:
                total += float(raw * held.quantity)
                continue
        total += float(held.entry_price * held.quantity)
    return total


def run_cross_sectional_backtest(  # noqa: PLR0912, PLR0913, PLR0915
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
    limit_up_mode: Literal["close", "open"] = "close",
    regime_exposure: Mapping[date, float] | None = None,
    weight_scheme: Literal["equal", "inv_vol"] = "equal",
    vol_lookback: int = 20,
) -> BacktestOutput:
    """스코어 패널 기반 단면 리밸런싱 백테스트."""
    if limit_up_mode not in ("close", "open"):
        raise ValueError(f"unsupported limit_up_mode: {limit_up_mode}")
    if weight_scheme not in ("equal", "inv_vol"):
        raise ValueError(f"unsupported weight_scheme: {weight_scheme}")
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
    pending_weights: dict[str, float] = {}
    pending_target_exp = 1.0
    diagnostics: dict[str, int] = {
        "skipped_price_exceeds_slot": 0,
        "skipped_limit_up": 0,
        "skipped_halted": 0,
        "rebalance_count": 0,
    }

    def position_value(day: date) -> int:
        total = 0
        for code, held in holdings.items():
            df = prices.get(code)
            if df is not None and pd.Timestamp(day) in df.index:
                total += int(df.loc[[pd.Timestamp(day)]]["close"].iloc[0]) * held.quantity
            else:
                total += held.entry_price * held.quantity
        return total

    def execute(day: date) -> None:  # noqa: PLR0912, PLR0915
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
        target_equity = equity[-1] * pending_target_exp
        buy_budget = (
            max(0.0, target_equity - _open_mark_value(prices, holdings, day))
            if regime_exposure is not None
            else float(cash)
        )
        spent = 0.0
        for code in pending_buys:
            if code in holdings or len(holdings) >= top_k:
                continue
            df = prices.get(code)
            if df is None or pd.Timestamp(day) not in df.index:
                continue
            raw = int(df.loc[[pd.Timestamp(day)]]["open"].iloc[0])
            if raw <= 0:
                diagnostics["skipped_halted"] += 1
                continue
            ts = pd.Timestamp(day)
            prev = df[df.index < ts]
            if prev.empty:
                continue
            entry_row = df.loc[[ts]].iloc[0]
            prev_close = float(prev["close"].iloc[-1])
            blocked = (
                is_open_limit_up(entry_row, prev_close)
                if limit_up_mode == "open"
                else is_limit_up(entry_row, prev_close)
            )
            if blocked:
                diagnostics["skipped_limit_up"] += 1
                continue
            buy_price = cost.buy_cost(raw)
            if weight_scheme == "inv_vol" and code in pending_weights:
                notional = int(target_equity * pending_weights[code])
            else:
                notional = int(target_equity // top_k)
            if buy_price > notional:
                diagnostics["skipped_price_exceeds_slot"] += 1
                continue
            qty = min(notional // buy_price, cash // buy_price) if buy_price > 0 else 0
            if regime_exposure is not None and buy_price > 0:
                remaining = int(max(0.0, buy_budget - spent))
                qty = min(qty, remaining // buy_price)
            if qty <= 0:
                continue
            fees += (buy_price - raw) * qty
            cash -= buy_price * qty
            spent += float(buy_price * qty)
            holdings[code] = _Holding(qty, buy_price, day)
        pending_buys.clear()
        pending_weights.clear()

    rebalance_days_set = {days[i] for i in range(0, len(days), rebalance_days)}
    for pos, day in enumerate(days):
        if pos > 0 and (pending_sells or pending_buys):
            execute(day)
        if day in rebalance_days_set and pos + 1 < len(days):
            ts = pd.Timestamp(day)
            if ts in score_panel.index:
                diagnostics["rebalance_count"] += 1
                target_exp = 1.0
                if regime_exposure is not None:
                    target_exp = float(regime_exposure.get(day, 1.0))
                    if not math.isfinite(target_exp) or not 0.0 <= target_exp <= 1.0:
                        raise ValueError(
                            "regime_exposure values must be finite in [0.0, 1.0]"
                        )
                pending_target_exp = target_exp
                if target_exp <= 0.0:
                    # 방어 국면: 보유 전량을 D+1 시가에 청산하고 신규 매수를 막는다.
                    pending_sells.extend(
                        code for code in holdings if code not in pending_sells
                    )
                    pending_buys.clear()
                    pending_weights.clear()
                else:
                    scores = score_panel.loc[ts].dropna()
                    members = [c for c in universe.get(day, []) if c in scores.index]
                    ranked = sorted(
                        members, key=lambda c: float(scores.loc[c]), reverse=True
                    )
                    rank_of = {
                        code: rank + 1 for rank, code in enumerate(ranked)
                    }
                    kept = [
                        code
                        for code in holdings
                        if code in rank_of and rank_of[code] <= buffer_rank
                    ]
                    newcomers = [code for code in ranked if code not in holdings]
                    target = kept + newcomers[: max(0, top_k - len(kept))]
                    pending_sells.extend(
                        code
                        for code in holdings
                        if code not in target and code not in pending_sells
                    )
                    # 선호 순서 전체를 전달하고 집행 시점에 슬롯·현금 기준으로 채운다.
                    # D+1에 체결 불가(상한가·0원봉) 종목은 건너뛰고 다음 순위가 승계한다.
                    pending_buys.extend(
                        code for code in newcomers if code not in pending_buys
                    )
                    pending_weights = (
                        _inverse_vol_weights(prices, target, day, vol_lookback)
                        if weight_scheme == "inv_vol"
                        else {}
                    )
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
        diagnostics=diagnostics,
    )


def _last_close(df: pd.DataFrame | None, last: date) -> int | None:
    """최종일 이전 최종 종가(없으면 None)."""
    if df is None:
        return None
    window = df[df.index <= pd.Timestamp(last)]
    if window.empty:
        return None
    return int(window["close"].iloc[-1])
