"""Tests for src.executor.idempotency."""
from __future__ import annotations

import logging
import sqlite3
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from src.broker.base import OrderResult, OrderSide, OrderStatusKind
from src.executor.idempotency import IdempotencyGuard, OrderKey


class TestOrderKey:

    def test_same_input_produces_same_hash(self) -> None:
        k1 = OrderKey(date(2024, 1, 15), "005930", OrderSide.BUY)
        k2 = OrderKey(date(2024, 1, 15), "005930", OrderSide.BUY)
        assert k1.to_hash() == k2.to_hash()

    def test_different_code_produces_different_hash(self) -> None:
        k1 = OrderKey(date(2024, 1, 15), "005930", OrderSide.BUY)
        k2 = OrderKey(date(2024, 1, 15), "000660", OrderSide.BUY)
        assert k1.to_hash() != k2.to_hash()

    def test_different_side_produces_different_hash(self) -> None:
        k1 = OrderKey(date(2024, 1, 15), "005930", OrderSide.BUY)
        k2 = OrderKey(date(2024, 1, 15), "005930", OrderSide.SELL)
        assert k1.to_hash() != k2.to_hash()


class TestIdempotencyGuard:

    def test_is_duplicate_after_record(self) -> None:
        guard = IdempotencyGuard()
        key = guard.make_key(date(2024, 1, 15), "005930", OrderSide.BUY)
        assert guard.is_duplicate(key) is False
        guard.record(key, "ord-001")
        assert guard.is_duplicate(key) is True

    def test_different_dates_not_duplicate(self) -> None:
        guard = IdempotencyGuard()
        k1 = guard.make_key(date(2024, 1, 15), "005930", OrderSide.BUY)
        k2 = guard.make_key(date(2024, 1, 16), "005930", OrderSide.BUY)
        guard.record(k1, "ord-001")
        assert guard.is_duplicate(k2) is False

    def test_clear_removes_all(self) -> None:
        guard = IdempotencyGuard()
        key = guard.make_key(date(2024, 1, 15), "005930", OrderSide.BUY)
        guard.record(key, "ord-001")
        guard.clear()
        assert guard.is_duplicate(key) is False

    def test_order_id_dedup(self) -> None:
        guard = IdempotencyGuard()
        guard._order_ids.add("odno-12345")
        assert guard.is_order_duplicate("odno-12345") is True
        assert guard.is_order_duplicate("odno-99999") is False


class TestSafePlaceOrder:

    @pytest.mark.asyncio
    async def test_blocks_duplicate(self) -> None:
        guard = IdempotencyGuard()
        broker = AsyncMock()
        broker.place_buy_order = AsyncMock(return_value=OrderResult(
            "ord-1", "005930", OrderSide.BUY, 10, 50000, OrderStatusKind.FILLED,
        ))

        r1 = await guard.safe_place_order(broker, date(2024,1,15), "005930", OrderSide.BUY, 10, 50000)
        assert r1 is not None

        r2 = await guard.safe_place_order(broker, date(2024,1,15), "005930", OrderSide.BUY, 10, 50000)
        assert r2 is None  # duplicate blocked

    @pytest.mark.asyncio
    async def test_does_not_record_rejected(self) -> None:
        guard = IdempotencyGuard()
        broker = AsyncMock()
        broker.place_buy_order = AsyncMock(return_value=OrderResult(
            "", "005930", OrderSide.BUY, 10, 50000, OrderStatusKind.REJECTED,
        ))

        await guard.safe_place_order(broker, date(2024,1,15), "005930", OrderSide.BUY, 10, 50000)
        key = guard.make_key(date(2024,1,15), "005930", OrderSide.BUY)
        assert guard.is_duplicate(key) is False  # rejected not recorded

    @pytest.mark.asyncio
    async def test_buy_vs_sell_different_keys(self) -> None:
        guard = IdempotencyGuard()
        broker = AsyncMock()
        broker.place_buy_order = AsyncMock(return_value=OrderResult(
            "ord-1", "005930", OrderSide.BUY, 10, 50000, OrderStatusKind.FILLED,
        ))
        broker.place_sell_order = AsyncMock(return_value=OrderResult(
            "ord-2", "005930", OrderSide.SELL, 10, 50000, OrderStatusKind.FILLED,
        ))

        await guard.safe_place_order(broker, date(2024,1,15), "005930", OrderSide.BUY, 10, 50000)
        r = await guard.safe_place_order(broker, date(2024,1,15), "005930", OrderSide.SELL, 10, 50000)
        assert r is not None  # sell is separate key from buy


class TestSqlitePersistence:
    """Task 11 (RT-07): sqlite-backed restart persistence."""

    def test_restart_blocks_previously_recorded_key(self, tmp_path: Path) -> None:
        db_path = tmp_path / "idem.db"
        guard = IdempotencyGuard(db_path)
        key = guard.make_key(date.today(), "005930", OrderSide.BUY)
        guard.record(key, "ord-1")

        restarted = IdempotencyGuard(db_path)
        assert restarted.is_duplicate(key) is True


class TestSqliteFailureFallback:
    """Fix review: sqlite errors are logged, never mask broker orders."""

    def test_record_with_broken_db_stays_memory_effective(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with (
            patch(
                "src.executor.idempotency.sqlite3.connect",
                side_effect=OSError("disk full"),
            ),
            caplog.at_level(
                logging.ERROR, logger="autoresearchstock.executor.idempotency"
            ),
        ):
            guard = IdempotencyGuard(tmp_path / "idem.db")  # init fails → logged
            key = guard.make_key(date(2024, 1, 15), "005930", OrderSide.BUY)
            guard.record(key, "ord-1")  # must not raise
            assert guard.is_duplicate(key) is True  # dict hit, in-process dedup intact
        assert "sqlite" in caplog.text.lower()

    def test_is_duplicate_select_failure_falls_back_to_dict(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        guard = IdempotencyGuard(tmp_path / "idem.db")
        key = guard.make_key(date(2024, 1, 15), "005930", OrderSide.BUY)
        with (
            patch(
                "src.executor.idempotency.sqlite3.connect",
                side_effect=sqlite3.Error("db locked"),
            ),
            caplog.at_level(
                logging.ERROR, logger="autoresearchstock.executor.idempotency"
            ),
        ):
            assert guard.is_duplicate(key) is False  # dict miss + SELECT fail → False
        assert "sqlite" in caplog.text.lower()
