"""우상향 우량주 유니버스·필터·횡단면 랭킹 엔진 단위 테스트."""

from __future__ import annotations

from datetime import date
from typing import Any

import numpy as np
import pandas as pd
import pytest

from trading_engine.features.engine import FeatureEngine
from trading_engine.strategy.candidate_ranker import CandidateRanker
from trading_engine.strategy.universe_selector import (
    CciTunedUniverseSelector,
    FundamentalSnapshot,
    SelectorPanelCache,
)
from trading_engine.strategy_def.loader import (
    strategy_definition_from_dict,
    strategy_definition_to_dict,
)
from trading_engine.strategy_def.schemas import (
    RankingDefinition,
    UniverseDefinition,
    WeightedFactorRule,
)


def _make_trend_ohlcv(
    n: int = 270,
    *,
    symbol: str = "005930",
    drift: float = 120.0,
    noise: float = 50.0,
    seed: int = 7,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    steps = drift + rng.normal(0.0, noise, size=n)
    close = np.maximum(20_000.0 + np.cumsum(steps), 2_000.0)
    open_px = close * 0.998
    high = np.maximum(open_px, close) * 1.005
    low = np.minimum(open_px, close) * 0.995
    volume = np.full(n, 150_000.0)
    return pd.DataFrame(
        {
            "timestamp": pd.bdate_range("2022-01-03", periods=n),
            "symbol": [symbol] * n,
            "open": open_px,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        }
    )


def test_feature_engine_signed_er_60_distinguishes_downtrend_from_uptrend() -> None:
    """직선 상승주는 signed_er_60 > 0, 직선 하락주는 signed_er_60 < 0이어야 한다."""
    fe = FeatureEngine()
    up_df = _make_trend_ohlcv(120, drift=200.0, noise=0.0, seed=1)
    down_df = _make_trend_ohlcv(120, drift=-100.0, noise=0.0, seed=2)

    up_feat = fe.compute(up_df)
    down_feat = fe.compute(down_df)

    assert up_feat["signed_er_60"].iloc[-1] == pytest.approx(1.0, rel=1e-9)
    assert down_feat["signed_er_60"].iloc[-1] == pytest.approx(-1.0, rel=1e-9)
    # 기존 er_60 하위 호환(절댓값 1.0 유지) 확인
    assert down_feat["er_60"].iloc[-1] == pytest.approx(1.0, rel=1e-9)
    assert "ma120" in up_feat.columns
    assert "close_ma120" in up_feat.columns
    assert "high_252_ratio" in up_feat.columns

    latest = fe.compute_latest(up_df, "005930")
    assert latest.signed_er_60 == pytest.approx(1.0, rel=1e-9)


def test_quality_uptrend_selector_filters_and_rejection_counts() -> None:
    """quality_uptrend 모드는 CCI 없이 우상향·우량·과열·PIT 시총 게이트를 정확히 적용한다."""
    fe = FeatureEngine()
    symbols = ["005930", "000660", "035420", "005380", "000270", "012330", "051910"]
    prices: dict[str, pd.DataFrame] = {}
    features: dict[str, pd.DataFrame] = {}
    idx_t = 265
    for i, sym in enumerate(symbols):
        df = _make_trend_ohlcv(270, symbol=sym, drift=120.0 + i * 10.0, noise=15.0, seed=10 + i)
        prices[sym] = df
        feat = fe.compute(df)
        feat.loc[idx_t, "adtv_20"] = 3_000_000_000.0
        feat.loc[idx_t, "atr_pct"] = 0.02
        feat.loc[idx_t, "rvol_med_20"] = 1.2
        feat.loc[idx_t, "close_ma60"] = 0.08
        feat.loc[idx_t, "close_ma120"] = 0.12
        feat.loc[idx_t, "ma20_slope_5d"] = 0.02
        feat.loc[idx_t, "signed_er_60"] = 0.55
        feat.loc[idx_t, "high_252_ratio"] = 0.92
        features[sym] = feat

    ts = prices["005930"]["timestamp"].iloc[idx_t].to_pydatetime()
    fundamentals: dict[str, FundamentalSnapshot] = {
        sym: FundamentalSnapshot(
            symbol=sym,
            operating_income_ttm=1e12,
            net_income_ttm=7e11,
            equity=5e12,
            debt_ratio=60.0,
            roa_op=0.12,
            d_roa_op=0.03,
            asof_date=date(2022, 12, 15),
        )
        for sym in symbols
    }

    # 000660: PIT Top-N 제외 (Stage 1 탈락)
    pit_top = {"005930", "035420", "005380", "000270", "012330", "051910"}
    # 035420: 부채비율 250% > 200% (Stage 1 펀더멘털 탈락)
    fundamentals["035420"] = FundamentalSnapshot(
        symbol="035420",
        operating_income_ttm=1e12,
        net_income_ttm=5e11,
        equity=2e12,
        debt_ratio=250.0,
        asof_date=date(2022, 12, 15),
    )
    # 005380: 순이익 적자 (Stage 1 펀더멘털 탈락)
    fundamentals["005380"] = FundamentalSnapshot(
        symbol="005380",
        operating_income_ttm=1e11,
        net_income_ttm=-2e10,
        equity=2e12,
        debt_ratio=80.0,
        asof_date=date(2022, 12, 15),
    )
    # 000270: 직선 하락주 (signed_er_60 < 0 -> Stage 2 탈락)
    features["000270"].loc[idx_t, "signed_er_60"] = -0.45
    # 012330: 고점 대비 52주 비율 미달 (< 0.75 -> Stage 2 탈락)
    features["012330"].loc[idx_t, "high_252_ratio"] = 0.62
    # 051910: 과열 가드 초과 (atr_pct > 0.07 -> Stage 1 탈락)
    features["051910"].loc[idx_t, "atr_pct"] = 0.09

    defn = UniverseDefinition(
        mode="quality_uptrend",
        min_history_bars=252,
        min_adtv20=2_000_000_000.0,
        use_overheat_guard=True,
        max_atr_pct=0.07,
        max_rvol_med20=3.5,
        use_fundamental_guard=True,
        max_credit_ratio=None,
        require_positive_net_income=True,
        max_debt_ratio=200.0,
        max_fundamental_stale_days=150,
        require_above_ma60=True,
        require_above_ma120=True,
        require_ma20_slope=True,
        min_signed_er_60=0.20,
        min_high_252_ratio=0.75,
    )
    cache = SelectorPanelCache.from_frames(prices, features)
    selector = CciTunedUniverseSelector.from_cache(
        defn,
        cache,
        fundamentals=fundamentals,
        pit_universe=lambda _dt: pit_top,
    )

    result = selector.select_with_details(ts)
    assert result.stage1_symbols == ["000270", "005930", "012330"]
    assert result.stage2_symbols == ["005930"]
    assert selector.select(ts) == ["005930"]
    assert result.rejection_counts["NOT_IN_PIT_TOP_N"] == 1
    assert result.rejection_counts["FUND_FAILED"] == 2
    assert result.rejection_counts["OVERHEAT"] == 1
    assert result.rejection_counts["SIGNED_ER_BELOW_MIN"] == 1
    assert result.rejection_counts["HIGH_252_BELOW_MIN"] == 1


def test_cross_sectional_ranker_weighted_factors_and_stage_reference() -> None:
    """가중 팩터 랭커는 역방향(저부채) 및 fail-closed 결측 제외를 지원해야 한다."""
    rank_def = RankingDefinition(
        score_factors=[
            WeightedFactorRule(feature="signed_er_60", weight=0.50, higher_is_better=True),
            WeightedFactorRule(feature="debt_ratio", weight=0.50, higher_is_better=False),
        ],
        max_candidates=2,
        rank_reference="stage2",
    )
    ranker = CandidateRanker(rank_def)

    feats: dict[str, dict[str, Any]] = {
        "005930": {"signed_er_60": 0.80, "debt_ratio": 30.0},
        "000660": {"signed_er_60": 0.50, "debt_ratio": 90.0},
        "035420": {"signed_er_60": 0.60, "debt_ratio": 40.0},
        "005380": {"signed_er_60": 0.99, "debt_ratio": None},
    }
    scored = ranker.score_weighted_factors(feats, ["005930", "000660", "035420", "005380"])
    # 005380은 debt_ratio 결측으로 제외 -> 유효 N=3
    # 005930: er rank=3/3=1.0, debt(낮을수록 우수) rank=3/3=1.0 -> 1.0
    # 035420: er rank=2/3, debt rank=2/3 -> 2/3
    assert [sym for sym, _ in scored] == ["005930", "035420"]
    assert scored[0][1] == pytest.approx(1.0, rel=1e-9)
    assert scored[1][1] == pytest.approx(2.0 / 3.0, rel=1e-9)


def test_select_with_details_end_to_end_ranking_and_loader_roundtrip() -> None:
    """loader JSON 직렬화 왕복 + select_with_details(ts, ranker) 통합 동작을 검증한다."""
    payload = {
        "strategy_id": "quality_uptrend_engine_test",
        "version": "1.0.0",
        "universe": {
            "mode": "quality_uptrend",
            "min_history_bars": 120,
            "min_adtv20": 1_000_000_000.0,
            "use_overheat_guard": True,
            "use_fundamental_guard": True,
            "max_credit_ratio": None,
            "require_positive_net_income": True,
            "max_debt_ratio": 200.0,
            "max_fundamental_stale_days": 150,
            "require_above_ma60": True,
            "require_ma20_slope": True,
            "min_signed_er_60": 0.1,
        },
        "ranking": {
            "score_factors": [
                {"feature": "signed_er_60", "weight": 0.6, "higher_is_better": True},
                {"feature": "roa_op", "weight": 0.4, "higher_is_better": True},
            ],
            "rank_reference": "stage2",
            "max_candidates": 1,
        },
    }
    parsed = strategy_definition_from_dict(payload)
    round_trip = strategy_definition_from_dict(strategy_definition_to_dict(parsed))
    assert round_trip.universe.mode == "quality_uptrend"
    assert round_trip.ranking.rank_reference == "stage2"
    assert len(round_trip.ranking.score_factors) == 2

    fe = FeatureEngine()
    prices = {
        "005930": _make_trend_ohlcv(150, symbol="005930", drift=150.0, noise=5.0, seed=31),
        "000660": _make_trend_ohlcv(150, symbol="000660", drift=140.0, noise=5.0, seed=32),
    }
    idx_t = 145
    features = {}
    for sym, df in prices.items():
        f = fe.compute(df)
        f.loc[idx_t, "adtv_20"] = 2_000_000_000.0
        f.loc[idx_t, "atr_pct"] = 0.02
        f.loc[idx_t, "rvol_med_20"] = 1.0
        f.loc[idx_t, "close_ma60"] = 0.05
        f.loc[idx_t, "ma20_slope_5d"] = 0.02
        features[sym] = f
    features["005930"].loc[idx_t, "signed_er_60"] = 0.40
    features["000660"].loc[idx_t, "signed_er_60"] = 0.85

    ts = prices["005930"]["timestamp"].iloc[idx_t].to_pydatetime()
    fundamentals = {
        "005930": FundamentalSnapshot(
            symbol="005930",
            operating_income_ttm=1e12,
            net_income_ttm=8e11,
            equity=5e12,
            debt_ratio=50.0,
            roa_op=0.10,
            asof_date=date(2022, 7, 15),
        ),
        "000660": FundamentalSnapshot(
            symbol="000660",
            operating_income_ttm=1e12,
            net_income_ttm=8e11,
            equity=5e12,
            debt_ratio=50.0,
            roa_op=0.22,
            asof_date=date(2022, 7, 15),
        ),
    }
    selector = CciTunedUniverseSelector(
        round_trip.universe,
        prices=prices,
        features=features,
        fundamentals=fundamentals,
    )
    ranker = CandidateRanker(round_trip.ranking)
    res = selector.select_with_details(ts, ranker=ranker)
    assert res.stage2_symbols == ["000660", "005930"]
    assert res.ranked_symbols == ["000660"]
    assert res.scores["000660"] == pytest.approx(1.0, rel=1e-9)


def test_select_with_details_entry_filter_preserves_reference_and_skips_held() -> None:
    """entry_filter는 stage2 모수 기준을 유지하면서 기보유·미신호 종목을 제외해야 한다."""
    fe = FeatureEngine()
    symbols = ["005930", "000660", "035420"]
    prices = {
        sym: _make_trend_ohlcv(150, symbol=sym, drift=120.0, noise=5.0, seed=40 + i)
        for i, sym in enumerate(symbols)
    }
    idx_t = 145
    features = {}
    for sym, df in prices.items():
        f = fe.compute(df)
        f.loc[idx_t, "adtv_20"] = 2_000_000_000.0
        f.loc[idx_t, "close_ma60"] = 0.05
        f.loc[idx_t, "ma20_slope_5d"] = 0.02
        features[sym] = f
    features["005930"].loc[idx_t, "signed_er_60"] = 0.90  # 1위지만 이미 보유 중 가정
    features["000660"].loc[idx_t, "signed_er_60"] = 0.60  # 2위 (신규 진입 가능)
    features["035420"].loc[idx_t, "signed_er_60"] = 0.30  # 3위

    ts = prices["005930"]["timestamp"].iloc[idx_t].to_pydatetime()
    selector = CciTunedUniverseSelector(
        UniverseDefinition(
            mode="quality_uptrend",
            min_history_bars=120,
            min_adtv20=1_000_000_000.0,
            require_above_ma60=True,
            require_ma20_slope=True,
            min_signed_er_60=0.1,
        ),
        prices=prices,
        features=features,
    )
    ranker = CandidateRanker(
        RankingDefinition(
            score_factors=[WeightedFactorRule(feature="signed_er_60", weight=1.0)],
            rank_reference="stage2",
            max_candidates=1,
        )
    )

    held = {"005930"}
    res = selector.select_with_details(
        ts,
        ranker=ranker,
        entry_filter=lambda sym: sym not in held,
    )
    assert res.stage2_symbols == ["000660", "005930", "035420"]
    # 005930은 제외되어 000660이 Top-1 슬롯을 차지하되, 점수는 stage2 전체 3종목 기준(2/3)으로 유지
    assert res.ranked_symbols == ["000660"]
    assert res.scores["000660"] == pytest.approx(2.0 / 3.0, rel=1e-9)


def test_loader_rejects_insufficient_warmup_for_ma120_or_high252() -> None:
    """MA120/252봉 고점 비율 사용 시 min_history_bars가 부족하면 ValueError를 발생시켜야 한다."""
    with pytest.raises(ValueError, match="252"):
        strategy_definition_from_dict(
            {
                "strategy_id": "bad_high252_warmup",
                "universe": {
                    "mode": "quality_uptrend",
                    "min_history_bars": 120,
                    "min_high_252_ratio": 0.75,
                },
            }
        )

    with pytest.raises(ValueError, match="120"):
        strategy_definition_from_dict(
            {
                "strategy_id": "bad_ma120_warmup",
                "universe": {
                    "mode": "quality_uptrend",
                    "min_history_bars": 60,
                    "require_above_ma120": True,
                },
            }
        )


def test_loader_roundtrips_breakout_and_rebalance_definitions() -> None:
    """breakout·rebalance 섹션 왕복 직렬화와 잘못된 범위 fail-closed 검증을 확인한다."""
    parsed = strategy_definition_from_dict(
        {
            "strategy_id": "rebalance_roundtrip",
            "version": "1.0.0",
            "strategy_kind": "quality_uptrend_rebalance",
            "universe": {"mode": "quality_uptrend", "min_history_bars": 120},
            "breakout": {
                "lookback_bars": 55,
                "min_rvol_med20": 1.5,
                "min_close_position": 0.7,
                "require_bullish_bar": False,
                "max_extension_atr": 2.5,
            },
            "rebalance": {
                "cadence_bars": 20,
                "no_trade_band": 0.05,
                "cost_buffer_pct": 0.003,
                "protect_profitable_uptrend": True,
                "trim_protected_above_max_pct": True,
                "max_position_pct": 0.25,
            },
        }
    )
    rt = strategy_definition_from_dict(strategy_definition_to_dict(parsed))
    assert rt.strategy_kind == "quality_uptrend_rebalance"
    assert rt.breakout.lookback_bars == 55
    assert rt.rebalance.protect_profitable_uptrend is True
    assert rt.rebalance.max_position_pct == 0.25

    with pytest.raises(ValueError, match="lookback_bars"):
        strategy_definition_from_dict(
            {"strategy_id": "bad_brk", "breakout": {"lookback_bars": 10}}
        )
    with pytest.raises(ValueError, match="no_trade_band"):
        strategy_definition_from_dict(
            {"strategy_id": "bad_reb", "rebalance": {"no_trade_band": 1.2}}
        )
