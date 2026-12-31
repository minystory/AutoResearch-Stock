"""실전 러너 보조 헬퍼 (피처 변환·시장 폭 계산·거래일 수·결정 직렬화)."""

from __future__ import annotations

from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from datetime import date, datetime, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd
from trading_engine.common import Side
from trading_engine.execution.execution_models import OrderIntent
from trading_engine.strategy.models import MarketState, SignalAction

from src.broker.base import OrderSide
from src.executor.adapter_types import AdapterDecision, is_krx_trading_day
from src.executor.order_store import StoredV2Decision

__all__ = [
    "_compute_causal_breadth60",
    "_count_krx_trading_days_between",
    "_decision_to_stored",
    "_opt_float_val",
    "_row_to_feature_dict",
    "_stored_to_decision",
]


def _row_to_feature_dict(row: pd.Series) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, val in row.items():
        if key in ("timestamp", "symbol"):
            continue
        if pd.isna(val):
            out[str(key)] = None
        else:
            out[str(key)] = float(val) if isinstance(val, (int, float)) else val
    return out


def _opt_float_val(features: Mapping[str, object], key: str) -> float | None:
    raw = features.get(key)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    return None


def _compute_causal_breadth60(
    bars: Mapping[str, pd.DataFrame],
    calendar: pd.DatetimeIndex,
    ma_window: int = 60,
    *,
    exclude_symbols: AbstractSet[str] = frozenset(),
) -> pd.Series:
    """당일 확정 일봉만으로 close>MA60 비율(breadth_60)을 인과적으로 계산한다."""
    if len(calendar) == 0:
        return pd.Series(dtype=float)
    total_counts = np.zeros(len(calendar), dtype=np.int64)
    above_counts = np.zeros(len(calendar), dtype=np.int64)
    cal_pos = {pd.Timestamp(ts).tz_localize(None).normalize(): i for i, ts in enumerate(calendar)}

    for sym, df in bars.items():
        if sym in exclude_symbols:
            continue
        if df.empty or "close" not in df.columns or "timestamp" not in df.columns:
            continue
        close = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=float)
        ts_norm = pd.to_datetime(df["timestamp"]).dt.tz_localize(None).dt.normalize().to_numpy()
        ma60 = pd.Series(close).rolling(ma_window, min_periods=ma_window).mean().to_numpy(float)
        valid = (close > 0.0) & np.isfinite(close) & np.isfinite(ma60)
        for i in np.flatnonzero(valid):
            pos = cal_pos.get(pd.Timestamp(ts_norm[i]))
            if pos is None:
                continue
            total_counts[pos] += 1
            if close[i] > ma60[i]:
                above_counts[pos] += 1

    ratios = np.where(total_counts > 0, above_counts / np.maximum(1, total_counts), np.nan)
    return pd.Series(ratios, index=calendar, dtype=float)


def _count_krx_trading_days_between(start: date, end: date) -> int:
    """start < d <= end 구간 내 KRX 거래일 수를 반환한다."""
    if end <= start:
        return 0
    count = 0
    cur = start + timedelta(days=1)
    while cur <= end:
        if is_krx_trading_day(cur):
            count += 1
        cur += timedelta(days=1)
    return count


def _decision_to_stored(decision: AdapterDecision, created_at: datetime) -> StoredV2Decision:
    assert decision.intent is not None
    side = OrderSide.SELL if decision.intent.side == Side.SELL else OrderSide.BUY
    return StoredV2Decision(
        intent_order_id=decision.intent.order_id,
        symbol=decision.symbol,
        as_of=decision.as_of,
        side=side,
        quantity=int(decision.intent.quantity),
        reference_price=int(decision.reference_price),
        reason=decision.reason,
        market_state=decision.market_state.name,
        sell_ratio=decision.sell_ratio,
        is_tp1_partial=decision.is_tp1_partial,
        triggers_stop_lockout=decision.triggers_stop_lockout,
        sector=decision.sector,
        entry_atr_pct=decision.entry_atr_pct,
        created_at=created_at,
    )


def _stored_to_decision(stored: StoredV2Decision) -> AdapterDecision:
    side = Side.SELL if stored.side == OrderSide.SELL else Side.BUY
    action = SignalAction.SELL if side == Side.SELL else SignalAction.BUY
    state = (
        MarketState[stored.market_state]
        if stored.market_state in MarketState.__members__
        else MarketState.UNKNOWN
    )
    intent = OrderIntent(
        order_id=stored.intent_order_id,
        symbol=stored.symbol,
        side=side,
        quantity=Decimal(stored.quantity),
        created_at=stored.created_at,
    )
    return AdapterDecision(
        symbol=stored.symbol,
        as_of=stored.as_of,
        action=action,
        reason=stored.reason,
        market_state=state,
        intent=intent,
        sell_ratio=stored.sell_ratio,
        is_tp1_partial=stored.is_tp1_partial,
        triggers_stop_lockout=stored.triggers_stop_lockout,
        reference_price=Decimal(stored.reference_price),
        sector=stored.sector,
        entry_atr_pct=stored.entry_atr_pct,
    )
