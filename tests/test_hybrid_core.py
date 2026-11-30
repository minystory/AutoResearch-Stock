"""하이브리드 코어 ETF 비중 및 추세 방어 로직 테스트."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.portfolio.hybrid_core import (
    CORE_RISK_ETFS,
    REGIME_ETF,
    SAFE_HAVEN_ETFS,
    HybridCoreConfig,
    compute_core_target_weights,
)

_EXPECTED_VOL_LOOKBACK = 60
_EXPECTED_TREND_MOM_DAYS = 120
_EXPECTED_TREND_MA_DAYS = 200
_DOWNTREND_PIVOT_BAR = 130


def _make_ohlcv_from_closes(closes: np.ndarray, start: str = "2020-01-01") -> pd.DataFrame:
    """종가 배열로부터 영업일 기준 OHLCV DataFrame을 생성한다."""
    idx = pd.bdate_range(start, periods=len(closes))
    return pd.DataFrame(
        {
            "open": closes,
            "high": closes * 1.01,
            "low": closes * 0.99,
            "close": closes,
            "volume": np.full(len(closes), 100_000.0),
        },
        index=idx,
    )


def _make_uptrend_closes(n: int, step_noise: float, base: float = 10_000.0) -> np.ndarray:
    """일정 진폭의 교차 변동성을 가진 우상향 종가 시계열을 생성한다."""
    t = np.arange(n, dtype=float)
    osc = np.where(t % 2 == 0, step_noise, -step_noise)
    return base * np.exp(0.0012 * t) * (1.0 + osc)


def test_constants_and_defaults_match_spec() -> None:
    assert CORE_RISK_ETFS == ("069500", "143850", "152380", "132030")
    assert SAFE_HAVEN_ETFS == ("130730", "138230")
    assert REGIME_ETF == "102110"

    cfg = HybridCoreConfig()
    assert cfg.vol_lookback == _EXPECTED_VOL_LOOKBACK
    assert cfg.trend_mom_days == _EXPECTED_TREND_MOM_DAYS
    assert cfg.trend_ma_days == _EXPECTED_TREND_MA_DAYS
    assert cfg.max_satellite_weight == pytest.approx(0.30)
    assert cfg.risk_etfs == CORE_RISK_ETFS
    assert cfg.safe_haven_etfs == SAFE_HAVEN_ETFS


def test_static_core_assigns_equal_five_asset_weights() -> None:
    closes = _make_uptrend_closes(240, step_noise=0.002)
    prices = {code: _make_ohlcv_from_closes(closes) for code in (*CORE_RISK_ETFS, *SAFE_HAVEN_ETFS)}
    signal_day = prices["069500"].index[-1].date()

    weights = compute_core_target_weights(
        prices,
        signal_day,
        config=HybridCoreConfig(),
        satellite_target_weight=0.25,
        mode="static",
    )

    for code in CORE_RISK_ETFS:
        assert weights[code] == pytest.approx(0.20)
    for code in SAFE_HAVEN_ETFS:
        assert weights[code] == pytest.approx(0.10)
    assert sum(weights[code] for code in CORE_RISK_ETFS) == pytest.approx(0.80)
    assert sum(weights[code] for code in SAFE_HAVEN_ETFS) == pytest.approx(0.20)
    assert sum(weights.values()) == pytest.approx(1.0)


def test_defended_core_shifts_downtrend_etfs_to_safe_haven() -> None:
    n = 260
    # 069500(저변동 상승), 143850(고변동 상승) -> 추세 통과
    up_low_vol = _make_uptrend_closes(n, step_noise=0.002)
    up_high_vol = _make_uptrend_closes(n, step_noise=0.015)

    # 152380: 120일 수익률 <= 0 으로 추세 탈락
    t = np.arange(n, dtype=float)
    fail_mom = np.where(
        t < _DOWNTREND_PIVOT_BAR,
        10_000.0 + 10.0 * t,
        11_300.0 - 15.0 * (t - _DOWNTREND_PIVOT_BAR),
    )

    # 132030: 완만한 반등으로 120일 수익률 > 0 이지만 종가 < MA200 인 추세 탈락
    fail_ma = np.concatenate(
        [
            np.full(_DOWNTREND_PIVOT_BAR, 20_000.0),
            np.linspace(10_000.0, 12_000.0, n - _DOWNTREND_PIVOT_BAR),
        ]
    )
    assert fail_ma[-1] / fail_ma[-121] - 1.0 > 0.0
    assert fail_ma[-1] < np.mean(fail_ma[-200:])

    safe = np.full(n, 10_000.0)
    prices = {
        "069500": _make_ohlcv_from_closes(up_low_vol),
        "143850": _make_ohlcv_from_closes(up_high_vol),
        "152380": _make_ohlcv_from_closes(fail_mom),
        "132030": _make_ohlcv_from_closes(fail_ma),
        "130730": _make_ohlcv_from_closes(safe),
        "138230": _make_ohlcv_from_closes(safe),
    }
    signal_day = prices["069500"].index[-1].date()

    weights = compute_core_target_weights(
        prices,
        signal_day,
        config=HybridCoreConfig(),
        mode="defended",
    )

    assert weights["152380"] == 0.0
    assert weights["132030"] == 0.0
    assert weights["069500"] > weights["143850"] > 0.0
    assert weights["130730"] == pytest.approx(weights["138230"])
    assert weights["130730"] > 0.0
    assert sum(weights.values()) == pytest.approx(1.0)

    # 탈락 ETF들의 역변동성 기준 비중 합이 50/50으로 안전자산에 이동했는지 직접 검증
    vols = {
        code: float(prices[code]["close"].pct_change().dropna().tail(60).std())
        for code in CORE_RISK_ETFS
    }
    inv_vols = {code: 1.0 / vol for code, vol in vols.items()}
    total_inv = sum(inv_vols.values())
    expected_shifted = (inv_vols["152380"] + inv_vols["132030"]) / total_inv
    assert weights["069500"] == pytest.approx(inv_vols["069500"] / total_inv)
    assert weights["143850"] == pytest.approx(inv_vols["143850"] / total_inv)
    assert weights["130730"] == pytest.approx(expected_shifted / 2.0)
    assert weights["138230"] == pytest.approx(expected_shifted / 2.0)


def test_hybrid_sweeps_unused_satellite_budget_to_safe_haven() -> None:
    n = 260
    prices = {
        "069500": _make_ohlcv_from_closes(_make_uptrend_closes(n, step_noise=0.002)),
        "143850": _make_ohlcv_from_closes(_make_uptrend_closes(n, step_noise=0.004)),
        "152380": _make_ohlcv_from_closes(_make_uptrend_closes(n, step_noise=0.006)),
        "132030": _make_ohlcv_from_closes(_make_uptrend_closes(n, step_noise=0.008)),
        "130730": _make_ohlcv_from_closes(np.full(n, 10_000.0)),
        "138230": _make_ohlcv_from_closes(np.full(n, 10_000.0)),
    }
    signal_day = prices["069500"].index[-1].date()
    cfg = HybridCoreConfig(max_satellite_weight=0.30)

    weights = compute_core_target_weights(
        prices,
        signal_day,
        config=cfg,
        satellite_target_weight=0.10,
        mode="hybrid",
    )

    risk_sum = sum(weights[code] for code in CORE_RISK_ETFS)
    safe_sum = sum(weights[code] for code in SAFE_HAVEN_ETFS)
    assert risk_sum == pytest.approx(0.70)
    assert weights["130730"] == pytest.approx(0.10)
    assert weights["138230"] == pytest.approx(0.10)
    assert safe_sum == pytest.approx(0.20)
    assert sum(weights.values()) == pytest.approx(0.90)


def test_core_weights_strictly_no_lookahead() -> None:
    n = 260
    base_prices = {
        "069500": _make_ohlcv_from_closes(_make_uptrend_closes(n, step_noise=0.002)),
        "143850": _make_ohlcv_from_closes(_make_uptrend_closes(n, step_noise=0.005)),
        "152380": _make_ohlcv_from_closes(_make_uptrend_closes(n, step_noise=0.007)),
        "132030": _make_ohlcv_from_closes(_make_uptrend_closes(n, step_noise=0.009)),
        "130730": _make_ohlcv_from_closes(np.full(n, 10_000.0)),
        "138230": _make_ohlcv_from_closes(np.full(n, 10_000.0)),
    }
    signal_idx = 220
    signal_day: date = base_prices["069500"].index[signal_idx].date()

    mutated_prices = {code: df.copy() for code, df in base_prices.items()}
    for code, df in mutated_prices.items():
        # signal_day 이후 미래 봉을 극단적으로 변조
        df.iloc[signal_idx + 1 :, df.columns.get_loc("close")] = 1.0 if code == "069500" else 9e6

    cfg = HybridCoreConfig()
    w_before = compute_core_target_weights(
        base_prices, signal_day, config=cfg, satellite_target_weight=0.12, mode="hybrid"
    )
    w_after = compute_core_target_weights(
        mutated_prices, signal_day, config=cfg, satellite_target_weight=0.12, mode="hybrid"
    )

    assert w_before == w_after


def test_defended_falls_back_to_equal_weights_on_zero_std_or_short_history() -> None:
    n = 240
    # 069500은 변동성 0(상수 종가) -> 역변동성 계산 불가 -> 전 위험 ETF 동일 가중 폴백
    # 069500은 120일 수익률도 0이므로 추세 방어로 탈락하고, 나머지 3개는 각 0.25 유지
    prices = {
        "069500": _make_ohlcv_from_closes(np.full(n, 10_000.0)),
        "143850": _make_ohlcv_from_closes(_make_uptrend_closes(n, step_noise=0.004)),
        "152380": _make_ohlcv_from_closes(_make_uptrend_closes(n, step_noise=0.008)),
        "132030": _make_ohlcv_from_closes(_make_uptrend_closes(n, step_noise=0.012)),
        "130730": _make_ohlcv_from_closes(np.full(n, 10_000.0)),
        "138230": _make_ohlcv_from_closes(np.full(n, 10_000.0)),
    }
    signal_day = prices["143850"].index[-1].date()

    weights = compute_core_target_weights(
        prices, signal_day, config=HybridCoreConfig(), mode="defended"
    )

    assert weights["069500"] == 0.0
    assert weights["143850"] == pytest.approx(0.25)
    assert weights["152380"] == pytest.approx(0.25)
    assert weights["132030"] == pytest.approx(0.25)
    assert weights["130730"] == pytest.approx(0.125)
    assert weights["138230"] == pytest.approx(0.125)


def test_defended_fails_safe_when_risk_etf_missing_or_shorter_than_ma200() -> None:
    n = 240
    prices = {
        "069500": _make_ohlcv_from_closes(_make_uptrend_closes(n, step_noise=0.003)),
        "143850": _make_ohlcv_from_closes(_make_uptrend_closes(n, step_noise=0.005)),
        # 152380: 150일만 존재 (>= 60일 변동성 충족, < 200일 MA200 미충족 -> 안전자산 이동)
        "152380": _make_ohlcv_from_closes(
            _make_uptrend_closes(150, step_noise=0.004), start="2020-05-06"
        ),
        # 132030: 데이터 누락 -> 변동성 이력 부족 폴백 + 안전자산 이동
        "130730": _make_ohlcv_from_closes(np.full(n, 10_000.0)),
        "138230": _make_ohlcv_from_closes(np.full(n, 10_000.0)),
    }
    signal_day = prices["069500"].index[-1].date()

    weights = compute_core_target_weights(
        prices, signal_day, config=HybridCoreConfig(), mode="defended"
    )

    assert weights["152380"] == 0.0
    assert weights["132030"] == 0.0
    assert weights["069500"] == pytest.approx(0.25)
    assert weights["143850"] == pytest.approx(0.25)
    assert weights["130730"] == pytest.approx(0.25)
    assert weights["138230"] == pytest.approx(0.25)
