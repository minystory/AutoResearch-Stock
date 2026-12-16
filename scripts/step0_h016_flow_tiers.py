"""H-016 후보(Track E ETF 2슬롯 / Track S Tier 1~2 4슬롯) Step0 읽기전용 러너.

IS 구간(2016-04-01~2023-12-31)만 사용하며 OOS 초과 피클은 fail-closed로 중단한다.
원장(experiment_ledger.jsonl)에 기록하지 않고 신호 빈도·무신호 연도·유동성/분할
익절 가능률·고정호라이즌 ATR 배수 분포만 리포트한다.
"""

from __future__ import annotations

import argparse
import json
import math
import pickle
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import structlog

from scripts.backfill_pit_flow import ETF_CONTAMINATION_BLOCKLIST, is_krx_common_stock_code
from src.collector.dart_qmj_pit import load_qmj_pit_records, load_share_count_records
from src.collector.investor_flow import load_flow_cache_slice, normalize_datetime_frame_index
from src.research.flow_tier_signals import (
    CAPITAL,
    HORIZONS,
    IS_END,
    IS_START,
    MAX_HOLD_DAYS,
    PARTICIPATION_CAP,
    TRACK_S_MAX_SLOTS,
    TRACK_S_SLOT_CAPITAL,
    WARMUP_BARS,
    StockCandidate,
    atr_multiple_horizon_diag,
    build_tier12_baskets,
    compute_basket_flow_regime,
    compute_stock_entry_candidates,
    etf_flow_entry_bars,
    index_qmj_by_code,
)
from src.research.step0_diagnostics import (
    effective_flat_entries,
    turnover_drag_estimate,
    yearly_distribution,
    zero_trade_years,
)

DEFAULT_ETF_069500 = Path("data/shared_cache/krx_etf/069500.pkl")
DEFAULT_ETF_229200 = Path("data/shared_cache/krx_etf_stage0/229200.pkl")
DEFAULT_BENCH = Path("data/shared_cache/krx_etf/102110.pkl")
DEFAULT_STOCKS_DIR = Path("data/shared_cache/krx_stocks_v3")
DEFAULT_FLOW_CACHE = Path("data/flow_cache_oos")
DEFAULT_PIT_MCAP = Path("data/exports/pit_mcap_h005_is.json")
DEFAULT_DART_QMJ = Path("data/exports/dart_pit_qmj_h005_is.json")
DEFAULT_OUT = Path("docs/research/h016-step0-20261216.md")

ETF_ROUNDTRIP_COST = 0.0043
STOCK_AVG_ROUNDTRIP_COST = 0.0068
GO_MIN_EFFECTIVE = 60
YEARS_PER_DAY = 365.25
PRICE_COLUMNS = ("open", "high", "low", "close", "volume")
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


def _load_is_sealed_ohlcv(path: Path, *, label: str, min_warmup: int = WARMUP_BARS) -> pd.DataFrame:
    """OHLCV 피클을 적재·정규화하며 IS_END 초과(OOS) 및 예열 부족 시 즉시 중단한다."""
    if not path.is_file():
        raise SystemExit(f"[Step0 H-016] 피클 파일 부재({label}): {path}")
    try:
        raw = pd.read_pickle(path)
    except LOAD_EXCEPTIONS as exc:
        raise SystemExit(f"[Step0 H-016] 피클 적재 실패({label}): {path} ({exc})") from exc
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        raise SystemExit(f"[Step0 H-016] 유효하지 않은 DataFrame({label}): {path}")
    missing = [col for col in PRICE_COLUMNS if col not in raw.columns]
    if missing:
        raise SystemExit(f"[Step0 H-016] 필수 컬럼 누락({label}): {missing}")

    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        raise SystemExit(f"[Step0 H-016] 유효 날짜 없음({label}): {path}")
    if norm.index.max() > pd.Timestamp(IS_END):
        raise SystemExit(
            f"[Step0 H-016] OOS 행 탐지({label}): {norm.index.max().date()} > {IS_END}"
        )
    pre_is = int((norm.index < pd.Timestamp(IS_START)).sum())
    if pre_is < min_warmup:
        raise SystemExit(f"[Step0 H-016] 예열 봉 부족({label}): {pre_is} < {min_warmup}")
    out = norm.loc[:, list(PRICE_COLUMNS)].copy()
    for col in PRICE_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype(float)
    return out


def _load_stock_frame_is(path: Path) -> pd.DataFrame | None:
    """개별주 피클을 적재하며 OOS 포함 시 즉시 중단, 손상 시 None을 반환한다."""
    try:
        raw = pd.read_pickle(path)
    except (
        OSError,
        EOFError,
        ValueError,
        TypeError,
        AttributeError,
        pickle.UnpicklingError,
    ) as exc:
        logger.warning("corrupt_stock_pickle", path=str(path), error=str(exc))
        return None
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        return None
    if any(col not in raw.columns for col in PRICE_COLUMNS):
        return None
    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        return None
    if norm.index.max() > pd.Timestamp(IS_END):
        raise SystemExit(f"[Step0 H-016] 개별주 OOS 탐지: {path} ({norm.index.max().date()})")
    out = norm.loc[:, list(PRICE_COLUMNS)].copy()
    for col in PRICE_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype(float)
    return out


def _effective_track_s_entries(
    candidates_by_day: Mapping[pd.Timestamp, Sequence[StockCandidate]],
    stock_frames: Mapping[str, pd.DataFrame],
    calendar: pd.DatetimeIndex,
    *,
    max_slots: int = TRACK_S_MAX_SLOTS,
    slot_capital: float = TRACK_S_SLOT_CAPITAL,
) -> tuple[list[tuple[pd.Timestamp, str]], dict[str, int]]:
    """4슬롯 상한·고정 보유기간 상한 가정 하 Track S 유효 진입과 분할 익절 가능률을 측정한다."""
    order = {day: i for i, day in enumerate(calendar)}
    active_until: dict[str, int] = {}
    accepted: list[tuple[pd.Timestamp, str]] = []
    diags = {
        "slot_full_skipped": 0,
        "already_held_skipped": 0,
        "no_next_bar": 0,
        "high_price_qty0": 0,
        "split_impossible_qty1": 0,
        "split_ok": 0,
    }

    for day in sorted(candidates_by_day):
        pos = order.get(day)
        if pos is None:
            continue
        active_until = {c: end_p for c, end_p in active_until.items() if end_p > pos}
        for cand in candidates_by_day[day]:
            if cand.code in active_until:
                diags["already_held_skipped"] += 1
                continue
            if len(active_until) >= max_slots:
                diags["slot_full_skipped"] += 1
                continue
            df = stock_frames.get(cand.code)
            if df is None or day not in df.index:
                continue
            idx_pos = int(df.index.get_loc(day))
            if idx_pos + 1 >= len(df):
                diags["no_next_bar"] += 1
                continue
            next_open = float(df["open"].iloc[idx_pos + 1])
            if not math.isfinite(next_open) or next_open <= 0.0:
                diags["no_next_bar"] += 1
                continue
            cap = min(slot_capital, PARTICIPATION_CAP * cand.adtv20_d)
            qty = math.floor(cap / next_open)
            if qty <= 0:
                diags["high_price_qty0"] += 1
                continue
            if qty // 2 == 0:
                diags["split_impossible_qty1"] += 1
            else:
                diags["split_ok"] += 1
            active_until[cand.code] = pos + MAX_HOLD_DAYS
            accepted.append((day, cand.code))
    return accepted, diags


def _format_horizon_lines(diag: Mapping[int, Mapping[str, Any]]) -> list[str]:
    """고정호라이즌 수익률 및 ATR 배수 분포 표 행을 만든다."""
    lines = [
        "| Horizon | n | 평균 수익 | 중앙 수익 | 평균 ATR | 중앙 ATR | >=2.5xATR |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for h in HORIZONS:
        row = diag[int(h)]
        lines.append(
            f"| t+{h} | {row['n']} | {row['ret_mean']:+.3%} | {row['ret_median']:+.3%} | "
            f"{row['atr_mean']:+.2f}x | {row['atr_median']:+.2f}x | {row['pct_ge_2_5atr']:.1%} |"
        )
    return lines


def _load_universe_panels(
    args: argparse.Namespace,
) -> tuple[
    dict[date, tuple[list[str], list[str]]],
    int,
    dict[str, pd.DataFrame],
    dict[str, pd.DataFrame],
]:
    """PIT 시총 바스켓·개별주 OHLCV·KIS 수급 패널을 인과적으로 적재한다."""
    pit_payload = json.loads(Path(args.pit_mcap).read_text(encoding="utf-8"))
    share_recs = load_share_count_records(Path(args.pit_mcap), end=IS_END)
    unadj = {
        str(c): {date.fromisoformat(k): float(v) for k, v in m.items()}
        for c, m in pit_payload["unadjusted_closes"].items()
    }
    snap_dates = sorted({dt for m in unadj.values() for dt in m if dt >= date(2016, 1, 1)})
    baskets, dropped_shares = build_tier12_baskets(share_recs, unadj, snap_dates)
    universe_codes = sorted({c for t1, t2 in baskets.values() for c in (*t1, *t2)})

    stock_frames: dict[str, pd.DataFrame] = {}
    flow_frames: dict[str, pd.DataFrame] = {}
    for code in universe_codes:
        if not is_krx_common_stock_code(code) or code in ETF_CONTAMINATION_BLOCKLIST:
            continue
        sp = Path(args.stocks_dir) / f"{code}.pkl"
        if sp.exists():
            sf = _load_stock_frame_is(sp)
            if sf is not None:
                stock_frames[code] = sf
        fdf = load_flow_cache_slice(code, date(2016, 1, 1), IS_END, cache_dir=str(args.flow_cache))
        if fdf is not None and not fdf.empty:
            flow_frames[code] = fdf
    return baskets, dropped_shares, stock_frames, flow_frames


def _build_report_lines(report: Mapping[str, Any]) -> list[str]:
    """Step0 마크다운 리포트 라인을 생성한다."""
    years = float(report["years"])
    e_raw = report["track_e_raw"]
    e_eff = report["track_e_eff"]
    e_go_str = "GO" if report["e_go"] else "NOGO"
    s_go_str = "GO" if report["s_go"] else "NOGO"
    return [
        "# H-016 후보(Track E ETF / Track S Tier 1~2) Step0 타당성 점검",
        "",
        f"- 범위: IS `{IS_START} ~ {IS_END}` ({years:.2f}년, OOS 미열람, 원장 미기록)",
        f"- PIT 주식수 이상치 제거: `{report['dropped_shares']}`건 (`005930` 초기 누락)",
        (
            f"- Tier 1~2 수급 레짐 활성: `{report['regime_pct']:.1%}`, "
            f"일별 최소 가용 비율 근사 `{report['cov_min']:.1%}`"
        ),
        "",
        "## 1. Track E (`069500` + `229200` 2슬롯 + Tier 1~2 수급 레짐)",
        f"- 판정: **{e_go_str}** (`effective = {report['e_eff_n']}`, 무신호 `{report['e_zero']}`)",
        f"- raw: `069500` {len(e_raw['069500'])} / `229200` {len(e_raw['229200'])}",
        f"- effective: `069500` {len(e_eff['069500'])} / `229200` {len(e_eff['229200'])}",
        f"- 연 회전 `{report['e_rot']:.2f}회`, 예상 비용 드래그 `{report['e_drag']:.2%}/yr`",
        f"- 연도별 분포: `{report['e_yearly']}`",
        "",
        "### Track E 고정호라이즌 진단 (합산)",
        *_format_horizon_lines(report["e_h_all"]),
        "",
        "### Track E 고정호라이즌 (`069500` 단독)",
        *_format_horizon_lines(report["e_h_069500"]),
        "",
        "### Track E 고정호라이즌 (`229200` 단독)",
        *_format_horizon_lines(report["e_h_229200"]),
        "",
        f"## 2. Track S (`Tier 1~2` 4슬롯, 자본 {CAPITAL:,}원 / {TRACK_S_SLOT_CAPITAL:,}원)",
        f"- 판정: **{s_go_str}** (`effective = {report['s_eff_n']}`, 무신호 `{report['s_zero']}`)",
        f"- 후보 카운트: `{report['s_cand_counts']}`, 슬롯/분할 진단: `{report['s_diags']}`",
        f"- 연 회전 `{report['s_rot']:.2f}회`, 예상 비용 드래그 `{report['s_drag']:.2%}/yr`",
        f"- 연도별 분포: `{report['s_yearly']}`",
        "",
        "### Track S 고정호라이즌 진단",
        *_format_horizon_lines(report["s_h_all"]),
    ]


def run_step0(args: argparse.Namespace) -> Path:
    """Step0 전체 분석을 실행하고 마크다운 리포트를 기록한다(원장 무접촉)."""
    etf_frames = {
        "069500": _load_is_sealed_ohlcv(args.etf_069500, label="069500"),
        "229200": _load_is_sealed_ohlcv(args.etf_229200, label="229200"),
    }
    bench = _load_is_sealed_ohlcv(args.bench_file, label="102110")
    is_cal = bench.index[
        (bench.index >= pd.Timestamp(IS_START)) & (bench.index <= pd.Timestamp(IS_END))
    ]
    years = (IS_END - IS_START).days / YEARS_PER_DAY
    baskets, dropped_shares, stock_frames, flow_frames = _load_universe_panels(args)
    regime = compute_basket_flow_regime(flow_frames, baskets, bench.index)

    track_e_raw: dict[str, list[pd.Timestamp]] = {}
    track_e_eff: dict[str, list[pd.Timestamp]] = {}
    for code, df in etf_frames.items():
        mask = etf_flow_entry_bars(df, regime)
        in_is = (df.index >= pd.Timestamp(IS_START)) & (df.index <= pd.Timestamp(IS_END))
        raw_days = [pd.Timestamp(d) for d in df.index[(mask & in_is).to_numpy(dtype=bool)]]
        track_e_raw[code] = raw_days
        track_e_eff[code] = effective_flat_entries(raw_days, df.index, MAX_HOLD_DAYS)

    e_eff_all = [(d, code) for code, days in track_e_eff.items() for d in days]
    e_raw_all = [(d, code) for code, days in track_e_raw.items() for d in days]
    e_yearly = yearly_distribution([d for d, _ in e_eff_all])
    e_zero = zero_trade_years(e_yearly, IS_START.year, IS_END.year)
    e_rot = len(e_eff_all) / years

    qmj_by_code = index_qmj_by_code(load_qmj_pit_records(args.dart_qmj, end=IS_END))
    candidates_by_day, s_cand_counts = compute_stock_entry_candidates(
        stock_frames,
        flow_frames,
        baskets,
        qmj_by_code,
        is_cal,
        start=pd.Timestamp(IS_START),
        end=pd.Timestamp(IS_END),
    )
    s_eff, s_diags = _effective_track_s_entries(candidates_by_day, stock_frames, is_cal)
    s_yearly = yearly_distribution([d for d, _ in s_eff])
    s_zero = zero_trade_years(s_yearly, IS_START.year, IS_END.year)
    s_rot = len(s_eff) / years

    s_raw_entries = [(d, c.code) for d, clist in candidates_by_day.items() for c in clist]
    regime_is = regime.loc[
        (regime.index >= pd.Timestamp(IS_START)) & (regime.index <= pd.Timestamp(IS_END))
    ]
    report = {
        "years": years,
        "dropped_shares": dropped_shares,
        "regime_pct": float(regime_is["regime_ok"].mean()),
        "cov_min": float(regime_is["n_avail"].min() / regime_is["n_basket"].clip(lower=1).max()),
        "track_e_raw": track_e_raw,
        "track_e_eff": track_e_eff,
        "e_eff_n": len(e_eff_all),
        "e_zero": e_zero,
        "e_go": len(e_eff_all) >= GO_MIN_EFFECTIVE and not e_zero,
        "e_rot": e_rot,
        "e_drag": turnover_drag_estimate(e_rot, ETF_ROUNDTRIP_COST),
        "e_yearly": e_yearly,
        "e_h_all": atr_multiple_horizon_diag(etf_frames, e_raw_all),
        "e_h_069500": atr_multiple_horizon_diag(
            etf_frames, [(d, "069500") for d in track_e_raw["069500"]]
        ),
        "e_h_229200": atr_multiple_horizon_diag(
            etf_frames, [(d, "229200") for d in track_e_raw["229200"]]
        ),
        "s_eff_n": len(s_eff),
        "s_zero": s_zero,
        "s_go": len(s_eff) >= GO_MIN_EFFECTIVE and not s_zero,
        "s_cand_counts": s_cand_counts,
        "s_diags": s_diags,
        "s_rot": s_rot,
        "s_drag": turnover_drag_estimate(s_rot, STOCK_AVG_ROUNDTRIP_COST),
        "s_yearly": s_yearly,
        "s_h_all": atr_multiple_horizon_diag(stock_frames, s_raw_entries),
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(_build_report_lines(report)) + "\n", encoding="utf-8")
    return out_path


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """CLI 인자를 파싱한다."""
    parser = argparse.ArgumentParser(description="H-016 Track E/S Step0 진단")
    parser.add_argument("--etf-069500", type=Path, default=DEFAULT_ETF_069500)
    parser.add_argument("--etf-229200", type=Path, default=DEFAULT_ETF_229200)
    parser.add_argument("--bench-file", type=Path, default=DEFAULT_BENCH)
    parser.add_argument("--stocks-dir", type=Path, default=DEFAULT_STOCKS_DIR)
    parser.add_argument("--flow-cache", type=Path, default=DEFAULT_FLOW_CACHE)
    parser.add_argument("--pit-mcap", type=Path, default=DEFAULT_PIT_MCAP)
    parser.add_argument("--dart-qmj", type=Path, default=DEFAULT_DART_QMJ)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> None:
    """CLI 진입점."""
    args = _parse_args(argv)
    run_step0(args)


if __name__ == "__main__":
    main()
