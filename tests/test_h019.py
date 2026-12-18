"""H-017 코어 확장(entry_mode, entry_scores) 및 H-019 CCI(9) 인과 신호 단위 테스트."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from src.regime.core_regime import EngineRegime
from src.research.g0_checks import prefix_invariance_ok
from src.research.h017_core import (
    H017Config,
    H017Cost,
    RunSpec,
    compute_indicators,
    run_portfolio,
    strategy_fingerprint,
)
from src.research.h019_cci_signals import (
    H019_SELL_TAX,
    H019_SINGLE_CONFIG,
    compute_h019_flow_regime_stock,
    compute_h019_stock_signal_and_rs,
    compute_lambert_cci,
)

SINGLE_CAPITAL = 10_000_000


def _make_df(closes: list[float], start: str = "2020-01-01", spread: float = 0.01) -> pd.DataFrame:
    dates = pd.bdate_range(start=start, periods=len(closes))
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * (1.0 + spread) for c in closes],
            "low": [c * (1.0 - spread) for c in closes],
            "close": closes,
            "volume": [300_000.0] * len(closes),
        },
        index=dates,
    )


def test_single_100_and_entry_scores_priority() -> None:
    """single_100 일괄 진입과 entry_scores 내림차순 횡단면 우선순위 정렬을 검증한다."""
    n = 100
    closes = [50_000.0 + i * 50.0 for i in range(n)]
    df_a = _make_df(closes, spread=0.08)  # 큰 ATR -> split 모드에서는 geometry_skipped 유발 가능
    df_b = _make_df(closes, spread=0.08)
    bench = _make_df([10_000.0 + i * 5.0 for i in range(n)])

    cfg_split = H017Config(w_max=1.0, entry_mode="split_40_30_30")
    cfg_single = H017Config(w_max=1.0, entry_mode="single_100")
    assert strategy_fingerprint(cfg_split) != strategy_fingerprint(cfg_single)

    inds = {
        "000010": compute_indicators(df_a, cfg_single),
        "999990": compute_indicators(df_b, cfg_single),
    }
    sig_day_idx = 70
    sig_day = df_a.index[sig_day_idx].date()
    sig_a = pd.Series(False, index=df_a.index, dtype=bool)
    sig_b = pd.Series(False, index=df_b.index, dtype=bool)
    sig_a.iloc[sig_day_idx] = True
    sig_b.iloc[sig_day_idx] = True
    signals = {"000010": sig_a, "999990": sig_b}

    cost = H017Cost(sell_tax=H019_SELL_TAX)
    spec = RunSpec(
        cost=cost,
        cfg=cfg_single,
        start=df_a.index[65],
        end=df_a.index[-1],
        starting_capital=SINGLE_CAPITAL,
    )

    # 1. entry_scores=None -> 코드 오름차순("000010" 선점), 예약 현금 0, 기하 스킵 0
    res_default = run_portfolio(inds, signals, bench, spec, entry_scores=None)
    assert res_default.diagnostics["entries"] == 1
    assert res_default.diagnostics["geometry_skipped"] == 0
    assert res_default.diagnostics["scale_in_2_fills"] == 0
    assert res_default.diagnostics["scale_in_3_fills"] == 0
    assert max(res_default.reserved_cash) == 0.0
    assert res_default.trades[0].code == "000010"

    # 2. entry_scores 지정 -> 높은 점수("999990") 선점
    scores = {(sig_day, "000010"): 0.05, (sig_day, "999990"): 0.25}
    res_scored = run_portfolio(inds, signals, bench, spec, entry_scores=scores)
    assert res_scored.diagnostics["entries"] == 1
    assert res_scored.trades[0].code == "999990"


def test_lambert_cci_flat_returns_nan_and_prefix_invariance() -> None:
    """MD == 0(횡보/정지) 구간은 NaN을 반환하며, H-019 신호와 RS_60은 prefix 불변이어야 한다."""
    flat = _make_df([10_000.0] * 30, spread=0.0)
    cci_flat = compute_lambert_cci(flat, period=9)
    assert math.isnan(float(cci_flat.iloc[-1]))

    rng = np.random.default_rng(42)
    rets = rng.normal(0.001, 0.02, size=180)
    closes = (50_000.0 * np.cumprod(1.0 + rets)).tolist()
    stock_df = _make_df(closes, spread=0.015)
    bench_df = _make_df([10_000.0 + i * 8.0 for i in range(180)], spread=0.005)
    bench_close = pd.to_numeric(bench_df["close"], errors="coerce").astype(float)
    bench_ret60 = bench_close / bench_close.shift(60) - 1.0

    def _sig_fn(frame: pd.DataFrame) -> pd.Series:
        _, sig, _ = compute_h019_stock_signal_and_rs(frame, bench_ret60, cfg=H019_SINGLE_CONFIG)
        return sig

    cuts = (90, 130, 160)
    ok_sig, reason_sig = prefix_invariance_ok(_sig_fn, stock_df, cuts)
    assert ok_sig, reason_sig

    _, _, rs_full = compute_h019_stock_signal_and_rs(stock_df, bench_ret60, cfg=H019_SINGLE_CONFIG)
    for cut in cuts:
        mutated = stock_df.copy()
        mutated.iloc[cut:] = mutated.iloc[cut:] * 10.0
        _, _, rs_mut = compute_h019_stock_signal_and_rs(
            mutated, bench_ret60, cfg=H019_SINGLE_CONFIG
        )
        pd.testing.assert_series_equal(rs_full.iloc[:cut], rs_mut.iloc[:cut])


def test_h019_flow_regime_gates_and_prefix_invariance() -> None:
    """Flow5 음수 차단, H==L(CLV NaN) 차단, Flow+장세 신호/점수 prefix 불변성을 검증한다."""
    rng = np.random.default_rng(7)
    rets = rng.normal(0.001, 0.02, size=180)
    closes = (50_000.0 * np.cumprod(1.0 + rets)).tolist()
    stock_df = _make_df(closes, spread=0.02)
    flow_pos = pd.DataFrame({"net_sum": [1e9] * 180}, index=stock_df.index)
    flow_neg = pd.DataFrame({"net_sum": [-1e9] * 180}, index=stock_df.index)
    regime_range = pd.Series(EngineRegime.NORMAL_RANGE.value, index=stock_df.index, dtype=object)

    # 1. Flow5 <= 0 -> 전 구간 False
    _, sig_neg, _ = compute_h019_flow_regime_stock(stock_df, flow_neg, regime_range)
    assert not bool(sig_neg.any())

    # 2. high == low 봉 -> CLV NaN -> NORMAL_RANGE 진입 불가
    flat_hl = _make_df(closes, spread=0.0)
    _, sig_hl, _ = compute_h019_flow_regime_stock(flat_hl, flow_pos, regime_range)
    assert not bool(sig_hl.any())

    # 3. prefix 불변성 (신호 및 FlowScore_5)
    def _flow_sig(frame: pd.DataFrame) -> pd.Series:
        _, s, _ = compute_h019_flow_regime_stock(
            frame, flow_pos.reindex(frame.index), regime_range.reindex(frame.index)
        )
        return s

    cuts = (90, 130, 160)
    ok_sig, reason = prefix_invariance_ok(_flow_sig, stock_df, cuts)
    assert ok_sig, reason

    _, _, fs_full = compute_h019_flow_regime_stock(stock_df, flow_pos, regime_range)
    for cut in cuts:
        mut = stock_df.copy()
        mut.iloc[cut:] = mut.iloc[cut:] * 10.0
        _, _, fs_mut = compute_h019_flow_regime_stock(
            mut, flow_pos.iloc[:cut], regime_range.iloc[:cut]
        )
        pd.testing.assert_series_equal(fs_full.iloc[:cut], fs_mut.iloc[:cut])
