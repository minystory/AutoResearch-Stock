"""H-021 CCI9 A2 x PIT 가치·수급배제·RS60 x CoreRegime v2 인과 신호 단위 테스트."""

from __future__ import annotations

import math

import pandas as pd

from src.research.g0_checks import prefix_invariance_ok
from src.research.h017_core import H017Config
from src.research.h021_signals import (
    H021_DEFAULT_CONFIG,
    H021_W_MAX,
    build_h021_signal_mask,
    cci9_a2_cross_mask,
    check_h021_prefix_invariance,
    compute_flow20_ratio,
    compute_h021_stock_indicators,
)


def _make_df(closes: list[float], start: str = "2020-01-01") -> pd.DataFrame:
    dates = pd.bdate_range(start=start, periods=len(closes))
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": [500_000.0] * len(closes),
        },
        index=dates,
    )


def _base_features(n: int = 4) -> dict[str, pd.DataFrame | pd.Series]:
    idx = pd.bdate_range("2020-01-01", periods=n)
    uni = pd.DataFrame({"A": [True] * n}, index=idx)
    ones = pd.DataFrame({"A": [True] * n}, index=idx)
    floats = pd.DataFrame({"A": [0.0] * n}, index=idx)
    cci_vals = [math.nan] * (n - 2) + [-120.0, -40.0]
    return {
        "uni": uni,
        "bp_pct": pd.DataFrame({"A": [0.80] * n}, index=idx),
        "flow20_pct": pd.DataFrame({"A": [0.50] * n}, index=idx),
        "rsi2_ratio": pd.DataFrame({"A": [0.80] * n}, index=idx),
        "close": pd.DataFrame({"A": [10_000.0] * n}, index=idx),
        "ma60": pd.DataFrame({"A": [9_000.0] * n}, index=idx),
        "slop20": ones.copy(),
        "cci9": pd.DataFrame({"A": cci_vals}, index=idx),
        "atr14": pd.DataFrame({"A": [500.0] * n}, index=idx),
        "adtv20": pd.DataFrame({"A": [5_000_000_000.0] * n}, index=idx),
        "tradable": ones.copy(),
        "warm": ones.copy(),
        "regime_on": pd.Series([True] * n, index=idx),
        "regime_exp": pd.Series([0.80] * n, index=idx),
        "extra_unused": floats,  # 임의 추가 키가 무시되는지 확인
    }


def test_h021_default_config_frozen() -> None:
    defaults = H017Config()
    assert H021_DEFAULT_CONFIG.w_max == H021_W_MAX
    assert H021_DEFAULT_CONFIG.entry_mode == "single_100"
    assert H021_DEFAULT_CONFIG.k_sl == defaults.k_sl
    assert H021_DEFAULT_CONFIG.k_tp1 == defaults.k_tp1
    assert H021_DEFAULT_CONFIG.k_trail == defaults.k_trail
    assert H021_DEFAULT_CONFIG.max_hold == defaults.max_hold


def test_cci9_a2_boundary_and_confirm_level() -> None:
    idx = pd.bdate_range("2020-01-01", periods=7)
    # idx2: prev -120 <= -100, curr -40 > -100 & > -50 -> True
    cci = pd.Series([-80.0, -120.0, -40.0, -100.0, -50.0, -49.9, -90.0], index=idx)
    mask = cci9_a2_cross_mask(cci)
    assert bool(mask.iloc[2]) is True
    # idx3: prev -40 -> no cross
    assert bool(mask.iloc[3]) is False
    # idx4: prev -100 <= -100, curr -50 not > -50 -> False
    assert bool(mask.iloc[4]) is False
    # idx5: prev -50 -> no cross
    assert bool(mask.iloc[5]) is False
    # idx6: prev -49.9 -> no cross
    assert bool(mask.iloc[6]) is False
    # 정확히 -100 이하 진입 후 -50 초과 돌파
    cci2 = pd.Series([-80.0, -100.0, -49.5], index=idx[:3])
    assert bool(cci9_a2_cross_mask(cci2).iloc[2]) is True
    # -99 는 -100 이하 진입이 아님
    cci3 = pd.Series([-80.0, -99.0, -40.0], index=idx[:3])
    assert bool(cci9_a2_cross_mask(cci3).iloc[2]) is False


def test_compute_flow20_ratio_units_and_missing() -> None:
    n = 30
    df = _make_df([10_000.0] * n)
    df["volume"] = 1_000.0
    flow = pd.DataFrame({"net_sum": [1.0] * n}, index=df.index)  # 백만 원
    ratio = compute_flow20_ratio(df, flow)
    # 20일 누적 순매수 20백만 원 / 20일 누적 거래대금 2억 원 = 0.1
    assert math.isclose(float(ratio.iloc[-1]), 0.1, rel_tol=1e-9)
    missing = compute_flow20_ratio(df, None)
    assert bool(missing.isna().all())


def test_h021_signal_mask_filters_and_boundaries() -> None:
    feats = _base_features()
    mask = build_h021_signal_mask(feats)
    assert bool(mask.iloc[-1]["A"]) is True

    def mutated(key: str, value: object) -> dict[str, pd.DataFrame | pd.Series]:
        f = _base_features()
        obj = f[key]
        if isinstance(obj, pd.DataFrame):
            new = obj.copy()
            new.iloc[-1, 0] = value
            f[key] = new
        else:
            new_s = obj.copy()
            new_s.iloc[-1] = value
            f[key] = new_s
        return f

    assert bool(build_h021_signal_mask(mutated("bp_pct", 0.59)).iloc[-1]["A"]) is False
    assert bool(build_h021_signal_mask(mutated("flow20_pct", 0.81)).iloc[-1]["A"]) is False
    assert bool(build_h021_signal_mask(mutated("rsi2_ratio", 0.49)).iloc[-1]["A"]) is False
    assert bool(build_h021_signal_mask(mutated("rsi2_ratio", 0.50)).iloc[-1]["A"]) is True
    assert bool(build_h021_signal_mask(mutated("cci9", -50.0)).iloc[-1]["A"]) is False
    assert bool(build_h021_signal_mask(mutated("cci9", -49.0)).iloc[-1]["A"]) is True
    assert bool(build_h021_signal_mask(mutated("regime_on", False)).iloc[-1]["A"]) is False
    assert bool(build_h021_signal_mask(mutated("regime_exp", 0.59)).iloc[-1]["A"]) is False
    assert bool(build_h021_signal_mask(mutated("slop20", False)).iloc[-1]["A"]) is False
    assert bool(build_h021_signal_mask(mutated("close", 8_000.0)).iloc[-1]["A"]) is False
    assert bool(build_h021_signal_mask(mutated("atr14", 0.0)).iloc[-1]["A"]) is False
    assert bool(build_h021_signal_mask(mutated("adtv20", 1_000_000_000.0)).iloc[-1]["A"]) is False
    assert bool(build_h021_signal_mask(mutated("tradable", False)).iloc[-1]["A"]) is False


def test_h021_prefix_invariance_mask_and_stock_cci() -> None:
    feats = _base_features(n=8)
    # 중간 반등 신호를 넣어 prefix cut과 무관하게 이전 신호 고정 확인
    feats["cci9"] = pd.DataFrame(
        {"A": [math.nan, math.nan, -120.0, -40.0, -120.0, -30.0, -120.0, -20.0]},
        index=feats["uni"].index,
    )
    ok, reason = check_h021_prefix_invariance(feats, cuts=(3, 5, 7))
    assert ok, reason

    # 단일 종목 지표·CCI A2 prefix 불변성
    n = 160
    closes: list[float] = []
    px = 10_000.0
    for i in range(n):
        px *= 1.02 if i % 3 == 0 else (0.97 if i % 5 == 0 else 1.001)
        closes.append(px)
    df = _make_df(closes)

    def _sig_fn(sub: pd.DataFrame) -> pd.Series:
        ind = compute_h021_stock_indicators(sub)
        return cci9_a2_cross_mask(ind["cci9"])

    ok_sig, reason_sig = prefix_invariance_ok(_sig_fn, df, (60, 100, 140))
    assert ok_sig, reason_sig
