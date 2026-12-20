"""H-021 Stage 2 전 구간·홀드아웃 OOS 1-Run 러너 (동결 전략 코드 0줄 수정)."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
import structlog

from scripts.run_h017 import _json_safe, _round_or_none
from scripts.run_h019 import _regime_trade_breakdown, _sortino_ratio
from scripts.run_h021 import (
    ARM_NAME,
    HYPOTHESIS_ID,
    _git_commit,
    _sha256_file,
    _verify_execution_g0_h021,
)
from src.collector.dart_qmj_pit import (
    QmjPitRecord,
    _qmj_sort_key,
    _resolve_ttm_value,
    compute_pit_mcap_universe,
    load_qmj_pit_records,
    load_share_count_records,
)
from src.collector.investor_flow import load_flow_cache_slice, normalize_datetime_frame_index
from src.regime.core_regime import DEFAULT_CORE_REGIME_CONFIG, evaluate_series
from src.research.allocator_validation import compute_residual_attribution
from src.research.h017_core import (
    BLOCK_DAYS,
    CAPITAL,
    COMMISSION,
    PRICE_COLUMNS,
    PURGE_DAYS,
    SLIPPAGE,
    H017Config,
    H017Cost,
    PortfolioRunResult,
    RunSpec,
    run_portfolio,
    strategy_fingerprint,
)
from src.research.h021_signals import (
    H021_CCI_CONFIRM_LEVEL,
    H021_CCI_LEVEL,
    H021_DEFAULT_CONFIG,
    H021_FLOW_WINDOW,
    H021_FRESHNESS_DAYS,
    H021_LOAD_EXCEPTIONS,
    H021_MA_SLOPE_LAG,
    H021_MIN_ADTV,
    H021_MIN_HISTORY_BARS,
    H021_PIT_TOP_N,
    H021_RSI2_WINDOW,
    H021_SELL_TAX,
    H021_VALUE_SNAPSHOT_START,
    H021UniverseData,
    build_h021_signal_mask,
    check_h021_prefix_invariance,
    compute_flow20_ratio,
    compute_h021_stock_indicators,
)
from src.research.validation_v2 import (
    append_experiment_ledger,
    count_ledger_trials,
    deflated_sharpe_ratio,
    evaluate_block_wfo,
)

STAGE2_START = date(2016, 4, 1)
STAGE2_END = date(2026, 12, 2)
HOLDOUT_START = date(2024, 1, 1)
STAGE2_SNAPSHOT_END = date(2026, 11, 16)
STAGE2_MIN_DSR = 0.95
STAGE2_MIN_WFO_RATIO = 5.0 / 8.0
STAGE2_MIN_WFO_BLOCKS = 8
MIN_HOLDOUT_SHARPE = 0.50
MIN_HOLDOUT_DAYS = 2
MIN_BENCH_WARMUP_BARS = 65

DEFAULT_BENCH = Path("data/shared_cache/krx_etf_oos/102110.pkl")
DEFAULT_STOCKS_DIR = Path("data/shared_cache/krx_stocks_oos_v3")
DEFAULT_FLOW_CACHE = Path("data/flow_cache_oos")
DEFAULT_PIT_MCAP = Path("data/exports/pit_mcap_h021_full.json")
DEFAULT_DART_QMJ = Path("data/exports/dart_pit_qmj_h021_full.json")
DEFAULT_OUT_MD = Path("docs/research/h021-stage2-20261220.md")
DEFAULT_OUT_JSON = Path("docs/research/h021-stage2-20261220.json")
DEFAULT_LEDGER = Path("docs/research/experiment_ledger.jsonl")

FROZEN_STRATEGY_SHA256 = "0e4c766f675e58d536cc77821e1c99700df21c07c3da67b6cb68b5b6f000ef45"
FROZEN_STAGE1_RUNNER_SHA256 = (
    "27b93bc459a05f5693f9c163cf3bd8577ef82da3af543ce28fab9d4b2a401b2d"
)
FROZEN_SNAPSHOT_END = date(2023, 11, 16)
_FRAME_LOAD_EXCEPTIONS = (*H021_LOAD_EXCEPTIONS, IndexError, pd.errors.ParserError)
logger = structlog.get_logger(__name__)


def _config_fingerprint() -> str:
    """Stage 1 원장에 기록된 H-021 설정 지문과 동일한 형식의 SHA-256을 계산한다."""
    cfg = H021_DEFAULT_CONFIG
    strat_fp = strategy_fingerprint(cfg)
    return hashlib.sha256(
        json.dumps(
            {
                "hypothesis": HYPOTHESIS_ID,
                "strategy_fp": strat_fp,
                "sell_tax": H021_SELL_TAX,
                "cci_level": H021_CCI_LEVEL,
                "cci_confirm": H021_CCI_CONFIRM_LEVEL,
                "filters": "bp60_flow20ex80_rsi2ratio50_trend_regime_exp60",
                "core_regime": DEFAULT_CORE_REGIME_CONFIG.stress_min_hv20,
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()


def _load_stage2_frame(
    path: Path,
    *,
    label: str,
    required_columns: tuple[str, ...] = PRICE_COLUMNS,
    end: date = STAGE2_END,
) -> tuple[pd.DataFrame, int]:
    """Stage 2 고정 종료일 이하만 적재하고 잘라낸 종료일 초과 행 수를 반환한다."""
    if not path.is_file():
        raise SystemExit(f"[H-021 Stage2] 입력 파일 부재({label}): {path}")
    try:
        raw = pd.read_pickle(path)
    except _FRAME_LOAD_EXCEPTIONS as exc:
        raise SystemExit(f"[H-021 Stage2] 피클 적재 실패({label}): {path} ({exc})") from exc
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        raise SystemExit(f"[H-021 Stage2] 유효하지 않은 DataFrame({label}): {path}")
    missing = [col for col in required_columns if col not in raw.columns]
    if missing:
        raise SystemExit(f"[H-021 Stage2] 필수 컬럼 누락({label}): {missing}")
    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        raise SystemExit(f"[H-021 Stage2] 유효 날짜 없음({label}): {path}")
    cutoff = pd.Timestamp(end)
    trimmed = int((norm.index > cutoff).sum())
    sealed = norm.loc[norm.index <= cutoff]
    if sealed.empty:
        raise SystemExit(f"[H-021 Stage2] 종료일 이하 데이터 없음({label}): {path}")
    out = sealed.loc[:, list(required_columns)].copy()
    for col in required_columns:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype(float)
    return out[~out.index.duplicated(keep="last")].sort_index(), trimmed


def _load_stock_frame_stage2(
    path: Path, *, end: date = STAGE2_END
) -> tuple[pd.DataFrame | None, int]:
    """개별주 피클을 종료일 인과 절단으로 적재하며 손상 시 None과 0을 반환한다."""
    try:
        raw = pd.read_pickle(path)
    except _FRAME_LOAD_EXCEPTIONS:
        return None, 0
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        return None, 0
    if any(col not in raw.columns for col in PRICE_COLUMNS):
        return None, 0
    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        return None, 0
    cutoff = pd.Timestamp(end)
    trimmed = int((norm.index > cutoff).sum())
    sealed = norm.loc[norm.index <= cutoff].copy()
    if sealed.empty:
        return None, trimmed
    out = sealed[~sealed.index.duplicated(keep="last")].sort_index()
    return out, trimmed


def _frame_panel(
    cols: Mapping[str, pd.Series], cal: pd.DatetimeIndex, codes: list[str], dtype: Any
) -> pd.DataFrame:
    return pd.DataFrame(cols).reindex(index=cal, columns=codes).astype(dtype)


def _daily_factor(
    panel: pd.DataFrame, cal: pd.DatetimeIndex, row_idx: np.ndarray, codes: list[str]
) -> pd.DataFrame:
    mat = panel.reindex(columns=codes).to_numpy(dtype=float)
    rows: list[np.ndarray] = []
    for r in row_idx:
        if r >= 0:
            rows.append(mat[int(r)])
        else:
            rows.append(np.full(len(codes), np.nan))
    return pd.DataFrame(np.vstack(rows), index=cal, columns=codes)


def _check_frozen_files() -> dict[str, str]:
    """동결된 H-021 신호 모듈과 Stage 1 러너의 SHA-256을 검증한다."""
    strategy_path = Path("src/research/h021_signals.py")
    runner_path = Path("scripts/run_h021.py")
    actual_strategy = _sha256_file(strategy_path)
    actual_runner = _sha256_file(runner_path)
    if actual_strategy != FROZEN_STRATEGY_SHA256:
        raise SystemExit("[H-021 Stage2] 동결 신호 코드 해시 불일치")
    if actual_runner != FROZEN_STAGE1_RUNNER_SHA256:
        raise SystemExit("[H-021 Stage2] 동결 Stage 1 러너 해시 불일치")
    return {
        "src/research/h021_signals.py": actual_strategy,
        "scripts/run_h021.py": actual_runner,
    }


def _find_stage1_row(ledger: Path) -> dict[str, Any]:
    """원장에서 H-021 Stage 1 PASS 행을 찾고 Stage 2 중복 평가를 차단한다."""
    if not ledger.exists():
        raise SystemExit("[H-021 Stage2] 원장 파일이 없습니다")
    rows = [
        json.loads(line)
        for line in ledger.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    h_rows = [row for row in rows if row.get("hypothesis_id") == HYPOTHESIS_ID]
    stage1_rows = [row for row in h_rows if row.get("mode") == "is_only"]
    stage2_rows = [row for row in h_rows if row.get("mode") != "is_only"]
    if len(stage1_rows) != 1:
        raise SystemExit("[H-021 Stage2] Stage 1 원장 행이 정확히 1개가 아닙니다")
    if stage2_rows:
        raise SystemExit("[H-021 Stage2] H-021 Stage 2는 이미 평가되었습니다")
    row = stage1_rows[0]
    if not bool(row.get("stage1_passed")):
        raise SystemExit("[H-021 Stage2] 사전 Stage 1 PASS 기록이 없습니다")
    if row.get("config_fingerprint") != _config_fingerprint():
        raise SystemExit("[H-021 Stage2] Stage 1 config fingerprint와 불일치")
    if row.get("arm_name", row.get("arm")) != ARM_NAME:
        raise SystemExit("[H-021 Stage2] Stage 1 arm_name과 불일치")
    if row.get("failures"):
        raise SystemExit("[H-021 Stage2] Stage 1 failures가 비어 있지 않습니다")
    return cast(dict[str, Any], row)


def load_h021_stage2_universe(  # noqa: PLR0912, PLR0913, PLR0915
    *,
    bench_file: Path,
    pit_mcap: Path,
    dart_qmj: Path,
    stocks_dir: Path,
    flow_cache: Path,
    cfg: H017Config = H021_DEFAULT_CONFIG,
    end: date = STAGE2_END,
    snapshot_end: date = STAGE2_SNAPSHOT_END,
) -> tuple[H021UniverseData, dict[str, Any]]:
    """전 구간 PIT 유니버스·QMJ B/P·수급·CCI9 A2·CoreRegime v2 신호를 인과적으로 적재한다."""
    bench, bench_trimmed = _load_stage2_frame(bench_file, label="102110", end=end)
    trimmed_total = bench_trimmed
    pre_start = int((bench.index < pd.Timestamp(STAGE2_START)).sum())
    if pre_start < MIN_BENCH_WARMUP_BARS:
        raise SystemExit(
            f"[H-021 Stage2] 벤치 예열 봉 부족: {pre_start} < {MIN_BENCH_WARMUP_BARS}"
        )
    if not pit_mcap.is_file():
        raise SystemExit(f"[H-021 Stage2] PIT MCap 파일 부재: {pit_mcap}")
    if not dart_qmj.is_file():
        raise SystemExit(f"[H-021 Stage2] DART QMJ 파일 부재: {dart_qmj}")

    pit_payload = json.loads(pit_mcap.read_text(encoding="utf-8"))
    unadj = {
        str(c): {date.fromisoformat(k): float(v) for k, v in m.items()}
        for c, m in pit_payload["unadjusted_closes"].items()
    }
    share_records = load_share_count_records(pit_mcap, end=end)
    qmj_records: list[QmjPitRecord] = load_qmj_pit_records(dart_qmj, end=end)
    qmj_by_code: dict[str, list[QmjPitRecord]] = defaultdict(list)
    for rec in qmj_records:
        qmj_by_code[rec.code].append(rec)
    for recs in qmj_by_code.values():
        recs.sort(key=_qmj_sort_key)

    stock_frames: dict[str, pd.DataFrame] = {}
    corrupt_files = 0
    missing_files = 0
    for code in unadj:
        path = stocks_dir / f"{code}.pkl"
        if not path.is_file():
            missing_files += 1
            continue
        sf, trimmed = _load_stock_frame_stage2(path, end=end)
        trimmed_total += trimmed
        if sf is not None:
            stock_frames[code] = sf
        else:
            corrupt_files += 1

    snap_dates = sorted(
        {
            dt
            for m in unadj.values()
            for dt in m
            if H021_VALUE_SNAPSHOT_START <= dt <= snapshot_end
        }
    )
    if not snap_dates:
        raise SystemExit("[H-021 Stage2] PIT MCap 스냅샷 날짜가 없습니다")
    pit = compute_pit_mcap_universe(
        share_records,
        unadj,
        snap_dates,
        top_n=H021_PIT_TOP_N,
        valid_codes=frozenset(stock_frames),
    )
    universe_snap: dict[date, list[str]] = {}
    panel_bp_rows: dict[pd.Timestamp, dict[str, float]] = {}
    for snap in snap_dates:
        codes_snap = pit.top_n_universe.get(snap, [])
        mcap = pit.mcap_by_day.get(snap, {})
        eligible: list[str] = []
        bp_values: dict[str, float] = {}
        ts = pd.Timestamp(snap)
        for code in codes_snap:
            sf = stock_frames.get(code)
            if sf is None or ts not in sf.index:
                continue
            hist = sf.loc[:ts].tail(H021_FLOW_WINDOW)
            if len(hist) < H021_FLOW_WINDOW:
                continue
            close_h = pd.to_numeric(hist["close"], errors="coerce").astype(float)
            vol_h = pd.to_numeric(hist["volume"], errors="coerce").astype(float)
            adtv20 = float((close_h * vol_h).mean())
            if not np.isfinite(adtv20) or adtv20 < H021_MIN_ADTV:
                continue
            if code not in mcap or not np.isfinite(mcap[code]) or mcap[code] <= 0.0:
                continue
            recs = qmj_by_code.get(code, [])
            elig = [r for r in recs if r.available_date <= snap]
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
            same_fs = [r for r in recs if r.fs_div == latest.fs_div and r.available_date <= snap]
            oi_ttm = _resolve_ttm_value(latest, "operating_income", same_fs, snap)
            if oi_ttm is None or not np.isfinite(oi_ttm):
                continue
            eligible.append(code)
            bp_values[code] = float(latest.equity / mcap[code])
        universe_snap[snap] = eligible
        panel_bp_rows[ts] = bp_values

    codes = sorted({c for lst in universe_snap.values() for c in lst})
    start_ts = pd.Timestamp(STAGE2_START)
    end_ts = pd.Timestamp(end)
    cal = pd.DatetimeIndex(bench.index[(bench.index >= start_ts) & (bench.index <= end_ts)])
    snap_ts = pd.DatetimeIndex([pd.Timestamp(d) for d in snap_dates])
    pos = snap_ts.searchsorted(cal, side="right") - 1
    row_idx = np.where(pos >= 0, pos, -1)
    univ_bool = pd.DataFrame(False, index=cal, columns=codes)
    for i, day in enumerate(cal):
        r = int(row_idx[i])
        if r >= 0:
            univ_bool.loc[day, universe_snap[snap_dates[r]]] = True

    panel_bp = pd.DataFrame(panel_bp_rows).T.sort_index()
    bp_daily = _daily_factor(panel_bp, cal, row_idx, codes)

    open_cols: dict[str, pd.Series] = {}
    high_cols: dict[str, pd.Series] = {}
    low_cols: dict[str, pd.Series] = {}
    close_cols: dict[str, pd.Series] = {}
    vol_cols: dict[str, pd.Series] = {}
    atr_cols: dict[str, pd.Series] = {}
    adtv_cols: dict[str, pd.Series] = {}
    tradable_cols: dict[str, pd.Series] = {}
    cci_cols: dict[str, pd.Series] = {}
    ma20_cols: dict[str, pd.Series] = {}
    ma60_cols: dict[str, pd.Series] = {}
    slop_cols: dict[str, pd.Series] = {}
    flow20_cols: dict[str, pd.Series] = {}

    for code in codes:
        frame = stock_frames.get(code)
        if frame is None or len(frame) < H021_MIN_HISTORY_BARS:
            continue
        ind = compute_h021_stock_indicators(frame, cfg=cfg)
        close = pd.to_numeric(ind["close"], errors="coerce").astype(float)
        ma20 = pd.to_numeric(ind["ma20"], errors="coerce").astype(float)
        open_cols[code] = pd.to_numeric(ind["open"], errors="coerce").astype(float).reindex(cal)
        high_cols[code] = pd.to_numeric(ind["high"], errors="coerce").astype(float).reindex(cal)
        low_cols[code] = pd.to_numeric(ind["low"], errors="coerce").astype(float).reindex(cal)
        close_cols[code] = close.reindex(cal)
        vol_cols[code] = pd.to_numeric(ind["volume"], errors="coerce").astype(float).reindex(cal)
        atr_cols[code] = pd.to_numeric(ind["atr14"], errors="coerce").astype(float).reindex(cal)
        adtv_cols[code] = (
            pd.to_numeric(ind["adtv20"], errors="coerce").astype(float).reindex(cal)
        )
        tradable_cols[code] = ind["tradable"].reindex(cal).fillna(False).astype(bool)
        cci_cols[code] = pd.to_numeric(ind["cci9"], errors="coerce").astype(float).reindex(cal)
        ma20_cols[code] = ma20.reindex(cal)
        ma60_cols[code] = pd.to_numeric(ind["ma60"], errors="coerce").astype(float).reindex(cal)
        slop_cols[code] = (
            ma20.reindex(cal) > ma20.shift(H021_MA_SLOPE_LAG).reindex(cal)
        ).fillna(False)
        fdf = load_flow_cache_slice(code, date(2016, 1, 1), end, cache_dir=str(flow_cache))
        f_series = compute_flow20_ratio(ind, fdf)
        flow20_cols[code] = f_series.reindex(cal).astype(float)

    open_df = _frame_panel(open_cols, cal, codes, float)
    high_df = _frame_panel(high_cols, cal, codes, float)
    low_df = _frame_panel(low_cols, cal, codes, float)
    close_df = _frame_panel(close_cols, cal, codes, float)
    vol_df = _frame_panel(vol_cols, cal, codes, float)
    atr_df = _frame_panel(atr_cols, cal, codes, float)
    adtv_df = _frame_panel(adtv_cols, cal, codes, float)
    tradable_df = _frame_panel(tradable_cols, cal, codes, bool)
    cci_df = _frame_panel(cci_cols, cal, codes, float)
    ma60_df = _frame_panel(ma60_cols, cal, codes, float)
    slop_df = _frame_panel(slop_cols, cal, codes, bool)
    flow20_df = _frame_panel(flow20_cols, cal, codes, float)

    def _cs_pct(df: pd.DataFrame) -> pd.DataFrame:
        return df.where(univ_bool).rank(axis=1, pct=True)

    bp_pct = _cs_pct(bp_daily)
    flow20_pct = _cs_pct(flow20_df)
    delta = close_df.diff()
    gain = delta.clip(lower=0.0).rolling(H021_RSI2_WINDOW, min_periods=H021_RSI2_WINDOW).mean()
    loss = (-delta.clip(upper=0.0)).rolling(H021_RSI2_WINDOW, min_periods=H021_RSI2_WINDOW).mean()
    rsi2_ratio = gain / loss.replace(0.0, np.nan)

    snaps = evaluate_series(bench)
    regime_on = (
        pd.Series({pd.Timestamp(s.asof): bool(s.allow_new_entry) for s in snaps})
        .reindex(cal)
        .fillna(False)
        .astype(bool)
    )
    regime_exp = (
        pd.Series({pd.Timestamp(s.asof): float(s.max_gross_exposure) for s in snaps})
        .reindex(cal)
        .fillna(0.0)
        .astype(float)
    )
    warm = pd.DataFrame(True, index=cal, columns=codes)
    warm.iloc[:20, :] = False

    features: dict[str, pd.DataFrame | pd.Series] = {
        "uni": univ_bool,
        "bp_pct": bp_pct,
        "flow20_pct": flow20_pct,
        "rsi2_ratio": rsi2_ratio,
        "close": close_df,
        "ma60": ma60_df,
        "slop20": slop_df,
        "cci9": cci_df,
        "atr14": atr_df,
        "adtv20": adtv_df,
        "tradable": tradable_df,
        "warm": warm,
        "regime_on": regime_on,
        "regime_exp": regime_exp,
    }
    signal_mask = build_h021_signal_mask(features)
    inds: dict[str, pd.DataFrame] = {}
    for code in codes:
        df = pd.DataFrame(
            {
                "open": open_df[code],
                "high": high_df[code],
                "low": low_df[code],
                "close": close_df[code],
                "volume": vol_df[code],
                "atr14": atr_df[code],
                "adtv20": adtv_df[code],
                "tradable": tradable_df[code],
            },
            index=cal,
        )
        df = df.dropna(subset=["open", "high", "low", "close"], how="all")
        inds[code] = df
    signals = {code: signal_mask[code].fillna(False).astype(bool) for code in codes}
    regime_by_day = {s.asof: s.state.value for s in snaps}

    eligible_counts = [len(universe_snap[d]) for d in snap_dates]
    data_audit: dict[str, Any] = {
        "bench_first": bench.index[0].date().isoformat(),
        "bench_last": bench.index[-1].date().isoformat(),
        "bench_pre_start_bars": pre_start,
        "full_window_days": len(cal),
        "holdout_window_days": int(
            ((cal >= pd.Timestamp(HOLDOUT_START)) & (cal <= pd.Timestamp(end))).sum()
        ),
        "rows_trimmed_after_end": trimmed_total,
        "stocks_dir_files_loaded": len(stock_frames),
        "stocks_missing_pkl": missing_files,
        "stocks_corrupt_or_empty": corrupt_files,
        "universe_snapshot_count": len(snap_dates),
        "universe_snapshot_first": snap_dates[0].isoformat(),
        "universe_snapshot_last": snap_dates[-1].isoformat(),
        "universe_eligible_count_min": min(eligible_counts) if eligible_counts else 0,
        "universe_eligible_count_max": max(eligible_counts) if eligible_counts else 0,
        "universe_candidate_codes": len(codes),
        "mcap_snapshot_coverage": round(float(pit.coverage), 6),
        "share_record_count": len(share_records),
        "qmj_record_count": len(qmj_records),
        "qmj_code_count": len(qmj_by_code),
        "is_snapshot_count": int(sum(1 for d in snap_dates if d <= FROZEN_SNAPSHOT_END)),
        "oos_snapshot_count": int(sum(1 for d in snap_dates if d > FROZEN_SNAPSHOT_END)),
    }
    universe = H021UniverseData(
        bench=bench,
        inds=inds,
        signals=signals,
        regime_by_day=regime_by_day,
        features=features,
        candidate_codes=len(codes),
        universe_snapshot_count=len(snap_dates),
    )
    return universe, data_audit


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run H-021 Stage 2 full/OOS evaluation")
    parser.add_argument("--bench-file", type=Path, default=DEFAULT_BENCH)
    parser.add_argument("--stocks-dir", type=Path, default=DEFAULT_STOCKS_DIR)
    parser.add_argument("--flow-cache", type=Path, default=DEFAULT_FLOW_CACHE)
    parser.add_argument("--pit-mcap", type=Path, default=DEFAULT_PIT_MCAP)
    parser.add_argument("--dart-qmj", type=Path, default=DEFAULT_DART_QMJ)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--allow-oos", action="store_true")
    return parser.parse_args(argv)


def _summary_payload(result: Any) -> dict[str, Any]:
    summary: dict[str, Any] = dict(result.summary.to_dict())
    summary["sortino_ratio"] = _round_or_none(_sortino_ratio(result.equity_curve), 2)
    return summary


def _write_reports(args: argparse.Namespace, payload: Mapping[str, Any]) -> None:
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(
        json.dumps(_json_safe(payload), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    full = payload["summary"]
    ho = payload.get("holdout_summary")
    wfo = payload["full_wfo"]
    lines = [
        (
            f"# H-021 Stage 2 OOS 검증 리포트 "
            f"({STAGE2_START.isoformat()} ~ {STAGE2_END.isoformat()})"
        ),
        "",
        "- Mode: `oos_holdout` (동결 코드 0줄 수정, 1-Run; OOS `2024+` 승인 후 열람)",
        f"- Stage 1 Passed: `{payload['stage1_passed']}`",
        f"- Stage 2 Passed: `{payload['stage2_passed']}`",
        f"- Not Tested: `{payload['not_tested']}`",
        f"- n_trials: `{payload['n_trials']}`",
        f"- DSR: `{payload['dsr']:.4f}`",
        f"- Git Commit: `{payload['git_commit']}`",
        f"- Config Fingerprint: `{payload['config_fingerprint']}`",
        f"- Strategy Fingerprint: `{payload['strategy_fingerprint']}`",
        "",
        "## 1. 전 구간 성과 (`2016-04-01 ~ 2026-12-02`)",
        "| Metric | Value |",
        "|---|---|",
        f"| Net Return (%) | {full['net_return_pct']:.2f} |",
        f"| CAGR (%) | {full['cagr_pct']:.2f} |",
        f"| Sharpe | {full['sharpe_ratio']:.2f} |",
        f"| Sortino / Profit Factor | {full['sortino_ratio']} / {full['profit_factor']} |",
        f"| MDD (%) | {full['max_drawdown_pct']:.2f} |",
        f"| Trades / Hit / Fees | {full['total_trades']} / {full['hit_ratio_pct']:.1f}% / "
        f"{full['total_fees_krw']} |",
        f"| Block WFO | {wfo['positive_ratio']:.4f} ({wfo['positive_blocks']}/{wfo['blocks']}) |",
        "",
        "## 2. 홀드아웃 보조 구간 (`2024-01-01 ~ 2026-12-02`)",
        "| Metric | Value |",
        "|---|---|",
    ]
    if ho is None:
        lines.append("| Holdout | N/A |")
    else:
        lines.extend(
            [
                f"| Net Return (%) | {ho['net_return_pct']:.2f} |",
                f"| CAGR (%) | {ho['cagr_pct']:.2f} |",
                f"| Sharpe | {ho['sharpe_ratio']:.2f} |",
                f"| MDD (%) | {ho['max_drawdown_pct']:.2f} |",
                f"| Trades / Fees | {ho['total_trades']} / {ho['total_fees_krw']} |",
            ]
        )
    lines.extend(
        [
            "",
            "## 3. Stage 2 판정",
            f"- Stage 2 Failures: `{payload['stage2_failures']}`",
            f"- Residual Alpha (`102110`): `{payload['residual_alpha']}`",
            f"- G0 Full: `{payload['g0_full']}`",
            f"- G0 Holdout: `{payload['g0_holdout']}`",
            f"- Data Audit: `{payload['data_audit']}`",
            "- ADR-037: 정적 현금성 코어 결합 없음(단일 KRX 보통주 전략) → "
            "`evaluate_cash_core_excess` 비적용, 동일 자산군 벤치마크 `102110` 기준 "
            "잔여 알파 평가.",
        ]
    )
    args.out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> None:  # noqa: PLR0915
    args = _parse_args(argv)
    if not args.allow_oos:
        raise SystemExit("H-021 Stage 2 requires explicit --allow-oos after Stage 1 PASS")
    frozen_hashes = _check_frozen_files()
    stage1_row = _find_stage1_row(args.ledger)
    start_ts, end_ts = pd.Timestamp(STAGE2_START), pd.Timestamp(STAGE2_END)
    holdout_ts = pd.Timestamp(HOLDOUT_START)
    cfg = H021_DEFAULT_CONFIG
    cost = H017Cost(commission=COMMISSION, slippage=SLIPPAGE, sell_tax=H021_SELL_TAX)
    universe, audit = load_h021_stage2_universe(
        bench_file=args.bench_file,
        pit_mcap=args.pit_mcap,
        dart_qmj=args.dart_qmj,
        stocks_dir=args.stocks_dir,
        flow_cache=args.flow_cache,
        cfg=cfg,
    )
    base = run_portfolio(
        universe.inds,
        universe.signals,
        universe.bench,
        RunSpec(cost=cost, cfg=cfg, start=start_ts, end=end_ts, starting_capital=CAPITAL),
    )
    codes = tuple(sorted(universe.inds))
    prefix_ok, prefix_reason = check_h021_prefix_invariance(universe.features)
    g0_full_pairs: dict[str, tuple[bool, str]] = {
        "prefix_invariance_ok": (prefix_ok, prefix_reason)
    }
    g0_full_pairs.update(_verify_execution_g0_h021(base, cfg, codes))
    broken_full = {k: v for k, v in g0_full_pairs.items() if not v[0]}
    if broken_full:
        raise SystemExit(f"[H-021 Stage2] Full G0 failed: {broken_full}")

    holdout_cal = universe.bench.index[
        (universe.bench.index >= holdout_ts) & (universe.bench.index <= end_ts)
    ]
    not_tested: list[str] = []
    holdout: PortfolioRunResult | None = None
    g0_holdout_pairs: dict[str, tuple[bool, str]] = {}
    if len(holdout_cal) < MIN_HOLDOUT_DAYS:
        not_tested.append("holdout_missing")
    else:
        holdout = run_portfolio(
            universe.inds,
            universe.signals,
            universe.bench,
            RunSpec(cost=cost, cfg=cfg, start=holdout_ts, end=end_ts, starting_capital=CAPITAL),
        )
        g0_holdout_pairs = _verify_execution_g0_h021(holdout, cfg, codes)
        broken_ho = {k: v for k, v in g0_holdout_pairs.items() if not v[0]}
        if broken_ho:
            raise SystemExit(f"[H-021 Stage2] Holdout G0 failed: {broken_ho}")

    full_returns = base.equity_curve["equity"].astype(float).pct_change().dropna().tolist()
    n_trials = count_ledger_trials(args.ledger) + 1
    dsr = deflated_sharpe_ratio(full_returns, n_trials)
    wfo = evaluate_block_wfo(base.equity_curve, block_days=BLOCK_DAYS, purge_days=PURGE_DAYS)
    if wfo.blocks_evaluated < STAGE2_MIN_WFO_BLOCKS:
        not_tested.append("long_history_missing")
    attribution = compute_residual_attribution(
        base.equity_curve, universe.bench, start=STAGE2_START, end=STAGE2_END
    )

    stage2_failures: list[str] = []
    if not bool(stage1_row.get("stage1_passed")):
        stage2_failures.append("stage2:stage1_failed")
    if not_tested:
        stage2_failures.append("stage2:not_tested")
    if dsr < STAGE2_MIN_DSR:
        stage2_failures.append("stage2:dsr<0.95")
    if (
        wfo.blocks_evaluated < STAGE2_MIN_WFO_BLOCKS
        or float(wfo.positive_ratio) < STAGE2_MIN_WFO_RATIO
    ):
        stage2_failures.append("stage2:block_wfo<5/8")
    if holdout is None:
        stage2_failures.append("stage2:holdout_missing")
    elif (
        holdout.summary.net_return_pct <= 0.0
        or holdout.summary.sharpe_ratio < MIN_HOLDOUT_SHARPE
    ):
        stage2_failures.append("stage2:holdout_failed")
    stage2_passed = bool(
        bool(stage1_row.get("stage1_passed"))
        and not not_tested
        and not stage2_failures
    )
    cfg_fp = _config_fingerprint()
    strat_fp = strategy_fingerprint(cfg)
    git_commit = _git_commit()
    manifests = {
        "PIT_MCAP_H021_FULL": _sha256_file(args.pit_mcap),
        "DART_QMJ_H021_FULL": _sha256_file(args.dart_qmj),
        "BENCH_102110_FULL": _sha256_file(args.bench_file),
    }
    bench_dates = [pd.Timestamp(ts).date() for ts in universe.bench.index]
    breakdown = _regime_trade_breakdown(base, bench_dates, universe.regime_by_day)
    holdout_summary = _summary_payload(holdout) if holdout is not None else None
    payload: dict[str, Any] = {
        "hypothesis_id": HYPOTHESIS_ID,
        "arm_name": ARM_NAME,
        "mode": "oos_holdout",
        "executor_mode": "paper_only",
        "start": STAGE2_START.isoformat(),
        "end": STAGE2_END.isoformat(),
        "holdout_start": HOLDOUT_START.isoformat(),
        "stage1_passed": bool(stage1_row.get("stage1_passed")),
        "stage2_passed": stage2_passed,
        "not_tested": not_tested,
        "n_trials": n_trials,
        "dsr": round(dsr, 4),
        "git_commit": git_commit,
        "config_fingerprint": cfg_fp,
        "strategy_fingerprint": strat_fp,
        "frozen_code_sha256": frozen_hashes,
        "data_manifest_sha256": manifests,
        "data_audit": audit,
        "summary": _summary_payload(base),
        "holdout_summary": holdout_summary,
        "full_wfo": {
            "positive_ratio": round(float(wfo.positive_ratio), 4),
            "positive_blocks": int(wfo.positive_blocks),
            "blocks": int(wfo.blocks_evaluated),
            "mean_block_sharpe": round(float(wfo.mean_block_sharpe), 4),
            "worst_block_mdd_pct": round(float(wfo.worst_block_mdd_pct), 4),
        },
        "residual_alpha": attribution,
        "regime_breakdown": breakdown,
        "stage2_failures": stage2_failures,
        "failures": stage2_failures,
        "g0_full": {k: v[0] for k, v in g0_full_pairs.items()},
        "g0_holdout": {k: v[0] for k, v in g0_holdout_pairs.items()},
        "diagnostics": base.diagnostics,
        "exit_reason_counts": dict(Counter(tr.exit_reason.value for tr in base.trades)),
    }
    _write_reports(args, payload)
    append_experiment_ledger(
        args.ledger,
        {
            "hypothesis_id": HYPOTHESIS_ID,
            "arm": ARM_NAME,
            "arm_name": ARM_NAME,
            "mode": "oos_holdout",
            "executor_mode": "paper_only",
            "stage1_passed": payload["stage1_passed"],
            "stage2_passed": stage2_passed,
            "not_tested": not_tested,
            "n_trials": n_trials,
            "dsr": round(dsr, 4),
            "summary": payload["summary"],
            "holdout_summary": holdout_summary,
            "full_wfo": payload["full_wfo"],
            "residual_alpha": attribution,
            "failures": stage2_failures,
            "git_commit": git_commit,
            "config_fingerprint": cfg_fp,
            "strategy_fingerprint": strat_fp,
            "data_manifest": manifests,
            "frozen_code_sha256": frozen_hashes,
        },
    )
    logger.info(
        "h021_stage2_complete",
        stage2=stage2_passed,
        n_trials=n_trials,
        dsr=round(dsr, 4),
        failures=stage2_failures,
    )


if __name__ == "__main__":
    main(sys.argv[1:])
