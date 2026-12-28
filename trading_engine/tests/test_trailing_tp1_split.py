"""Stage 7 TP1 부분 익절 + 잔량 트레일링 스탑 검증 테스트."""

# ruff: noqa: DTZ001, PLR0913, SLF001

from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest

from trading_engine.backtest.engine import BacktestConfig, BacktestEngine, Trade
from trading_engine.execution.cost_model import CostModel
from trading_engine.execution.execution_models import ExecutionBar
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.strategy.cci_tuned import CciTunedExitPolicy
from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.models import Signal, SignalAction
from trading_engine.strategy_def.loader import strategy_definition_from_dict
from trading_engine.strategy_def.schemas import CciTuningParameters

_RUNNER_PATH = Path(__file__).resolve().parents[1] / "scripts" / "run_cci_tuned_study.py"


def _load_runner_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_cci_tuned_study_mod", _RUNNER_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _base_strategy_dict(**cci_overrides: object) -> dict[str, object]:
    cci_cfg: dict[str, object] = {
        "timing_mode": "multi_cci_sync",
        "cci_fast_period": 9,
        "cci_slow_period": 40,
        "cci_entry": -100.0,
        "cci_confirm": -50.0,
        "cci_exit": 100.0,
        "atr_stop_mult": 2.5,
        "time_stop_bars": 20,
        "stop_lockout_bars": 5,
    }
    cci_cfg.update(cci_overrides)
    return {
        "strategy_id": "test_tp1_trail",
        "version": "1.0.0",
        "strategy_kind": "cci_tuned",
        "universe": {"mode": "cci_tuned", "symbols": []},
        "cci_tuning": cci_cfg,
    }


class TestLoaderValidation:
    def test_defaults_none_and_valid_pair(self) -> None:
        d_none = strategy_definition_from_dict(_base_strategy_dict())
        assert d_none.cci_tuning.tp1_sell_ratio is None
        assert d_none.cci_tuning.trail_atr_mult is None

        d_pair = strategy_definition_from_dict(
            _base_strategy_dict(tp1_sell_ratio=0.5, trail_atr_mult=2.0)
        )
        assert d_pair.cci_tuning.tp1_sell_ratio == 0.5
        assert d_pair.cci_tuning.trail_atr_mult == 2.0

    def test_tp1_only_allowed_and_ratio_one_allowed(self) -> None:
        d_tp1 = strategy_definition_from_dict(_base_strategy_dict(tp1_sell_ratio=0.5))
        assert d_tp1.cci_tuning.tp1_sell_ratio == 0.5
        assert d_tp1.cci_tuning.trail_atr_mult is None

        d_one = strategy_definition_from_dict(_base_strategy_dict(tp1_sell_ratio=1.0))
        assert d_one.cci_tuning.tp1_sell_ratio == 1.0

    @pytest.mark.parametrize(
        "overrides",
        [
            {"trail_atr_mult": 2.0},
            {"tp1_sell_ratio": 1.0, "trail_atr_mult": 2.0},
            {"tp1_sell_ratio": 0.0},
            {"tp1_sell_ratio": -0.5},
            {"tp1_sell_ratio": 1.1},
            {"tp1_sell_ratio": 0.5, "trail_atr_mult": 0.0},
            {"tp1_sell_ratio": 0.5, "trail_atr_mult": -1.0},
            {"tp1_sell_ratio": True},
            {"tp1_sell_ratio": "0.5"},
            {"tp1_sell_ratio": float("nan")},
            {"tp1_sell_ratio": 0.5, "trail_atr_mult": float("inf")},
        ],
    )
    def test_invalid_combinations_rejected(self, overrides: dict[str, object]) -> None:
        with pytest.raises(ValueError):
            strategy_definition_from_dict(_base_strategy_dict(**overrides))


class TestExitPolicyTrailingTp1:
    def _ctx(
        self,
        ts: datetime,
        *,
        entry_ts: datetime,
        bars: int,
        entry_px: float = 10000.0,
        cur_px: float = 10000.0,
        cci_fast: float = 50.0,
        entry_atr_pct: float | None = 0.03,
        atr_pct: float | None = 0.03,
        symbol: str = "005930",
    ) -> StrategyContext:
        return StrategyContext(
            timestamp=ts,
            symbol=symbol,
            position_held=True,
            bars_since_entry=bars,
            entry_price=entry_px,
            current_price=cur_px,
            entry_timestamp=entry_ts,
            features={
                "cci_fast": cci_fast,
                "cci_slow": 10.0,
                "entry_atr_pct": entry_atr_pct,
                "atr_pct": atr_pct,
            },
        )

    def test_default_disabled_matches_legacy_overbought_full_exit(self) -> None:
        policy = CciTunedExitPolicy(CciTuningParameters(min_hold_bars_for_tp=1))
        t0 = datetime(2022, 1, 3)
        dec = policy.evaluate(
            self._ctx(t0 + timedelta(days=1), entry_ts=t0, bars=1, cur_px=11000.0, cci_fast=120.0)
        )
        assert dec.should_exit is True
        assert dec.sell_ratio == 1.0
        assert dec.reason.startswith("cci_overbought:")
        assert policy._trail_states == {}

    def test_tp1_latch_no_double_fire_and_monotonic_trail_exit(self) -> None:
        params = CciTuningParameters(
            tp1_sell_ratio=0.5,
            trail_atr_mult=2.0,
            min_hold_bars_for_tp=1,
            time_stop_bars=20,
        )
        policy = CciTunedExitPolicy(params)
        t0 = datetime(2022, 1, 3)

        # Day 1: TP1 발동 (sell_ratio=0.5), peak=11500
        d1 = policy.evaluate(
            self._ctx(t0 + timedelta(days=1), entry_ts=t0, bars=1, cur_px=11500.0, cci_fast=130.0)
        )
        assert d1.should_exit is True
        assert d1.sell_ratio == 0.5
        assert d1.reason.startswith("tp1_partial:")

        # Day 2: TP1 주문 거부 후 재평가되어도 이중 TP1 없음.
        # peak=12000, atr=0.03, k=2.0 -> cand = 12000 - 600 = 11400
        d2 = policy.evaluate(
            self._ctx(
                t0 + timedelta(days=2),
                entry_ts=t0,
                bars=2,
                cur_px=12000.0,
                cci_fast=150.0,
                entry_atr_pct=0.03,
            )
        )
        assert d2.should_exit is False

        # Day 3: ATR이 급등해도 trail_level 하향 금지 (11400 유지). 11500 -> 보유
        d3 = policy.evaluate(
            self._ctx(
                t0 + timedelta(days=3),
                entry_ts=t0,
                bars=3,
                cur_px=11500.0,
                cci_fast=90.0,
                entry_atr_pct=None,
                atr_pct=0.10,
            )
        )
        assert d3.should_exit is False
        assert policy._trail_states["005930"].trail_level == pytest.approx(11400.0)

        # Day 4: 종가 11400 이탈(<= 11400) -> trailing_stop 전량 청산
        d4 = policy.evaluate(
            self._ctx(
                t0 + timedelta(days=4),
                entry_ts=t0,
                bars=4,
                cur_px=11400.0,
                cci_fast=80.0,
                entry_atr_pct=0.03,
            )
        )
        assert d4.should_exit is True
        assert d4.sell_ratio == 1.0
        assert d4.reason.startswith("trailing_stop:")

    def test_zero_price_and_missing_atr_do_not_fire_trailing(self) -> None:
        params = CciTuningParameters(
            tp1_sell_ratio=0.5,
            trail_atr_mult=2.0,
            min_hold_bars_for_tp=1,
        )
        policy = CciTunedExitPolicy(params)
        t0 = datetime(2022, 1, 3)

        assert (
            policy.evaluate(
                self._ctx(
                    t0 + timedelta(days=1),
                    entry_ts=t0,
                    bars=1,
                    cur_px=11000.0,
                    cci_fast=120.0,
                )
            ).sell_ratio
            == 0.5
        )
        # 종가 0 봉 -> 보류
        d_zero = policy.evaluate(
            self._ctx(t0 + timedelta(days=2), entry_ts=t0, bars=2, cur_px=0.0, cci_fast=50.0)
        )
        assert d_zero.should_exit is False
        # ATR 결측 -> 보류
        d_no_atr = policy.evaluate(
            self._ctx(
                t0 + timedelta(days=3),
                entry_ts=t0,
                bars=3,
                cur_px=10500.0,
                entry_atr_pct=None,
                atr_pct=None,
            )
        )
        assert d_no_atr.should_exit is False

    def test_new_entry_timestamp_resets_latch_gc(self) -> None:
        params = CciTuningParameters(
            tp1_sell_ratio=0.5,
            trail_atr_mult=2.0,
            min_hold_bars_for_tp=1,
        )
        policy = CciTunedExitPolicy(params)
        t0 = datetime(2022, 1, 3)
        t1 = datetime(2022, 2, 1)

        d_first = policy.evaluate(
            self._ctx(t0 + timedelta(days=1), entry_ts=t0, bars=1, cur_px=11000.0, cci_fast=120.0)
        )
        assert d_first.reason.startswith("tp1_partial:")

        # 동일 가격 재진입이라도 entry_timestamp가 다르면 래치 초기화 -> TP1 재발동 가능
        d_second = policy.evaluate(
            self._ctx(
                t1 + timedelta(days=1),
                entry_ts=t1,
                bars=1,
                entry_px=10000.0,
                cur_px=11000.0,
                cci_fast=120.0,
            )
        )
        assert d_second.reason.startswith("tp1_partial:")
        assert d_second.sell_ratio == 0.5

    def test_tp1_only_fallback_exits_full_on_next_overbought(self) -> None:
        params = CciTuningParameters(
            tp1_sell_ratio=0.5,
            trail_atr_mult=None,
            min_hold_bars_for_tp=1,
        )
        policy = CciTunedExitPolicy(params)
        t0 = datetime(2022, 1, 3)

        d1 = policy.evaluate(
            self._ctx(t0 + timedelta(days=1), entry_ts=t0, bars=1, cur_px=11000.0, cci_fast=120.0)
        )
        assert d1.reason.startswith("tp1_partial:")
        assert d1.sell_ratio == 0.5

        d2 = policy.evaluate(
            self._ctx(t0 + timedelta(days=2), entry_ts=t0, bars=2, cur_px=11200.0, cci_fast=130.0)
        )
        assert d2.should_exit is True
        assert d2.sell_ratio == 1.0
        assert d2.reason.startswith("cci_overbought:")


class TestBacktestEnginePartialSell:
    def test_accounting_identity_and_roundtrip_pnl(self) -> None:
        fee_rate = Decimal("0.00015")
        tax_rate = Decimal("0.0020")
        slip = Decimal("0")
        cost_model = CostModel(
            fee_rate=fee_rate,
            slippage_rate=slip,
            sell_tax_by_year={2022: tax_rate},
        )
        timeline = [datetime(2022, 1, 3) + timedelta(days=i) for i in range(6)]
        prices = {
            timeline[0]: Decimal("10000"),  # BUY 신호
            timeline[1]: Decimal("10000"),  # BUY 체결 10주@10,000
            timeline[2]: Decimal("12000"),  # TP1 신호 (50%)
            timeline[3]: Decimal("12000"),  # TP1 체결 5주@12,000
            timeline[4]: Decimal("11000"),  # trailing_stop 신호 (전량)
            timeline[5]: Decimal("11000"),  # 최종 체결 5주@11,000
        }
        closed_callbacks: list[Trade] = []

        def get_bar(symbol: str, ts: datetime) -> ExecutionBar:
            px = prices[ts]
            return ExecutionBar(symbol, ts, px, px, px, px, Decimal("100000"))

        def get_signal(symbol: str, ts: datetime) -> Signal | None:
            if ts == timeline[0]:
                return Signal(symbol, ts, SignalAction.BUY, "entry")
            if ts == timeline[2]:
                return Signal(symbol, ts, SignalAction.SELL, "tp1_partial: 120", sell_ratio=0.5)
            if ts == timeline[4]:
                return Signal(symbol, ts, SignalAction.SELL, "trailing_stop: hit", sell_ratio=1.0)
            return None

        engine = BacktestEngine(
            config=BacktestConfig(
                initial_capital=Decimal("1000000"),
                start_date=timeline[0],
                end_date=timeline[-1],
                symbols=["005930"],
            ),
            portfolio=PortfolioManager(Decimal("1000000")),
            execution=ExecutionSimulator(cost_model=cost_model),
        )
        result = engine.run(
            timeline=timeline,
            get_bar=get_bar,
            get_signal=get_signal,
            on_trade_closed=closed_callbacks.append,
        )

        assert len(result.trades) == 2
        assert len(closed_callbacks) == 1

        t_tp1, t_final = result.trades
        assert t_tp1.entry_quantity == Decimal("5")
        assert t_tp1.roundtrip_net_pnl is None
        assert t_final.entry_quantity == Decimal("5")
        assert t_final.entry_timestamp == t_tp1.entry_timestamp

        gross_buy = Decimal("10") * Decimal("10000")
        buy_fee = gross_buy * fee_rate
        gross1 = Decimal("5") * Decimal("12000")
        gross2 = Decimal("5") * Decimal("11000")
        expected_total = (
            gross1
            + gross2
            - gross_buy
            - buy_fee
            - (gross1 + gross2) * fee_rate
            - (gross1 + gross2) * tax_rate
        )
        assert t_final.roundtrip_net_pnl is not None
        assert t_tp1.net_pnl + t_final.net_pnl == expected_total
        assert t_final.roundtrip_net_pnl == expected_total

    def test_floor_zero_falls_back_to_full_exit(self) -> None:
        cost_model = CostModel(
            fee_rate=Decimal("0"),
            slippage_rate=Decimal("0"),
            sell_tax_by_year={2022: Decimal("0")},
        )
        timeline = [datetime(2022, 1, 3) + timedelta(days=i) for i in range(4)]
        closed: list[Trade] = []

        def get_bar(symbol: str, ts: datetime) -> ExecutionBar:
            px = Decimal("10000")
            return ExecutionBar(symbol, ts, px, px, px, px, Decimal("100000"))

        def get_signal(symbol: str, ts: datetime) -> Signal | None:
            if ts == timeline[0]:
                return Signal(symbol, ts, SignalAction.BUY, "entry")
            if ts == timeline[2]:
                # 기본 10주 * 0.05 = 0.5 -> floor 0 -> 전량(10주) 대체
                return Signal(symbol, ts, SignalAction.SELL, "tp1_partial: 120", sell_ratio=0.05)
            return None

        engine = BacktestEngine(
            config=BacktestConfig(
                initial_capital=Decimal("1000000"),
                start_date=timeline[0],
                end_date=timeline[-1],
                symbols=["005930"],
            ),
            portfolio=PortfolioManager(Decimal("1000000")),
            execution=ExecutionSimulator(cost_model=cost_model),
        )
        result = engine.run(
            timeline=timeline,
            get_bar=get_bar,
            get_signal=get_signal,
            on_trade_closed=closed.append,
        )
        assert len(result.trades) == 1
        assert result.trades[0].entry_quantity == Decimal("10")
        assert len(closed) == 1


class TestRunnerHelpers:
    def test_lockout_helper_roundtrip_priority_and_reason_rule(self) -> None:
        runner = _load_runner_module()
        t0 = datetime(2022, 1, 3)
        t1 = datetime(2022, 1, 10)

        # 흑자 라운드트립 + 손실 leg + trailing_stop -> 락아웃 미발동
        win_rt_trail = Trade(
            trade_id="1",
            symbol="005930",
            entry_timestamp=t0,
            entry_price=Decimal("10000"),
            entry_quantity=Decimal("5"),
            exit_timestamp=t1,
            exit_price=Decimal("9500"),
            exit_reason="trailing_stop: hit",
            net_pnl=Decimal("-2500"),
            roundtrip_net_pnl=Decimal("4000"),
        )
        assert runner._should_lockout_on_close(win_rt_trail, 5) is False

        # 흑자 라운드트립 + 손실 leg + trend_break -> 기존 사유 규칙대로 락아웃 유지 (R-01)
        win_rt_break = Trade(
            trade_id="2",
            symbol="005930",
            entry_timestamp=t0,
            entry_price=Decimal("10000"),
            entry_quantity=Decimal("5"),
            exit_timestamp=t1,
            exit_price=Decimal("9500"),
            exit_reason="trend_break: close_ma20=-0.01",
            net_pnl=Decimal("-2500"),
            roundtrip_net_pnl=Decimal("4000"),
        )
        assert runner._should_lockout_on_close(win_rt_break, 5) is True

        # 적자 라운드트립 + trailing_stop -> 락아웃 발동
        loss_rt_trail = Trade(
            trade_id="3",
            symbol="005930",
            entry_timestamp=t0,
            entry_price=Decimal("10000"),
            entry_quantity=Decimal("5"),
            exit_timestamp=t1,
            exit_price=Decimal("9000"),
            exit_reason="trailing_stop: hit",
            net_pnl=Decimal("500"),
            roundtrip_net_pnl=Decimal("-1000"),
        )
        assert runner._should_lockout_on_close(loss_rt_trail, 5) is True


class TestPatchesABC:
    def test_patch_a_bailout_when_est_net_nonpositive(self) -> None:
        params = CciTuningParameters(
            tp1_sell_ratio=0.5,
            trail_atr_mult=2.0,
            min_hold_bars_for_tp=1,
            tp1_require_net_profit=True,
            tp1_cost_buffer_pct=0.008,
        )
        policy = CciTunedExitPolicy(params)
        t0 = datetime(2022, 1, 3)

        # +0.5% - 0.8% = -0.3% <= 0 -> cci_overbought_bailout 전량 청산
        ctx_loss = StrategyContext(
            timestamp=t0 + timedelta(days=1),
            symbol="005930",
            position_held=True,
            bars_since_entry=1,
            entry_price=10000.0,
            current_price=10050.0,
            entry_timestamp=t0,
            features={"cci_fast": 120.0, "cci_slow": 10.0, "entry_atr_pct": 0.03},
        )
        dec_bail = policy.evaluate(ctx_loss)
        assert dec_bail.should_exit is True
        assert dec_bail.sell_ratio == 1.0
        assert dec_bail.reason.startswith("cci_overbought_bailout:")

        # +2.0% - 0.8% = +1.2% > 0 -> tp1_partial 50%
        ctx_win = StrategyContext(
            timestamp=t0 + timedelta(days=2),
            symbol="005930",
            position_held=True,
            bars_since_entry=2,
            entry_price=10000.0,
            current_price=10200.0,
            entry_timestamp=t0,
            features={"cci_fast": 120.0, "cci_slow": 10.0, "entry_atr_pct": 0.03},
        )
        dec_tp1 = policy.evaluate(ctx_win)
        assert dec_tp1.should_exit is True
        assert dec_tp1.sell_ratio == 0.5
        assert dec_tp1.reason.startswith("tp1_partial:")

    def test_patch_b_breakeven_floor_and_time_stop_skip_after_tp1(self) -> None:
        params = CciTuningParameters(
            tp1_sell_ratio=0.5,
            trail_atr_mult=2.0,
            min_hold_bars_for_tp=1,
            time_stop_bars=20,
            tp1_cost_buffer_pct=0.008,
            trail_breakeven_floor=True,
            time_stop_only_before_tp1=True,
        )
        policy = CciTunedExitPolicy(params)
        t0 = datetime(2022, 1, 3)

        # TP1 발동 @ 10,200 (peak=10,200, atr=0.03, k=2 -> peak - 600 = 9,600)
        # 본절 하한 floor = 10,000 * 1.008 = 10,080
        d1 = policy.evaluate(
            StrategyContext(
                timestamp=t0 + timedelta(days=1),
                symbol="005930",
                position_held=True,
                bars_since_entry=1,
                entry_price=10000.0,
                current_price=10200.0,
                entry_timestamp=t0,
                features={"cci_fast": 120.0, "cci_slow": 10.0, "entry_atr_pct": 0.03},
            )
        )
        assert d1.reason.startswith("tp1_partial:")

        # 25봉 경과해도 time_stop 스킵, 종가 10,150 > floor 10,080 -> 보유
        d2 = policy.evaluate(
            StrategyContext(
                timestamp=t0 + timedelta(days=25),
                symbol="005930",
                position_held=True,
                bars_since_entry=25,
                entry_price=10000.0,
                current_price=10150.0,
                entry_timestamp=t0,
                features={"cci_fast": 50.0, "cci_slow": 10.0, "entry_atr_pct": 0.03},
            )
        )
        assert d2.should_exit is False
        assert policy._trail_states["005930"].trail_level == pytest.approx(10080.0)

        # 종가 10,080 이하 -> 본절 하한 trailing_stop 청산
        d3 = policy.evaluate(
            StrategyContext(
                timestamp=t0 + timedelta(days=26),
                symbol="005930",
                position_held=True,
                bars_since_entry=26,
                entry_price=10000.0,
                current_price=10080.0,
                entry_timestamp=t0,
                features={"cci_fast": 50.0, "cci_slow": 10.0, "entry_atr_pct": 0.03},
            )
        )
        assert d3.should_exit is True
        assert d3.reason.startswith("trailing_stop:")

    def test_patch_c_gap_emergency_stop_executes_at_open(self) -> None:
        cost_model = CostModel(
            fee_rate=Decimal("0"),
            slippage_rate=Decimal("0"),
            sell_tax_by_year={2022: Decimal("0")},
        )
        timeline = [datetime(2022, 1, 3) + timedelta(days=i) for i in range(4)]
        opens = {
            timeline[0]: Decimal("10000"),
            timeline[1]: Decimal("10000"),  # 진입 10주@10,000
            timeline[2]: Decimal("8900"),   # 시가 -11% 갭하락 -> 비상 청산
            timeline[3]: Decimal("8500"),
        }
        closed: list[Trade] = []

        def get_bar(symbol: str, ts: datetime) -> ExecutionBar:
            op = opens[ts]
            return ExecutionBar(symbol, ts, op, op, op, op, Decimal("100000"))

        def get_signal(symbol: str, ts: datetime) -> Signal | None:
            if ts == timeline[0]:
                return Signal(symbol, ts, SignalAction.BUY, "entry")
            return None

        engine = BacktestEngine(
            config=BacktestConfig(
                initial_capital=Decimal("1000000"),
                start_date=timeline[0],
                end_date=timeline[-1],
                symbols=["005930"],
            ),
            portfolio=PortfolioManager(Decimal("1000000")),
            execution=ExecutionSimulator(cost_model=cost_model),
        )
        result = engine.run(
            timeline=timeline,
            get_bar=get_bar,
            get_signal=get_signal,
            on_trade_closed=closed.append,
            gap_emergency_stop_pct=Decimal("0.10"),
        )
        assert len(result.trades) == 1
        assert len(closed) == 1
        assert result.trades[0].exit_reason is not None
        assert result.trades[0].exit_reason.startswith("gap_emergency_stop:")
        assert result.trades[0].exit_price == Decimal("8900")
        assert result.trades[0].net_pnl == Decimal("-11000")

    def test_loader_rejects_invalid_cost_buffer(self) -> None:
        with pytest.raises(ValueError):
            strategy_definition_from_dict(_base_strategy_dict(tp1_cost_buffer_pct=-0.01))
        with pytest.raises(ValueError):
            strategy_definition_from_dict(_base_strategy_dict(tp1_cost_buffer_pct=0.25))

    def test_defer_tp1_latch_retries_after_limit_down_rejection_and_confirms_on_fill(
        self,
    ) -> None:
        """defer_tp1_latch=True 시 매도 거절 후에도 tp1_taken=False로 재시도되고 체결 시 확정."""
        cost_model = CostModel(
            fee_rate=Decimal("0"),
            slippage_rate=Decimal("0"),
            sell_tax_by_year={2022: Decimal("0")},
        )
        t0 = datetime(2022, 1, 3)
        timeline = [t0 + timedelta(days=i) for i in range(6)]
        t0, t1, t2, t3, t4, t5 = timeline
        # t1 진입@10000 -> t1 종가 11000 (TP1 발동), t2 점하한가 (-30%, 매도 거절!),
        # t3 종가도 TP1 재시도(11000) -> t4 정상 시가(11000) 체결 확정 -> t5 트레일링 전환
        bars = {
            t0: ExecutionBar(
                "005930", t0, Decimal("10000"), Decimal("10000"),
                Decimal("10000"), Decimal("10000"), Decimal("100000"),
            ),
            t1: ExecutionBar(
                "005930", t1, Decimal("10000"), Decimal("13000"),
                Decimal("10000"), Decimal("13000"), Decimal("100000"),
            ),
            t2: ExecutionBar(
                "005930", t2, Decimal("9100"), Decimal("9100"),
                Decimal("9100"), Decimal("9100"), Decimal("1000"),
            ),
            t3: ExecutionBar(
                "005930", t3, Decimal("10500"), Decimal("11200"),
                Decimal("10500"), Decimal("11000"), Decimal("100000"),
            ),
            t4: ExecutionBar(
                "005930", t4, Decimal("11000"), Decimal("11100"),
                Decimal("10900"), Decimal("11050"), Decimal("100000"),
            ),
            t5: ExecutionBar(
                "005930", t5, Decimal("10100"), Decimal("10100"),
                Decimal("10000"), Decimal("10050"), Decimal("100000"),
            ),
        }
        policy = CciTunedExitPolicy(
            CciTuningParameters(
                atr_stop_mult=3.0,
                cci_trend_exit=None,
                tp1_sell_ratio=0.5,
                trail_atr_mult=2.0,
                trail_breakeven_floor=True,
                tp1_cost_buffer_pct=0.008,
                defer_tp1_latch=True,
            )
        )
        pm = PortfolioManager(Decimal("1000000"))

        def get_bar(_s: str, ts: datetime) -> ExecutionBar:
            return bars[ts]

        def get_prev_close(_s: str, ts: datetime) -> Decimal | None:
            idx = timeline.index(ts)
            return bars[timeline[idx - 1]].close if idx > 0 else None

        def get_signal(symbol: str, ts: datetime) -> Signal | None:
            pos = pm.get_position(symbol)
            if pos is None:
                return Signal(symbol, ts, SignalAction.BUY, "entry") if ts == t0 else None
            dec = policy.evaluate(
                StrategyContext(
                    timestamp=ts,
                    symbol=symbol,
                    position_held=True,
                    bars_since_entry=timeline.index(ts) - 1,
                    entry_price=float(pos.average_entry_price),
                    current_price=float(bars[ts].close),
                    entry_timestamp=pos.entry_timestamp,
                    features={"cci_fast": 130.0, "cci_slow": 20.0, "entry_atr_pct": 0.04},
                )
            )
            if dec.should_exit:
                return Signal(
                    symbol, ts, SignalAction.SELL, dec.reason, sell_ratio=dec.sell_ratio
                )
            return None

        def on_sell_filled(tr: Trade) -> None:
            if tr.exit_reason and tr.exit_reason.startswith("tp1_partial:"):
                policy.confirm_tp1_fill(tr.symbol)

        engine = BacktestEngine(
            config=BacktestConfig(
                initial_capital=Decimal("1000000"),
                start_date=t0,
                end_date=t5,
                symbols=["005930"],
                slot_count=1,
            ),
            portfolio=pm,
            execution=ExecutionSimulator(cost_model=cost_model),
        )
        res = engine.run(
            timeline=timeline,
            get_bar=get_bar,
            get_prev_close=get_prev_close,
            get_signal=get_signal,
            on_sell_filled=on_sell_filled,
            block_limit_down_sell=True,
        )
        assert res.universe_stats["limit_down_skipped_count"] == 1
        # t2 거절 후 t3 재시도 -> t4 시가 50% TP1 체결 -> t5 본절 트레일링 청산(10050 <= 10080)
        assert any(
            tr.exit_reason and tr.exit_reason.startswith("tp1_partial:") for tr in res.trades
        )
        st = policy.get_trail_state("005930")
        assert st is not None and st[2] is True
