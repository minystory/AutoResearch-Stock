"""4계층 CCI 튜닝 엔진·리스크·체결·백테스트 통합 테스트 (ADR-040)."""

# ruff: noqa: DTZ001

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from trading_engine.backtest.engine import BacktestConfig, BacktestEngine, Trade
from trading_engine.common import ExecutionStatus, Side
from trading_engine.execution.cost_model import KRX_SELL_TAX_BY_YEAR, CostModel
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.features.engine import FeatureEngine
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.portfolio.portfolio_snapshot import (
    PortfolioSnapshot as RiskPortfolioSnapshot,
)
from trading_engine.risk.risk_manager import RiskManager
from trading_engine.risk.risk_models import (
    MarketSnapshot,
    ProposedOrder,
    RiskCheckRequest,
    RiskConfig,
)
from trading_engine.strategy.candidate_ranker import CandidateRanker
from trading_engine.strategy.cci_tuned import (
    CciTunedCandidate,
    CciTunedExitPolicy,
    create_cci_tuned,
    create_default_strategy,
)
from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.models import MarketState, SignalAction
from trading_engine.strategy.universe_selector import (
    CciTunedUniverseSelector,
    InstrumentMetadata,
    is_krx_common_stock_code,
)
from trading_engine.strategy_def.loader import (
    load_strategy_definition,
    strategy_definition_fingerprint,
    strategy_definition_from_dict,
)
from trading_engine.strategy_def.schemas import (
    CciTuningParameters,
    RankingDefinition,
    RankingRule,
    UniverseDefinition,
)

_PRESET_DIR = Path(__file__).resolve().parents[1] / "configs" / "strategies"


def _make_ohlcv(symbol: str, n: int = 160, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 50000.0 + np.cumsum(rng.normal(50.0, 600.0, n))
    close = np.clip(close, 10000.0, 200000.0)
    return pd.DataFrame(
        {
            "timestamp": pd.date_range("2022-01-03", periods=n, freq="B"),
            "symbol": [symbol] * n,
            "open": close + rng.normal(0.0, 100.0, n),
            "high": close + np.abs(rng.normal(400.0, 150.0, n)),
            "low": close - np.abs(rng.normal(400.0, 150.0, n)),
            "close": close,
            "volume": np.abs(rng.normal(120000.0, 20000.0, n)) + 50000.0,
        }
    )


def _bar(
    sym: str, ts: datetime, ohlc: tuple[int, int, int, int], vol: int = 100000
) -> ExecutionBar:
    o, h, lo, c = ohlc
    return ExecutionBar(
        symbol=sym,
        timestamp=ts,
        open=Decimal(str(o)),
        high=Decimal(str(h)),
        low=Decimal(str(lo)),
        close=Decimal(str(c)),
        volume=Decimal(str(vol)),
    )


def test_feature_engine_cci_family_and_prefix_invariance() -> None:
    df = _make_ohlcv("005930", n=180)
    fe = FeatureEngine()
    full = fe.compute(df)
    for col in ("cci_9", "cci_14", "cci_20", "cci_40", "adtv_20"):
        assert col in full.columns

    tp = ((df["high"] + df["low"] + df["close"]) / 3.0).to_numpy(dtype=float)
    period = 9
    expected_last = (tp[-1] - tp[-period:].mean()) / (
        0.015 * np.abs(tp[-period:] - tp[-period:].mean()).mean()
    )
    assert np.isclose(float(full["cci_9"].iloc[-1]), float(expected_last), rtol=1e-12)

    shocked = df.copy()
    shocked.loc[shocked.index[-10:], ["open", "high", "low", "close"]] *= 3.0
    shocked_feat = fe.compute(shocked)
    cut = len(df) - 11
    pd.testing.assert_series_equal(full["cci_40"].iloc[:cut], shocked_feat["cci_40"].iloc[:cut])
    pd.testing.assert_series_equal(full["adtv_20"].iloc[:cut], shocked_feat["adtv_20"].iloc[:cut])


def test_load_three_presets_and_fingerprint_determinism() -> None:
    names = (
        "cci_tuned_inst_20b.json",
        "cci_tuned_balanced_10b.json",
        "cci_tuned_retail_5b.json",
    )
    adtvs: list[float] = []
    for name in names:
        defn = load_strategy_definition(_PRESET_DIR / name)
        assert defn.strategy_kind == "cci_tuned"
        assert defn.universe.mode == "cci_tuned"
        assert defn.universe.min_adtv20 is not None
        adtvs.append(defn.universe.min_adtv20)
        fp1 = strategy_definition_fingerprint(defn)
        fp2 = strategy_definition_fingerprint(defn)
        assert fp1 == fp2 and len(fp1) == 64
    assert adtvs == [2_000_000_000.0, 1_000_000_000.0, 500_000_000.0]


def test_loader_rejects_unknown_keys_and_invalid_ranges() -> None:
    with pytest.raises(ValueError, match="허용되지 않은 키"):
        strategy_definition_from_dict({"strategy_id": "bad", "unknown_field": 123})
    with pytest.raises(ValueError, match="cci_fast_period"):
        strategy_definition_from_dict(
            {
                "strategy_id": "bad_cci",
                "cci_tuning": {"cci_fast_period": 40, "cci_slow_period": 20},
            }
        )


def test_common_stock_filter_avoids_prefix_false_positives() -> None:
    assert is_krx_common_stock_code("069620")
    assert is_krx_common_stock_code("069960")
    assert not is_krx_common_stock_code("069500")
    assert not is_krx_common_stock_code("005935")


def test_universe_selector_and_ranker_causal_selection() -> None:
    df_a = _make_ohlcv("005930", n=160, seed=1)
    df_b = _make_ohlcv("069620", n=160, seed=2)
    df_pref = _make_ohlcv("005935", n=160, seed=3)

    fe = FeatureEngine()
    prices = {"005930": df_a, "069620": df_b, "005935": df_pref}
    feats = {sym: fe.compute(df) for sym, df in prices.items()}
    idx = len(df_a) - 1
    for sym in ("005930", "069620"):
        feats[sym].loc[idx - 1, "cci_9"] = -120.0
        feats[sym].loc[idx, "cci_40"] = 15.0
        feats[sym].loc[idx, "adtv_20"] = 3_000_000_000.0
        feats[sym].loc[idx, "close_ma60"] = 0.03
    feats["069620"].loc[idx - 1, "cci_9"] = -160.0
    feats["005935"].loc[idx - 1, "cci_9"] = -180.0
    feats["005935"].loc[idx, "cci_40"] = 20.0
    feats["005935"].loc[idx, "adtv_20"] = 3_000_000_000.0

    ts = df_a["timestamp"].iloc[idx].to_pydatetime()
    u_def = UniverseDefinition(
        mode="cci_tuned",
        min_price=1000.0,
        min_adtv20=1_000_000_000.0,
        min_history_bars=120,
        cci_trend_period=40,
        cci_trend_min=-20.0,
        cci_pullback_period=9,
        cci_oversold_level=-100.0,
        oversold_lookback_bars=3,
        require_above_ma60=True,
    )
    selector = CciTunedUniverseSelector(
        u_def,
        prices=prices,
        features=feats,
        metadata={"005930": InstrumentMetadata("005930")},
    )
    assert selector.select(ts) == ["005930", "069620"]

    ranker = CandidateRanker(
        RankingDefinition(
            rules=[
                RankingRule(feature="cci_spread", ascending=False),
                RankingRule(feature="symbol", ascending=True),
            ]
        )
    )
    ranked = ranker.rank(
        {
            "005930": {"cci_spread": 135.0},
            "069620": {"cci_spread": 175.0},
            "999990": {"cci_spread": float("nan")},
        }
    )
    assert ranked == ["069620", "005930"]


def test_cci_tuned_timing_modes_and_exit_grace() -> None:
    params = CciTuningParameters(
        timing_mode="hook_rebound",
        cci_entry=-100.0,
        cci_confirm=-50.0,
        volume_ratio_min=1.0,
        close_position_min=0.5,
        min_hold_before_trend_exit=3,
    )
    strat = create_cci_tuned(params)

    weak_candle = StrategyContext(
        timestamp=datetime(2023, 5, 10),
        symbol="005930",
        market_state=MarketState.TREND_UP,
        features={
            "cci_fast": -30.0,
            "cci_fast_prev": -90.0,
            "cci_fast_recent_min": -130.0,
            "volume_ratio_20": 1.3,
            "close_position": 0.2,
        },
    )
    assert strat.on_bar(weak_candle).action == SignalAction.HOLD

    strong_candle = StrategyContext(
        timestamp=datetime(2023, 5, 10),
        symbol="005930",
        market_state=MarketState.TREND_UP,
        features={
            "cci_fast": -30.0,
            "cci_fast_prev": -90.0,
            "cci_fast_recent_min": -130.0,
            "volume_ratio_20": 1.3,
            "close_position": 0.7,
        },
    )
    assert strat.on_bar(strong_candle).action == SignalAction.BUY

    early_hold = StrategyContext(
        timestamp=datetime(2023, 5, 11),
        symbol="005930",
        position_held=True,
        bars_since_entry=1,
        entry_price=50000.0,
        current_price=49800.0,
        features={"cci_fast": -20.0, "cci_slow": -10.0, "atr_pct": 0.02, "close_ma20": -0.01},
    )
    assert strat.on_bar(early_hold).action == SignalAction.HOLD

    broken = StrategyContext(
        timestamp=datetime(2023, 5, 15),
        symbol="005930",
        position_held=True,
        bars_since_entry=3,
        entry_price=50000.0,
        current_price=49800.0,
        features={"cci_fast": -20.0, "cci_slow": -110.0, "atr_pct": 0.02, "close_ma20": -0.01},
    )
    sig = strat.on_bar(broken)
    assert sig.action == SignalAction.SELL
    assert "trend_break" in sig.reason

    assert create_default_strategy().on_bar(strong_candle).action in (
        SignalAction.BUY,
        SignalAction.HOLD,
    )


def test_risk_manager_symbol_exposure_allows_multi_positions() -> None:
    rm = RiskManager(
        config=RiskConfig(
            max_position_pct=Decimal("0.20"),
            max_order_pct=Decimal("0.20"),
            max_total_invested_pct=Decimal("0.95"),
            min_cash_pct=Decimal("0.05"),
            max_positions=5,
        )
    )
    # 타 종목 보유로 total_exposure=20%여도 신규 종목 노출 0으로 승인되어야 함
    req = RiskCheckRequest(
        order=ProposedOrder(
            symbol="000660",
            side=Side.BUY,
            quantity=Decimal("20"),
            estimated_price=Decimal("100000"),
            current_symbol_exposure=Decimal("0"),
        ),
        portfolio=RiskPortfolioSnapshot(
            timestamp=datetime(2023, 5, 10),
            cash=Decimal("8000000"),
            equity=Decimal("10000000"),
            realized_pnl=Decimal("0"),
            unrealized_pnl=Decimal("0"),
            total_exposure=Decimal("2000000"),
            position_count=1,
            peak_equity=Decimal("10000000"),
            drawdown=Decimal("0"),
        ),
        market=MarketSnapshot(symbol="000660", last_price=Decimal("100000")),
        risk_config=rm.config,
    )
    decision = rm.evaluate(req)
    assert decision.approved
    assert decision.approved_quantity == Decimal("20")


def test_execution_simulator_open_limit_up_and_yearly_tax() -> None:
    sim = ExecutionSimulator(
        cost_model=CostModel(
            fee_rate=Decimal("0.00015"),
            slippage_rate=Decimal("0.002"),
            sell_tax_by_year=KRX_SELL_TAX_BY_YEAR,
        )
    )
    bar_up = _bar("005930", datetime(2020, 3, 20), (13000, 13000, 12500, 13000))
    buy = OrderIntent(order_id="b1", symbol="005930", side=Side.BUY, quantity=Decimal("10"))
    status, fill, reason = sim.execute(buy, bar_up, prev_close=Decimal("10000"))
    assert status == ExecutionStatus.REJECTED
    assert fill is None and reason is not None and "상한가" in reason

    sell = OrderIntent(order_id="s1", symbol="005930", side=Side.SELL, quantity=Decimal("10"))
    status_s, fill_s, _ = sim.execute(sell, bar_up)
    assert status_s == ExecutionStatus.FILLED and fill_s is not None
    assert fill_s.tax == fill_s.gross_value * Decimal("0.0025")


def test_backtest_engine_mtm_trade_recording_and_crisis_dynamic() -> None:
    t0 = datetime(2023, 6, 1)
    t1 = datetime(2023, 6, 2)
    t2 = datetime(2023, 6, 5)
    t3 = datetime(2023, 6, 6)
    timeline = [t0, t1, t2, t3]

    bars = {
        ("AAA", t0): _bar("AAA", t0, (10000, 10100, 9900, 10000)),
        ("AAA", t1): _bar("AAA", t1, (10000, 12000, 10000, 12000)),
        ("AAA", t2): _bar("AAA", t2, (12000, 12000, 11000, 11000)),
        ("AAA", t3): _bar("AAA", t3, (11000, 11000, 10800, 10900)),
        ("BBB", t0): _bar("BBB", t0, (10000, 10100, 9900, 10000)),
        ("BBB", t1): _bar("BBB", t1, (10000, 10000, 9800, 9900)),
        ("BBB", t2): _bar("BBB", t2, (9900, 9900, 9700, 9800)),
        ("BBB", t3): _bar("BBB", t3, (9800, 9900, 9700, 9850)),
    }
    capital = Decimal("10000000")
    pm = PortfolioManager(capital)
    rm = RiskManager(
        config=RiskConfig(
            max_position_pct=Decimal("0.60"),
            max_order_pct=Decimal("0.60"),
            max_total_invested_pct=Decimal("0.95"),
            min_cash_pct=Decimal("0.05"),
            max_positions=2,
        )
    )
    engine = BacktestEngine(
        config=BacktestConfig(
            initial_capital=capital,
            start_date=t0,
            end_date=t3,
            symbols=[],
            slot_count=2,
        ),
        portfolio=pm,
        execution=ExecutionSimulator(),
        risk=rm,
    )

    closed_trades: list[Trade] = []
    buy_sig = SimpleNamespace(action=SimpleNamespace(value="BUY"), reason="entry")

    def get_bar(sym: str, ts: datetime) -> ExecutionBar:
        return bars[(sym, ts)]

    def get_universe(ts: datetime) -> list[str]:
        return ["AAA", "BBB"] if ts == t0 else []

    def get_signal(sym: str, ts: datetime) -> object | None:
        return buy_sig if (ts == t0 and sym in ("AAA", "BBB")) else None

    def get_regime(ts: datetime) -> object:
        if ts == t2:
            return SimpleNamespace(
                allow_new_entry=False, max_gross_exposure=0.0, forced_reduce_pct=1.0
            )
        return SimpleNamespace(allow_new_entry=True, max_gross_exposure=1.0, forced_reduce_pct=0.0)

    res = engine.run(
        timeline=timeline,
        get_bar=get_bar,
        get_signal=get_signal,
        get_regime=get_regime,
        get_universe=get_universe,
        on_trade_closed=closed_trades.append,
    )

    assert res.equity_curve[1].total_equity > capital
    # 동적 유니버스(symbols=[])에서도 t2 위기 청산이 체결되고 Trade 2건이 기록되어야 함
    assert pm.get_position_count() == 0
    assert len(res.trades) == 2
    assert len(closed_trades) == 2
    assert all(t.exit_reason == "crisis_liquidation" for t in res.trades)
    assert CciTunedCandidate is not None and CciTunedExitPolicy is not None


def test_universe_stats_and_total_exposure_reservation() -> None:
    t0 = datetime(2023, 7, 3)
    t1 = datetime(2023, 7, 4)
    t2 = datetime(2023, 7, 5)
    timeline = [t0, t1, t2]
    bars = {
        (sym, ts): _bar(sym, ts, (10000, 10100, 9900, 10000))
        for sym in ("AAA", "BBB", "CCC")
        for ts in timeline
    }
    capital = Decimal("10000000")
    pm = PortfolioManager(capital)
    # max_total_invested_pct=0.50, max_position_pct=0.30 → 당일 동시 진입 시 합산 50% 한도 초과 불가
    rm = RiskManager(
        config=RiskConfig(
            max_position_pct=Decimal("0.30"),
            max_order_pct=Decimal("0.30"),
            max_total_invested_pct=Decimal("0.50"),
            min_cash_pct=Decimal("0.05"),
            max_positions=5,
        )
    )
    engine = BacktestEngine(
        config=BacktestConfig(
            initial_capital=capital,
            start_date=t0,
            end_date=t2,
            symbols=[],
            slot_count=3,  # 1슬롯 약 333만 원 -> 30% 한도로 각 300만 원 시도
        ),
        portfolio=pm,
        execution=ExecutionSimulator(),
        risk=rm,
    )
    buy_sig = SimpleNamespace(action=SimpleNamespace(value="BUY"), reason="entry")

    def get_bar(sym: str, ts: datetime) -> ExecutionBar:
        return bars[(sym, ts)]

    def get_universe(ts: datetime) -> list[str]:
        if ts == t0:
            return ["AAA", "BBB", "CCC"]
        if ts == t1:
            return ["CCC"]
        return []

    def get_signal(_sym: str, ts: datetime) -> object | None:
        return buy_sig if ts == t0 else None

    res = engine.run(
        timeline=timeline,
        get_bar=get_bar,
        get_signal=get_signal,
        get_universe=get_universe,
    )
    stats = res.universe_stats
    assert stats["universe_days"] == 3
    assert stats["avg_daily_universe"] == pytest.approx(4 / 3, abs=0.02)
    assert stats["median_daily_universe"] == 1.0
    assert stats["min_daily_universe"] == 0
    assert stats["max_daily_universe"] == 3
    assert stats["zero_universe_days"] == 1
    assert stats["avg_daily_buy_signals"] == 1.0
    # total_exposure 예약 합산으로 총 투자비율이 max_total_invested_pct(50%) 근처에서 통제됨
    final_exposure = pm.get_total_exposure(
        {"AAA": Decimal("10000"), "BBB": Decimal("10000"), "CCC": Decimal("10000")}
    )
    assert final_exposure <= capital * Decimal("0.51")
