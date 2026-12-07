"""H-006 PIT 시가총액·재무 안전망 + 60일 수급·저변동 복합 알파 패널 빌더."""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from statistics import NormalDist

import numpy as np
import pandas as pd

from src.collector.dart_qmj_pit import (
    DEFAULT_FLOW_UNIT_SCALE,
    PERIOD_ORDER,
    QmjPitRecord,
    ShareCountPitRecord,
    compute_pit_mcap_universe,
    load_qmj_pit_records,
    resolve_quarterly_rebalance_dates,
)
from src.collector.investor_flow import normalize_datetime_frame_index

DEFAULT_REBALANCE_MONTH_DAYS: tuple[str, ...] = ("04-01", "05-16", "08-16", "11-16")
DEFAULT_PIT_MCAP_TOP_N = 150
DEFAULT_MIN_ADTV20 = 2_000_000_000.0
DEFAULT_MAX_DEBT_RATIO = 200.0
DEFAULT_FRESHNESS_TRADING_DAYS = 65
DEFAULT_FLOW_WINDOW = 60
DEFAULT_MIN_FLOW_CONSISTENCY = 0.50
DEFAULT_WINSOR_LIMITS: tuple[float, float] = (0.01, 0.99)

_ADTV20_WINDOW = 20
_MIN_VOL_RETURNS = 2
_MIN_CROSS_SECTION_SIZE = 2
_HALF_WEIGHT = 0.5
_QUARTERLY_REPRT_CODES: frozenset[str] = frozenset({"11013", "11012", "11014"})

__all__ = [
    "DEFAULT_FLOW_UNIT_SCALE",
    "DEFAULT_FLOW_WINDOW",
    "DEFAULT_FRESHNESS_TRADING_DAYS",
    "DEFAULT_MAX_DEBT_RATIO",
    "DEFAULT_MIN_ADTV20",
    "DEFAULT_MIN_FLOW_CONSISTENCY",
    "DEFAULT_PIT_MCAP_TOP_N",
    "DEFAULT_REBALANCE_MONTH_DAYS",
    "DEFAULT_WINSOR_LIMITS",
    "PERIOD_ORDER",
    "H006PreparedPanels",
    "QmjPitRecord",
    "ShareCountPitRecord",
    "build_h006_panels",
    "compute_flow_lowvol_scores",
    "compute_pit_mcap_universe",
    "load_qmj_pit_records",
    "normalize_datetime_frame_index",
    "resolve_quarterly_rebalance_dates",
]


@dataclass(frozen=True, slots=True)
class H006PreparedPanels:
    """H-006 검증·백테스트에 전달할 유니버스·알파 스코어 패널 묶음."""

    pit_mcap_universe: dict[date, list[str]]
    investable_universe: dict[date, list[str]]
    long_eligible_universe: dict[date, list[str]]
    ic_score_panel: pd.DataFrame
    long_score_panel: pd.DataFrame
    mcap_coverage: float
    flow_coverage: float


@dataclass(frozen=True, slots=True)
class _H006StockCache:
    """단일 종목의 정규화 가격·유동성·60일 변동성·수급 시계열 사전 캐시."""

    price_dates: pd.DatetimeIndex
    bar_dates: frozenset[date]
    clean_window: dict[date, bool]
    adtv20: dict[date, float]
    adtv60: dict[date, float]
    vol60: dict[date, float]
    valid_close_dates: frozenset[date]
    flow_net_by_ts: dict[pd.Timestamp, float]


@dataclass(frozen=True, slots=True)
class _H006DayContext:
    """단일 리밸런싱 기준일 필터링·스코어링에 필요한 파라미터 묶음."""

    freshness_cal: Sequence[date]
    indexed_recs: Mapping[str, Sequence[QmjPitRecord]]
    stock_cache_map: Mapping[str, _H006StockCache]
    min_adtv20: float
    max_debt_ratio: float
    freshness_trading_days: int
    flow_window: int
    min_flow_consistency: float
    flow_unit_scale: float
    winsor_limits: tuple[float, float]


@dataclass(frozen=True, slots=True)
class _H006DayResult:
    """단일 리밸런싱 기준일의 수급 커버리지 및 IC/Long 스코어 산출 결과."""

    flow_cov_ratio: float | None
    investable_codes: list[str]
    long_codes: list[str]
    alpha_scores: dict[str, float]


def _rank_z_score(
    values_by_code: Mapping[str, float],
    winsor_limits: tuple[float, float],
) -> dict[str, float]:
    """단일 지표의 횡단면 윈저라이징 후 평균순위 표준정규 Rank Z-Score를 계산한다."""
    n = len(values_by_code)
    if n == 0:
        return {}
    if n < _MIN_CROSS_SECTION_SIZE:
        return dict.fromkeys(values_by_code, 0.0)

    series = pd.Series(values_by_code, dtype=float)
    low_q, high_q = winsor_limits
    clipped = series.clip(
        lower=float(series.quantile(low_q)),
        upper=float(series.quantile(high_q)),
    )
    ranks = clipped.rank(method="average")
    norm = NormalDist()
    z_raw = np.array([norm.inv_cdf(float(r) / (n + 1.0)) for r in ranks], dtype=float)
    std = float(np.std(z_raw, ddof=0))
    if not math.isfinite(std) or std <= 0.0:
        return {str(code): 0.0 for code in series.index}
    mean = float(np.mean(z_raw))
    z_norm = (z_raw - mean) / std
    return {str(code): float(val) for code, val in zip(series.index, z_norm, strict=True)}


def compute_flow_lowvol_scores(
    raw_metrics: Mapping[str, tuple[float, float]],
    *,
    winsor_limits: tuple[float, float] = DEFAULT_WINSOR_LIMITS,
) -> dict[str, float]:
    """``(flow_accum60, low_vol60)`` 2차원 Rank Z-Score 동일가중 복합 알파를 계산한다."""
    flow_vals: dict[str, float] = {}
    lowvol_vals: dict[str, float] = {}
    for code in sorted(raw_metrics):
        flow_raw, lowvol_raw = raw_metrics[code]
        flow_val = float(flow_raw)
        lowvol_val = float(lowvol_raw)
        if math.isfinite(flow_val) and math.isfinite(lowvol_val):
            flow_vals[code] = flow_val
            lowvol_vals[code] = lowvol_val

    if not flow_vals:
        return {}

    z_flow = _rank_z_score(flow_vals, winsor_limits)
    z_lowvol = _rank_z_score(lowvol_vals, winsor_limits)
    return {code: _HALF_WEIGHT * z_flow[code] + _HALF_WEIGHT * z_lowvol[code] for code in flow_vals}


def _extract_flow_map(flow: pd.DataFrame | None) -> dict[pd.Timestamp, float]:
    """수급 프레임에서 일자별 유한 합산 순매수 대금 맵을 추출한다."""
    if flow is None or flow.empty:
        return {}
    norm = normalize_datetime_frame_index(flow)
    if norm.empty:
        return {}
    cols = set(norm.columns)
    if {"foreign_net", "inst_net"} <= cols:
        raw = pd.to_numeric(norm["foreign_net"], errors="coerce") + pd.to_numeric(
            norm["inst_net"], errors="coerce"
        )
    elif "net_sum" in cols:
        raw = pd.to_numeric(norm["net_sum"], errors="coerce")
    else:
        return {}

    vals = pd.to_numeric(raw, errors="coerce").astype(float).to_numpy(dtype=float)
    return {
        pd.Timestamp(ts): float(val)
        for ts, val in zip(norm.index, vals, strict=True)
        if math.isfinite(float(val))
    }


def _build_stock_cache_map(
    prices: Mapping[str, pd.DataFrame],
    flows: Mapping[str, pd.DataFrame],
    *,
    flow_window: int,
) -> dict[str, _H006StockCache]:
    """가격·수급 프레임을 종목별 1회 정규화해 유동성·변동성·수급 사전 캐시를 만든다."""
    if flow_window < 1:
        raise ValueError(f"flow_window must be >= 1, got {flow_window}")
    ret_window = flow_window - 1
    out: dict[str, _H006StockCache] = {}
    for code, frame in prices.items():
        if frame.empty:
            continue
        norm = normalize_datetime_frame_index(frame)
        if not {"open", "close", "volume"} <= set(norm.columns):
            continue
        opens = pd.to_numeric(norm["open"], errors="coerce").astype(float)
        closes = pd.to_numeric(norm["close"], errors="coerce").astype(float)
        vols = pd.to_numeric(norm["volume"], errors="coerce").astype(float)

        valid_bar = (
            np.isfinite(opens)
            & np.isfinite(closes)
            & np.isfinite(vols)
            & (opens > 0.0)
            & (closes > 0.0)
            & (vols >= 0.0)
        )
        clean_s = valid_bar.rolling(flow_window, min_periods=flow_window).sum() >= flow_window
        adtv20_s = (closes * vols).rolling(_ADTV20_WINDOW, min_periods=_ADTV20_WINDOW).mean()
        adtv60_s = (closes * vols).rolling(flow_window, min_periods=flow_window).mean()

        bar_dates = frozenset(pd.Timestamp(ts).date() for ts in norm.index)
        clean_map = {
            pd.Timestamp(ts).date(): bool(val)
            for ts, val in zip(norm.index, clean_s.to_numpy(dtype=bool), strict=True)
        }
        adtv20_map = {
            pd.Timestamp(ts).date(): float(val)
            for ts, val in zip(norm.index, adtv20_s.to_numpy(dtype=float), strict=True)
            if math.isfinite(float(val))
        }
        adtv60_map = {
            pd.Timestamp(ts).date(): float(val)
            for ts, val in zip(norm.index, adtv60_s.to_numpy(dtype=float), strict=True)
            if math.isfinite(float(val))
        }

        valid_closes = closes.where(np.isfinite(closes) & (closes > 0.0))
        valid_close_dates = frozenset(
            pd.Timestamp(ts).date()
            for ts, val in zip(norm.index, valid_closes.to_numpy(dtype=float), strict=True)
            if math.isfinite(float(val))
        )

        vol60_map: dict[date, float] = {}
        if ret_window >= _MIN_VOL_RETURNS:
            daily_ret = valid_closes.pct_change(fill_method=None)
            vol_s = daily_ret.rolling(ret_window, min_periods=ret_window).std(ddof=1)
            vol60_map = {
                pd.Timestamp(ts).date(): float(val)
                for ts, val in zip(norm.index, vol_s.to_numpy(dtype=float), strict=True)
                if math.isfinite(float(val))
            }

        out[code] = _H006StockCache(
            price_dates=pd.DatetimeIndex(norm.index),
            bar_dates=bar_dates,
            clean_window=clean_map,
            adtv20=adtv20_map,
            adtv60=adtv60_map,
            vol60=vol60_map,
            valid_close_dates=valid_close_dates,
            flow_net_by_ts=_extract_flow_map(flows.get(code)),
        )
    return out


def _qmj_sort_key(rec: QmjPitRecord) -> tuple[int, int, date, int, str]:
    """정기공시 레코드의 기간·공시일·CFS 우선·접수번호 오름차순 정렬 키를 반환한다."""
    return (
        rec.bsns_year,
        PERIOD_ORDER.get(rec.reprt_code, 0),
        rec.available_date,
        1 if rec.fs_div == "CFS" else 0,
        rec.rcept_no,
    )


def _index_qmj_records_by_code(records: Sequence[QmjPitRecord]) -> dict[str, list[QmjPitRecord]]:
    """종목별 ``QmjPitRecord``를 우선순위 오름차순으로 정렬해 인덱싱한다."""
    grouped: dict[str, list[QmjPitRecord]] = {}
    for rec in records:
        grouped.setdefault(rec.code, []).append(rec)
    for rec_list in grouped.values():
        rec_list.sort(key=_qmj_sort_key)
    return grouped


def _is_filing_fresh(
    available_date: date,
    signal_day: date,
    sorted_calendar: Sequence[date],
    max_trading_days: int,
) -> bool:
    """공시일이 기준일 이하이고 경과 시장 거래일 수가 허용치 이내인지 판정한다."""
    if available_date > signal_day:
        return False
    if sorted_calendar:
        if available_date < sorted_calendar[0]:
            end_cal = min(signal_day, sorted_calendar[0])
            pre_days = int(np.busday_count(available_date.isoformat(), end_cal.isoformat()))
            in_cal = (
                max(0, bisect_right(sorted_calendar, signal_day) - 1)
                if signal_day >= sorted_calendar[0]
                else 0
            )
            elapsed = pre_days + in_cal
        else:
            elapsed = bisect_right(sorted_calendar, signal_day) - bisect_right(
                sorted_calendar, available_date
            )
    else:
        elapsed = (signal_day - available_date).days
    return 0 <= elapsed <= max_trading_days


def _resolve_ttm_operating_income(
    latest: QmjPitRecord,
    same_fs_records: Sequence[QmjPitRecord],
) -> float | None:
    """동일 ``fs_div`` 기준 12개월 TTM 영업이익을 산출하며 산정 불가 시 None을 반환한다."""
    if latest.reprt_code == "11011":
        val = latest.operating_income
        return float(val) if val is not None and math.isfinite(val) else None
    if latest.reprt_code not in _QUARTERLY_REPRT_CODES:
        return None

    fy_prev: QmjPitRecord | None = None
    for rec in reversed(same_fs_records):
        if rec.bsns_year == latest.bsns_year - 1 and rec.reprt_code == "11011":
            fy_prev = rec
            break
    fy_val = fy_prev.operating_income if fy_prev is not None else None

    if latest.reprt_code == "11013":
        ytd_cur = (
            latest.operating_income_add
            if latest.operating_income_add is not None
            else latest.operating_income
        )
        ytd_prev = (
            latest.operating_income_prev_add
            if latest.operating_income_prev_add is not None
            else latest.operating_income_prev
        )
    else:
        ytd_cur = latest.operating_income_add
        ytd_prev = latest.operating_income_prev_add

    if fy_val is None or ytd_cur is None or ytd_prev is None:
        return None
    if not (math.isfinite(fy_val) and math.isfinite(ytd_cur) and math.isfinite(ytd_prev)):
        return None
    ttm = float(fy_val + ytd_cur - ytd_prev)
    return ttm if math.isfinite(ttm) else None


def _passes_financial_safety_net(
    code_records: Sequence[QmjPitRecord],
    signal_day: date,
    *,
    sorted_calendar: Sequence[date],
    max_debt_ratio: float,
    freshness_trading_days: int,
) -> bool:
    """인과 공시 신선도·자본총계·부채비율·TTM 영업이익 흑자 안전망을 검증한다."""
    latest: QmjPitRecord | None = None
    for rec in reversed(code_records):
        if rec.available_date <= signal_day:
            latest = rec
            break

    if (
        latest is None
        or not _is_filing_fresh(
            latest.available_date, signal_day, sorted_calendar, freshness_trading_days
        )
        or latest.equity is None
        or not math.isfinite(latest.equity)
        or latest.equity <= 0.0
        or latest.debt_ratio is None
        or not math.isfinite(latest.debt_ratio)
        or not (0.0 <= latest.debt_ratio <= max_debt_ratio)
    ):
        return False

    same_fs_records = [
        rec
        for rec in code_records
        if rec.fs_div == latest.fs_div and rec.available_date <= signal_day
    ]
    oi_ttm = _resolve_ttm_operating_income(latest, same_fs_records)
    return oi_ttm is not None and oi_ttm > 0.0


def _has_contiguous_market_bars(
    stock_cache: _H006StockCache,
    day: date,
    market_cal: Sequence[date],
    window: int,
) -> bool:
    """기준일 포함 직전 ``window`` 시장 거래일에 결측 없이 연속 정상 봉이 존재하는지 판정한다."""
    if not stock_cache.clean_window.get(day, False):
        return False
    m_pos = bisect_right(market_cal, day)
    if m_pos < window or market_cal[m_pos - 1] != day:
        return False
    s_pos = int(stock_cache.price_dates.searchsorted(pd.Timestamp(day), side="right"))
    if s_pos < window:
        return False
    actual = [pd.Timestamp(ts).date() for ts in stock_cache.price_dates[s_pos - window : s_pos]]
    return actual == list(market_cal[m_pos - window : m_pos])


def _is_liquid_stock(
    stock_cache: _H006StockCache,
    day: date,
    freshness_cal: Sequence[date],
    *,
    flow_window: int,
    min_adtv20: float,
) -> bool:
    """연속거래·ADTV20·ADTV60·양수 변동성 조건 충족 여부를 판정한다."""
    if not _has_contiguous_market_bars(stock_cache, day, freshness_cal, flow_window):
        return False
    adtv20_val = stock_cache.adtv20.get(day)
    adtv60_val = stock_cache.adtv60.get(day)
    vol60_val = stock_cache.vol60.get(day)
    return (
        adtv20_val is not None
        and math.isfinite(adtv20_val)
        and adtv20_val >= min_adtv20
        and adtv60_val is not None
        and math.isfinite(adtv60_val)
        and adtv60_val > 0.0
        and vol60_val is not None
        and math.isfinite(vol60_val)
        and vol60_val > 0.0
    )


def _trailing_market_flow_vals(
    stock_cache: _H006StockCache,
    day: date,
    market_cal: Sequence[date],
    flow_window: int,
) -> list[float] | None:
    """기준일 포함 직전 ``flow_window`` 시장 거래일 수급 시퀀스를 추출한다(1일 결측 시 None)."""
    m_pos = bisect_right(market_cal, day)
    if m_pos < flow_window or market_cal[m_pos - 1] != day:
        return None
    vals: list[float] = []
    for bar_day in market_cal[m_pos - flow_window : m_pos]:
        val = stock_cache.flow_net_by_ts.get(pd.Timestamp(bar_day))
        if val is None or not math.isfinite(val):
            return None
        vals.append(val)
    return vals


def _evaluate_rebalance_day(
    day: date,
    top_codes: Sequence[str],
    ctx: _H006DayContext,
) -> _H006DayResult:
    """단일 리밸런싱 기준일의 수급 커버리지, 적격 피처, 복합 알파 및 매집 게이트를 평가한다."""
    flow_cov_ratio: float | None = None
    if top_codes:
        covered = sum(
            1
            for code in top_codes
            if (sc := ctx.stock_cache_map.get(code)) is not None
            and _trailing_market_flow_vals(sc, day, ctx.freshness_cal, ctx.flow_window) is not None
        )
        flow_cov_ratio = covered / len(top_codes)

    raw_metrics: dict[str, tuple[float, float]] = {}
    net_flow_raw_by_code: dict[str, float] = {}
    consistency_by_code: dict[str, float] = {}

    for code in sorted(top_codes):
        sc = ctx.stock_cache_map.get(code)
        if sc is None or not _is_liquid_stock(
            sc,
            day,
            ctx.freshness_cal,
            flow_window=ctx.flow_window,
            min_adtv20=ctx.min_adtv20,
        ):
            continue
        rec_list = ctx.indexed_recs.get(code)
        if not rec_list or not _passes_financial_safety_net(
            rec_list,
            day,
            sorted_calendar=ctx.freshness_cal,
            max_debt_ratio=ctx.max_debt_ratio,
            freshness_trading_days=ctx.freshness_trading_days,
        ):
            continue
        vals = _trailing_market_flow_vals(sc, day, ctx.freshness_cal, ctx.flow_window)
        if vals is None:
            continue

        net_flow_raw = sum(vals)
        consistency = sum(1 for val in vals if val > 0.0) / float(ctx.flow_window)
        adtv60 = sc.adtv60[day]
        flow_intensity60 = (net_flow_raw * ctx.flow_unit_scale) / adtv60
        flow_accum60 = flow_intensity60 * consistency
        low_vol60 = -sc.vol60[day]
        if not (math.isfinite(flow_accum60) and math.isfinite(low_vol60)):
            continue

        raw_metrics[code] = (flow_accum60, low_vol60)
        net_flow_raw_by_code[code] = net_flow_raw
        consistency_by_code[code] = consistency

    alpha_scores = compute_flow_lowvol_scores(raw_metrics, winsor_limits=ctx.winsor_limits)
    investable_codes = sorted(alpha_scores)
    long_codes = sorted(
        code
        for code in investable_codes
        if net_flow_raw_by_code[code] > 0.0
        and consistency_by_code[code] >= ctx.min_flow_consistency
    )
    return _H006DayResult(
        flow_cov_ratio=flow_cov_ratio,
        investable_codes=investable_codes,
        long_codes=long_codes,
        alpha_scores=alpha_scores,
    )


def build_h006_panels(  # noqa: PLR0913 — H-006 사전 등록 피처·유니버스 파라미터 계약
    *,
    prices: Mapping[str, pd.DataFrame],
    unadjusted_prices: Mapping[str, Mapping[date, float]],
    days: Sequence[date],
    rebalance_days: Sequence[date],
    qmj_records: Sequence[QmjPitRecord],
    share_records: Sequence[ShareCountPitRecord],
    flows: Mapping[str, pd.DataFrame],
    pit_mcap_top_n: int = DEFAULT_PIT_MCAP_TOP_N,
    min_adtv20: float = DEFAULT_MIN_ADTV20,
    max_debt_ratio: float = DEFAULT_MAX_DEBT_RATIO,
    freshness_trading_days: int = DEFAULT_FRESHNESS_TRADING_DAYS,
    flow_window: int = DEFAULT_FLOW_WINDOW,
    min_flow_consistency: float = DEFAULT_MIN_FLOW_CONSISTENCY,
    flow_unit_scale: float = DEFAULT_FLOW_UNIT_SCALE,
    winsor_limits: tuple[float, float] = DEFAULT_WINSOR_LIMITS,
) -> H006PreparedPanels:
    """PIT 시가총액 상위 N·재무 안전망·60일 수급/저변동 복합 알파 패널을 생성한다."""
    sorted_cal = sorted(set(days))
    sorted_rebal = sorted(set(rebalance_days))

    indexed_recs = _index_qmj_records_by_code(qmj_records)
    stock_cache_map = _build_stock_cache_map(prices, flows, flow_window=flow_window)

    end_bound = sorted_cal[-1] if sorted_cal else (sorted_rebal[-1] if sorted_rebal else None)
    cal_dates = set(sorted_cal)
    for sc in stock_cache_map.values():
        cal_dates.update(sc.bar_dates)
    freshness_cal = sorted(d for d in cal_dates if end_bound is None or d <= end_bound)

    active_codes_by_day: dict[date, set[str]] = {
        day: {code for code, sc in stock_cache_map.items() if day in sc.valid_close_dates}
        for day in sorted_rebal
    }
    mcap_snap = compute_pit_mcap_universe(
        share_records,
        unadjusted_prices,
        sorted_rebal,
        top_n=pit_mcap_top_n,
        valid_codes=frozenset(stock_cache_map),
        active_codes_by_day=active_codes_by_day,
    )

    ctx = _H006DayContext(
        freshness_cal=freshness_cal,
        indexed_recs=indexed_recs,
        stock_cache_map=stock_cache_map,
        min_adtv20=min_adtv20,
        max_debt_ratio=max_debt_ratio,
        freshness_trading_days=freshness_trading_days,
        flow_window=flow_window,
        min_flow_consistency=min_flow_consistency,
        flow_unit_scale=flow_unit_scale,
        winsor_limits=winsor_limits,
    )

    investable_uni: dict[date, list[str]] = {}
    long_uni: dict[date, list[str]] = {}
    daily_cov_ratios: list[float] = []
    day_results: dict[date, _H006DayResult] = {}
    all_investable_codes: set[str] = set()

    for day in sorted_rebal:
        top_codes = mcap_snap.top_n_universe.get(day, [])
        res = _evaluate_rebalance_day(day, top_codes, ctx)
        if res.flow_cov_ratio is not None:
            daily_cov_ratios.append(res.flow_cov_ratio)
        investable_uni[day] = res.investable_codes
        long_uni[day] = res.long_codes
        day_results[day] = res
        all_investable_codes.update(res.investable_codes)

    panel_index = pd.DatetimeIndex([pd.Timestamp(d) for d in sorted_rebal])
    sorted_cols = sorted(all_investable_codes)
    ic_panel = pd.DataFrame(float("nan"), index=panel_index, columns=sorted_cols, dtype=float)
    long_panel = pd.DataFrame(float("nan"), index=panel_index, columns=sorted_cols, dtype=float)
    for day in sorted_rebal:
        ts = pd.Timestamp(day)
        res = day_results[day]
        for code in res.investable_codes:
            ic_panel.loc[ts, code] = res.alpha_scores[code]
        for code in res.long_codes:
            long_panel.loc[ts, code] = res.alpha_scores[code]

    flow_cov = sum(daily_cov_ratios) / len(daily_cov_ratios) if daily_cov_ratios else 0.0
    return H006PreparedPanels(
        pit_mcap_universe=mcap_snap.top_n_universe,
        investable_universe=investable_uni,
        long_eligible_universe=long_uni,
        ic_score_panel=ic_panel,
        long_score_panel=long_panel,
        mcap_coverage=mcap_snap.coverage,
        flow_coverage=flow_cov,
    )
