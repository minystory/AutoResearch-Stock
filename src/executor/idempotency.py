"""
AutoResearchStock — Order idempotency guard.

Prevents duplicate orders by tracking (signal_date, code, side) keys.
Aligned with KIS OpenAPI guide: the broker returns odno (order number),
but application-level deduplication is essential for safety.

Pattern:
  1. Generate idempotency key from signal metadata
  2. Check if key already processed → reject if so
  3. Place order via broker → store key on success
  4. On system restart, reload processed keys to prevent resubmission
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from src.broker.base import BrokerAdapter, OrderResult, OrderSide

logger = logging.getLogger("autoresearchstock.executor.idempotency")

MAX_KEYS = 10_000  # Max stored keys before auto-cleanup


@dataclass
class OrderKey:
    """Immutable idempotency key for an order signal."""

    signal_date: date
    code: str
    side: OrderSide

    def to_hash(self) -> str:
        raw = json.dumps([
            self.signal_date.isoformat(),
            self.code,
            self.side.value,
        ], sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()[:16]


@dataclass
class IdempotencyGuard:
    """Tracks processed order keys to prevent duplicates.

    In-memory by default (`db_path=None`, MVP behavior). Pass a `db_path`
    to persist keys in a sqlite file so a restart reloads them.
    Sqlite failures never mask broker orders: they are logged and the
    guard degrades to memory-only for the session.

    Usage:
        guard = IdempotencyGuard()
        key = guard.make_key(date.today(), "005930", OrderSide.BUY)
        if guard.is_duplicate(key):
            return  # already processed
        result = await broker.place_buy_order(code, qty, price)
        guard.record(key, result.order_id)
    """

    db_path: Path | None = None
    fail_closed: bool = False
    _processed: dict[str, str] = field(default_factory=dict)
    _order_ids: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        if self.db_path is not None:
            try:
                self._init_db()
            except (OSError, sqlite3.Error):
                if self.fail_closed:
                    raise
                logger.exception(
                    "idempotency sqlite init failed for %s — memory-only",
                    self.db_path,
                )

    def _connect(self) -> sqlite3.Connection:
        assert self.db_path is not None
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS processed(key TEXT PRIMARY KEY, order_id TEXT)"
            )

    def make_key(self, signal_date: date, code: str, side: OrderSide) -> OrderKey:
        """Create an idempotency key from signal metadata."""
        return OrderKey(signal_date=signal_date, code=code, side=side)

    def is_duplicate(self, key: OrderKey) -> bool:
        """Check if this signal has already been processed."""
        hashed = key.to_hash()
        if hashed in self._processed:
            return True
        if self.db_path is not None:
            try:
                with self._connect() as conn:
                    row = conn.execute(
                        "SELECT order_id FROM processed WHERE key = ?", (hashed,)
                    ).fetchone()
            except (OSError, sqlite3.Error):
                if self.fail_closed:
                    logger.exception(
                        "idempotency sqlite lookup failed — blocking order (fail-closed)"
                    )
                    return True
                logger.exception(
                    "idempotency sqlite lookup failed — dict fallback"
                )
                return False
            if row is not None:
                self._processed[hashed] = row[0]
                self._order_ids.add(row[0])
                return True
        return False

    def is_order_duplicate(self, order_id: str) -> bool:
        """Check if an order ID was already seen (broker-level dedup)."""
        return order_id in self._order_ids

    def record(self, key: OrderKey, order_id: str) -> None:
        """Record a successfully processed order key."""
        hashed = key.to_hash()
        if self.db_path is not None and self.fail_closed:
            with self._connect() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO processed(key, order_id) VALUES (?, ?)",
                    (hashed, order_id),
                )
        self._processed[hashed] = order_id
        self._order_ids.add(order_id)
        if self.db_path is not None and not self.fail_closed:
            try:
                with self._connect() as conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO processed(key, order_id) VALUES (?, ?)",
                        (hashed, order_id),
                    )
            except (OSError, sqlite3.Error):
                logger.exception(
                    "idempotency sqlite write failed — memory-only"
                )
        if len(self._processed) > MAX_KEYS:
            self._cleanup_oldest()

    def clear(self) -> None:
        """Clear all stored keys (use with caution)."""
        if self.db_path is not None and self.fail_closed:
            with self._connect() as conn:
                conn.execute("DELETE FROM processed")
        self._processed.clear()
        self._order_ids.clear()
        if self.db_path is not None and not self.fail_closed:
            try:
                with self._connect() as conn:
                    conn.execute("DELETE FROM processed")
            except (OSError, sqlite3.Error):
                logger.exception(
                    "idempotency sqlite clear failed — memory cleared"
                )

    def _cleanup_oldest(self) -> None:
        """Remove oldest 20% of keys to prevent unbounded growth."""
        remove_count = MAX_KEYS // 5
        keys_to_remove = list(self._processed.keys())[:remove_count]
        if self.db_path is not None and keys_to_remove and self.fail_closed:
            with self._connect() as conn:
                conn.executemany(
                    "DELETE FROM processed WHERE key = ?",
                    [(k,) for k in keys_to_remove],
                )
        for k in keys_to_remove:
            order_id = self._processed.pop(k, "")
            self._order_ids.discard(order_id)
        if self.db_path is not None and keys_to_remove and not self.fail_closed:
            try:
                with self._connect() as conn:
                    conn.executemany(
                        "DELETE FROM processed WHERE key = ?",
                        [(k,) for k in keys_to_remove],
                    )
            except (OSError, sqlite3.Error):
                logger.exception(
                    "idempotency sqlite cleanup failed — memory cleaned"
                )
        logger.info("Cleaned up %d old idempotency keys", remove_count)

    async def safe_place_order(
        self,
        broker: BrokerAdapter,
        signal_date: date,
        code: str,
        side: OrderSide,
        qty: int,
        price: int | None = None,
    ) -> OrderResult | None:
        """Place an order with idempotency protection.

        Returns None if the signal was already processed (duplicate),
        otherwise places the order and records the key.

        Aligned with KIS guide: 오픈API는 주문번호(odno)를 반환하지만,
        애플리케이션 레벨에서 중복 주문 방지 로직이 필수입니다.
        """
        key = self.make_key(signal_date, code, side)

        if self.is_duplicate(key):
            logger.warning(
                "Duplicate order blocked: %s %s on %s",
                side.value, code, signal_date,
            )
            return None

        if side == OrderSide.BUY:
            result = await broker.place_buy_order(code, qty, price)
        else:
            result = await broker.place_sell_order(code, qty, price)

        if result and result.status.value not in ("REJECTED", "CANCELLED"):
            self.record(key, result.order_id)
            logger.info(
                "Order recorded: %s %s #%s (%s)",
                side.value, code, result.order_id, signal_date,
            )

        return result
