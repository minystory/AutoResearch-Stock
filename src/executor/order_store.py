"""AutoResearchStock — SQLite 영속 주문/신호/진입일 저장소 (Phase 2).

주문 생명주기 상태 머신(`PENDING → SUBMITTED → PARTIAL → FILLED → CANCELLED / FAILED`),
대기 신호 큐, 보유 종목 진입일(`entry_date`)을 재시작 이후에도 유실 없이 유지한다.
"""

from __future__ import annotations

import contextlib
import json
import logging
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path

from src.broker.base import OrderSide
from src.executor.order_store_rows import (
    row_to_order,
    row_to_position_meta,
    row_to_v2_decision,
)
from src.executor.order_store_types import (
    InvalidOrderTransitionError,
    PositionMeta,
    StoredOrder,
    StoredOrderState,
    StoredSignal,
    StoredV2Decision,
)

logger = logging.getLogger("autoresearchstock.executor.order_store")

# 타입 클래스는 order_store_types가 정본이며, 기존 경로 호환을 위해 재노출한다.
__all__ = [
    "InvalidOrderTransitionError",
    "OrderStore",
    "PositionMeta",
    "StoredOrder",
    "StoredOrderState",
    "StoredSignal",
    "StoredV2Decision",
]


_TERMINAL_STATES = frozenset(
    {
        StoredOrderState.FILLED,
        StoredOrderState.CANCELLED,
        StoredOrderState.FAILED,
    }
)

_ALLOWED_TRANSITIONS: dict[StoredOrderState, frozenset[StoredOrderState]] = {
    StoredOrderState.PENDING: frozenset(
        {
            StoredOrderState.SUBMITTED,
            StoredOrderState.CANCELLED,
            StoredOrderState.FAILED,
        }
    ),
    StoredOrderState.SUBMITTED: frozenset(
        {
            StoredOrderState.PARTIAL,
            StoredOrderState.FILLED,
            StoredOrderState.CANCELLED,
            StoredOrderState.FAILED,
        }
    ),
    StoredOrderState.PARTIAL: frozenset(
        {
            StoredOrderState.PARTIAL,
            StoredOrderState.FILLED,
            StoredOrderState.CANCELLED,
            StoredOrderState.FAILED,
        }
    ),
    StoredOrderState.FILLED: frozenset(),
    StoredOrderState.CANCELLED: frozenset(),
    StoredOrderState.FAILED: frozenset(),
}


class OrderStore:
    """SQLite 기반 영속 주문/신호/포지션 진입일 저장소."""

    def __init__(self, db_path: Path, *, fail_closed: bool = True) -> None:
        self._db_path = db_path
        self._fail_closed = fail_closed
        try:
            self._init_db()
        except (OSError, sqlite3.Error):
            if self._fail_closed:
                raise
            logger.exception("OrderStore SQLite init failed for %s", db_path)

    def _connect(self) -> sqlite3.Connection:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    @contextlib.contextmanager
    def _connection(self, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        """SQLite 커넥션의 트랜잭션과 닫기(close)를 모두 보장한다 (Windows 잠금 누수 방지)."""
        with contextlib.closing(self._connect()) as conn:
            if immediate:
                conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def _init_db(self) -> None:
        with self._connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS signal_queue (
                    code TEXT PRIMARY KEY,
                    side TEXT NOT NULL,
                    price INTEGER NOT NULL,
                    sector TEXT NOT NULL,
                    stop_loss INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    code TEXT NOT NULL,
                    side TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    filled_quantity INTEGER NOT NULL DEFAULT 0,
                    price INTEGER,
                    state TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    meta_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS position_meta (
                    code TEXT PRIMARY KEY,
                    entry_date TEXT NOT NULL,
                    sector TEXT NOT NULL DEFAULT '',
                    avg_price INTEGER NOT NULL DEFAULT 0,
                    quantity INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    peak_close REAL NOT NULL DEFAULT 0.0,
                    tp1_taken INTEGER NOT NULL DEFAULT 0,
                    trail_level REAL,
                    entry_atr_pct REAL,
                    supertrend_level REAL
                );
                CREATE TABLE IF NOT EXISTS stop_lockout (
                    code TEXT PRIMARY KEY,
                    lockout_until_date TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS v2_pending_decisions (
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    intent_order_id TEXT NOT NULL,
                    as_of TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    reference_price INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    market_state TEXT NOT NULL,
                    sell_ratio REAL NOT NULL DEFAULT 1.0,
                    is_tp1_partial INTEGER NOT NULL DEFAULT 0,
                    triggers_stop_lockout INTEGER NOT NULL DEFAULT 0,
                    sector TEXT NOT NULL DEFAULT '',
                    entry_atr_pct REAL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (symbol, side)
                );
                CREATE TABLE IF NOT EXISTS runtime_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS realized_trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_id TEXT NOT NULL DEFAULT '',
                    code TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    sell_price INTEGER NOT NULL,
                    avg_entry_price INTEGER NOT NULL,
                    fee INTEGER NOT NULL DEFAULT 0,
                    tax INTEGER NOT NULL DEFAULT 0,
                    realized_pnl INTEGER NOT NULL,
                    filled_at TEXT NOT NULL
                );
                """
            )
            order_cols = {
                str(r["name"]) for r in conn.execute("PRAGMA table_info(orders)").fetchall()
            }
            if "meta_json" not in order_cols:
                conn.execute("ALTER TABLE orders ADD COLUMN meta_json TEXT NOT NULL DEFAULT '{}'")
            existing_cols = {
                str(r["name"]) for r in conn.execute("PRAGMA table_info(position_meta)").fetchall()
            }
            migrations = (
                ("peak_close", "REAL NOT NULL DEFAULT 0.0"),
                ("tp1_taken", "INTEGER NOT NULL DEFAULT 0"),
                ("trail_level", "REAL"),
                ("entry_atr_pct", "REAL"),
                ("supertrend_level", "REAL"),
            )
            for col_name, col_def in migrations:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE position_meta ADD COLUMN {col_name} {col_def}")

    # ── 신호 큐 영속 관리 ─────────────────────────────────────────────

    def upsert_signal(self, signal: StoredSignal) -> None:
        """대기 신호를 저장(또는 갱신)한다."""
        with self._connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO signal_queue
                    (code, side, price, sector, stop_loss, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    signal.code,
                    signal.side.value,
                    signal.price,
                    signal.sector,
                    signal.stop_loss,
                    signal.created_at.isoformat(),
                ),
            )

    def remove_signal(self, code: str) -> None:
        """대기 신호를 큐에서 제거한다."""
        with self._connection() as conn:
            conn.execute("DELETE FROM signal_queue WHERE code = ?", (code,))

    def list_signals(self) -> list[StoredSignal]:
        """저장된 대기 신호 목록을 반환한다."""
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT code, side, price, sector, stop_loss, created_at "
                "FROM signal_queue ORDER BY code"
            ).fetchall()
        return [
            StoredSignal(
                code=str(r["code"]),
                side=OrderSide(str(r["side"])),
                price=int(r["price"]),
                sector=str(r["sector"]),
                stop_loss=int(r["stop_loss"]),
                created_at=date.fromisoformat(str(r["created_at"])),
            )
            for r in rows
        ]

    def clear_signals(self) -> None:
        """대기 신호 큐를 비운다."""
        with self._connection() as conn:
            conn.execute("DELETE FROM signal_queue")

    # ── V2 대기 결정 영속 큐 관리 (Phase L3) ──────────────────────────

    def upsert_v2_decision(self, decision: StoredV2Decision) -> None:
        """V2 대기 결정을 (symbol, side) 키로 영속 저장 또는 갱신한다."""
        with self._connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO v2_pending_decisions
                    (symbol, side, intent_order_id, as_of, quantity, reference_price,
                     reason, market_state, sell_ratio, is_tp1_partial,
                     triggers_stop_lockout, sector, entry_atr_pct, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    decision.symbol,
                    decision.side.value,
                    decision.intent_order_id,
                    decision.as_of.isoformat(),
                    decision.quantity,
                    decision.reference_price,
                    decision.reason,
                    decision.market_state,
                    decision.sell_ratio,
                    int(decision.is_tp1_partial),
                    int(decision.triggers_stop_lockout),
                    decision.sector,
                    decision.entry_atr_pct,
                    decision.created_at.isoformat(),
                ),
            )

    def list_v2_decisions(self) -> list[StoredV2Decision]:
        """영속 V2 대기 결정을 SELL 우선, 종목코드 오름차순으로 반환한다."""
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT symbol, side, intent_order_id, as_of, quantity, reference_price,
                       reason, market_state, sell_ratio, is_tp1_partial,
                       triggers_stop_lockout, sector, entry_atr_pct, created_at
                FROM v2_pending_decisions
                ORDER BY CASE WHEN side = 'SELL' THEN 0 ELSE 1 END, symbol ASC
                """
            ).fetchall()
        return [row_to_v2_decision(r) for r in rows]

    def remove_v2_decision(self, symbol: str, side: OrderSide) -> None:
        """지정된 (symbol, side) V2 대기 결정을 큐에서 삭제한다."""
        with self._connection() as conn:
            conn.execute(
                "DELETE FROM v2_pending_decisions WHERE symbol = ? AND side = ?",
                (symbol, side.value),
            )

    def clear_v2_decisions(self) -> None:
        """V2 대기 결정 큐를 전체 삭제한다."""
        with self._connection() as conn:
            conn.execute("DELETE FROM v2_pending_decisions")

    def replace_v2_decisions(self, decisions: Sequence[StoredV2Decision]) -> None:
        """단일 IMMEDIATE 트랜잭션으로 V2 대기 결정 큐를 원자 교체한다."""
        with self._connection(immediate=True) as conn:
            conn.execute("DELETE FROM v2_pending_decisions")
            for decision in decisions:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO v2_pending_decisions
                        (symbol, side, intent_order_id, as_of, quantity, reference_price,
                         reason, market_state, sell_ratio, is_tp1_partial,
                         triggers_stop_lockout, sector, entry_atr_pct, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        decision.symbol,
                        decision.side.value,
                        decision.intent_order_id,
                        decision.as_of.isoformat(),
                        decision.quantity,
                        decision.reference_price,
                        decision.reason,
                        decision.market_state,
                        decision.sell_ratio,
                        int(decision.is_tp1_partial),
                        int(decision.triggers_stop_lockout),
                        decision.sector,
                        decision.entry_atr_pct,
                        decision.created_at.isoformat(),
                    ),
                )

    # ── 런타임 영속 상태 관리 (Phase L3.5) ────────────────────────────

    def get_runtime_state(self, key: str) -> str | None:
        """영속 런타임 상태 값을 조회한다."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT value FROM runtime_state WHERE key = ?",
                (key,),
            ).fetchone()
        return str(row["value"]) if row is not None else None

    def set_runtime_state(self, key: str, value: str) -> None:
        """영속 런타임 상태 값을 저장(또는 갱신)한다."""
        now = datetime.now(UTC).isoformat()
        with self._connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO runtime_state (key, value, updated_at)
                VALUES (?, ?, ?)
                """,
                (key, value, now),
            )

    # ── 주문 상태 머신 영속 관리 ──────────────────────────────────────

    def create_order(  # noqa: PLR0913
        self,
        *,
        order_id: str,
        code: str,
        side: OrderSide,
        quantity: int,
        price: int | None,
        state: StoredOrderState = StoredOrderState.PENDING,
        meta: Mapping[str, object] | None = None,
    ) -> StoredOrder:
        """신규 주문을 영속 저장한다."""
        if quantity <= 0:
            raise ValueError(f"order quantity must be positive: {quantity}")
        now = datetime.now(UTC)
        meta_dict = dict(meta) if meta is not None else {}
        meta_json = json.dumps(meta_dict, ensure_ascii=False)
        with self._connection() as conn:
            conn.execute(
                """
                INSERT INTO orders
                    (order_id, code, side, quantity, filled_quantity, price, state,
                     updated_at, meta_json)
                VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?)
                """,
                (
                    order_id,
                    code,
                    side.value,
                    quantity,
                    price,
                    state.value,
                    now.isoformat(),
                    meta_json,
                ),
            )
        return StoredOrder(
            order_id=order_id,
            code=code,
            side=side,
            quantity=quantity,
            filled_quantity=0,
            price=price,
            state=state,
            updated_at=now,
            meta=meta_dict,
        )

    def bind_broker_order(
        self,
        intent_order_id: str,
        *,
        broker_order_id: str,
        price: int | None = None,
        state: StoredOrderState = StoredOrderState.SUBMITTED,
    ) -> StoredOrder:
        """사전 기록된 PENDING 주문에 브로커 주문번호를 원자적으로 바인딩한다."""
        now = datetime.now(UTC)
        target_id = broker_order_id or intent_order_id
        with self._connection(immediate=True) as conn:
            row = conn.execute(
                "SELECT order_id, code, side, quantity, filled_quantity, price, state "
                "FROM orders WHERE order_id = ?",
                (intent_order_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown order_id: {intent_order_id}")
            current_state = StoredOrderState(str(row["state"]))
            if current_state != StoredOrderState.PENDING:
                raise InvalidOrderTransitionError(
                    f"bind_broker_order requires PENDING for {intent_order_id}: {current_state}"
                )
            if state not in _ALLOWED_TRANSITIONS[current_state]:
                raise InvalidOrderTransitionError(
                    f"Invalid transition for {intent_order_id}: {current_state} -> {state}"
                )
            next_price = (
                price
                if price is not None
                else (int(row["price"]) if row["price"] is not None else None)
            )
            conn.execute(
                "UPDATE orders SET order_id = ?, price = ?, state = ?, updated_at = ? "
                "WHERE order_id = ?",
                (target_id, next_price, state.value, now.isoformat(), intent_order_id),
            )
        return StoredOrder(
            order_id=target_id,
            code=str(row["code"]),
            side=OrderSide(str(row["side"])),
            quantity=int(row["quantity"]),
            filled_quantity=int(row["filled_quantity"]),
            price=next_price,
            state=state,
            updated_at=now,
        )

    def transition_order(
        self,
        order_id: str,
        new_state: StoredOrderState,
        *,
        filled_quantity: int | None = None,
    ) -> StoredOrder:
        """허용된 전이 규칙에 따라 주문 상태를 원자적으로 갱신한다."""
        now = datetime.now(UTC)
        with self._connection(immediate=True) as conn:
            row = conn.execute(
                "SELECT order_id, code, side, quantity, filled_quantity, price, state "
                "FROM orders WHERE order_id = ?",
                (order_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown order_id: {order_id}")
            current_state = StoredOrderState(str(row["state"]))
            if current_state in _TERMINAL_STATES:
                raise InvalidOrderTransitionError(
                    f"Order {order_id} is already terminal ({current_state})"
                )
            if new_state != current_state and new_state not in _ALLOWED_TRANSITIONS[current_state]:
                raise InvalidOrderTransitionError(
                    f"Invalid transition for {order_id}: {current_state} -> {new_state}"
                )
            qty = int(row["quantity"])
            prev_filled = int(row["filled_quantity"])
            next_filled = prev_filled if filled_quantity is None else filled_quantity
            if next_filled < prev_filled:
                raise InvalidOrderTransitionError(
                    f"filled_quantity cannot decrease for {order_id}: "
                    f"{prev_filled} -> {next_filled}"
                )
            if next_filled > qty:
                raise InvalidOrderTransitionError(
                    f"filled_quantity exceeds quantity for {order_id}: {next_filled} > {qty}"
                )
            if new_state == StoredOrderState.FILLED and next_filled != qty:
                raise InvalidOrderTransitionError(
                    f"FILLED requires filled_quantity == quantity for {order_id}: "
                    f"{next_filled} != {qty}"
                )
            conn.execute(
                "UPDATE orders SET state = ?, filled_quantity = ?, updated_at = ? "
                "WHERE order_id = ?",
                (new_state.value, next_filled, now.isoformat(), order_id),
            )
        return StoredOrder(
            order_id=str(row["order_id"]),
            code=str(row["code"]),
            side=OrderSide(str(row["side"])),
            quantity=qty,
            filled_quantity=next_filled,
            price=int(row["price"]) if row["price"] is not None else None,
            state=new_state,
            updated_at=now,
        )

    def get_order(self, order_id: str) -> StoredOrder | None:
        """단건 주문 상태를 조회한다."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT order_id, code, side, quantity, filled_quantity, price, state, "
                "updated_at, meta_json FROM orders WHERE order_id = ?",
                (order_id,),
            ).fetchone()
        if row is None:
            return None
        return row_to_order(row)

    def list_open_orders(self) -> list[StoredOrder]:
        """종결되지 않은(PENDING/SUBMITTED/PARTIAL) 주문 목록을 반환한다."""
        terminal = tuple(s.value for s in _TERMINAL_STATES)
        placeholders = ",".join("?" for _ in terminal)
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT order_id, code, side, quantity, filled_quantity, price, state, "
                f"updated_at, meta_json FROM orders WHERE state NOT IN ({placeholders}) "
                "ORDER BY updated_at",
                terminal,
            ).fetchall()
        return [row_to_order(r) for r in rows]

    # ── 보유 종목 진입일(entry_date) 영속 관리 ────────────────────────

    def set_position_meta(self, meta: PositionMeta) -> None:
        """보유 종목 진입일·섹터·평균가·수량 및 트레일링 상태를 저장(또는 갱신)한다."""
        now = datetime.now(UTC).isoformat()
        with self._connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO position_meta
                    (code, entry_date, sector, avg_price, quantity, updated_at,
                     peak_close, tp1_taken, trail_level, entry_atr_pct, supertrend_level)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    meta.code,
                    meta.entry_date.isoformat(),
                    meta.sector,
                    meta.avg_price,
                    meta.quantity,
                    now,
                    meta.peak_close,
                    int(meta.tp1_taken),
                    meta.trail_level,
                    meta.entry_atr_pct,
                    meta.supertrend_level,
                ),
            )

    def update_position_trail_state(  # noqa: PLR0913
        self,
        code: str,
        *,
        peak_close: float,
        tp1_taken: bool,
        trail_level: float | None,
        entry_atr_pct: float | None,
        supertrend_level: float | None = None,
    ) -> bool:
        """기존 position_meta 행의 트레일링 상태만 원자적으로 UPDATE한다 (S-01)."""
        now = datetime.now(UTC).isoformat()
        with self._connection() as conn:
            cur = conn.execute(
                """
                UPDATE position_meta
                SET peak_close = ?, tp1_taken = ?, trail_level = ?,
                    entry_atr_pct = ?, supertrend_level = ?, updated_at = ?
                WHERE code = ?
                """,
                (
                    peak_close,
                    int(tp1_taken),
                    trail_level,
                    entry_atr_pct,
                    supertrend_level,
                    now,
                    code,
                ),
            )
            return cur.rowcount > 0

    def get_position_meta(self, code: str) -> PositionMeta | None:
        """종목별 영속 포지션 메타데이터(진입일·트레일 상태 포함)를 조회한다."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT code, entry_date, sector, avg_price, quantity, "
                "peak_close, tp1_taken, trail_level, entry_atr_pct, supertrend_level "
                "FROM position_meta WHERE code = ?",
                (code,),
            ).fetchone()
        if row is None:
            return None
        return row_to_position_meta(row)

    def remove_position_meta(self, code: str) -> None:
        """청산된 종목의 포지션 메타데이터를 삭제한다."""
        with self._connection() as conn:
            conn.execute("DELETE FROM position_meta WHERE code = ?", (code,))

    def record_buy_fill(  # noqa: PLR0913
        self,
        code: str,
        *,
        entry_date: date,
        fill_qty: int,
        fill_price: int,
        sector: str = "",
        entry_atr_pct: float | None = None,
    ) -> PositionMeta:
        """매수 체결 증분을 position_meta에 원자적으로 반영한다(가중 평균단가·수량 누적)."""
        if fill_qty <= 0:
            raise ValueError(f"fill_qty must be positive: {fill_qty}")
        now = datetime.now(UTC).isoformat()
        with self._connection(immediate=True) as conn:
            row = conn.execute(
                "SELECT code, entry_date, sector, avg_price, quantity, "
                "peak_close, tp1_taken, trail_level, entry_atr_pct, supertrend_level "
                "FROM position_meta WHERE code = ?",
                (code,),
            ).fetchone()
            if row is None:
                meta = PositionMeta(
                    code=code,
                    entry_date=entry_date,
                    sector=sector,
                    avg_price=fill_price,
                    quantity=fill_qty,
                    peak_close=float(fill_price),
                    tp1_taken=False,
                    trail_level=None,
                    entry_atr_pct=entry_atr_pct,
                    supertrend_level=None,
                )
                conn.execute(
                    """
                    INSERT INTO position_meta
                        (code, entry_date, sector, avg_price, quantity, updated_at,
                         peak_close, tp1_taken, trail_level, entry_atr_pct, supertrend_level)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, NULL)
                    """,
                    (
                        meta.code,
                        meta.entry_date.isoformat(),
                        meta.sector,
                        meta.avg_price,
                        meta.quantity,
                        now,
                        meta.peak_close,
                        meta.entry_atr_pct,
                    ),
                )
                return meta
            old_qty = int(row["quantity"])
            old_avg = int(row["avg_price"])
            old_peak = float(row["peak_close"] or 0.0)
            old_sector = str(row["sector"])
            old_atr = float(row["entry_atr_pct"]) if row["entry_atr_pct"] is not None else None
            new_qty = old_qty + fill_qty
            new_avg = (old_qty * old_avg + fill_qty * fill_price) // new_qty
            new_peak = max(old_peak, float(fill_price))
            eff_sector = old_sector or sector
            eff_atr = old_atr if old_atr is not None else entry_atr_pct
            conn.execute(
                """
                UPDATE position_meta
                SET sector = ?, avg_price = ?, quantity = ?, peak_close = ?,
                    entry_atr_pct = ?, updated_at = ?
                WHERE code = ?
                """,
                (eff_sector, new_avg, new_qty, new_peak, eff_atr, now, code),
            )
            return PositionMeta(
                code=code,
                entry_date=date.fromisoformat(str(row["entry_date"])),
                sector=eff_sector,
                avg_price=new_avg,
                quantity=new_qty,
                peak_close=new_peak,
                tp1_taken=bool(row["tp1_taken"]),
                trail_level=float(row["trail_level"]) if row["trail_level"] is not None else None,
                entry_atr_pct=eff_atr,
                supertrend_level=(
                    float(row["supertrend_level"])
                    if row["supertrend_level"] is not None
                    else None
                ),
            )

    def update_order_meta(self, order_id: str, updates: Mapping[str, object]) -> None:
        """주문 메타데이터(JSON)에 지정된 키를 병합 갱신한다."""
        now = datetime.now(UTC)
        with self._connection(immediate=True) as conn:
            row = conn.execute(
                "SELECT meta_json FROM orders WHERE order_id = ?",
                (order_id,),
            ).fetchone()
            if row is None:
                return
            try:
                parsed = json.loads(str(row["meta_json"] or "{}"))
            except ValueError:
                parsed = {}
            meta_dict: dict[str, object] = parsed if isinstance(parsed, dict) else {}
            meta_dict.update(updates)
            conn.execute(
                "UPDATE orders SET meta_json = ?, updated_at = ? WHERE order_id = ?",
                (json.dumps(meta_dict, ensure_ascii=False), now.isoformat(), order_id),
            )

    def verify_or_bind_account_fingerprint(self, fingerprint: str) -> None:
        """저장소와 계좌 지문(해시)을 대조해 불일치 시 fail-closed 차단한다."""
        if not fingerprint:
            raise ValueError("account fingerprint must not be empty")
        now = datetime.now(UTC).isoformat()
        with self._connection(immediate=True) as conn:
            row = conn.execute(
                "SELECT value FROM runtime_state WHERE key = 'account_fingerprint'"
            ).fetchone()
            if row is not None:
                stored_fp = str(row["value"])
                if stored_fp != fingerprint:
                    raise RuntimeError(
                        "ACCOUNT_FINGERPRINT_MISMATCH: state store belongs to a different "
                        f"account ({stored_fp[:8]} != {fingerprint[:8]}). Refusing to start."
                    )
                return
            # 기존 DB에 지문이 없는데 이미 상태가 존재하면 교차 계좌 오염 방지를 위해 차단한다.
            has_legacy_state = False
            for tbl in ("orders", "position_meta", "v2_pending_decisions"):
                cnt = conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
                if int(cnt) > 0:
                    has_legacy_state = True
                    break
            if not has_legacy_state:
                cap_row = conn.execute(
                    "SELECT 1 FROM runtime_state "
                    "WHERE key IN "
                    "('initial_capital', 'daily_start_capital', 'daemon_last_close_date') "
                    "LIMIT 1"
                ).fetchone()
                has_legacy_state = cap_row is not None
            if has_legacy_state:
                raise RuntimeError(
                    "ACCOUNT_FINGERPRINT_MISSING: existing unbound state store detected. "
                    "Use a clean account-scoped state directory."
                )
            conn.execute(
                "INSERT INTO runtime_state (key, value, updated_at) VALUES (?, ?, ?)",
                ("account_fingerprint", fingerprint, now),
            )

    def record_sell_fill(  # noqa: PLR0913
        self,
        code: str,
        *,
        filled_qty: int,
        fill_price: int | None = None,
        order_id: str = "",
        fee: int = 0,
        tax: int = 0,
    ) -> PositionMeta | None:
        """매도 체결 증분을 차감하고, 체결가가 주어지면 실현손익을 원장에 기록한다."""
        if filled_qty <= 0:
            return self.get_position_meta(code)
        now = datetime.now(UTC).isoformat()
        with self._connection(immediate=True) as conn:
            row = conn.execute(
                "SELECT code, entry_date, sector, avg_price, quantity, "
                "peak_close, tp1_taken, trail_level, entry_atr_pct, supertrend_level "
                "FROM position_meta WHERE code = ?",
                (code,),
            ).fetchone()
            if row is None:
                return None
            old_avg = int(row["avg_price"])
            if fill_price is not None and fill_price > 0 and old_avg > 0:
                realized_pnl = (fill_price - old_avg) * filled_qty - fee - tax
                conn.execute(
                    """
                    INSERT INTO realized_trades
                        (order_id, code, quantity, sell_price, avg_entry_price,
                         fee, tax, realized_pnl, filled_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (order_id, code, filled_qty, fill_price, old_avg, fee, tax, realized_pnl, now),
                )
            remaining = max(0, int(row["quantity"]) - filled_qty)
            if remaining == 0:
                conn.execute("DELETE FROM position_meta WHERE code = ?", (code,))
                return None
            conn.execute(
                "UPDATE position_meta SET quantity = ?, updated_at = ? WHERE code = ?",
                (remaining, now, code),
            )
            return PositionMeta(
                code=code,
                entry_date=date.fromisoformat(str(row["entry_date"])),
                sector=str(row["sector"]),
                avg_price=old_avg,
                quantity=remaining,
                peak_close=float(row["peak_close"] or 0.0),
                tp1_taken=bool(row["tp1_taken"]),
                trail_level=float(row["trail_level"]) if row["trail_level"] is not None else None,
                entry_atr_pct=(
                    float(row["entry_atr_pct"]) if row["entry_atr_pct"] is not None else None
                ),
                supertrend_level=(
                    float(row["supertrend_level"])
                    if row["supertrend_level"] is not None
                    else None
                ),
            )

    def get_total_realized_pnl(self) -> int:
        """누적 매도 실현손익 합계(원)를 반환한다."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(realized_pnl), 0) AS total FROM realized_trades"
            ).fetchone()
            return int(row["total"]) if row is not None else 0

    def list_position_metas(self) -> list[PositionMeta]:
        """영속 저장된 전체 포지션 메타데이터를 반환한다."""
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT code, entry_date, sector, avg_price, quantity, "
                "peak_close, tp1_taken, trail_level, entry_atr_pct, supertrend_level "
                "FROM position_meta ORDER BY code"
            ).fetchall()
        return [row_to_position_meta(r) for r in rows]

    # ── 손절/추세붕괴 5거래일 락아웃 영속 관리 (SSOT v2.0) ────────────

    def set_stop_lockout(
        self,
        code: str,
        lockout_until_date: date,
        reason: str = "",
    ) -> None:
        """종목별 재진입 금지 만료일을 영속 저장한다."""
        now = datetime.now(UTC).isoformat()
        with self._connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO stop_lockout
                    (code, lockout_until_date, reason, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (code, lockout_until_date.isoformat(), reason, now),
            )

    def list_active_lockouts(self, as_of: date) -> set[str]:
        """기준일(as_of) 시점에 아직 만료되지 않은(lockout_until > as_of) 종목 집합."""
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT code FROM stop_lockout WHERE lockout_until_date > ?",
                (as_of.isoformat(),),
            ).fetchall()
        return {str(r["code"]) for r in rows}

    def remove_stop_lockout(self, code: str) -> None:
        """종목별 락아웃 레코드를 제거한다."""
        with self._connection() as conn:
            conn.execute("DELETE FROM stop_lockout WHERE code = ?", (code,))

    def commit_tp1_if_filled(self, code: str, order_id: str) -> bool:
        """주문 상태 머신이 FILLED 또는 PARTIAL(filled_quantity>0)일 때만 tp1_taken=True 커밋."""
        now = datetime.now(UTC).isoformat()
        with self._connection(immediate=True) as conn:
            ord_row = conn.execute(
                "SELECT state, filled_quantity FROM orders WHERE order_id = ?",
                (order_id,),
            ).fetchone()
            if ord_row is None:
                return False
            st = StoredOrderState(str(ord_row["state"]))
            filled_qty = int(ord_row["filled_quantity"])
            confirmed = st == StoredOrderState.FILLED or (
                st == StoredOrderState.PARTIAL and filled_qty > 0
            )
            if not confirmed:
                return False
            cur = conn.execute(
                "UPDATE position_meta SET tp1_taken = 1, updated_at = ? WHERE code = ?",
                (now, code),
            )
            return cur.rowcount > 0
