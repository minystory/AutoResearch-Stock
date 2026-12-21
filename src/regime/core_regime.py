"""KRX 기본 엔진 공용 레짐 필터 (`CoreRegimeEngine`).

특정 전략에 종속되지 않고 백테스트 엔진과 실전/페이퍼 엔진이 동일하게 공유하는
3축(1축: 구조적 추세, 2축: 변동성·충격, 3축: 선택적 내부 시장 폭) 레짐 판정기다.
모든 계산은 ``D``일 이하 확정 데이터만 참조하며, 예열 부족·결측 시 ``UNKNOWN``으로
fail-closed 처리한다.
"""

from __future__ import annotations

import json
import math
import os
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path

import numpy as np
import pandas as pd

from src.research.flow_tier_signals import latest_snapshot_for_day

_TRADING_DAYS_PER_YEAR = 252.0


class EngineRegime(StrEnum):
    """기본 엔진이 발행하는 이산 시장 국면."""

    NORMAL_TREND = "NORMAL_TREND"
    NORMAL_RANGE = "NORMAL_RANGE"
    STRESS = "STRESS"
    BEAR = "BEAR"
    CRISIS = "CRISIS"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class CoreRegimeConfig:
    """KRX 기본 엔진 레짐 사전 동결 상수."""

    # 1축: 구조적 추세 (MA200 ± 2%, 2일 확인, 5일 최소 체류, 120일 모멘텀)
    ma_window: int = 200
    mom_window: int = 120
    trend_band: float = 0.02
    trend_confirm_days: int = 2
    trend_min_stay: int = 5

    # 2축: 변동성·충격 (연환산 15% 목표 볼, HV20/HV60 히스테리시스, -5% 서킷브레이커)
    hv_short: int = 20
    hv_long: int = 60
    vol_ema_span: int = 5
    target_vol: float = 0.15
    min_vol_scalar: float = 0.25
    stress_hv_enter: float = 1.30
    stress_min_hv20: float = 0.18
    stress_hv_exit: float = 1.10
    stress_min_stay: int = 5
    crisis_daily_drop: float = 0.05

    # 조기 회복(Fast Reclaim): 기본 비활성화(필요 시 명시 활성화)
    enable_fast_reclaim: bool = False
    reclaim_ma_window: int = 60
    reclaim_band: float = 0.01
    reclaim_confirm_days: int = 3

    # 3축: 장세 성격·내부 시장 폭 (Kaufman ER + PIT Top-100 Close > MA60)
    er_window: int = 60
    breadth_ma_window: int = 60
    trend_er_min: float = 0.30
    trend_breadth_min: float = 0.50
    stress_breadth_enter: float = 0.30
    stress_breadth_exit: float = 0.40


DEFAULT_CORE_REGIME_CONFIG = CoreRegimeConfig()


@dataclass(frozen=True, slots=True)
class RegimeSnapshot:
    """``D``일 종가 기준 엔진 레짐 스냅샷 (``D+1`` 시가 집행용)."""

    asof: date
    state: EngineRegime
    vol_scalar: float
    max_gross_exposure: float
    allow_new_entry: bool
    allow_scale_in: bool
    forced_reduce_pct: float
    hv20_ann: float
    hv_ratio: float
    kaufman_er: float
    breadth_60: float | None


@dataclass(slots=True)
class CoreRegimeState:
    """히스테리시스·확인 대기·최소 체류를 추적하는 명시적 엔진 상태."""

    trend_is_bull: bool = False
    confirmed_zone: str = "below"
    pending_zone: str | None = None
    pending_days: int = 0
    trend_stay_bars: int = 0
    reclaim_days: int = 0
    stress_active: bool = False
    stress_stay_bars: int = 0


def compute_market_features(
    bench: pd.DataFrame,
    cfg: CoreRegimeConfig = DEFAULT_CORE_REGIME_CONFIG,
) -> pd.DataFrame:
    """기준 지수 일봉에서 ``D``일 이하 인과적 1·2·3축 지표를 산출한다."""
    close = pd.to_numeric(bench["close"], errors="coerce").astype(float)
    ma200 = close.rolling(cfg.ma_window, min_periods=cfg.ma_window).mean()
    mom120 = close / close.shift(cfg.mom_window) - 1.0
    ma60 = close.rolling(cfg.reclaim_ma_window, min_periods=cfg.reclaim_ma_window).mean()
    mom60 = close / close.shift(cfg.reclaim_ma_window) - 1.0
    daily_ret = close.pct_change()

    hv20_ann = daily_ret.rolling(cfg.hv_short, min_periods=cfg.hv_short).std(ddof=1) * math.sqrt(
        _TRADING_DAYS_PER_YEAR
    )
    hv60_ann = daily_ret.rolling(cfg.hv_long, min_periods=cfg.hv_long).std(ddof=1) * math.sqrt(
        _TRADING_DAYS_PER_YEAR
    )
    hv20_ema = hv20_ann.ewm(
        span=cfg.vol_ema_span, adjust=False, min_periods=cfg.vol_ema_span
    ).mean()

    raw_scalar = cfg.target_vol / hv20_ema.replace(0.0, np.nan)
    vol_scalar = raw_scalar.clip(lower=cfg.min_vol_scalar, upper=1.0)
    hv_ratio = hv20_ann / hv60_ann.replace(0.0, np.nan)

    net_move = (close - close.shift(cfg.er_window)).abs()
    path_sum = close.diff().abs().rolling(cfg.er_window, min_periods=cfg.er_window).sum()
    kaufman_er = (net_move / path_sum.replace(0.0, np.nan)).fillna(0.0)
    # path_sum 자체가 NaN인 초기 예열 구간은 NaN 유지 (fail-closed)
    kaufman_er = kaufman_er.where(path_sum.notna(), np.nan)

    return pd.DataFrame(
        {
            "close": close,
            "ma200": ma200,
            "mom120": mom120,
            "ma60": ma60,
            "mom60": mom60,
            "daily_ret": daily_ret,
            "hv20_ann": hv20_ann,
            "hv60_ann": hv60_ann,
            "hv_ratio": hv_ratio,
            "vol_scalar": vol_scalar,
            "kaufman_er": kaufman_er,
        },
        index=bench.index,
    )


def compute_pit_breadth60(
    stock_frames: Mapping[str, pd.DataFrame],
    baskets_by_day: Mapping[date, tuple[Sequence[str], Sequence[str]]],
    calendar: pd.DatetimeIndex,
    ma_window: int = 60,
) -> pd.Series:
    """PIT 시가총액 Tier 1~2(상위 100종목) 중 ``close > MA60`` 비율을 인과적으로 계산한다."""
    above_by_code: dict[str, pd.Series] = {}
    for code, frame in stock_frames.items():
        if frame.empty or "close" not in frame.columns:
            continue
        close = pd.to_numeric(frame["close"], errors="coerce").astype(float)
        ma60 = close.rolling(ma_window, min_periods=ma_window).mean()
        valid = (close > 0.0) & close.notna() & ma60.notna()
        above = pd.Series(np.where(valid, (close > ma60).astype(float), np.nan), index=frame.index)
        above_by_code[code] = above.reindex(calendar)

    snap_dates = sorted(baskets_by_day)
    values: list[float] = []
    for day in calendar:
        snap = latest_snapshot_for_day(snap_dates, day.date())
        if snap is None:
            values.append(float("nan"))
            continue
        tier1, tier2 = baskets_by_day[snap]
        members = [*tier1, *tier2]
        flags: list[float] = []
        for code in members:
            series = above_by_code.get(code)
            if series is None:
                continue
            val = float(series.loc[day])
            if math.isfinite(val):
                flags.append(val)
        values.append(float(sum(flags) / len(flags)) if flags else float("nan"))

    return pd.Series(values, index=calendar, dtype=float)


def _trend_target_zone(
    state: CoreRegimeState,
    row: Mapping[str, float],
    cfg: CoreRegimeConfig,
) -> str:
    """현재 1축 추세 상태에 따른 목표 구간(above/below/inside)을 판정한다."""
    close_val = float(row["close"])
    ma200_val = float(row["ma200"])
    mom120_val = float(row["mom120"])
    ma60_val = float(row.get("ma60", math.nan))
    above_ma200 = close_val > ma200_val * (1.0 + cfg.trend_band) and mom120_val > 0.0
    below_ma200 = close_val < ma200_val * (1.0 - cfg.trend_band)

    if state.confirmed_zone == "reclaimed":
        if above_ma200:
            return "above"
        if math.isfinite(ma60_val) and close_val < ma60_val * (1.0 - cfg.reclaim_band):
            return "below"
        return "inside"
    if above_ma200:
        return "above"
    if below_ma200:
        return "below"
    return "inside"


def _update_trend_state(
    state: CoreRegimeState,
    row: Mapping[str, float],
    cfg: CoreRegimeConfig,
) -> None:
    """1축 구조적 추세(MA200 ± band, 2일 확인, 최소 체류) 및 MA60 조기 회복을 전이한다."""
    close_val = float(row["close"])
    ma60_val = float(row.get("ma60", math.nan))
    mom60_val = float(row.get("mom60", math.nan))
    hv_ratio = float(row["hv_ratio"])

    state.trend_stay_bars += 1
    if cfg.enable_fast_reclaim and not state.trend_is_bull:
        reclaim_ready = (
            math.isfinite(ma60_val)
            and math.isfinite(mom60_val)
            and close_val > ma60_val * (1.0 + cfg.reclaim_band)
            and mom60_val > 0.0
            and hv_ratio <= cfg.stress_hv_exit
        )
        state.reclaim_days = state.reclaim_days + 1 if reclaim_ready else 0
        if (
            state.reclaim_days >= cfg.reclaim_confirm_days
            and state.trend_stay_bars >= cfg.trend_min_stay
        ):
            state.confirmed_zone = "reclaimed"
            state.trend_is_bull = True
            state.pending_zone = None
            state.pending_days = 0
            state.reclaim_days = 0
            state.trend_stay_bars = 0
            return
    else:
        state.reclaim_days = 0

    zone = _trend_target_zone(state, row, cfg)
    if zone in (state.confirmed_zone, "inside"):
        state.pending_zone = None
        state.pending_days = 0
        return

    state.pending_days = state.pending_days + 1 if zone == state.pending_zone else 1
    state.pending_zone = zone

    if state.pending_days >= cfg.trend_confirm_days and state.trend_stay_bars >= cfg.trend_min_stay:
        state.confirmed_zone = zone
        state.trend_is_bull = zone == "above"
        state.pending_zone = None
        state.pending_days = 0
        state.reclaim_days = 0
        state.trend_stay_bars = 0


def _update_stress_state(
    state: CoreRegimeState,
    hv20_ann: float,
    hv_ratio: float,
    breadth_val: float | None,
    cfg: CoreRegimeConfig,
) -> None:
    """2축+3축 스트레스 상태(절대 변동성 하한 + 진입·해제 히스테리시스)를 전이한다."""
    breadth_bad = breadth_val is not None and breadth_val < cfg.stress_breadth_enter
    breadth_recovered = breadth_val is None or breadth_val >= cfg.stress_breadth_exit
    vol_stress = hv_ratio >= cfg.stress_hv_enter and hv20_ann >= cfg.stress_min_hv20

    if not state.stress_active:
        if vol_stress or breadth_bad:
            state.stress_active = True
            state.stress_stay_bars = 1
        return

    state.stress_stay_bars += 1
    if (
        state.stress_stay_bars >= cfg.stress_min_stay
        and hv_ratio <= cfg.stress_hv_exit
        and breadth_recovered
    ):
        state.stress_active = False
        state.stress_stay_bars = 0


def _policy_for_state(
    regime: EngineRegime,
    vol_scalar: float,
) -> tuple[float, bool, bool, float]:
    """레짐 상태별 ``(max_gross_exposure, allow_new_entry, allow_scale_in, forced_reduce_pct)``."""
    if regime == EngineRegime.NORMAL_TREND:
        return (vol_scalar, True, True, 0.0)
    if regime == EngineRegime.NORMAL_RANGE:
        return (0.80 * vol_scalar, True, True, 0.0)
    if regime == EngineRegime.STRESS:
        return (0.50 * vol_scalar, False, False, 0.0)
    if regime == EngineRegime.CRISIS:
        return (0.0, False, False, 1.0)
    return (0.0, False, False, 0.0)


def step_core_regime(
    asof: date,
    row: Mapping[str, float],
    prev_state: CoreRegimeState,
    cfg: CoreRegimeConfig = DEFAULT_CORE_REGIME_CONFIG,
    breadth_60: float | None = None,
) -> tuple[RegimeSnapshot, CoreRegimeState]:
    """단일 거래일 지표로 다음 레짐 스냅샷과 상태를 순수 함수 방식으로 계산한다."""
    next_state = CoreRegimeState(
        trend_is_bull=prev_state.trend_is_bull,
        confirmed_zone=prev_state.confirmed_zone,
        pending_zone=prev_state.pending_zone,
        pending_days=prev_state.pending_days,
        trend_stay_bars=prev_state.trend_stay_bars,
        reclaim_days=prev_state.reclaim_days,
        stress_active=prev_state.stress_active,
        stress_stay_bars=prev_state.stress_stay_bars,
    )
    breadth_opt = (
        float(breadth_60)
        if (breadth_60 is not None and math.isfinite(breadth_60))
        else None
    )

    core_keys = (
        "close",
        "ma200",
        "mom120",
        "daily_ret",
        "hv20_ann",
        "hv_ratio",
        "vol_scalar",
        "kaufman_er",
    )
    has_bad_metric = any(not math.isfinite(float(row.get(k, math.nan))) for k in core_keys)
    if has_bad_metric or float(row["close"]) <= 0.0:
        snap = RegimeSnapshot(
            asof=asof,
            state=EngineRegime.UNKNOWN,
            vol_scalar=0.0,
            max_gross_exposure=0.0,
            allow_new_entry=False,
            allow_scale_in=False,
            forced_reduce_pct=0.0,
            hv20_ann=float(row.get("hv20_ann", math.nan)),
            hv_ratio=float(row.get("hv_ratio", math.nan)),
            kaufman_er=float(row.get("kaufman_er", math.nan)),
            breadth_60=breadth_opt,
        )
        return snap, next_state

    daily_ret = float(row["daily_ret"])
    hv20_ann = float(row["hv20_ann"])
    hv_ratio = float(row["hv_ratio"])
    vol_scalar = float(row["vol_scalar"])
    kaufman_er = float(row["kaufman_er"])

    _update_trend_state(next_state, row, cfg)
    _update_stress_state(next_state, hv20_ann, hv_ratio, breadth_opt, cfg)

    if daily_ret <= -cfg.crisis_daily_drop:
        regime = EngineRegime.CRISIS
    elif not next_state.trend_is_bull:
        regime = EngineRegime.BEAR
    elif next_state.stress_active:
        regime = EngineRegime.STRESS
    elif kaufman_er >= cfg.trend_er_min and (
        breadth_opt is None or breadth_opt >= cfg.trend_breadth_min
    ):
        regime = EngineRegime.NORMAL_TREND
    else:
        regime = EngineRegime.NORMAL_RANGE

    max_exp, allow_entry, allow_scale, forced_reduce = _policy_for_state(regime, vol_scalar)
    snap = RegimeSnapshot(
        asof=asof,
        state=regime,
        vol_scalar=vol_scalar,
        max_gross_exposure=max_exp,
        allow_new_entry=allow_entry,
        allow_scale_in=allow_scale,
        forced_reduce_pct=forced_reduce,
        hv20_ann=hv20_ann,
        hv_ratio=hv_ratio,
        kaufman_er=kaufman_er,
        breadth_60=breadth_opt,
    )
    return snap, next_state


def evaluate_series(
    bench: pd.DataFrame,
    cfg: CoreRegimeConfig = DEFAULT_CORE_REGIME_CONFIG,
    breadth_60: pd.Series | None = None,
) -> list[RegimeSnapshot]:
    """전체 기준 지수 시계열에 대해 일별 레짐 스냅샷 목록을 인과적으로 생성한다."""
    features = compute_market_features(bench, cfg)
    aligned_breadth = (
        breadth_60.reindex(features.index).astype(float) if breadth_60 is not None else None
    )
    state = CoreRegimeState()
    snapshots: list[RegimeSnapshot] = []
    for idx_pos, ts in enumerate(features.index):
        row = features.iloc[idx_pos]
        b_val = float(aligned_breadth.iloc[idx_pos]) if aligned_breadth is not None else None
        snap, state = step_core_regime(
            pd.Timestamp(ts).date(),
            row.to_dict(),
            state,
            cfg=cfg,
            breadth_60=b_val,
        )
        snapshots.append(snap)
    return snapshots


def build_regime_exposure_map(
    bench: pd.DataFrame,
    cfg: CoreRegimeConfig = DEFAULT_CORE_REGIME_CONFIG,
    breadth_60: pd.Series | None = None,
) -> dict[date, float]:
    """``D``일 기준 ``max_gross_exposure`` 맵을 반환해 포트폴리오 백테스트에 바로 연결한다."""
    return {
        snap.asof: float(max(0.0, min(1.0, snap.max_gross_exposure)))
        for snap in evaluate_series(bench, cfg=cfg, breadth_60=breadth_60)
    }


_VALID_CONFIRMED_ZONES = frozenset({"above", "below", "inside", "reclaimed"})


def save_regime_state(
    state: CoreRegimeState,
    path: Path,
    *,
    asof: date | None = None,
) -> None:
    """``CoreRegimeState``를 임시 파일 교체로 원자적으로 JSON 저장한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    payload = {
        "asof": asof.isoformat() if asof is not None else None,
        "trend_is_bull": bool(state.trend_is_bull),
        "confirmed_zone": state.confirmed_zone,
        "pending_zone": state.pending_zone,
        "pending_days": int(state.pending_days),
        "trend_stay_bars": int(state.trend_stay_bars),
        "reclaim_days": int(state.reclaim_days),
        "stress_active": bool(state.stress_active),
        "stress_stay_bars": int(state.stress_stay_bars),
    }
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_regime_state(path: Path) -> tuple[CoreRegimeState, date | None]:
    """영속화된 ``CoreRegimeState``를 복원한다. 손상·비정상 스키마 시 ``ValueError`` 발생."""
    if not path.exists():
        return CoreRegimeState(), None
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("CoreRegimeState JSON must be an object")

    confirmed_zone = raw.get("confirmed_zone")
    pending_zone = raw.get("pending_zone")
    if confirmed_zone not in _VALID_CONFIRMED_ZONES:
        raise ValueError(f"invalid confirmed_zone: {confirmed_zone!r}")
    if pending_zone is not None and pending_zone not in _VALID_CONFIRMED_ZONES:
        raise ValueError(f"invalid pending_zone: {pending_zone!r}")

    bool_fields = ("trend_is_bull", "stress_active")
    for field_name in bool_fields:
        if not isinstance(raw.get(field_name), bool):
            raise ValueError(f"{field_name} must be a bool")

    int_fields = ("pending_days", "trend_stay_bars", "reclaim_days", "stress_stay_bars")
    for field_name in int_fields:
        val = raw.get(field_name)
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise ValueError(f"{field_name} must be a non-negative int")

    asof_raw = raw.get("asof")
    asof: date | None = None
    if asof_raw is not None:
        if not isinstance(asof_raw, str):
            raise ValueError("asof must be an ISO date string or null")
        asof = date.fromisoformat(asof_raw)

    state = CoreRegimeState(
        trend_is_bull=bool(raw["trend_is_bull"]),
        confirmed_zone=str(confirmed_zone),
        pending_zone=str(pending_zone) if pending_zone is not None else None,
        pending_days=int(raw["pending_days"]),
        trend_stay_bars=int(raw["trend_stay_bars"]),
        reclaim_days=int(raw["reclaim_days"]),
        stress_active=bool(raw["stress_active"]),
        stress_stay_bars=int(raw["stress_stay_bars"]),
    )
    return state, asof


def guard_stale_snapshot(
    snapshot: RegimeSnapshot | None,
    *,
    expected_date: date,
    max_lag_days: int = 3,
) -> RegimeSnapshot:
    """스냅샷 누락·지연(stale)·미래일(lookahead) 감지 시 ``UNKNOWN``으로 fail-closed 차단한다."""
    if max_lag_days < 0:
        raise ValueError(f"max_lag_days must be non-negative: {max_lag_days}")
    is_bad = (
        snapshot is None
        or snapshot.asof > expected_date
        or (expected_date - snapshot.asof).days > max_lag_days
    )
    if not is_bad and snapshot is not None:
        return snapshot
    return RegimeSnapshot(
        asof=expected_date,
        state=EngineRegime.UNKNOWN,
        vol_scalar=0.0,
        max_gross_exposure=0.0,
        allow_new_entry=False,
        allow_scale_in=False,
        forced_reduce_pct=0.0,
        hv20_ann=math.nan,
        hv_ratio=math.nan,
        kaufman_er=math.nan,
        breadth_60=None,
    )
