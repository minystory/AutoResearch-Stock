"""S-003 live-fidelity 벤치마크·비용 비교기 (신호 로직 변경 없음)."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

import pandas as pd

from src.rule_engine.s003_proxy import MIN_HISTORY_BARS, signal_s003

FIXED_BENCHMARK_CODES = ("005930", "000660", "005380", "000270", "035420")
QUANTITY = 10
FEE_RATE = 0.000176923
TAX_RATE = 0.0018
SLIPPAGE_RATE = 0.0005
HOLD_DAYS = 20
STOP_LOSS_PCT = 0.07


def fixed_lot_quantity() -> int:
    """실전 S-003과 동일한 고정 주문 수량."""
    return QUANTITY


def benchmark_return_20d(
    closes: Mapping[str, pd.Series],
    asof: date,
    lookback: int = 20,
) -> float | None:
    """실전 S-003 벤치마크: 고정 5종목 종가 단순평균 지수의 20일 수익률(%)."""
    now: list[float] = []
    then: list[float] = []
    for code in FIXED_BENCHMARK_CODES:
        series = closes.get(code)
        if series is None:
            return None
        sub = series[series.index <= pd.Timestamp(asof)]
        if len(sub) < lookback + 1:
            return None
        now.append(float(sub.iloc[-1]))
        then.append(float(sub.iloc[-lookback - 1]))
    return (sum(now) / len(now) / (sum(then) / len(then)) - 1.0) * 100.0


def net_pnl(entry_open: float, exit_close: float, qty: int = QUANTITY) -> float:
    """position_tracker.py의 체결·수수료·세금·슬리피지 규칙으로 계산한 순손익."""
    actual_entry = round(entry_open * (1.0 + SLIPPAGE_RATE), 2)
    actual_exit = round(exit_close * (1.0 - SLIPPAGE_RATE), 2)
    buy_fee = round(actual_entry * qty * FEE_RATE, 2)
    sell_fee = round(actual_exit * qty * FEE_RATE, 2)
    tax = round(actual_exit * qty * TAX_RATE, 2)
    gross = round((actual_exit - actual_entry) * qty, 2)
    return round(gross - buy_fee - sell_fee - tax, 2)


@dataclass(frozen=True, slots=True)
class FidelityTrade:
    """live-fidelity 재현에서 발생한 왕복 거래 1건."""

    code: str
    entry_date: date
    exit_date: date
    entry_open: float
    exit_close: float
    net_pnl: float


@dataclass(frozen=True, slots=True)
class FidelityResult:
    """live-fidelity 재현 결과 요약."""

    trades: tuple[FidelityTrade, ...]
    net_pnl: float
    return_pct: float


def _entry_open_for(
    df: pd.DataFrame,
    days: list[date],
    i: int,
    idx: int,
    bench: float | None,
) -> tuple[date, float, int] | None:
    """다음 거래일 시가 진입 정보. 신호가 없으면 None."""
    if i + 1 >= len(days):
        return None
    history = df.iloc[: idx + 1]
    if len(history) < MIN_HISTORY_BARS or bench is None:
        return None
    if signal_s003(history, bench) != "BUY":
        return None
    next_ts = pd.Timestamp(days[i + 1])
    if next_ts not in df.index:
        return None
    entry_open = float(df.loc[next_ts, "open"])
    if entry_open <= 0:
        return None
    return days[i + 1], entry_open, int(df.index.get_loc(next_ts))


def run_fixed_lot(
    prices: Mapping[str, pd.DataFrame],
    start: date,
    end: date,
    capital: float = 10_000_000.0,
) -> FidelityResult:
    """고정 5종목·고정 10주·실전 비용으로 S-003을 재현한다.

    신호는 변경되지 않은 s003_proxy를 재사용하고, 엔진 백테스트와 달리
    사이징(고정 10주)과 실전 비용 모델만 다르다.
    """
    missing = [code for code in FIXED_BENCHMARK_CODES if code not in prices]
    if missing:
        raise ValueError(f"missing fixed benchmark symbols: {missing}")

    closes = {code: prices[code]["close"] for code in FIXED_BENCHMARK_CODES}
    days = sorted(
        {
            ts.date()
            for code in FIXED_BENCHMARK_CODES
            for ts in prices[code].index
            if start <= ts.date() <= end
        }
    )
    open_pos: dict[str, tuple[date, float, int]] = {}
    trades: list[FidelityTrade] = []

    def close_trade(code: str, day: date, close: float) -> None:
        entry_date, entry_open, _ = open_pos.pop(code)
        trades.append(
            FidelityTrade(
                code=code,
                entry_date=entry_date,
                exit_date=day,
                entry_open=entry_open,
                exit_close=close,
                net_pnl=net_pnl(entry_open, close, QUANTITY),
            )
        )

    for i, day in enumerate(days):
        bench = benchmark_return_20d(closes, day)
        for code in FIXED_BENCHMARK_CODES:
            df = prices[code]
            ts = pd.Timestamp(day)
            if ts not in df.index:
                continue
            idx = int(df.index.get_loc(ts))

            if code in open_pos:
                _, entry_open, entry_idx = open_pos[code]
                close = float(df["close"].iloc[idx])
                held = idx - entry_idx
                # 실전은 슬리피지가 반영된 실제 진입가를 손절 기준으로 쓴다.
                stop_ref = entry_open * (1.0 + SLIPPAGE_RATE) * (1.0 - STOP_LOSS_PCT)
                if close <= stop_ref or held >= HOLD_DAYS:
                    close_trade(code, day, close)
                continue

            entry = _entry_open_for(df, days, i, idx, bench)
            if entry is not None:
                open_pos[code] = entry

    for code in list(open_pos):
        window = prices[code][prices[code].index <= pd.Timestamp(days[-1])]
        if window.empty:
            continue
        close_trade(code, window.index[-1].date(), float(window["close"].iloc[-1]))

    total = round(sum(t.net_pnl for t in trades), 2)
    return FidelityResult(
        trades=tuple(trades),
        net_pnl=total,
        return_pct=round(total / capital * 100.0, 2),
    )
