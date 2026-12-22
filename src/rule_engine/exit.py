"""
AutoResearchStock — Exit rule engine (LEGACY_RULE_ENGINE — 연구 호환 동결, ADR-040).

주의: 실전 신규 연동에는 `trading_engine/`(V2) SSOT 및 `V2StrategyAdapter`를 사용합니다.
이 모듈은 `ExitReason` 등 연구·백테스트·테스트 호환을 위해 삭제하지 않고 동결 유지합니다.

Exit priority (highest to lowest):
  1. Stop-loss     — CCI(9) < -150 or price < MA20 * 0.93
  2. Take-profit   — CCI(9) > +150 or price > MA20 * 1.07
  3. Time stop     — held more than N days without reaching TP/SL
  4. Trend-exhaust — CCI(9) crosses below +100 after being above; ADX < 20

The highest-priority exit that triggers is returned. If none trigger, return None.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import NamedTuple

import pandas as pd

from src.indicators.technical import adx, cci


class ExitReason(Enum):
    """Reason for exiting a position, ordered by priority (highest first)."""

    STOP_LOSS = "stop_loss"
    TAKE_PROFIT = "take_profit"
    TIME_STOP = "time_stop"
    TREND_EXHAUST = "trend_exhaust"
    EARLY_FAIL = "early_fail"
    PORTFOLIO_STOP = "portfolio_stop"
    TP1_PARTIAL = "tp1_partial"
    TRAILING_STOP = "trailing_stop"
    TP1_BAILOUT = "tp1_bailout"


@dataclass(frozen=True)
class PositionTrailState:
    """보유 포지션별 TP1 래치 및 트레일링 스탑 상태 (영속화 대상)."""

    peak_close: float = 0.0
    tp1_taken: bool = False
    trail_level: float | None = None
    entry_atr_pct: float | None = None


class Position(NamedTuple):
    """A currently held position."""

    code: str
    entry_date: date
    entry_price: int
    quantity: int
    current_price: int | None = None


class ExitSignal(NamedTuple):
    """An exit decision with reason and price."""

    reason: ExitReason
    exit_price: int
    sell_ratio: float = 1.0


def evaluate_exit(
    position: Position,
    features: pd.DataFrame,
    hold_limit: int = 20,
    sl_pct: float = 0.03,
    tp_pct: float = 0.10,
    cci_period: int = 9,
    atr_mult_sl: float = 2.0,
    atr_mult_tp: float = 3.0,
    entry_type: str = "OVERSOLD",
    adx_at_entry: float = 0.0,
    days_held: int = 0,
    fixed_sl_only: bool = False,
    trading_bars_time_stop: bool = False,
) -> ExitSignal | None:
    """Evaluate all 4 exit types and return the highest-priority triggered exit.

    Args:
        position: The current held position.
        features: OHLCV DataFrame with at least 60 rows of history.
        hold_limit: Maximum holding days before time-stop exit.
        atr_mult_sl: ATR multiplier for stop-loss distance.
        atr_mult_tp: ATR multiplier for take-profit distance.

    Returns:
        ExitSignal if any exit triggers, None to hold.
    """
    if len(features) < 60:
        return None

    current_price = position.current_price or int(features["close"].iloc[-1])
    entry_price = position.entry_price
    atr_val = _get_atr(features)

    # Priority 1: Stop-loss
    sl = _check_stop_loss(current_price, entry_price, features, atr_val, atr_mult_sl, sl_pct, cci_period, fixed_sl_only)
    if sl is not None:
        return sl

    tp = _check_take_profit(current_price, entry_price, features, atr_val, atr_mult_tp, tp_pct, cci_period)
    if tp is not None:
        return tp

    # Priority 3: Time stop
    ts = _check_time_stop(
        position, features, hold_limit, trading_bars=trading_bars_time_stop
    )
    if ts is not None:
        return ts

    # Priority 4: Trend exhaustion
    te = _check_trend_exhaust(features, cci_period, entry_type, adx_at_entry, days_held)
    if te is not None:
        return te

    return None


def evaluate_exit_with_trail(  # noqa: PLR0911, PLR0913
    position: Position,
    features: pd.DataFrame,
    trail_state: PositionTrailState | None,
    *,
    tp1_sell_ratio: float,
    trail_atr_mult: float | None = None,
    tp1_require_net_profit: bool = False,
    tp1_cost_buffer_pct: float = 0.008,
    cci_exit: float = 100.0,
    min_hold_bars_for_tp: int = 1,
    hold_limit: int = 20,
    sl_pct: float = 0.03,
    cci_period: int = 9,
    atr_mult_sl: float = 2.0,
    entry_type: str = "OVERSOLD",
    adx_at_entry: float = 0.0,
    days_held: int = 0,
    fixed_sl_only: bool = False,
    trading_bars_time_stop: bool = True,
) -> tuple[ExitSignal | None, PositionTrailState]:
    """TP1 부분 익절 + 단조 상향 트레일링 청산 판정 (순수 함수, 기존 evaluate_exit 무변경).

    TP1 활성 시 Priority 2 기존 `_check_take_profit`을 TP1/트레일링 분기로 대체한다 (S-04).
    """
    state = trail_state or PositionTrailState()
    if len(features) < 60:
        return None, state

    current_price = position.current_price or int(features["close"].iloc[-1])
    entry_price = position.entry_price
    atr_val = _get_atr(features)

    # entry_atr_pct 최초 캡처 및 peak_close 갱신 (종가 양수 전제)
    entry_atr_pct = state.entry_atr_pct
    if entry_atr_pct is None and atr_val is not None and atr_val > 0 and entry_price > 0:
        entry_atr_pct = atr_val / entry_price
    peak_close = state.peak_close
    if peak_close <= 0.0:
        peak_close = float(max(entry_price, current_price))
    elif current_price > 0:
        peak_close = max(peak_close, float(current_price))

    next_state = PositionTrailState(
        peak_close=peak_close,
        tp1_taken=state.tp1_taken,
        trail_level=state.trail_level,
        entry_atr_pct=entry_atr_pct,
    )

    # Priority 1: Stop-loss (전량)
    sl = _check_stop_loss(
        current_price, entry_price, features, atr_val, atr_mult_sl, sl_pct, cci_period, fixed_sl_only
    )
    if sl is not None:
        return sl, next_state

    # Priority 2: TP1 부분 익절 / 잔량 트레일링 스탑 (기존 _check_take_profit 대체)
    if entry_price > 0 and current_price > 0 and math.isfinite(tp1_sell_ratio):
        cci_vals = cci(features, period=cci_period)
        latest_cci = cci_vals.iloc[-1]
        cci_ok = not pd.isna(latest_cci) and float(latest_cci) > cci_exit
        if not next_state.tp1_taken:
            if days_held >= min_hold_bars_for_tp and cci_ok:
                if tp1_require_net_profit:
                    est_net_pnl = current_price / entry_price - 1.0 - tp1_cost_buffer_pct
                    if est_net_pnl <= 0.0:
                        return ExitSignal(ExitReason.TP1_BAILOUT, current_price, sell_ratio=1.0), next_state
                next_state = PositionTrailState(
                    peak_close=peak_close,
                    tp1_taken=True,
                    trail_level=next_state.trail_level,
                    entry_atr_pct=entry_atr_pct,
                )
                return ExitSignal(ExitReason.TP1_PARTIAL, current_price, sell_ratio=tp1_sell_ratio), next_state
        elif trail_atr_mult is not None and trail_atr_mult > 0.0:
            atr_ref = (
                entry_atr_pct
                if (entry_atr_pct is not None and entry_atr_pct > 0.0)
                else ((atr_val / entry_price) if (atr_val is not None and atr_val > 0.0) else None)
            )
            if atr_ref is not None and atr_ref > 0.0:
                cand = peak_close - trail_atr_mult * atr_ref * float(entry_price)
                new_level = cand if next_state.trail_level is None else max(next_state.trail_level, cand)
                next_state = PositionTrailState(
                    peak_close=peak_close,
                    tp1_taken=True,
                    trail_level=new_level,
                    entry_atr_pct=entry_atr_pct,
                )
                if float(current_price) <= new_level:
                    return ExitSignal(ExitReason.TRAILING_STOP, current_price, sell_ratio=1.0), next_state
        elif days_held >= min_hold_bars_for_tp and cci_ok:
            return ExitSignal(ExitReason.TAKE_PROFIT, current_price, sell_ratio=1.0), next_state

    # Priority 3: Time stop
    ts = _check_time_stop(position, features, hold_limit, trading_bars=trading_bars_time_stop)
    if ts is not None:
        return ts, next_state

    # Priority 4: Trend exhaustion (tp1_taken + trail 활성 시 잔량 조기 청산 방지 — 버그 2)
    if not (next_state.tp1_taken and trail_atr_mult is not None and trail_atr_mult > 0.0):
        te = _check_trend_exhaust(features, cci_period, entry_type, adx_at_entry, days_held)
        if te is not None:
            return te, next_state

    return None, next_state


# ── Individual exit checks ──────────────────────────────────────────


def _get_atr(features: pd.DataFrame, period: int = 14) -> float | None:
    """Compute ATR from the feature DataFrame."""
    prev_close = features["close"].shift(1)
    tr = pd.concat(
        [
            (features["high"] - features["low"]).abs(),
            (features["high"] - prev_close).abs(),
            (features["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr_series = tr.rolling(window=period, min_periods=period).mean()
    latest = atr_series.iloc[-1]
    return None if pd.isna(latest) else float(latest)


def _check_stop_loss(
    price: int, entry: int, features: pd.DataFrame, atr: float | None, mult: float,
    sl_pct: float = 0.03, cci_period: int = 9,
    fixed_sl_only: bool = False,
) -> ExitSignal | None:
    """Check stop-loss: fixed % primary, ATR + CCI as secondary (unless fixed_sl_only)."""
    pct_stop = int(entry * (1.0 - sl_pct))
    if price <= pct_stop:
        return ExitSignal(ExitReason.STOP_LOSS, price)

    if fixed_sl_only:
        return None

    if atr is not None and atr > 0:
        atr_stop = entry - atr * mult
        if price <= atr_stop:
            return ExitSignal(ExitReason.STOP_LOSS, price)

    cci_vals = cci(features, period=cci_period)
    latest_cci = cci_vals.iloc[-1]
    if not pd.isna(latest_cci) and latest_cci < -150.0:
        return ExitSignal(ExitReason.STOP_LOSS, price)

    return None


def _check_take_profit(
    price: int, entry: int, features: pd.DataFrame, atr: float | None, mult: float,
    tp_pct: float = 0.07, cci_period: int = 9,
) -> ExitSignal | None:
    """Check take-profit: fixed percentage + ATR-based."""
    pct_tp = int(entry * (1.0 + tp_pct))
    if price >= pct_tp:
        return ExitSignal(ExitReason.TAKE_PROFIT, price)

    # ATR-based TP
    if atr is not None and atr > 0:
        atr_tp = entry + atr * mult
        if price >= atr_tp:
            return ExitSignal(ExitReason.TAKE_PROFIT, price)

    # CCI extreme overbought
    cci_vals = cci(features, period=cci_period)
    latest_cci = cci_vals.iloc[-1]
    if not pd.isna(latest_cci) and latest_cci > 150.0:
        return ExitSignal(ExitReason.TAKE_PROFIT, price)

    return None


def _check_time_stop(
    position: Position,
    features: pd.DataFrame,
    hold_limit: int,
    *,
    trading_bars: bool = False,
) -> ExitSignal | None:
    """보유 기간 초과 청산을 판정한다 (기본: 기존 달력일 호환, trading_bars=True: 정규장 일봉 수)."""
    if not isinstance(features.index, pd.DatetimeIndex):
        return None
    if trading_bars:
        idx_norm = pd.to_datetime(features.index).tz_localize(None).normalize()
        bars_held = int((idx_norm > pd.Timestamp(position.entry_date)).sum())
        if bars_held >= hold_limit:
            price = position.current_price or int(features["close"].iloc[-1])
            return ExitSignal(ExitReason.TIME_STOP, price)
        return None

    last_date = features.index[-1]
    if hasattr(last_date, "to_pydatetime"):
        last_date = last_date.to_pydatetime().date()

    days_held = (last_date - position.entry_date).days
    if days_held >= hold_limit:
        price = position.current_price or int(features["close"].iloc[-1])
        return ExitSignal(ExitReason.TIME_STOP, price)

    return None


def _check_trend_exhaust(
    features: pd.DataFrame,
    cci_period: int = 9,
    entry_type: str = "OVERSOLD",
    adx_at_entry: float = 0.0,
    days_held: int = 0,
) -> ExitSignal | None:
    """Check trend exhaustion with entry-type-aware ADX logic.

    OVERSOLD (c1): ADX naturally low → only trigger on real decline (>3pt).
    REVERSAL (c2): stricter — ADX decline + must be below 18.
    3-day minimum hold for TREND_EXHAUST.
    """
    if days_held < 3:
        return None

    cci_vals = cci(features, period=cci_period)
    if len(cci_vals) < 2:
        return None
    prev_cci = cci_vals.iloc[-2]
    curr_cci = cci_vals.iloc[-1]
    if pd.isna(prev_cci) or pd.isna(curr_cci):
        return None

    price = int(features["close"].iloc[-1])

    if prev_cci >= 100.0 > curr_cci:
        return ExitSignal(ExitReason.TREND_EXHAUST, price)

    adx_vals = adx(features, period=14)
    latest_adx = adx_vals.iloc[-1]
    if pd.isna(latest_adx):
        return None

    if entry_type == "OVERSOLD":
        adx_exhausted = (latest_adx < adx_at_entry - 3.0)
    else:
        adx_exhausted = (latest_adx < adx_at_entry - 3.0 and latest_adx < 18.0)

    if adx_exhausted:
        return ExitSignal(ExitReason.TREND_EXHAUST, price)

    return None
