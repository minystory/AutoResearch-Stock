# ruff: noqa: E501, PLR2004

"""H-027 Step0 읽기전용 진단: PIT Top-150 E/P·QMJ 품질 + CCI9 A2 + CoreRegime v2 (IS 봉인).

- CCI9 기반 신호(`ADR-039`): Lambert CCI(9) A2 (`<= -100 -> > -100`, 확인 `> -50`).
- 추가 요소: PIT TTM 순이익/시가총액(E/P) 상위 30% + QMJ 품질 점수 상위 50%
  + `MA20` 상승·`Close > MA60` + `CoreRegime v2 allow_new_entry`·`max_gross_exposure >= 0.60`.
- OOS `2024+` 미열람, 실험 원장 미기록(0-trial).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import structlog

from src.collector.dart_qmj_pit import (
    QmjPitRecord,
    _qmj_sort_key,
    _resolve_ttm_value,
    compute_cross_sectional_qmj_scores,
    compute_pit_mcap_universe,
    compute_ttm_metrics,
    load_qmj_pit_records,
    load_share_count_records,
)
from src.collector.investor_flow import normalize_datetime_frame_index
from src.research.flow_tier_signals import IS_END, IS_START
from src.research.h017_core import prefix_cuts
from src.research.h021_signals import (
    H021_FRESHNESS_DAYS,
    H021_MIN_ADTV,
    H021_VALUE_SNAPSHOT_END,
    H021_VALUE_SNAPSHOT_START,
    cci9_a2_cross_mask,
    load_h021_universe_data,
)
from src.research.step0_diagnostics import (
    effective_flat_entries,
    yearly_distribution,
    zero_trade_years,
)

EP_PCT_MIN = 0.70
QMJ_PCT_MIN = 0.50
HORIZONS: tuple[int, ...] = (5, 10, 20, 40)
DEFAULT_BENCH = Path("data/shared_cache/krx_etf/102110.pkl")
DEFAULT_PIT_MCAP = Path("data/exports/pit_mcap_h005_is.json")
DEFAULT_DART_QMJ = Path("data/exports/dart_pit_qmj_h005_is.json")
DEFAULT_STOCKS_DIR = Path("data/shared_cache/krx_stocks_v3")
DEFAULT_FLOW_CACHE = Path("data/flow_cache_oos")
DEFAULT_OUT_MD = Path("docs/research/h027-ep-qmj-cci9-step0-20261220.md")
DEFAULT_OUT_JSON = Path("docs/research/h027-ep-qmj-cci9-step0-20261220.json")
logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class FundamentalPanels:
    """E/P·QMJ 일별 패널과 커버리지 진단."""

    ep_pct: pd.DataFrame
    qmj_pct: pd.DataFrame
    ep_coverage: int
    qmj_coverage: int


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1_048_576), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_sealed_frame(path: Path, *, label: str) -> pd.DataFrame:
    if not path.is_file():
        raise SystemExit(f"[H-027 Step0] 파일 부재({label}): {path}")
    raw = pd.read_pickle(path)
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        raise SystemExit(f"[H-027 Step0] 유효하지 않은 DataFrame({label}): {path}")
    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        raise SystemExit(f"[H-027 Step0] 유효 날짜 없음({label}): {path}")
    if norm.index.max() > pd.Timestamp(IS_END):
        raise SystemExit(f"[H-027 Step0] OOS 행 탐지({label}): {norm.index.max().date()} > {IS_END}")
    out = norm.copy()
    for col in ("open", "high", "low", "close", "volume"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce").astype(float)
    return out[~out.index.duplicated(keep="last")].sort_index()


def _forward_fill_panel(
    rows: Mapping[pd.Timestamp, Mapping[str, float]],
    is_cal: pd.DatetimeIndex,
    codes: list[str],
) -> pd.DataFrame:
    panel = pd.DataFrame(rows).T.sort_index().reindex(columns=codes)
    return panel.reindex(is_cal.union(panel.index)).ffill().reindex(is_cal)


def compute_fundamental_panels(  # noqa: PLR0912, PLR0913, PLR0915
    *,
    is_cal: pd.DatetimeIndex,
    codes: list[str],
    uni: pd.DataFrame,
    pit_mcap: Path,
    dart_qmj: Path,
    stocks_dir: Path,
) -> FundamentalPanels:
    """PIT E/P와 QMJ 품질 점수를 스냅샷일 기준으로 계산하고 인과적으로 일별 전개한다."""
    pit_payload = json.loads(pit_mcap.read_text(encoding="utf-8"))
    unadj = {
        str(code): {date.fromisoformat(day): float(px) for day, px in series.items()}
        for code, series in pit_payload["unadjusted_closes"].items()
    }
    share_records = load_share_count_records(pit_mcap, end=IS_END)
    snap_dates = sorted(
        {
            day
            for series in unadj.values()
            for day in series
            if H021_VALUE_SNAPSHOT_START <= day <= H021_VALUE_SNAPSHOT_END
        }
    )
    pit = compute_pit_mcap_universe(
        share_records,
        unadj,
        snap_dates,
        top_n=150,
        valid_codes=frozenset(codes),
    )
    qmj_records = load_qmj_pit_records(dart_qmj, end=IS_END)
    by_code: dict[str, list[QmjPitRecord]] = defaultdict(list)
    for rec in qmj_records:
        by_code[rec.code].append(rec)
    for recs in by_code.values():
        recs.sort(key=_qmj_sort_key)

    cal_dates = [pd.Timestamp(day).date() for day in is_cal]
    vol60_raw: dict[str, pd.Series] = {}
    for code in codes:
        path = stocks_dir / f"{code}.pkl"
        if not path.is_file():
            continue
        frame = _load_sealed_frame(path, label=code)
        close = pd.to_numeric(frame["close"], errors="coerce").astype(float)
        vol60_raw[code] = close.pct_change(fill_method=None).rolling(60, min_periods=60).std()

    ep_rows: dict[pd.Timestamp, dict[str, float]] = {}
    qmj_rows: dict[pd.Timestamp, dict[str, float]] = {}
    for snap in snap_dates:
        ts = pd.Timestamp(snap)
        mcap_map = pit.mcap_by_day.get(snap, {})
        ep_row: dict[str, float] = {}
        qmj_metrics: dict[str, dict[str, float]] = {}
        for code in codes:
            recs = by_code.get(code, [])
            if not recs:
                continue
            elig = [rec for rec in recs if rec.available_date <= snap]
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
            same_fs = [
                rec for rec in recs if rec.fs_div == latest.fs_div and rec.available_date <= snap
            ]
            ni_ttm = _resolve_ttm_value(latest, "net_income", same_fs, snap)
            mcap = mcap_map.get(code)
            if mcap is not None and mcap > 0.0 and ni_ttm is not None and math.isfinite(ni_ttm):
                ep_row[code] = float(ni_ttm / mcap)
            metrics = compute_ttm_metrics(recs, snap, sorted_calendar=cal_dates)
            if metrics is None or code not in vol60_raw:
                continue
            vol_series = vol60_raw[code]
            pos = vol_series.index.searchsorted(ts, side="right") - 1
            vol60 = float(vol_series.iloc[pos]) if pos >= 0 else float("nan")
            if math.isfinite(vol60):
                metrics["neg_vol60"] = -vol60
                qmj_metrics[code] = metrics
        ep_rows[ts] = ep_row
        if qmj_metrics:
            qmj_rows[ts] = compute_cross_sectional_qmj_scores(qmj_metrics)

    ep_daily = _forward_fill_panel(ep_rows, is_cal, codes)
    qmj_daily = _forward_fill_panel(qmj_rows, is_cal, codes)
    return FundamentalPanels(
        ep_pct=ep_daily.where(uni).rank(axis=1, pct=True),
        qmj_pct=qmj_daily.where(uni).rank(axis=1, pct=True),
        ep_coverage=int(ep_daily.notna().sum().sum()),
        qmj_coverage=int(qmj_daily.notna().sum().sum()),
    )


def build_h027_mask(
    features: Mapping[str, pd.DataFrame | pd.Series],
    panels: FundamentalPanels,
) -> pd.DataFrame:
    """H-027 동결 신호 마스크: CCI9 A2 + E/P·QMJ + 추세 + CoreRegime."""
    uni = features["uni"].astype(bool)
    tradable = features["tradable"].astype(bool)
    adtv = features["adtv20"].astype(float)
    atr = features["atr14"].astype(float)
    warm = features["warm"].astype(bool)
    close = features["close"].astype(float)
    cci = features["cci9"].astype(float)
    a2 = cci.apply(lambda series: cci9_a2_cross_mask(series, confirm=-50.0))
    trend = features["slop20"].astype(bool) & (close > features["ma60"]).fillna(False)
    reg_on = features["regime_on"].astype(bool)
    reg_exp = features["regime_exp"].astype(float)
    reg_ok = reg_on & (reg_exp >= 0.60)
    reg_frame = pd.DataFrame(
        np.broadcast_to(
            reg_ok.to_numpy(dtype=bool)[:, None],
            (len(close), close.shape[1]),
        ),
        index=close.index,
        columns=close.columns,
        dtype=bool,
    )
    base = (
        uni
        & tradable
        & (adtv >= H021_MIN_ADTV)
        & (atr > 0.0)
        & warm
        & trend
        & reg_frame
        & (panels.ep_pct >= EP_PCT_MIN)
        & (panels.qmj_pct >= QMJ_PCT_MIN)
    )
    return (a2 & base).fillna(False).astype(bool)


def check_prefix_invariance(
    features: Mapping[str, pd.DataFrame | pd.Series],
    panels: FundamentalPanels,
) -> bool:
    """동결 신호 마스크가 시간 절단에 대해 prefix 불변인지 확인한다."""
    close = features["close"]
    full = build_h027_mask(features, panels)
    for cut in prefix_cuts(len(close)):
        sliced_features: dict[str, pd.DataFrame | pd.Series] = {}
        for key, obj in features.items():
            sliced_features[key] = obj.iloc[:cut]
        sliced_panels = FundamentalPanels(
            ep_pct=panels.ep_pct.iloc[:cut],
            qmj_pct=panels.qmj_pct.iloc[:cut],
            ep_coverage=panels.ep_coverage,
            qmj_coverage=panels.qmj_coverage,
        )
        prefix = build_h027_mask(sliced_features, sliced_panels)
        if not full.iloc[:cut].equals(prefix):
            return False
    return True


def fixed_horizon_stats(
    mask: pd.DataFrame,
    inds: Mapping[str, pd.DataFrame],
    bench: pd.DataFrame,
) -> dict[str, dict[str, float | int | None]]:
    """신호일 D+1 시가 → D+1+h 종가의 원수익·벤치마크 초과수익 분포."""
    bench_pos = {day: i for i, day in enumerate(bench.index)}
    opens = bench["open"].to_numpy(dtype=float)
    closes = bench["close"].to_numpy(dtype=float)
    by_h: dict[int, list[tuple[float, float]]] = {h: [] for h in HORIZONS}
    for code in mask.columns:
        sig = mask[code]
        days = list(sig.index[sig])
        if not days or code not in inds:
            continue
        ind = inds[code]
        pos_of = {day: i for i, day in enumerate(ind.index)}
        stock_open = ind["open"].to_numpy(dtype=float)
        stock_close = ind["close"].to_numpy(dtype=float)
        for day in days:
            i = pos_of.get(day)
            if i is None or i + 1 >= len(ind):
                continue
            entry_px = float(stock_open[i + 1])
            entry_day = ind.index[i + 1]
            bp_entry = bench_pos.get(entry_day)
            if bp_entry is None or not (math.isfinite(entry_px) and entry_px > 0.0):
                continue
            bench_entry = float(opens[bp_entry])
            if not (math.isfinite(bench_entry) and bench_entry > 0.0):
                continue
            for horizon in HORIZONS:
                j = i + 1 + int(horizon)
                if j >= len(ind):
                    continue
                exit_px = float(stock_close[j])
                exit_day = ind.index[j]
                bp_exit = bench_pos.get(exit_day)
                if bp_exit is None or not (math.isfinite(exit_px) and exit_px > 0.0):
                    continue
                bench_exit = float(closes[bp_exit])
                if not math.isfinite(bench_exit):
                    continue
                ret = exit_px / entry_px - 1.0
                excess = ret - (bench_exit / bench_entry - 1.0)
                by_h[int(horizon)].append((ret, excess))
    out: dict[str, dict[str, float | int | None]] = {}
    for horizon, values in by_h.items():
        if not values:
            out[str(horizon)] = {
                "mean_pct": None,
                "median_pct": None,
                "excess_mean_pct": None,
                "excess_median_pct": None,
                "n": 0,
            }
            continue
        rets = np.array([v[0] for v in values], dtype=float)
        exs = np.array([v[1] for v in values], dtype=float)
        out[str(horizon)] = {
            "mean_pct": round(float(np.mean(rets) * 100.0), 4),
            "median_pct": round(float(np.median(rets) * 100.0), 4),
            "excess_mean_pct": round(float(np.mean(exs) * 100.0), 4),
            "excess_median_pct": round(float(np.median(exs) * 100.0), 4),
            "n": len(values),
        }
    return out


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="H-027 E/P+QMJ+CCI9 Step0")
    parser.add_argument("--bench-file", type=Path, default=DEFAULT_BENCH)
    parser.add_argument("--pit-mcap", type=Path, default=DEFAULT_PIT_MCAP)
    parser.add_argument("--dart-qmj", type=Path, default=DEFAULT_DART_QMJ)
    parser.add_argument("--stocks-dir", type=Path, default=DEFAULT_STOCKS_DIR)
    parser.add_argument("--flow-cache", type=Path, default=DEFAULT_FLOW_CACHE)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    args = parser.parse_args(list(argv) if argv is not None else None)

    universe = load_h021_universe_data(
        bench_file=args.bench_file,
        pit_mcap=args.pit_mcap,
        dart_qmj=args.dart_qmj,
        stocks_dir=args.stocks_dir,
        flow_cache=args.flow_cache,
    )
    features = universe.features
    close = features["close"]
    codes = sorted(universe.inds)
    is_cal = pd.DatetimeIndex(close.index)
    panels = compute_fundamental_panels(
        is_cal=is_cal,
        codes=codes,
        uni=features["uni"].astype(bool),
        pit_mcap=args.pit_mcap,
        dart_qmj=args.dart_qmj,
        stocks_dir=args.stocks_dir,
    )
    mask = build_h027_mask(features, panels)
    signal_days = pd.DatetimeIndex(mask.index[mask.any(axis=1)])
    yearly = yearly_distribution([pd.Timestamp(day) for day in signal_days])
    zero_years = zero_trade_years(yearly, 2016, 2023)
    effective20 = effective_flat_entries(list(signal_days), is_cal, 20)
    effective40 = effective_flat_entries(list(signal_days), is_cal, 40)
    fixed = fixed_horizon_stats(mask, universe.inds, universe.bench)
    prefix_ok = check_prefix_invariance(features, panels)
    years = (pd.Timestamp(IS_END) - pd.Timestamp(IS_START)).days / 365.25
    roundtrip_cost = 2.0 * (0.00015 + 0.002) + 0.0025
    turnover_drag = (len(effective20) / years) * roundtrip_cost * 100.0

    payload: dict[str, Any] = {
        "hypothesis_id": "H-027",
        "mode": "step0_is_only",
        "rule": "ADR-039 CCI9 A2 + PIT E/P + QMJ quality + CoreRegime v2",
        "is_start": IS_START.isoformat(),
        "is_end": IS_END.isoformat(),
        "calendar_days": len(is_cal),
        "candidate_codes": len(codes),
        "ep_pct_min": EP_PCT_MIN,
        "qmj_pct_min": QMJ_PCT_MIN,
        "ep_coverage_rows": panels.ep_coverage,
        "qmj_coverage_rows": panels.qmj_coverage,
        "raw_trigger_count": int(mask.sum().sum()),
        "unique_signal_days": len(signal_days),
        "yearly_signal_days": {str(k): int(v) for k, v in yearly.items()},
        "zero_trade_years": zero_years,
        "effective_flat_gap20": len(effective20),
        "effective_flat_gap40": len(effective40),
        "turnover_drag_pct_per_year": round(turnover_drag, 4),
        "prefix_invariance": prefix_ok,
        "fixed_horizons": fixed,
        "data_manifest_sha256": {
            "BENCH_102110": _sha256_file(args.bench_file),
            "PIT_MCAP": _sha256_file(args.pit_mcap),
            "DART_QMJ": _sha256_file(args.dart_qmj),
        },
    }
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    lines = [
        "# H-027 Step0 진단: PIT Top-150 E/P·QMJ 품질 + CCI9 A2 + CoreRegime v2 (IS 봉인)",
        "",
        "- 신규 가설 규칙: `ADR-039` — `CCI9` 기반 신호 + 추가 요소",
        f"- IS: `{IS_START.isoformat()} ~ {IS_END.isoformat()}` (`{len(is_cal)}`거래일), OOS `2024+` 미열람",
        "- CCI9 신호: Lambert CCI(9) A2 (`<= -100 -> > -100`, 확인 `> -50`)",
        f"- 추가 요소: PIT `E/P` 상위 `30%` (`pct >= {EP_PCT_MIN}`) + `QMJ` 품질 상위 `50%` (`pct >= {QMJ_PCT_MIN}`) + `MA20` 상승·`Close > MA60` + `CoreRegime v2` (`allow_new_entry`, `max_gross_exposure >= 0.60`)",
        f"- 유니버스: PIT 시총 상위 150 (`candidate_codes={len(codes)}`), `ADTV20 >= 20억`, `tradable`, 예열",
        f"- 실험 원장 미기록(0-trial), prefix_invariance=`{prefix_ok}`",
        "",
        "## 1. 전체 결합 신호·이중 카운트",
        "",
        "| 항목 | 값 |",
        "|---|---:|",
        f"| raw_trigger_count | {payload['raw_trigger_count']} |",
        f"| unique_signal_days | {payload['unique_signal_days']} |",
        f"| effective_flat_gap20 | {payload['effective_flat_gap20']} |",
        f"| effective_flat_gap40 | {payload['effective_flat_gap40']} |",
        f"| 0거래 연도 | `{zero_years}` |",
        f"| 연환산 비용 드래그(참고, 왕복 {roundtrip_cost*100:.2f}%) | `{turnover_drag:.2f}%/yr` |",
        "",
        "## 2. 연도별 신호일 분포",
        "",
        f"- `{ {str(k): int(v) for k, v in yearly.items()} }`",
        "",
        "## 3. 고정호라이즌 진단 (D+1 시가 → D+1+h 종가, 비용 미반영)",
        "",
        "| Horizon | 평균(%) | 중앙(%) | 초과 평균(%) | 초과 중앙(%) | n |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for horizon in HORIZONS:
        row = fixed[str(horizon)]
        lines.append(
            f"| t+{horizon} | {row['mean_pct']} | {row['median_pct']} | "
            f"{row['excess_mean_pct']} | {row['excess_median_pct']} | {row['n']} |"
        )
    lines += [
        "",
        "## 4. 데이터 manifest SHA-256",
        "",
    ]
    for key, digest in payload["data_manifest_sha256"].items():
        lines.append(f"- `{key}`: `{digest}`")
    args.out_md.parent.mkdir(parents=True, exist_ok=True)
    args.out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info(
        "h027_step0_complete",
        raw=payload["raw_trigger_count"],
        days=payload["unique_signal_days"],
        zero_years=zero_years,
        prefix=prefix_ok,
    )


if __name__ == "__main__":
    main()
