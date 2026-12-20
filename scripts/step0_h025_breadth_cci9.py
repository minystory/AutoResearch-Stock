"""H-025 Step0 읽기전용 진단: 섹터 브레드스·로테이션 강도 × CCI9 연동 (IS 봉인).

- 신호 입력: `data/shared_cache/krx_etf_h024_is`의 섹터 ETF 21종(IS 일봉, 매매 불가·신호 전용).
- 매매 대상/벤치: 고유동성 `102110`(TIGER 200, ADTV20 하한 충족) IS 일봉.
- 진단: 후보 규칙별 신호 건수·연도별 분포·이중 카운트·고정호라이즌(`D+1 시가 → D+1+h 종가`).
- OOS `2024+` 미열람, 실험 원장 미기록(0-trial).
"""

# ruff: noqa: E501, PLR2004, RUF001, RUF002

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import structlog

from scripts.collect_h024_etf_step0 import CANDIDATES
from src.collector.investor_flow import normalize_datetime_frame_index
from src.regime.core_regime import evaluate_series
from src.research.flow_tier_signals import IS_END, IS_START
from src.research.h019_cci_signals import compute_lambert_cci
from src.research.h021_signals import (
    H021_DEFAULT_CONFIG,
    H021_MIN_ADTV,
    cci9_a2_cross_mask,
    compute_h021_stock_indicators,
)
from src.research.step0_diagnostics import (
    effective_flat_entries,
    yearly_distribution,
    zero_trade_years,
)

HORIZONS: tuple[int, ...] = (5, 10, 20, 40)
MIN_HISTORY_BARS = 200
BREADTH_MA = 60
MA_TREND = 120
CCI_CONFIRM = -50.0
DEFAULT_SECTOR_DIR = Path("data/shared_cache/krx_etf_h024_is")
DEFAULT_BENCH = Path("data/shared_cache/krx_etf/102110.pkl")
DEFAULT_OUT_MD = Path("docs/research/h025-breadth-cci9-step0-20261220.md")
DEFAULT_OUT_JSON = Path("docs/research/h025-breadth-cci9-step0-20261220.json")
LOAD_EXCEPTIONS = (OSError, EOFError, ValueError, TypeError, KeyError, AttributeError, NotImplementedError)
logger = structlog.get_logger(__name__)


def _load_is_etf(path: Path, *, label: str) -> pd.DataFrame:
    if not path.is_file():
        raise SystemExit(f"[H-025 Step0] 파일 부재({label}): {path}")
    try:
        raw = pd.read_pickle(path)
    except LOAD_EXCEPTIONS as exc:
        raise SystemExit(f"[H-025 Step0] 피클 적재 실패({label}): {path} ({exc})") from exc
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        raise SystemExit(f"[H-025 Step0] 유효하지 않은 DataFrame({label}): {path}")
    missing = [c for c in ("open", "high", "low", "close", "volume") if c not in raw.columns]
    if missing:
        raise SystemExit(f"[H-025 Step0] 필수 컬럼 누락({label}): {missing}")
    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        raise SystemExit(f"[H-025 Step0] 유효 날짜 없음({label}): {path}")
    if norm.index.max().date() > IS_END:
        raise SystemExit(f"[H-025 Step0] OOS 행 탐지({label}): {norm.index.max().date()} > {IS_END}")
    out = norm.loc[:, ["open", "high", "low", "close", "volume"]].copy()
    for c in out.columns:
        out[c] = pd.to_numeric(out[c], errors="coerce").astype(float)
    return out[~out.index.duplicated(keep="last")].sort_index()


def _sector_breadth_panel(
    sector_frames: Mapping[str, pd.DataFrame], bench_index: pd.DatetimeIndex
) -> pd.DataFrame:
    """섹터 ETF들의 MA60 상회 비율·CCI9·동일가중 인덱스 패널을 만든다."""
    closes: dict[str, pd.Series] = {}
    cci9s: dict[str, pd.Series] = {}
    for code, frame in sector_frames.items():
        close = frame["close"].reindex(bench_index).astype(float)
        closes[code] = close
        cci = compute_lambert_cci(frame, period=9).reindex(bench_index)
        cci9s[code] = cci
    close_panel = pd.DataFrame(closes, index=bench_index)
    cci_panel = pd.DataFrame(cci9s, index=bench_index)
    ma60 = close_panel.rolling(BREADTH_MA, min_periods=BREADTH_MA).mean()
    above60 = close_panel > ma60
    # 데이터가 없는 날짜/상장 전은 NaN이 아니라 '해당 없음'으로 제외하고 비율 계산.
    breadth60 = above60.mean(axis=1)
    cci_mean = cci_panel.mean(axis=1)
    cci_above_neg100 = (cci_panel > -100.0).sum(axis=1) / cci_panel.notna().sum(axis=1).replace(0, np.nan)
    # 동일가중 섹터 인덱스(일별 수익률 평균 누적, 스케일 무관).
    rets = close_panel.pct_change(fill_method=None)
    eq_ret = rets.mean(axis=1).fillna(0.0)
    ew_index = 100.0 * (1.0 + eq_ret).cumprod()
    syn = pd.DataFrame({"high": ew_index, "low": ew_index, "close": ew_index}, index=bench_index)
    breadth_index_cci9 = compute_lambert_cci(syn, period=9)
    return pd.DataFrame(
        {
            "breadth60": breadth60,
            "breadth60_chg5": breadth60 - breadth60.shift(5),
            "cci_mean": cci_mean,
            "cci_above_neg100": cci_above_neg100,
            "ew_index": ew_index,
            "breadth_index_cci9": breadth_index_cci9,
        },
        index=bench_index,
    )


def _fixed_horizon(
    frame: pd.DataFrame,
    entries: Sequence[pd.Timestamp],
    horizons: Sequence[int] = HORIZONS,
) -> dict[int, dict[str, float]]:
    by_h: dict[int, list[float]] = {int(h): [] for h in horizons}
    pos_of = {day: i for i, day in enumerate(frame.index)}
    opens = frame["open"].astype(float)
    closes = frame["close"].astype(float)
    for day in entries:
        i = pos_of.get(day)
        if i is None or i + 1 >= len(frame):
            continue
        entry_px = float(opens.iloc[i + 1])
        if not math.isfinite(entry_px) or entry_px <= 0.0:
            continue
        for h in horizons:
            j = i + 1 + int(h)
            if j >= len(frame):
                continue
            exit_px = float(closes.iloc[j])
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
    parser = argparse.ArgumentParser(description="H-025 sector-breadth x CCI9 Step0")
    parser.add_argument("--sector-dir", type=Path, default=DEFAULT_SECTOR_DIR)
    parser.add_argument("--bench-file", type=Path, default=DEFAULT_BENCH)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    args = parser.parse_args(list(argv) if argv is not None else None)

    bench = _load_is_etf(args.bench_file, label="102110")
    sector_codes = [c.code for c in CANDIDATES if c.category == "sector"]
    sector_frames: dict[str, pd.DataFrame] = {}
    for code in sector_codes:
        path = args.sector_dir / f"{code}.pkl"
        if path.is_file():
            sector_frames[code] = _load_is_etf(path, label=code)
    if len(sector_frames) < 5:
        raise SystemExit("[H-025 Step0] 섹터 ETF 입력이 부족합니다")

    ind = compute_h021_stock_indicators(bench, cfg=H021_DEFAULT_CONFIG)
    close = pd.to_numeric(ind["close"], errors="coerce").astype(float)
    adtv = pd.to_numeric(ind["adtv20"], errors="coerce").astype(float)
    ma120 = close.rolling(MA_TREND, min_periods=MA_TREND).mean()
    cci = pd.to_numeric(ind["cci9"], errors="coerce").astype(float)
    a2 = cci9_a2_cross_mask(cci, confirm=CCI_CONFIRM)
    snaps = evaluate_series(bench)
    regime_on = (
        pd.Series({pd.Timestamp(s.asof): bool(s.allow_new_entry) for s in snaps})
        .reindex(bench.index)
        .fillna(False)
        .astype(bool)
    )
    breadth = _sector_breadth_panel(sector_frames, bench.index)
    b60 = breadth["breadth60"].reindex(bench.index)
    b_index_cci = breadth["breadth_index_cci9"].reindex(bench.index)
    b_index_a2 = cci9_a2_cross_mask(b_index_cci, confirm=CCI_CONFIRM)

    base_ok = (adtv >= H021_MIN_ADTV) & ind["tradable"].fillna(False).astype(bool)
    warmup = pd.Series(np.arange(len(bench)) >= MIN_HISTORY_BARS, index=bench.index, dtype=bool)
    trade_ok = base_ok & warmup & (close > ma120).fillna(False)
    variants: dict[str, pd.Series] = {
        "price_cci9_102110_base": (a2 & trade_ok).fillna(False).astype(bool),
        "price_cci9_102110_core": (a2 & trade_ok & regime_on).fillna(False).astype(bool),
        "price_cci9_102110_breadth50": (a2 & trade_ok & (b60 >= 0.50)).fillna(False).astype(bool),
        "price_cci9_102110_breadth50_chg": (
            a2 & trade_ok & (b60 >= 0.50) & (b60 >= b60.shift(5))
        ).fillna(False).astype(bool),
        "breadth_index_cci9_a2": (b_index_a2 & trade_ok).fillna(False).astype(bool),
        "breadth_index_cci9_a2_core": (b_index_a2 & trade_ok & regime_on).fillna(False).astype(bool),
        "breadth_regime_only": (trade_ok & (b60 >= 0.50) & regime_on).fillna(False).astype(bool),
    }
    is_cal = bench.index[
        (bench.index >= pd.Timestamp(IS_START)) & (bench.index <= pd.Timestamp(IS_END))
    ]
    results: dict[str, Any] = {}
    for name, sig in variants.items():
        days = pd.DatetimeIndex(sig.index[sig.to_numpy(dtype=bool)])
        days = days[(days >= pd.Timestamp(IS_START)) & (days <= pd.Timestamp(IS_END))]
        yearly = yearly_distribution([pd.Timestamp(d) for d in days])
        eff20 = effective_flat_entries(list(days), is_cal, 20)
        eff40 = effective_flat_entries(list(days), is_cal, 40)
        fixed = _fixed_horizon(bench, list(days))
        results[name] = {
            "raw_signal_count": len(days),
            "unique_days": len(days),
            "yearly": {str(k): int(v) for k, v in yearly.items()},
            "zero_trade_years": zero_trade_years(yearly, 2016, 2023),
            "effective_flat_gap20": len(eff20),
            "effective_flat_gap40": len(eff40),
            "fixed_horizons": {
                str(h): {
                    "mean_pct": round(row["mean_pct"], 4) if math.isfinite(row["mean_pct"]) else None,
                    "median_pct": round(row["median_pct"], 4) if math.isfinite(row["median_pct"]) else None,
                    "n": int(row["n"]),
                }
                for h, row in fixed.items()
            },
        }

    payload = {
        "hypothesis_id": "H-025",
        "mode": "step0_is_only",
        "is_start": IS_START.isoformat(),
        "is_end": IS_END.isoformat(),
        "calendar_days": len(is_cal),
        "sector_etf_count": len(sector_frames),
        "sector_codes": sorted(sector_frames),
        "breadth60_mean": round(float(b60.reindex(is_cal).mean()), 4),
        "variants": results,
    }
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# H-025 Step0 진단: 섹터 브레드스·로테이션 강도 × CCI9 연동 (IS 봉인)",
        "",
        f"- IS: `{IS_START.isoformat()} ~ {IS_END.isoformat()}` (`{len(is_cal)}`거래일), OOS `2024+` 미열람",
        f"- 신호 입력 섹터 ETF: `{len(sector_frames)}`종 (`{', '.join(sorted(sector_frames))}`) — 매매는 `102110` 전용",
        f"- `breadth60`(MA60 상회 비율) IS 평균: `{payload['breadth60_mean']:.3f}`",
        "- 실험 원장 미기록(0-trial).",
        "",
        "## 1. 후보 규칙별 신호·고정호라이즌 (`102110` D+1 시가 → D+1+h 종가)",
        "",
        "| 규칙 | raw 신호 | 0거래 연도 | gap20 | gap40 | t+5 평균(중앙,n) | t+20 평균(중앙,n) | t+40 평균(중앙,n) |",
        "|---|---:|---|---:|---:|---|---|---|",
    ]
    for name, res in results.items():
        parts = []
        for h in (5, 20, 40):
            row = res["fixed_horizons"][str(h)]
            m = f"{row['mean_pct']:+.3f}" if row["mean_pct"] is not None else "N/A"
            md = f"{row['median_pct']:+.3f}" if row["median_pct"] is not None else "N/A"
            parts.append(f"{m} / {md} / {row['n']}")
        lines.append(
            f"| `{name}` | {res['raw_signal_count']} | `{res['zero_trade_years']}` | "
            f"{res['effective_flat_gap20']} | {res['effective_flat_gap40']} | " + " | ".join(parts) + " |"
        )
    lines += ["", "## 2. 연도별 신호 분포", ""]
    for name, res in results.items():
        lines.append(f"- `{name}`: `{res['yearly']}`")
    args.out_md.parent.mkdir(parents=True, exist_ok=True)
    args.out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info("h025_step0_complete", variants=len(results), sector_count=len(sector_frames))


if __name__ == "__main__":
    main()
