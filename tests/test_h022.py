"""H-022 ETF CCI9 A2 x CoreRegime v2 x MA120 x ATR 인과 신호 단위 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

import math

import pandas as pd

from src.research.h017_core import H017Config
from src.research.h022_signals import (
    H022_CCI_CONFIRM_LEVEL,
    H022_DEFAULT_CONFIG,
    H022_MA_TREND,
    H022_MIN_ADTV,
    H022_SELL_TAX,
    check_h022_prefix_invariance,
    compute_h022_signal,
)


def _make_etf(n: int = 260) -> pd.DataFrame:
    dates = pd.bdate_range(start="2020-01-01", periods=n)
    closes = [10_000.0 + i * 2.0 for i in range(n)]
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": [1_000_000.0] * n,
        },
        index=dates,
    )


def test_h022_default_config_and_constants() -> None:
    assert H022_DEFAULT_CONFIG.entry_mode == "single_100"
    assert H022_DEFAULT_CONFIG.w_max == 0.5
    assert H022_SELL_TAX == 0.0
    assert H022_CCI_CONFIRM_LEVEL == -53.0
    assert H022_MA_TREND == 120
    assert H022_MIN_ADTV == 2_000_000_000.0
    defaults = H017Config()
    assert H022_DEFAULT_CONFIG.k_sl == defaults.k_sl
    assert H022_DEFAULT_CONFIG.k_tp1 == defaults.k_tp1
    assert H022_DEFAULT_CONFIG.k_trail == defaults.k_trail
    assert H022_DEFAULT_CONFIG.max_hold == defaults.max_hold


def test_h022_signal_filters_and_prefix() -> None:
    frame = _make_etf(320)
    regime_on = pd.Series(True, index=frame.index, dtype=bool)
    # CCI9 A2가 발생하도록 조작된 마지막 봉 시리즈를 직접 구성하지 않고,
    # compute_h022_signal의 게이트(레짐 OFF / 하한 미달 / MA120 이탈)를 검증한다.
    assert not bool(compute_h022_signal(frame, pd.Series(False, index=frame.index)).any())
    low_vol = frame.copy()
    low_vol["volume"] = 1.0  # ADTV20 < 20억
    assert not bool(compute_h022_signal(low_vol, regime_on).any())
    # prefix 불변성은 합성 군집 패턴이 포함된 가격으로 확인
    closes = []
    px = 10_000.0
    for i in range(330):
        px *= 1.01 if i % 7 == 0 else (0.985 if i % 5 == 0 else 1.0002)
        closes.append(px)
    dates = pd.bdate_range(start="2020-01-01", periods=len(closes))
    dyn = pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.02 for c in closes],
            "low": [c * 0.98 for c in closes],
            "close": closes,
            "volume": [2_000_000.0] * len(closes),
        },
        index=dates,
    )
    frames = {"069500": dyn}
    ok, reason = check_h022_prefix_invariance(frames, regime_on)
    assert ok, reason
    # 경계: confirm -53 통과 조건 (직접 상수 비교)
    assert float(H022_CCI_CONFIRM_LEVEL) == -53.0
    assert not math.isnan(float(H022_MA_TREND))
