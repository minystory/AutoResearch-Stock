"""0-Trial Step0 진단: 기계적 우상향 우량주 3계층 전략.

유니버스 -> 우량·우상향 필터 -> 횡단면 랭킹 순으로 검증한다.
읽기 전용 / IS 전용 (2016-04-01 ~ 2023-12-31) / OOS 2024+ 파일 미접근 / 외부 API 0건.
experiment_ledger.jsonl 절대 무변경 (0-trial), 실전 경계 0줄 변경.
"""

# ruff: noqa: T201, PLR0912, PLR0913, PLR0915, PLR2004

from __future__ import annotations

import json
import math
import pathlib
import pickle
import sys
from collections import defaultdict
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
_ENGINE_SRC = _REPO_ROOT / "trading_engine" / "src"
for _p in (str(_REPO_ROOT), str(_ENGINE_SRC)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from src.collector.dart_qmj_pit import (  # noqa: E402
    _qmj_sort_key,
    compute_pit_mcap_universe,
    compute_ttm_metrics,
    load_qmj_pit_records,
    load_share_count_records,
)
from src.collector.investor_flow import (  # noqa: E402
    load_flow_cache_slice,
    normalize_datetime_frame_index,
)
from src.regime.core_regime import CoreRegimeConfig, evaluate_series  # noqa: E402
from src.research.flow_tier_signals import (  # noqa: E402
    ADTV_FLOOR,
    IS_END,
    IS_START,
    compute_tradable,
    sanitize_share_records_causal,
)
from src.research.h017_core import PRICE_COLUMNS  # noqa: E402

from trading_engine.features.engine import FeatureEngine  # noqa: E402
from trading_engine.strategy.universe_selector import is_krx_common_stock_code  # noqa: E402

PIT_TOP_N = 150
MAX_DEBT_RATIO = 200.0
FRESHNESS_TRADING_DAYS = 65
MIN_HISTORY_BARS = 120
MAX_ATR_PCT = 0.07
MAX_RVOL_MED20 = 3.5
CCI_LOW = -100.0
CCI_CONFIRM = -50.0
MIN_SURVIVORS_FOR_CS = 15
ROUND_TRIP_COST_1X_PCT = 0.68
ROUND_TRIP_COST_2X_PCT = 1.36
HORIZONS = (10, 20, 40, 60)

OUT_MD = _REPO_ROOT / "docs" / "research" / "quality-uptrend-rank-step0-20261228.md"
OUT_JSON = _REPO_ROOT / "docs" / "research" / "quality-uptrend-rank-step0-20261228.json"

_LOAD_ERRORS = (
    OSError,
    EOFError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    NotImplementedError,
    pickle.UnpicklingError,
)


def _load_is_sealed_ohlcv(path: pathlib.Path, *, label: str) -> pd.DataFrame:
    if not path.is_file():
        raise SystemExit(f"[Step0] 파일 부재({label}): {path}")
    try:
        raw = pd.read_pickle(path)
    except _LOAD_ERRORS as exc:
        raise SystemExit(f"[Step0] 피클 적재 실패({label}): {path} ({exc})") from exc
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        raise SystemExit(f"[Step0] 유효하지 않은 DataFrame({label}): {path}")
    missing = [c for c in PRICE_COLUMNS if c not in raw.columns]
    if missing:
        raise SystemExit(f"[Step0] 필수 컬럼 누락({label}): {missing}")
    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        raise SystemExit(f"[Step0] 유효 날짜 없음({label}): {path}")
    if norm.index.max() > pd.Timestamp(IS_END):
        raise SystemExit(f"[Step0] OOS 행 탐지({label}): {norm.index.max().date()} > {IS_END}")
    out = norm.loc[:, list(PRICE_COLUMNS)].copy()
    for col in PRICE_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype(float)
    return out[~out.index.duplicated(keep="last")].sort_index()


def _load_stock_frame_is(path: pathlib.Path) -> pd.DataFrame | None:
    try:
        raw = pd.read_pickle(path)
    except _LOAD_ERRORS:
        return None
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        return None
    if any(col not in raw.columns for col in PRICE_COLUMNS):
        return None
    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        return None
    if norm.index.max() > pd.Timestamp(IS_END):
        raise SystemExit(f"[Step0] 개별주 OOS 탐지: {path} ({norm.index.max().date()})")
    out = norm.loc[:, list(PRICE_COLUMNS)].copy()
    for col in PRICE_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype(float)
    return out[~out.index.duplicated(keep="last")].sort_index()


def _compute_signed_er_60(close: np.ndarray, period: int = 60) -> np.ndarray:
    """부호를 보존한 Kaufman 방향성 효율비 (C[t]-C[t-60]) / sum|diff(C)|."""
    out = np.full(len(close), np.nan, dtype=float)
    if len(close) <= period:
        return out
    net_move = np.full(len(close), np.nan, dtype=float)
    valid_ends = np.isfinite(close[period:]) & np.isfinite(close[:-period])
    net_slice = np.full(len(close) - period, np.nan, dtype=float)
    net_slice[valid_ends] = close[period:][valid_ends] - close[:-period][valid_ends]
    net_move[period:] = net_slice

    path_sum = pd.Series(close).diff().abs().rolling(period).sum().to_numpy(dtype=float)
    valid = np.isfinite(net_move) & np.isfinite(path_sum) & (path_sum > 0.0)
    np.divide(net_move, path_sum, out=out, where=valid)
    return out


def _hac_t_stat(xs: np.ndarray, lag: int = 5) -> float:
    x = xs[np.isfinite(xs)]
    n = len(x)
    if n < 10:
        return 0.0
    mu = float(np.mean(x))
    xc = x - mu
    var = float(np.dot(xc, xc) / n)
    for k in range(1, min(lag, n - 1) + 1):
        w = 1.0 - k / (lag + 1.0)
        cov = float(np.dot(xc[k:], xc[:-k]) / n)
        var += 2.0 * w * cov
    se = math.sqrt(max(var, 1e-18) / n)
    return float(mu / se)


def _compute_stock_features(
    code: str,
    frame: pd.DataFrame,
    flow_df: pd.DataFrame | None,
    fe: FeatureEngine,
) -> pd.DataFrame:
    """단일 종목 OHLCV + 수급으로부터 인과 피처를 산출한다."""
    fe_in = frame.loc[:, ["open", "high", "low", "close", "volume"]].copy()
    fe_in["timestamp"] = fe_in.index
    fe_in["symbol"] = code
    feat = fe.compute(fe_in)
    feat.index = frame.index

    close_arr = frame["close"].to_numpy(dtype=float)
    feat["signed_er_60"] = _compute_signed_er_60(close_arr, 60)
    feat["tradable"] = compute_tradable(frame)
    feat["warm"] = np.arange(len(frame)) >= MIN_HISTORY_BARS
    feat["close"] = frame["close"]
    feat["open"] = frame["open"]

    if flow_df is not None and not flow_df.empty and "net_sum" in flow_df.columns:
        net_sum = (
            pd.to_numeric(flow_df["net_sum"], errors="coerce")
            .astype(float)
            .reindex(frame.index)
        )
        flow_sum5_krw = net_sum.rolling(5, min_periods=5).sum() * 1_000_000.0
        adtv20 = pd.to_numeric(feat["adtv_20"], errors="coerce").astype(float)
        feat["flow_score_5"] = flow_sum5_krw / adtv20.replace(0.0, np.nan)
    else:
        feat["flow_score_5"] = np.nan
    return feat


def _check_prefix_invariance(
    *,
    stock_frames: dict[str, pd.DataFrame],
    flow_slices: dict[str, pd.DataFrame | None],
    qmj_by_code: dict[str, list[Any]],
    full_feats: dict[str, pd.DataFrame],
    sample_codes: list[str],
    is_cal: pd.DatetimeIndex,
    sorted_cal: list[date],
    fe: FeatureEngine,
) -> tuple[bool, str]:
    """절단 시점 prefix와 full[:cut]의 피처·TTM 품질 0-diff를 검증한다."""
    cuts = (len(is_cal) // 2, (2 * len(is_cal)) // 3)
    check_cols = (
        "return_60d",
        "signed_er_60",
        "buy_pressure",
        "cci_9",
        "atr_pct",
        "rvol_med_20",
        "flow_score_5",
    )
    for cut in cuts:
        cut_ts = is_cal[cut - 1]
        cut_day = cut_ts.date()
        for code in sample_codes:
            sf_cut = stock_frames[code].loc[:cut_ts]
            if len(sf_cut) < MIN_HISTORY_BARS:
                continue
            fl_raw = flow_slices.get(code)
            fl_cut = fl_raw.loc[:cut_ts] if fl_raw is not None else None
            feat_cut = _compute_stock_features(code, sf_cut, fl_cut, fe)
            feat_full = full_feats[code].loc[:cut_ts]
            for col in check_cols:
                s1 = feat_cut[col].reindex(feat_full.index)
                s2 = feat_full[col]
                diff = (s1 - s2).abs().dropna()
                if not diff.empty and float(diff.max()) > 1e-12:
                    return False, f"feature_mismatch:{code}:{col}:cut={cut_day}"
            recs_cut = [r for r in qmj_by_code.get(code, []) if r.available_date <= cut_day]
            m_cut = compute_ttm_metrics(
                recs_cut,
                cut_day,
                sorted_calendar=sorted_cal,
                max_debt_ratio=MAX_DEBT_RATIO,
                freshness_trading_days=FRESHNESS_TRADING_DAYS,
            )
            m_full = compute_ttm_metrics(
                qmj_by_code.get(code, []),
                cut_day,
                sorted_calendar=sorted_cal,
                max_debt_ratio=MAX_DEBT_RATIO,
                freshness_trading_days=FRESHNESS_TRADING_DAYS,
            )
            if (m_cut is None) != (m_full is None):
                return False, f"ttm_presence_mismatch:{code}:cut={cut_day}"
            if (
                m_cut is not None
                and m_full is not None
                and abs(m_cut["roa_op"] - m_full["roa_op"]) > 1e-12
            ):
                return False, f"ttm_val_mismatch:{code}:cut={cut_day}"
    return True, "ok"


def _evaluate_factor_ic_and_spread(
    factor_df: pd.DataFrame,
    eligibility_df: pd.DataFrame,
    fwd_excess_by_h: dict[int, pd.DataFrame],
    *,
    step: int = 5,
) -> dict[str, dict[str, float]]:
    """5거래일 격자에서 단독 Rank IC, HAC t-stat, Q5-Q1 스프레드를 산출한다."""
    out: dict[str, dict[str, float]] = {}
    n_days = len(factor_df.index)
    for h, fwd_ex_df in fwd_excess_by_h.items():
        ics: list[float] = []
        spreads: list[float] = []
        for i in range(0, n_days - h - 2, step):
            elig = eligibility_df.iloc[i]
            if int(elig.sum()) < MIN_SURVIVORS_FOR_CS:
                continue
            f_row = factor_df.iloc[i].where(elig)
            r_row = fwd_ex_df.iloc[i].where(elig)
            pair = pd.concat([f_row, r_row], axis=1).dropna()
            if len(pair) < MIN_SURVIVORS_FOR_CS or pair.iloc[:, 0].nunique() < 5:
                continue
            ic = float(pair.iloc[:, 0].rank().corr(pair.iloc[:, 1].rank()))
            if math.isfinite(ic):
                ics.append(ic)
            try:
                q = pd.qcut(pair.iloc[:, 0], 5, labels=False, duplicates="drop")
            except ValueError:
                continue
            if q.nunique() == 5:
                sp = float(pair.iloc[:, 1][q == 4].mean() - pair.iloc[:, 1][q == 0].mean())
                if math.isfinite(sp):
                    spreads.append(sp)
        lag = max(5, h // step)
        out[f"t+{h}"] = {
            "mean_ic": round(float(np.mean(ics)), 4) if ics else 0.0,
            "hac_t": round(_hac_t_stat(np.asarray(ics), lag=lag), 2) if ics else 0.0,
            "q5_minus_q1_pct": round(float(np.mean(spreads)) * 100.0, 2) if spreads else 0.0,
            "n": len(ics),
        }
    return out


def _evaluate_composite_quintiles(
    score_df: pd.DataFrame,
    eligibility_df: pd.DataFrame,
    fwd_raw_by_h: dict[int, pd.DataFrame],
    fwd_excess_by_h: dict[int, pd.DataFrame],
    *,
    step: int = 5,
) -> dict[str, Any]:
    """합성 점수 기준 Q1~Q5 및 Top-10 vs 중앙값 초과수익(t+20, t+40, t+60)을 평가한다."""
    res: dict[str, Any] = {}
    n_days = len(score_df.index)
    for h in (20, 40, 60):
        raw_df = fwd_raw_by_h[h]
        ex_df = fwd_excess_by_h[h]
        q_raw: dict[int, list[float]] = {k: [] for k in range(5)}
        q_ex: dict[int, list[float]] = {k: [] for k in range(5)}
        top10_ex: list[float] = []
        med_ex: list[float] = []
        for i in range(0, n_days - h - 2, step):
            elig = eligibility_df.iloc[i]
            if int(elig.sum()) < MIN_SURVIVORS_FOR_CS:
                continue
            pair = pd.concat(
                [
                    score_df.iloc[i].where(elig),
                    raw_df.iloc[i].where(elig),
                    ex_df.iloc[i].where(elig),
                ],
                axis=1,
                keys=["score", "raw", "ex"],
            ).dropna()
            if len(pair) < MIN_SURVIVORS_FOR_CS or pair.iloc[:, 0].nunique() < 5:
                continue
            try:
                q = pd.qcut(pair.iloc[:, 0], 5, labels=False, duplicates="drop")
            except ValueError:
                continue
            if q.nunique() == 5:
                for k in range(5):
                    q_raw[k].append(float(pair.iloc[:, 1][q == k].mean()))
                    q_ex[k].append(float(pair.iloc[:, 2][q == k].mean()))
            top10 = pair.sort_values(by="score", ascending=False).head(10)
            top10_ex.append(float(top10.iloc[:, 2].mean()))
            med_ex.append(float(pair.iloc[:, 2].median()))

        quintiles = {}
        for k in range(5):
            quintiles[f"Q{k + 1}"] = {
                "raw_mean_pct": round(float(np.mean(q_raw[k])) * 100.0, 2) if q_raw[k] else 0.0,
                "ex_mean_pct": round(float(np.mean(q_ex[k])) * 100.0, 2) if q_ex[k] else 0.0,
            }
        ex_means = [quintiles[f"Q{k + 1}"]["ex_mean_pct"] for k in range(5)]
        res[f"t+{h}"] = {
            "n_samples": len(top10_ex),
            "quintiles": quintiles,
            "q5_minus_q1_ex_pct": round(ex_means[4] - ex_means[0], 2),
            "monotonic_strict": all(ex_means[j] < ex_means[j + 1] for j in range(4)),
            "top10_ex_mean_pct": round(float(np.mean(top10_ex)) * 100.0, 2) if top10_ex else 0.0,
            "l2_median_ex_pct": round(float(np.mean(med_ex)) * 100.0, 2) if med_ex else 0.0,
        }
    return res


def _evaluate_cci9_hook(
    cci9_mask_df: pd.DataFrame,
    score_df: pd.DataFrame,
    fwd_raw_by_h: dict[int, pd.DataFrame],
    fwd_excess_by_h: dict[int, pd.DataFrame],
    regime_gate: pd.Series | None,
    *,
    top_k: int = 5,
) -> dict[str, Any]:
    """ADR-039: Layer2 -> CCI9 A2 선별 후 횡단면 랭킹 Top-K 결합 진단."""
    cal = cci9_mask_df.index
    raw_triggers = 0
    selected_events: list[tuple[int, str]] = []
    unique_days: list[int] = []
    by_year: dict[str, int] = {str(y): 0 for y in range(2016, 2024)}

    for i, ts in enumerate(cal):
        if regime_gate is not None and not bool(regime_gate.iloc[i]):
            continue
        fired = cci9_mask_df.iloc[i]
        cands = list(fired[fired].index)
        if not cands:
            continue
        raw_triggers += len(cands)
        unique_days.append(i)
        by_year[str(ts.year)] = by_year.get(str(ts.year), 0) + 1
        scores = score_df.iloc[i].reindex(cands).dropna()
        if scores.empty:
            ranked = sorted(cands)[:top_k]
        else:
            ranked = [
                sym
                for sym, _ in sorted(
                    ((str(s), float(v)) for s, v in scores.items()),
                    key=lambda item: (-item[1], item[0]),
                )
            ][:top_k]
        for sym in ranked:
            selected_events.append((i, sym))

    def _effective_flat(gap: int) -> int:
        cnt = 0
        last_idx = -(10**9)
        for idx in unique_days:
            if idx - last_idx >= gap:
                cnt += 1
                last_idx = idx
        return cnt

    zero_years = [y for y, c in sorted(by_year.items()) if c == 0]
    horizon_stats: dict[str, Any] = {}
    for h in (10, 20, 40):
        raw_vals: list[float] = []
        ex_vals: list[float] = []
        raw_df = fwd_raw_by_h[h]
        ex_df = fwd_excess_by_h[h]
        for i, sym in selected_events:
            rv = raw_df.iat[i, raw_df.columns.get_loc(sym)]
            ev = ex_df.iat[i, ex_df.columns.get_loc(sym)]
            if math.isfinite(rv) and math.isfinite(ev):
                raw_vals.append(float(rv) * 100.0)
                ex_vals.append(float(ev) * 100.0)
        raw_mean = float(np.mean(raw_vals)) if raw_vals else 0.0
        raw_med = float(np.median(raw_vals)) if raw_vals else 0.0
        ex_mean = float(np.mean(ex_vals)) if ex_vals else 0.0
        ex_med = float(np.median(ex_vals)) if ex_vals else 0.0
        horizon_stats[f"t+{h}"] = {
            "n_events": len(raw_vals),
            "raw_mean_pct": round(raw_mean, 2),
            "raw_median_pct": round(raw_med, 2),
            "ex_mean_pct": round(ex_mean, 2),
            "ex_median_pct": round(ex_med, 2),
            "net_ex_mean_1x_pct": round(ex_mean - ROUND_TRIP_COST_1X_PCT, 2),
            "net_ex_mean_2x_pct": round(ex_mean - ROUND_TRIP_COST_2X_PCT, 2),
            "net_ex_med_1x_pct": round(ex_med - ROUND_TRIP_COST_1X_PCT, 2),
            "net_ex_med_2x_pct": round(ex_med - ROUND_TRIP_COST_2X_PCT, 2),
        }

    return {
        "raw_triggers": raw_triggers,
        "selected_events": len(selected_events),
        "unique_signal_days": len(unique_days),
        "effective_flat_gap20": _effective_flat(20),
        "effective_flat_gap40": _effective_flat(40),
        "by_year": by_year,
        "zero_signal_years": zero_years,
        "horizons": horizon_stats,
    }


def _build_markdown_report(
    *,
    verdict: str,
    inv_ok: bool,
    inv_msg: str,
    candidate_count: int,
    snapshot_count: int,
    survival_by_year: dict[str, dict[str, Any]],
    ic_in_l2: dict[str, dict[str, dict[str, float]]],
    ic_in_l1: dict[str, dict[str, dict[str, float]]],
    composites: dict[str, Any],
    part_b: dict[str, Any],
    go_criteria: dict[str, bool],
) -> str:
    md: list[str] = [
        "# 0-Trial Step0 — 기계적 우상향 우량주 3계층 전략 진단 보고서",
        "",
        (
            f"- **작성일**: `2026-12-28 KST` | **0-Trial** (`n_trials=53` 불변) | "
            f"`OOS(2024+)` 봉인 | **판정**: **`{verdict}`**"
        ),
        (
            f"- **인과성 검증**: `prefix_invariance={inv_ok}` (`{inv_msg}`) | "
            f"**선정 모수**: `PIT Top-150` 합집합 `{candidate_count}`종목 "
            f"(`{snapshot_count}` 스냅샷)"
        ),
        (
            "- **단일 기준선**: `PIT_MCap Top-150` · `ADTV20 >= 20억` · "
            "`compute_ttm_metrics(oi_ttm>0, ni_ttm>0, debt<=200%)` · "
            "`Close>MA60 & MA20_slope>0 & signed_er_60>0` · "
            "`atr_pct<=0.07 & rvol_med_20<=3.5`"
        ),
        "",
        "## 1. Layer 1 → Layer 2 연도별 생존 종목 분포",
        "",
        (
            "| 연도 | 영업일 | L1 중앙 | L2 최소 | L2 P10 | L2 중앙 | "
            "L2 평균 | L2 최대 | `>=15`일 | `0`일 |"
        ),
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for yr, st in survival_by_year.items():
        md.append(
            f"| {yr} | {st['days']} | {st['l1_median']} | {st['l2_min']} | "
            f"{st['l2_p10']} | {st['l2_median']} | {st['l2_mean']} | "
            f"{st['l2_max']} | {st['days_ge_15']} | {st['days_zero']} |"
        )

    def _append_ic_table(title: str, ic_map: dict[str, dict[str, dict[str, float]]]) -> None:
        md.extend(
            [
                "",
                title,
                (
                    "| 지표 | `t+10` IC (t) / Q5-Q1 | `t+20` IC (t) / Q5-Q1 | "
                    "`t+40` IC (t) / Q5-Q1 | `t+60` IC (t) / Q5-Q1 |"
                ),
                "|:--|:--|:--|:--|:--|",
            ]
        )
        for fname, hmap in ic_map.items():
            cells = [
                (
                    f"`{hmap[f't+{h}']['mean_ic']:+.4f}` (`{hmap[f't+{h}']['hac_t']:+.2f}`) "
                    f"/ `{hmap[f't+{h}']['q5_minus_q1_pct']:+.2f}%`"
                )
                for h in HORIZONS
            ]
            md.append(f"| `{fname}` | {' | '.join(cells)} |")

    md.extend(
        [
            "",
            "## 2. Part A-1 — 6대 후보 지표 단독 Rank IC (`102110` 대비 초과수익, 5거래일 격자)",
        ]
    )
    _append_ic_table("### Layer 2 (우량·우상향 통과군 내)", ic_in_l2)
    _append_ic_table("### Layer 1 (유동 대형주 모수 전체 내 비교)", ic_in_l1)

    md.extend(
        [
            "",
            "## 3. Part A-2 — 고정 등가중 합성 랭킹 5분위 (`102110` 대비 초과수익 평균%)",
            "",
            "| 모델 | 호라이즌 | n | Q1 | Q2 | Q3 | Q4 | Q5 | Q5-Q1 | 단조 | Top10 vs L2중앙 |",
            "|:--|:--|---:|---:|---:|---:|---:|---:|---:|:-:|:--|",
        ]
    )
    for cname, cmap in composites.items():
        for hk in ("t+20", "t+40", "t+60"):
            hv = cmap[hk]
            qs = hv["quintiles"]
            md.append(
                f"| `{cname}` | `{hk}` | {hv['n_samples']} | "
                f"{qs['Q1']['ex_mean_pct']:+.2f}% | {qs['Q2']['ex_mean_pct']:+.2f}% | "
                f"{qs['Q3']['ex_mean_pct']:+.2f}% | {qs['Q4']['ex_mean_pct']:+.2f}% | "
                f"{qs['Q5']['ex_mean_pct']:+.2f}% | **{hv['q5_minus_q1_ex_pct']:+.2f}%** | "
                f"{'Y' if hv['monotonic_strict'] else 'N'} | "
                f"`{hv['top10_ex_mean_pct']:+.2f}%` vs `{hv['l2_median_ex_pct']:+.2f}%` |"
            )

    md.extend(
        [
            "",
            "## 4. Part B — `ADR-039` `CCI(9) A2` + `pre_filter_before_rank=True` 결합 진단",
            "",
            (
                "| 구성 | Raw/선정 | 고유일 | gap20/40 | 0거래연도 | "
                "`t+20` 초과평균/중앙 (`2x`순) | `t+40` 초과평균/중앙 (`2x`순) |"
            ),
            "|:--|:--|--:|--:|:--|:--|:--|",
        ]
    )
    for bname, bv in part_b.items():
        t20 = bv["horizons"]["t+20"]
        t40 = bv["horizons"]["t+40"]
        t20_s = (
            f"`{t20['ex_mean_pct']:+.2f}% / {t20['ex_median_pct']:+.2f}%` "
            f"(`{t20['net_ex_mean_2x_pct']:+.2f}% / {t20['net_ex_med_2x_pct']:+.2f}%`)"
        )
        t40_s = (
            f"`{t40['ex_mean_pct']:+.2f}% / {t40['ex_median_pct']:+.2f}%` "
            f"(`{t40['net_ex_mean_2x_pct']:+.2f}% / {t40['net_ex_med_2x_pct']:+.2f}%`)"
        )
        md.append(
            f"| `{bname}` | {bv['raw_triggers']}/{bv['selected_events']} | "
            f"{bv['unique_signal_days']} | "
            f"{bv['effective_flat_gap20']}/{bv['effective_flat_gap40']} | "
            f"{bv['zero_signal_years']} | {t20_s} | {t40_s} |"
        )

    md.extend(
        [
            "",
            "## 5. Kill-Switch 판정 근거",
            "",
            f"- 기준 점검: `{go_criteria}`",
            f"- 최종 판정: **`{verdict}`**",
        ]
    )
    return "\n".join(md) + "\n"


def main() -> None:
    bench_path = _REPO_ROOT / "data" / "shared_cache" / "krx_etf" / "102110.pkl"
    pit_mcap_path = _REPO_ROOT / "data" / "exports" / "pit_mcap_h005_is.json"
    dart_qmj_path = _REPO_ROOT / "data" / "exports" / "dart_pit_qmj_h005_is.json"
    stocks_dir = _REPO_ROOT / "data" / "shared_cache" / "krx_stocks_v3"
    flow_dir = _REPO_ROOT / "data" / "flow_cache_oos"

    print("[1/5] IS 전용 데이터 적재 (OOS 2024+ 물리 차단)...")
    bench = _load_is_sealed_ohlcv(bench_path, label="102110")
    sorted_cal = [d.date() for d in bench.index]
    is_cal = pd.DatetimeIndex(
        bench.index[(bench.index >= pd.Timestamp(IS_START)) & (bench.index <= pd.Timestamp(IS_END))]
    )

    pit_payload = json.loads(pit_mcap_path.read_text(encoding="utf-8"))
    unadj_closes = {
        str(c): {date.fromisoformat(k): float(v) for k, v in m.items()}
        for c, m in pit_payload["unadjusted_closes"].items()
    }
    share_records = load_share_count_records(pit_mcap_path, end=IS_END)
    cleaned_shares, dropped_shares = sanitize_share_records_causal(share_records, unadj_closes)
    qmj_records = load_qmj_pit_records(dart_qmj_path, end=IS_END)
    qmj_by_code: dict[str, list[Any]] = defaultdict(list)
    for rec in qmj_records:
        qmj_by_code[rec.code].append(rec)
    for recs in qmj_by_code.values():
        recs.sort(key=_qmj_sort_key)

    stock_frames: dict[str, pd.DataFrame] = {}
    for code in sorted(unadj_closes):
        if not is_krx_common_stock_code(code):
            continue
        p = stocks_dir / f"{code}.pkl"
        if not p.is_file():
            continue
        sf = _load_stock_frame_is(p)
        if sf is not None and len(sf) >= MIN_HISTORY_BARS:
            stock_frames[code] = sf

    snap_dates = sorted(
        {dt for m in unadj_closes.values() for dt in m if IS_START <= dt <= IS_END}
    )
    pit_snap = compute_pit_mcap_universe(
        cleaned_shares,
        unadj_closes,
        snap_dates,
        top_n=PIT_TOP_N,
        valid_codes=frozenset(stock_frames),
    )
    candidate_codes = sorted({c for lst in pit_snap.top_n_universe.values() for c in lst})
    print(
        f"  - PIT Top-150 합집합 보통주: {len(candidate_codes)}종목 "
        f"(이상치 주식수 제외 {dropped_shares}건, 스냅샷 {len(snap_dates)}회)"
    )

    print("[2/5] 피처 및 수급·TTM 품질 패널 구축...")
    fe = FeatureEngine()
    full_feats: dict[str, pd.DataFrame] = {}
    flow_slices: dict[str, pd.DataFrame | None] = {}
    for code in candidate_codes:
        fdf = load_flow_cache_slice(code, date(2016, 1, 1), IS_END, cache_dir=str(flow_dir))
        flow_slices[code] = fdf
        full_feats[code] = _compute_stock_features(code, stock_frames[code], fdf, fe)

    def _panel(col: str, dtype: Any = float, fill: Any = np.nan) -> pd.DataFrame:
        cols = {c: full_feats[c][col].reindex(is_cal) for c in candidate_codes}
        df = pd.DataFrame(cols, index=is_cal)
        if dtype is bool:
            return df.fillna(False).astype(bool)
        if pd.isna(fill):
            return df.astype(float)
        return df.fillna(fill).astype(dtype)

    open_df = _panel("open")
    close_df = _panel("close")
    adtv20_df = _panel("adtv_20")
    atr_pct_df = _panel("atr_pct")
    rvol_med_df = _panel("rvol_med_20")
    ma60_df = _panel("ma60")
    ma20_slope_df = _panel("ma20_slope_5d")
    rs60_df = _panel("return_60d")
    signed_er_df = _panel("signed_er_60")
    buy_press_df = _panel("buy_pressure")
    flow5_df = _panel("flow_score_5")
    cci9_df = _panel("cci_9")
    tradable_df = _panel("tradable", dtype=bool, fill=False)
    warm_df = _panel("warm", dtype=bool, fill=False)

    snap_ts = pd.DatetimeIndex([pd.Timestamp(d) for d in snap_dates])
    pos = snap_ts.searchsorted(is_cal, side="right") - 1
    pit_member_df = pd.DataFrame(False, index=is_cal, columns=candidate_codes)
    for i, day_ts in enumerate(is_cal):
        r = int(pos[i])
        if r >= 0:
            members = pit_snap.top_n_universe.get(snap_dates[r], [])
            if members:
                pit_member_df.loc[day_ts, members] = True

    layer1_df = (
        (pit_member_df & tradable_df & warm_df & (adtv20_df >= ADTV_FLOOR))
        .fillna(False)
        .astype(bool)
    )

    roa_op_df = pd.DataFrame(np.nan, index=is_cal, columns=candidate_codes, dtype=float)
    d_roa_op_df = pd.DataFrame(np.nan, index=is_cal, columns=candidate_codes, dtype=float)
    qual_pass_df = pd.DataFrame(False, index=is_cal, columns=candidate_codes, dtype=bool)

    for col_idx, code in enumerate(candidate_codes):
        recs = qmj_by_code.get(code, [])
        if not recs:
            continue
        l1_col = layer1_df[code].to_numpy(dtype=bool)
        if not l1_col.any():
            continue
        avail_dates = [r.available_date for r in recs]
        r_idx = 0
        n_recs = len(recs)
        for row_i, ts in enumerate(is_cal):
            if not l1_col[row_i]:
                continue
            day = ts.date()
            while r_idx < n_recs and avail_dates[r_idx] <= day:
                r_idx += 1
            if r_idx == 0:
                continue
            metrics = compute_ttm_metrics(
                recs[:r_idx],
                day,
                sorted_calendar=sorted_cal,
                max_debt_ratio=MAX_DEBT_RATIO,
                freshness_trading_days=FRESHNESS_TRADING_DAYS,
            )
            if metrics is not None and metrics["roe"] > 0.0:
                qual_pass_df.iat[row_i, col_idx] = True
                roa_op_df.iat[row_i, col_idx] = metrics["roa_op"]
                d_roa_op_df.iat[row_i, col_idx] = metrics["d_roa_op"]

    uptrend_df = (
        (close_df > ma60_df)
        & (ma20_slope_df > 0.0)
        & (signed_er_df > 0.0)
        & (atr_pct_df <= MAX_ATR_PCT)
        & (rvol_med_df <= MAX_RVOL_MED20)
    ).fillna(False).astype(bool)

    layer2_df = (layer1_df & qual_pass_df & uptrend_df).fillna(False).astype(bool)

    print("[3/5] 인과성(prefix_invariance) 검증 중...")
    inv_ok, inv_msg = _check_prefix_invariance(
        stock_frames=stock_frames,
        flow_slices=flow_slices,
        qmj_by_code=qmj_by_code,
        full_feats=full_feats,
        sample_codes=candidate_codes[:20],
        is_cal=is_cal,
        sorted_cal=sorted_cal,
        fe=fe,
    )
    if not inv_ok:
        raise SystemExit(f"[Step0] prefix_invariance 실패: {inv_msg}")
    print(f"  - prefix_invariance={inv_ok} ({inv_msg})")

    l1_counts = layer1_df.sum(axis=1)
    l2_counts = layer2_df.sum(axis=1)
    active_days = l1_counts > 0
    survival_by_year: dict[str, dict[str, Any]] = {}
    for yr in range(2016, 2024):
        ymask = (is_cal.year == yr) & active_days.to_numpy()
        s2 = l2_counts[ymask]
        s1 = l1_counts[ymask]
        if s2.empty:
            continue
        survival_by_year[str(yr)] = {
            "days": len(s2),
            "l1_median": round(float(s1.median()), 1),
            "l2_min": int(s2.min()),
            "l2_p10": round(float(np.percentile(s2, 10)), 1),
            "l2_median": round(float(s2.median()), 1),
            "l2_mean": round(float(s2.mean()), 1),
            "l2_max": int(s2.max()),
            "days_ge_15": int((s2 >= MIN_SURVIVORS_FOR_CS).sum()),
            "days_zero": int((s2 == 0).sum()),
        }

    print("[4/5] 6대 지표 단독 Rank IC 및 합성 랭킹·CCI9 훅 평가...")
    b_open = bench["open"].reindex(is_cal).astype(float)
    b_close = bench["close"].reindex(is_cal).astype(float)
    fwd_raw_by_h: dict[int, pd.DataFrame] = {}
    fwd_excess_by_h: dict[int, pd.DataFrame] = {}
    next_open = open_df.shift(-1)
    b_next_open = b_open.shift(-1)
    for h in HORIZONS:
        raw_ret = close_df.shift(-(1 + h)) / next_open.replace(0.0, np.nan) - 1.0
        b_ret = b_close.shift(-(1 + h)) / b_next_open.replace(0.0, np.nan) - 1.0
        fwd_raw_by_h[h] = raw_ret
        fwd_excess_by_h[h] = raw_ret.sub(b_ret, axis=0)

    factors: dict[str, pd.DataFrame] = {
        "RS_60": rs60_df,
        "signed_er_60": signed_er_df,
        "buy_pressure": buy_press_df,
        "flow_score_5": flow5_df,
        "roa_op": roa_op_df,
        "d_roa_op": d_roa_op_df,
    }
    ic_in_l1 = {
        fname: _evaluate_factor_ic_and_spread(fdf, layer1_df, fwd_excess_by_h)
        for fname, fdf in factors.items()
    }
    ic_in_l2 = {
        fname: _evaluate_factor_ic_and_spread(fdf, layer2_df, fwd_excess_by_h)
        for fname, fdf in factors.items()
    }

    def _rank_pct_masked(df: pd.DataFrame, mask: pd.DataFrame) -> pd.DataFrame:
        return df.where(mask).rank(axis=1, pct=True)

    rp_rs = _rank_pct_masked(rs60_df, layer2_df)
    rp_er = _rank_pct_masked(signed_er_df, layer2_df)
    rp_bp = _rank_pct_masked(buy_press_df, layer2_df)
    rp_dr = _rank_pct_masked(d_roa_op_df, layer2_df)
    rp_fl = _rank_pct_masked(flow5_df, layer2_df)

    comp_trend3f = (rp_rs + rp_er + rp_bp) / 3.0
    comp_qualtrend4f = (rp_rs + rp_er + rp_bp + rp_dr) / 4.0
    comp_flow4f = (rp_rs + rp_er + rp_bp + rp_fl) / 4.0

    composites = {
        "Comp_Trend3F": _evaluate_composite_quintiles(
            comp_trend3f, layer2_df, fwd_raw_by_h, fwd_excess_by_h
        ),
        "Comp_QualTrend4F": _evaluate_composite_quintiles(
            comp_qualtrend4f, layer2_df, fwd_raw_by_h, fwd_excess_by_h
        ),
        "Comp_Flow4F": _evaluate_composite_quintiles(
            comp_flow4f, layer2_df, fwd_raw_by_h, fwd_excess_by_h
        ),
    }

    cci_a2_mask = (
        layer2_df
        & (cci9_df.shift(1) <= CCI_LOW)
        & (cci9_df > CCI_LOW)
        & (cci9_df > CCI_CONFIRM)
    ).fillna(False).astype(bool)

    snaps = evaluate_series(bench, cfg=CoreRegimeConfig(enable_fast_reclaim=True))
    regime_gate = (
        pd.Series(
            {
                pd.Timestamp(s.asof): bool(
                    s.allow_new_entry and float(s.max_gross_exposure) >= 0.60
                )
                for s in snaps
            }
        )
        .reindex(is_cal)
        .fillna(False)
        .astype(bool)
    )

    part_b = {
        "AllRegimes_QualTrend4F_Top5": _evaluate_cci9_hook(
            cci_a2_mask, comp_qualtrend4f, fwd_raw_by_h, fwd_excess_by_h, None, top_k=5
        ),
        "CoreRegimeV2_QualTrend4F_Top5": _evaluate_cci9_hook(
            cci_a2_mask, comp_qualtrend4f, fwd_raw_by_h, fwd_excess_by_h, regime_gate, top_k=5
        ),
        "AllRegimes_Trend3F_Top5": _evaluate_cci9_hook(
            cci_a2_mask, comp_trend3f, fwd_raw_by_h, fwd_excess_by_h, None, top_k=5
        ),
    }

    l2_all_med = float(l2_counts[active_days].median())
    qt_t20 = composites["Comp_QualTrend4F"]["t+20"]
    qt_t40 = composites["Comp_QualTrend4F"]["t+40"]
    pb_main = part_b["AllRegimes_QualTrend4F_Top5"]
    pb_t20 = pb_main["horizons"]["t+20"]
    pb_t40 = pb_main["horizons"]["t+40"]

    go_criteria = {
        "l2_median_ge_10": l2_all_med >= 10.0,
        "q5_minus_q1_pos_t20_and_t40": (
            qt_t20["q5_minus_q1_ex_pct"] > 0.0 and qt_t40["q5_minus_q1_ex_pct"] > 0.0
        ),
        "cci9_no_zero_year": len(pb_main["zero_signal_years"]) == 0,
        "cci9_med_excess_gt_cost2x": (
            pb_t20["net_ex_med_2x_pct"] > 0.0 or pb_t40["net_ex_med_2x_pct"] > 0.0
        ),
    }
    verdict = "GO" if all(go_criteria.values()) else "NOGO"

    payload = {
        "generated_at_kst": "2026-12-28",
        "zero_trial": True,
        "oos_sealed": True,
        "prefix_invariance": {"ok": inv_ok, "detail": inv_msg},
        "universe_summary": {
            "candidate_codes": len(candidate_codes),
            "snapshots": len(snap_dates),
            "dropped_shares": dropped_shares,
            "l2_overall_median": round(l2_all_med, 1),
            "survival_by_year": survival_by_year,
        },
        "part_a_factor_ic": {"in_layer1": ic_in_l1, "in_layer2": ic_in_l2},
        "part_a_composites": composites,
        "part_b_cci9_hook": part_b,
        "go_criteria": go_criteria,
        "verdict": verdict,
    }
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print("[5/5] 리포트 저장 중...")
    md_text = _build_markdown_report(
        verdict=verdict,
        inv_ok=inv_ok,
        inv_msg=inv_msg,
        candidate_count=len(candidate_codes),
        snapshot_count=len(snap_dates),
        survival_by_year=survival_by_year,
        ic_in_l2=ic_in_l2,
        ic_in_l1=ic_in_l1,
        composites=composites,
        part_b=part_b,
        go_criteria=go_criteria,
    )
    OUT_MD.write_text(md_text, encoding="utf-8")
    print(f"Done! verdict={verdict} -> {OUT_MD}")


if __name__ == "__main__":
    main()
