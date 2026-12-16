"""KIS 수급 기반 Tier 1~2 대형주·KRX ETF Step0 신호 및 PIT 정제 순수 함수.

원장 기록이나 수익률 튜닝 없이 인과적 신호 생성, DART 주식수 단위 이상치
제거, 수급 레짐·종목별 스윙 진입 판정만을 제공한다. 모든 계산은 ``D``일
이하 확정 데이터만 참조한다.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from src.collector.dart_qmj_pit import (
    PERIOD_ORDER,
    QmjPitRecord,
    ShareCountPitRecord,
    compute_pit_mcap_universe,
)

# IS 구간 경계(동결). OOS(2024+)는 Step0에서 절대 참조하지 않는다.
IS_START = date(2016, 4, 1)
IS_END = date(2023, 12, 31)
# MA60(60봉) + 눌림·반등 판정을 보장하는 최소 봉 위치.
WARMUP_BARS = 65
FLOW_WINDOW = 20
MA_LONG = 60
MA_SHORT = 5
PULLBACK_LAG = 4
ATR_PERIOD = 14
ADTV_WINDOW = 20
ADTV_FLOOR = 2_000_000_000.0
BREADTH_MIN = 0.50
STOCK_FLOW_POS_RATIO_MIN = 0.50
TIER1_SIZE = 50
TIER2_SIZE = 100
MAX_PLAUSIBLE_MCAP_KRW = 600e12
MCAP_JUMP_RATIO = 20.0
# 정기공시 최대 공백(11월 중순 → 익년 3월 말 ≈ 137일)을 포괄하는 신선도 상한.
QMJ_FRESH_DAYS = 150
DEBT_MAX_PCT = 200.0
CAPITAL = 50_000_000
TRACK_S_MAX_SLOTS = 4
TRACK_S_SLOT_CAPITAL = 12_500_000
PARTICIPATION_CAP = 0.01
MAX_HOLD_DAYS = 20
HORIZONS = (5, 10, 20)
ATR_MULTIPLE_TARGET = 2.5
MIN_NORMAL_CLOSE = 0.0


@dataclass(frozen=True, slots=True)
class FlowTierConfig:
    """Track E / Track S Step0 진입 판정 동결 파라미터."""

    warmup_bars: int = WARMUP_BARS
    flow_window: int = FLOW_WINDOW
    ma_long: int = MA_LONG
    ma_short: int = MA_SHORT
    pullback_lag: int = PULLBACK_LAG
    adtv_floor: float = ADTV_FLOOR
    breadth_min: float = BREADTH_MIN
    pos_ratio_min: float = STOCK_FLOW_POS_RATIO_MIN
    max_slots: int = TRACK_S_MAX_SLOTS


DEFAULT_STEP0_CONFIG = FlowTierConfig()


@dataclass(frozen=True, slots=True)
class StockCandidate:
    """특정 거래일 ``D``에 Track S 진입 조건을 통과한 개별주 후보."""

    code: str
    tier: int
    flow_sum_20: float
    close_d: float
    adtv20_d: float
    atr14_d: float


def sanitize_share_records_causal(
    share_records: Sequence[ShareCountPitRecord],
    unadjusted_prices: Mapping[str, Mapping[date, float]],
    *,
    max_mcap: float = MAX_PLAUSIBLE_MCAP_KRW,
    jump_ratio: float = MCAP_JUMP_RATIO,
) -> tuple[list[ShareCountPitRecord], int]:
    """DART 보통주 총수 레코드에서 단위 오류(천주/원 오기재) 이상치를 인과적으로 제거한다.

    실제 액면분할(예: ``005930`` 50:1)은 원주가(``unadjusted_prices``)가 같은 비율로
    낮아져 내재 시가총액이 연속이므로 보존하고, 시총이 ``jump_ratio``배 이상 급변하거나
    ``max_mcap``을 초과하는 비정상 공시만 제외한다.

    Args:
        share_records: DART 보통주 총수 PIT 레코드 목록.
        unadjusted_prices: 종목별 분기 스냅샷 원주가 매핑.
        max_mcap: 단일 종목 허용 시총 상한(원).
        jump_ratio: 직전 유효 시총 대비 비정상 급변 배수.

    Returns:
        ``(정제된 레코드 목록, 제외 건수)`` 튜플.
    """
    by_code: dict[str, list[ShareCountPitRecord]] = {}
    for rec in share_records:
        if rec.common_shares > 0.0 and math.isfinite(rec.common_shares):
            by_code.setdefault(rec.code, []).append(rec)

    cleaned: list[ShareCountPitRecord] = []
    dropped = 0
    for code, records in sorted(by_code.items()):
        records.sort(key=lambda r: (r.available_date, r.rcept_no))
        px_map = unadjusted_prices.get(code, {})
        last_valid_mcap: float | None = None
        for rec in records:
            eligible_dates = [
                dt for dt, px in px_map.items() if dt <= rec.available_date and px > 0.0
            ]
            mcap: float | None = None
            if eligible_dates:
                latest_dt = max(eligible_dates)
                mcap = float(px_map[latest_dt]) * float(rec.common_shares)

            if mcap is not None:
                too_large = mcap > max_mcap
                jumped = last_valid_mcap is not None and (
                    mcap / last_valid_mcap >= jump_ratio or last_valid_mcap / mcap >= jump_ratio
                )
                if too_large or jumped:
                    dropped += 1
                    continue
                last_valid_mcap = mcap
            cleaned.append(rec)
    return cleaned, dropped


def build_tier12_baskets(
    share_records: Sequence[ShareCountPitRecord],
    unadjusted_prices: Mapping[str, Mapping[date, float]],
    snap_dates: Sequence[date],
    *,
    tier1_size: int = TIER1_SIZE,
    tier2_size: int = TIER2_SIZE,
) -> tuple[dict[date, tuple[list[str], list[str]]], int]:
    """정제된 ``PIT_MCap`` 기준으로 스냅샷별 Tier 1(1~50)·Tier 2(51~100) 바스켓을 만든다."""
    cleaned, dropped = sanitize_share_records_causal(share_records, unadjusted_prices)
    snapshot = compute_pit_mcap_universe(cleaned, unadjusted_prices, snap_dates, top_n=tier2_size)
    baskets: dict[date, tuple[list[str], list[str]]] = {}
    for dt, codes in snapshot.top_n_universe.items():
        baskets[dt] = (list(codes[:tier1_size]), list(codes[tier1_size:tier2_size]))
    return baskets, dropped


def latest_snapshot_for_day(
    snap_dates_sorted: Sequence[date],
    day: date,
) -> date | None:
    """``day`` 이하 가장 최근 스냅샷 날짜를 반환한다(없으면 None)."""
    chosen: date | None = None
    for sday in snap_dates_sorted:
        if sday <= day:
            chosen = sday
        else:
            break
    return chosen


def compute_tradable(frame: pd.DataFrame) -> pd.Series:
    """거래가능 바 여부(``open > 0``, OHLC 유한, ``volume > 0``)를 반환한다."""
    ohlc = frame[["open", "high", "low", "close"]].astype(float).to_numpy(dtype=float)
    finite_ohlc = np.isfinite(ohlc).all(axis=1)
    opens = pd.to_numeric(frame["open"], errors="coerce").astype(float)
    vols = pd.to_numeric(frame["volume"], errors="coerce").astype(float)
    mask = (opens > 0.0) & pd.Series(finite_ohlc, index=frame.index, dtype=bool) & (vols > 0.0)
    return mask.fillna(False).astype(bool)


def compute_atr14(frame: pd.DataFrame, period: int = ATR_PERIOD) -> pd.Series:
    """단순 이동평균 기반 인과적 ATR14를 계산한다."""
    high = pd.to_numeric(frame["high"], errors="coerce").astype(float)
    low = pd.to_numeric(frame["low"], errors="coerce").astype(float)
    close = pd.to_numeric(frame["close"], errors="coerce").astype(float)
    prev_close = close.shift(1)
    tr = pd.concat(
        [(high - low).abs(), (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    return tr.rolling(period, min_periods=period).mean()


def compute_basket_flow_regime(
    flow_frames: Mapping[str, pd.DataFrame],
    baskets_by_day: Mapping[date, tuple[Sequence[str], Sequence[str]]],
    calendar: pd.DatetimeIndex,
    *,
    window: int = FLOW_WINDOW,
    breadth_min: float = BREADTH_MIN,
) -> pd.DataFrame:
    """Tier 1~2 대형주 바스켓의 일별 20일 누적 순매수 합계와 확산 비율(Breadth)을 산출한다.

    각 종목 수급은 미래 보간(``.bfill``) 없이 자체 거래일 기준 ``window``봉 롤링 합을
    구한 뒤 달력에 맞춘다. 해당 거래일에 수급이 없는 종목은 분모·합계에서 제외한다.
    """
    rolling_by_code: dict[str, pd.Series] = {}
    for code, fdf in flow_frames.items():
        if fdf.empty or "net_sum" not in fdf.columns:
            continue
        vals = pd.to_numeric(fdf["net_sum"], errors="coerce").astype(float)
        roll = vals.rolling(window, min_periods=window).sum()
        rolling_by_code[code] = roll.reindex(calendar)

    snap_dates = sorted(baskets_by_day)
    totals: list[float] = []
    breadths: list[float] = []
    avail_counts: list[int] = []
    basket_sizes: list[int] = []
    regime_flags: list[bool] = []

    for day in calendar:
        snap = latest_snapshot_for_day(snap_dates, day.date())
        if snap is None:
            totals.append(float("nan"))
            breadths.append(float("nan"))
            avail_counts.append(0)
            basket_sizes.append(0)
            regime_flags.append(False)
            continue
        tier1, tier2 = baskets_by_day[snap]
        members = [*tier1, *tier2]
        day_vals: list[float] = []
        for code in members:
            series = rolling_by_code.get(code)
            if series is None:
                continue
            val = float(series.loc[day])
            if math.isfinite(val):
                day_vals.append(val)
        n_avail = len(day_vals)
        if n_avail == 0:
            totals.append(float("nan"))
            breadths.append(float("nan"))
            avail_counts.append(0)
            basket_sizes.append(len(members))
            regime_flags.append(False)
            continue
        flow_total = float(sum(day_vals))
        breadth = sum(1 for v in day_vals if v > 0.0) / n_avail
        totals.append(flow_total)
        breadths.append(breadth)
        avail_counts.append(n_avail)
        basket_sizes.append(len(members))
        regime_flags.append(flow_total > 0.0 and breadth >= breadth_min)

    return pd.DataFrame(
        {
            "flow_total_20": totals,
            "flow_breadth_20": breadths,
            "n_avail": avail_counts,
            "n_basket": basket_sizes,
            "regime_ok": regime_flags,
        },
        index=calendar,
    )


def price_pullback_rebound_mask(
    frame: pd.DataFrame,
    cfg: FlowTierConfig = DEFAULT_STEP0_CONFIG,
) -> pd.Series:
    """가격 추세(`Close > MA60`) 중 단기 눌림(`Close[D-1] < Close[D-4]`) 후 반등 마스크."""
    close = pd.to_numeric(frame["close"], errors="coerce").astype(float)
    volume = pd.to_numeric(frame["volume"], errors="coerce").astype(float)
    ma_l = close.rolling(cfg.ma_long, min_periods=cfg.ma_long).mean()
    ma_s = close.rolling(cfg.ma_short, min_periods=cfg.ma_short).mean()
    adtv20 = (close * volume).rolling(ADTV_WINDOW, min_periods=ADTV_WINDOW).mean()
    tradable = compute_tradable(frame)
    warmup = pd.Series(np.arange(len(frame)) >= cfg.warmup_bars, index=frame.index, dtype=bool)

    mask = (
        warmup
        & tradable
        & (adtv20 >= cfg.adtv_floor)
        & (close > ma_l)
        & (close.shift(1) < close.shift(cfg.pullback_lag))
        & (close > close.shift(1))
        & (close > ma_s)
    )
    return mask.fillna(False).astype(bool)


def etf_flow_entry_bars(frame: pd.DataFrame, regime: pd.DataFrame) -> pd.Series:
    """Track E: Tier 1~2 수급 강세 레짐 AND ETF 가격 눌림 재개 진입 신호."""
    price_ok = price_pullback_rebound_mask(frame)
    regime_aligned = regime["regime_ok"].reindex(frame.index).fillna(False).astype(bool)
    return (price_ok & regime_aligned).astype(bool)


def index_qmj_by_code(records: Sequence[QmjPitRecord]) -> dict[str, list[QmjPitRecord]]:
    """종목별 QMJ PIT 레코드를 인과적 최신순(``CFS`` 우선) 비교 가능하도록 정렬한다."""
    grouped: dict[str, list[QmjPitRecord]] = {}
    for rec in records:
        grouped.setdefault(rec.code, []).append(rec)
    for rec_list in grouped.values():
        rec_list.sort(
            key=lambda r: (
                r.bsns_year,
                PERIOD_ORDER.get(r.reprt_code, 0),
                r.available_date,
                1 if r.fs_div == "CFS" else 0,
                r.rcept_no,
            )
        )
    return grouped


def qmj_health_ok(
    qmj_by_code: Mapping[str, Sequence[QmjPitRecord]],
    code: str,
    day: date,
    *,
    fresh_days: int = QMJ_FRESH_DAYS,
    debt_max: float = DEBT_MAX_PCT,
) -> bool:
    """``day`` 기준 최신 가용 QMJ 공시의 신선도·영업이익 흑자·부채비율을 판정한다."""
    recs = qmj_by_code.get(code)
    if not recs:
        return False
    eligible = [rec for rec in recs if rec.available_date <= day]
    if not eligible:
        return False
    latest = eligible[-1]
    if (day - latest.available_date).days > fresh_days:
        return False
    op = latest.operating_income
    debt = latest.debt_ratio
    if op is None or not math.isfinite(op) or op <= 0.0:
        return False
    return debt is not None and math.isfinite(debt) and 0.0 <= debt <= debt_max


@dataclass(frozen=True, slots=True)
class _StockSignalPanels:
    """종목별 마스크·수급·ATR·ADTV 사전 계산 패널."""

    mask: dict[str, pd.Series]
    flow20: dict[str, pd.Series]
    atr14: dict[str, pd.Series]
    adtv20: dict[str, pd.Series]


def _build_stock_panels(
    stock_frames: Mapping[str, pd.DataFrame],
    flow_frames: Mapping[str, pd.DataFrame],
    universe_codes: Sequence[str],
    cfg: FlowTierConfig,
) -> _StockSignalPanels:
    """유니버스 종목별 인과적 가격+수급 신호 및 지표 패널을 생성한다."""
    masks: dict[str, pd.Series] = {}
    flows20: dict[str, pd.Series] = {}
    atrs14: dict[str, pd.Series] = {}
    adtvs20: dict[str, pd.Series] = {}
    for code in universe_codes:
        frame = stock_frames[code]
        fdf = flow_frames.get(code)
        if fdf is None or fdf.empty or "net_sum" not in fdf.columns:
            continue
        p_mask = price_pullback_rebound_mask(frame, cfg)
        f_vals = pd.to_numeric(fdf["net_sum"], errors="coerce").astype(float)
        f_sum = f_vals.rolling(cfg.flow_window, min_periods=cfg.flow_window).sum()
        f_pos_ratio = (
            (f_vals > 0.0)
            .astype(float)
            .rolling(cfg.flow_window, min_periods=cfg.flow_window)
            .mean()
        )
        f_ok = (
            ((f_sum > 0.0) & (f_pos_ratio >= cfg.pos_ratio_min)).reindex(frame.index).fillna(False)
        )
        masks[code] = (p_mask & f_ok).astype(bool)
        flows20[code] = f_sum.reindex(frame.index)
        atrs14[code] = compute_atr14(frame)
        close = pd.to_numeric(frame["close"], errors="coerce").astype(float)
        vol = pd.to_numeric(frame["volume"], errors="coerce").astype(float)
        adtvs20[code] = (close * vol).rolling(ADTV_WINDOW, min_periods=ADTV_WINDOW).mean()
    return _StockSignalPanels(mask=masks, flow20=flows20, atr14=atrs14, adtv20=adtvs20)


def compute_stock_entry_candidates(  # noqa: PLR0913
    stock_frames: Mapping[str, pd.DataFrame],
    flow_frames: Mapping[str, pd.DataFrame],
    baskets_by_day: Mapping[date, tuple[Sequence[str], Sequence[str]]],
    qmj_by_code: Mapping[str, Sequence[QmjPitRecord]],
    calendar: pd.DatetimeIndex,
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
    cfg: FlowTierConfig = DEFAULT_STEP0_CONFIG,
) -> tuple[dict[pd.Timestamp, list[StockCandidate]], dict[str, int]]:
    """Track S: Tier 1~2 개별주 전체 결합 진입 후보를 일자별 우선순위 정렬로 산출한다."""
    universe_codes = sorted(
        {code for t1, t2 in baskets_by_day.values() for code in (*t1, *t2) if code in stock_frames}
    )
    panels = _build_stock_panels(stock_frames, flow_frames, universe_codes, cfg)
    snap_dates = sorted(baskets_by_day)
    by_day: dict[pd.Timestamp, list[StockCandidate]] = {}
    counts: dict[str, int] = {"raw_candidates": 0, "capped_candidates": 0, "qmj_rejected": 0}

    for day in calendar[(calendar >= start) & (calendar <= end)]:
        snap = latest_snapshot_for_day(snap_dates, day.date())
        if snap is None:
            continue
        tier1, tier2 = baskets_by_day[snap]
        passed: list[StockCandidate] = []
        for code, tier in [*((c, 1) for c in tier1), *((c, 2) for c in tier2)]:
            mask = panels.mask.get(code)
            if mask is None or day not in mask.index or not bool(mask.loc[day]):
                continue
            if not qmj_health_ok(qmj_by_code, code, day.date()):
                counts["qmj_rejected"] += 1
                continue
            vals = (
                float(panels.flow20[code].loc[day]),
                float(panels.atr14[code].loc[day]),
                float(panels.adtv20[code].loc[day]),
                float(stock_frames[code].loc[day, "close"]),
            )
            if not all(math.isfinite(v) and v > 0.0 for v in vals):
                continue
            flow20, atr14, adtv20, close_d = vals
            passed.append(StockCandidate(code, tier, flow20, close_d, adtv20, atr14))
        if passed:
            counts["raw_candidates"] += len(passed)
            passed.sort(key=lambda item: (item.tier, -item.flow_sum_20, item.code))
            selected = passed[: cfg.max_slots]
            counts["capped_candidates"] += len(selected)
            by_day[day] = selected
    return by_day, counts


def atr_multiple_horizon_diag(
    frames: Mapping[str, pd.DataFrame],
    entries: Sequence[tuple[pd.Timestamp, str]],
    horizons: Sequence[int] = HORIZONS,
) -> dict[int, dict[str, Any]]:
    """진입 신호의 고정 보유기간 총수익률 및 ``ATR14[D]`` 배수 분포를 산출한다(진단 전용)."""
    atr_map = {code: compute_atr14(df) for code, df in frames.items()}
    ret_bucket: dict[int, list[float]] = {int(h): [] for h in horizons}
    atr_bucket: dict[int, list[float]] = {int(h): [] for h in horizons}

    for day, code in entries:
        df = frames.get(code)
        atr_s = atr_map.get(code)
        if df is None or atr_s is None or day not in df.index:
            continue
        pos = int(df.index.get_loc(day))
        if pos + 1 >= len(df):
            continue
        entry_px = float(df["open"].iloc[pos + 1])
        atr_d = float(atr_s.iloc[pos])
        if (
            not math.isfinite(entry_px)
            or entry_px <= 0.0
            or not math.isfinite(atr_d)
            or atr_d <= 0.0
        ):
            continue
        for h in horizons:
            j = pos + 1 + int(h)
            if j >= len(df):
                continue
            exit_px = float(df["close"].iloc[j])
            if math.isfinite(exit_px) and exit_px > 0.0:
                ret_bucket[int(h)].append(exit_px / entry_px - 1.0)
                atr_bucket[int(h)].append((exit_px - entry_px) / atr_d)

    out: dict[int, dict[str, Any]] = {}
    for h in horizons:
        rets = ret_bucket[int(h)]
        atrs = atr_bucket[int(h)]
        out[int(h)] = {
            "n": len(rets),
            "ret_mean": float(np.mean(rets)) if rets else float("nan"),
            "ret_median": float(np.median(rets)) if rets else float("nan"),
            "atr_mean": float(np.mean(atrs)) if atrs else float("nan"),
            "atr_median": float(np.median(atrs)) if atrs else float("nan"),
            "pct_ge_2_5atr": (
                sum(1 for a in atrs if a >= ATR_MULTIPLE_TARGET) / len(atrs)
                if atrs
                else float("nan")
            ),
        }
    return out
