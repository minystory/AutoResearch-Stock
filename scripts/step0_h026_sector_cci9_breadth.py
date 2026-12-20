"""H-026 Step0 읽기전용 진단: 섹터 ETF 동시 CCI9 A2 breadth + 069500 추세 (IS 봉인).

신규 가설 생성 규칙(`ADR-039`): `CCI9` 기반 신호 + 추가 요소 형태.
- CCI9 기반 신호: KRX 섹터 ETF 21종(신호 입력 전용, IS 일봉) 각각의 Lambert CCI(9)
  A2 상향 재돌파(`<= -100 → > -100` 및 확인 `> -50`)를 일별 집계한 동시 발생 수.
- 추가 요소: 동시 발생 breadth 임계값(`>= k`) + 고유동성 `069500`의 MA120 추세/ADTV20 필터
  (선택적으로 CoreRegime v2 `allow_new_entry` 결합).
- 진단: 신호 건수·연도별 분포·이중 카운트·고정호라이즌(`D+1 시가 → D+1+h 종가`).
- OOS `2024+` 미열람, 실험 원장 미기록(0-trial).
"""

# ruff: noqa: E501, PLR2004

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import structlog

from scripts.collect_h024_etf_step0 import CANDIDATES
from scripts.step0_h025_breadth_cci9 import (
    CCI_CONFIRM,
    MA_TREND,
    MIN_HISTORY_BARS,
    _fixed_horizon,
    _load_is_etf,
)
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

THRESHOLDS: tuple[int, ...] = (1, 2, 3, 4)
DEFAULT_SECTOR_DIR = Path("data/shared_cache/krx_etf_h024_is")
DEFAULT_BENCH = Path("data/shared_cache/krx_etf/102110.pkl")
DEFAULT_OUT_MD = Path("docs/research/h026-sector-cci9-breadth-step0-20261220.md")
DEFAULT_OUT_JSON = Path("docs/research/h026-sector-cci9-breadth-step0-20261220.json")
logger = structlog.get_logger(__name__)


def _sector_cci9_a2_count(
    sector_frames: dict[str, pd.DataFrame], bench_index: pd.DatetimeIndex
) -> tuple[pd.Series, int]:
    """섹터 ETF별 CCI9 A2 신호를 일별로 합산한 동시 발생 수와 입력 종목 수를 반환한다."""
    a2_panel: dict[str, pd.Series] = {}
    for code, frame in sector_frames.items():
        cci = compute_lambert_cci(frame, period=9).reindex(bench_index)
        a2_panel[code] = (
            cci9_a2_cross_mask(cci, confirm=CCI_CONFIRM)
            .reindex(bench_index)
            .fillna(False)
            .astype(bool)
        )
    panel = pd.DataFrame(a2_panel, index=bench_index)
    return panel.sum(axis=1).astype(int), len(a2_panel)


def main(argv: Sequence[str] | None = None) -> None:  # noqa: PLR0915
    parser = argparse.ArgumentParser(description="H-026 sector CCI9 A2 breadth Step0")
    parser.add_argument("--sector-dir", type=Path, default=DEFAULT_SECTOR_DIR)
    parser.add_argument("--bench-file", type=Path, default=DEFAULT_BENCH)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    args = parser.parse_args(list(argv) if argv is not None else None)

    bench = _load_is_etf(args.bench_file, label="102110")
    trade = _load_is_etf(args.sector_dir / "069500.pkl", label="069500")
    sector_codes = [c.code for c in CANDIDATES if c.category == "sector"]
    sector_frames: dict[str, pd.DataFrame] = {}
    for code in sector_codes:
        path = args.sector_dir / f"{code}.pkl"
        if path.is_file():
            sector_frames[code] = _load_is_etf(path, label=code)
    if len(sector_frames) < 5:
        raise SystemExit("[H-026 Step0] 섹터 ETF 입력이 부족합니다")

    count_a2, sector_count = _sector_cci9_a2_count(sector_frames, bench.index)
    count_a2 = count_a2.reindex(trade.index).fillna(0).astype(int)
    ind = compute_h021_stock_indicators(trade, cfg=H021_DEFAULT_CONFIG)
    close = pd.to_numeric(ind["close"], errors="coerce").astype(float)
    adtv = pd.to_numeric(ind["adtv20"], errors="coerce").astype(float)
    ma120 = close.rolling(MA_TREND, min_periods=MA_TREND).mean()
    tradable = ind["tradable"].fillna(False).astype(bool)
    warm = pd.Series(np.arange(len(trade)) >= MIN_HISTORY_BARS, index=trade.index, dtype=bool)
    base_ok = (adtv >= H021_MIN_ADTV) & tradable & warm & (close > ma120).fillna(False)
    snaps = evaluate_series(bench)
    regime_on = (
        pd.Series({pd.Timestamp(s.asof): bool(s.allow_new_entry) for s in snaps})
        .reindex(trade.index)
        .fillna(False)
        .astype(bool)
    )
    is_cal = bench.index[
        (bench.index >= pd.Timestamp(IS_START)) & (bench.index <= pd.Timestamp(IS_END))
    ]
    results: dict[str, Any] = {}
    for threshold in THRESHOLDS:
        raw_sig = ((count_a2 >= threshold) & base_ok).fillna(False).astype(bool)
        core_sig = (raw_sig & regime_on).fillna(False).astype(bool)
        for suffix, sig in (("trend", raw_sig), ("trend_core", core_sig)):
            name = f"k{threshold}_{suffix}"
            days = pd.DatetimeIndex(sig.index[sig.to_numpy()])
            days = days[(days >= pd.Timestamp(IS_START)) & (days <= pd.Timestamp(IS_END))]
            yearly = yearly_distribution([pd.Timestamp(d) for d in days])
            fx = _fixed_horizon(trade, list(days))
            results[name] = {
                "threshold": threshold,
                "regime_filter": suffix == "trend_core",
                "raw_signal_count": len(days),
                "yearly": {str(y): int(v) for y, v in yearly.items()},
                "zero_trade_years": zero_trade_years(yearly, 2016, 2023),
                "effective_flat_gap20": len(effective_flat_entries(list(days), is_cal, 20)),
                "effective_flat_gap40": len(effective_flat_entries(list(days), is_cal, 40)),
                "fixed_horizons": {
                    str(h): {
                        "mean_pct": round(row["mean_pct"], 4)
                        if math.isfinite(row["mean_pct"])
                        else None,
                        "median_pct": round(row["median_pct"], 4)
                        if math.isfinite(row["median_pct"])
                        else None,
                        "n": int(row["n"]),
                    }
                    for h, row in fx.items()
                },
            }

    payload = {
        "hypothesis_id": "H-026",
        "mode": "step0_is_only",
        "rule": "ADR-039 CCI9 + 추가",
        "is_start": IS_START.isoformat(),
        "is_end": IS_END.isoformat(),
        "calendar_days": len(is_cal),
        "sector_etf_count": sector_count,
        "sector_codes": sorted(sector_frames),
        "signal_definition": "sector CCI9 A2 (confirm -50) simultaneous count >= k & 069500 Close>MA120 & ADTV20>=20억",
        "variants": results,
    }
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    lines = [
        "# H-026 Step0 진단: 섹터 ETF 동시 CCI9 A2 breadth + 069500 추세 (IS 봉인)",
        "",
        "- 신규 가설 규칙: `ADR-039` — `CCI9` 기반 신호 + 추가 요소",
        f"- IS: `{IS_START.isoformat()} ~ {IS_END.isoformat()}` (`{len(is_cal)}`거래일), OOS `2024+` 미열람",
        f"- CCI9 입력: 섹터 ETF `{sector_count}`종(신호 전용), 매매 대상 `069500`(KODEX 200), 벤치 `102110`",
        "- 실험 원장 미기록(0-trial).",
        "",
        "## 1. 동시 CCI9 A2 발생 수 임계값별 진단",
        "",
        "| 규칙 | raw 신호 | 0거래 연도 | gap20 | gap40 | t+5 평균(중앙,n) | t+20 평균(중앙,n) | t+40 평균(중앙,n) |",
        "|---|---:|---|---:|---:|---|---|---|",
    ]
    for name, res in results.items():
        parts: list[str] = []
        for h in (5, 20, 40):
            row = res["fixed_horizons"][str(h)]
            mean_txt = f"{row['mean_pct']:+.3f}" if row["mean_pct"] is not None else "N/A"
            med_txt = f"{row['median_pct']:+.3f}" if row["median_pct"] is not None else "N/A"
            parts.append(f"{mean_txt} / {med_txt} / {row['n']}")
        lines.append(
            f"| `{name}` | {res['raw_signal_count']} | `{res['zero_trade_years']}` | "
            f"{res['effective_flat_gap20']} | {res['effective_flat_gap40']} | "
            + " | ".join(parts)
            + " |"
        )
    lines += ["", "## 2. 연도별 신호 분포", ""]
    for name, res in results.items():
        lines.append(f"- `{name}`: `{res['yearly']}`")
    args.out_md.parent.mkdir(parents=True, exist_ok=True)
    args.out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info(
        "h026_step0_complete",
        sector_count=sector_count,
        variants=len(results),
    )


if __name__ == "__main__":
    main()
