"""실전/페이퍼 스케줄러 TP1 부분 익절 + 트레일링 스탑 연동 검증 테스트 (S-01~S-05)."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock

import numpy as np
import pandas as pd
import pytest

from src.broker.base import OrderResult, OrderSide, OrderStatusKind, Position
from src.executor.order_store import OrderStore, PositionMeta
from src.executor.scheduler import ExecutionScheduler
from src.portfolio.manager import PortfolioManager
from src.rule_engine.exit import (
    ExitReason,
    Position as RulePosition,
    PositionTrailState,
    evaluate_exit_with_trail,
)


def _make_ohlcv(closes: list[float], *, spread: float = 100.0) -> pd.DataFrame:
    idx = pd.date_range("2022-01-03", periods=len(closes), freq="B")
    c = np.asarray(closes, dtype=float)
    return pd.DataFrame(
        {
            "open": c,
            "high": c + spread,
            "low": c - spread,
            "close": c,
            "volume": np.full(len(closes), 100_000.0),
        },
        index=idx,
    )


class TestOrderStoreTrailPersistence:
    def test_legacy_db_migration_and_update_preserves_row(self, tmp_path: Path) -> None:
        db = tmp_path / "orders.db"
        # 구버전 스키마(트레일 컬럼 없음) 생성
        conn = sqlite3.connect(str(db))
        conn.execute(
            """
            CREATE TABLE position_meta (
                code TEXT PRIMARY KEY,
                entry_date TEXT NOT NULL,
                sector TEXT NOT NULL DEFAULT '',
                avg_price INTEGER NOT NULL DEFAULT 0,
                quantity INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO position_meta VALUES ('005930', '2022-01-03', 'IT', 10000, 10, '2022-01-03T00:00:00+00:00')"
        )
        conn.commit()
        conn.close()

        store = OrderStore(db)
        m0 = store.get_position_meta("005930")
        assert m0 is not None
        assert m0.tp1_taken is False
        assert m0.peak_close == 0.0

        # S-01: UPDATE 전용 메서드로 갱신
        assert (
            store.update_position_trail_state(
                "005930",
                peak_close=12000.0,
                tp1_taken=True,
                trail_level=11400.0,
                entry_atr_pct=0.03,
            )
            is True
        )
        # 없는 종목 UPDATE는 False 반환
        assert (
            store.update_position_trail_state(
                "999999",
                peak_close=1000.0,
                tp1_taken=False,
                trail_level=None,
                entry_atr_pct=None,
            )
            is False
        )
        # 재오픈 후 영속 상태 보존 확인
        reopened = OrderStore(db)
        m1 = reopened.get_position_meta("005930")
        assert m1 is not None
        assert m1.tp1_taken is True
        assert m1.peak_close == 12000.0
        assert m1.trail_level == 11400.0
        assert m1.entry_atr_pct == 0.03


class TestPortfolioManagerPartialExit:
    @pytest.mark.asyncio
    async def test_partial_exit_keeps_sector_and_invalid_ratio_full_exit(self) -> None:
        broker = AsyncMock()
        broker.get_positions.return_value = [
            Position(code="005930", name="삼성전자", quantity=10, avg_price=10000, current_price=11000)
        ]
        broker.place_sell_order.return_value = OrderResult(
            order_id="S1",
            code="005930",
            side=OrderSide.SELL,
            quantity=5,
            price=11000,
            status=OrderStatusKind.FILLED,
        )
        pm = PortfolioManager(broker)
        pm._sectors["005930"] = "IT"

        res = await pm.exit("005930", sell_ratio=0.5)
        assert res is not None
        broker.place_sell_order.assert_awaited_once_with("005930", 5, 11000)
        assert pm._sectors.get("005930") == "IT"

        # floor==0 또는 NaN -> 전량 fail-safe + 섹터 제거
        broker.place_sell_order.reset_mock()
        await pm.exit("005930", sell_ratio=0.05)
        broker.place_sell_order.assert_awaited_once_with("005930", 10, 11000)
        assert "005930" not in pm._sectors


class TestRuleExitWithTrail:
    def test_tp1_replaces_take_profit_and_trailing_is_monotonic(self) -> None:
        # 60봉 완만 횡보 후 마지막 5봉 상승 -> tp_pct(10%) 초과 + CCI9 > 100
        closes = [10000.0] * 60 + [10200.0, 10500.0, 10800.0, 11200.0, 11500.0]
        df = _make_ohlcv(closes, spread=100.0)
        entry_dt = df.index[-5].date()
        pos = RulePosition("005930", entry_dt, 10000, 10, current_price=11500)

        # S-04: 기존 TAKE_PROFIT(10%)이 아니라 TP1_PARTIAL(0.5) 발동
        sig1, st1 = evaluate_exit_with_trail(
            pos,
            df,
            PositionTrailState(),
            tp1_sell_ratio=0.5,
            trail_atr_mult=2.0,
            days_held=5,
        )
        assert sig1 is not None
        assert sig1.reason == ExitReason.TP1_PARTIAL
        assert sig1.sell_ratio == 0.5
        assert st1.tp1_taken is True
        assert st1.peak_close == 11500.0

        # 다음 봉 더 높은 종가 -> trail_level 설정, 아직 보유
        df2 = _make_ohlcv(closes + [12000.0], spread=100.0)
        pos2 = RulePosition("005930", entry_dt, 10000, 5, current_price=12000)
        sig2, st2 = evaluate_exit_with_trail(
            pos2,
            df2,
            st1,
            tp1_sell_ratio=0.5,
            trail_atr_mult=2.0,
            days_held=6,
        )
        assert sig2 is None
        assert st2.trail_level is not None
        saved_level = st2.trail_level

        # 레벨 이탈 -> TRAILING_STOP 전량 청산
        drop_px = int(saved_level) - 50
        df3 = _make_ohlcv(closes + [12000.0, float(drop_px)], spread=100.0)
        pos3 = RulePosition("005930", entry_dt, 10000, 5, current_price=drop_px)
        sig3, st3 = evaluate_exit_with_trail(
            pos3,
            df3,
            st2,
            tp1_sell_ratio=0.5,
            trail_atr_mult=2.0,
            days_held=7,
        )
        assert sig3 is not None
        assert sig3.reason == ExitReason.TRAILING_STOP
        assert sig3.sell_ratio == 1.0
        assert st3.trail_level is not None and st3.trail_level >= saved_level


class TestSchedulerTrailingIntegration:
    @pytest.mark.asyncio
    async def test_scheduler_persists_tp1_latch_across_restart(self, tmp_path: Path) -> None:
        db = tmp_path / "sched.db"
        store = OrderStore(db)
        closes = [10000.0] * 60 + [10200.0, 10500.0, 10800.0, 11200.0, 11500.0]
        df = _make_ohlcv(closes, spread=100.0)
        entry_dt = df.index[-5].date()
        target_dt = df.index[-1].date()

        store.set_position_meta(
            PositionMeta(
                code="005930",
                entry_date=entry_dt,
                sector="IT",
                avg_price=10000,
                quantity=10,
            )
        )
        broker = AsyncMock()
        broker.get_positions.return_value = [
            Position(code="005930", name="삼성전자", quantity=10, avg_price=10000, current_price=11500)
        ]
        broker.place_sell_order.return_value = OrderResult(
            order_id="TP1-ORD",
            code="005930",
            side=OrderSide.SELL,
            quantity=5,
            price=11500,
            status=OrderStatusKind.FILLED,
        )
        pm = PortfolioManager(broker)
        sched1 = ExecutionScheduler(
            pm,
            broker,
            order_store=store,
            tp1_sell_ratio=0.5,
            trail_atr_mult=2.0,
        )
        queued = await sched1.evaluate_and_queue({"005930": df}, {}, target_dt)
        assert queued == 1
        sig = sched1.queue.get("005930")
        assert sig is not None and sig.sell_ratio == 0.5

        res = await sched1.execute_queued()
        assert len(res) == 1
        broker.place_sell_order.assert_awaited_once_with("005930", 5, 11500)

        # 재시작 시뮬레이션: 새 인스턴스에서도 tp1_taken=True 유지 -> 이중 TP1 없음
        store2 = OrderStore(db)
        sched2 = ExecutionScheduler(
            pm,
            broker,
            order_store=store2,
            tp1_sell_ratio=0.5,
            trail_atr_mult=2.0,
        )
        queued2 = await sched2.evaluate_and_queue({"005930": df}, {}, target_dt)
        assert queued2 == 0

    def test_bug2_tp1_taken_skips_trend_exhaust_below_100(self) -> None:
        """버그 2 재현: tp1_taken=True + trail 활성 시 CCI9 100 하향돌파가 TREND_EXHAUST로 잔량을 청산하면 안 된다."""
        from src.indicators.technical import cci as calc_cci

        closes = [10000.0] * 60 + [10200.0, 10600.0, 11000.0, 10950.0, 10900.0]
        df = _make_ohlcv(closes, spread=100.0)
        cci_vals = calc_cci(df, period=9)
        assert float(cci_vals.iloc[-2]) >= 100.0 > float(cci_vals.iloc[-1])

        entry_dt = df.index[-5].date()
        pos = RulePosition("005930", entry_dt, 10000, 5, current_price=10900)
        st = PositionTrailState(
            peak_close=11000.0,
            tp1_taken=True,
            trail_level=10400.0,
            entry_atr_pct=0.03,
        )
        # prev_cci >= 100 > curr_cci 조건인지 확인하고, 트레일링 레벨(10400) 위이므로 HOLD여야 함
        sig, _ = evaluate_exit_with_trail(
            pos,
            df,
            st,
            tp1_sell_ratio=0.5,
            trail_atr_mult=2.0,
            days_held=5,
        )
        assert sig is None

    def test_bug2_tp1_require_net_profit_guard_exits_full(self) -> None:
        """버그 2 보강: tp1_require_net_profit=True이고 순손익<=0이면 TP1_BAILOUT 전량 청산."""
        closes = [10000.0] * 60 + [10010.0, 10020.0, 10030.0, 10040.0, 10050.0]
        df = _make_ohlcv(closes, spread=50.0)
        entry_dt = df.index[-5].date()
        pos = RulePosition("005930", entry_dt, 10000, 10, current_price=10050)
        sig, next_st = evaluate_exit_with_trail(
            pos,
            df,
            PositionTrailState(),
            tp1_sell_ratio=0.5,
            trail_atr_mult=2.0,
            tp1_require_net_profit=True,
            tp1_cost_buffer_pct=0.008,
            days_held=5,
        )
        assert sig is not None
        assert sig.sell_ratio == 1.0
        assert sig.reason == ExitReason.TP1_BAILOUT
        assert next_st.tp1_taken is False

    @pytest.mark.asyncio
    async def test_bug3_rejected_tp1_does_not_persist_latch(self, tmp_path: Path) -> None:
        """버그 3 재현: TP1_PARTIAL 주문이 REJECTED/CANCELLED 되면 tp1_taken=False 유지."""
        db = tmp_path / "sched_reject.db"
        store = OrderStore(db)
        closes = [10000.0] * 60 + [10200.0, 10500.0, 10800.0, 11200.0, 11500.0]
        df = _make_ohlcv(closes, spread=100.0)
        entry_dt = df.index[-5].date()
        target_dt = df.index[-1].date()

        store.set_position_meta(
            PositionMeta(
                code="005930",
                entry_date=entry_dt,
                sector="IT",
                avg_price=10000,
                quantity=10,
            )
        )
        broker = AsyncMock()
        broker.get_positions.return_value = [
            Position(code="005930", name="삼성전자", quantity=10, avg_price=10000, current_price=11500)
        ]
        broker.place_sell_order.return_value = OrderResult(
            order_id="TP1-REJ",
            code="005930",
            side=OrderSide.SELL,
            quantity=5,
            price=11500,
            status=OrderStatusKind.REJECTED,
            message="rejected",
        )
        pm = PortfolioManager(broker)
        sched = ExecutionScheduler(
            pm,
            broker,
            order_store=store,
            tp1_sell_ratio=0.5,
            trail_atr_mult=2.0,
        )
        queued = await sched.evaluate_and_queue({"005930": df}, {}, target_dt)
        assert queued == 1
        meta_before_exec = store.get_position_meta("005930")
        assert meta_before_exec is not None
        assert meta_before_exec.tp1_taken is False

        res = await sched.execute_queued()
        assert res == []
        meta_after_reject = store.get_position_meta("005930")
        assert meta_after_reject is not None
        assert meta_after_reject.tp1_taken is False

    @pytest.mark.asyncio
    async def test_pending_tp1_does_not_persist_latch(self, tmp_path: Path) -> None:
        """PENDING(미체결) 반환 시에도 tp1_taken=False 유지 (버그 3 완결)."""
        db = tmp_path / "sched_pending.db"
        store = OrderStore(db)
        closes = [10000.0] * 60 + [10200.0, 10500.0, 10800.0, 11200.0, 11500.0]
        df = _make_ohlcv(closes, spread=100.0)
        store.set_position_meta(
            PositionMeta(
                code="005930",
                entry_date=df.index[-5].date(),
                sector="IT",
                avg_price=10000,
                quantity=10,
            )
        )
        broker = AsyncMock()
        broker.get_positions.return_value = [
            Position(code="005930", name="삼성전자", quantity=10, avg_price=10000, current_price=11500)
        ]
        broker.place_sell_order.return_value = OrderResult(
            order_id="TP1-PEND",
            code="005930",
            side=OrderSide.SELL,
            quantity=5,
            price=11500,
            status=OrderStatusKind.PENDING,
        )
        pm = PortfolioManager(broker)
        sched = ExecutionScheduler(
            pm, broker, order_store=store, tp1_sell_ratio=0.5, trail_atr_mult=2.0
        )
        assert await sched.evaluate_and_queue({"005930": df}, {}, df.index[-1].date()) == 1
        await sched.execute_queued()
        meta_after = store.get_position_meta("005930")
        assert meta_after is not None and meta_after.tp1_taken is False

    @pytest.mark.asyncio
    async def test_pending_after_stop_reprice_does_not_persist_latch(self, tmp_path: Path) -> None:
        """enable_stop_reprice=True 후 최종 미체결(PENDING) 종료 시 tp1_taken=False 유지."""
        from unittest.mock import patch

        from src.executor.stop_retry import StopRetryResult

        db = tmp_path / "sched_reprice_pending.db"
        store = OrderStore(db)
        closes = [10000.0] * 60 + [10200.0, 10500.0, 10800.0, 11200.0, 11500.0]
        df = _make_ohlcv(closes, spread=100.0)
        store.set_position_meta(
            PositionMeta(
                code="005930",
                entry_date=df.index[-5].date(),
                sector="IT",
                avg_price=10000,
                quantity=10,
            )
        )
        broker = AsyncMock()
        broker.get_positions.return_value = [
            Position(code="005930", name="삼성전자", quantity=10, avg_price=10000, current_price=11500)
        ]
        broker.place_sell_order.return_value = OrderResult(
            order_id="TP1-PEND2",
            code="005930",
            side=OrderSide.SELL,
            quantity=5,
            price=11500,
            status=OrderStatusKind.PENDING,
        )
        pm = PortfolioManager(broker)
        sched = ExecutionScheduler(
            pm, broker, order_store=store, tp1_sell_ratio=0.5, trail_atr_mult=2.0
        )
        assert await sched.evaluate_and_queue({"005930": df}, {}, df.index[-1].date()) == 1
        fake_retry = StopRetryResult(
            filled=False,
            final_order_id="TP1-PEND2-R3",
            remaining_qty=5,
            attempts=3,
            last_price=11300,
            reason="max_reprices_exhausted",
        )
        with patch("src.executor.scheduler.cancel_and_reprice_sell", AsyncMock(return_value=fake_retry)):
            await sched.execute_queued(enable_stop_reprice=True)
        meta_after = store.get_position_meta("005930")
        assert meta_after is not None and meta_after.tp1_taken is False

    @pytest.mark.asyncio
    async def test_scheduler_wires_tp1_require_net_profit(self, tmp_path: Path) -> None:
        """ExecutionScheduler가 tp1_require_net_profit=True를 evaluate_exit_with_trail에 전달."""
        db = tmp_path / "sched_bail.db"
        store = OrderStore(db)
        closes = [10000.0] * 60 + [10010.0, 10020.0, 10030.0, 10040.0, 10050.0]
        df = _make_ohlcv(closes, spread=50.0)
        store.set_position_meta(
            PositionMeta(
                code="005930",
                entry_date=df.index[-5].date(),
                sector="IT",
                avg_price=10000,
                quantity=10,
            )
        )
        broker = AsyncMock()
        broker.get_positions.return_value = [
            Position(code="005930", name="삼성전자", quantity=10, avg_price=10000, current_price=10050)
        ]
        pm = PortfolioManager(broker)
        sched = ExecutionScheduler(
            pm,
            broker,
            order_store=store,
            tp1_sell_ratio=0.5,
            trail_atr_mult=2.0,
            tp1_require_net_profit=True,
            tp1_cost_buffer_pct=0.008,
        )
        assert await sched.evaluate_and_queue({"005930": df}, {}, df.index[-1].date()) == 1
        sig = sched.queue.get("005930")
        assert sig is not None
        assert sig.sell_ratio == 1.0
        assert sig.is_tp1_partial is False
