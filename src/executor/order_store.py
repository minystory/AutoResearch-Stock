"""AutoResearchStock — SQLite 영속 주문/신호/진입일 저장소 (Phase 2).

주문 생명주기 상태 머신(`PENDING → SUBMITTED → PARTIAL → FILLED → CANCELLED / FAILED`),
대기 신호 큐, 보유 종목 진입일(`entry_date`)을 재시작 이후에도 유실 없이 유지한다.
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path

from src.broker.base import OrderSide

logger = logging.getLogger("autoresearchstock.executor.order_store")


class StoredOrderState(StrEnum):
    """영속 주문 상태 머신 단계."""

    PENDING = "PENDING"
    SUBMITTED = "SUBMITTED"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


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


class InvalidOrderTransitionError(ValueError):
    """허용되지 않은 주문 상태 전이 요청 시 발생한다."""


@dataclass(frozen=True)
class StoredSignal:
    """영속 신호 큐 항목."""

    code: str
    side: OrderSide
    price: int
    sector: str
    stop_loss: int
    created_at: date


@dataclass(frozen=True)
class StoredOrder:
    """영속 주문 레코드."""

    order_id: str
    code: str
    side: OrderSide
    quantity: int
    filled_quantity: int
    price: int | None
    state: StoredOrderState
    updated_at: datetime


@dataclass(frozen=True)
class PositionMeta:
    """보유 종목 진입일 및 메타데이터 (TP1/트레일링 영속 상태 포함)."""

    code: str
    entry_date: date
    sector: str
    avg_price: int
    quantity: int
    peak_close: float = 0.0
    tp1_taken: bool = False
    trail_level: float | None = None
    entry_atr_pct: float | None = None
    supertrend_level: float | None = None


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
                    updated_at TEXT NOT NULL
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
                """
            )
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
    ) -> StoredOrder:
        """신규 주문을 영속 저장한다."""
        if quantity <= 0:
            raise ValueError(f"order quantity must be positive: {quantity}")
        now = datetime.now(UTC)
        with self._connection() as conn:
            conn.execute(
                """
                INSERT INTO orders
                    (order_id, code, side, quantity, filled_quantity, price, state, updated_at)
                VALUES (?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (order_id, code, side.value, quantity, price, state.value, now.isoformat()),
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
                "SELECT order_id, code, side, quantity, filled_quantity, price, state, updated_at "
                "FROM orders WHERE order_id = ?",
                (order_id,),
            ).fetchone()
        if row is None:
            return None
        return _row_to_order(row)

    def list_open_orders(self) -> list[StoredOrder]:
        """종결되지 않은(PENDING/SUBMITTED/PARTIAL) 주문 목록을 반환한다."""
        terminal = tuple(s.value for s in _TERMINAL_STATES)
        placeholders = ",".join("?" for _ in terminal)
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT order_id, code, side, quantity, filled_quantity, price, state, updated_at "
                f"FROM orders WHERE state NOT IN ({placeholders}) ORDER BY updated_at",
                terminal,
            ).fetchall()
        return [_row_to_order(r) for r in rows]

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
        return _row_to_position_meta(row)

    def remove_position_meta(self, code: str) -> None:
        """청산된 종목의 포지션 메타데이터를 삭제한다."""
        with self._connection() as conn:
            conn.execute("DELETE FROM position_meta WHERE code = ?", (code,))

    def list_position_metas(self) -> list[PositionMeta]:
        """영속 저장된 전체 포지션 메타데이터를 반환한다."""
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT code, entry_date, sector, avg_price, quantity, "
                "peak_close, tp1_taken, trail_level, entry_atr_pct, supertrend_level "
                "FROM position_meta ORDER BY code"
            ).fetchall()
        return [_row_to_position_meta(r) for r in rows]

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


def _row_to_position_meta(row: sqlite3.Row) -> PositionMeta:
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


def _row_to_order(row: sqlite3.Row) -> StoredOrder:
    return StoredOrder(
        order_id=str(row["order_id"]),
        code=str(row["code"]),
        side=OrderSide(str(row["side"])),
        quantity=int(row["quantity"]),
        filled_quantity=int(row["filled_quantity"]),
        price=int(row["price"]) if row["price"] is not None else None,
        state=StoredOrderState(str(row["state"])),
        updated_at=datetime.fromisoformat(str(row["updated_at"])),
    )
