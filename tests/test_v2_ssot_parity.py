"""V2 SSOT 실전 어댑터 패리티 및 이중 실계좌 안전 가드 테스트 (Stage 2-B).

- 안전 가드: 이중 fail-closed (`KIS_ACCOUNT_TYPE=real` or `not broker.is_paper`),
  `PAPER_ONLY` / Stage 2 PASS 화이트리스트 분리, `order_store=None` 차단.
- Track P1: 실데이터 `IS` 60거래일 슬라이스(`<= 2023-12-31`, `OOS 2024+` 미사용) `0-diff`.
- Track P2: 결정론적 합성 시나리오(`atr_stop`, `cci_trend_break`, `tp1_partial`,
  `trailing_stop`, `time_stop`, `crisis_liquidation`, `stop_lockout`,
  `Reconciler allow_new_buy=False`) + `Day 20 / Day 40` 재시작 불변성 `0-diff`.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pandas as pd
import pytest
from trading_engine.backtest.engine import BacktestConfig, BacktestEngine
from trading_engine.backtest.rebalance import (
    build_equal_target_weights,
    rebalance_config_from_definition,
)
from trading_engine.common import Side
from trading_engine.execution.cost_model import CostModel, krx_tick_size
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.execution.live_bridge import (
    LiveExecutionBridge,
    LiveOrderStatus,
    krx_tick_rounder,
)
from trading_engine.features.engine import FeatureEngine
from trading_engine.portfolio.portfolio_manager import (
    PortfolioManager as EnginePortfolioManager,
)
from trading_engine.risk.position_sizer import build_target_weights
from trading_engine.risk.risk_manager import RiskManager
from trading_engine.risk.risk_models import RiskConfig
from trading_engine.strategy.candidate_ranker import CandidateRanker
from trading_engine.strategy.cci_tuned import (
    CciTunedExitPolicy,
    create_cci_tuned,
    create_strategy_for_definition,
)
from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.models import MarketState, SignalAction
from trading_engine.strategy.universe_selector import (
    CciTunedUniverseSelector,
    FundamentalSnapshot,
    SelectionResult,
    SelectorPanelCache,
)
from trading_engine.strategy_def.loader import (
    build_risk_config_from_definition,
    load_strategy_definition,
    strategy_definition_from_dict,
)
from trading_engine.strategy_def.schemas import CciTuningParameters, StrategyDefinition

from src.broker.base import Order, OrderResult, OrderSide, OrderStatusKind
from src.executor.circuit_breaker import CircuitBreaker, HaltingReason
from src.executor.idempotency import IdempotencyGuard
from src.executor.kill_switch import KillSwitch
from src.executor.order_store import OrderStore, PositionMeta, StoredOrderState
from src.executor.scheduler import ExecutionScheduler
from src.executor.v2_strategy_adapter import (
    AdapterDecision,
    V2StrategyAdapter,
    canonical_entry_timestamp,
    enforce_real_account_safety,
    map_engine_regime_to_market_state,
)
from src.portfolio.manager import PortfolioManager
from src.regime.core_regime import CoreRegimeConfig, evaluate_series

_SHA256_HEX_LEN = 64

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
        assert len(adapter.fingerprint) == _SHA256_HEX_LEN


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
            s.asof: s
            for s in evaluate_series(bench, cfg=CoreRegimeConfig(enable_fast_reclaim=True))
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
            defn,
            order_store=store,
            bridge=bridge,
            broker=broker_mock,
            account_type_override="paper",
        )
        t0 = datetime(2022, 1, 3, tzinfo=UTC)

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
        assert (
            d_tp1.is_tp1_partial
            and d_tp1.intent is not None
            and d_tp1.intent.quantity == Decimal("5")
        )
        out = await adapter.submit_decision(d_tp1, ts=t0 + timedelta(days=4))
        assert out is not None and out.status == LiveOrderStatus.FILLED
        assert store.get_position_meta("005930").tp1_taken is True  # type: ignore[union-attr]

        # 5b. Day 4 재시작 시뮬레이션 (S2B-02): position_meta 복원으로 TP1 이중 발동 차단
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


def _build_rebalance_parity_setup() -> tuple[
    StrategyDefinition,
    dict[str, pd.DataFrame],
    SelectorPanelCache,
    dict[str, FundamentalSnapshot],
    list[datetime],
]:
    defn = strategy_definition_from_dict(
        {
            "strategy_id": "quality_uptrend_reb_parity",
            "version": "1.0.0",
            "strategy_kind": "quality_uptrend_rebalance",
            "universe": {
                "mode": "quality_uptrend",
                "min_history_bars": 120,
                "min_adtv20": 1_000_000_000.0,
                "use_overheat_guard": True,
                "max_atr_pct": 0.08,
                "max_rvol_med20": 4.0,
                "use_fundamental_guard": True,
                "max_credit_ratio": None,
                "require_positive_net_income": True,
                "max_debt_ratio": 200.0,
                "max_fundamental_stale_days": 180,
                "require_above_ma60": True,
                "require_ma20_slope": True,
                "min_signed_er_60": 0.10,
            },
            "ranking": {
                "score_factors": [
                    {"feature": "signed_er_60", "weight": 0.6, "higher_is_better": True},
                    {"feature": "roa_op", "weight": 0.4, "higher_is_better": True},
                ],
                "rank_reference": "stage2",
                "max_candidates": 2,
            },
            "sizing": {
                "slot_count": 2,
                "max_position_pct": 0.60,
                "max_total_invested_pct": 1.0,
                "min_cash_pct": 0.0,
            },
            "rebalance": {
                "cadence_bars": 2,
                "no_trade_band": 0.02,
                "cost_buffer_pct": 0.003,
                "protect_profitable_uptrend": True,
                "trim_protected_above_max_pct": True,
            },
        }
    )
    dates = list(pd.bdate_range("2023-01-02", periods=130).to_pydatetime())
    syms = ["005930", "000660", "035420"]
    fe = FeatureEngine()
    prices_map: dict[str, pd.DataFrame] = {}
    feats_map: dict[str, pd.DataFrame] = {}
    for i, sym in enumerate(syms):
        closes = np.linspace(10000.0, 12000.0 + i * 500.0, len(dates))
        df = pd.DataFrame(
            {
                "timestamp": dates,
                "symbol": [sym] * len(dates),
                "open": closes,
                "high": closes * 1.01,
                "low": closes * 0.99,
                "close": closes,
                "volume": np.full(len(dates), 250_000.0),
            }
        )
        prices_map[sym] = df
        f = fe.compute(df)
        f["adtv_20"] = 3_000_000_000.0
        f["atr_pct"] = 0.02
        f["rvol_med_20"] = 1.1
        f["close_ma60"] = 0.06
        f["ma20_slope_5d"] = 0.02
        f["signed_er_60"] = 0.4 + 0.2 * i
        feats_map[sym] = f

    # t_reb1(127): 000660 상승(보호), 035420 signed_er_60=-0.2(이탈), 005930 1위 신규 편입
    feats_map["035420"].loc[127, "signed_er_60"] = -0.2
    feats_map["005930"].loc[127, "signed_er_60"] = 0.95
    fundamentals = {
        sym: FundamentalSnapshot(
            symbol=sym,
            operating_income_ttm=1e12,
            net_income_ttm=8e11,
            equity=5e12,
            debt_ratio=50.0,
            roa_op=0.10 + 0.05 * i,
            asof_date=date(2023, 5, 15),
        )
        for i, sym in enumerate(syms)
    }
    cache = SelectorPanelCache.from_frames(prices_map, feats_map)
    return defn, prices_map, cache, fundamentals, dates[125:129]


class TestQualityUptrendRebalanceBreakoutParity:
    @pytest.mark.asyncio
    async def test_quality_uptrend_rebalance_backtest_vs_live_zero_diff(
        self, tmp_path: Path
    ) -> None:
        """BacktestEngine과 V2StrategyAdapter의 2-Pass 리밸런싱이 0-diff여야 한다."""
        defn, prices_map, cache, fundamentals, timeline = _build_rebalance_parity_setup()
        t_reb0, _t_fill0, _t_reb1, t_fill1 = timeline
        # 실계좌 PAPER_ONLY 차단 확인
        with pytest.raises(RuntimeError, match="PAPER_ONLY"):
            V2StrategyAdapter(
                defn,
                order_store=OrderStore(tmp_path / "real_block.db"),
                bridge=LiveExecutionBridge(AsyncMock()),
                broker=_real_broker(),
                allow_real_trading=True,
                account_type_override="real",
            )

        selector = CciTunedUniverseSelector.from_cache(
            defn.universe, cache, fundamentals=fundamentals
        )
        ranker = CandidateRanker(defn.ranking)

        def get_bar(sym: str, ts: datetime) -> ExecutionBar:
            row = prices_map[sym].loc[prices_map[sym]["timestamp"] == ts].iloc[0]
            px = Decimal(str(round(float(row["close"]))))
            return ExecutionBar(
                symbol=sym,
                timestamp=ts,
                open=px,
                high=px,
                low=px,
                close=px,
                volume=Decimal("250000"),
            )

        # 1) BacktestEngine 실행
        bt_pm = EnginePortfolioManager(Decimal("10000000"))
        bt_risk = RiskManager(
            RiskConfig(
                max_positions=defn.sizing.slot_count,
                max_position_pct=Decimal(str(defn.sizing.max_position_pct)),
                max_total_invested_pct=Decimal(str(defn.sizing.max_total_invested_pct)),
                min_cash_pct=Decimal(str(defn.sizing.min_cash_pct)),
                max_order_pct=Decimal(str(defn.sizing.max_position_pct)),
            )
        )
        bt_engine = BacktestEngine(
            BacktestConfig(
                initial_capital=Decimal("10000000"), start_date=t_reb0, end_date=t_fill1
            ),
            bt_pm,
            ExecutionSimulator(CostModel(fee_rate=Decimal("0"), slippage_rate=Decimal("0"))),
            bt_risk,
        )
        bt_sel_cache: dict[datetime, object] = {}

        def _bt_weights(ts: datetime, _s: object, _r: object) -> dict[str, Decimal]:
            sel = selector.select_with_details(ts, ranker=ranker)
            bt_sel_cache[ts] = sel
            return build_equal_target_weights(
                sel.ranked_symbols,
                max_gross_exposure=1.0,
                allow_new_entry=True,
                max_position_pct=defn.sizing.max_position_pct,
                min_cash_pct=defn.sizing.min_cash_pct,
            )

        bt_res = bt_engine.run(
            timeline=timeline,
            get_bar=get_bar,
            get_target_weights=_bt_weights,
            rebalance_config=rebalance_config_from_definition(defn.rebalance),
            get_uptrend_symbols=lambda ts: set(
                selector.select_with_details(ts, ranker=ranker).stage2_symbols
            ),
        )

        # 2) Live V2StrategyAdapter 동일 시점 실행 -> 0-diff 주문·보유수량 일치 검증
        broker = AsyncMock()
        broker.is_paper = True
        store = OrderStore(tmp_path / "live_reb.db")
        adapter = V2StrategyAdapter(
            defn,
            order_store=store,
            bridge=LiveExecutionBridge(broker),
            broker=broker,
            account_type_override="paper",
        )
        live_pm = EnginePortfolioManager(Decimal("10000000"))
        live_sim = ExecutionSimulator(CostModel(fee_rate=Decimal("0"), slippage_rate=Decimal("0")))

        for step_i, (ts_sig, ts_fill) in enumerate((tuple(timeline[:2]), tuple(timeline[2:]))):
            live_pm.mark_to_market(
                {p.symbol: get_bar(p.symbol, ts_sig).close for p in live_pm.get_positions()},
                ts_sig,
            )
            sel_live = adapter.select_universe(ts_sig, cache=cache, fundamentals=fundamentals)
            snap_live = live_pm.snapshot(ts_sig)
            decs = adapter.evaluate_rebalance(
                ts=ts_sig,
                selection=sel_live,
                market_state=MarketState.TREND_UP,
                forced_reduce_pct=0.0,
                exposure_scale=1.0,
                allow_new_entry=True,
                equity=snap_live.equity,
                cash=snap_live.cash,
                positions=live_pm.get_positions(),
                get_bar=get_bar,
            )
            # SELL 먼저, BUY 나중 순서 보장 확인
            actions = [d.action for d in decs]
            if SignalAction.SELL in actions and SignalAction.BUY in actions:
                assert actions.index(SignalAction.SELL) < actions.index(SignalAction.BUY)
            if step_i == 1:
                # t_reb1: 035420은 추세 이탈로 매도, 000660은 수익+추세유지로 보호, 005930 신규 편입
                assert any(
                    d.symbol == "035420" and d.action == SignalAction.SELL for d in decs
                )
                assert all(d.symbol != "000660" for d in decs)
                assert any(
                    d.symbol == "005930" and d.action == SignalAction.BUY for d in decs
                )
            for dec in decs:
                assert dec.intent is not None
                _st, fill, _ = live_sim.execute(dec.intent, get_bar(dec.symbol, ts_fill))
                assert fill is not None
                if fill.side == Side.SELL:
                    live_pm.apply_sell(fill)
                else:
                    live_pm.apply_buy(fill)

        assert {
            p.symbol: p.quantity for p in live_pm.get_positions()
        } == {p.symbol: p.quantity for p in bt_pm.get_positions()}
        assert len(bt_res.trades) == 1
        assert bt_res.trades[0].symbol == "035420"

    def test_breakout_strategy_kind_parity_between_factory_and_adapter(
        self, tmp_path: Path
    ) -> None:
        """strategy_kind='breakout'이 팩토리·어댑터 간 0-diff이고 실계좌는 차단돼야 한다."""
        defn = strategy_definition_from_dict(
            {
                "strategy_id": "breakout_parity",
                "version": "1.0.0",
                "strategy_kind": "breakout",
                "universe": {"mode": "quality_uptrend", "min_history_bars": 120},
                "breakout": {
                    "lookback_bars": 20,
                    "min_rvol_med20": 1.2,
                    "min_close_position": 0.6,
                    "require_bullish_bar": True,
                    "max_extension_atr": 2.0,
                },
                "cci_tuning": {"atr_stop_mult": 2.0, "time_stop_bars": 20},
            }
        )
        with pytest.raises(RuntimeError, match="PAPER_ONLY"):
            V2StrategyAdapter(
                defn,
                order_store=OrderStore(tmp_path / "brk_real.db"),
                bridge=LiveExecutionBridge(AsyncMock()),
                broker=_real_broker(),
                allow_real_trading=True,
                account_type_override="real",
            )

        store = OrderStore(tmp_path / "brk_paper.db")
        broker = AsyncMock()
        broker.is_paper = True
        adapter = V2StrategyAdapter(
            defn,
            order_store=store,
            bridge=LiveExecutionBridge(broker),
            broker=broker,
            account_type_override="paper",
        )
        direct = create_strategy_for_definition(defn)

        ts = datetime(2023, 6, 15, tzinfo=UTC)
        feats_ok: dict[str, object] = {
            "close": 52_000.0,
            "prev_high_20": 51_000.0,
            "rvol_med_20": 1.5,
            "close_position": 0.8,
            "body_pct": 0.02,
            "atr_14": 1_000.0,
            "atr_pct": 0.02,
            "adtv_20": 5_000_000_000.0,
        }
        feats_low_vol = dict(feats_ok, rvol_med_20=0.8)

        for feats in (feats_ok, feats_low_vol):
            dec = adapter.evaluate_symbol(
                symbol="005930",
                ts=ts,
                market_state=MarketState.TREND_UP,
                forced_reduce_pct=0.0,
                exposure_scale=1.0,
                features=feats,
                current_price=52_000.0,
                equity=Decimal("50000000"),
                cash=Decimal("50000000"),
                adtv_20=5_000_000_000.0,
                atr_pct=0.02,
            )
            sig = direct.on_bar(
                StrategyContext(
                    timestamp=ts,
                    symbol="005930",
                    market_state=MarketState.TREND_UP,
                    position_held=False,
                    features=feats,
                    current_price=52_000.0,
                )
            )
            assert dec.action == sig.action
            if sig.action == SignalAction.BUY:
                assert dec.reason.startswith("breakout_20:")
                assert dec.intent is not None and dec.intent.quantity > 0


class TestSizingAndExtendedRiskParity:
    def test_portfolio_cap_only_participation_sector_dd_and_sod_zero_diff(
        self, tmp_path: Path
    ) -> None:
        """참여율 Fail-Closed + 섹터 + 낙폭 + atr_inv_vol + SOD가 백테스트/실전 0-diff."""
        defn = strategy_definition_from_dict(
            {
                "strategy_id": "sizing_risk_parity",
                "version": "1.0.0",
                "strategy_kind": "quality_uptrend_rebalance",
                "sizing": {
                    "mode": "equal_slot",
                    "regime_scaling_mode": "portfolio_cap_only",
                    "slot_count": 3,
                    "max_position_pct": 0.25,
                    "max_order_pct": 0.25,
                    "max_total_invested_pct": 1.0,
                    "min_cash_pct": 0.0,
                    "max_daily_loss_pct": 0.03,
                    "max_participation_pct": 0.01,
                    "fail_closed_on_missing_adtv": True,
                    "dd_throttle_pct": 0.08,
                    "dd_throttle_scale": 0.5,
                    "dd_halt_pct": 0.15,
                    "max_sector_pct": 0.35,
                    "max_sector_positions": 2,
                },
                "rebalance": {
                    "cadence_bars": 2,
                    "no_trade_band": 0.01,
                    "cost_buffer_pct": 0.0,
                    "weight_mode": "atr_inv_vol",
                },
            }
        )
        store = OrderStore(tmp_path / "sr_parity.db")
        broker = AsyncMock()
        broker.is_paper = True
        adapter = V2StrategyAdapter(
            defn,
            order_store=store,
            bridge=LiveExecutionBridge(broker),
            broker=broker,
            account_type_override="paper",
        )

        # 1) SOD 일일 손실 한도 초과 시 실전 어댑터 매수 차단 확인
        adapter.set_start_of_day_equity(Decimal("10000000"))
        ts0 = datetime(2023, 6, 15, tzinfo=UTC)
        ts1 = datetime(2023, 6, 16, tzinfo=UTC)
        blocked = adapter.evaluate_symbol(
            symbol="005930",
            ts=ts0,
            market_state=MarketState.TREND_UP,
            forced_reduce_pct=0.0,
            exposure_scale=1.0,
            features={"cci_fast": 50.0, "cci_slow": 20.0},
            current_price=10000.0,
            equity=Decimal("9600000"),
            cash=Decimal("9600000"),
            adtv_20=500_000_000.0,
            atr_pct=0.02,
            sector="IT",
        )
        assert blocked.action == SignalAction.HOLD

        # 2) DD Halt 도달 시 리밸런싱 신규 BUY 전량 차단 확인
        adapter.set_start_of_day_equity(None)
        sel = SelectionResult(
            timestamp=ts0,
            stage1_symbols=["005930", "000660", "035420"],
            stage2_symbols=["005930", "000660", "035420"],
            ranked_symbols=["005930", "000660", "035420"],
            rejection_counts={},
        )

        def get_bar(sym: str, ts: datetime) -> ExecutionBar:
            return ExecutionBar(
                symbol=sym,
                timestamp=ts,
                open=Decimal("10000"),
                high=Decimal("10000"),
                low=Decimal("10000"),
                close=Decimal("10000"),
                volume=Decimal("100000"),
            )

        adtv_map: dict[str, Decimal | None] = {
            "005930": Decimal("500000000"),
            "000660": Decimal("500000000"),
            "035420": None,
        }
        sector_map = {"005930": "IT", "000660": "IT", "035420": "AUTO"}
        atr_map: dict[str, float | None] = {
            "005930": 0.02,
            "000660": 0.04,
            "035420": 0.02,
        }

        halt_decs = adapter.evaluate_rebalance(
            ts=ts0,
            selection=sel,
            market_state=MarketState.TREND_UP,
            forced_reduce_pct=0.0,
            exposure_scale=1.0,
            allow_new_entry=True,
            equity=Decimal("8500000"),
            cash=Decimal("8500000"),
            positions=[],
            get_bar=get_bar,
            drawdown=Decimal("0.15"),
            peak_equity=Decimal("10000000"),
            adtv_map=adtv_map,
            sector_map=sector_map,
            atr_map=atr_map,
        )
        assert halt_decs == []

        # 3) BacktestEngine vs V2StrategyAdapter (atr_inv_vol + 섹터 + ADTV 결측 차단) 0-diff
        bt_pm = EnginePortfolioManager(Decimal("10000000"))
        bt_engine = BacktestEngine(
            BacktestConfig(initial_capital=Decimal("10000000"), start_date=ts0, end_date=ts1),
            bt_pm,
            ExecutionSimulator(CostModel(fee_rate=Decimal("0"), slippage_rate=Decimal("0"))),
            RiskManager(config=build_risk_config_from_definition(defn)),
        )
        bt_engine.run(
            timeline=[ts0, ts1],
            get_bar=get_bar,
            get_target_weights=lambda _ts, snap, _r: build_target_weights(
                sel.ranked_symbols,
                weight_mode=defn.rebalance.weight_mode,
                atr_map=atr_map,
                min_stop_pct=defn.sizing.min_stop_pct,
                max_position_pct=defn.sizing.max_position_pct,
                min_cash_pct=defn.sizing.min_cash_pct,
                drawdown=snap.drawdown,
                dd_throttle_pct=defn.sizing.dd_throttle_pct,
                dd_throttle_scale=defn.sizing.dd_throttle_scale,
                dd_halt_pct=defn.sizing.dd_halt_pct,
            ),
            rebalance_config=rebalance_config_from_definition(defn.rebalance),
            get_uptrend_symbols=lambda _ts: set(sel.stage2_symbols),
            get_sector=lambda sym: sector_map.get(sym, ""),
            get_adtv_20=lambda sym, _ts: adtv_map.get(sym),
        )

        live_pm = EnginePortfolioManager(Decimal("10000000"))
        live_sim = ExecutionSimulator(CostModel(fee_rate=Decimal("0"), slippage_rate=Decimal("0")))
        live_decs = adapter.evaluate_rebalance(
            ts=ts0,
            selection=sel,
            market_state=MarketState.TREND_UP,
            forced_reduce_pct=0.0,
            exposure_scale=1.0,
            allow_new_entry=True,
            equity=Decimal("10000000"),
            cash=Decimal("10000000"),
            positions=[],
            get_bar=get_bar,
            adtv_map=adtv_map,
            sector_map=sector_map,
            atr_map=atr_map,
        )
        for dec in live_decs:
            assert dec.intent is not None
            _st, fill, _ = live_sim.execute(dec.intent, get_bar(dec.symbol, ts1))
            assert fill is not None
            live_pm.apply_buy(fill)

        live_qty = {p.symbol: p.quantity for p in live_pm.get_positions()}
        bt_qty = {p.symbol: p.quantity for p in bt_pm.get_positions()}
        assert live_qty == bt_qty
        assert "035420" not in live_qty
        assert live_qty["005930"] == Decimal("250")
        assert live_qty["000660"] == Decimal("100")
        assert live_qty["005930"] + live_qty["000660"] <= Decimal("350")


class TestStage6ExecutionParity:
    @pytest.mark.asyncio
    async def test_execution_definition_roundtrip_and_bridge_tick_parity(
        self, tmp_path: Path
    ) -> None:
        """ExecutionDefinition이 CostModel·ExecutionSimulator·LiveExecutionBridge 간 정합."""
        defn = strategy_definition_from_dict(
            {
                "strategy_id": "stage6_exec_parity",
                "version": "1.0.0",
                "strategy_kind": "quality_uptrend_rebalance",
                "execution": {
                    "block_limit_down_sell": True,
                    "block_zero_volume": True,
                    "round_to_krx_tick": True,
                    "slippage_cap_pct": 0.005,
                    "etf_symbols": ["102110"],
                },
            }
        )
        assert defn.execution.block_limit_down_sell is True
        assert defn.execution.round_to_krx_tick is True
        assert defn.execution.etf_symbols == ["102110"]

        broker = AsyncMock()
        broker.is_paper = True
        broker.place_buy_order = AsyncMock(
            return_value=OrderResult(
                order_id="brk-exec-1",
                code="005930",
                side=OrderSide.BUY,
                quantity=10,
                price=15_070,
                status=OrderStatusKind.FILLED,
            )
        )
        bridge = LiveExecutionBridge.from_definition(broker, defn)
        adapter = V2StrategyAdapter(
            defn,
            order_store=OrderStore(tmp_path / "exec_par.db"),
            bridge=bridge,
            broker=broker,
            account_type_override="paper",
        )
        assert adapter.fingerprint

        ts = datetime(2026, 6, 15, 9, 0, tzinfo=UTC)
        out = await bridge.submit_intent(
            # 15,000 * 1.005 = 15,075 -> 2023+ KRX 10원 호가 내림 = 15,070
            OrderIntent(
                order_id="exec-1", symbol="005930", side=Side.BUY, quantity=Decimal("10")
            ),
            Decimal("15000"),
            timestamp=ts,
        )
        expected_tick_2026 = 10
        assert out.limit_price == krx_tick_rounder(15_075, Side.BUY)
        assert krx_tick_size(15_075, year=2026) == expected_tick_2026


class TestStage7TrendExitAndLatchParity:
    def test_breakout_2zone_exit_parity_without_cci_and_restart_entry_ts_none(
        self, tmp_path: Path
    ) -> None:
        """CCI 없는 breakout 2-Zone 청산이 백테스트·실전(재시작+entry_timestamp=None) 간 0-diff."""
        defn = strategy_definition_from_dict(
            {
                "strategy_id": "stage7_breakout_2zone",
                "version": "1.0.0",
                "strategy_kind": "breakout",
                "exit": {
                    "atr_stop_mult": 2.5,
                    "max_stop_loss_pct": 0.15,
                    "use_dist_day_stop": True,
                    "stale_time_stop_bars": 15,
                    "profit_activate_pct": 0.04,
                    "profit_lock_pct": 0.008,
                    "exit_channel_bars": 15,
                },
            }
        )
        t0 = datetime(2023, 5, 2, tzinfo=UTC)
        db = tmp_path / "s7_2zone.db"
        store1 = OrderStore(db)
        store1.set_position_meta(PositionMeta("005930", t0.date(), "IT", 10_000, 10))
        broker = _paper_broker()
        adapter1 = V2StrategyAdapter(
            defn,
            order_store=store1,
            bridge=LiveExecutionBridge(broker),
            broker=broker,
            account_type_override="paper",
        )
        direct = create_strategy_for_definition(defn)

        # Day 5: +5% (10,500) -> Zone 2 진입, trail_level 저장 (CCI 피처 전혀 없음!)
        feats_up: dict[str, object] = {
            "entry_atr_pct": 0.03,
            "atr_pct": 0.03,
            "prev_low_15": 10_200.0,
            "body_pct": 0.03,
            "rvol_med_20": 1.3,
            "close_position": 0.8,
        }
        d_ad1 = adapter1.evaluate_symbol(
            symbol="005930",
            ts=t0 + timedelta(days=5),
            market_state=MarketState.TREND_UP,
            forced_reduce_pct=0.0,
            exposure_scale=1.0,
            features=feats_up,
            current_price=10_500.0,
            entry_price=10_000.0,
            entry_timestamp=None,  # 리뷰 #2: entry_timestamp=None 전달 시에도 meta 복원 유지
            bars_since_entry=5,
            equity=Decimal("10000000"),
            cash=Decimal("9900000"),
            position_qty=Decimal("10"),
        )
        s_dir1 = direct.on_bar(
            StrategyContext(
                timestamp=t0 + timedelta(days=5),
                symbol="005930",
                market_state=MarketState.TREND_UP,
                position_held=True,
                bars_since_entry=5,
                entry_price=10_000.0,
                current_price=10_500.0,
                entry_timestamp=canonical_entry_timestamp(t0.date()),
                features=feats_up,
            )
        )
        assert d_ad1.action == s_dir1.action == SignalAction.HOLD
        meta_saved = store1.get_position_meta("005930")
        assert meta_saved is not None and meta_saved.trail_level is not None

        # 프로세스 재시작 후 bars=18 (> stale 15일): Zone 2라 시간손절 면제,
        # prev_low_15 이탈 시 청산
        store2 = OrderStore(db)
        adapter2 = V2StrategyAdapter(
            defn,
            order_store=store2,
            bridge=LiveExecutionBridge(broker),
            broker=broker,
            account_type_override="paper",
        )
        feats_hold = dict(feats_up, prev_low_15=10_200.0)
        d_hold = adapter2.evaluate_symbol(
            symbol="005930",
            ts=t0 + timedelta(days=18),
            market_state=MarketState.TREND_UP,
            forced_reduce_pct=0.0,
            exposure_scale=1.0,
            features=feats_hold,
            current_price=10_300.0,
            entry_price=10_000.0,
            entry_timestamp=None,
            bars_since_entry=18,
            equity=Decimal("10000000"),
            cash=Decimal("9900000"),
            position_qty=Decimal("10"),
        )
        assert d_hold.action == SignalAction.HOLD

        d_exit = adapter2.evaluate_symbol(
            symbol="005930",
            ts=t0 + timedelta(days=19),
            market_state=MarketState.TREND_UP,
            forced_reduce_pct=0.0,
            exposure_scale=1.0,
            features=dict(feats_up, prev_low_15=10_200.0),
            current_price=10_150.0,
            entry_price=10_000.0,
            entry_timestamp=None,
            bars_since_entry=19,
            equity=Decimal("10000000"),
            cash=Decimal("9900000"),
            position_qty=Decimal("10"),
        )
        assert d_exit.action == SignalAction.SELL
        assert d_exit.reason.startswith("donchian_exit_15:")

    def test_dual_supertrend_band_persists_across_restart_for_orthogonal_exit(
        self, tmp_path: Path
    ) -> None:
        """SuperTrend 밴드 상태가 재시작 후에도 OrderStore에서 복원되어 백테스트와 0-diff 일치."""
        defn = strategy_definition_from_dict(
            {
                "strategy_id": "stage7_ortho_dual",
                "version": "1.0.0",
                "strategy_kind": "cci_tuned",
                "exit": {
                    "atr_stop_mult": 2.5,
                    "max_stop_loss_pct": 0.15,
                    "stale_time_stop_bars": 15,
                    "stale_profit_hold_bars": 25,
                    "step_stop_trigger_atr": 1.2,
                    "step_stop_target_atr": 1.0,
                    "profit_activate_pct": 0.05,
                    "profit_lock_pct": 0.02,
                    "supertrend_atr_mult": 2.5,
                    "exit_channel_bars": 10,
                },
            }
        )
        t0 = datetime(2023, 5, 2, tzinfo=UTC)
        db = tmp_path / "s7_dual.db"
        store1 = OrderStore(db)
        store1.set_position_meta(PositionMeta("005930", t0.date(), "IT", 10_000, 10))
        broker = _paper_broker()
        adapter1 = V2StrategyAdapter(
            defn,
            order_store=store1,
            bridge=LiveExecutionBridge(broker),
            broker=broker,
            account_type_override="paper",
        )
        # Day 10: +15% 급등 (hl2=11,500 -> st_band = 10,637.5)
        d1 = adapter1.evaluate_symbol(
            symbol="005930",
            ts=t0 + timedelta(days=10),
            market_state=MarketState.TREND_UP,
            forced_reduce_pct=0.0,
            exposure_scale=1.0,
            features={
                "entry_atr_pct": 0.03,
                "atr_pct": 0.03,
                "hl2": 11_500.0,
                "prev_low_10": 10_900.0,
            },
            current_price=11_500.0,
            entry_price=10_000.0,
            entry_timestamp=None,
            bars_since_entry=10,
            equity=Decimal("10000000"),
            cash=Decimal("9900000"),
            position_qty=Decimal("10"),
        )
        assert d1.action == SignalAction.HOLD
        saved = store1.get_position_meta("005930")
        assert saved is not None and saved.supertrend_level == pytest.approx(10_637.5)

        # 재시작 후 주가가 일중 하락해도 과거 높은 st_band(10,637.5) 기억 -> 동시 이탈 시 즉시 청산
        store2 = OrderStore(db)
        adapter2 = V2StrategyAdapter(
            defn,
            order_store=store2,
            bridge=LiveExecutionBridge(broker),
            broker=broker,
            account_type_override="paper",
        )
        d2 = adapter2.evaluate_symbol(
            symbol="005930",
            ts=t0 + timedelta(days=11),
            market_state=MarketState.TREND_UP,
            forced_reduce_pct=0.0,
            exposure_scale=1.0,
            features={
                "entry_atr_pct": 0.03,
                "atr_pct": 0.03,
                "hl2": 10_500.0,
                "prev_low_10": 10_900.0,
            },
            current_price=10_500.0,
            entry_price=10_000.0,
            entry_timestamp=None,
            bars_since_entry=11,
            equity=Decimal("10000000"),
            cash=Decimal("9900000"),
            position_qty=Decimal("10"),
        )
        assert d2.action == SignalAction.SELL
        assert d2.reason.startswith("dual_trend_exit_10:")


class TestCrossStageLinkageFixes:
    async def test_sizing_uses_exit_atr_stop_mult_and_submit_persists_lockout(
        self, tmp_path: Path
    ) -> None:
        """기계적 청산 시 exit.atr_stop_mult 사이징 연동 및 실전 손절 체결 시 stop_lockout 기록."""
        defn = strategy_definition_from_dict(
            {
                "strategy_id": "cross_stage_fixes",
                "version": "1.0.0",
                "strategy_kind": "breakout",
                "sizing": {
                    "mode": "atr_risk_budget",
                    "regime_scaling_mode": "portfolio_cap_only",
                    "risk_per_trade_pct": 0.01,
                    "max_position_pct": 1.0,
                    "max_order_pct": 1.0,
                    "max_total_invested_pct": 1.0,
                    "min_cash_pct": 0.0,
                },
                "cci_tuning": {"atr_stop_mult": 1.5, "stop_lockout_bars": 5},
                "breakout": {
                    "lookback_bars": 20,
                    "min_rvol_med20": 1.0,
                    "min_close_position": 0.5,
                    "require_bullish_bar": True,
                },
                "exit": {
                    "atr_stop_mult": 3.0,
                    "max_stop_loss_pct": 0.15,
                    "use_dist_day_stop": True,
                },
            }
        )
        t0 = datetime(2023, 5, 2, tzinfo=UTC)
        db = tmp_path / "cross.db"
        store = OrderStore(db)
        broker = AsyncMock()
        broker.is_paper = True
        broker.place_sell_order = AsyncMock(
            return_value=OrderResult(
                order_id="brk-sl-1",
                code="005930",
                side=OrderSide.SELL,
                quantity=66,
                price=9552,
                status=OrderStatusKind.FILLED,
            )
        )
        adapter = V2StrategyAdapter(
            defn,
            order_store=store,
            bridge=LiveExecutionBridge(broker),
            broker=broker,
            account_type_override="paper",
        )
        # 1) exit.atr_stop_mult=3.0, atr=0.05 -> stop_dist=0.15 -> 1% 리스크(100,000)/1500 = 66주
        # (cci_tuning=1.5 기준이면 133주가 되어버림)
        buy_dec = adapter.evaluate_symbol(
            symbol="005930",
            ts=t0,
            market_state=MarketState.TREND_UP,
            forced_reduce_pct=0.0,
            exposure_scale=1.0,
            features={
                "close": 10_500.0,
                "prev_high_20": 10_000.0,
                "rvol_med_20": 1.5,
                "close_position": 0.8,
                "body_pct": 0.03,
                "atr_pct": 0.05,
            },
            current_price=10_000.0,
            equity=Decimal("10000000"),
            cash=Decimal("10000000"),
            position_qty=Decimal("0"),
            adtv_20=5_000_000_000.0,
            atr_pct=0.05,
        )
        assert buy_dec.action == SignalAction.BUY
        assert buy_dec.intent is not None
        assert buy_dec.intent.quantity == Decimal("66")

        # 2) 손절(dist_day_stop) 체결 시 OrderStore에 stop_lockout 영속 기록 -> 이후 매수 차단
        store.set_position_meta(PositionMeta("005930", t0.date(), "IT", 10_000, 66))
        sell_dec = adapter.evaluate_symbol(
            symbol="005930",
            ts=t0 + timedelta(days=1),
            market_state=MarketState.TREND_UP,
            forced_reduce_pct=0.0,
            exposure_scale=1.0,
            features={
                "entry_atr_pct": 0.05,
                "body_pct": -0.04,
                "rvol_med_20": 2.5,
                "close_position": 0.1,
            },
            current_price=9_600.0,
            entry_price=10_000.0,
            entry_timestamp=None,
            bars_since_entry=1,
            equity=Decimal("10000000"),
            cash=Decimal("9340000"),
            position_qty=Decimal("66"),
        )
        assert sell_dec.action == SignalAction.SELL
        assert sell_dec.triggers_stop_lockout is True
        await adapter.submit_decision(sell_dec, ts=t0 + timedelta(days=1))

        # 재시작 후 익일(2023-05-04) 신규 매수 시도 시 stop_lockout 차단
        adapter2 = V2StrategyAdapter(
            defn,
            order_store=OrderStore(db),
            bridge=LiveExecutionBridge(broker),
            broker=broker,
            account_type_override="paper",
        )
        blocked = adapter2.evaluate_symbol(
            symbol="005930",
            ts=t0 + timedelta(days=2),
            market_state=MarketState.TREND_UP,
            forced_reduce_pct=0.0,
            exposure_scale=1.0,
            features={"close": 10_500.0, "prev_high_20": 10_000.0},
            current_price=10_500.0,
            equity=Decimal("10000000"),
            cash=Decimal("10000000"),
            position_qty=Decimal("0"),
            adtv_20=5_000_000_000.0,
            atr_pct=0.05,
        )
        assert blocked.action == SignalAction.HOLD
        assert blocked.reason == "stop_lockout"


class TestPhaseL1LiveSafetyAndFillSync:
    @staticmethod
    def _defn() -> StrategyDefinition:
        return strategy_definition_from_dict(
            {
                "strategy_id": "phase_l1_live",
                "version": "1.0.0",
                "strategy_kind": "breakout",
                "cci_tuning": {"stop_lockout_bars": 5},
                "execution": {
                    "round_to_krx_tick": True,
                    "slippage_cap_pct": 0.005,
                    "etf_symbols": ["102110"],
                },
                "exit": {
                    "atr_stop_mult": 2.5,
                    "max_stop_loss_pct": 0.15,
                    "use_dist_day_stop": True,
                    "tp1_sell_ratio": 0.5,
                    "tp1_trigger_pct": 0.08,
                    "defer_tp1_latch": True,
                },
            }
        )

    @pytest.mark.asyncio
    async def test_safety_gates_and_write_ahead_pending(self, tmp_path: Path) -> None:
        """KillSwitch/CircuitBreaker/Idempotency 차단 및 예외 시 Write-Ahead PENDING 보존."""
        defn = self._defn()
        t0 = datetime(2023, 5, 2, 9, 0, tzinfo=UTC)
        ks = KillSwitch(flag_path=tmp_path / ".halt_trading", env_var="TEST_L1_KS_NONE")
        cb = CircuitBreaker()
        idem = IdempotencyGuard(db_path=tmp_path / "idem.db", fail_closed=True)
        store = OrderStore(tmp_path / "l1_gate.db")
        broker = AsyncMock()
        broker.is_paper = True
        broker.place_buy_order = AsyncMock(
            return_value=OrderResult(
                "KIS-OK", "005930", OrderSide.BUY, 10, 10050, OrderStatusKind.PENDING
            )
        )
        broker.place_sell_order = AsyncMock(
            return_value=OrderResult(
                "KIS-S", "005930", OrderSide.SELL, 10, 9950, OrderStatusKind.PENDING
            )
        )
        adapter = V2StrategyAdapter(
            defn,
            order_store=store,
            bridge=LiveExecutionBridge.from_definition(broker, defn),
            broker=broker,
            account_type_override="paper",
            kill_switch=ks,
            breaker=cb,
            idempotency=idem,
        )
        buy_dec = AdapterDecision(
            symbol="005930",
            as_of=t0.date(),
            action=SignalAction.BUY,
            reason="entry",
            market_state=MarketState.TREND_UP,
            intent=OrderIntent("int-b1", "005930", Side.BUY, Decimal("10")),
            reference_price=Decimal("10000"),
            sector="IT",
            entry_atr_pct=0.03,
        )
        sell_dec = AdapterDecision(
            symbol="005930",
            as_of=t0.date(),
            action=SignalAction.SELL,
            reason="dist_day_stop: body=-3.0%",
            market_state=MarketState.TREND_UP,
            intent=OrderIntent("int-s1", "005930", Side.SELL, Decimal("10")),
            triggers_stop_lockout=True,
            reference_price=Decimal("10000"),
        )

        # 1) KillSwitch 활성 시 BUY 차단, SELL 허용
        ks.trigger("manual halt")
        ks_buy = await adapter.submit_decision(buy_dec, ts=t0)
        assert ks_buy is not None and ks_buy.status == LiveOrderStatus.REJECTED
        assert ks_buy.message.startswith("kill_switch_active:")
        assert broker.place_buy_order.call_count == 0
        ks_sell = await adapter.submit_decision(sell_dec, ts=t0)
        assert ks_sell is not None and ks_sell.status == LiveOrderStatus.PENDING
        assert broker.place_sell_order.call_count == 1
        ks.reset(approved=True)

        # 2) CircuitBreaker 트립 시 BUY 차단
        cb.trip(HaltingReason.DAILY_LOSS_LIMIT, on_date=t0.date())
        cb_buy = await adapter.submit_decision(buy_dec, ts=t0)
        assert cb_buy is not None and cb_buy.status == LiveOrderStatus.REJECTED
        assert cb_buy.message.startswith("circuit_breaker_tripped:")
        assert broker.place_buy_order.call_count == 0
        cb.reset()

        # 3) 첫 BUY 성공 후 동일 키 중복 BUY 차단
        ok_buy = await adapter.submit_decision(buy_dec, ts=t0)
        assert ok_buy is not None and ok_buy.status == LiveOrderStatus.PENDING
        assert broker.place_buy_order.call_count == 1
        dup_buy = await adapter.submit_decision(buy_dec, ts=t0)
        assert dup_buy is not None and dup_buy.status == LiveOrderStatus.REJECTED
        assert dup_buy.message == "duplicate_order_blocked"
        assert broker.place_buy_order.call_count == 1

        # 4) 브로커 네트워크 예외 발생 시 사전 기록된 Write-Ahead PENDING 주문 보존
        broker.place_buy_order = AsyncMock(side_effect=OSError("net timeout"))
        wal_dec = AdapterDecision(
            symbol="000660",
            as_of=t0.date(),
            action=SignalAction.BUY,
            reason="entry",
            market_state=MarketState.TREND_UP,
            intent=OrderIntent("int-wal", "000660", Side.BUY, Decimal("5")),
            reference_price=Decimal("20000"),
        )
        with pytest.raises(OSError, match="net timeout"):
            await adapter.submit_decision(wal_dec, ts=t0)
        wal_ord = store.get_order("int-wal")
        assert wal_ord is not None and wal_ord.state == StoredOrderState.PENDING

    @pytest.mark.asyncio
    async def test_async_pending_fill_sync_position_meta_tp1_and_krx_holiday_lockout(
        self, tmp_path: Path
    ) -> None:
        """PENDING -> PARTIAL -> FILLED 동기화, TP1 래치, 어린이날 제외 5거래일 락아웃."""
        defn = self._defn()
        t0 = datetime(2023, 5, 2, 9, 0, tzinfo=UTC)
        store = OrderStore(tmp_path / "l1_sync.db")
        broker = AsyncMock()
        broker.is_paper = True
        broker.place_buy_order = AsyncMock(
            return_value=OrderResult(
                "KIS-B1", "005930", OrderSide.BUY, 100, 10050, OrderStatusKind.PENDING
            )
        )
        broker.place_sell_order = AsyncMock(
            side_effect=[
                OrderResult(
                    "KIS-TP1", "005930", OrderSide.SELL, 50, 10800, OrderStatusKind.PENDING
                ),
                OrderResult(
                    "KIS-SL", "005930", OrderSide.SELL, 50, 9600, OrderStatusKind.PENDING
                ),
            ]
        )
        adapter = V2StrategyAdapter(
            defn,
            order_store=store,
            bridge=LiveExecutionBridge.from_definition(broker, defn),
            broker=broker,
            account_type_override="paper",
        )
        buy_dec = AdapterDecision(
            symbol="005930",
            as_of=t0.date(),
            action=SignalAction.BUY,
            reason="entry",
            market_state=MarketState.TREND_UP,
            intent=OrderIntent("int-b1", "005930", Side.BUY, Decimal("100")),
            reference_price=Decimal("10000"),
            sector="IT",
            entry_atr_pct=0.03,
        )
        sub = await adapter.submit_decision(buy_dec, ts=t0, sync_fill=False)
        assert sub is not None and sub.status == LiveOrderStatus.PENDING
        bound = store.get_order("KIS-B1")
        assert bound is not None and bound.state == StoredOrderState.SUBMITTED
        assert store.get_position_meta("005930") is None

        # 1회차 PARTIAL(40) -> 2회차 FILLED(100): 누적 140이 아닌 정확히 100주
        broker.get_today_orders = AsyncMock(
            side_effect=[
                [
                    Order(
                        "KIS-B1", "005930", OrderSide.BUY, 100, 10000,
                        filled_quantity=40, status=OrderStatusKind.PARTIAL, created_at=t0,
                    )
                ],
                [
                    Order(
                        "KIS-B1", "005930", OrderSide.BUY, 100, 10000,
                        filled_quantity=100, status=OrderStatusKind.FILLED, created_at=t0,
                    )
                ],
            ]
        )
        done_b = await adapter.sync_and_finalize_order(
            buy_dec,
            order_id="KIS-B1",
            submitted_qty=100,
            limit_price=10050,
            poll_attempts=2,
            ts=t0,
        )
        assert done_b.status == LiveOrderStatus.FILLED
        expected_buy_qty = 100
        expected_rem_qty = 50
        meta = store.get_position_meta("005930")
        assert meta is not None
        assert meta.quantity == expected_buy_qty
        assert meta.entry_date == t0.date()
        assert meta.sector == "IT"
        assert meta.entry_atr_pct == pytest.approx(0.03)

        # TP1 상태 초기화 후 부분 매도(50주) 체결 동기화 -> tp1_taken=True, 락아웃 없음
        adapter._strategy.exit_policy.restore_trail_state(  # noqa: SLF001
            "005930",
            entry_key=canonical_entry_timestamp(t0.date()),
            peak_close=10900.0,
            tp1_taken=False,
            trail_level=10200.0,
        )
        tp1_dec = AdapterDecision(
            symbol="005930",
            as_of=t0.date(),
            action=SignalAction.SELL,
            reason="profit_tp1_partial: pnl=9.00%",
            market_state=MarketState.TREND_UP,
            intent=OrderIntent("int-tp1", "005930", Side.SELL, Decimal("50")),
            sell_ratio=0.5,
            is_tp1_partial=True,
            reference_price=Decimal("10850"),
        )
        broker.get_today_orders = AsyncMock(
            return_value=[
                Order(
                    "KIS-TP1", "005930", OrderSide.SELL, 50, 10800,
                    filled_quantity=50, status=OrderStatusKind.FILLED, created_at=t0,
                )
            ]
        )
        done_tp1 = await adapter.submit_decision(tp1_dec, ts=t0, sync_fill=True, poll_attempts=1)
        assert done_tp1 is not None and done_tp1.status == LiveOrderStatus.FILLED
        meta_after_tp1 = store.get_position_meta("005930")
        assert meta_after_tp1 is not None
        assert meta_after_tp1.quantity == expected_rem_qty
        assert meta_after_tp1.tp1_taken is True
        st = adapter._strategy.exit_policy.get_trail_state("005930")  # noqa: SLF001
        assert st is not None and st[2] is True
        assert "005930" not in store.list_active_lockouts(t0.date())

        # dist_day_stop 전량 매도(50주, 2023-05-02): 메타 삭제 + 어린이날 제외 5거래일(05-10)
        sl_dec = AdapterDecision(
            symbol="005930",
            as_of=t0.date(),
            action=SignalAction.SELL,
            reason="dist_day_stop: body=-3.0%",
            market_state=MarketState.TREND_UP,
            intent=OrderIntent("int-sl", "005930", Side.SELL, Decimal("50")),
            triggers_stop_lockout=True,
            reference_price=Decimal("9600"),
        )
        broker.get_today_orders = AsyncMock(
            return_value=[
                Order(
                    "KIS-SL", "005930", OrderSide.SELL, 50, 9600,
                    filled_quantity=50, status=OrderStatusKind.FILLED, created_at=t0,
                )
            ]
        )
        done_sl = await adapter.submit_decision(sl_dec, ts=t0, sync_fill=True, poll_attempts=1)
        assert done_sl is not None and done_sl.status == LiveOrderStatus.FILLED
        assert store.get_position_meta("005930") is None
        assert "005930" in store.list_active_lockouts(date(2023, 5, 9))
        assert "005930" not in store.list_active_lockouts(date(2023, 5, 10))

    @pytest.mark.asyncio
    async def test_unfilled_stop_sell_reprices_and_finalizes_store(self, tmp_path: Path) -> None:
        """손절 SELL 미체결 시 정정·재호가(cancel_and_reprice_sell)로 체결 확정 및 장부 정리."""
        defn = self._defn()
        t0 = datetime(2023, 5, 2, 9, 0, tzinfo=UTC)
        store = OrderStore(tmp_path / "l1_reprice.db")
        store.set_position_meta(PositionMeta("005930", t0.date(), "IT", 10_000, 50))
        store.create_order(
            order_id="KIS-SL1",
            code="005930",
            side=OrderSide.SELL,
            quantity=50,
            price=9600,
            state=StoredOrderState.SUBMITTED,
        )
        broker = AsyncMock()
        broker.is_paper = True
        broker.get_today_orders = AsyncMock(
            return_value=[
                Order(
                    "KIS-SL1", "005930", OrderSide.SELL, 50, 9600,
                    filled_quantity=0, status=OrderStatusKind.PENDING, created_at=t0,
                )
            ]
        )
        broker.cancel_order = AsyncMock(return_value=True)
        broker.place_sell_order = AsyncMock(
            return_value=OrderResult(
                "KIS-SL2", "005930", OrderSide.SELL, 50, 9550, OrderStatusKind.FILLED
            )
        )
        adapter = V2StrategyAdapter(
            defn,
            order_store=store,
            bridge=LiveExecutionBridge.from_definition(broker, defn),
            broker=broker,
            account_type_override="paper",
        )
        sl_dec = AdapterDecision(
            symbol="005930",
            as_of=t0.date(),
            action=SignalAction.SELL,
            reason="atr_stop: pnl=-8.0%",
            market_state=MarketState.TREND_UP,
            intent=OrderIntent("int-sl1", "005930", Side.SELL, Decimal("50")),
            triggers_stop_lockout=True,
            reference_price=Decimal("9600"),
        )
        out = await adapter.sync_and_finalize_order(
            sl_dec,
            order_id="KIS-SL1",
            submitted_qty=50,
            limit_price=9600,
            poll_attempts=1,
            enable_stop_reprice=True,
            ts=t0,
        )
        assert out.status == LiveOrderStatus.FILLED
        assert out.broker_order_id == "KIS-SL2"
        old_ord = store.get_order("KIS-SL1")
        new_ord = store.get_order("KIS-SL2")
        assert old_ord is not None and old_ord.state == StoredOrderState.CANCELLED
        assert new_ord is not None and new_ord.state == StoredOrderState.FILLED
        assert store.get_position_meta("005930") is None
        assert "005930" in store.list_active_lockouts(date(2023, 5, 9))

    @pytest.mark.asyncio
    async def test_scheduler_submit_v2_decisions_executes_sells_before_buys_and_respects_breaker(
        self, tmp_path: Path
    ) -> None:
        """submit_v2_decisions는 SELL 우선 실행 및 breaker 발동 시 BUY 차단을 보장한다."""
        defn = self._defn()
        t0 = datetime(2023, 5, 2, 9, 0, tzinfo=UTC)
        call_order: list[str] = []
        broker = AsyncMock()
        broker.is_paper = True

        buy_seq = 0
        sell_seq = 0

        async def _fake_buy(code: str, qty: int, price: int | None = None) -> OrderResult:
            nonlocal buy_seq
            buy_seq += 1
            call_order.append(f"BUY:{code}")
            return OrderResult(
                f"B{buy_seq}", code, OrderSide.BUY, qty, price, OrderStatusKind.FILLED
            )

        async def _fake_sell(code: str, qty: int, price: int | None = None) -> OrderResult:
            nonlocal sell_seq
            sell_seq += 1
            call_order.append(f"SELL:{code}")
            return OrderResult(
                f"S{sell_seq}", code, OrderSide.SELL, qty, price, OrderStatusKind.FILLED
            )

        broker.place_buy_order = AsyncMock(side_effect=_fake_buy)
        broker.place_sell_order = AsyncMock(side_effect=_fake_sell)
        store = OrderStore(tmp_path / "sched_ord.db")
        cb = CircuitBreaker()
        adapter = V2StrategyAdapter(
            defn,
            order_store=store,
            bridge=LiveExecutionBridge.from_definition(broker, defn),
            broker=broker,
            account_type_override="paper",
            breaker=cb,
        )
        sched = ExecutionScheduler(
            PortfolioManager(broker),
            broker,
            breaker=cb,
            order_store=store,
            v2_adapter=adapter,
            account_type_override="paper",
        )
        buy_dec = AdapterDecision(
            symbol="000660",
            as_of=t0.date(),
            action=SignalAction.BUY,
            reason="entry",
            market_state=MarketState.TREND_UP,
            intent=OrderIntent("int-sb", "000660", Side.BUY, Decimal("5")),
            reference_price=Decimal("20000"),
        )
        sell_dec = AdapterDecision(
            symbol="005930",
            as_of=t0.date(),
            action=SignalAction.SELL,
            reason="exit",
            market_state=MarketState.TREND_UP,
            intent=OrderIntent("int-ss", "005930", Side.SELL, Decimal("5")),
            reference_price=Decimal("10000"),
        )
        await sched.submit_v2_decisions([buy_dec, sell_dec], ts=t0)
        assert call_order == ["SELL:005930", "BUY:000660"]

        call_order.clear()
        cb.trip(HaltingReason.DAILY_LOSS_LIMIT, on_date=t0.date())
        buy_dec_2 = AdapterDecision(
            symbol="000660",
            as_of=t0.date(),
            action=SignalAction.BUY,
            reason="entry",
            market_state=MarketState.TREND_UP,
            intent=OrderIntent("int-sb-2", "000660", Side.BUY, Decimal("5")),
            reference_price=Decimal("20000"),
        )
        sell_dec_2 = AdapterDecision(
            symbol="005930",
            as_of=t0.date(),
            action=SignalAction.SELL,
            reason="exit",
            market_state=MarketState.TREND_UP,
            intent=OrderIntent("int-ss-2", "005930", Side.SELL, Decimal("5")),
            reference_price=Decimal("10000"),
        )
        await sched.submit_v2_decisions([buy_dec_2, sell_dec_2], ts=t0)
        assert call_order == ["SELL:005930"]

