"""H-021 CCI9 A2 x PIT B/P 가치 x 수급과열 배제 x RSI2 ratio x CoreRegime v2 인과 신호 모듈."""

from __future__ import annotations

import json
import math
import pickle
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.collector.dart_qmj_pit import (
    QmjPitRecord,
    _qmj_sort_key,
    _resolve_ttm_value,
    compute_pit_mcap_universe,
    load_qmj_pit_records,
    load_share_count_records,
)
from src.collector.investor_flow import load_flow_cache_slice, normalize_datetime_frame_index
from src.regime.core_regime import evaluate_series
from src.research.flow_tier_signals import ADTV_FLOOR, IS_END, IS_START
from src.research.h017_core import PRICE_COLUMNS, H017Config, compute_indicators
from src.research.h019_cci_signals import compute_lambert_cci

H021_SELL_TAX = 0.0025
H021_W_MAX = 0.34
H021_DEFAULT_CONFIG = H017Config(w_max=H021_W_MAX, entry_mode="single_100")

H021_CCI_PERIOD = 9
H021_CCI_LEVEL = -100.0
H021_CCI_CONFIRM_LEVEL = -50.0
H021_MA_SHORT = 20
H021_MA_LONG = 60
H021_MA_SLOPE_LAG = 5
H021_BP_PCT_MIN = 0.60
H021_FLOW_PCT_MAX = 0.80
H021_RSI2_WINDOW = 2
H021_RSI2_RATIO_MIN = 0.50
H021_REGIME_EXP_MIN = 0.60
H021_PIT_TOP_N = 150
H021_FRESHNESS_DAYS = 150
H021_MIN_ADTV = ADTV_FLOOR
H021_VALUE_SNAPSHOT_START = date(2016, 5, 16)
H021_VALUE_SNAPSHOT_END = date(2023, 11, 16)
H021_FLOW_WINDOW = 20
H021_MIN_HISTORY_BARS = 260
H021_LOAD_EXCEPTIONS = (
    OSError,
    EOFError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    NotImplementedError,
    pickle.UnpicklingError,
)


@dataclass(frozen=True, slots=True)
class H021UniverseData:
    """H-021 공식 러너가 사용하는 인과 신호·지표·레짐 묶음."""

    bench: pd.DataFrame
    inds: dict[str, pd.DataFrame]
    signals: dict[str, pd.Series]
    regime_by_day: dict[date, str]
    features: dict[str, pd.DataFrame | pd.Series]
    candidate_codes: int
    universe_snapshot_count: int


def _load_is_sealed_ohlcv(path: Path, *, label: str, min_warmup: int = 0) -> pd.DataFrame:
    """OHLCV 피클을 적재·정규화하고 IS_END 초과(OOS) 및 예열 부족 시 중단한다."""
    if not path.is_file():
        raise SystemExit(f"[H-021] 파일 부재({label}): {path}")
    try:
        raw = pd.read_pickle(path)
    except H021_LOAD_EXCEPTIONS as exc:
        raise SystemExit(f"[H-021] 피클 적재 실패({label}): {path} ({exc})") from exc
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        raise SystemExit(f"[H-021] 유효하지 않은 DataFrame({label}): {path}")
    missing = [c for c in PRICE_COLUMNS if c not in raw.columns]
    if missing:
        raise SystemExit(f"[H-021] 필수 컬럼 누락({label}): {missing}")
    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        raise SystemExit(f"[H-021] 유효 날짜 없음({label}): {path}")
    if norm.index.max() > pd.Timestamp(IS_END):
        raise SystemExit(f"[H-021] OOS 행 탐지({label}): {norm.index.max().date()} > {IS_END}")
    pre_is = int((norm.index < pd.Timestamp(IS_START)).sum())
    if pre_is < min_warmup:
        raise SystemExit(f"[H-021] 예열 봉 부족({label}): {pre_is} < {min_warmup}")
    out = norm.loc[:, list(PRICE_COLUMNS)].copy()
    for col in PRICE_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype(float)
    return out


def _load_stock_frame_is(path: Path) -> pd.DataFrame | None:
    """개별주 피클을 적재하며 OOS 포함 시 즉시 중단, 손상 시 None을 반환한다."""
    try:
        raw = pd.read_pickle(path)
    except H021_LOAD_EXCEPTIONS:
        return None
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        return None
    if any(col not in raw.columns for col in PRICE_COLUMNS):
        return None
    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        return None
    if norm.index.max() > pd.Timestamp(IS_END):
        raise SystemExit(f"[H-021] 개별주 OOS 탐지: {path} ({norm.index.max().date()})")
    out = norm.copy()
    return out[~out.index.duplicated(keep="last")].sort_index()


def compute_h021_stock_indicators(
    frame: pd.DataFrame, cfg: H017Config = H021_DEFAULT_CONFIG
) -> pd.DataFrame:
    """단일 종목의 OHLCV·ATR14·ADTV20·MA20/60·슬롭·Lambert CCI9를 인과적으로 산출한다."""
    ind = compute_indicators(frame, cfg=cfg)
    close = pd.to_numeric(ind["close"], errors="coerce").astype(float)
    ma20 = close.rolling(H021_MA_SHORT, min_periods=H021_MA_SHORT).mean()
    ma60 = pd.to_numeric(ind["ma60"], errors="coerce").astype(float)
    ind["ma20"] = ma20
    ind["ma60"] = ma60
    slope_lag = ma20.shift(H021_MA_SLOPE_LAG).reindex(ind.index)
    ind["slop20"] = (ma20.reindex(ind.index) > slope_lag).fillna(False)
    ind["cci9"] = compute_lambert_cci(frame, period=H021_CCI_PERIOD).reindex(ind.index)
    return ind


def compute_flow20_ratio(frame: pd.DataFrame, flow_frame: pd.DataFrame | None) -> pd.Series:
    """20영업일 외국인+기관 순매수(백만 원→원)의 20일 누적 거래대금 대비 비율."""
    if flow_frame is None or flow_frame.empty or "net_sum" not in flow_frame.columns:
        return pd.Series(np.nan, index=frame.index, dtype=float)
    close = pd.to_numeric(frame["close"], errors="coerce").astype(float)
    volume = pd.to_numeric(frame["volume"], errors="coerce").astype(float)
    net_sum = (
        pd.to_numeric(flow_frame["net_sum"], errors="coerce").astype(float).reindex(frame.index)
    )
    turnover20 = (close * volume).rolling(H021_FLOW_WINDOW, min_periods=H021_FLOW_WINDOW).sum()
    flow_sum20 = net_sum.rolling(H021_FLOW_WINDOW, min_periods=H021_FLOW_WINDOW).sum()
    flow20 = (flow_sum20 * 1_000_000.0) / turnover20.replace(0.0, np.nan)
    return flow20.reindex(frame.index)


def cci9_a2_cross_mask(
    cci9: pd.Series,
    *,
    level: float = H021_CCI_LEVEL,
    confirm: float = H021_CCI_CONFIRM_LEVEL,
) -> pd.Series:
    """CCI9 A2: 전일 <= level 진입 후 당일 > level 상향 돌파 + confirm 초과 확인."""
    prev = pd.to_numeric(cci9, errors="coerce").shift(1)
    cur = pd.to_numeric(cci9, errors="coerce")
    mask = (prev <= level) & (cur > level) & (cur > confirm)
    return mask.fillna(False).astype(bool)


def _slice_feature(
    obj: pd.DataFrame | pd.Series, n_rows: int | None
) -> pd.DataFrame | pd.Series:
    if n_rows is None:
        return obj
    return obj.iloc[:n_rows]


def build_h021_signal_mask(
    features: Mapping[str, pd.DataFrame | pd.Series],
    *,
    n_rows: int | None = None,
) -> pd.DataFrame:
    """H-021 동결 필터 전체 결합 신호 마스크(C1)를 피처 프레임에서 재구성한다."""
    feats = {k: _slice_feature(v, n_rows) for k, v in features.items()}
    uni = feats["uni"]
    bp_pct = feats["bp_pct"]
    flow_pct = feats["flow20_pct"]
    rsi2_ratio = feats["rsi2_ratio"]
    close = feats["close"]
    ma60 = feats["ma60"]
    slop20 = feats["slop20"]
    cci = feats["cci9"]
    atr14 = feats["atr14"]
    adtv20 = feats["adtv20"]
    tradable = feats["tradable"]
    warm = feats["warm"]
    regime_on = feats["regime_on"]
    regime_exp = feats["regime_exp"]
    for name, obj in (
        ("uni", uni), ("bp_pct", bp_pct), ("flow20_pct", flow_pct), ("rsi2_ratio", rsi2_ratio),
        ("close", close), ("ma60", ma60), ("slop20", slop20), ("cci9", cci),
        ("atr14", atr14), ("adtv20", adtv20), ("tradable", tradable), ("warm", warm),
    ):
        if not isinstance(obj, pd.DataFrame):
            raise TypeError(f"feature {name} must be DataFrame")
    if not isinstance(regime_on, pd.Series) or not isinstance(regime_exp, pd.Series):
        raise TypeError("regime features must be Series")
    prev = cci.shift(1)
    base = (
        warm
        & tradable
        & (adtv20 >= H021_MIN_ADTV)
        & (atr14 > 0.0)
        & (prev <= H021_CCI_LEVEL)
        & (cci > H021_CCI_LEVEL)
    ).fillna(False).astype(bool)
    index = uni.index
    columns = uni.columns
    reg_on_df = pd.DataFrame(
        np.broadcast_to(regime_on.to_numpy(dtype=bool)[:, None], uni.shape),
        index=index,
        columns=columns,
    )
    calm_df = pd.DataFrame(
        np.broadcast_to(
            (regime_exp.to_numpy(dtype=float) >= H021_REGIME_EXP_MIN)[:, None], uni.shape
        ),
        index=index,
        columns=columns,
    )
    trend = slop20.fillna(False).astype(bool) & (close > ma60).fillna(False).astype(bool)
    mask = (
        base
        & uni.fillna(False).astype(bool)
        & reg_on_df
        & (bp_pct >= H021_BP_PCT_MIN)
        & (flow_pct <= H021_FLOW_PCT_MAX)
        & (rsi2_ratio >= H021_RSI2_RATIO_MIN)
        & (cci > H021_CCI_CONFIRM_LEVEL)
        & trend
        & calm_df
    )
    return mask.fillna(False).astype(bool)


def check_h021_prefix_invariance(
    features: Mapping[str, pd.DataFrame | pd.Series],
    *,
    cuts: tuple[int, ...] | None = None,
) -> tuple[bool, str]:
    """H-021 신호 마스크의 시간 prefix 불변성(인과성)을 검증한다."""
    full = build_h021_signal_mask(features)
    n = len(full)
    if cuts is None:
        cuts = tuple(dict.fromkeys(c for c in (n // 2, (2 * n) // 3, (4 * n) // 5) if 0 < c < n))
    for cut in cuts:
        prefix = build_h021_signal_mask(features, n_rows=cut)
        if not full.iloc[:cut].equals(prefix):
            return False, f"cut={cut}_mismatch"
    return True, "ok"


def _daily_factor(
    panel: pd.DataFrame, is_cal: pd.DatetimeIndex, row_idx: np.ndarray, codes: list[str]
) -> pd.DataFrame:
    mat = panel.reindex(columns=codes).to_numpy(dtype=float)
    rows: list[np.ndarray] = []
    for r in row_idx:
        if r >= 0:
            rows.append(mat[int(r)])
        else:
            rows.append(np.full(len(codes), np.nan))
    return pd.DataFrame(np.vstack(rows), index=is_cal, columns=codes)


def _frame(
    cols: Mapping[str, pd.Series], is_cal: pd.DatetimeIndex, codes: list[str], dtype: Any
) -> pd.DataFrame:
    return pd.DataFrame(cols).reindex(index=is_cal, columns=codes).astype(dtype)


def load_h021_universe_data(  # noqa: PLR0912, PLR0913, PLR0915
    *,
    bench_file: Path,
    pit_mcap: Path,
    dart_qmj: Path,
    stocks_dir: Path,
    flow_cache: Path,
    cfg: H017Config = H021_DEFAULT_CONFIG,
) -> H021UniverseData:
    """PIT Top-150 B/P·수급·RS·CCI9 A2·CoreRegime v2 신호를 인과적으로 구축한다."""
    bench = _load_is_sealed_ohlcv(bench_file, label="102110", min_warmup=65)
    pit_payload = json.loads(pit_mcap.read_text(encoding="utf-8"))
    unadj = {
        str(c): {date.fromisoformat(k): float(v) for k, v in m.items()}
        for c, m in pit_payload["unadjusted_closes"].items()
    }
    share_records = load_share_count_records(pit_mcap, end=IS_END)
    qmj_records = load_qmj_pit_records(dart_qmj, end=IS_END)
    qmj_by_code: dict[str, list[QmjPitRecord]] = defaultdict(list)
    for rec in qmj_records:
        qmj_by_code[rec.code].append(rec)
    for recs in qmj_by_code.values():
        recs.sort(key=_qmj_sort_key)

    stock_frames: dict[str, pd.DataFrame] = {}
    for code in unadj:
        path = stocks_dir / f"{code}.pkl"
        if not path.is_file():
            continue
        sf = _load_stock_frame_is(path)
        if sf is not None:
            stock_frames[code] = sf

    snap_dates = sorted(
        {
            dt
            for m in unadj.values()
            for dt in m
            if H021_VALUE_SNAPSHOT_START <= dt <= H021_VALUE_SNAPSHOT_END
        }
    )
    pit = compute_pit_mcap_universe(
        share_records, unadj, snap_dates, top_n=H021_PIT_TOP_N, valid_codes=frozenset(stock_frames)
    )
    universe_snap: dict[date, list[str]] = {}
    panel_bp_rows: dict[pd.Timestamp, dict[str, float]] = {}
    for snap in snap_dates:
        codes_snap = pit.top_n_universe.get(snap, [])
        mcap = pit.mcap_by_day.get(snap, {})
        eligible: list[str] = []
        bp_values: dict[str, float] = {}
        ts = pd.Timestamp(snap)
        for code in codes_snap:
            sf = stock_frames.get(code)
            if sf is None or ts not in sf.index:
                continue
            hist = sf.loc[:ts].tail(H021_FLOW_WINDOW)
            if len(hist) < H021_FLOW_WINDOW:
                continue
            close_h = pd.to_numeric(hist["close"], errors="coerce").astype(float)
            vol_h = pd.to_numeric(hist["volume"], errors="coerce").astype(float)
            adtv20 = float((close_h * vol_h).mean())
            if not math.isfinite(adtv20) or adtv20 < H021_MIN_ADTV:
                continue
            if code not in mcap or not math.isfinite(mcap[code]) or mcap[code] <= 0.0:
                continue
            recs = qmj_by_code.get(code, [])
            elig = [r for r in recs if r.available_date <= snap]
            if not elig:
                continue
            latest = elig[-1]
            if (snap - latest.available_date).days > H021_FRESHNESS_DAYS:
                continue
            if (
                latest.equity is None
                or latest.assets is None
                or latest.equity <= 0.0
                or latest.assets <= 0.0
            ):
                continue
            same_fs = [r for r in recs if r.fs_div == latest.fs_div and r.available_date <= snap]
            oi_ttm = _resolve_ttm_value(latest, "operating_income", same_fs, snap)
            if oi_ttm is None or not math.isfinite(oi_ttm):
                continue
            eligible.append(code)
            bp_values[code] = float(latest.equity / mcap[code])
        universe_snap[snap] = eligible
        panel_bp_rows[ts] = bp_values

    codes = sorted({c for lst in universe_snap.values() for c in lst})
    is_cal = pd.DatetimeIndex(
        bench.index[(bench.index >= pd.Timestamp(IS_START)) & (bench.index <= pd.Timestamp(IS_END))]
    )
    snap_ts = pd.DatetimeIndex([pd.Timestamp(d) for d in snap_dates])
    pos = snap_ts.searchsorted(is_cal, side="right") - 1
    row_idx = np.where(pos >= 0, pos, -1)
    univ_bool = pd.DataFrame(False, index=is_cal, columns=codes)
    for i, day in enumerate(is_cal):
        r = int(row_idx[i])
        if r >= 0:
            univ_bool.loc[day, universe_snap[snap_dates[r]]] = True

    panel_bp = pd.DataFrame(panel_bp_rows).T.sort_index()
    bp_daily = _daily_factor(panel_bp, is_cal, row_idx, codes)

    open_cols: dict[str, pd.Series] = {}
    high_cols: dict[str, pd.Series] = {}
    low_cols: dict[str, pd.Series] = {}
    close_cols: dict[str, pd.Series] = {}
    vol_cols: dict[str, pd.Series] = {}
    atr_cols: dict[str, pd.Series] = {}
    adtv_cols: dict[str, pd.Series] = {}
    tradable_cols: dict[str, pd.Series] = {}
    cci_cols: dict[str, pd.Series] = {}
    ma20_cols: dict[str, pd.Series] = {}
    ma60_cols: dict[str, pd.Series] = {}
    slop_cols: dict[str, pd.Series] = {}
    flow20_cols: dict[str, pd.Series] = {}

    for code in codes:
        frame = stock_frames.get(code)
        if frame is None or len(frame) < H021_MIN_HISTORY_BARS:
            continue
        ind = compute_h021_stock_indicators(frame, cfg=cfg)
        close = pd.to_numeric(ind["close"], errors="coerce").astype(float)
        ma20 = pd.to_numeric(ind["ma20"], errors="coerce").astype(float)
        open_cols[code] = pd.to_numeric(ind["open"], errors="coerce").astype(float).reindex(is_cal)
        high_cols[code] = pd.to_numeric(ind["high"], errors="coerce").astype(float).reindex(is_cal)
        low_cols[code] = pd.to_numeric(ind["low"], errors="coerce").astype(float).reindex(is_cal)
        close_cols[code] = close.reindex(is_cal)
        vol_cols[code] = pd.to_numeric(ind["volume"], errors="coerce").astype(float).reindex(is_cal)
        atr_cols[code] = pd.to_numeric(ind["atr14"], errors="coerce").astype(float).reindex(is_cal)
        adtv_cols[code] = (
            pd.to_numeric(ind["adtv20"], errors="coerce").astype(float).reindex(is_cal)
        )
        tradable_cols[code] = ind["tradable"].reindex(is_cal).fillna(False).astype(bool)
        cci_cols[code] = pd.to_numeric(ind["cci9"], errors="coerce").astype(float).reindex(is_cal)
        ma20_cols[code] = ma20.reindex(is_cal)
        ma60_cols[code] = pd.to_numeric(ind["ma60"], errors="coerce").astype(float).reindex(is_cal)
        slop_cols[code] = (
            ma20.reindex(is_cal) > ma20.shift(H021_MA_SLOPE_LAG).reindex(is_cal)
        ).fillna(False)
        fdf = load_flow_cache_slice(code, date(2016, 1, 1), IS_END, cache_dir=str(flow_cache))
        f_series = compute_flow20_ratio(ind, fdf)
        flow20_cols[code] = f_series.reindex(is_cal).astype(float)

    open_df = _frame(open_cols, is_cal, codes, float)
    high_df = _frame(high_cols, is_cal, codes, float)
    low_df = _frame(low_cols, is_cal, codes, float)
    close_df = _frame(close_cols, is_cal, codes, float)
    vol_df = _frame(vol_cols, is_cal, codes, float)
    atr_df = _frame(atr_cols, is_cal, codes, float)
    adtv_df = _frame(adtv_cols, is_cal, codes, float)
    tradable_df = _frame(tradable_cols, is_cal, codes, bool)
    cci_df = _frame(cci_cols, is_cal, codes, float)
    ma60_df = _frame(ma60_cols, is_cal, codes, float)
    slop_df = _frame(slop_cols, is_cal, codes, bool)
    flow20_df = _frame(flow20_cols, is_cal, codes, float)

    def _cs_pct(df: pd.DataFrame) -> pd.DataFrame:
        return df.where(univ_bool).rank(axis=1, pct=True)

    bp_pct = _cs_pct(bp_daily)
    flow20_pct = _cs_pct(flow20_df)
    delta = close_df.diff()
    gain = delta.clip(lower=0.0).rolling(H021_RSI2_WINDOW, min_periods=H021_RSI2_WINDOW).mean()
    loss = (-delta.clip(upper=0.0)).rolling(H021_RSI2_WINDOW, min_periods=H021_RSI2_WINDOW).mean()
    rsi2_ratio = gain / loss.replace(0.0, np.nan)

    snaps = evaluate_series(bench)
    regime_on = (
        pd.Series({pd.Timestamp(s.asof): bool(s.allow_new_entry) for s in snaps})
        .reindex(is_cal)
        .fillna(False)
        .astype(bool)
    )
    regime_exp = (
        pd.Series({pd.Timestamp(s.asof): float(s.max_gross_exposure) for s in snaps})
        .reindex(is_cal)
        .fillna(0.0)
        .astype(float)
    )
    warm = pd.DataFrame(True, index=is_cal, columns=codes)
    warm.iloc[:20, :] = False

    features: dict[str, pd.DataFrame | pd.Series] = {
        "uni": univ_bool,
        "bp_pct": bp_pct,
        "flow20_pct": flow20_pct,
        "rsi2_ratio": rsi2_ratio,
        "close": close_df,
        "ma60": ma60_df,
        "slop20": slop_df,
        "cci9": cci_df,
        "atr14": atr_df,
        "adtv20": adtv_df,
        "tradable": tradable_df,
        "warm": warm,
        "regime_on": regime_on,
        "regime_exp": regime_exp,
    }
    signal_mask = build_h021_signal_mask(features)
    inds: dict[str, pd.DataFrame] = {}
    for code in codes:
        df = pd.DataFrame(
            {
                "open": open_df[code],
                "high": high_df[code],
                "low": low_df[code],
                "close": close_df[code],
                "volume": vol_df[code],
                "atr14": atr_df[code],
                "adtv20": adtv_df[code],
                "tradable": tradable_df[code],
            },
            index=is_cal,
        )
        df = df.dropna(subset=["open", "high", "low", "close"], how="all")
        inds[code] = df
    signals = {code: signal_mask[code].fillna(False).astype(bool) for code in codes}
    regime_by_day = {s.asof: s.state.value for s in snaps}
    return H021UniverseData(
        bench=bench,
        inds=inds,
        signals=signals,
        regime_by_day=regime_by_day,
        features=features,
        candidate_codes=len(codes),
        universe_snapshot_count=len(snap_dates),
    )
