"""
AutoResearchStock ??K-Momentum 4-strategy signal + exit module.

Price-action-only validation subset (no fundamentals, no sector/rate
inputs ??those are out of scope by design):
  Growth Breakout      (CAN SLIM price leg + SEPA MA stack)
  VCP Breakout         (Minervini contraction + pivot breakout)
  AVWAP Pullback       (Martin Luk pullback to anchored VWAP)
  Volume Momentum      (Gajjala-style RVOL surge, intraday->daily adapted)

Conventions: pure functions, DataFrame in -> "BUY"/"HOLD" or "EXIT"/"HOLD"
out. No calls to the legacy `evaluate_entry`; dispatch is by strategy name.
"""
from __future__ import annotations

from datetime import date

import pandas as pd

from src.backtest.kr_guard import is_limit_up
from src.indicators.technical import (
    anchored_vwap,
    atr,
    ema,
    ma,
    resolve_anchor,
    rsi,
    rvol,
    vcp_tightness,
)

MIN_HISTORY_BARS = 160
MIN_SHORT_HISTORY_BARS = 60
MIN_EXIT_HISTORY_BARS = 30
MIN_VDU_HISTORY_BARS = 22
RVOL_BREAKOUT = 1.5
RVOL_SURGE = 3.0
RSI_OVERBOUGHT_CAP = 75.0
CLOSE_NEAR_HIGH_FACTOR = 0.98
VCP_MIN_CONTRACTIONS = 2
PULLBACK_TOUCH_FACTOR = 1.03


def _close(df: pd.DataFrame) -> float:
    return float(df["close"].iloc[-1])


def _volume_dry_up(df: pd.DataFrame) -> bool:
    """Declining volume into the breakout (excludes breakout day)."""
    if len(df) < MIN_VDU_HISTORY_BARS:
        return False
    return float(df["volume"].iloc[-6:-1].mean()) < float(df["volume"].iloc[-21:-1].mean())


def _atr_stop_hit(entry_price: float, df: pd.DataFrame, atr_mult: float) -> bool:
    stop = atr(df).iloc[-1] * atr_mult
    if pd.isna(stop):
        return False
    return _close(df) <= entry_price - float(stop)


def _below_ema(df: pd.DataFrame, period: int) -> bool:
    value = ema(df, period).iloc[-1]
    if pd.isna(value):
        return False
    return _close(df) < float(value)


def signal_growth(df: pd.DataFrame) -> str:
    """Growth Breakout, price-action subset (fundamentals out of scope)."""
    if len(df) < MIN_HISTORY_BARS:
        return "HOLD"
    ma50 = ma(df, 50).iloc[-1]
    ma150 = ma(df, 150).iloc[-1]
    if pd.isna(ma50) or pd.isna(ma150):
        return "HOLD"
    close = _close(df)
    conditions = [
        close > float(ma50) > float(ma150),
        close >= float(df["high"].iloc[-21:-1].max()),
        float(rvol(df, 20).iloc[-1]) >= RVOL_BREAKOUT,
        float(rsi(df).iloc[-1]) <= RSI_OVERBOUGHT_CAP,
    ]
    return "BUY" if all(conditions) else "HOLD"


def signal_vcp(df: pd.DataFrame) -> str:
    """VCP Breakout: >=2 shrinking contractions + dry-up + run-start pivot breakout."""
    if len(df) < MIN_SHORT_HISTORY_BARS:
        return "HOLD"
    tightness = vcp_tightness(df)
    contractions = tightness.get("contractions", 0)
    if not isinstance(contractions, int) or contractions < VCP_MIN_CONTRACTIONS:
        return "HOLD"
    if not _volume_dry_up(df):
        return "HOLD"
    pivot = tightness.get("pivot_high")
    pivot_ok = (
        isinstance(pivot, (int, float))
        and not pd.isna(pivot)
        and _close(df) > float(pivot)
    )
    conditions = [
        pivot_ok,
        float(rvol(df, 20).iloc[-1]) >= RVOL_BREAKOUT,
    ]
    return "BUY" if all(conditions) else "HOLD"


def signal_avwap_pullback(df: pd.DataFrame, anchor_idx: int) -> str:
    """AVWAP Pullback: hold above AVWAP, dip to EMA, bull reversal."""
    if len(df) < MIN_SHORT_HISTORY_BARS or not 0 <= anchor_idx < len(df):
        return "HOLD"
    avwap = anchored_vwap(df, anchor_idx).iloc[-1]
    ema20 = ema(df, 20).iloc[-1]
    if pd.isna(avwap) or pd.isna(ema20):
        return "HOLD"
    close = _close(df)
    conditions = [
        close > float(avwap),
        float(df["low"].iloc[-5:].min()) <= float(ema20) * PULLBACK_TOUCH_FACTOR,
        close > float(ema20),
        close > float(df["open"].iloc[-1]),
        close > float(df["high"].iloc[-2]),
    ]
    return "BUY" if all(conditions) else "HOLD"


def signal_volume_momentum(df: pd.DataFrame) -> str:
    """Volume Momentum: RVOL surge with trend alignment, no limit-up chase."""
    if len(df) < MIN_SHORT_HISTORY_BARS:
        return "HOLD"
    prev_close = float(df["close"].iloc[-2])
    if is_limit_up(df.iloc[-1], prev_close):
        return "HOLD"
    if not float(rvol(df, 20).iloc[-1]) >= RVOL_SURGE:
        return "HOLD"
    ema5 = ema(df, 5).iloc[-1]
    ema20 = ema(df, 20).iloc[-1]
    if pd.isna(ema5) or pd.isna(ema20) or not float(ema5) > float(ema20):
        return "HOLD"
    if not _close(df) >= float(df["high"].iloc[-1]) * CLOSE_NEAR_HIGH_FACTOR:
        return "HOLD"
    return "BUY"


def dispatch(df: pd.DataFrame, strategy: str) -> str:
    """Route a DataFrame to one strategy's entry signal."""
    if strategy == "growth":
        return signal_growth(df)
    if strategy == "vcp":
        return signal_vcp(df)
    if strategy == "avwap_pullback":
        return signal_avwap_pullback(df, resolve_anchor(df))
    if strategy == "volume_momentum":
        return signal_volume_momentum(df)
    raise ValueError(f"unknown k-momentum strategy: {strategy}")


def _exit_common(entry_price: float, df: pd.DataFrame, atr_mult: float) -> bool:
    return _atr_stop_hit(entry_price, df, atr_mult)


def exit_growth(entry_price: float, df: pd.DataFrame, atr_mult: float = 2.0) -> str:
    """Growth exits: ATR stop, 20EMA exit, 50MA exit."""
    if len(df) < MIN_EXIT_HISTORY_BARS:
        return "HOLD"
    if _exit_common(entry_price, df, atr_mult):
        return "EXIT"
    if _below_ema(df, 20):
        return "EXIT"
    ma50 = ma(df, 50).iloc[-1]
    if not pd.isna(ma50) and _close(df) < float(ma50):
        return "EXIT"
    return "HOLD"


def exit_vcp(entry_price: float, df: pd.DataFrame, atr_mult: float = 2.0) -> str:
    """VCP exits: ATR stop, below-entry (pivot lost), 20EMA trailing stop."""
    if len(df) < MIN_EXIT_HISTORY_BARS:
        return "HOLD"
    if _exit_common(entry_price, df, atr_mult):
        return "EXIT"
    if _close(df) < entry_price:
        return "EXIT"
    if _below_ema(df, 20):
        return "EXIT"
    return "HOLD"


def exit_avwap_pullback(
    entry_price: float,
    df: pd.DataFrame,
    anchor_date: date,
    atr_mult: float = 2.0,
) -> str:
    """AVWAP exits: ATR stop, fixed-anchor AVWAP exit, 20EMA exit.

    ``anchor_date`` is resolved once at entry so the support line stays
    anchored to the rotation-start event instead of drifting to the
    latest high-volume/gap bar every day.
    """
    if len(df) < MIN_EXIT_HISTORY_BARS:
        return "HOLD"
    if _exit_common(entry_price, df, atr_mult):
        return "EXIT"
    ts = pd.Timestamp(anchor_date)
    if ts not in df.index:
        return "HOLD"
    avwap = anchored_vwap(df, int(df.index.get_loc(ts))).iloc[-1]
    if not pd.isna(avwap) and _close(df) < float(avwap):
        return "EXIT"
    if _below_ema(df, 20):
        return "EXIT"
    return "HOLD"


def exit_volume_momentum(entry_price: float, df: pd.DataFrame, atr_mult: float = 2.0) -> str:
    """Volume-momentum exits: plan default (ATR stop + 20EMA exit).

    The proposal defines no explicit exit; this default applies the same
    risk rails as the other strategies.
    """
    if len(df) < MIN_EXIT_HISTORY_BARS:
        return "HOLD"
    if _exit_common(entry_price, df, atr_mult):
        return "EXIT"
    if _below_ema(df, 20):
        return "EXIT"
    return "HOLD"
