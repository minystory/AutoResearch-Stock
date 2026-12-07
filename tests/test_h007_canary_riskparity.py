"""H-007 카나리아 리스크패리티 포트폴리오 엔진 단위 테스트."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from src.portfolio.h007_canary_riskparity import (
    DEFAULT_CANARY_ETFS,
    DEFAULT_CASH_ETF,
    DEFAULT_NO_TRADE_BAND,
    DEFAULT_TREND_ETFS,
    H007PortfolioConfig,
    build_h007_backtest_config,
    compute_13612w_excess_scores,
    compute_canary_risk_budget,
    compute_h007_weights,
    run_h007_backtest,
    waterfill_capped_weights,
)


def _make_ohlc_from_returns(
    dates: pd.DatetimeIndex,
    daily_returns: np.ndarray,
    start_price: float = 10_000.0,
) -> pd.DataFrame:
    """일간 수익률 배열로 결정적 OHLCV 데이터프레임을 생성한다."""
    prices = np.empty(len(dates), dtype=float)
    prices[0] = start_price
    for idx in range(1, len(dates)):
        prices[idx] = prices[idx - 1] * (1.0 + float(daily_returns[idx - 1]))
    rounded = np.maximum(1.0, np.round(prices, 4))
    return pd.DataFrame(
        {
            "open": rounded,
            "high": rounded * 1.005,
            "low": rounded * 0.995,
            "close": rounded,
            "volume": 100_000,
        },
        index=dates,
    )


def _make_constant_growth_frame(
    dates: pd.DatetimeIndex,
    daily_rate: float,
    start_price: float = 10_000.0,
) -> pd.DataFrame:
    """고정 일간 복리 수익률을 갖는 합성 OHLC 데이터프레임을 생성한다."""
    rets = np.full(len(dates) - 1, daily_rate, dtype=float)
    return _make_ohlc_from_returns(dates, rets, start_price=start_price)


def test_config_validation_rejects_invalid_inputs() -> None:
    """H007PortfolioConfig가 잘못된 파라미터 조합을 엄격히 거부하는지 검증한다."""
    with pytest.raises(ValueError, match="canary_etfs"):
        H007PortfolioConfig(canary_etfs=("999999",))

    with pytest.raises(ValueError, match="cash_etf"):
        H007PortfolioConfig(cash_etf=DEFAULT_TREND_ETFS[0])

    with pytest.raises(ValueError, match="momentum_weights"):
        H007PortfolioConfig(momentum_weights=(12.0, 4.0, 2.0))

    with pytest.raises(ValueError, match="momentum_weights"):
        H007PortfolioConfig(momentum_weights=(12.0, 0.0, 2.0, 1.0))

    with pytest.raises(ValueError, match="vol_lookback"):
        H007PortfolioConfig(vol_lookback=1)

    with pytest.raises(ValueError, match="max_single_weight"):
        H007PortfolioConfig(max_single_weight=1.5)


def test_13612w_excess_scores_exact_weighting_and_causality() -> None:
    """13612W 가중치(12,4,2,1)/19 정확성과 기준일 이후 미래 가격 차단(인과성)을 검증한다."""
    dates = pd.bdate_range("2020-01-02", periods=300)
    as_of = dates[260].date()

    # 현금 ETF: 고정 가격 10,000 (수익률 0%)
    cash_df = _make_constant_growth_frame(dates, daily_rate=0.0, start_price=10_000.0)

    # 자산 069500: 구간별로 정확히 알려진 가격 설정
    closes = np.full(len(dates), 10_000.0, dtype=float)
    # as_of = index 260에서:
    # C(D) = 12,000, C(D-21) = 10,000 -> e_21 = +0.20
    # C(D-63) = 11,000 -> e_63 = 12000/11000 - 1
    # C(D-126) = 10,500 -> e_126 = 12000/10500 - 1
    # C(D-252) = 10,000 -> e_252 = +0.20
    closes[260] = 12_000.0
    closes[260 - 21] = 10_000.0
    closes[260 - 63] = 11_000.0
    closes[260 - 126] = 10_500.0
    closes[260 - 252] = 10_000.0

    asset_df = pd.DataFrame(
        {"open": closes, "close": closes},
        index=dates,
    )
    prices: dict[str, pd.DataFrame] = {
        DEFAULT_CASH_ETF: cash_df,
        "069500": asset_df,
    }
    for code in DEFAULT_TREND_ETFS[1:]:
        prices[code] = _make_constant_growth_frame(dates, daily_rate=0.0, start_price=10_000.0)

    cfg = H007PortfolioConfig()
    scores_before = compute_13612w_excess_scores(prices, as_of, cfg)

    expected_score = (
        12.0 * (12_000.0 / 10_000.0 - 1.0)
        + 4.0 * (12_000.0 / 11_000.0 - 1.0)
        + 2.0 * (12_000.0 / 10_500.0 - 1.0)
        + 1.0 * (12_000.0 / 10_000.0 - 1.0)
    ) / 19.0
    assert scores_before["069500"] == pytest.approx(expected_score, abs=1e-12)
    assert scores_before["143850"] == pytest.approx(0.0, abs=1e-12)

    # 미래 구간(as_of 다음 날부터)에 극단적 가격 급등 주입 -> 점수 완전 불변이어야 함
    spiked_df = asset_df.copy()
    spiked_df.iloc[261:] = 999_999.0
    prices_spiked = dict(prices)
    prices_spiked["069500"] = spiked_df

    scores_after = compute_13612w_excess_scores(prices_spiked, as_of, cfg)
    assert scores_after == scores_before


def test_13612w_insufficient_history_returns_zero() -> None:
    """룩백 길이(252+1) 미만 시계열에서는 점수가 0.0으로 안전 폴백되는지 검증한다."""
    dates = pd.bdate_range("2021-01-04", periods=100)
    as_of = dates[-1].date()
    prices = {
        code: _make_constant_growth_frame(dates, daily_rate=0.002)
        for code in (*DEFAULT_TREND_ETFS, DEFAULT_CASH_ETF)
    }
    scores = compute_13612w_excess_scores(prices, as_of, H007PortfolioConfig())
    assert all(val == 0.0 for val in scores.values())


def test_canary_risk_budget_levels_and_empty_active_set() -> None:
    """카나리아 음수 개수 k=0,1,2,3별 위험 예산과 빈 활성 집합 100% 현금 스윕을 검증한다."""
    assert compute_canary_risk_budget(
        {"069500": 0.05, "143850": 0.03, "152380": 0.01}, DEFAULT_CANARY_ETFS
    ) == pytest.approx(1.0)
    assert compute_canary_risk_budget(
        {"069500": -0.01, "143850": 0.03, "152380": 0.01}, DEFAULT_CANARY_ETFS
    ) == pytest.approx(0.75)
    assert compute_canary_risk_budget(
        {"069500": -0.01, "143850": 0.0, "152380": 0.01}, DEFAULT_CANARY_ETFS
    ) == pytest.approx(0.50)
    assert compute_canary_risk_budget(
        {"069500": -0.01, "143850": -0.02, "152380": -0.03}, DEFAULT_CANARY_ETFS
    ) == pytest.approx(0.25)

    # 모든 추세 자산 점수가 <= 0이면 100% 현금 ETF 배분
    dates = pd.bdate_range("2020-01-02", periods=100)
    as_of = dates[-1].date()
    prices = {
        code: _make_constant_growth_frame(dates, daily_rate=0.0001)
        for code in (*DEFAULT_TREND_ETFS, DEFAULT_CASH_ETF)
    }
    weights = compute_h007_weights(
        prices,
        as_of,
        H007PortfolioConfig(),
        scores_override=dict.fromkeys(DEFAULT_TREND_ETFS, -0.05),
    )
    assert weights[DEFAULT_CASH_ETF] == pytest.approx(1.0)
    assert all(weights[code] == 0.0 for code in DEFAULT_TREND_ETFS)


def test_waterfill_capped_weights_all_cases() -> None:
    """단일·2종·3종 활성 집합에서의 반복 워터필링 상한(0.50)과 비례 재배분을 검증한다."""
    # 1) 1종 활성: 상한 0.50에서 캡, 잔여 0.50은 현금 스윕 대상
    w1 = waterfill_capped_weights({"069500": 1.0}, max_single_weight=0.50)
    assert w1 == {"069500": pytest.approx(0.50)}

    # 2) 2종 활성: 편중된 비중이 0.50 / 0.50으로 캡 및 재배분
    w2 = waterfill_capped_weights({"069500": 0.80, "143850": 0.20}, max_single_weight=0.50)
    assert w2["069500"] == pytest.approx(0.50)
    assert w2["143850"] == pytest.approx(0.50)

    # 3) 3종 활성: 1종 저변동성 자산이 0.50 상한 도달 -> 나머지 2종에 2:1 비례 재배분
    w3 = waterfill_capped_weights(
        {"152380": 0.70, "069500": 0.20, "143850": 0.10},
        max_single_weight=0.50,
    )
    assert w3["152380"] == pytest.approx(0.50)
    assert w3["069500"] == pytest.approx(0.50 * (2.0 / 3.0))
    assert w3["143850"] == pytest.approx(0.50 * (1.0 / 3.0))
    assert sum(w3.values()) == pytest.approx(1.0)

    # 4) 다중 반복 캡 전파(max_single_weight=0.40): 1차 캡 후 2번째 자산도 상한 초과
    w_cascade = waterfill_capped_weights(
        {"a": 0.60, "b": 0.35, "c": 0.05},
        max_single_weight=0.40,
    )
    assert w_cascade["a"] == pytest.approx(0.40)
    assert w_cascade["b"] == pytest.approx(0.40)
    assert w_cascade["c"] == pytest.approx(0.20)


def test_active_set_renormalization_no_dead_denominator_leak() -> None:
    """5종 중 2종이 음수일 때 비활성 자산이 분모에 남지 않고 활성 3종으로 재정규화됨을 검증한다."""
    rng = np.random.default_rng(42)
    dates = pd.bdate_range("2020-01-02", periods=100)
    as_of = dates[-1].date()

    # 모든 추세 자산에 낮은 변동성(연 4%) 부여 -> target_vol 축소가 바인딩되지 않도록 설계
    low_daily_sigma = 0.04 / math.sqrt(252.0)
    prices: dict[str, pd.DataFrame] = {
        DEFAULT_CASH_ETF: _make_constant_growth_frame(dates, daily_rate=0.0),
    }
    for code in DEFAULT_TREND_ETFS:
        rets = rng.normal(0.0, low_daily_sigma, size=len(dates) - 1)
        prices[code] = _make_ohlc_from_returns(dates, rets)

    # 카나리아 3종 모두 양수(B=1.0), 비카나리아 2종(132030, 138230)은 음수
    scores = {
        "069500": 0.10,
        "143850": 0.10,
        "152380": 0.10,
        "132030": -0.10,
        "138230": -0.10,
    }
    cfg = H007PortfolioConfig(target_vol=0.20)
    weights = compute_h007_weights(prices, as_of, cfg, scores_override=scores)

    # 데드 분모 누수가 없다면 활성 3종 합이 정확히 B(D) = 1.0에 도달해야 함
    active_sum = weights["069500"] + weights["143850"] + weights["152380"]
    assert active_sum == pytest.approx(1.0, abs=1e-9)
    assert weights["132030"] == 0.0
    assert weights["138230"] == 0.0
    assert weights[DEFAULT_CASH_ETF] == pytest.approx(0.0, abs=1e-9)
    assert sum(weights.values()) == pytest.approx(1.0, abs=1e-12)


def test_ex_ante_covariance_vol_targeting_and_budget_constraints() -> None:
    """60일 공분산 변동성 타게팅(target_vol=0.08), 무레버리지, 카나리아 예산 상한을 검증한다."""
    rng = np.random.default_rng(123)
    dates = pd.bdate_range("2020-01-02", periods=120)
    as_of = dates[-1].date()

    # 고변동성 자산(연 ~25%) 생성 -> target_vol=0.08이 바인딩되어야 함
    high_daily_sigma = 0.25 / math.sqrt(252.0)
    shared_factor = rng.normal(0.0, high_daily_sigma, size=len(dates) - 1)

    prices_pos_corr: dict[str, pd.DataFrame] = {
        DEFAULT_CASH_ETF: _make_constant_growth_frame(dates, daily_rate=0.0),
    }
    prices_neg_corr: dict[str, pd.DataFrame] = {
        DEFAULT_CASH_ETF: _make_constant_growth_frame(dates, daily_rate=0.0),
    }
    # 두 활성 자산의 상관관계를 양(+) vs 음(-)으로 대조
    for idx, code in enumerate(DEFAULT_TREND_ETFS):
        noise = rng.normal(0.0, high_daily_sigma * 0.2, size=len(dates) - 1)
        pos_rets = shared_factor + noise
        neg_rets = (-shared_factor if idx % 2 == 1 else shared_factor) + noise
        prices_pos_corr[code] = _make_ohlc_from_returns(dates, pos_rets)
        prices_neg_corr[code] = _make_ohlc_from_returns(dates, neg_rets)

    cfg = H007PortfolioConfig(target_vol=0.08)
    scores_k1 = {
        "069500": 0.05,
        "143850": 0.05,
        "152380": -0.02,  # 카나리아 1종 음수 -> B(D) = 0.75
        "132030": 0.05,
        "138230": 0.05,
    }
    w_pos = compute_h007_weights(prices_pos_corr, as_of, cfg, scores_override=scores_k1)
    w_neg = compute_h007_weights(prices_neg_corr, as_of, cfg, scores_override=scores_k1)

    risky_pos = sum(w_pos[c] for c in DEFAULT_TREND_ETFS)
    risky_neg = sum(w_neg[c] for c in DEFAULT_TREND_ETFS)

    # 합계 1.0 및 카나리아 예산 0.75 이하 제약
    assert sum(w_pos.values()) == pytest.approx(1.0, abs=1e-12)
    assert sum(w_neg.values()) == pytest.approx(1.0, abs=1e-12)
    assert risky_pos <= 0.75 + 1e-12
    assert risky_neg <= 0.75 + 1e-12

    # 양의 상관 포트폴리오는 포트폴리오 분산이 커서 변동성 타게팅으로 더 강하게 축소됨
    assert risky_pos < risky_neg


def test_scores_override_determinism_and_end_to_end_backtest() -> None:
    """scores_override 결정성과 run_h007_backtest(no_trade_band=0.08, 비과세) 종단 동작 검증."""
    rng = np.random.default_rng(7)
    dates = pd.bdate_range("2020-01-02", periods=340)
    prices: dict[str, pd.DataFrame] = {
        DEFAULT_CASH_ETF: _make_constant_growth_frame(
            dates, daily_rate=0.0001, start_price=10_000.0
        ),
    }
    drifts = (0.0006, 0.0005, 0.0002, 0.0004, -0.0001)
    for code, drift in zip(DEFAULT_TREND_ETFS, drifts, strict=True):
        rets = rng.normal(drift, 0.008, size=len(dates) - 1)
        prices[code] = _make_ohlc_from_returns(dates, rets, start_price=10_000.0)

    b_cfg = build_h007_backtest_config()
    assert b_cfg.no_trade_band == pytest.approx(DEFAULT_NO_TRADE_BAND)
    assert b_cfg.cost.tax_rate_sell == pytest.approx(0.0)

    eval_days = [ts.date() for ts in dates[260:]]
    out_first = run_h007_backtest(prices, eval_days, backtest_config=b_cfg)
    out_second = run_h007_backtest(prices, eval_days, backtest_config=b_cfg)

    assert len(out_first.equity_curve) == len(eval_days)
    assert out_first.diagnostics["rebalance_count"] > 0
    assert out_first.summary.net_return_pct == out_second.summary.net_return_pct
    assert len(out_first.trades) == len(out_second.trades)

    # scores_by_day 오버라이드로 동일 입력 -> 완전 결정적 결과 확인
    fixed_scores = {
        day: {"069500": 0.05, "143850": 0.04, "152380": 0.03, "132030": -0.01, "138230": -0.02}
        for day in eval_days
    }
    out_override_a = run_h007_backtest(
        prices, eval_days, backtest_config=b_cfg, scores_by_day=fixed_scores
    )
    out_override_b = run_h007_backtest(
        prices, eval_days, backtest_config=b_cfg, scores_by_day=fixed_scores
    )
    assert out_override_a.summary.net_return_pct == out_override_b.summary.net_return_pct
    assert out_override_a.diagnostics["rebalance_count"] == out_override_b.diagnostics[
        "rebalance_count"
    ]
