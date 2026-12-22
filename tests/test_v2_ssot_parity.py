"""V2 SSOT 실전 어댑터 패리티 및 이중 실계좌 안전 가드 테스트 (Stage 2-B).

- 안전 가드: 이중 fail-closed (`KIS_ACCOUNT_TYPE=real` or `not broker.is_paper`),
  `PAPER_ONLY` / Stage 2 PASS 화이트리스트 분리, `order_store=None` 차단.
- Track P1: 실데이터 `IS` 60거래일 슬라이스(`<= 2023-12-31`, `OOS 2024+` 미사용) `0-diff`.
- Track P2: 결정론적 합성 시나리오(`atr_stop`, `cci_trend_break`, `tp1_partial`,
  `trailing_stop`, `time_stop`, `crisis_liquidation`, `stop_lockout`,
  `Reconciler allow_new_buy=False`) + `Day 20 / Day 40` 재시작 불변성 `0-diff`.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pandas as pd
import pytest
from trading_engine.execution.live_bridge import LiveExecutionBridge, LiveOrderStatus
from trading_engine.strategy.cci_tuned import create_cci_tuned
from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.models import MarketState, SignalAction
from trading_engine.strategy_def.loader import (
    load_strategy_definition,
    strategy_definition_from_dict,
)

from src.broker.base import OrderResult, OrderSide, OrderStatusKind
from src.executor.order_store import OrderStore, PositionMeta, StoredOrderState
from src.executor.v2_strategy_adapter import (
    V2StrategyAdapter,
    canonical_entry_timestamp,
    enforce_real_account_safety,
    map_engine_regime_to_market_state,
)
from src.regime.core_regime import CoreRegimeConfig, evaluate_series

_REPO_ROOT = Path(__file__).resolve().parents[1]
_PRESET_PATH = (
    _REPO_ROOT / "trading_engine" / "configs" / "strategies" / "cci_tuned_fr_b60_defensive.json"
)


def _paper_broker() -> SimpleNamespace:
    return SimpleNamespace(is_paper=True)


def _real_broker() -> SimpleNamespace:
    return SimpleNamespace(is_paper=False)


class TestRealAccountSafetyGuard:
    def test_legacy_blocked_on_real_account(self) -> None:
        with pytest.raises(RuntimeError, match="Legacy src/rule_engine"):
            enforce_real_account_safety(
                _paper_broker(),
                using_v2_ssot_bridge=False,
                account_type_override="real",
            )

    def test_non_paper_broker_blocked_even_if_env_paper(self) -> None:
        with pytest.raises(RuntimeError, match="PAPER_ONLY"):
            enforce_real_account_safety(
                _real_broker(),
                using_v2_ssot_bridge=True,
                strategy_fingerprint="deadbeef1234",
                allow_real_trading=True,
                account_type_override="paper",
            )

    def test_tp1_without_order_store_blocked_on_real_account(self) -> None:
        with pytest.raises(RuntimeError, match="persistent OrderStore"):
            enforce_real_account_safety(
                _real_broker(),
                using_v2_ssot_bridge=True,
                strategy_fingerprint="deadbeef1234",
                allow_real_trading=True,
                tp1_enabled=True,
                order_store=None,
                account_type_override="real",
            )

    def test_paper_mode_allowed_for_paper_only_strategy(self, tmp_path: Path) -> None:
        defn = load_strategy_definition(_PRESET_PATH)
        store = OrderStore(tmp_path / "p.db")
        bridge = LiveExecutionBridge(AsyncMock())
        adapter = V2StrategyAdapter(
            defn,
            order_store=store,
            bridge=bridge,
            broker=_paper_broker(),
            account_type_override="paper",
        )
        assert len(adapter.fingerprint) == 64


class TestOrderStoreLockoutAndTp1Commit:
    def test_stop_lockout_persists_across_reopen(self, tmp_path: Path) -> None:
        db = tmp_path / "lock.db"
        store = OrderStore(db)
        store.set_stop_lockout("005930", date(2022, 5, 10), reason="atr_stop")

        reopened = OrderStore(db)
        assert "005930" in reopened.list_active_lockouts(date(2022, 5, 9))
        assert "005930" not in reopened.list_active_lockouts(date(2022, 5, 10))

        reopened.remove_stop_lockout("005930")
        assert "005930" not in reopened.list_active_lockouts(date(2022, 5, 5))

    def test_commit_tp1_only_on_filled_or_partial_with_qty(self, tmp_path: Path) -> None:
        db = tmp_path / "tp1.db"
        store = OrderStore(db)
        store.set_position_meta(
            PositionMeta("005930", date(2022, 5, 2), "IT", 10000, 10)
        )
        store.create_order(
            order_id="O-SUB", code="005930", side=OrderSide.SELL, quantity=5, price=11000,
            state=StoredOrderState.SUBMITTED,
        )
        assert store.commit_tp1_if_filled("005930", "O-SUB") is False
        assert store.get_position_meta("005930").tp1_taken is False  # type: ignore[union-attr]

        store.transition_order("O-SUB", StoredOrderState.PARTIAL, filled_quantity=2)
        assert store.commit_tp1_if_filled("005930", "O-SUB") is True
        assert store.get_position_meta("005930").tp1_taken is True  # type: ignore[union-attr]


class TestTrackP1Real60DaySliceParity:
    def test_60day_is_slice_regime_and_signal_zero_diff(self, tmp_path: Path) -> None:
        bench_path = _REPO_ROOT / "data" / "shared_cache" / "krx_etf" / "102110.pkl"
        if not bench_path.exists():
            pytest.skip("local benchmark cache not present")
        bench = pd.read_pickle(bench_path)
        bench.index = pd.to_datetime(bench.index).tz_localize(None).normalize()
        bench = bench.loc[bench.index <= pd.Timestamp("2023-12-31")].sort_index()
        assert bench.index.max() <= pd.Timestamp("2023-12-31")

        # 마지막 60거래일 IS 슬라이스 (2023년 말)
        slice_dates = list(bench.index[-60:])
        defn = load_strategy_definition(_PRESET_PATH)
        store = OrderStore(tmp_path / "p1.db")
        bridge = LiveExecutionBridge(AsyncMock())
        adapter = V2StrategyAdapter(
            defn,
            order_store=store,
            bridge=bridge,
            broker=_paper_broker(),
            account_type_override="paper",
        )
        direct_snaps = {
            s.asof: s for s in evaluate_series(bench, cfg=CoreRegimeConfig(enable_fast_reclaim=True))
        }
        direct_strategy = create_cci_tuned(defn.cci_tuning)

        sample_features: dict[str, object] = {
            "cci_fast": -30.0,
            "cci_fast_prev": -70.0,
            "cci_fast_recent_min": -120.0,
            "cci_slow": 10.0,
            "atr_pct": 0.03,
            "volume_ratio_20": 1.3,
            "close_position": 0.7,
        }
        for ts_pd in slice_dates:
            as_of = ts_pd.date()
            eng_state, m_state, exp_scale, forced_red = adapter.evaluate_regime(bench, as_of)
            ref = direct_snaps[as_of]
            assert eng_state == ref.state
            assert m_state == map_engine_regime_to_market_state(ref.state)
            assert exp_scale == ref.max_gross_exposure
            assert forced_red == ref.forced_reduce_pct

            dec = adapter.evaluate_symbol(
                symbol="005930",
                ts=ts_pd.to_pydatetime(),
                market_state=m_state,
                forced_reduce_pct=forced_red,
                exposure_scale=exp_scale,
                features=sample_features,
                current_price=70000.0,
                equity=Decimal("50000000"),
                cash=Decimal("50000000"),
                adtv_20=5_000_000_000.0,
                atr_pct=0.03,
            )
            direct_sig = direct_strategy.on_bar(
                StrategyContext(
                    timestamp=ts_pd.to_pydatetime(),
                    symbol="005930",
                    market_state=m_state,
                    position_held=False,
                    features=sample_features,
                    current_price=70000.0,
                )
            )
            if forced_red >= 1.0:
                assert dec.action == SignalAction.HOLD
            else:
                assert dec.action == direct_sig.action
                if dec.action == SignalAction.BUY:
                    assert dec.intent is not None and dec.intent.quantity > 0


class TestTrackP2SyntheticAndRestartParity:
    @pytest.mark.asyncio
    async def test_all_branches_and_day20_day40_restart(self, tmp_path: Path) -> None:
        defn = strategy_definition_from_dict(
            {
                "strategy_id": "p2_tp1_trail",
                "version": "1.0.0",
                "strategy_kind": "cci_tuned",
                "universe": {"mode": "cci_tuned", "symbols": []},
                "cci_tuning": {
                    "timing_mode": "multi_cci_sync",
                    "cci_fast_period": 9,
                    "cci_slow_period": 40,
                    "cci_entry": -100.0,
                    "cci_confirm": -50.0,
                    "cci_exit": 100.0,
                    "atr_stop_mult": 2.5,
                    "cci_trend_exit": -100.0,
                    "min_hold_before_trend_exit": 3,
                    "min_hold_bars_for_tp": 1,
                    "time_stop_bars": 20,
                    "stop_lockout_bars": 5,
                    "tp1_sell_ratio": 0.5,
                    "trail_atr_mult": 2.0,
                },
            }
        )
        db = tmp_path / "p2.db"
        broker_mock = AsyncMock()
        broker_mock.is_paper = True
        broker_mock.place_sell_order.return_value = OrderResult(
            order_id="B-TP1",
            code="005930",
            side=OrderSide.SELL,
            quantity=5,
            price=11000,
            status=OrderStatusKind.FILLED,
        )
        store = OrderStore(db)
        bridge = LiveExecutionBridge(broker_mock)
        adapter = V2StrategyAdapter(
            defn, order_store=store, bridge=bridge, broker=broker_mock, account_type_override="paper"
        )
        t0 = datetime(2022, 1, 3)

        # 1. Reconciler 차단 (allow_new_buy=False)
        d_rec = adapter.evaluate_symbol(
            symbol="005930", ts=t0, market_state=MarketState.TREND_UP, forced_reduce_pct=0.0,
            exposure_scale=1.0, features={}, current_price=10000.0,
            equity=Decimal("50000000"), cash=Decimal("50000000"), allow_new_buy=False,
        )
        assert d_rec.reason == "reconciler_blocked"

        # 2. CRISIS 강제청산
        d_crisis = adapter.evaluate_symbol(
            symbol="005930", ts=t0 + timedelta(days=1), market_state=MarketState.TREND_DOWN,
            forced_reduce_pct=1.0, exposure_scale=0.0, features={}, current_price=9500.0,
            equity=Decimal("50000000"), cash=Decimal("40000000"), position_qty=Decimal("10"),
        )
        assert d_crisis.reason == "crisis_liquidation" and d_crisis.intent is not None
        assert d_crisis.intent.quantity == Decimal("10")

        # 3. atr_stop
        d_stop = adapter.evaluate_symbol(
            symbol="000660", ts=t0 + timedelta(days=2), market_state=MarketState.RANGE,
            forced_reduce_pct=0.0, exposure_scale=0.8,
            features={"entry_atr_pct": 0.03, "cci_slow": 0.0},
            current_price=9000.0, entry_price=10000.0, entry_timestamp=t0,
            bars_since_entry=2, equity=Decimal("50000000"), cash=Decimal("40000000"),
            position_qty=Decimal("10"),
        )
        assert d_stop.reason.startswith("atr_stop:")

        # 4. cci_trend_break
        d_tb = adapter.evaluate_symbol(
            symbol="000270", ts=t0 + timedelta(days=5), market_state=MarketState.RANGE,
            forced_reduce_pct=0.0, exposure_scale=0.8,
            features={"entry_atr_pct": 0.05, "cci_slow": -120.0},
            current_price=9800.0, entry_price=10000.0, entry_timestamp=t0,
            bars_since_entry=4, equity=Decimal("50000000"), cash=Decimal("40000000"),
            position_qty=Decimal("10"),
        )
        assert d_tb.reason.startswith("cci_trend_break:")

        # 5. tp1_partial -> LiveExecutionBridge 제출 -> FILLED -> OrderStore tp1_taken=True 커밋
        store.set_position_meta(PositionMeta("005930", t0.date(), "IT", 10000, 10))
        d_tp1 = adapter.evaluate_symbol(
            symbol="005930", ts=t0 + timedelta(days=3), market_state=MarketState.TREND_UP,
            forced_reduce_pct=0.0, exposure_scale=1.0,
            features={"cci_fast": 130.0, "cci_slow": 20.0, "entry_atr_pct": 0.03},
            current_price=11000.0, entry_price=10000.0, entry_timestamp=t0,
            bars_since_entry=2, equity=Decimal("50000000"), cash=Decimal("40000000"),
            position_qty=Decimal("10"),
        )
        assert d_tp1.is_tp1_partial and d_tp1.intent is not None and d_tp1.intent.quantity == Decimal("5")
        out = await adapter.submit_decision(d_tp1, ts=t0 + timedelta(days=4))
        assert out is not None and out.status == LiveOrderStatus.FILLED
        assert store.get_position_meta("005930").tp1_taken is True  # type: ignore[union-attr]

        # 5b. Day 4 프로세스 재시작 시뮬레이션 (S2B-02): 새 인스턴스가 position_meta 복원 -> TP1 이중 발동 차단
        store_d4 = OrderStore(db)
        adapter_d4 = V2StrategyAdapter(
            defn, order_store=store_d4, bridge=LiveExecutionBridge(broker_mock),
            broker=broker_mock, account_type_override="paper",
        )
        d_recheck = adapter_d4.evaluate_symbol(
            symbol="005930", ts=t0 + timedelta(days=4), market_state=MarketState.TREND_UP,
            forced_reduce_pct=0.0, exposure_scale=1.0,
            features={"cci_fast": 140.0, "cci_slow": 20.0, "entry_atr_pct": 0.03},
            current_price=11200.0, entry_price=10000.0, entry_timestamp=t0,
            bars_since_entry=3, equity=Decimal("50000000"), cash=Decimal("45000000"),
            position_qty=Decimal("5"),
        )
        assert d_recheck.action == SignalAction.HOLD

        # 5c. REJECTED -> FAILED 분리 확인 (S2B-01)
        rej_broker = AsyncMock()
        rej_broker.is_paper = True
        rej_broker.place_sell_order.return_value = OrderResult(
            order_id="B-REJ", code="005930", side=OrderSide.SELL,
            quantity=5, price=11000, status=OrderStatusKind.REJECTED, message="limit",
        )
        adapter_rej = V2StrategyAdapter(
            defn, order_store=store_d4, bridge=LiveExecutionBridge(rej_broker),
            broker=rej_broker, account_type_override="paper",
        )
        await adapter_rej.submit_decision(d_tp1, ts=t0 + timedelta(days=4))
        rej_order = store_d4.get_order("B-REJ")
        assert rej_order is not None and rej_order.state == StoredOrderState.FAILED

        # 5d. position_count=5 -> max_positions=5 리스크 차단 확인 (S2B-03)
        d_full = adapter_d4.evaluate_symbol(
            symbol="005380", ts=t0 + timedelta(days=4), market_state=MarketState.TREND_UP,
            forced_reduce_pct=0.0, exposure_scale=1.0,
            features={"cci_fast": -30.0, "cci_fast_prev": -70.0, "cci_fast_recent_min": -120.0,
                      "cci_slow": 10.0, "volume_ratio_20": 1.3, "close_position": 0.7},
            current_price=10000.0, equity=Decimal("50000000"), cash=Decimal("50000000"),
            position_count=5,
        )
        assert d_full.action == SignalAction.HOLD and d_full.reason == "risk_rejected"

        # 6. Day 20 프로세스 재시작 시뮬레이션: stop_lockout 영속 보존 확인
        store.set_stop_lockout("000660", (t0 + timedelta(days=25)).date(), reason="atr_stop")
        store_d20 = OrderStore(db)
        adapter_d20 = V2StrategyAdapter(
            defn, order_store=store_d20, bridge=LiveExecutionBridge(broker_mock),
            broker=broker_mock, account_type_override="paper",
        )
        d_lock = adapter_d20.evaluate_symbol(
            symbol="000660", ts=t0 + timedelta(days=20), market_state=MarketState.TREND_UP,
            forced_reduce_pct=0.0, exposure_scale=1.0,
            features={"cci_fast": -30.0, "cci_fast_prev": -70.0, "cci_fast_recent_min": -120.0,
                      "cci_slow": 10.0, "volume_ratio_20": 1.3, "close_position": 0.7},
            current_price=10000.0, equity=Decimal("50000000"), cash=Decimal("50000000"),
        )
        assert d_lock.action == SignalAction.HOLD and d_lock.reason == "stop_lockout"

        # 7. Day 40 재시작 시뮬레이션: 만료 후 time_stop 분기 확인
        store_d40 = OrderStore(db)
        adapter_d40 = V2StrategyAdapter(
            defn, order_store=store_d40, bridge=LiveExecutionBridge(broker_mock),
            broker=broker_mock, account_type_override="paper",
        )
        d_ts = adapter_d40.evaluate_symbol(
            symbol="035420", ts=t0 + timedelta(days=40), market_state=MarketState.RANGE,
            forced_reduce_pct=0.0, exposure_scale=0.8,
            features={"cci_fast": 20.0, "cci_slow": 10.0, "entry_atr_pct": 0.03},
            current_price=10100.0, entry_price=10000.0, entry_timestamp=t0 + timedelta(days=15),
            bars_since_entry=20, equity=Decimal("50000000"), cash=Decimal("40000000"),
            position_qty=Decimal("5"),
        )
        assert d_ts.reason.startswith("time_stop:")


class TestStage2CPublicApiAndSchedulerWiring:
    def test_public_trail_state_roundtrip_and_canonical_entry_ts(self) -> None:
        from datetime import UTC

        from trading_engine.strategy.cci_tuned import CciTunedExitPolicy
        from trading_engine.strategy_def.schemas import CciTuningParameters

        policy = CciTunedExitPolicy(CciTuningParameters(tp1_sell_ratio=0.5, trail_atr_mult=2.0))
        assert policy.get_trail_state("005930") is None
        ek = canonical_entry_timestamp(date(2022, 5, 2))
        assert ek.tzinfo == UTC
        policy.restore_trail_state(
            "005930", entry_key=ek, peak_close=12000.0, tp1_taken=True, trail_level=11400.0
        )
        assert policy.get_trail_state("005930") == (ek, 12000.0, True, 11400.0)

    @pytest.mark.asyncio
    async def test_scheduler_blocks_real_legacy_and_submits_v2_decisions(
        self, tmp_path: Path
    ) -> None:
        from src.executor.scheduler import ExecutionScheduler
        from src.portfolio.manager import PortfolioManager

        pm = PortfolioManager(AsyncMock())
        with pytest.raises(RuntimeError, match="Legacy src/rule_engine"):
            ExecutionScheduler(pm, _real_broker(), account_type_override="real")

        defn = load_strategy_definition(_PRESET_PATH)
        broker = AsyncMock()
        broker.is_paper = True
        store = OrderStore(tmp_path / "sched_v2.db")
        adapter = V2StrategyAdapter(
            defn,
            order_store=store,
            bridge=LiveExecutionBridge(broker),
            broker=broker,
            account_type_override="paper",
        )
        sched = ExecutionScheduler(
            pm, broker, order_store=store, v2_adapter=adapter, account_type_override="paper"
        )
        out = await sched.submit_v2_decisions([])
        assert out == []
