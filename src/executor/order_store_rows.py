"""영속 주문 저장소 행 매퍼.

SQLite 조회 행을 공용 타입 레코드로 변환한다.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime

from src.broker.base import OrderSide
from src.executor.order_store_types import (
    PositionMeta,
    StoredOrder,
    StoredOrderState,
    StoredV2Decision,
)

__all__ = [
    "row_to_order",
    "row_to_position_meta",
    "row_to_v2_decision",
]


def row_to_position_meta(row: sqlite3.Row) -> PositionMeta:
    """SQLite 행을 PositionMeta로 변환한다."""
    return PositionMeta(
        code=str(row["code"]),
        entry_date=date.fromisoformat(str(row["entry_date"])),
        sector=str(row["sector"]),
        avg_price=int(row["avg_price"]),
        quantity=int(row["quantity"]),
        peak_close=float(row["peak_close"] or 0.0),
        tp1_taken=bool(row["tp1_taken"]),
        trail_level=float(row["trail_level"]) if row["trail_level"] is not None else None,
        entry_atr_pct=float(row["entry_atr_pct"]) if row["entry_atr_pct"] is not None else None,
        supertrend_level=(
            float(row["supertrend_level"]) if row["supertrend_level"] is not None else None
        ),
    )


def row_to_order(row: sqlite3.Row) -> StoredOrder:
    """SQLite 행을 StoredOrder로 변환한다."""
    raw_meta = str(row["meta_json"]) if row["meta_json"] is not None else "{}"
    try:
        parsed = json.loads(raw_meta)
    except ValueError:
        parsed = {}
    meta_dict: dict[str, object] = parsed if isinstance(parsed, dict) else {}
    return StoredOrder(
        order_id=str(row["order_id"]),
        code=str(row["code"]),
        side=OrderSide(str(row["side"])),
        quantity=int(row["quantity"]),
        filled_quantity=int(row["filled_quantity"]),
        price=int(row["price"]) if row["price"] is not None else None,
        state=StoredOrderState(str(row["state"])),
        updated_at=datetime.fromisoformat(str(row["updated_at"])),
        meta=meta_dict,
    )


def row_to_v2_decision(row: sqlite3.Row) -> StoredV2Decision:
    """SQLite 행을 StoredV2Decision로 변환한다."""
    return StoredV2Decision(
        intent_order_id=str(row["intent_order_id"]),
        symbol=str(row["symbol"]),
        as_of=date.fromisoformat(str(row["as_of"])),
        side=OrderSide(str(row["side"])),
        quantity=int(row["quantity"]),
        reference_price=int(row["reference_price"]),
        reason=str(row["reason"]),
        market_state=str(row["market_state"]),
        sell_ratio=float(row["sell_ratio"]),
        is_tp1_partial=bool(row["is_tp1_partial"]),
        triggers_stop_lockout=bool(row["triggers_stop_lockout"]),
        sector=str(row["sector"]),
        entry_atr_pct=float(row["entry_atr_pct"]) if row["entry_atr_pct"] is not None else None,
        created_at=datetime.fromisoformat(str(row["created_at"])),
    )


# 기존 이름 접근 호환용 별칭
_row_to_position_meta = row_to_position_meta
_row_to_order = row_to_order
_row_to_v2_decision = row_to_v2_decision
