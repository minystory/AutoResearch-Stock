"""H-023 Step0 읽기전용 진단: 전체 결합 신호 건수·고정호라이즌·회전율 (수익률 평가 없음)."""

# ruff: noqa: E501, PLR0915

from __future__ import annotations

import argparse
import hashlib
import math
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pandas as pd
import structlog

from src.research.flow_tier_signals import IS_END, IS_START
from src.research.h023_signals import (
    DEFAULT_BENCH_PATH,
    DEFAULT_CORE_PATH,
    DEFAULT_FX_PATH,
    DEFAULT_US_DIR,
    H023_BENCH_CODE,
    H023_CORE_CODE,
    H023_CORE_COST,
    H023_DEFAULT_CONFIG,
    H023_MA_TREND,
    H023_SATELLITE_CODES,
    H023_TOTAL_CAPITAL,
    H023_US_COST,
    H023_WITHHOLD,
    build_core_curve,
    check_h023_prefix_invariance,
    load_h023_universe_data,
)
from src.research.step0_diagnostics import (
    effective_flat_entries,
    turnover_drag_estimate,
    yearly_distribution,
    zero_trade_years,
)

HORIZONS: tuple[int, ...] = (1, 3, 5, 10, 20)
STEP0_GAP_DAYS = (20, 40)
logger = structlog.get_logger(__name__)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fixed_horizon_values(
    frames: dict[str, pd.DataFrame],
    entries: Sequence[tuple[pd.Timestamp, str]],
    horizons: Sequence[int],
) -> dict[int, dict[str, float]]:
    """단일 종목 프레임별 D+1 시가→D+1+h 종가 수익률을 통합 집계한다."""
    values: dict[int, list[float]] = {int(h): [] for h in horizons}
    for code, frame in frames.items():
        code_entries = [ts for ts, c in entries if c == code]
        if not code_entries:
            continue
        closes = frame["close"].astype(float)
        opens = frame["open"].astype(float)
        pos_of = {day: i for i, day in enumerate(frame.index)}
        for day in code_entries:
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
                    values[int(h)].append(exit_px / entry_px - 1.0)
    return {
        h: {
            "mean_pct": float(np.mean(v) * 100.0) if v else float("nan"),
            "median_pct": float(np.median(v) * 100.0) if v else float("nan"),
            "n": len(v),
        }
        for h, v in values.items()
    }


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="H-023 Step0 read-only diagnostics")
    parser.add_argument(
        "--us-dir", type=Path, default=DEFAULT_US_DIR
    )
    parser.add_argument("--fx-path", type=Path, default=DEFAULT_FX_PATH)
    parser.add_argument("--core-path", type=Path, default=DEFAULT_CORE_PATH)
    parser.add_argument("--bench-path", type=Path, default=DEFAULT_BENCH_PATH)
    parser.add_argument("--out-md", type=Path, default=Path("docs/research/h023-step0-20261219.md"))
    args = parser.parse_args(argv)

    us_paths = {code: args.us_dir / f"{code}.pkl" for code in H023_SATELLITE_CODES}
    u = load_h023_universe_data(
        us_paths=us_paths,
        fx_path=args.fx_path,
        core_path=args.core_path,
        bench_path=args.bench_path,
        cfg=H023_DEFAULT_CONFIG,
    )
    all_frames = {code: u.frames[code] for code in H023_SATELLITE_CODES}
    prefix_ok, prefix_reason = check_h023_prefix_invariance(u.frames, u.regime_on)
    is_cal = u.bench.index[(u.bench.index >= pd.Timestamp(IS_START)) & (u.bench.index <= pd.Timestamp(IS_END))]
    entries: list[tuple[pd.Timestamp, str]] = []
    yearly_by_code: dict[str, dict[int, int]] = {}
    for code in H023_SATELLITE_CODES:
        sig = u.signals[code]
        days = [pd.Timestamp(ts) for ts in sig.index[sig.to_numpy(dtype=bool)]]
        entries.extend((day, code) for day in days)
        yearly_by_code[code] = yearly_distribution(days)
    raw_total = len(entries)
    unique_days = sorted({day for day, _ in entries})
    effective_by_gap = {
        gap: effective_flat_entries(unique_days, is_cal, max_hold_days=gap)
        for gap in STEP0_GAP_DAYS
    }
    fixed = _fixed_horizon_values(all_frames, entries, HORIZONS)
    years = max((is_cal[-1] - is_cal[0]).days / 365.25, 1e-9) if len(is_cal) > 1 else 1.0
    rounds_per_year = raw_total / years
    roundtrip_cost = 2.0 * (
        H023_US_COST.commission + H023_US_COST.slippage + H023_US_COST.sell_tax
    )
    drag_all = turnover_drag_estimate(rounds_per_year, roundtrip_cost)
    weighted_drag = drag_all * 0.30
    core = build_core_curve(
        u.core_frame, is_cal, capital=35_000_000, cost=H023_CORE_COST
    )
    # MA200 워밍업 무결성: 신호는 MA200 산출 가능 이후에만 발생해야 한다.
    warmup_ok = True
    warmup_detail: list[str] = []
    for code in H023_SATELLITE_CODES:
        close = all_frames[code]["close"].astype(float)
        ma200 = close.rolling(H023_MA_TREND, min_periods=H023_MA_TREND).mean()
        first_valid = ma200.first_valid_index()
        sig_days = list(u.signals[code].index[u.signals[code].to_numpy(dtype=bool)])
        if sig_days and first_valid is not None and min(sig_days) < first_valid:
            warmup_ok = False
        warmup_detail.append(
            f"`{code}`: pre-IS rows={int((all_frames[code].index < pd.Timestamp(IS_START)).sum())}, "
            f"MA200 first={first_valid.date() if first_valid is not None else 'none'}, "
            f"first_signal={sig_days[0].date() if sig_days else 'none'}"
        )
    if not prefix_ok:
        raise SystemExit(f"[H-023 Step0] prefix invariance failed: {prefix_reason}")
    if not warmup_ok:
        raise SystemExit("[H-023 Step0] MA200 warmup integrity failed")

    lines = [
        "# H-023 Step0 읽기전용 진단 (수익률 미평가 · 원장 미기록)",
        "",
        f"- IS: `{IS_START.isoformat()} ~ {IS_END.isoformat()}` (OOS `2024+` 미열람)",
        f"- 공통 거래일: `{len(is_cal)}`일 (`{is_cal[0].date()} ~ {is_cal[-1].date()}`), 전체 로드 `{len(u.bench)}`일",
        f"- 위성 유니버스: `{', '.join(H023_SATELLITE_CODES)}`; 코어 `{H023_CORE_CODE}`; 벤치 `{H023_BENCH_CODE}`",
        f"- Prefix invariance: `{prefix_ok}` (`{prefix_reason}`)",
        f"- MA200 워밍업 무결성: `{warmup_ok}` — " + "; ".join(warmup_detail),
        "",
        "## 1. 전체 결합 신호 건수 (모든 AND 조건 동시 적용)",
        "",
        "| 종목 | raw 신호 | 연도별 분포 |",
        "|---|---:|---|",
    ]
    for code in H023_SATELLITE_CODES:
        lines.append(
            f"| `{code}` | {int(u.signals[code].sum())} | `{yearly_by_code[code]}` |"
        )
    lines.extend(
        [
            f"| **합계** | **{raw_total}** (고유 신호일 {len(unique_days)}일) | - |",
            "",
            "### 이중 카운트·연간 회전 추정",
            f"- `raw_trigger_count = {raw_total}`, `unique_signal_days = {len(unique_days)}`",
            "- FLAT 가정 탐욕 진입(`effective_flat_entries`): "
            + ", ".join(
                f"gap{gap}={len(v)}" for gap, v in effective_by_gap.items()
            ),
            f"- 0거래 연도(2016~2023): `{zero_trade_years({y: sum(v.get(y, 0) for v in yearly_by_code.values()) for y in range(2016, 2024)}, 2016, 2023)}`",
            f"- 연환산 신호 회전: `{rounds_per_year:.2f}`회/yr; 위성 왕복 비용 추정 `{roundtrip_cost:.4%}`; "
            f"전체 신호 단순 드래그 `{drag_all:.2%}/yr` (위성 30% 배분 시 `{weighted_drag:.2%}/yr`, 보수적 상한)",
            "",
            "## 2. 고정호라이즌 진단 (`D+1 시가 → D+1+h 종가`, 비용 미반영, 진단 전용)",
            "",
            "| Horizon | mean (%) | median (%) | n |",
            "|---:|---:|---:|---:|",
        ]
    )
    for h in HORIZONS:
        row = fixed[h]
        lines.append(
            f"| t+{h} | {row['mean_pct']:+.4f} | {row['median_pct']:+.4f} | {int(row['n'])} |"
        )
    lines.extend(
        [
            "",
            "## 3. 코어 슬리브·데이터 manifest",
            f"- 코어 `{H023_CORE_CODE}` `qty={core.qty}`, 잔여현금 `{core.cash:.0f}`, 초기 매수비용 `{core.fees}`원",
            f"- 코어 시작 평가액 `{float(core.equity.iloc[0]):,.0f}`원 → 종료 `{float(core.equity.iloc[-1]):,.0f}`원 (가격 변동만, 수익률 판정은 공식 Stage 1)",
            f"- 비용 규약: US 위성 commission `{H023_US_COST.commission:.4%}`(수수료 0.01% + FX 0.10%), slippage `{H023_US_COST.slippage:.4%}`, sell_tax 0; "
            f"원천징수 `{H023_WITHHOLD:.0%}`; 코어 commission `{H023_CORE_COST.commission:.4%}`, slippage `{H023_CORE_COST.slippage:.4%}`, sell_tax 0",
            f"- 초기 자본: 총 `{H023_TOTAL_CAPITAL:,}`원 = 코어 70% + 위성 30%",
            "- 입력 SHA-256:",
        ]
    )
    for label, path in [
        *[(c, us_paths[c]) for c in H023_SATELLITE_CODES],
        ("KRW_FX", args.fx_path),
        (H023_CORE_CODE, args.core_path),
        (H023_BENCH_CODE, args.bench_path),
    ]:
        lines.append(f"  - `{label}` `{path}`: `{_sha256(path)}`")
    args.out_md.parent.mkdir(parents=True, exist_ok=True)
    args.out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info(
        "h023_step0_complete",
        out=str(args.out_md),
        raw_total=raw_total,
        unique_days=len(unique_days),
        prefix_ok=prefix_ok,
        warmup_ok=warmup_ok,
        yearly=yearly_by_code,
        effective={gap: len(v) for gap, v in effective_by_gap.items()},
        fixed=fixed,
    )


if __name__ == "__main__":
    main()
