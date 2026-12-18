"""H-020 외인·기관 동반 양매수 + 저변동 압축 Donchian 20일 돌파 인과 신호 모듈."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from src.regime.core_regime import (
    DEFAULT_CORE_REGIME_CONFIG,
    CoreRegimeConfig,
    evaluate_series,
)
from src.research.flow_tier_signals import latest_snapshot_for_day
from src.research.h017_core import (
    ADTV_FLOOR,
    WARMUP_BARS,
    H017Config,
    compute_indicators,
)

H020_DEFAULT_CONFIG = H017Config(
    donchian_window=20,
    w_max=0.25,
    entry_mode="single_100",
)
H020_SELL_TAX = 0.0025

_FLOW_WINDOW = 5
_MIN_DUAL_POS_DAYS = 3.0
_HV_SHORT = 20
_HV_LONG = 60
_MA_LONG = 60


@dataclass(frozen=True, slots=True)
class H020SignalContext:
    """H-020 인과 신호 생성에 필요한 벤치마크·바스켓·설정 컨텍스트."""

    bench: pd.DataFrame
    baskets: Mapping[date, tuple[list[str], list[str]]]
    cfg: H017Config = H020_DEFAULT_CONFIG
    core_cfg: CoreRegimeConfig = DEFAULT_CORE_REGIME_CONFIG


def compute_h020_dual_flow_squeeze_stock(
    frame: pd.DataFrame,
    flow_frame: pd.DataFrame | None,
    core_on: pd.Series,
    cfg: H017Config = H020_DEFAULT_CONFIG,
) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    """단일 종목의 H-020(동반 양매수>=3/5 + HV20<HV60 + Don20) 신호 및 점수를 산출한다."""
    ind = compute_indicators(frame, cfg=cfg)
    close = pd.to_numeric(ind["close"], errors="coerce").astype(float)
    atr14 = pd.to_numeric(ind["atr14"], errors="coerce").astype(float)
    adtv20 = pd.to_numeric(ind["adtv20"], errors="coerce").astype(float)
    tradable = ind["tradable"].fillna(False).astype(bool)

    ma60 = close.rolling(_MA_LONG, min_periods=_MA_LONG).mean()
    don20_high = close.shift(1).rolling(cfg.donchian_window, min_periods=cfg.donchian_window).max()
    ret = close.pct_change()
    hv20 = ret.rolling(_HV_SHORT, min_periods=_HV_SHORT).std()
    hv60 = ret.rolling(_HV_LONG, min_periods=_HV_LONG).std()

    req_flow_cols = {"foreign_net", "inst_net", "net_sum"}
    if flow_frame is None or flow_frame.empty or not req_flow_cols <= set(flow_frame.columns):
        dual_ok = pd.Series(False, index=ind.index, dtype=bool)
        flow_score5 = pd.Series(np.nan, index=ind.index, dtype=float)
    else:
        f_net = pd.to_numeric(flow_frame["foreign_net"], errors="coerce").astype(float).reindex(
            ind.index
        )
        i_net = pd.to_numeric(flow_frame["inst_net"], errors="coerce").astype(float).reindex(
            ind.index
        )
        n_sum = pd.to_numeric(flow_frame["net_sum"], errors="coerce").astype(float).reindex(
            ind.index
        )
        both_pos = ((f_net > 0.0) & (i_net > 0.0)).astype(float)
        dual_cnt = both_pos.rolling(_FLOW_WINDOW, min_periods=_FLOW_WINDOW).sum()
        flow_sum5 = n_sum.rolling(_FLOW_WINDOW, min_periods=_FLOW_WINDOW).sum()
        dual_ok = ((dual_cnt >= _MIN_DUAL_POS_DAYS) & (flow_sum5 > 0.0)).fillna(False)
        flow_score5 = flow_sum5 / adtv20.replace(0.0, np.nan)

    warmup = pd.Series(
        np.arange(len(ind)) >= max(WARMUP_BARS, cfg.min_position),
        index=ind.index,
        dtype=bool,
    )
    core_aligned = core_on.reindex(ind.index, fill_value=False).astype(bool)
    valid_atr = np.isfinite(atr14) & (atr14 > 0.0)
    valid_score = np.isfinite(flow_score5)

    sig = (
        warmup
        & tradable
        & core_aligned
        & (adtv20 >= ADTV_FLOOR)
        & valid_atr
        & valid_score
        & (close > ma60)
        & dual_ok
        & (hv20 < hv60)
        & (close > don20_high)
    ).fillna(False).astype(bool)
    return ind, sig, flow_score5


def build_h020_universe_signals(
    stock_frames: Mapping[str, pd.DataFrame],
    flow_frames: Mapping[str, pd.DataFrame],
    ctx: H020SignalContext,
) -> tuple[
    dict[str, pd.DataFrame],
    dict[str, pd.Series],
    dict[tuple[date, str], float],
    dict[date, str],
]:
    """PIT Top-100 유니버스 전체의 H-020 지표·신호·``FlowScore_5`` 및 장세 맵을 생성한다."""
    snaps = evaluate_series(ctx.bench, cfg=ctx.core_cfg, breadth_60=None)
    core_on = pd.Series(
        [s.allow_new_entry for s in snaps],
        index=pd.DatetimeIndex([pd.Timestamp(s.asof) for s in snaps]),
        dtype=bool,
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
        ind, gated, flow_score5 = compute_h020_dual_flow_squeeze_stock(
            frame,
            flow_frames.get(code),
            core_on,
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
                score = float(fs_vals[idx_pos])
                if in_tier12 and math.isfinite(score):
                    entry_scores[(day, code)] = score
                else:
                    gated_vals[idx_pos] = False
            final_sig = pd.Series(gated_vals, index=ind.index, dtype=bool)
        else:
            final_sig = gated

        inds[code] = ind
        signals[code] = final_sig

    return inds, signals, entry_scores, regime_by_day
