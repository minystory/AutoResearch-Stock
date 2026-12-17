"""H-017 코어(40/30/30 분할 매수, 예약 현금, 2단 ATR 청산, FIFO, G0) 단위 테스트."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.research.g0_checks import (
    cost_double_count_ok,
    prefix_invariance_ok,
    reentry_gap_ok,
    state_integrity_ok,
)
from src.research.h017_core import (
    H017Config,
    H017Cost,
    RunSpec,
    compute_indicators,
    compute_signal_series,
    g1_trend_spread,
    placebo_masks,
    prefix_cuts,
    run_portfolio,
)
from src.rule_engine.exit import ExitReason


def _make_ohlcv(
    closes: list[float],
    *,
    start: str = "2020-01-01",
    spread: float = 200.0,
    volume: float = 500_000.0,
) -> pd.DataFrame:
    """테스트용 거래일 OHLCV DataFrame을 생성한다."""
    dates = pd.bdate_range(start=start, periods=len(closes))
    close_arr = np.asarray(closes, dtype=float)
    return pd.DataFrame(
        {
            "open": close_arr,
            "high": close_arr + spread,
            "low": close_arr - spread,
            "close": close_arr,
            "volume": np.full(len(closes), volume, dtype=float),
        },
        index=dates,
    )


def test_causal_prefix_invariance_and_future_shock() -> None:
    """미래 봉을 10배 교란해도 기준일 D 이전 신호가 비트 단위로 동일해야 한다."""
    base_closes = [10_000.0 + i * 10.0 for i in range(90)] + [
        11_200.0,
        11_100.0,
        11_300.0,
        11_500.0,
        11_000.0,
        11_600.0,
    ]
    df = _make_ohlcv(base_closes)
    cfg = H017Config()
    start = df.index[65]
    end = df.index[-1]

    ok, detail = prefix_invariance_ok(
        lambda frame: compute_signal_series(frame, cfg, start=start, end=end),
        df,
        prefix_cuts(len(df)),
    )
    assert ok, detail

    shocked = df.copy()
    cut_pos = len(df) - 3
    shocked.iloc[cut_pos:, shocked.columns.get_loc("close")] *= 10.0
    shocked.iloc[cut_pos:, shocked.columns.get_loc("high")] *= 10.0
    s_orig = compute_indicators(df, cfg)["signal_raw"].iloc[:cut_pos]
    s_shock = compute_indicators(shocked, cfg)["signal_raw"].iloc[:cut_pos]
    assert bool((s_orig == s_shock).all())


def test_split_40_30_30_reserved_cash_and_tp1_fifo() -> None:
    """40/30/30 분할 매수, 예약현금 잠금·해제, 50% 부분익절 및 FIFO 정산을 검증한다."""
    closes = [10_000.0] * 85
    df_a = _make_ohlcv(closes, spread=200.0, volume=1_000_000.0)
    df_b = _make_ohlcv(closes, spread=200.0, volume=1_000_000.0)
    bench = _make_ohlcv(closes, spread=100.0, volume=1_000_000.0)

    df_a.iloc[72, df_a.columns.get_loc("close")] = 9_700.0
    df_a.iloc[73, df_a.columns.get_loc("open")] = 9_700.0
    df_a.iloc[74, df_a.columns.get_loc("close")] = 9_400.0
    df_a.iloc[75, df_a.columns.get_loc("open")] = 9_400.0
    df_a.iloc[76, df_a.columns.get_loc("close")] = 11_500.0
    df_a.iloc[77, df_a.columns.get_loc("open")] = 11_500.0
    df_a.iloc[78, df_a.columns.get_loc("close")] = 9_500.0
    df_a.iloc[79, df_a.columns.get_loc("open")] = 9_500.0

    cfg = H017Config(w_max=0.50, k_buy1=0.75, k_buy2=1.50, k_tp1=2.50, k_trail=2.00)
    inds = {
        "069500": compute_indicators(df_a, cfg),
        "229200": compute_indicators(df_b, cfg),
    }
    sig_a = pd.Series(False, index=df_a.index, dtype=bool)
    sig_a.iloc[70] = True
    sig_b = pd.Series(False, index=df_b.index, dtype=bool)

    spec = RunSpec(
        cost=H017Cost(),
        cfg=cfg,
        start=df_a.index[68],
        end=df_a.index[-1],
        starting_capital=10_000_000,
    )
    res = run_portfolio(inds, {"069500": sig_a, "229200": sig_b}, bench, spec)

    assert res.diagnostics["entries"] == 1
    assert res.diagnostics["scale_in_2_fills"] == 1
    assert res.diagnostics["scale_in_3_fills"] == 1
    assert res.diagnostics["tp1_partial_exits"] == 1
    assert res.diagnostics["trailing_exits"] == 1
    assert res.reserved_cash[3] > 0.0
    assert res.reserved_cash[-1] == 0.0
    assert len(res.trades) == 1
    assert res.trades[0].exit_reason == ExitReason.TREND_EXHAUST

    ok_cost, detail_cost = cost_double_count_ok(res.cost_counts)
    assert ok_cost, detail_cost
    min_expected_lots = 3
    assert len(res.fifo_lots) >= min_expected_lots
    assert res.total_buy_qty == res.total_sell_qty == sum(lot.qty for lot in res.fifo_lots)
    ok_state, detail_state = state_integrity_ok(
        res.equity.tolist(), res.total_cash, res.invested, tol=1e-6
    )
    assert ok_state, detail_state


def test_kill_switch_and_separate_lockouts() -> None:
    """102110 급락 Kill-Switch 발동 시 예약 해지·전량 청산 및 5봉 락아웃이 작동해야 한다."""
    closes = [10_000.0] * 95
    df_a = _make_ohlcv(closes, spread=100.0, volume=1_000_000.0)
    bench = _make_ohlcv(closes, spread=100.0, volume=1_000_000.0)
    bench.iloc[72, bench.columns.get_loc("close")] = 9_400.0

    cfg = H017Config(market_crash_pct=0.05, stop_lockout_bars=5, profit_lockout_bars=1)
    inds = {"069500": compute_indicators(df_a, cfg)}
    sig_a = pd.Series(False, index=df_a.index, dtype=bool)
    sig_a.iloc[70] = True
    sig_a.iloc[75] = True  # 5봉 락아웃에 의해 거절
    sig_a.iloc[80] = True  # 락아웃 해제 후 허용

    spec = RunSpec(cost=H017Cost(), cfg=cfg, start=df_a.index[68], end=df_a.index[-1])
    res = run_portfolio(inds, {"069500": sig_a}, bench, spec)
    expected_entries = 2
    assert res.diagnostics["kill_switch_triggers"] == 1
    assert res.diagnostics["kill_switch_exits"] == 1
    assert res.diagnostics["lockout_rejected"] == 1
    assert res.diagnostics["entries"] == expected_entries
    assert res.reserved_cash[-1] == 0.0

    ok_stop, detail_stop = reentry_gap_ok(
        res.stop_exit_fill_positions_by_code["069500"],
        res.entry_signal_positions_by_code["069500"],
        min_gap_bars=5,
    )
    assert ok_stop, detail_stop
    ok_all, detail_all = reentry_gap_ok(
        res.exit_fill_positions_by_code["069500"],
        res.entry_signal_positions_by_code["069500"],
        min_gap_bars=1,
    )
    assert ok_all, detail_all


def test_gap_emergency_stop_and_small_account_fallback() -> None:
    """시초가 비상손절 갭하락 시 추가매수 취소·전량청산 및 소액 일괄매수 폴백을 검증한다."""
    closes = [10_000.0] * 85
    df_a = _make_ohlcv(closes, spread=100.0, volume=1_000_000.0)
    bench = _make_ohlcv(closes, spread=100.0, volume=1_000_000.0)
    df_a.iloc[72, df_a.columns.get_loc("open")] = 8_800.0
    df_a.iloc[72, df_a.columns.get_loc("close")] = 8_800.0

    cfg = H017Config(s_min=15_000.0, w_max=0.50, tail_cap_pct=0.10)
    inds = {"069500": compute_indicators(df_a, cfg)}
    sig_a = pd.Series(False, index=df_a.index, dtype=bool)
    sig_a.iloc[70] = True

    spec = RunSpec(
        cost=H017Cost(),
        cfg=cfg,
        start=df_a.index[68],
        end=df_a.index[-1],
        starting_capital=15_000,
    )
    res = run_portfolio(inds, {"069500": sig_a}, bench, spec)
    assert res.diagnostics["entries"] == 1
    assert res.diagnostics["gap_emergency_exits"] == 1
    assert max(res.reserved_cash) == 0.0
    assert res.trades[0].exit_reason == ExitReason.STOP_LOSS


def test_g1_spread_and_placebo_determinism() -> None:
    """G1 비중첩 스프레드와 5-시드 플라시보 마스크의 결정론적 일치를 확인한다."""
    # 횡보 후 신규 20일 고점 돌파가 2회 발생하는 경로
    closes = (
        [10_000.0] * 70
        + [10_300.0, 10_250.0, 10_200.0]
        + [10_150.0] * 22
        + [10_500.0, 10_600.0, 10_550.0]
        + [10_400.0] * 60
    )
    df = _make_ohlcv(closes, spread=100.0, volume=1_000_000.0)
    cfg = H017Config()
    inds = {"069500": compute_indicators(df, cfg)}
    sig = compute_signal_series(df, cfg, start=df.index[65], end=df.index[-1])
    spread, n_act, n_inact = g1_trend_spread(
        inds, {"069500": sig}, start=df.index[65], end=df.index[-1]
    )
    assert n_act > 0 and n_inact > 0 and np.isfinite(spread)

    p1 = placebo_masks(inds, {"069500": sig}, 7, (df.index[65], df.index[-1]))
    p2 = placebo_masks(inds, {"069500": sig}, 7, (df.index[65], df.index[-1]))
    assert int(p1["069500"].sum()) == int(sig.sum())
    assert bool((p1["069500"] == p2["069500"]).all())
