"""H-018 인과적 신호 및 지표 빌더 (CoreRegime v2 + PIT Top-100 + DART QMJ + Donchian 60일)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import pandas as pd

from src.collector.dart_qmj_pit import QmjPitRecord
from src.regime.core_regime import (
    DEFAULT_CORE_REGIME_CONFIG,
    CoreRegimeConfig,
    evaluate_series,
)
from src.research.flow_tier_signals import latest_snapshot_for_day, qmj_health_ok
from src.research.h017_core import (
    H017Config,
    compute_indicators,
    compute_signal_series,
)

H018_DEFAULT_CONFIG = H017Config(
    donchian_window=60,
    w_max=0.25,
)
H018_SELL_TAX = 0.0025


@dataclass(frozen=True, slots=True)
class H018SignalContext:
    """H-018 인과 신호 생성에 필요한 유니버스·레짐·설정 묶음."""

    bench: pd.DataFrame
    baskets: Mapping[date, tuple[list[str], list[str]]]
    qmj_by_code: Mapping[str, Sequence[QmjPitRecord]]
    cfg: H017Config = H018_DEFAULT_CONFIG
    core_cfg: CoreRegimeConfig = DEFAULT_CORE_REGIME_CONFIG


def build_h018_indicators_and_signals(
    stock_frames: Mapping[str, pd.DataFrame],
    ctx: H018SignalContext,
) -> tuple[dict[str, pd.DataFrame], dict[str, pd.Series], pd.Series]:
    """모든 후보 종목의 인과적 지표·신호 및 기준 지수 ``CoreRegime`` ON 마스크를 생성한다."""
    snaps = evaluate_series(ctx.bench, cfg=ctx.core_cfg, breadth_60=None)
    core_on = pd.Series(
        [s.allow_new_entry for s in snaps],
        index=pd.DatetimeIndex([pd.Timestamp(s.asof) for s in snaps]),
        dtype=bool,
    )

    snap_dates = sorted(ctx.baskets)
    tier12_by_snap: dict[date, set[str]] = {
        dt: {*t1, *t2} for dt, (t1, t2) in ctx.baskets.items()
    }
    universe_codes = sorted({code for members in tier12_by_snap.values() for code in members})

    inds: dict[str, pd.DataFrame] = {}
    signals: dict[str, pd.Series] = {}

    for code in universe_codes:
        frame = stock_frames.get(code)
        if frame is None or len(frame) < ctx.cfg.min_position:
            continue
        ind = compute_indicators(frame, cfg=ctx.cfg)
        raw_sig = compute_signal_series(
            frame,
            ctx.cfg,
            start=pd.Timestamp(frame.index.min()),
            end=pd.Timestamp(frame.index.max()),
        )
        gated = raw_sig & core_on.reindex(ind.index, fill_value=False).astype(bool)

        if bool(gated.any()):
            gated_vals = gated.to_numpy(dtype=bool, copy=True)
            for idx_pos, is_on in enumerate(gated_vals):
                if not is_on:
                    continue
                day = pd.Timestamp(ind.index[idx_pos]).date()
                snap_dt = latest_snapshot_for_day(snap_dates, day)
                in_tier12 = snap_dt is not None and code in tier12_by_snap[snap_dt]
                if not (in_tier12 and qmj_health_ok(ctx.qmj_by_code, code, day)):
                    gated_vals[idx_pos] = False
            final_sig = pd.Series(gated_vals, index=ind.index, dtype=bool)
        else:
            final_sig = gated

        inds[code] = ind
        signals[code] = final_sig

    return inds, signals, core_on
