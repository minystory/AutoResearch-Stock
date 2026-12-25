"""테스트 엔진 v2.0 조건 빌딩블록 계약·불변식 단위 테스트."""

# ruff: noqa: DTZ001

from __future__ import annotations

import math
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from trading_engine.backtest.engine import BacktestConfig, BacktestEngine
from trading_engine.common import ExecutionStatus, Side
from trading_engine.execution.cost_model import CostModel
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.execution_simulator import (
    OPEN_GAP_REJECTION_PREFIX,
    ExecutionSimulator,
)
from trading_engine.features.engine import FeatureEngine
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.risk.risk_manager import RiskManager
from trading_engine.risk.risk_models import RiskConfig
from trading_engine.strategy.candidate_ranker import CandidateRanker
from trading_engine.strategy.cci_tuned import CciTunedCandidate, CciTunedExitPolicy
from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.models import MarketState, SignalAction
from trading_engine.strategy.universe_selector import (
    CciTunedUniverseSelector,
    FundamentalSnapshot,
    SelectorPanelCache,
)
from trading_engine.strategy_def.loader import (
    load_strategy_definition,
    strategy_definition_from_dict,
    strategy_definition_to_dict,
)
from trading_engine.strategy_def.schemas import (
    CciTuningParameters,
    RankingDefinition,
    UniverseDefinition,
)

_PRESET_DIR = Path(__file__).resolve().parents[1] / "configs" / "strategies"


def _make_ohlcv(
    n: int = 160,
    *,
    symbol: str = "005930",
    seed: int = 17,
    flat_hl: bool = False,
    constant_vol: bool = False,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2022-01-03", periods=n)
    base = 50000.0 + np.cumsum(rng.normal(40.0, 450.0, size=n))
    close = np.maximum(base, 5000.0)
    if flat_hl:
        open_px = close.copy()
        high = close.copy()
        low = close.copy()
    else:
        open_px = close * (1.0 + rng.normal(0.0, 0.004, size=n))
        spread = np.abs(rng.normal(0.012, 0.005, size=n)) + 0.002
        high = np.maximum(open_px, close) * (1.0 + spread)
        low = np.minimum(open_px, close) * (1.0 - spread)
    vol = (
        np.full(n, 100000.0)
        if constant_vol
        else rng.integers(80000, 350000, size=n).astype(float)
    )
    return pd.DataFrame(
        {
            "timestamp": dates,
            "symbol": [symbol] * n,
            "open": open_px,
            "high": high,
            "low": low,
            "close": close,
            "volume": vol,
        }
    )


def test_v2_features_formulas_nan_guards_and_prefix_invariance() -> None:
    fe = FeatureEngine()
    df = _make_ohlcv(160, seed=42)
    full = fe.compute(df)

    expected_cols = (
        "return_60d",
        "pullback_depth_atr",
        "rvol_med_20",
        "log_vol_z_20",
        "buy_pressure",
        "er_60",
    )
    for col in expected_cols:
        assert col in full.columns

    # 1. return_60d 수식 및 초기 구간 NaN 검증
    assert pd.isna(full["return_60d"].iloc[59])
    assert full["return_60d"].iloc[60] == pytest.approx(
        df["close"].iloc[60] / df["close"].iloc[0] - 1.0, rel=1e-9
    )

    # 2. pullback_depth_atr 수식 검증
    roll_high_20 = df["high"].rolling(20).max().iloc[100]
    expected_pb = (roll_high_20 - df["close"].iloc[100]) / full["atr_14"].iloc[100]
    assert full["pullback_depth_atr"].iloc[100] == pytest.approx(expected_pb, rel=1e-9)

    # 3. rvol_med_20 및 log_vol_z_20: t일 거래량이 t일 기준 분포(shift(1))에 누수되지 않음
    prior_20_vol = df["volume"].iloc[80:100]
    assert full["rvol_med_20"].iloc[100] == pytest.approx(
        df["volume"].iloc[100] / float(prior_20_vol.median()), rel=1e-9
    )
    log_prior = np.log1p(prior_20_vol.to_numpy(dtype=float))
    expected_z = (math.log1p(df["volume"].iloc[100]) - log_prior.mean()) / log_prior.std(ddof=1)
    assert full["log_vol_z_20"].iloc[100] == pytest.approx(expected_z, rel=1e-9)

    # 4. buy_pressure 수식 검증 및 H==L 시 0.5 대체 없이 NaN 유지 검증
    h_val = float(df["high"].iloc[100])
    l_val = float(df["low"].iloc[100])
    c_val = float(df["close"].iloc[100])
    clv_val = (c_val - l_val) / (h_val - l_val)
    assert full["buy_pressure"].iloc[100] == pytest.approx(
        expected_z * (2.0 * clv_val - 1.0), rel=1e-9
    )

    flat_df = _make_ohlcv(80, flat_hl=True, constant_vol=False, seed=7)
    flat_feat = fe.compute(flat_df)
    assert flat_feat["buy_pressure"].isna().all()

    const_px_df = _make_ohlcv(80, flat_hl=True, constant_vol=False, seed=7)
    const_px_df.loc[:, ["open", "high", "low", "close"]] = 10000.0
    const_px_feat = fe.compute(const_px_df)
    assert const_px_feat["pullback_depth_atr"].isna().all()  # atr_14 == 0 -> NaN
    assert const_px_feat["er_60"].isna().all()  # path_sum == 0 -> NaN

    const_vol_df = _make_ohlcv(80, flat_hl=False, constant_vol=True, seed=9)
    const_vol_feat = fe.compute(const_vol_df)
    assert const_vol_feat["log_vol_z_20"].isna().all()  # std == 0 -> NaN
    assert const_vol_feat["buy_pressure"].isna().all()

    # 5. er_60 단조 상승 시 1.0 검증
    mono_df = _make_ohlcv(90, seed=5)
    mono_df["close"] = np.linspace(10000.0, 20000.0, 90)
    mono_feat = fe.compute(mono_df)
    assert mono_feat["er_60"].iloc[70] == pytest.approx(1.0, rel=1e-9)

    # 6. Prefix invariance (cut 이후 데이터 변경 시 :cut 불변)
    cut = 100
    shocked = df.copy()
    shocked.loc[cut:, ["open", "high", "low", "close"]] *= 4.0
    shocked.loc[cut:, "volume"] *= 20.0
    shocked_feat = fe.compute(shocked)
    for col in expected_cols:
        pd.testing.assert_series_equal(full[col].iloc[:cut], shocked_feat[col].iloc[:cut])


def test_universe_selector_staged_guards_and_fail_closed() -> None:
    fe = FeatureEngine()
    symbols = ["005930", "000660", "035420", "005380", "000270", "012330", "051910"]
    prices: dict[str, pd.DataFrame] = {}
    features: dict[str, pd.DataFrame] = {}
    for idx, sym in enumerate(symbols):
        df = _make_ohlcv(140, symbol=sym, seed=100 + idx)
        prices[sym] = df
        features[sym] = fe.compute(df)

    idx_t = 135
    ts = prices["005930"]["timestamp"].iloc[idx_t].to_pydatetime()

    # 모든 종목에 기본 Stage 1 / Stage 2 통과 조건 세팅 후 개별 탈락 사유 주입
    for sym in symbols:
        f = features[sym]
        f.loc[idx_t, "adtv_20"] = 5_000_000_000.0
        f.loc[idx_t, "atr_pct"] = 0.03
        f.loc[idx_t, "rvol_med_20"] = 1.5
        f.loc[idx_t, "close_ma60"] = 0.05
        f.loc[idx_t, "ma20_slope_5d"] = 0.02
        f.loc[idx_t, "pullback_depth_atr"] = 1.1
        f.loc[idx_t, "close_position"] = 0.75
        f.loc[idx_t, "cci_40"] = 30.0
        f.loc[idx_t - 1, "cci_9"] = -120.0
        f.loc[idx_t, "cci_9"] = -80.0

    fundamentals = {
        sym: FundamentalSnapshot(symbol=sym, operating_income_ttm=1e11, credit_ratio=0.02)
        for sym in symbols
    }

    # 000660: Stage 1 과열 탈락 (rvol_med_20 > 3.5)
    features["000660"].loc[idx_t, "rvol_med_20"] = 4.2
    # 035420: Stage 1 펀더멘털 탈락 (영업이익 적자)
    fundamentals["035420"] = FundamentalSnapshot(
        symbol="035420", operating_income_ttm=-1e9, credit_ratio=0.02
    )
    # 005380: Stage 1 펀더멘털 결측 탈락 (fail-closed)
    del fundamentals["005380"]
    # 000270: Stage 1은 통과, Stage 2 pullback_depth_atr 범위 이탈 (< 0.5)
    features["000270"].loc[idx_t, "pullback_depth_atr"] = 0.2
    # 012330: Stage 1은 통과, Stage 2 Vol guard 실패 (H == L 바 -> CLV 미정의)
    flat_px = float(prices["012330"].loc[idx_t, "close"])
    prices["012330"].loc[idx_t, ["open", "high", "low", "close"]] = flat_px
    # 051910: Stage 1은 통과, Stage 2 MA20 기울기 하락 탈락
    features["051910"].loc[idx_t, "ma20_slope_5d"] = -0.01

    defn = UniverseDefinition(
        mode="cci_tuned",
        min_adtv20=1_000_000_000.0,
        require_above_ma60=True,
        require_ma20_slope=True,
        pullback_atr_min=0.5,
        pullback_atr_max=2.0,
        use_overheat_guard=True,
        max_atr_pct=0.07,
        max_rvol_med20=3.5,
        use_vol_guard=True,
        min_clv=0.50,
        min_rvol_med20=1.0,
        use_fundamental_guard=True,
        max_credit_ratio=0.05,
    )
    selector = CciTunedUniverseSelector(
        defn, prices=prices, features=features, fundamentals=fundamentals
    )
    stage1, stage2 = selector.select_staged(ts)

    assert stage1 == ["000270", "005930", "012330", "051910"]
    assert stage2 == ["005930"]
    assert selector.select(ts) == stage2


def test_candidate_ranker_stage1_rankpct_and_no_nan_imputation() -> None:
    ranker = CandidateRanker(
        RankingDefinition(factor_weights=(0.40, 0.0, 0.30, 0.30), max_candidates=None)
    )
    # Stage 1 모수 6종목 (000270는 buy_pressure=NaN -> 모수·후보에서 모두 제외 -> 유효 N=5)
    # flow_score_5는 weight=0.0이므로 None이어도 탈락하지 않아야 함
    stage1_features: dict[str, dict[str, float | None]] = {
        "005930": {"return_60d": 0.40, "flow_score_5": None, "buy_pressure": 0.20, "er_60": 0.20},
        "000660": {"return_60d": 0.10, "flow_score_5": None, "buy_pressure": 0.90, "er_60": 0.90},
        "035420": {"return_60d": 0.30, "flow_score_5": 1.0, "buy_pressure": 0.50, "er_60": 0.50},
        "005380": {"return_60d": 0.20, "flow_score_5": 1.0, "buy_pressure": 0.40, "er_60": 0.40},
        "012330": {"return_60d": 0.05, "flow_score_5": 1.0, "buy_pressure": 0.10, "er_60": 0.10},
        "000270": {
            "return_60d": 0.99,
            "flow_score_5": 1.0,
            "buy_pressure": float("nan"),
            "er_60": 0.99,
        },
    }
    stage2_symbols = ["005930", "000660", "000270"]

    scored = ranker.score_quality_cross_sectional(stage1_features, stage2_symbols)
    scored_map = dict(scored)

    # NaN 활성 팩터 종목(000270)은 0/0.5 대체 없이 명시적으로 제외
    assert "000270" not in scored_map
    assert set(scored_map) == {"005930", "000660"}

    # N=5 Stage 1 모수 기준 RankPct 검증:
    # 005930: return_60d rank=5/5=1.0, buy_pressure rank=2/5=0.4, er_60 rank=2/5=0.4
    #   -> 0.4*1.0 + 0.3*0.4 + 0.3*0.4 = 0.64
    # 000660: return_60d rank=2/5=0.4, buy_pressure rank=5/5=1.0, er_60 rank=5/5=1.0
    #   -> 0.4*0.4 + 0.3*1.0 + 0.3*1.0 = 0.76
    assert scored[0][0] == "000660"
    assert scored_map["000660"] == pytest.approx(0.76, rel=1e-9)
    assert scored_map["005930"] == pytest.approx(0.64, rel=1e-9)

    # 동점 시 종목코드 오름차순 tie-break 검증
    tie_features = {
        "005930": {"return_60d": 0.10, "buy_pressure": 0.10, "er_60": 0.10},
        "000660": {"return_60d": 0.10, "buy_pressure": 0.10, "er_60": 0.10},
    }
    tied = ranker.score_quality_cross_sectional(tie_features, ["005930", "000660"])
    assert [sym for sym, _ in tied] == ["000660", "005930"]


def test_execution_open_gap_guard_and_backtest_telemetry() -> None:
    sim = ExecutionSimulator(CostModel(fee_rate=Decimal("0"), slippage_rate=Decimal("0")))
    ts = datetime(2023, 6, 15)
    bar_gap_5pct = ExecutionBar(
        symbol="005930",
        timestamp=ts,
        open=Decimal("10500"),
        high=Decimal("10600"),
        low=Decimal("10400"),
        close=Decimal("10500"),
        volume=Decimal("1000"),
    )
    buy_order = OrderIntent(order_id="B1", symbol="005930", side=Side.BUY, quantity=Decimal("10"))
    sell_order = OrderIntent(
        order_id="S1", symbol="005930", side=Side.SELL, quantity=Decimal("10")
    )

    st, fill, reason = sim.execute(
        buy_order,
        bar_gap_5pct,
        prev_close=Decimal("10000"),
        max_open_gap_pct=Decimal("0.03"),
    )
    assert st == ExecutionStatus.REJECTED
    assert fill is None
    assert reason is not None and reason.startswith(OPEN_GAP_REJECTION_PREFIX)

    # 매도는 시가 갭 상한 가드에 의해 차단되지 않음
    st_sell, fill_sell, _ = sim.execute(
        sell_order,
        bar_gap_5pct,
        prev_close=Decimal("10000"),
        max_open_gap_pct=Decimal("0.03"),
    )
    assert st_sell == ExecutionStatus.FILLED
    assert fill_sell is not None

    # BacktestEngine.run 통합: D+1 +5% 갭 상승 시 체결 건너뛰고 gap_skipped_count=1 기록
    timeline = [datetime(2023, 6, 14), datetime(2023, 6, 15)]
    bars = {
        timeline[0]: ExecutionBar(
            symbol="005930",
            timestamp=timeline[0],
            open=Decimal("10000"),
            high=Decimal("10100"),
            low=Decimal("9900"),
            close=Decimal("10000"),
            volume=Decimal("1000"),
        ),
        timeline[1]: bar_gap_5pct,
    }

    def get_bar(_sym: str, t: datetime) -> ExecutionBar:
        return bars[t]

    def get_prev_close(_sym: str, t: datetime) -> Decimal | None:
        return Decimal("10000") if t == timeline[1] else None

    def get_signal(_sym: str, t: datetime) -> SimpleNamespace | None:
        if t == timeline[0]:
            return SimpleNamespace(action=SignalAction.BUY, reason="test_buy")
        return None

    pm = PortfolioManager(Decimal("1000000"))
    engine = BacktestEngine(
        BacktestConfig(
            initial_capital=Decimal("1000000"),
            start_date=timeline[0],
            end_date=timeline[-1],
            symbols=["005930"],
            slot_count=1,
        ),
        pm,
        ExecutionSimulator(CostModel(fee_rate=Decimal("0"), slippage_rate=Decimal("0"))),
        RiskManager(
            RiskConfig(
                max_positions=1,
                max_position_pct=Decimal("1"),
                max_total_invested_pct=Decimal("1"),
                min_cash_pct=Decimal("0"),
                max_order_pct=Decimal("1"),
            )
        ),
    )
    res = engine.run(
        timeline=timeline,
        get_bar=get_bar,
        get_signal=get_signal,
        get_prev_close=get_prev_close,
        max_open_gap_pct=Decimal("0.03"),
    )
    assert res.universe_stats["gap_skipped_count"] == 1
    assert pm.get_position("005930") is None

    with pytest.raises(ValueError, match="get_prev_close"):
        engine.run(
            timeline=timeline,
            get_bar=get_bar,
            get_signal=get_signal,
            max_open_gap_pct=Decimal("0.03"),
        )


def test_strategy_def_v2_fields_validation_and_preset_compatibility() -> None:
    # 기존 3종 프리셋 무변경 로드 검증
    for name in (
        "cci_tuned_inst_20b.json",
        "cci_tuned_balanced_10b.json",
        "cci_tuned_retail_5b.json",
    ):
        defn = load_strategy_definition(_PRESET_DIR / name)
        assert defn.universe.use_overheat_guard is False
        assert defn.ranking.factor_weights is None
        assert defn.sizing.max_open_gap_pct is None

    # 신규 v2.0 조건 필드 파싱 및 dict 왕복 직렬화 검증
    payload = {
        "strategy_id": "v2_condition_contract",
        "version": "2.0.0",
        "strategy_kind": "cci_tuned",
        "universe": {
            "mode": "cci_tuned",
            "require_ma20_slope": True,
            "pullback_atr_min": 0.5,
            "pullback_atr_max": 2.0,
            "use_overheat_guard": True,
            "max_atr_pct": 0.07,
            "max_rvol_med20": 3.5,
            "use_vol_guard": True,
            "min_clv": 0.5,
            "min_rvol_med20": 1.0,
            "use_fundamental_guard": True,
            "max_credit_ratio": 0.05,
        },
        "ranking": {
            "factor_weights": [0.4, 0.0, 0.3, 0.3],
            "max_candidates": 5,
        },
        "sizing": {
            "max_open_gap_pct": 0.03,
        },
    }
    parsed = strategy_definition_from_dict(payload)
    round_trip = strategy_definition_from_dict(strategy_definition_to_dict(parsed))
    assert round_trip.ranking.factor_weights == (0.4, 0.0, 0.3, 0.3)
    assert round_trip.sizing.max_open_gap_pct == 0.03
    assert round_trip.universe.use_fundamental_guard is True

    # 잘못된 범위 fail-closed 검증
    bad_pullback = {
        "strategy_id": "bad",
        "universe": {"pullback_atr_min": 2.5, "pullback_atr_max": 1.0},
    }
    with pytest.raises(ValueError):
        strategy_definition_from_dict(bad_pullback)

    bad_weights = {
        "strategy_id": "bad",
        "ranking": {"factor_weights": [0.5, -0.1, 0.3, 0.3]},
    }
    with pytest.raises(ValueError):
        strategy_definition_from_dict(bad_weights)

    zero_weights = {
        "strategy_id": "bad",
        "ranking": {"factor_weights": [0.0, 0.0, 0.0, 0.0]},
    }
    with pytest.raises(ValueError):
        strategy_definition_from_dict(zero_weights)

    bad_gap = {
        "strategy_id": "bad",
        "sizing": {"max_open_gap_pct": -0.01},
    }
    with pytest.raises(ValueError):
        strategy_definition_from_dict(bad_gap)

    bad_entry_max = {
        "strategy_id": "bad",
        "cci_tuning": {
            "timing_mode": "hook_rebound",
            "cci_confirm": -50.0,
            "cci_entry_max": -60.0,
        },
    }
    with pytest.raises(ValueError):
        strategy_definition_from_dict(bad_entry_max)

    bad_min_hold = {
        "strategy_id": "bad",
        "cci_tuning": {"min_hold_bars_for_tp": -1},
    }
    with pytest.raises(ValueError):
        strategy_definition_from_dict(bad_min_hold)


def test_entry_timing_max_cap_fresh_cross_and_min_hold_for_tp() -> None:
    ts = datetime(2023, 6, 15)
    base_feats = {
        "cci_9": 35.0,
        "cci_9_prev": -70.0,
        "cci_fast_recent_min": -120.0,
        "cci_40": 10.0,
        "volume_ratio_20": 1.5,
        "close_position": 0.7,
        "close_ma60": 0.05,
        "atr_pct": 0.02,
    }
    ctx = StrategyContext(
        timestamp=ts,
        symbol="005930",
        market_state=MarketState.TREND_UP,
        position_held=False,
        bars_since_entry=0,
        has_sufficient_history=True,
        features=base_feats,
    )

    # 1. 기본 파라미터: 상한 제한 없음 -> cur=35.0 허용
    assert CciTunedCandidate(CciTuningParameters()).detect(ctx) is not None

    # 2. cci_entry_max=0.0: cur=35.0은 과열 추격으로 차단, cur=-10.0은 허용
    capped = CciTunedCandidate(CciTuningParameters(cci_entry_max=0.0))
    assert capped.detect(ctx) is None
    ctx_ok = StrategyContext(
        timestamp=ts,
        symbol="005930",
        market_state=MarketState.TREND_UP,
        position_held=False,
        bars_since_entry=0,
        has_sufficient_history=True,
        features={**base_feats, "cci_9": -10.0, "cci_9_prev": -60.0},
    )
    assert capped.detect(ctx_ok) is not None

    # 3. require_fresh_confirm_cross=True: prev_fast > cci_confirm(-50)인 2일차 연속 상승 차단
    fresh_only = CciTunedCandidate(
        CciTuningParameters(cci_entry_max=20.0, require_fresh_confirm_cross=True)
    )
    ctx_repeat = StrategyContext(
        timestamp=ts,
        symbol="005930",
        market_state=MarketState.TREND_UP,
        position_held=False,
        bars_since_entry=0,
        has_sufficient_history=True,
        features={**base_feats, "cci_9": -10.0, "cci_9_prev": -30.0},
    )
    assert fresh_only.detect(ctx_repeat) is None
    assert fresh_only.detect(ctx_ok) is not None

    # 4. min_hold_bars_for_tp: 0일 때는 당일(bars_since_entry=0) 과매수 익절 허용, 1일 때는 유예
    exit_ctx = StrategyContext(
        timestamp=ts,
        symbol="005930",
        market_state=MarketState.TREND_UP,
        position_held=True,
        bars_since_entry=0,
        has_sufficient_history=True,
        features={**base_feats, "cci_9": 120.0},
        entry_price=50000.0,
        current_price=50500.0,
    )
    assert CciTunedExitPolicy(CciTuningParameters(min_hold_bars_for_tp=0)).evaluate(
        exit_ctx
    ).should_exit is True
    assert CciTunedExitPolicy(CciTuningParameters(min_hold_bars_for_tp=1)).evaluate(
        exit_ctx
    ).should_exit is False


def test_phase_a_daily_loss_guard_delist_exit_and_max_stop_loss() -> None:
    # 1. CciTuningParameters.max_stop_loss_pct: 고변동성 ATR 손절 상한 캡 + ATR 결측 시에도 동작
    high_vol_ctx = StrategyContext(
        timestamp=datetime(2023, 6, 15),
        symbol="005930",
        market_state=MarketState.TREND_UP,
        position_held=True,
        bars_since_entry=2,
        has_sufficient_history=True,
        features={"atr_pct": 0.06, "cci_9": -10.0},
        entry_price=10000.0,
        current_price=9450.0,  # -5.5%
    )
    # 2 * 6% = 12% 손절이므로 상한 없으면 미발동
    assert CciTunedExitPolicy(CciTuningParameters(atr_stop_mult=2.0)).evaluate(
        high_vol_ctx
    ).should_exit is False
    capped_res = CciTunedExitPolicy(
        CciTuningParameters(atr_stop_mult=2.0, max_stop_loss_pct=0.05)
    ).evaluate(high_vol_ctx)
    assert capped_res.should_exit is True
    assert capped_res.reason.startswith("hard_stop")

    no_atr_ctx = StrategyContext(
        timestamp=datetime(2023, 6, 15),
        symbol="005930",
        market_state=MarketState.TREND_UP,
        position_held=True,
        bars_since_entry=2,
        has_sufficient_history=True,
        features={"cci_9": -10.0},
        entry_price=10000.0,
        current_price=9450.0,
    )
    assert CciTunedExitPolicy(
        CciTuningParameters(max_stop_loss_pct=0.05)
    ).evaluate(no_atr_ctx).should_exit is True

    with pytest.raises(ValueError):
        strategy_definition_from_dict(
            {"strategy_id": "bad", "cci_tuning": {"max_stop_loss_pct": 1.2}}
        )

    # 2. BacktestEngine: 일일 손실 한도(enable_daily_loss_guard) + 장기 거래정지 강제 정리 + 불변식
    timeline = [
        datetime(2023, 6, 12),
        datetime(2023, 6, 13),
        datetime(2023, 6, 14),
        datetime(2023, 6, 15),
        datetime(2023, 6, 16),
    ]

    def get_bar(sym: str, ts: datetime) -> ExecutionBar:
        if sym == "005930":
            # 12~13일 정상(13일 종가 -6% 급락해 일일 손실한도 -3% 발동), 14~16일 거래정지(0)
            if ts == timeline[0]:
                px = Decimal("10000")
            elif ts == timeline[1]:
                px = Decimal("9400")
            else:
                return ExecutionBar(
                    symbol=sym,
                    timestamp=ts,
                    open=Decimal("0"),
                    high=Decimal("0"),
                    low=Decimal("0"),
                    close=Decimal("0"),
                    volume=Decimal("0"),
                )
            return ExecutionBar(
                symbol=sym,
                timestamp=ts,
                open=Decimal("10000") if ts == timeline[1] else px,
                high=Decimal("10000"),
                low=px,
                close=px,
                volume=Decimal("1000"),
            )
        return ExecutionBar(
            symbol=sym,
            timestamp=ts,
            open=Decimal("10000"),
            high=Decimal("10000"),
            low=Decimal("10000"),
            close=Decimal("10000"),
            volume=Decimal("1000"),
        )

    def get_signal(sym: str, ts: datetime) -> SimpleNamespace | None:
        if sym == "005930" and ts == timeline[0]:
            return SimpleNamespace(action=SignalAction.BUY, reason="buy_first")
        if sym == "000660" and ts == timeline[1]:
            return SimpleNamespace(action=SignalAction.BUY, reason="blocked_by_daily_loss")
        return None

    pm = PortfolioManager(Decimal("100000"))
    rm = RiskManager(
        RiskConfig(
            max_positions=2,
            max_position_pct=Decimal("1"),
            max_total_invested_pct=Decimal("1"),
            min_cash_pct=Decimal("0"),
            max_order_pct=Decimal("1"),
            max_daily_loss_pct=Decimal("0.03"),
        )
    )
    engine = BacktestEngine(
        BacktestConfig(
            initial_capital=Decimal("100000"),
            start_date=timeline[0],
            end_date=timeline[-1],
            symbols=["005930", "000660"],
            slot_count=1,
        ),
        pm,
        ExecutionSimulator(CostModel(fee_rate=Decimal("0"), slippage_rate=Decimal("0"))),
        rm,
    )
    res = engine.run(
        timeline=timeline,
        get_bar=get_bar,
        get_signal=get_signal,
        enable_daily_loss_guard=True,
        max_missing_bars_for_delist=3,
        delist_recovery_ratio=Decimal("0"),
    )
    # 000660은 6/13 일일 손실 -6%로 차단됨, 005930은 3일 정지(6/14~6/16) 후 전액 상각 강제 청산됨
    assert pm.get_position("000660") is None
    assert pm.get_position("005930") is None
    assert res.universe_stats["delisted_forced_exits"] == 1
    assert len(res.trades) == 1
    assert res.trades[0].exit_reason == "delisted_forced_exit(missing=3)"
    assert res.trades[0].net_pnl == Decimal("-90000")
    assert res.final_equity == pm.get_cash() == Decimal("10000")
    assert pm.verify_invariants({}) == []
    assert rm.start_of_day_equity is None

    # 3. 일시적 거래정지(< max_missing_bars) 후 거래 재개 시 스트릭 초기화 및 0 아닌 회수율 검증
    timeline2 = [
        datetime(2023, 7, 3),
        datetime(2023, 7, 4),
        datetime(2023, 7, 5),
        datetime(2023, 7, 6),
        datetime(2023, 7, 7),
        datetime(2023, 7, 10),
    ]

    def get_bar2(_sym: str, ts: datetime) -> ExecutionBar:
        # 7/3 신호, 7/4 체결(10,000), 7/5 정지, 7/6 재개(리셋), 7/7·7/10 연속정지
        if ts in (timeline2[2], timeline2[4], timeline2[5]):
            return ExecutionBar(
                symbol="005930",
                timestamp=ts,
                open=Decimal("0"),
                high=Decimal("0"),
                low=Decimal("0"),
                close=Decimal("0"),
                volume=Decimal("0"),
            )
        return ExecutionBar(
            symbol="005930",
            timestamp=ts,
            open=Decimal("10000"),
            high=Decimal("10000"),
            low=Decimal("10000"),
            close=Decimal("10000"),
            volume=Decimal("1000"),
        )

    pm2 = PortfolioManager(Decimal("100000"))
    eng2 = BacktestEngine(
        BacktestConfig(
            initial_capital=Decimal("100000"),
            start_date=timeline2[0],
            end_date=timeline2[-1],
            symbols=["005930"],
            slot_count=1,
        ),
        pm2,
        ExecutionSimulator(CostModel(fee_rate=Decimal("0"), slippage_rate=Decimal("0"))),
        RiskManager(
            RiskConfig(
                max_positions=1,
                max_position_pct=Decimal("1"),
                max_total_invested_pct=Decimal("1"),
                min_cash_pct=Decimal("0"),
                max_order_pct=Decimal("1"),
            )
        ),
    )
    res2 = eng2.run(
        timeline=timeline2,
        get_bar=get_bar2,
        get_signal=lambda _s, t: (
            SimpleNamespace(action=SignalAction.BUY, reason="b") if t == timeline2[0] else None
        ),
        max_missing_bars_for_delist=2,
        delist_recovery_ratio=Decimal("0.2"),
    )
    # 7/5 정지는 7/6 재개로 리셋 -> 7/10(연속 2일 정지)에 20% 회수율(18,000원) 청산
    assert res2.universe_stats["delisted_forced_exits"] == 1
    assert res2.trades[0].exit_timestamp == timeline2[5]
    assert res2.final_equity == Decimal("28000")
    assert pm2.verify_invariants({}) == []


def test_universe_selector_from_cache_and_ranking_feature_extraction() -> None:
    fe = FeatureEngine()
    prices = {"005930": _make_ohlcv(140, symbol="005930", seed=11)}
    features = {"005930": fe.compute(prices["005930"])}
    idx_t = 135
    features["005930"].loc[idx_t, "adtv_20"] = 2_000_000_000.0
    features["005930"].loc[idx_t, "close_ma60"] = 0.05
    features["005930"].loc[idx_t, "cci_40"] = 10.0
    features["005930"].loc[idx_t - 1, "cci_9"] = -110.0
    features["005930"].loc[idx_t, "cci_9"] = -60.0
    ts = prices["005930"]["timestamp"].iloc[idx_t].to_pydatetime()

    defn = UniverseDefinition(
        mode="cci_tuned",
        min_adtv20=1_000_000_000.0,
        require_above_ma60=True,
    )
    direct = CciTunedUniverseSelector(defn, prices=prices, features=features)
    cache = SelectorPanelCache.from_frames(prices, features)
    cached = CciTunedUniverseSelector.from_cache(defn, cache)

    assert direct.select_staged(ts) == cached.select_staged(ts) == (["005930"], ["005930"])
    s1_f, s2_c = cached.extract_ranking_features(ts, ["005930"], ["005930"])
    assert "005930" in s1_f and "005930" in s2_c
    assert s2_c["005930"]["cci_momentum"] == pytest.approx(50.0, rel=1e-9)


def test_extract_ranking_features_includes_flow_score_5_when_present() -> None:
    """feature_arrays에 flow_score_5가 있으면 stage1_factors에 전달해야 한다."""
    fe = FeatureEngine()
    prices = {"005930": _make_ohlcv(140, symbol="005930", seed=11)}
    features = {"005930": fe.compute(prices["005930"])}
    idx_t = 135
    features["005930"]["flow_score_5"] = 0.42
    ts = prices["005930"]["timestamp"].iloc[idx_t].to_pydatetime()
    defn = UniverseDefinition(mode="cci_tuned")
    cache = SelectorPanelCache.from_frames(prices, features)
    cached = CciTunedUniverseSelector.from_cache(defn, cache)
    s1_f, _s2_c = cached.extract_ranking_features(ts, ["005930"], ["005930"])
    assert s1_f["005930"]["flow_score_5"] == pytest.approx(0.42, rel=1e-9)


def test_limit_up_rejection_counted_without_max_open_gap() -> None:
    """max_open_gap_pct=None이어도 상한가 거부는 gap_skipped_count에 집계해야 한다."""
    timeline = [datetime(2023, 6, 14), datetime(2023, 6, 15)]
    bars = {
        timeline[0]: ExecutionBar(
            symbol="005930",
            timestamp=timeline[0],
            open=Decimal("10000"),
            high=Decimal("10100"),
            low=Decimal("9900"),
            close=Decimal("10000"),
            volume=Decimal("1000"),
        ),
        timeline[1]: ExecutionBar(
            symbol="005930",
            timestamp=timeline[1],
            open=Decimal("13000"),
            high=Decimal("13100"),
            low=Decimal("12900"),
            close=Decimal("13000"),
            volume=Decimal("1000"),
        ),
    }

    def get_bar(_sym: str, t: datetime) -> ExecutionBar:
        return bars[t]

    def get_prev_close(_sym: str, t: datetime) -> Decimal | None:
        return Decimal("10000") if t == timeline[1] else None

    def get_signal(_sym: str, t: datetime) -> SimpleNamespace | None:
        if t == timeline[0]:
            return SimpleNamespace(action=SignalAction.BUY, reason="test_buy")
        return None

    pm = PortfolioManager(Decimal("1000000"))
    engine = BacktestEngine(
        BacktestConfig(
            initial_capital=Decimal("1000000"),
            start_date=timeline[0],
            end_date=timeline[-1],
            symbols=["005930"],
            slot_count=1,
        ),
        pm,
        ExecutionSimulator(CostModel(fee_rate=Decimal("0"), slippage_rate=Decimal("0"))),
        RiskManager(
            RiskConfig(
                max_positions=1,
                max_position_pct=Decimal("1"),
                max_total_invested_pct=Decimal("1"),
                min_cash_pct=Decimal("0"),
                max_order_pct=Decimal("1"),
            )
        ),
    )
    res = engine.run(
        timeline=timeline,
        get_bar=get_bar,
        get_signal=get_signal,
        get_prev_close=get_prev_close,
    )
    assert res.universe_stats["gap_skipped_count"] == 1
    assert pm.get_position("005930") is None


def test_min_ma20_slope_pct_option_and_validation() -> None:
    fe = FeatureEngine()
    prices = {"005930": _make_ohlcv(140, symbol="005930", seed=17)}
    features = {"005930": fe.compute(prices["005930"])}
    idx_t = 135
    features["005930"].loc[idx_t, "adtv_20"] = 2_000_000_000.0
    features["005930"].loc[idx_t, "ma20_slope_5d"] = 0.003
    features["005930"].loc[idx_t, "cci_40"] = 10.0
    features["005930"].loc[idx_t - 1, "cci_9"] = -110.0
    features["005930"].loc[idx_t, "cci_9"] = -60.0
    ts = prices["005930"]["timestamp"].iloc[idx_t].to_pydatetime()

    def_zero = UniverseDefinition(
        mode="cci_tuned",
        min_adtv20=1_000_000_000.0,
        require_above_ma60=False,
        cci_trend_min=None,
        require_ma20_slope=True,
        min_ma20_slope_pct=0.0,
    )
    def_half = UniverseDefinition(
        mode="cci_tuned",
        min_adtv20=1_000_000_000.0,
        require_above_ma60=False,
        cci_trend_min=None,
        require_ma20_slope=True,
        min_ma20_slope_pct=0.005,
    )
    assert CciTunedUniverseSelector(def_zero, prices=prices, features=features).select(ts) == [
        "005930"
    ]
    assert CciTunedUniverseSelector(def_half, prices=prices, features=features).select(ts) == []

    # 음수 min_ma20_slope_pct는 로더에서 fail-closed 거부
    with pytest.raises(ValueError, match="min_ma20_slope_pct"):
        strategy_definition_from_dict(
            {
                "strategy_id": "bad_slope",
                "version": "1.0.0",
                "strategy_kind": "cci_tuned",
                "universe": {
                    "mode": "cci_tuned",
                    "require_ma20_slope": True,
                    "min_ma20_slope_pct": -0.01,
                },
            }
        )


def test_cci_tuned_exit_entry_atr_lock_min_stop_and_nan_failsafe() -> None:
    policy = CciTunedExitPolicy(
        CciTuningParameters(atr_stop_mult=2.0, max_stop_loss_pct=None),
        min_stop_pct=0.02,
    )
    ts = datetime(2023, 8, 1)

    # 1. entry_atr_pct=0.03(손절선 -6%) 고정 시, 당일 atr_pct=0.08(-16%)로 커져도 -7%에서 손절
    ctx_locked = StrategyContext(
        timestamp=ts,
        symbol="005930",
        market_state=MarketState.RANGE,
        position_held=True,
        bars_since_entry=2,
        has_sufficient_history=True,
        features={"entry_atr_pct": 0.03, "atr_pct": 0.08, "cci_fast": -10.0},
        entry_price=100.0,
        current_price=93.0,
    )
    dec_locked = policy.evaluate(ctx_locked)
    assert dec_locked.should_exit is True
    assert dec_locked.reason.startswith("atr_stop:")

    # 2. atr_pct 결측(None)이어도 min_stop_pct(2%)로 fail-safe 손절 발동
    ctx_nan = StrategyContext(
        timestamp=ts,
        symbol="005930",
        market_state=MarketState.RANGE,
        position_held=True,
        bars_since_entry=1,
        has_sufficient_history=True,
        features={"atr_pct": None, "cci_fast": -10.0},
        entry_price=100.0,
        current_price=97.5,
    )
    dec_nan = policy.evaluate(ctx_nan)
    assert dec_nan.should_exit is True
    assert dec_nan.reason.startswith("atr_stop:")

    # 3. 저변동(atr_pct=0.005 -> 2*0.005=1%) 종목은 min_stop_pct(2%) 하한 적용으로 -1.5% 미손절
    ctx_low_vol = StrategyContext(
        timestamp=ts,
        symbol="005930",
        market_state=MarketState.RANGE,
        position_held=True,
        bars_since_entry=1,
        has_sufficient_history=True,
        features={"entry_atr_pct": 0.005, "cci_fast": -10.0},
        entry_price=100.0,
        current_price=98.5,
    )
    assert policy.evaluate(ctx_low_vol).should_exit is False
