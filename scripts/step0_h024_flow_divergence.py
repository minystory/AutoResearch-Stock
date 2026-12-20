"""H-024 트랙 B Step0 읽기전용 진단: KRX PIT Top-150 외국인-기관 수급 괴리.

- IS(`2016-04-01 ~ 2023-12-31`) 데이터만 적재한다(OOS 파일 미열람, 원장 미기록).
- 신호: 20일 누적 외국인 순매수 강도 − 20일 누적 기관 순매수 강도(거래대금 정규화).
- 진단: 횡단면 Rank IC(HAC t), 상위 5종목 20일 리밸런스 고정호라이즌 수익률,
  신호 건수·이중 카운트·연도별 분포·회전비용 추정.
"""

# ruff: noqa: E501, PLR2004, RUF001, RUF002

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Mapping, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import structlog

from scripts.step0_h016_flow_tiers import (
    DEFAULT_BENCH,
    DEFAULT_DART_QMJ,
    DEFAULT_FLOW_CACHE,
    DEFAULT_PIT_MCAP,
    DEFAULT_STOCKS_DIR,
)
from src.collector.dart_qmj_pit import QmjPitRecord, load_qmj_pit_records
from src.collector.investor_flow import load_flow_cache_slice
from src.research.flow_tier_signals import IS_END, IS_START
from src.research.h021_signals import H021_DEFAULT_CONFIG, load_h021_universe_data
from src.research.step0_diagnostics import (
    effective_flat_entries,
    turnover_drag_estimate,
    yearly_distribution,
    zero_trade_years,
)

HORIZONS: tuple[int, ...] = (5, 10, 20, 40)
REBALANCE_DAYS = 20
TOP_K = 5
ROUNDTRIP_COST = 2.0 * (0.00015 + 0.002) + 0.0025  # 주식 수수료+슬리피지+매도세 0.68%
DEFAULT_OUT_MD = Path("docs/research/h024-flow-divergence-step0-20261220.md")
DEFAULT_OUT_JSON = Path("docs/research/h024-flow-divergence-step0-20261220.json")
logger = structlog.get_logger(__name__)


def _newey_west_t(values: np.ndarray, *, lag: int = 5) -> tuple[float, float]:
    clean = values[np.isfinite(values)]
    n = len(clean)
    if n < 3:
        return float("nan"), float("nan")
    mean = float(np.mean(clean))
    centered = clean - mean
    var = float(np.dot(centered, centered) / n)
    for k in range(1, min(lag, n - 1) + 1):
        weight = 1.0 - k / (lag + 1.0)
        gamma_k = float(np.dot(centered[k:], centered[:-k]) / n)
        var += 2.0 * weight * gamma_k
    if var <= 1e-24 or not math.isfinite(var):
        return mean, float("nan")
    se = math.sqrt(var / n)
    return mean, mean / se if se > 0.0 else float("nan")


def _health_panel(
    qmj_by_code: Mapping[str, Sequence[QmjPitRecord]],
    calendar: pd.DatetimeIndex,
    codes: Sequence[str],
    *,
    fresh_days: int = 150,
    debt_max: float = 200.0,
) -> pd.DataFrame:
    """일자×종목 QMJ 건전성(신선도·영업흑자·부채비율) 불리언 패널."""
    out = pd.DataFrame(False, index=calendar, columns=list(codes))
    for code in codes:
        recs = sorted(qmj_by_code.get(code, ()), key=lambda r: (r.available_date, r.rcept_no))
        if not recs:
            continue
        ptr = 0
        latest: QmjPitRecord | None = None
        col = np.zeros(len(calendar), dtype=bool)
        for i, ts in enumerate(calendar):
            day = ts.date()
            while ptr < len(recs) and recs[ptr].available_date <= day:
                latest = recs[ptr]
                ptr += 1
            if latest is None:
                continue
            if (day - latest.available_date).days > fresh_days:
                continue
            op = latest.operating_income
            debt = latest.debt_ratio
            col[i] = bool(
                op is not None
                and math.isfinite(op)
                and op > 0.0
                and debt is not None
                and math.isfinite(debt)
                and 0.0 <= debt <= debt_max
            )
        out[code] = col
    return out


def _index_qmj(records: Sequence[QmjPitRecord]) -> dict[str, list[QmjPitRecord]]:
    grouped: dict[str, list[QmjPitRecord]] = {}
    for rec in records:
        grouped.setdefault(rec.code, []).append(rec)
    return grouped


def _build_flow_panels(
    universe_codes: Sequence[str],
    inds: Mapping[str, pd.DataFrame],
    flow_cache: Path,
    calendar: pd.DatetimeIndex,
) -> tuple[dict[str, pd.DataFrame], dict[str, float]]:
    """종목별 수급 괴리·외국인/기관 단독·합산 수급 패널과 커버리지를 계산한다."""
    panels: dict[str, pd.DataFrame] = {}
    coverage: dict[str, float] = {}
    n = max(len(calendar), 1)
    for code in universe_codes:
        ind = inds.get(code)
        if ind is None or ind.empty:
            continue
        fdf = load_flow_cache_slice(
            code, IS_START - timedelta(days=120), IS_END, cache_dir=str(flow_cache)
        )
        if fdf is None or fdf.empty or "foreign_net" not in fdf.columns:
            coverage[code] = 0.0
            continue
        idx = ind.index
        close = pd.to_numeric(ind["close"], errors="coerce").astype(float)
        vol = pd.to_numeric(ind["volume"], errors="coerce").astype(float)
        turnover = close * vol
        t5 = turnover.rolling(5, min_periods=5).sum()
        t20 = turnover.rolling(20, min_periods=20).sum()
        foreign = pd.to_numeric(fdf["foreign_net"], errors="coerce").astype(float)
        inst = pd.to_numeric(fdf["inst_net"], errors="coerce").astype(float)
        net = pd.to_numeric(fdf.get("net_sum", foreign + inst), errors="coerce").astype(float)
        f5 = foreign.rolling(5, min_periods=5).sum().reindex(idx)
        i5 = inst.rolling(5, min_periods=5).sum().reindex(idx)
        f20 = foreign.rolling(20, min_periods=20).sum().reindex(idx)
        i20 = inst.rolling(20, min_periods=20).sum().reindex(idx)
        n20 = net.rolling(20, min_periods=20).sum().reindex(idx)
        f20_n = (f20 * 1_000_000.0) / t20.replace(0.0, np.nan)
        i20_n = (i20 * 1_000_000.0) / t20.replace(0.0, np.nan)
        n20_n = (n20 * 1_000_000.0) / t20.replace(0.0, np.nan)
        div20 = f20_n - i20_n
        div5 = (f5 - i5) * 1_000_000.0 / t5.replace(0.0, np.nan)
        panel = pd.DataFrame(
            {
                "div20": div20,
                "div5": div5,
                "foreign20": f20_n,
                "inst20": i20_n,
                "net20": n20_n,
                "div_change20": div20 - div20.shift(20),
            },
            index=idx,
        )
        panels[code] = panel
        coverage[code] = float(panel["div20"].notna().sum()) / n
    return panels, coverage


def _rank_ic(signal: pd.DataFrame, eligible: pd.DataFrame, forward: pd.DataFrame) -> pd.Series:
    values: dict[pd.Timestamp, float] = {}
    for ts in signal.index:
        if ts not in eligible.index or ts not in forward.index:
            continue
        mask = eligible.loc[ts].fillna(False).astype(bool)
        s = signal.loc[ts].where(mask)
        f = forward.loc[ts].where(mask)
        pair = pd.DataFrame({"s": s, "f": f}).dropna()
        if len(pair) < 5 or pair["s"].nunique() < 3 or pair["f"].nunique() < 3:
            continue
        values[pd.Timestamp(ts)] = float(pair["s"].rank().corr(pair["f"].rank()))
    return pd.Series(values, dtype=float).sort_index()


def _select_rebalance_entries(
    signal: pd.DataFrame,
    eligible: pd.DataFrame,
    calendar: pd.DatetimeIndex,
    *,
    top_k: int = TOP_K,
    rebalance_days: int = REBALANCE_DAYS,
) -> tuple[list[tuple[pd.Timestamp, str]], list[set[str]], dict[str, float]]:
    """20일 간격 리밸런스에서 score>0 상위 K 종목을 선택한다."""
    entries: list[tuple[pd.Timestamp, str]] = []
    selections: list[set[str]] = []
    rebal_dates = calendar[:: max(1, rebalance_days)]
    turnovers: list[float] = []
    prev: set[str] = set()
    for ts in rebal_dates:
        if ts not in signal.index or ts not in eligible.index:
            continue
        mask = eligible.loc[ts].fillna(False).astype(bool)
        row = signal.loc[ts].where(mask).dropna()
        row = row[row > 0.0]
        if row.empty:
            chosen: set[str] = set()
        else:
            chosen = set(row.nlargest(top_k).index)
        for code in sorted(chosen):
            entries.append((pd.Timestamp(ts), code))
        selections.append(chosen)
        if prev:
            turnovers.append(
                len(chosen.symmetric_difference(prev)) / max(len(chosen | prev), 1)
            )
        prev = chosen
    avg_turnover = float(np.mean(turnovers)) if turnovers else 0.0
    turnover_meta = {
        "rebalance_count": float(len(rebal_dates)),
        "avg_turnover_per_rebalance": avg_turnover,
        "annual_turnover": avg_turnover * (252.0 / rebalance_days),
        "annual_cost_drag": turnover_drag_estimate(
            avg_turnover * (252.0 / rebalance_days), ROUNDTRIP_COST
        ),
    }
    return entries, selections, turnover_meta


def _fixed_horizon_table(
    inds: Mapping[str, pd.DataFrame],
    entries: Sequence[tuple[pd.Timestamp, str]],
    horizons: Sequence[int] = HORIZONS,
) -> dict[int, dict[str, float]]:
    by_h: dict[int, list[float]] = {int(h): [] for h in horizons}
    for ts, code in entries:
        frame = inds.get(code)
        if frame is None or frame.empty or ts not in frame.index:
            continue
        pos = frame.index.get_loc(ts)
        if not isinstance(pos, int) or pos + 1 >= len(frame):
            continue
        entry_px = float(frame["open"].iloc[pos + 1])
        if not math.isfinite(entry_px) or entry_px <= 0.0:
            continue
        for h in horizons:
            j = pos + 1 + int(h)
            if j >= len(frame):
                continue
            exit_px = float(frame["close"].iloc[j])
            if math.isfinite(exit_px) and exit_px > 0.0:
                by_h[int(h)].append(exit_px / entry_px - 1.0)
    return {
        int(h): {
            "mean_pct": float(np.mean(v) * 100.0) if v else float("nan"),
            "median_pct": float(np.median(v) * 100.0) if v else float("nan"),
            "n": float(len(v)),
        }
        for h, v in by_h.items()
    }


def main(argv: Sequence[str] | None = None) -> None:  # noqa: PLR0915
    parser = argparse.ArgumentParser(description="H-024 Track B flow-divergence Step0")
    parser.add_argument("--bench-file", type=Path, default=DEFAULT_BENCH)
    parser.add_argument("--stocks-dir", type=Path, default=DEFAULT_STOCKS_DIR)
    parser.add_argument("--flow-cache", type=Path, default=DEFAULT_FLOW_CACHE)
    parser.add_argument("--pit-mcap", type=Path, default=DEFAULT_PIT_MCAP)
    parser.add_argument("--dart-qmj", type=Path, default=DEFAULT_DART_QMJ)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    args = parser.parse_args(list(argv) if argv is not None else None)

    universe = load_h021_universe_data(
        bench_file=args.bench_file,
        pit_mcap=args.pit_mcap,
        dart_qmj=args.dart_qmj,
        stocks_dir=args.stocks_dir,
        flow_cache=args.flow_cache,
        cfg=H021_DEFAULT_CONFIG,
    )
    if universe.bench.index.max().date() > IS_END:
        raise SystemExit("[H-024 Step0] OOS bench row detected")
    calendar = pd.DatetimeIndex(
        universe.bench.index[
            (universe.bench.index >= pd.Timestamp(IS_START))
            & (universe.bench.index <= pd.Timestamp(IS_END))
        ]
    )
    codes = sorted(universe.inds)
    qmj_records = load_qmj_pit_records(args.dart_qmj, end=IS_END)
    qmj_by_code = _index_qmj(qmj_records)
    health = _health_panel(qmj_by_code, calendar, codes)
    features = universe.features
    uni_mask = features["uni"].reindex(calendar).fillna(False).astype(bool)
    adtv = features["adtv20"].reindex(calendar)
    tradable = features["tradable"].reindex(calendar).fillna(False).astype(bool)
    eligible = uni_mask & health.reindex(calendar).fillna(False) & (adtv >= 2_000_000_000.0) & tradable

    # 20일 수급 괴리 패널 구축(종목별 프레임은 is_cal 인덱스).
    raw_panels, flow_cov = _build_flow_panels(codes, universe.inds, args.flow_cache, calendar)
    signal_names = ("div20", "div5", "foreign20", "inst20", "net20", "div_change20")
    signal_frames: dict[str, pd.DataFrame] = {}
    for name in signal_names:
        signal_frames[name] = pd.DataFrame(
            {code: raw_panels[code][name].reindex(calendar) for code in raw_panels},
            index=calendar,
        ).reindex(columns=codes)
    closes = pd.DataFrame(
        {code: pd.to_numeric(universe.inds[code]["close"], errors="coerce").reindex(calendar)
         for code in codes},
        index=calendar,
    )
    bench_close = pd.to_numeric(universe.bench["close"], errors="coerce").reindex(calendar)
    fwd: dict[int, pd.DataFrame] = {
        h: closes.shift(-h) / closes - 1.0 for h in HORIZONS
    }
    bench_fwd = {h: bench_close.shift(-h) / bench_close - 1.0 for h in HORIZONS}

    ic_results: dict[str, Any] = {}
    for name in signal_names:
        sig = signal_frames[name]
        by_h: dict[str, Any] = {}
        for h in HORIZONS:
            ic = _rank_ic(sig, eligible, fwd[h])
            mean_ic, t_ic = _newey_west_t(ic.to_numpy(dtype=float), lag=min(max(h, 5), 10))
            by_h[str(h)] = {
                "rank_ic_mean": round(mean_ic, 4) if math.isfinite(mean_ic) else None,
                "rank_ic_t": round(t_ic, 2) if math.isfinite(t_ic) else None,
                "n_days": len(ic),
            }
        ic_results[name] = by_h

    # 기본 후보 규칙: 20일 리밸런스 · div20 > 0 상위 5종목.
    entries, selections, turnover_meta = _select_rebalance_entries(
        signal_frames["div20"], eligible, calendar
    )
    entries_days = sorted({day for day, _ in entries})
    yearly = yearly_distribution([pd.Timestamp(d) for d in entries_days])
    eff20 = effective_flat_entries(entries_days, calendar, 20)
    eff40 = effective_flat_entries(entries_days, calendar, 40)
    fixed = _fixed_horizon_table(universe.inds, entries)
    # 시장(102110) 대비 평균 초과수익(리밸런스별 평균)
    per_rebal_excess: list[float] = []
    for i, ts in enumerate(calendar[::REBALANCE_DAYS]):
        chosen = selections[i] if i < len(selections) else set()
        if not chosen or ts not in fwd[20].index:
            continue
        vals = fwd[20].loc[ts, sorted(chosen)].dropna()
        b = bench_fwd[20].get(ts, float("nan"))
        if len(vals) and math.isfinite(b):
            per_rebal_excess.append(float(vals.mean() - b))
    ex_mean, ex_t = _newey_west_t(np.asarray(per_rebal_excess), lag=5)
    eligible_counts = eligible.sum(axis=1)
    years = max((calendar[-1] - calendar[0]).days / 365.25, 1e-9)
    raw_count = len(entries)
    rounds_per_year = raw_count / years
    simple_drag = turnover_drag_estimate(rounds_per_year * 0.20, ROUNDTRIP_COST)

    payload: dict[str, Any] = {
        "hypothesis_id": "H-024-track-b",
        "mode": "step0_is_only",
        "is_start": IS_START.isoformat(),
        "is_end": IS_END.isoformat(),
        "calendar_days": len(calendar),
        "candidate_codes": len(codes),
        "qmj_health_codes_any_ok": int((health.any(axis=0)).sum()),
        "flow_coverage_mean": round(float(np.mean(list(flow_cov.values()))) if flow_cov else 0.0, 4),
        "eligible_count_mean": round(float(eligible_counts.mean()), 1),
        "eligible_count_max": int(eligible_counts.max()),
        "signal_rank_ic": ic_results,
        "primary_rule": {
            "name": "div20_top5_rebalance20",
            "rebalance_days": REBALANCE_DAYS,
            "top_k": TOP_K,
            "raw_entry_count": raw_count,
            "unique_signal_days": len(entries_days),
            "yearly_signal_days": yearly,
            "zero_trade_years": zero_trade_years(yearly, 2016, 2023),
            "effective_flat_entries_gap20": len(eff20),
            "effective_flat_entries_gap40": len(eff40),
            "fixed_horizons": fixed,
            "turnover": turnover_meta,
            "simple_signal_drag_pct": round(simple_drag * 100.0, 3),
            "bench_excess_20d_mean_pct": round(ex_mean * 100.0, 4) if math.isfinite(ex_mean) else None,
            "bench_excess_20d_t": round(ex_t, 2) if math.isfinite(ex_t) else None,
            "avg_eligible_count": round(float(eligible_counts.mean()), 1),
        },
        "data_manifest": {
            "pit_mcap": str(args.pit_mcap),
            "dart_qmj": str(args.dart_qmj),
            "stocks_dir": str(args.stocks_dir),
            "flow_cache": str(args.flow_cache),
            "bench_file": str(args.bench_file),
        },
    }

    lines = [
        "# H-024 트랙 B Step0 진단: KRX PIT Top-150 외국인-기관 수급 괴리 (IS 봉인)",
        "",
        f"- IS: `{IS_START.isoformat()} ~ {IS_END.isoformat()}` (`{len(calendar)}`거래일), OOS `2024+` 미열람",
        f"- 후보 코드: `{len(codes)}`종, 평균 적격 유니버스: `{eligible_counts.mean():.1f}`종 (최대 `{eligible_counts.max()}`)",
        f"- QMJ 건전성 통과 이력 코드: `{int((health.any(axis=0)).sum())}`종, 수급 커버리지 평균: `{payload['flow_coverage_mean']:.3f}`",
        "- 실험 원장 미기록(0-trial).",
        "",
        "## 1. 신호별 횡단면 Rank IC (HAC t)",
        "",
        "| 신호 | h=5 IC(t) | h=10 IC(t) | h=20 IC(t) | h=40 IC(t) |",
        "|---|---:|---:|---:|---:|",
    ]
    for name in signal_names:
        cells = []
        for h in HORIZONS:
            row = ic_results[name][str(h)]
            cells.append(f"{row['rank_ic_mean']} ({row['rank_ic_t']})")
        lines.append(f"| `{name}` | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## 2. 기본 후보 규칙 (`div20 > 0` 상위 5종목 · 20일 리밸런스)",
        "",
        f"- raw 진입 신호: `{raw_count}`건 (고유 신호일 `{len(entries_days)}`일), 연도별: `{yearly}`",
        f"- 0거래 연도: `{payload['primary_rule']['zero_trade_years']}`",
        f"- FLAT 가정 탐욕 진입: gap20=`{len(eff20)}`, gap40=`{len(eff40)}`",
        f"- 리밸런스 평균 회전율: `{turnover_meta['avg_turnover_per_rebalance']:.3f}`, "
        f"연환산 `{turnover_meta['annual_turnover']:.2f}`회, 예상 비용 드래그 `{turnover_meta['annual_cost_drag']*100:.2f}%/yr`",
        f"- 단순 신호 회전 드래그(0.20 슬롯 가중): `{simple_drag*100:.3f}%/yr`",
        f"- 20일 초과수익(상위 5 평균 − 102110): `{ex_mean*100:+.4f}%`, HAC t `{ex_t:.2f}`",
        "",
        "### 고정호라이즌 (`D+1 시가 → D+1+h 종가`, 비용 미반영 진단)",
        "",
        "| Horizon | mean (%) | median (%) | n |",
        "|---:|---:|---:|---:|",
    ]
    for h in HORIZONS:
        row = fixed[h]
        mean_txt = f"{row['mean_pct']:+.4f}" if math.isfinite(row["mean_pct"]) else "N/A"
        med_txt = f"{row['median_pct']:+.4f}" if math.isfinite(row["median_pct"]) else "N/A"
        lines.append(f"| t+{h} | {mean_txt} | {med_txt} | {int(row['n'])} |")
    lines += [
        "",
        "## 3. 데이터 manifest",
        f"- `pit_mcap`: `{args.pit_mcap}`",
        f"- `dart_qmj`: `{args.dart_qmj}`",
        f"- `stocks_dir`: `{args.stocks_dir}`",
        f"- `flow_cache`: `{args.flow_cache}`",
        f"- `bench_file`: `{args.bench_file}`",
    ]
    args.out_md.parent.mkdir(parents=True, exist_ok=True)
    args.out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    logger.info(
        "h024_flow_step0_complete",
        raw_entries=raw_count,
        div20_ic20=ic_results["div20"]["20"]["rank_ic_mean"],
        div20_ic20_t=ic_results["div20"]["20"]["rank_ic_t"],
    )


if __name__ == "__main__":
    main()
