"""H-019 CCI(9) 눌림목 + CoreRegime v2 + RS_60 횡단면 랭킹 인과 신호 모듈."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from src.collector.dart_qmj_pit import QmjPitRecord
from src.regime.core_regime import (
    DEFAULT_CORE_REGIME_CONFIG,
    CoreRegimeConfig,
    EngineRegime,
    evaluate_series,
)
from src.research.flow_tier_signals import latest_snapshot_for_day, qmj_health_ok
from src.research.h017_core import (
    ADTV_FLOOR,
    WARMUP_BARS,
    H017Config,
    compute_indicators,
)

H019_SINGLE_CONFIG = H017Config(
    w_max=0.25,
    entry_mode="single_100",
)
H019_SPLIT_CONFIG = H017Config(
    w_max=0.25,
    entry_mode="split_40_30_30",
)
H019_SELL_TAX = 0.0025

_CCI_PERIOD = 9
_CCI_CONST = 0.015
_CCI_TRIGGER = -100.0
_MA_SHORT = 20
_MA_SLOPE_LAG = 5
_MA_LONG = 60
_PULLBACK_HIGH_WINDOW = 20
_PULLBACK_MIN_ATR = 0.5
_PULLBACK_MAX_ATR = 2.0
_RS_WINDOW = 60
_FLOW_WINDOW = 5
_CCI_TROUGH_WINDOW = 5
_TREND_CCI_LOW = -130.0
_RANGE_CCI_DEEP = -150.0
_RANGE_CLV_MIN = 0.65


@dataclass(frozen=True, slots=True)
class H019SignalContext:
    """H-019 인과 신호 생성에 필요한 벤치마크·유니버스·설정 컨텍스트."""

    bench: pd.DataFrame
    baskets: Mapping[date, tuple[list[str], list[str]]]
    qmj_by_code: Mapping[str, Sequence[QmjPitRecord]] | None = None
    use_qmj: bool = False
    cfg: H017Config = H019_SINGLE_CONFIG
    core_cfg: CoreRegimeConfig = DEFAULT_CORE_REGIME_CONFIG


def compute_lambert_cci(frame: pd.DataFrame, period: int = _CCI_PERIOD) -> pd.Series:
    """표준 Lambert CCI를 인과적으로 계산하며 ``MD == 0`` 구간은 ``NaN``으로 처리한다."""
    high = pd.to_numeric(frame["high"], errors="coerce").astype(float)
    low = pd.to_numeric(frame["low"], errors="coerce").astype(float)
    close = pd.to_numeric(frame["close"], errors="coerce").astype(float)
    tp = (high + low + close) / 3.0
    sma_tp = tp.rolling(window=period, min_periods=period).mean()
    mad = tp.rolling(window=period, min_periods=period).apply(
        lambda x: float(np.abs(x - x.mean()).mean()),
        raw=True,
    )
    denom = (_CCI_CONST * mad).replace(0.0, np.nan)
    return (tp - sma_tp) / denom


def compute_h019_stock_signal_and_rs(
    frame: pd.DataFrame,
    bench_ret60: pd.Series,
    cfg: H017Config = H019_SINGLE_CONFIG,
) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    """단일 종목의 인과적 지표, H-019 가격/CCI9 원시 신호, ``RS_60`` 점수를 산출한다."""
    ind = compute_indicators(frame, cfg=cfg)
    close = pd.to_numeric(ind["close"], errors="coerce").astype(float)
    high = pd.to_numeric(ind["high"], errors="coerce").astype(float)
    atr14 = pd.to_numeric(ind["atr14"], errors="coerce").astype(float)
    adtv20 = pd.to_numeric(ind["adtv20"], errors="coerce").astype(float)
    tradable = ind["tradable"].fillna(False).astype(bool)

    ma20 = close.rolling(_MA_SHORT, min_periods=_MA_SHORT).mean()
    ma60 = close.rolling(_MA_LONG, min_periods=_MA_LONG).mean()
    cci9 = compute_lambert_cci(frame, period=_CCI_PERIOD)
    roll_high20 = high.rolling(_PULLBACK_HIGH_WINDOW, min_periods=_PULLBACK_HIGH_WINDOW).max()
    pullback_depth = (roll_high20 - close) / atr14.replace(0.0, np.nan)

    stock_ret60 = close / close.shift(_RS_WINDOW) - 1.0
    aligned_bench_ret60 = bench_ret60.reindex(ind.index).astype(float)
    rs60 = stock_ret60 - aligned_bench_ret60

    warmup = pd.Series(
        np.arange(len(ind)) >= max(WARMUP_BARS, cfg.min_position),
        index=ind.index,
        dtype=bool,
    )
    valid_atr = np.isfinite(atr14) & (atr14 > 0.0)
    valid_rs = np.isfinite(rs60)

    raw_sig = (
        warmup
        & tradable
        & (adtv20 >= ADTV_FLOOR)
        & valid_atr
        & valid_rs
        & (ma20 > ma20.shift(_MA_SLOPE_LAG))
        & (close > ma60)
        & (cci9.shift(1) < _CCI_TRIGGER)
        & (cci9 >= _CCI_TRIGGER)
        & (pullback_depth >= _PULLBACK_MIN_ATR)
        & (pullback_depth <= _PULLBACK_MAX_ATR)
    ).fillna(False).astype(bool)
    return ind, raw_sig, rs60


def build_h019_universe_signals(
    stock_frames: Mapping[str, pd.DataFrame],
    ctx: H019SignalContext,
) -> tuple[
    dict[str, pd.DataFrame],
    dict[str, pd.Series],
    dict[tuple[date, str], float],
    pd.Series,
]:
    """PIT Top-100 유니버스 전체의 인과 지표·신호·``entry_scores`` 및 ``CoreRegime`` ON 마스크."""
    snaps = evaluate_series(ctx.bench, cfg=ctx.core_cfg, breadth_60=None)
    core_on = pd.Series(
        [s.allow_new_entry for s in snaps],
        index=pd.DatetimeIndex([pd.Timestamp(s.asof) for s in snaps]),
        dtype=bool,
    )
    bench_close = pd.to_numeric(ctx.bench["close"], errors="coerce").astype(float)
    bench_ret60 = bench_close / bench_close.shift(_RS_WINDOW) - 1.0

    snap_dates = sorted(ctx.baskets)
    tier12_by_snap: dict[date, set[str]] = {
        dt: {*t1, *t2} for dt, (t1, t2) in ctx.baskets.items()
    }
    universe_codes = sorted({code for members in tier12_by_snap.values() for code in members})

    inds: dict[str, pd.DataFrame] = {}
    signals: dict[str, pd.Series] = {}
    entry_scores: dict[tuple[date, str], float] = {}

    for code in universe_codes:
        frame = stock_frames.get(code)
        if frame is None or len(frame) < ctx.cfg.min_position:
            continue
        ind, raw_sig, rs60 = compute_h019_stock_signal_and_rs(frame, bench_ret60, cfg=ctx.cfg)
        gated = raw_sig & core_on.reindex(ind.index, fill_value=False).astype(bool)

        if bool(gated.any()):
            gated_vals = gated.to_numpy(dtype=bool, copy=True)
            rs_vals = rs60.to_numpy(dtype=float)
            for idx_pos, is_on in enumerate(gated_vals):
                if not is_on:
                    continue
                day = pd.Timestamp(ind.index[idx_pos]).date()
                snap_dt = latest_snapshot_for_day(snap_dates, day)
                in_tier12 = snap_dt is not None and code in tier12_by_snap[snap_dt]
                qmj_ok = (
                    True
                    if not ctx.use_qmj
                    else (
                        ctx.qmj_by_code is not None
                        and qmj_health_ok(ctx.qmj_by_code, code, day)
                    )
                )
                score = float(rs_vals[idx_pos])
                if in_tier12 and qmj_ok and math.isfinite(score):
                    entry_scores[(day, code)] = score
                else:
                    gated_vals[idx_pos] = False
            final_sig = pd.Series(gated_vals, index=ind.index, dtype=bool)
        else:
            final_sig = gated

        inds[code] = ind
        signals[code] = final_sig

    return inds, signals, entry_scores, core_on


def compute_h019_flow_regime_stock(
    frame: pd.DataFrame,
    flow_frame: pd.DataFrame | None,
    regime_series: pd.Series,
    cfg: H017Config = H019_SINGLE_CONFIG,
) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    """단일 종목의 통합 H-019(Flow5 + 장세 분기 CCI9) 신호 및 ``FlowScore_5``를 산출한다."""
    ind = compute_indicators(frame, cfg=cfg)
    close = pd.to_numeric(ind["close"], errors="coerce").astype(float)
    high = pd.to_numeric(ind["high"], errors="coerce").astype(float)
    low = pd.to_numeric(ind["low"], errors="coerce").astype(float)
    atr14 = pd.to_numeric(ind["atr14"], errors="coerce").astype(float)
    adtv20 = pd.to_numeric(ind["adtv20"], errors="coerce").astype(float)
    tradable = ind["tradable"].fillna(False).astype(bool)

    ma20 = close.rolling(_MA_SHORT, min_periods=_MA_SHORT).mean()
    ma60 = close.rolling(_MA_LONG, min_periods=_MA_LONG).mean()
    cci9 = compute_lambert_cci(frame, period=_CCI_PERIOD)
    min5_cci = cci9.rolling(_CCI_TROUGH_WINDOW, min_periods=_CCI_TROUGH_WINDOW).min()
    roll_high20 = high.rolling(_PULLBACK_HIGH_WINDOW, min_periods=_PULLBACK_HIGH_WINDOW).max()
    pullback_depth = (roll_high20 - close) / atr14.replace(0.0, np.nan)
    clv = (close - low) / (high - low).replace(0.0, np.nan)

    if flow_frame is None or flow_frame.empty or "net_sum" not in flow_frame.columns:
        flow_sum5 = pd.Series(np.nan, index=ind.index, dtype=float)
    else:
        net_sum = pd.to_numeric(flow_frame["net_sum"], errors="coerce").astype(float)
        flow_sum5 = net_sum.rolling(_FLOW_WINDOW, min_periods=_FLOW_WINDOW).sum().reindex(ind.index)
    flow_score5 = flow_sum5 / adtv20.replace(0.0, np.nan)

    aligned_reg = regime_series.reindex(ind.index, fill_value=EngineRegime.UNKNOWN.value)
    is_trend = aligned_reg == EngineRegime.NORMAL_TREND.value
    is_range = aligned_reg == EngineRegime.NORMAL_RANGE.value
    trend_ok = (min5_cci >= _TREND_CCI_LOW) & (min5_cci < _CCI_TRIGGER)
    range_ok = (min5_cci <= _RANGE_CCI_DEEP) & (clv >= _RANGE_CLV_MIN)
    regime_ok = (is_trend & trend_ok.fillna(False)) | (is_range & range_ok.fillna(False))

    warmup = pd.Series(
        np.arange(len(ind)) >= max(WARMUP_BARS, cfg.min_position),
        index=ind.index,
        dtype=bool,
    )
    valid_atr = np.isfinite(atr14) & (atr14 > 0.0)
    valid_flow = np.isfinite(flow_score5) & (flow_sum5 > 0.0)

    raw_sig = (
        warmup
        & tradable
        & (adtv20 >= ADTV_FLOOR)
        & valid_atr
        & valid_flow
        & (ma20 > ma20.shift(_MA_SLOPE_LAG))
        & (close > ma60)
        & (cci9.shift(1) < _CCI_TRIGGER)
        & (cci9 >= _CCI_TRIGGER)
        & (pullback_depth >= _PULLBACK_MIN_ATR)
        & (pullback_depth <= _PULLBACK_MAX_ATR)
        & regime_ok
    ).fillna(False).astype(bool)
    return ind, raw_sig, flow_score5


def build_h019_flow_regime_universe(
    stock_frames: Mapping[str, pd.DataFrame],
    flow_frames: Mapping[str, pd.DataFrame],
    ctx: H019SignalContext,
) -> tuple[
    dict[str, pd.DataFrame],
    dict[str, pd.Series],
    dict[tuple[date, str], float],
    dict[date, str],
]:
    """PIT Top-100 유니버스의 통합 H-019(Flow5 + 장세 분기 CCI9) 신호 및 점수를 생성한다."""
    snaps = evaluate_series(ctx.bench, cfg=ctx.core_cfg, breadth_60=None)
    regime_series = pd.Series(
        [s.state.value for s in snaps],
        index=pd.DatetimeIndex([pd.Timestamp(s.asof) for s in snaps]),
        dtype=object,
    )
    regime_by_day = {s.asof: s.state.value for s in snaps}

    snap_dates = sorted(ctx.baskets)
    tier12_by_snap: dict[date, set[str]] = {
        dt: {*t1, *t2} for dt, (t1, t2) in ctx.baskets.items()
    }
    universe_codes = sorted({code for members in tier12_by_snap.values() for code in members})

    inds: dict[str, pd.DataFrame] = {}
    signals: dict[str, pd.Series] = {}
    entry_scores: dict[tuple[date, str], float] = {}

    for code in universe_codes:
        frame = stock_frames.get(code)
        if frame is None or len(frame) < ctx.cfg.min_position:
            continue
        ind, gated, flow_score5 = compute_h019_flow_regime_stock(
            frame,
            flow_frames.get(code),
            regime_series,
            cfg=ctx.cfg,
        )
        if bool(gated.any()):
            gated_vals = gated.to_numpy(dtype=bool, copy=True)
            fs_vals = flow_score5.to_numpy(dtype=float)
            for idx_pos, is_on in enumerate(gated_vals):
                if not is_on:
                    continue
                day = pd.Timestamp(ind.index[idx_pos]).date()
                snap_dt = latest_snapshot_for_day(snap_dates, day)
                in_tier12 = snap_dt is not None and code in tier12_by_snap[snap_dt]
                qmj_ok = (
                    True
                    if not ctx.use_qmj
                    else (
                        ctx.qmj_by_code is not None
                        and qmj_health_ok(ctx.qmj_by_code, code, day)
                    )
                )
                score = float(fs_vals[idx_pos])
                if in_tier12 and qmj_ok and math.isfinite(score):
                    entry_scores[(day, code)] = score
                else:
                    gated_vals[idx_pos] = False
            final_sig = pd.Series(gated_vals, index=ind.index, dtype=bool)
        else:
            final_sig = gated

        inds[code] = ind
        signals[code] = final_sig

    return inds, signals, entry_scores, regime_by_day
