"""KRX 기본 엔진 레짐 필터(`CoreRegimeEngine`) IS Step0 읽기전용 진단 러너.

IS 구간(2016-04-01~2023-12-31)만 사용하며 OOS 초과 피클은 fail-closed로 중단한다.
원장(experiment_ledger.jsonl)에 기록하지 않고 1+2축(102110 단독) vs 1+2+3축(시장 폭)의
상태 분포, 전환 빈도, 연도별 방어 포착률, D->D+1 분리, 블록 순열 플라시보를 리포트한다.
"""

from __future__ import annotations

import argparse
import json
import math
import pickle
import random
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import structlog

from scripts.backfill_pit_flow import ETF_CONTAMINATION_BLOCKLIST, is_krx_common_stock_code
from src.collector.dart_qmj_pit import load_share_count_records
from src.collector.investor_flow import normalize_datetime_frame_index
from src.regime.core_regime import (
    DEFAULT_CORE_REGIME_CONFIG,
    CoreRegimeConfig,
    EngineRegime,
    RegimeSnapshot,
    compute_pit_breadth60,
    evaluate_series,
)
from src.research.flow_tier_signals import (
    IS_END,
    IS_START,
    build_tier12_baskets,
)

DEFAULT_BENCH = Path("data/shared_cache/krx_etf/102110.pkl")
DEFAULT_KQ150 = Path("data/shared_cache/krx_etf_stage0/229200.pkl")
DEFAULT_STOCKS_DIR = Path("data/shared_cache/krx_stocks_v3")
DEFAULT_PIT_MCAP = Path("data/exports/pit_mcap_h005_is.json")
DEFAULT_OUT = Path("docs/research/core-regime-step0-20261217.md")

PLACEBO_SEEDS = (7, 17, 29, 43, 59)
PRICE_COLUMNS = ("open", "high", "low", "close", "volume")
MIN_BENCH_WARMUP = 200
_MIN_RET_SAMPLES = 2
TRADING_DAYS_PER_YEAR = 252.0
YEARS_PER_DAY = 365.25
LOAD_EXCEPTIONS = (
    OSError,
    EOFError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    NotImplementedError,
    pickle.UnpicklingError,
)

logger = structlog.get_logger(__name__)


def _load_is_ohlcv(path: Path, *, label: str, min_warmup: int = 0) -> pd.DataFrame:
    """OHLCV 피클을 적재·정규화하며 IS_END 초과(OOS) 시 fail-closed로 중단한다."""
    if not path.is_file():
        raise SystemExit(f"[Step0 CoreRegime] 파일 부재({label}): {path}")
    try:
        raw = pd.read_pickle(path)
    except LOAD_EXCEPTIONS as exc:
        raise SystemExit(f"[Step0 CoreRegime] 피클 적재 실패({label}): {path} ({exc})") from exc
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        raise SystemExit(f"[Step0 CoreRegime] 유효하지 않은 DataFrame({label}): {path}")
    missing = [c for c in PRICE_COLUMNS if c not in raw.columns]
    if missing:
        raise SystemExit(f"[Step0 CoreRegime] 필수 컬럼 누락({label}): {missing}")

    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        raise SystemExit(f"[Step0 CoreRegime] 유효 날짜 없음({label}): {path}")
    if norm.index.max() > pd.Timestamp(IS_END):
        raise SystemExit(
            f"[Step0 CoreRegime] OOS 행 탐지({label}): {norm.index.max().date()} > {IS_END}"
        )
    pre_is = int((norm.index < pd.Timestamp(IS_START)).sum())
    if pre_is < min_warmup:
        raise SystemExit(f"[Step0 CoreRegime] 예열 봉 부족({label}): {pre_is} < {min_warmup}")
    out = norm.loc[:, list(PRICE_COLUMNS)].copy()
    for col in PRICE_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype(float)
    return out


def _load_stock_frames_for_baskets(
    stocks_dir: Path,
    baskets_by_day: Mapping[date, tuple[Sequence[str], Sequence[str]]],
) -> dict[str, pd.DataFrame]:
    """Tier 1~2 바스켓에 등장한 보통주만 선택 적재하며 OOS 초과 시 중단한다."""
    needed_codes: set[str] = set()
    for t1, t2 in baskets_by_day.values():
        needed_codes.update(t1)
        needed_codes.update(t2)

    frames: dict[str, pd.DataFrame] = {}
    for code in sorted(needed_codes):
        if code in ETF_CONTAMINATION_BLOCKLIST or not is_krx_common_stock_code(code):
            continue
        p = stocks_dir / f"{code}.pkl"
        if not p.is_file():
            continue
        df = _load_is_ohlcv(p, label=code, min_warmup=0)
        frames[code] = df
    return frames


def _run_length_blocks(flags: Sequence[bool]) -> list[list[bool]]:
    """연속 동일 불리언 구간(런렝스 블록)으로 분할한다."""
    if not flags:
        return []
    blocks: list[list[bool]] = []
    cur = [bool(flags[0])]
    for flag in flags[1:]:
        b = bool(flag)
        if b == cur[-1]:
            cur.append(b)
        else:
            blocks.append(cur)
            cur = [b]
    blocks.append(cur)
    return blocks


def _separation_stats(rets: pd.Series, allow_mask: pd.Series) -> dict[str, float]:
    """허용(On) vs 방어(Off) 구간의 연환산 수익·변동성·위험조정수익·하위 5% 손실을 계산한다."""
    aligned = rets.reindex(allow_mask.index).dropna()
    mask = allow_mask.reindex(aligned.index).fillna(False).astype(bool)
    r_on = aligned[mask]
    r_off = aligned[~mask]

    def _metrics(s: pd.Series) -> tuple[float, float, float, float, float]:
        if len(s) < _MIN_RET_SAMPLES:
            return (float("nan"), float("nan"), float("nan"), float("nan"), float("nan"))
        ann = float(s.mean() * TRADING_DAYS_PER_YEAR)
        vol = float(s.std(ddof=1) * math.sqrt(TRADING_DAYS_PER_YEAR))
        ratio = ann / vol if vol > 0.0 else float("nan")
        q05 = float(s.quantile(0.05))
        cum = float((1.0 + s).prod() - 1.0)
        return ann, vol, ratio, q05, cum

    on_ann, on_vol, on_sr, on_q05, on_cum = _metrics(r_on)
    off_ann, off_vol, off_sr, off_q05, off_cum = _metrics(r_off)
    return {
        "n_on": float(len(r_on)),
        "n_off": float(len(r_off)),
        "on_ann": on_ann,
        "on_vol": on_vol,
        "on_sr": on_sr,
        "on_q05": on_q05,
        "on_cum": on_cum,
        "off_ann": off_ann,
        "off_vol": off_vol,
        "off_sr": off_sr,
        "off_q05": off_q05,
        "off_cum": off_cum,
        "sr_spread": on_sr - off_sr,
        "vol_diff": off_vol - on_vol,
    }


def _block_placebo_stats(
    rets: pd.Series,
    allow_mask: pd.Series,
    seeds: Sequence[int] = PLACEBO_SEEDS,
) -> tuple[float, float, float]:
    """상태 지속기간 블록 길이를 보존한 채 순서를 섞은 5-시드 플라시보 우위를 검증한다."""
    aligned = rets.reindex(allow_mask.index).dropna()
    mask_list = allow_mask.reindex(aligned.index).fillna(False).astype(bool).tolist()
    blocks = _run_length_blocks(mask_list)
    real_stats = _separation_stats(aligned, pd.Series(mask_list, index=aligned.index))
    real_spread = float(real_stats["sr_spread"])

    placebo_spreads: list[float] = []
    for seed in seeds:
        rng = random.Random(seed)
        shuffled = list(blocks)
        rng.shuffle(shuffled)
        flat = [item for blk in shuffled for item in blk]
        st = _separation_stats(aligned, pd.Series(flat, index=aligned.index))
        placebo_spreads.append(float(st["sr_spread"]))
    return real_spread, float(np.median(placebo_spreads)), float(max(placebo_spreads))


def _profile_report_lines(
    title: str,
    snapshots: Sequence[RegimeSnapshot],
    bench_close: pd.Series,
    kq150_close: pd.Series,
) -> list[str]:
    """단일 레짐 프로파일(1+2축 또는 1+2+3축)의 IS Step0 진단 Markdown 블록을 생성한다."""
    is_snaps = [s for s in snapshots if IS_START <= s.asof <= IS_END]
    idx = pd.DatetimeIndex([pd.Timestamp(s.asof) for s in is_snaps])
    states = [s.state for s in is_snaps]
    years_span = (IS_END - IS_START).days / YEARS_PER_DAY

    state_counts = {st: states.count(st) for st in EngineRegime}
    switches = sum(1 for i in range(1, len(states)) if states[i] != states[i - 1])
    rot_yr = switches / years_span

    allow_d = pd.Series([s.allow_new_entry for s in is_snaps], index=idx, dtype=bool)
    allow_d1 = allow_d.shift(1).dropna().astype(bool)
    exp_d = pd.Series([s.max_gross_exposure for s in is_snaps], index=idx, dtype=float)
    exp_d1 = exp_d.shift(1).reindex(allow_d1.index).fillna(0.0)

    r_bench = bench_close.pct_change().reindex(allow_d1.index)
    r_kq = kq150_close.pct_change().reindex(allow_d1.index)
    st_bench = _separation_stats(r_bench, allow_d1)
    st_kq = _separation_stats(r_kq, allow_d1)
    real_sp, p_med, p_max = _block_placebo_stats(r_bench, allow_d1)

    # 연속 노출 상한 적용 시 102110 변동성·꼬리손실 안정화 진단
    scaled_ret = r_bench * exp_d1
    raw_vol = float(r_bench.std(ddof=1) * math.sqrt(TRADING_DAYS_PER_YEAR))
    scl_vol = float(scaled_ret.std(ddof=1) * math.sqrt(TRADING_DAYS_PER_YEAR))
    raw_q05 = float(r_bench.quantile(0.05))
    scl_q05 = float(scaled_ret.quantile(0.05))

    # 연도별 방어(STRESS/BEAR/CRISIS/UNKNOWN) 일수
    yearly_def: dict[int, dict[str, int]] = {}
    for s in is_snaps:
        yr = s.asof.year
        bucket = yearly_def.setdefault(yr, {"ON": 0, "STRESS": 0, "BEAR": 0, "CRISIS": 0})
        if s.allow_new_entry:
            bucket["ON"] += 1
        elif s.state == EngineRegime.STRESS:
            bucket["STRESS"] += 1
        elif s.state == EngineRegime.BEAR:
            bucket["BEAR"] += 1
        else:
            bucket["CRISIS"] += 1

    lines = [
        f"## {title}",
        "",
        f"- 표본: `{len(is_snaps)}`일 (`{is_snaps[0].asof} ~ {is_snaps[-1].asof}`)",
        f"- 상태 전환: 총 `{switches}`회 (`{rot_yr:.2f}회/yr`)",
        f"- 상태 분포: `{ {k.value: v for k, v in state_counts.items() if v > 0} }`",
        "",
        "### 연도별 국면 일수 (`ON` = NORMAL_TREND/RANGE)",
        "| Year | ON | STRESS | BEAR | CRISIS |",
        "|---|---:|---:|---:|---:|",
    ]
    for yr in sorted(yearly_def):
        d = yearly_def[yr]
        lines.append(f"| {yr} | {d['ON']} | {d['STRESS']} | {d['BEAR']} | {d['CRISIS']} |")

    lines.extend(
        [
            "",
            "### `D -> D+1` 인과적 위험·수익 분리표",
            "| 대상 | On(일) ann / vol / SR / q05 | Off(일) ann / vol / SR / q05"
            " | Off 누적(놓친 반등) | SR 스프레드(On-Off) |",
            "|---|---|---|---|---|",
            (
                f"| `102110` | {st_bench['n_on']:.0f}d: {st_bench['on_ann']:+.2%} / "
                f"{st_bench['on_vol']:.2%} / {st_bench['on_sr']:.2f} / "
                f"{st_bench['on_q05']:+.2%} | {st_bench['n_off']:.0f}d: "
                f"{st_bench['off_ann']:+.2%} / {st_bench['off_vol']:.2%} / "
                f"{st_bench['off_sr']:.2f} / {st_bench['off_q05']:+.2%} | "
                f"{st_bench['off_cum']:+.2%} | `{st_bench['sr_spread']:+.2f}` |"
            ),
            (
                f"| `229200` | {st_kq['n_on']:.0f}d: {st_kq['on_ann']:+.2%} / "
                f"{st_kq['on_vol']:.2%} / {st_kq['on_sr']:.2f} / "
                f"{st_kq['on_q05']:+.2%} | {st_kq['n_off']:.0f}d: "
                f"{st_kq['off_ann']:+.2%} / {st_kq['off_vol']:.2%} / "
                f"{st_kq['off_sr']:.2f} / {st_kq['off_q05']:+.2%} | "
                f"{st_kq['off_cum']:+.2%} | `{st_kq['sr_spread']:+.2f}` |"
            ),
            "",
            f"- **연속 `max_gross_exposure` 적용 효과 (`102110`)**: "
            f"연 변동성 `{raw_vol:.2%} -> {scl_vol:.2%}`, "
            f"하위 5% 일간손실 `{raw_q05:+.2%} -> {scl_q05:+.2%}`",
            f"- **블록 순열 플라시보 (5-시드 `102110` SR 스프레드)**: "
            f"실측 `{real_sp:+.3f}` vs 플라시보 중앙 `{p_med:+.3f}` / 최댓값 `{p_max:+.3f}`",
            "",
        ]
    )
    return lines


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="KRX CoreRegimeEngine IS Step0 진단")
    parser.add_argument("--bench", type=Path, default=DEFAULT_BENCH)
    parser.add_argument("--kq150", type=Path, default=DEFAULT_KQ150)
    parser.add_argument("--stocks-dir", type=Path, default=DEFAULT_STOCKS_DIR)
    parser.add_argument("--pit-mcap", type=Path, default=DEFAULT_PIT_MCAP)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> None:
    """IS 전용 Step0 진단을 실행하고 Markdown 리포트를 저장한다."""
    args = _parse_args(argv)
    bench = _load_is_ohlcv(args.bench, label="102110", min_warmup=MIN_BENCH_WARMUP)
    kq150 = _load_is_ohlcv(args.kq150, label="229200", min_warmup=65)

    cfg: CoreRegimeConfig = DEFAULT_CORE_REGIME_CONFIG
    snaps_12 = evaluate_series(bench, cfg=cfg, breadth_60=None)

    pit_payload = json.loads(Path(args.pit_mcap).read_text(encoding="utf-8"))
    share_recs = load_share_count_records(Path(args.pit_mcap), end=IS_END)
    unadj = {
        str(c): {date.fromisoformat(k): float(v) for k, v in m.items()}
        for c, m in pit_payload["unadjusted_closes"].items()
    }
    snap_dates = sorted({dt for m in unadj.values() for dt in m if dt >= date(2016, 1, 1)})
    baskets_by_day, _outlier_cnt = build_tier12_baskets(share_recs, unadj, snap_dates)
    stock_frames = _load_stock_frames_for_baskets(args.stocks_dir, baskets_by_day)
    breadth_60 = compute_pit_breadth60(
        stock_frames, baskets_by_day, bench.index, ma_window=cfg.breadth_ma_window
    )
    snaps_123 = evaluate_series(bench, cfg=cfg, breadth_60=breadth_60)

    cov_pct = float(breadth_60.loc[pd.Timestamp(IS_START) :].notna().mean())
    lines = [
        "# KRX 기본 엔진 레짐 필터 (`CoreRegimeEngine`) Step0 진단 리포트",
        "",
        f"- 구간: IS `{IS_START} ~ {IS_END}` (`0 trial`, 원장 무접촉, OOS 미열람)",
        f"- 3축 `breadth_60` 유효 커버리지(IS): `{cov_pct:.1%}` (적재 `{len(stock_frames)}`종목)",
        "",
    ]
    lines.extend(
        _profile_report_lines(
            "1. 프로파일 A: `1+2축 (102110 단독)`",
            snaps_12,
            bench["close"],
            kq150["close"],
        )
    )
    lines.extend(
        _profile_report_lines(
            "2. 프로파일 B: `1+2+3축 (PIT Top-100 시장 폭 포함)`",
            snaps_123,
            bench["close"],
            kq150["close"],
        )
    )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info("step0_core_regime_done", out=str(args.out))


if __name__ == "__main__":
    main()
