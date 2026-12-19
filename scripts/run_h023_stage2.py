"""H-023 Stage 2 전 구간·홀드아웃 OOS 1-Run 러너 (동결 전략 코드 0줄 수정)."""

from __future__ import annotations

import argparse
import json
import pickle
import subprocess
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
import structlog

from scripts.run_h017 import _json_safe, _round_or_none
from scripts.run_h019 import _sortino_ratio
from scripts.run_h023 import (
    _config_fingerprint,
    _run_combined,
    _sha256_file,
    _verify_execution_g0,
)
from src.collector.investor_flow import normalize_datetime_frame_index
from src.regime.core_regime import evaluate_series
from src.research.allocator_validation import compute_residual_attribution
from src.research.h017_core import (
    BLOCK_DAYS,
    PURGE_DAYS,
    H017Config,
    PortfolioRunResult,
    strategy_fingerprint,
)
from src.research.h021_signals import compute_h021_stock_indicators
from src.research.h023_signals import (
    H023_ARM_NAME,
    H023_CORE_CODE,
    H023_CORE_COST,
    H023_DEFAULT_CONFIG,
    H023_HYPOTHESIS_ID,
    H023_SATELLITE_CODES,
    H023_US_COST,
    H023CoreSleeve,
    H023UniverseData,
    compute_h023_signal,
    convert_us_frame_to_krw,
)
from src.research.validation_v2 import (
    append_experiment_ledger,
    count_ledger_trials,
    deflated_sharpe_ratio,
    evaluate_block_wfo,
)

HYPOTHESIS_ID = H023_HYPOTHESIS_ID
ARM_NAME = H023_ARM_NAME
STAGE2_START = date(2016, 4, 1)
STAGE2_END = date(2026, 12, 2)
HOLDOUT_START = date(2024, 1, 1)
STAGE2_MIN_DSR = 0.95
STAGE2_MIN_WFO_RATIO = 5.0 / 8.0
STAGE2_MIN_WFO_BLOCKS = 8
MIN_HOLDOUT_SHARPE = 0.50
MIN_HOLDOUT_DAYS = 2
G0_CASH_TOL = 1e-6

DEFAULT_US_DIR = Path("data/shared_cache/krx_us_h012_full")
DEFAULT_FX_PATH = Path("data/shared_cache/krx_us_h012_full/KRW_FX.pkl")
DEFAULT_CORE_PATH = Path("data/shared_cache/krx_etf_oos/130730.pkl")
DEFAULT_BENCH_PATH = Path("data/shared_cache/krx_etf_oos/102110.pkl")
DEFAULT_OUT_MD = Path("docs/research/h023-stage2-20261220.md")
DEFAULT_OUT_JSON = Path("docs/research/h023-stage2-20261220.json")
DEFAULT_LEDGER = Path("docs/research/experiment_ledger.jsonl")

FROZEN_STRATEGY_SHA256 = "11df21ba40c955e8658fdf5ded064eef2ae676a605b6b5f652e2b8382f70f887"
FROZEN_STAGE1_RUNNER_SHA256 = (
    "dde03cda8bf98d2134a2c732064272a1c535f19a0b09bddd3a0e3a72942a7d2b"
)
_US_COLUMNS = ("open", "high", "low", "close", "adj", "volume", "div")
_PRICE_COLUMNS = ("open", "high", "low", "close", "volume")
_LOAD_EXCEPTIONS = (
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


def _git_commit() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL
        )
        return out.decode("utf-8").strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _load_stage2_frame(
    path: Path,
    *,
    label: str,
    required_columns: tuple[str, ...],
    end: date = STAGE2_END,
) -> tuple[pd.DataFrame, int]:
    """Stage 2 고정 종료일(`2026-12-02`) 이하만 적재하고 잘라낸 미래 행 수를 반환한다."""
    if not path.is_file():
        raise SystemExit(f"[H-023 Stage2] 입력 파일 부재({label}): {path}")
    try:
        raw = pd.read_pickle(path)
    except _LOAD_EXCEPTIONS as exc:
        raise SystemExit(f"[H-023 Stage2] 피클 적재 실패({label}): {path} ({exc})") from exc
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        raise SystemExit(f"[H-023 Stage2] 유효하지 않은 DataFrame({label}): {path}")
    missing = [col for col in required_columns if col not in raw.columns]
    if missing:
        raise SystemExit(f"[H-023 Stage2] 필수 컬럼 누락({label}): {missing}")
    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        raise SystemExit(f"[H-023 Stage2] 유효 날짜 없음({label}): {path}")
    cutoff = pd.Timestamp(end)
    trimmed = int((norm.index > cutoff).sum())
    sealed = norm.loc[norm.index <= cutoff]
    if sealed.empty:
        raise SystemExit(f"[H-023 Stage2] 종료일 이하 데이터 없음({label}): {path}")
    out = sealed.loc[:, list(required_columns)].copy()
    for col in required_columns:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype(float)
    return out[~out.index.duplicated(keep="last")].sort_index(), trimmed


def _audit_atr_filter(
    inds: Mapping[str, pd.DataFrame], signals: Mapping[str, pd.Series]
) -> dict[str, Any]:
    """모든 위성 신호일이 사전등록 ATR14>0 조건을 충족하는지 읽기전용 감사한다."""
    raw_total = 0
    positive = 0
    violations: list[str] = []
    by_code: dict[str, dict[str, int]] = {}
    for code in H023_SATELLITE_CODES:
        sig = signals[code].fillna(False).astype(bool)
        dates = sig.index[sig.to_numpy(dtype=bool)]
        atr = pd.to_numeric(inds[code]["atr14"], errors="coerce").reindex(dates)
        ok = atr.notna() & np.isfinite(atr) & (atr > 0.0)
        n_ok = int(ok.sum())
        raw_total += len(dates)
        positive += n_ok
        by_code[code] = {"signals": len(dates), "atr_positive": n_ok}
        for ts in dates[~ok.to_numpy(dtype=bool)]:
            violations.append(f"{code}:{ts.date()}")
    return {
        "raw_signal_count": raw_total,
        "atr_positive_signal_count": positive,
        "atr_violation_count": raw_total - positive,
        "atr_violations_sample": violations[:20],
        "atr_requirement_identically_satisfied": raw_total == positive,
        "by_code": by_code,
    }


def load_h023_stage2_universe(
    *,
    us_paths: Mapping[str, Path],
    fx_path: Path,
    core_path: Path,
    bench_path: Path,
    cfg: H017Config = H023_DEFAULT_CONFIG,
) -> tuple[H023UniverseData, dict[str, Any]]:
    """전 구간(2016-01 예열~2026-12-02) 데이터를 동결 신호 함수로 적재·감사한다."""
    missing = [code for code in H023_SATELLITE_CODES if code not in us_paths]
    if missing:
        raise SystemExit(f"[H-023 Stage2] 미국 ETF 경로 누락: {missing}")
    raw_us: dict[str, pd.DataFrame] = {}
    trimmed_total = 0
    for code in H023_SATELLITE_CODES:
        raw_us[code], trimmed = _load_stage2_frame(
            us_paths[code], label=code, required_columns=_US_COLUMNS
        )
        trimmed_total += trimmed
    fx, trimmed = _load_stage2_frame(
        fx_path, label="KRW_FX", required_columns=("close",)
    )
    trimmed_total += trimmed
    core, trimmed = _load_stage2_frame(
        core_path, label=H023_CORE_CODE, required_columns=_PRICE_COLUMNS
    )
    trimmed_total += trimmed
    bench_full, trimmed = _load_stage2_frame(
        bench_path, label="102110", required_columns=_PRICE_COLUMNS
    )
    trimmed_total += trimmed

    common = pd.DatetimeIndex(bench_full.index)
    for frame in raw_us.values():
        common = common.intersection(frame.index)
    common = common[
        (common >= pd.Timestamp("2016-01-01")) & (common <= pd.Timestamp(STAGE2_END))
    ]
    if common.empty:
        raise SystemExit("[H-023 Stage2] 공통 거래일이 없습니다")

    fx_close = fx["close"].astype(float).ffill()
    frames = {
        code: convert_us_frame_to_krw(raw, fx_close, common_index=common)
        for code, raw in raw_us.items()
    }
    bench = bench_full.reindex(common).copy()
    core_frame = core.reindex(common).copy()
    if bench.isna().any().any() or core_frame.isna().any().any():
        raise SystemExit("[H-023 Stage2] 벤치/코어 공통 거래일 결측 존재")

    spy_raw = raw_us["SPY"][["open", "high", "low", "close", "volume"]]
    snaps = evaluate_series(spy_raw)
    regime_on_full = pd.Series(
        {pd.Timestamp(s.asof): bool(s.allow_new_entry) for s in snaps}, dtype=bool
    )
    regime_by_day = {s.asof: s.state.value for s in snaps}
    regime_on = regime_on_full.reindex(common).ffill().fillna(False).astype(bool)

    inds: dict[str, pd.DataFrame] = {}
    signals: dict[str, pd.Series] = {}
    for code in H023_SATELLITE_CODES:
        frame = frames[code]
        ind = compute_h021_stock_indicators(frame, cfg=cfg)
        inds[code] = ind[
            ["open", "high", "low", "close", "volume", "atr14", "adtv20", "tradable"]
        ].copy()
        signals[code] = compute_h023_signal(frame, regime_on, cfg)
    atr_audit = _audit_atr_filter(inds, signals)
    universe = H023UniverseData(
        bench=bench,
        core_frame=core_frame,
        inds=inds,
        signals=signals,
        regime_by_day=regime_by_day,
        regime_on=regime_on,
        frames=frames,
    )
    audit = {
        "common_days_total": len(common),
        "common_first": common[0].date().isoformat(),
        "common_last": common[-1].date().isoformat(),
        "full_window_days": int(
            ((common >= pd.Timestamp(STAGE2_START)) & (common <= pd.Timestamp(STAGE2_END))).sum()
        ),
        "holdout_window_days": int(
            ((common >= pd.Timestamp(HOLDOUT_START)) & (common <= pd.Timestamp(STAGE2_END))).sum()
        ),
        "rows_trimmed_after_end": trimmed_total,
        "atr_filter_audit": atr_audit,
    }
    return universe, audit


def _check_frozen_files() -> dict[str, str]:
    strategy_path = Path("src/research/h023_signals.py")
    runner_path = Path("scripts/run_h023.py")
    actual_strategy = _sha256_file(strategy_path)
    actual_runner = _sha256_file(runner_path)
    if actual_strategy != FROZEN_STRATEGY_SHA256:
        raise SystemExit("[H-023 Stage2] 동결 신호 코드 해시 불일치")
    if actual_runner != FROZEN_STAGE1_RUNNER_SHA256:
        raise SystemExit("[H-023 Stage2] 동결 Stage 1 러너 해시 불일치")
    return {
        "src/research/h023_signals.py": actual_strategy,
        "scripts/run_h023.py": actual_runner,
    }


def _find_stage1_row(ledger: Path) -> dict[str, Any]:
    if not ledger.exists():
        raise SystemExit("[H-023 Stage2] 원장 파일이 없습니다")
    rows = [
        json.loads(line)
        for line in ledger.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    h_rows = [row for row in rows if row.get("hypothesis_id") == HYPOTHESIS_ID]
    stage1_rows = [row for row in h_rows if row.get("mode") == "is_only"]
    stage2_rows = [row for row in h_rows if row.get("mode") != "is_only"]
    if len(stage1_rows) != 1:
        raise SystemExit("[H-023 Stage2] Stage 1 원장 행이 정확히 1개가 아닙니다")
    if stage2_rows:
        raise SystemExit("[H-023 Stage2] H-023 Stage 2는 이미 평가되었습니다")
    row = stage1_rows[0]
    if not bool(row.get("stage1_passed")):
        raise SystemExit("[H-023 Stage2] 사전 Stage 1 PASS 기록이 없습니다")
    cfg_fp = _config_fingerprint(H023_DEFAULT_CONFIG)
    if row.get("config_fingerprint") != cfg_fp:
        raise SystemExit("[H-023 Stage2] Stage 1 config fingerprint와 불일치")
    if row.get("arm_name", row.get("arm")) != ARM_NAME:
        raise SystemExit("[H-023 Stage2] Stage 1 arm_name과 불일치")
    if row.get("failures"):
        raise SystemExit("[H-023 Stage2] Stage 1 failures가 비어 있지 않습니다")
    return cast(dict[str, Any], row)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run H-023 Stage 2 full/OOS evaluation")
    parser.add_argument("--us-dir", type=Path, default=DEFAULT_US_DIR)
    parser.add_argument("--fx-file", type=Path, default=DEFAULT_FX_PATH)
    parser.add_argument("--core-etf", type=Path, default=DEFAULT_CORE_PATH)
    parser.add_argument("--bench-file", type=Path, default=DEFAULT_BENCH_PATH)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--allow-oos", action="store_true")
    return parser.parse_args(argv)


def _summary_payload(result: Any) -> dict[str, Any]:
    summary: dict[str, Any] = dict(result.summary.to_dict())
    summary["sortino_ratio"] = _round_or_none(_sortino_ratio(result.equity_curve), 2)
    return summary


def _write_reports(
    args: argparse.Namespace,
    payload: Mapping[str, Any],
) -> None:
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(
        json.dumps(_json_safe(payload), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    full = payload["summary"]
    ho = payload.get("holdout_summary")
    wfo = payload["full_wfo"]
    lines = [
        f"# H-023 Stage 2 OOS 검증 리포트 ({STAGE2_START.isoformat()} ~ {STAGE2_END.isoformat()})",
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
        "## 1. 전 구간 성과 (`2016-04-01 ~ 2026-12-02`, 70% 코어 + 30% 위성)",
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
            f"- Residual Alpha: `{payload['residual_alpha']}`",
            f"- G0 Full: `{payload['g0_full']}`",
            f"- G0 Holdout: `{payload['g0_holdout']}`",
            f"- ATR14>0 Audit: `{payload['atr_filter_audit']}`",
        ]
    )
    args.out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> None:  # noqa: PLR0915
    args = _parse_args(argv)
    if not args.allow_oos:
        raise SystemExit("H-023 Stage 2 requires explicit --allow-oos after Stage 1 PASS")
    frozen_hashes = _check_frozen_files()
    stage1_row = _find_stage1_row(args.ledger)
    start_ts, end_ts = pd.Timestamp(STAGE2_START), pd.Timestamp(STAGE2_END)
    holdout_ts = pd.Timestamp(HOLDOUT_START)
    cfg = H023_DEFAULT_CONFIG
    us_paths = {code: args.us_dir / f"{code}.pkl" for code in H023_SATELLITE_CODES}
    universe, audit = load_h023_stage2_universe(
        us_paths=us_paths,
        fx_path=args.fx_file,
        core_path=args.core_etf,
        bench_path=args.bench_file,
        cfg=cfg,
    )
    full_sat, full_core, full = _run_combined(
        universe,
        cfg=cfg,
        sat_cost=H023_US_COST,
        core_cost=H023_CORE_COST,
        start_ts=start_ts,
        end_ts=end_ts,
    )
    g0_full_pairs = _verify_execution_g0(full_sat, full_core, universe.core_frame, cfg)
    broken_full = {k: v for k, v in g0_full_pairs.items() if not v[0]}
    if broken_full:
        raise SystemExit(f"[H-023 Stage2] Full G0 failed: {broken_full}")

    holdout_cal = universe.bench.index[
        (universe.bench.index >= holdout_ts) & (universe.bench.index <= end_ts)
    ]
    not_tested: list[str] = []
    holdout_sat: PortfolioRunResult | None = None
    holdout_core: H023CoreSleeve | None = None
    holdout: Any | None = None
    g0_holdout_pairs: dict[str, tuple[bool, str]] = {}
    if len(holdout_cal) < MIN_HOLDOUT_DAYS:
        not_tested.append("holdout_missing")
    else:
        holdout_sat, holdout_core, holdout = _run_combined(
            universe,
            cfg=cfg,
            sat_cost=H023_US_COST,
            core_cost=H023_CORE_COST,
            start_ts=holdout_ts,
            end_ts=end_ts,
        )
        g0_holdout_pairs = _verify_execution_g0(
            holdout_sat, holdout_core, universe.core_frame, cfg
        )
        broken_ho = {k: v for k, v in g0_holdout_pairs.items() if not v[0]}
        if broken_ho:
            raise SystemExit(f"[H-023 Stage2] Holdout G0 failed: {broken_ho}")

    full_returns = (
        full.equity_curve["equity"].astype(float).pct_change().dropna().tolist()
    )
    n_trials = count_ledger_trials(args.ledger) + 1
    dsr = deflated_sharpe_ratio(full_returns, n_trials)
    wfo = evaluate_block_wfo(
        full.equity_curve, block_days=BLOCK_DAYS, purge_days=PURGE_DAYS
    )
    if wfo.blocks_evaluated < STAGE2_MIN_WFO_BLOCKS:
        not_tested.append("long_history_missing")
    attribution = compute_residual_attribution(
        full.equity_curve, universe.bench, start=STAGE2_START, end=STAGE2_END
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
    if holdout is None or holdout_sat is None or holdout_core is None:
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
    cfg_fp = _config_fingerprint(cfg)
    strat_fp = strategy_fingerprint(cfg)
    git_commit = _git_commit()
    manifests = {
        "US_SPY_FULL": _sha256_file(us_paths["SPY"]),
        "US_QQQ_FULL": _sha256_file(us_paths["QQQ"]),
        "US_TLT_FULL": _sha256_file(us_paths["TLT"]),
        "US_GLD_FULL": _sha256_file(us_paths["GLD"]),
        "KRW_FX_FULL": _sha256_file(args.fx_file),
        "CORE_130730_FULL": _sha256_file(args.core_etf),
        "BENCH_102110_FULL": _sha256_file(args.bench_file),
    }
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
        "summary": _summary_payload(full),
        "holdout_summary": holdout_summary,
        "full_wfo": {
            "positive_ratio": round(float(wfo.positive_ratio), 4),
            "positive_blocks": int(wfo.positive_blocks),
            "blocks": int(wfo.blocks_evaluated),
            "mean_block_sharpe": round(float(wfo.mean_block_sharpe), 4),
            "worst_block_mdd_pct": round(float(wfo.worst_block_mdd_pct), 4),
        },
        "residual_alpha": attribution,
        "stage2_failures": stage2_failures,
        "failures": stage2_failures,
        "g0_full": {k: v[0] for k, v in g0_full_pairs.items()},
        "g0_holdout": {k: v[0] for k, v in g0_holdout_pairs.items()},
        "atr_filter_audit": audit["atr_filter_audit"],
        "diagnostics": full_sat.diagnostics,
        "exit_reason_counts": dict(
            Counter(tr.exit_reason.value for tr in full.trades)
        ),
    }
    _write_reports(args, payload)
    append_experiment_ledger(
        args.ledger,
        {
            "hypothesis_id": HYPOTHESIS_ID,
            "arm": ARM_NAME,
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
        "h023_stage2_complete",
        stage2=stage2_passed,
        n_trials=n_trials,
        dsr=round(dsr, 4),
        failures=stage2_failures,
    )


if __name__ == "__main__":
    main(sys.argv[1:])
