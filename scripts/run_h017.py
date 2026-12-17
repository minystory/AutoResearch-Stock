"""H-017 KRX 지수 ETF Donchian 20일 돌파 + 40/30/30 + 2단 ATR Stage 1/2 검증 러너.

사전 등록 명세(`docs/research/h017-krx-etf-donchian-split-atr-prereg-20261217.md`)의
동결 규칙에 따라 공유 포트폴리오 시뮬레이션, G0 무결성(예약현금·FIFO·분리 락아웃),
G1~G7 게이트, 지터·플라시보·cost_2x, DSR·Block WFO·잔여 알파, Stage 2 및
실험 원장 1행 기록을 수행한다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import pickle
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import structlog

from src.backtest.summary import BacktestSummary
from src.collector.investor_flow import normalize_datetime_frame_index
from src.research.allocator_validation import compute_residual_attribution
from src.research.g0_checks import (
    cost_double_count_ok,
    prefix_invariance_ok,
    reentry_gap_ok,
    state_integrity_ok,
)
from src.research.h017_core import (
    ADTV_FLOOR,
    ADTV_WINDOW,
    BASE_ROUNDTRIP_COST,
    BLOCK_DAYS,
    CAPITAL,
    COMMISSION,
    FIXED_HORIZONS,
    G1_HORIZON,
    JITTER_CONFIGS,
    MAX_ABS_MDD_PCT,
    MIN_ALPHA_T_STAT,
    MIN_SHARPE,
    MIN_TRADES,
    MIN_WFO_STAGE1,
    OOS_CUTOFF,
    PARTICIPATION_CAP,
    PLACEBO_SEEDS,
    PRICE_COLUMNS,
    PROFIT_LOCKOUT_BARS,
    PURGE_DAYS,
    S_MIN,
    SLIPPAGE,
    STAGE2_MIN_DSR,
    STAGE2_MIN_WFO_BLOCKS,
    STAGE2_MIN_WFO_RATIO,
    STOP_LOCKOUT_BARS,
    W_MAX,
    WARMUP_BARS,
    H017Config,
    H017Cost,
    PortfolioRunResult,
    RunSpec,
    compute_indicators,
    compute_signal_series,
    g1_trend_spread,
    placebo_masks,
    prefix_cuts,
    raw_sharpe,
    run_portfolio,
    strategy_fingerprint,
)
from src.research.step0_diagnostics import exit_overfit_flag, fixed_horizon_returns
from src.research.validation_v2 import (
    append_experiment_ledger,
    count_ledger_trials,
    deflated_sharpe_ratio,
    evaluate_block_wfo,
)

HYPOTHESIS_ID = "H-017"
ARM_NAME = "h017_krx_etf_donchian_split_atr"
ETF_CODES: tuple[str, ...] = ("069500", "229200")
BENCH_CODE = "102110"

DEFAULT_ETF_069500 = Path("data/shared_cache/krx_etf/069500.pkl")
DEFAULT_ETF_229200 = Path("data/shared_cache/krx_etf_stage0/229200.pkl")
DEFAULT_BENCH = Path("data/shared_cache/krx_etf/102110.pkl")
DEFAULT_LEDGER = Path("docs/research/experiment_ledger.jsonl")
DEFAULT_START = "2016-04-01"
DEFAULT_END = "2023-12-31"

MIN_BENCH_BARS = 2
MIN_HOLDOUT_DAYS = 2
G0_CASH_TOL = 1e-6
PCT_SCALE = 100.0
DAYS_PER_YEAR = 365.25
ROUND_METRIC_DIGITS = 2
ROUND_RATIO_DIGITS = 4
ROUND_SPREAD_DIGITS = 6
REQUIRED_OHLCV_COLS = frozenset(PRICE_COLUMNS)
LOAD_EXCEPTIONS = (
    OSError,
    EOFError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    pickle.UnpicklingError,
)

logger = structlog.get_logger(__name__)


def out(line: str) -> None:
    """표준 출력으로 한 줄을 기록한다."""
    sys.stdout.write(line + "\n")


@dataclass(frozen=True, slots=True)
class _LoadedInputs:
    """가드 및 무결성 검증을 통과한 입력 데이터 묶음."""

    etf_frames: dict[str, pd.DataFrame]
    bench: pd.DataFrame
    bench_window_index: pd.DatetimeIndex
    start: date
    end: date
    data_manifest: dict[str, dict[str, Any]]


@dataclass(frozen=True, slots=True)
class _Stage2Outcome:
    """Stage 2 홀드아웃·승격 판정 결과."""

    holdout_summary: BacktestSummary | None
    not_tested: list[str]
    failures: list[str]
    passed: bool
    holdout_g0: dict[str, tuple[bool, str]]


@dataclass(frozen=True, slots=True)
class _Stage2Request:
    """Stage 2 홀드아웃 및 승격 판정 입력 묶음."""

    inds: Mapping[str, pd.DataFrame]
    signals: Mapping[str, pd.Series]
    bench: pd.DataFrame
    end: date
    cfg: H017Config
    cost: H017Cost
    stage1_passed: bool
    dsr: float
    wfo_n: int
    wfo_ratio: float


@dataclass(frozen=True, slots=True)
class _GateInputs:
    """Stage 1 게이트 판정에 필요한 측정치 묶음."""

    summary: BacktestSummary
    raw_sharpe_val: float
    spread: float
    stressed_ret: float
    jitter_rets: list[float]
    jitter_sharpes: list[float]
    placebo_max: float
    attribution: Mapping[str, object]
    wfo_ratio: float


@dataclass
class _EvaluationResult:
    """평가·게이트·진단·메타데이터 전체 결과 묶음."""

    summary: BacktestSummary
    raw_sharpe: float
    stressed_ret: float
    jitter_rets: list[float]
    jitter_sharpes: list[float]
    placebo_max: float
    placebo_pool_size: int
    attribution: dict[str, Any]
    wfo_pos: int
    wfo_n: int
    wfo_ratio: float
    spread: float
    n_sig: int
    n_inactive: int
    gates: dict[str, bool]
    failures: list[str]
    stage1: bool
    stage2: bool
    stage2_mode: bool
    stage2_failures: list[str]
    not_tested: list[str]
    holdout_summary: BacktestSummary | None
    n_trials: int
    dsr: float
    years: float
    g0: dict[str, tuple[bool, str]]
    fixed_horizons: dict[int, dict[str, float | int]]
    per_etf_fixed_horizons: dict[str, dict[int, dict[str, float | int]]]
    exit_overfit: bool
    raw_signals_counts: dict[str, int]
    diagnostics: dict[str, int]
    data_manifest: dict[str, dict[str, Any]]
    git_commit: str
    holdout_g0: dict[str, tuple[bool, str]] = field(default_factory=dict)


def _round_or_none(value: float, digits: int) -> float | None:
    """유한 실수만 지정 자릿수로 반올림하고 비유한 값은 None으로 반환한다."""
    return round(float(value), digits) if math.isfinite(value) else None


def _json_safe(value: object) -> object:
    """비유한 실수(NaN/Inf)를 None으로 치환해 엄격한 JSON 직렬화를 보장한다."""
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        num = float(value)
        return num if math.isfinite(num) else None
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def _frozen_strategy_config(cfg: H017Config) -> dict[str, Any]:
    """기간·실행 모드를 제외한 순수 동결 전략 규칙 사전을 생성한다."""
    return {
        "hypothesis_id": HYPOTHESIS_ID,
        "arm": ARM_NAME,
        "codes": list(ETF_CODES),
        "bench_code": BENCH_CODE,
        "capital": CAPITAL,
        "w_max": cfg.w_max,
        "s_min": cfg.s_min,
        "participation_cap": cfg.participation_cap,
        "donchian_window": cfg.donchian_window,
        "ma_long": cfg.ma_long,
        "atr_period": cfg.atr_period,
        "min_position": cfg.min_position,
        "k_buy1": cfg.k_buy1,
        "k_buy2": cfg.k_buy2,
        "max_scale_in_days": cfg.max_scale_in_days,
        "tail_cap_pct": cfg.tail_cap_pct,
        "k_sl": cfg.k_sl,
        "k_arm": cfg.k_arm,
        "k_tp1": cfg.k_tp1,
        "k_trail": cfg.k_trail,
        "safety_margin": cfg.safety_margin,
        "max_hold": cfg.max_hold,
        "hard_max_hold": cfg.hard_max_hold,
        "market_crash_pct": cfg.market_crash_pct,
        "stop_lockout_bars": cfg.stop_lockout_bars,
        "profit_lockout_bars": cfg.profit_lockout_bars,
        "commission": COMMISSION,
        "slippage": SLIPPAGE,
        "base_roundtrip_cost": BASE_ROUNDTRIP_COST,
        "adtv_window": ADTV_WINDOW,
        "adtv_floor": ADTV_FLOOR,
        "warmup_bars": WARMUP_BARS,
        "w_max_const": W_MAX,
        "s_min_const": S_MIN,
        "participation_cap_const": PARTICIPATION_CAP,
        "stop_lockout_const": STOP_LOCKOUT_BARS,
        "profit_lockout_const": PROFIT_LOCKOUT_BARS,
        "g1_horizon": G1_HORIZON,
        "min_sharpe": MIN_SHARPE,
        "max_abs_mdd_pct": MAX_ABS_MDD_PCT,
        "min_trades": MIN_TRADES,
        "min_alpha_t_stat": MIN_ALPHA_T_STAT,
        "min_stage1_wfo_ratio": MIN_WFO_STAGE1,
        "stage2_min_dsr": STAGE2_MIN_DSR,
        "stage2_min_wfo_ratio": STAGE2_MIN_WFO_RATIO,
        "stage2_min_wfo_blocks": STAGE2_MIN_WFO_BLOCKS,
        "block_days": BLOCK_DAYS,
        "purge_days": PURGE_DAYS,
    }


def runner_strategy_fingerprint(cfg: H017Config) -> str:
    """러너 동결 상수까지 포함한 전략 규칙 SHA-256 지문을 반환한다."""
    canonical = json.dumps(_frozen_strategy_config(cfg), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _has_passed_stage1(ledger_path: Path, hypothesis_id: str) -> bool:
    """원장에 해당 가설의 Stage 1 통과 이력이 존재하는지 확인한다."""
    if not ledger_path.exists():
        return False
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("hypothesis_id") == hypothesis_id and row.get("stage1_passed") is True:
            return True
    return False


def _stage1_fingerprint(ledger_path: Path, hypothesis_id: str) -> str | None:
    """원장의 Stage 1 통과 행에서 strategy_fingerprint를 조회한다."""
    if not ledger_path.exists():
        return None
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("hypothesis_id") == hypothesis_id and row.get("stage1_passed") is True:
            fp = row.get("strategy_fingerprint")
            return str(fp) if fp is not None else None
    return None


def _guard_cli_and_stage2(args: argparse.Namespace, cfg: H017Config) -> tuple[date, date]:
    """피클 적재 전에 날짜·OOS·Stage 2 선행조건 가드를 fail-closed 검증한다."""
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if start > end:
        raise SystemExit("start must be <= end")
    if end >= OOS_CUTOFF and (not args.allow_oos or not args.stage2):
        raise SystemExit("OOS evaluation blocked without --allow-oos and --stage2")
    if args.stage2:
        if not args.allow_oos:
            raise SystemExit("--stage2 requires --allow-oos")
        if end < OOS_CUTOFF:
            raise SystemExit("--stage2 requires --end >= 2024-01-01")
        if not _has_passed_stage1(args.ledger, HYPOTHESIS_ID):
            raise SystemExit("Stage 2 blocked without prior Stage 1 pass in ledger")
        if _stage1_fingerprint(args.ledger, HYPOTHESIS_ID) != runner_strategy_fingerprint(cfg):
            raise SystemExit("Stage 2 blocked: strategy fingerprint differs from Stage 1 row")
    return start, end


def _sha256_file(path: Path) -> tuple[str, int]:
    """파일의 SHA-256 해시와 바이트 크기를 반환한다."""
    with path.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    return digest, path.stat().st_size


def _git_commit() -> str:
    """현재 Git HEAD의 단축 커밋 해시를 안전하게 조회한다."""
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return proc.stdout.strip() or "unknown"


def _load_ohlcv_pickle(path: Path, end: date) -> pd.DataFrame:
    """피클 OHLCV를 정규화·float 변환하며 end 초과 시 fail-closed로 중단한다."""
    try:
        raw = pd.read_pickle(path)
    except LOAD_EXCEPTIONS as exc:
        msg = f"failed to load pickle {path}: {type(exc).__name__}:{exc}"
        raise SystemExit(msg) from exc
    if not isinstance(raw, pd.DataFrame):
        raise SystemExit(f"pickle is not DataFrame: {path} ({type(raw).__name__})")
    missing = sorted(REQUIRED_OHLCV_COLS - set(raw.columns))
    if missing:
        raise SystemExit(f"missing OHLCV columns in {path}: {','.join(missing)}")
    if raw.empty:
        raise SystemExit(f"empty DataFrame in {path}")
    normalized = normalize_datetime_frame_index(raw)
    if normalized.empty:
        raise SystemExit(f"no valid datetime index rows in {path}")
    for col in PRICE_COLUMNS:
        normalized[col] = pd.to_numeric(normalized[col], errors="coerce").astype(float)
    if normalized.index.max() > pd.Timestamp(end):
        max_day = normalized.index.max().date().isoformat()
        raise SystemExit(
            f"OOS data leakage blocked in {path}: max index {max_day} > end {end.isoformat()}"
        )
    return normalized


def _load_inputs(args: argparse.Namespace, start: date, end: date) -> _LoadedInputs:
    """ETF 2종·벤치마크 적재, 예열 봉 수 검증, data_manifest 생성을 수행한다."""
    path_by_code = {
        "069500": Path(args.etf_069500),
        "229200": Path(args.etf_229200),
        BENCH_CODE: Path(args.bench_file),
    }
    frames = {code: _load_ohlcv_pickle(path, end) for code, path in path_by_code.items()}
    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end)

    etf_frames: dict[str, pd.DataFrame] = {}
    for code in ETF_CODES:
        frame = frames[code]
        warmup_count = int((frame.index < start_ts).sum())
        if warmup_count < WARMUP_BARS:
            raise SystemExit(f"integrity failed: {code} warmup bars {warmup_count} < {WARMUP_BARS}")
        etf_frames[code] = frame

    bench = frames[BENCH_CODE]
    bench_window_index = pd.DatetimeIndex(
        bench.index[(bench.index >= start_ts) & (bench.index <= end_ts)]
    )
    if len(bench_window_index) < MIN_BENCH_BARS:
        raise SystemExit(
            f"integrity failed: benchmark window bars {len(bench_window_index)} < {MIN_BENCH_BARS}"
        )

    data_manifest: dict[str, dict[str, Any]] = {}
    for code, path in path_by_code.items():
        sha, size = _sha256_file(path)
        data_manifest[code] = {"path": str(path), "sha256": sha, "bytes": size}

    return _LoadedInputs(
        etf_frames=etf_frames,
        bench=bench,
        bench_window_index=bench_window_index,
        start=start,
        end=end,
        data_manifest=data_manifest,
    )


def _check_prefix_invariance(
    etf_frames: Mapping[str, pd.DataFrame],
    cfg: H017Config,
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
) -> tuple[bool, str]:
    """두 ETF 원본 프레임의 신호 계산 prefix 불변성(미래참조 0)을 검증한다."""

    def _signal_fn(frame: pd.DataFrame) -> pd.Series:
        return compute_signal_series(frame, cfg, start=start, end=end)

    for code in ETF_CODES:
        frame = etf_frames[code]
        cuts = prefix_cuts(len(frame))
        if not cuts:
            return False, f"{code}:no_prefix_cuts"
        ok, reason = prefix_invariance_ok(_signal_fn, frame, cuts)
        if not ok:
            return False, f"{code}:{reason}"
    return True, "ok"


def _verify_execution_g0(
    port: PortfolioRunResult, cfg: H017Config
) -> dict[str, tuple[bool, str]]:
    """포트폴리오 실행 결과의 G0 3종(상태·예약현금, FIFO 비용, 분리 락아웃)을 검증한다."""
    eq_vals = [float(val) for val in port.equity.to_numpy(dtype=float)]
    state_ok, state_reason = state_integrity_ok(
        eq_vals, port.total_cash, port.invested, tol=G0_CASH_TOL
    )
    if state_ok and any(val < -G0_CASH_TOL for val in port.available_cash):
        state_ok = False
        state_reason = "negative_available_cash"
    if state_ok and any(val < -G0_CASH_TOL for val in port.reserved_cash):
        state_ok = False
        state_reason = "negative_reserved_cash"

    cost_ok, cost_reason = cost_double_count_ok(port.cost_counts)
    if cost_ok:
        fifo_qty = sum(lot.qty for lot in port.fifo_lots)
        if port.diagnostics.get("stale", 0) == 0 and (
            port.total_buy_qty != port.total_sell_qty or port.total_buy_qty != fifo_qty
        ):
            cost_ok = False
            cost_reason = (
                f"qty_mismatch:buy={port.total_buy_qty},sell={port.total_sell_qty},fifo={fifo_qty}"
            )

    reentry_ok = True
    reentry_reason = "ok"
    for code in ETF_CODES:
        ok_stop, reason_stop = reentry_gap_ok(
            port.stop_exit_fill_positions_by_code.get(code, ()),
            port.entry_signal_positions_by_code.get(code, ()),
            min_gap_bars=cfg.stop_lockout_bars,
        )
        if not ok_stop:
            reentry_ok = False
            reentry_reason = f"{code}:stop:{reason_stop}"
            break
        ok_all, reason_all = reentry_gap_ok(
            port.exit_fill_positions_by_code.get(code, ()),
            port.entry_signal_positions_by_code.get(code, ()),
            min_gap_bars=cfg.profit_lockout_bars,
        )
        if not ok_all:
            reentry_ok = False
            reentry_reason = f"{code}:all:{reason_all}"
            break

    return {
        "state_integrity_ok": (state_ok, state_reason),
        "cost_double_count_ok": (cost_ok, cost_reason),
        "reentry_gap_ok": (reentry_ok, reentry_reason),
    }


def _fail_if_g0_broken(g0: Mapping[str, tuple[bool, str]], prefix: str = "G0 failed") -> None:
    """G0 항목 중 하나라도 실패하면 원장 기록 전에 SystemExit로 중단한다."""
    failed = [key for key, value in g0.items() if not value[0]]
    if failed:
        details = ", ".join(f"{key}:{g0[key][1]}" for key in failed)
        raise SystemExit(f"{prefix}: {details}")


def _fixed_horizon_diag(
    inds: Mapping[str, pd.DataFrame],
    signals: Mapping[str, pd.Series],
    horizons: Sequence[int] = FIXED_HORIZONS,
) -> tuple[dict[int, dict[str, float | int]], dict[str, dict[int, dict[str, float | int]]]]:
    """원시 신호일 기준 고정 호라이즌(D+1 시가->+h 종가) 통합 및 종목별 분포를 산출한다."""
    bucket: dict[int, list[float]] = {int(h): [] for h in horizons}
    per_etf: dict[str, dict[int, dict[str, float | int]]] = {}

    for code in ETF_CODES:
        ind = inds[code]
        sig = signals[code].reindex(ind.index, fill_value=False).fillna(False).to_numpy(dtype=bool)
        sig_days = [pd.Timestamp(ts) for ts in ind.index[sig]]
        res = fixed_horizon_returns(ind, [(day, code) for day in sig_days], horizons)
        per_etf[code] = {
            int(h): {
                "mean": float(res.mean_by_horizon[int(h)]),
                "median": float(res.median_by_horizon[int(h)]),
                "n": res.n_entries,
            }
            for h in horizons
        }

        pos_of = {day: idx for idx, day in enumerate(ind.index)}
        opens = pd.to_numeric(ind["open"], errors="coerce").to_numpy(dtype=float)
        closes = pd.to_numeric(ind["close"], errors="coerce").to_numpy(dtype=float)
        for day in sig_days:
            pos = pos_of.get(day)
            if pos is None or pos + 1 >= len(ind):
                continue
            entry_px = float(opens[pos + 1])
            if not math.isfinite(entry_px) or entry_px <= 0.0:
                continue
            for h in horizons:
                target = pos + 1 + int(h)
                if target >= len(ind):
                    continue
                exit_px = float(closes[target])
                if math.isfinite(exit_px) and exit_px > 0.0:
                    bucket[int(h)].append(exit_px / entry_px - 1.0)

    combined: dict[int, dict[str, float | int]] = {}
    for h, values in bucket.items():
        if values:
            combined[h] = {
                "mean": float(np.mean(values)),
                "median": float(np.median(values)),
                "n": len(values),
            }
        else:
            combined[h] = {"mean": float("nan"), "median": float("nan"), "n": 0}
    return combined, per_etf


def _gates(inputs: _GateInputs) -> tuple[dict[str, bool], list[str]]:
    """H-017 Stage 1 G1~G7 게이트 판정 및 실패 라벨 생성."""
    alpha_ann = inputs.attribution.get("alpha_annualized")
    alpha_t = inputs.attribution.get("alpha_t_stat")
    summary = inputs.summary

    gates = {
        "g1_spread": math.isfinite(inputs.spread) and inputs.spread > 0.0,
        "g2_risk": (
            summary.sharpe_ratio >= MIN_SHARPE
            and abs(summary.max_drawdown_pct) <= MAX_ABS_MDD_PCT
            and summary.total_trades >= MIN_TRADES
        ),
        "g3_cost2x": inputs.stressed_ret > 0.0,
        "g4_jitter": all(
            ret > 0.0 and sharpe > 0.0
            for ret, sharpe in zip(inputs.jitter_rets, inputs.jitter_sharpes, strict=True)
        ),
        "g5_placebo": inputs.raw_sharpe_val > inputs.placebo_max,
        "g6_alpha": (
            isinstance(alpha_ann, float)
            and isinstance(alpha_t, float)
            and math.isfinite(alpha_ann)
            and math.isfinite(alpha_t)
            and alpha_ann > 0.0
            and alpha_t >= MIN_ALPHA_T_STAT
        ),
        "g7_wfo": inputs.wfo_ratio >= MIN_WFO_STAGE1,
    }
    failures: list[str] = []
    if not gates["g1_spread"]:
        failures.append("signal_spread<=0")
    if summary.sharpe_ratio < MIN_SHARPE:
        failures.append("sharpe<0.5")
    if abs(summary.max_drawdown_pct) > MAX_ABS_MDD_PCT:
        failures.append("mdd>20%")
    if summary.total_trades < MIN_TRADES:
        failures.append("trades<30")
    if not gates["g3_cost2x"]:
        failures.append("cost_2x_fail")
    if not gates["g4_jitter"]:
        failures.append("jitter_fail")
    if not gates["g5_placebo"]:
        failures.append("placebo_fail")
    if not gates["g6_alpha"]:
        failures.append("residual_alpha_t<2.0")
    if not gates["g7_wfo"]:
        failures.append("block_wfo<0.5")
    return gates, failures


def _evaluate_stage2(req: _Stage2Request) -> _Stage2Outcome:
    """Stage 2 홀드아웃(2024-01-01 ~ end)·DSR·Full WFO 승격 판정을 수행한다."""
    oos_ts = pd.Timestamp(OOS_CUTOFF)
    end_ts = pd.Timestamp(req.end)
    holdout_cal = pd.DatetimeIndex(
        req.bench.index[(req.bench.index >= oos_ts) & (req.bench.index <= end_ts)]
    )
    not_tested: list[str] = []
    holdout_summary: BacktestSummary | None = None
    holdout_g0: dict[str, tuple[bool, str]] = {}

    if len(holdout_cal) < MIN_HOLDOUT_DAYS:
        not_tested.append("holdout_missing")
    else:
        ho_port = run_portfolio(
            req.inds,
            req.signals,
            req.bench,
            RunSpec(cost=req.cost, cfg=req.cfg, start=oos_ts, end=end_ts),
        )
        holdout_g0 = _verify_execution_g0(ho_port, req.cfg)
        _fail_if_g0_broken(holdout_g0, prefix="Holdout G0 failed")
        holdout_summary = ho_port.summary

    if req.wfo_n < STAGE2_MIN_WFO_BLOCKS:
        not_tested.append("long_history_missing")

    failures: list[str] = []
    if not req.stage1_passed:
        failures.append("stage2:stage1_failed")
    if not_tested:
        failures.append("stage2:not_tested")
    if req.dsr < STAGE2_MIN_DSR:
        failures.append("stage2:dsr<0.95")
    if req.wfo_n < STAGE2_MIN_WFO_BLOCKS or req.wfo_ratio < STAGE2_MIN_WFO_RATIO:
        failures.append("stage2:block_wfo<5/8")
    if holdout_summary is None:
        failures.append("stage2:holdout_missing")
    elif holdout_summary.net_return_pct <= 0.0 or holdout_summary.sharpe_ratio < MIN_SHARPE:
        failures.append("stage2:holdout_failed")

    passed = req.stage1_passed and not failures and not not_tested
    return _Stage2Outcome(
        holdout_summary=holdout_summary,
        not_tested=not_tested,
        failures=failures,
        passed=passed,
        holdout_g0=holdout_g0,
    )


def _append_ledger(
    args: argparse.Namespace, cfg: H017Config, res: _EvaluationResult
) -> tuple[dict[str, Any], dict[str, Any]]:
    """원장 1행 기록 후 JSON payload와 리포트 데이터 dict를 반환한다."""
    strategy_cfg = _frozen_strategy_config(cfg)
    config = {
        **strategy_cfg,
        "core_strategy_fingerprint": strategy_fingerprint(cfg),
        "start": args.start,
        "end": args.end,
        "stage2": bool(args.stage2),
        "allow_oos": bool(args.allow_oos),
    }
    strat_fp = runner_strategy_fingerprint(cfg)
    config_fp = hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    mode = "oos_holdout" if res.stage2_mode else "is_only"
    measured_failures = (
        list(res.failures) + list(res.stage2_failures) if res.stage2_mode else list(res.failures)
    )
    jitters_payload = [
        {
            "net_return_pct": round(ret, ROUND_METRIC_DIGITS),
            "sharpe": round(sharpe, ROUND_METRIC_DIGITS),
        }
        for ret, sharpe in zip(res.jitter_rets, res.jitter_sharpes, strict=True)
    ]
    signal_diagnostics = {
        "raw_signals_069500": res.raw_signals_counts.get("069500", 0),
        "raw_signals_229200": res.raw_signals_counts.get("229200", 0),
        "raw_signals_total": sum(res.raw_signals_counts.values()),
        "entries_total": res.diagnostics.get("entries", 0),
        "spread_observations": res.n_sig,
        "spread_inactive_observations": res.n_inactive,
    }
    record: dict[str, Any] = {
        "hypothesis_id": HYPOTHESIS_ID,
        "arm": ARM_NAME,
        "mode": mode,
        "executor_mode": "paper_only",
        "git_commit": res.git_commit,
        "config": config,
        "config_fingerprint": config_fp,
        "strategy_fingerprint": strat_fp,
        "data_manifest": res.data_manifest,
        "summary": res.summary.to_dict(),
        "holdout_summary": (
            res.holdout_summary.to_dict() if res.holdout_summary is not None else None
        ),
        "diagnostics": res.diagnostics,
        "signal_diagnostics": signal_diagnostics,
        "g0": {key: {"passed": value[0], "detail": value[1]} for key, value in res.g0.items()},
        "trend_signal_metrics": {
            "spread_20d": _round_or_none(res.spread, ROUND_SPREAD_DIGITS),
            "n_signals": res.n_sig,
            "passed": res.gates["g1_spread"],
        },
        "fixed_horizon_returns": _json_safe(
            {str(key): value for key, value in res.fixed_horizons.items()}
        ),
        "exit_overfit_flag": res.exit_overfit,
        "cost_2x_net_return_pct": res.stressed_ret,
        "jitters": jitters_payload,
        "placebo_metrics": {
            "strategy_sharpe": res.summary.sharpe_ratio,
            "strategy_sharpe_raw": round(res.raw_sharpe, ROUND_RATIO_DIGITS),
            "max_placebo_sharpe": round(res.placebo_max, ROUND_METRIC_DIGITS),
            "max_placebo_sharpe_raw": round(res.placebo_max, ROUND_RATIO_DIGITS),
            "pool_size": res.placebo_pool_size,
            "seeds": list(PLACEBO_SEEDS),
        },
        "residual_alpha": _json_safe(
            {
                "alpha_annualized": res.attribution.get("alpha_annualized"),
                "alpha_t_stat": res.attribution.get("alpha_t_stat"),
                "beta_market": res.attribution.get("beta_market"),
            }
        ),
        "block_wfo": {
            "positive_ratio": round(res.wfo_ratio, ROUND_RATIO_DIGITS),
            "blocks": res.wfo_n,
        },
        "dsr": round(res.dsr, ROUND_RATIO_DIGITS),
        "n_trials": res.n_trials,
        "years_covered": round(res.years, ROUND_METRIC_DIGITS),
        "gates": res.gates,
        "measured_failures": measured_failures,
        "stage2_failures": res.stage2_failures,
        "not_tested": res.not_tested,
        "stage1_passed": res.stage1,
        "stage2_passed": res.stage2,
    }
    safe_record = _json_safe(record)
    assert isinstance(safe_record, Mapping)
    total_rows = append_experiment_ledger(args.ledger, safe_record)
    payload: dict[str, Any] = {
        "hypothesis_id": HYPOTHESIS_ID,
        "arm": ARM_NAME,
        "mode": mode,
        "stage1_passed": res.stage1,
        "stage2_passed": res.stage2,
        "not_tested": res.not_tested,
        "n_trials": res.n_trials,
        "ledger_rows": total_rows,
        "git_commit": res.git_commit,
        "config_fingerprint": config_fp,
        "strategy_fingerprint": strat_fp,
        "data_manifest": res.data_manifest,
        "summary": res.summary.to_dict(),
        "holdout_summary": (
            res.holdout_summary.to_dict() if res.holdout_summary is not None else None
        ),
        "diagnostics": res.diagnostics,
        "signal_diagnostics": signal_diagnostics,
        "g0": {key: value[0] for key, value in res.g0.items()},
        "failures": measured_failures,
        "stage2_failures": res.stage2_failures,
        "dsr": round(res.dsr, ROUND_RATIO_DIGITS),
    }
    report: dict[str, Any] = {
        "payload": payload,
        "mode": mode,
        "start": args.start,
        "end": args.end,
        "summary": res.summary,
        "holdout_summary": res.holdout_summary,
        "raw_sharpe": res.raw_sharpe,
        "stage1": res.stage1,
        "stage2": res.stage2,
        "stage2_mode": res.stage2_mode,
        "stage2_failures": res.stage2_failures,
        "not_tested": res.not_tested,
        "n_trials": res.n_trials,
        "ledger_total": total_rows,
        "dsr": res.dsr,
        "g0": {key: value[0] for key, value in res.g0.items()},
        "git_commit": res.git_commit,
        "config_fingerprint": config_fp,
        "strategy_fingerprint": strat_fp,
        "data_manifest": res.data_manifest,
        "diagnostics": res.diagnostics,
        "signal_diagnostics": signal_diagnostics,
        "spread": res.spread,
        "n_sig": res.n_sig,
        "stressed_ret": res.stressed_ret,
        "placebo_max": res.placebo_max,
        "alpha_ann": res.attribution.get("alpha_annualized"),
        "alpha_t": res.attribution.get("alpha_t_stat"),
        "wfo_ratio": res.wfo_ratio,
        "wfo_pos": res.wfo_pos,
        "wfo_n": res.wfo_n,
        "gates": res.gates,
        "jitters": jitters_payload,
        "fixed_horizons": res.fixed_horizons,
        "per_etf_fixed_horizons": res.per_etf_fixed_horizons,
        "exit_overfit_flag": res.exit_overfit,
        "failures": res.failures,
    }
    return payload, report


def _write_reports(args: argparse.Namespace, report: Mapping[str, Any]) -> None:
    """JSON 및 Markdown 검증 리포트를 파일로 기록한다."""
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(
        json.dumps(_json_safe(report["payload"]), indent=2, ensure_ascii=False, allow_nan=False),
        encoding="utf-8",
    )
    summary: BacktestSummary = report["summary"]
    diags: Mapping[str, int] = report["diagnostics"]
    sig_diags: Mapping[str, int] = report["signal_diagnostics"]
    stage_label = "Stage 2 OOS" if report["stage2_mode"] else "Stage 1 IS"
    spread_val = float(report["spread"])
    spread_str = f"{spread_val:.4%}" if math.isfinite(spread_val) else "N/A"
    lines = [
        f"# H-017 {stage_label} 검증 리포트 ({report['start']} ~ {report['end']})",
        "",
        f"- Mode: `{report['mode']}`",
        f"- Stage 1 Passed: `{report['stage1']}`",
        f"- Stage 2 Passed: `{report['stage2']}`",
        f"- Not Tested: `{report['not_tested']}`",
        f"- n_trials: `{report['n_trials']}` (원장 총 `{report['ledger_total']}`행)",
        f"- DSR: `{report['dsr']:.4f}`",
        f"- Git Commit: `{report['git_commit']}`",
        f"- Config Fingerprint: `{report['config_fingerprint']}`",
        f"- Strategy Fingerprint: `{report['strategy_fingerprint']}`",
        f"- G0: `{report['g0']}`",
        "",
        "## 핵심 지표",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Net Return (%) | {summary.net_return_pct:.2f} |",
        f"| CAGR (%) | {summary.cagr_pct:.2f} |",
        f"| Sharpe (summary / raw) | {summary.sharpe_ratio:.2f} / {report['raw_sharpe']:.4f} |",
        f"| MDD (%) | {summary.max_drawdown_pct:.2f} |",
        f"| Total Trades | {summary.total_trades} |",
        f"| Hit Ratio (%) | {summary.hit_ratio_pct:.1f} |",
        f"| Avg Hold Days | {summary.avg_hold_days:.1f} |",
        f"| Fees (KRW) | {summary.total_fees_krw} |",
        f"| Trend Spread (20d) | {spread_str} (n={report['n_sig']}) |",
        (
            f"| Raw Signals (069500 / 229200 / entries) | "
            f"{sig_diags['raw_signals_069500']} / "
            f"{sig_diags['raw_signals_229200']} / "
            f"{sig_diags['entries_total']} |"
        ),
        f"| Cost 2x Net (%) | {report['stressed_ret']:.2f} |",
        (
            f"| Placebo (raw Sharpe) | strat {report['raw_sharpe']:.4f}"
            f" vs max {report['placebo_max']:.4f} |"
        ),
        f"| Alpha ann | {report['alpha_ann']} |",
        f"| Alpha t | {report['alpha_t']} |",
        f"| Block WFO | {report['wfo_ratio']:.4f} ({report['wfo_pos']}/{report['wfo_n']}) |",
        "",
        "## 게이트 및 진단",
        "",
        f"- G1: `{report['gates']['g1_spread']}`, G2: `{report['gates']['g2_risk']}`",
        f"- G3: `{report['gates']['g3_cost2x']}`, G4: `{report['gates']['g4_jitter']}`",
        f"- G5: `{report['gates']['g5_placebo']}`, G6: `{report['gates']['g6_alpha']}`",
        f"- G7: `{report['gates']['g7_wfo']}`",
        f"- Jitters: `{report['jitters']}`",
        f"- Fixed Horizons (Combined): `{_json_safe(report['fixed_horizons'])}`",
        f"- Fixed Horizons (Per ETF): `{_json_safe(report['per_etf_fixed_horizons'])}`",
        f"- exit_overfit_flag: `{report['exit_overfit_flag']}`",
        f"- Diagnostics: `{dict(diags)}`",
        f"- Data Manifest: `{report['data_manifest']}`",
        f"- Failures: `{report['failures']}`",
    ]
    if report["stage2_failures"]:
        lines.append(f"- Stage 2 Failures: `{report['stage2_failures']}`")
    if diags.get("stale", 0) > 0:
        lines.append(
            f"- 미평가 잔존 경고: stale={diags.get('stale', 0)} (최종일 종가 부재로 강제청산 보류)"
        )
    holdout: BacktestSummary | None = report.get("holdout_summary")
    if report["stage2_mode"]:
        lines.extend(["", "## Stage 2 홀드아웃 (OOS 단독)", ""])
        if holdout is None:
            lines.append("- Holdout Summary: `N/A` (평가 가능 거래일 부족)")
        else:
            lines.extend(
                [
                    "| Metric | Value |",
                    "|---|---|",
                    f"| Net Return (%) | {holdout.net_return_pct:.2f} |",
                    f"| CAGR (%) | {holdout.cagr_pct:.2f} |",
                    f"| Sharpe | {holdout.sharpe_ratio:.2f} |",
                    f"| MDD (%) | {holdout.max_drawdown_pct:.2f} |",
                    f"| Total Trades | {holdout.total_trades} |",
                    f"| Fees (KRW) | {holdout.total_fees_krw} |",
                ]
            )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """CLI 인자를 파싱한다."""
    parser = argparse.ArgumentParser(description="H-017 Stage 1/2 검증 러너")
    parser.add_argument("--etf-069500", type=Path, default=DEFAULT_ETF_069500)
    parser.add_argument("--etf-229200", type=Path, default=DEFAULT_ETF_229200)
    parser.add_argument("--bench-file", type=Path, default=DEFAULT_BENCH)
    parser.add_argument("--start", type=str, default=DEFAULT_START)
    parser.add_argument("--end", type=str, default=DEFAULT_END)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--json-out", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--allow-oos", action="store_true")
    parser.add_argument("--stage2", action="store_true")
    return parser.parse_args(list(argv) if argv is not None else None)


def _run_jitters(
    etf_frames: Mapping[str, pd.DataFrame],
    bench: pd.DataFrame,
    spec: RunSpec,
) -> tuple[list[float], list[float]]:
    """사전 등록된 지터 4종 설정에 대해 수익률과 샤프를 수집한다."""
    jitter_rets: list[float] = []
    jitter_sharpes: list[float] = []
    for jcfg in JITTER_CONFIGS:
        j_inds = {code: compute_indicators(etf_frames[code], jcfg) for code in ETF_CODES}
        j_sigs = {
            code: compute_signal_series(etf_frames[code], jcfg, start=spec.start, end=spec.end)
            for code in ETF_CODES
        }
        j_spec = RunSpec(
            cost=spec.cost,
            cfg=jcfg,
            start=spec.start,
            end=spec.end,
            starting_capital=spec.starting_capital,
        )
        j_port = run_portfolio(j_inds, j_sigs, bench, j_spec)
        jitter_rets.append(j_port.summary.net_return_pct)
        jitter_sharpes.append(j_port.summary.sharpe_ratio)
    return jitter_rets, jitter_sharpes


def _run_placebo_max(
    inds: Mapping[str, pd.DataFrame],
    signals: Mapping[str, pd.Series],
    bench: pd.DataFrame,
    spec: RunSpec,
) -> float:
    """5개 시드 플라시보 실행의 미반올림 샤프 최댓값을 반환한다."""
    placebo_sharpes: list[float] = []
    for seed in PLACEBO_SEEDS:
        p_masks = placebo_masks(inds, signals, seed, (spec.start, spec.end))
        p_port = run_portfolio(inds, p_masks, bench, spec)
        placebo_sharpes.append(raw_sharpe(p_port.equity_curve))
    return max(placebo_sharpes)


def main(argv: Sequence[str] | None = None) -> None:
    """H-017 Stage 1 / Stage 2 평가 1회 실행 및 원장 1행 기록."""
    args = _parse_args(argv)
    cfg = H017Config()
    cost = H017Cost()
    start, end = _guard_cli_and_stage2(args, cfg)
    loaded = _load_inputs(args, start, end)

    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end)
    g0: dict[str, tuple[bool, str]] = {
        "prefix_invariance_ok": _check_prefix_invariance(
            loaded.etf_frames, cfg, start=start_ts, end=end_ts
        )
    }
    _fail_if_g0_broken(g0)

    inds = {code: compute_indicators(loaded.etf_frames[code], cfg) for code in ETF_CODES}
    signals = {
        code: compute_signal_series(loaded.etf_frames[code], cfg, start=start_ts, end=end_ts)
        for code in ETF_CODES
    }
    base_spec = RunSpec(cost=cost, cfg=cfg, start=start_ts, end=end_ts)
    base = run_portfolio(inds, signals, loaded.bench, base_spec)
    g0.update(_verify_execution_g0(base, cfg))
    _fail_if_g0_broken(g0)

    cost_2x = H017Cost(commission=COMMISSION * 2.0, slippage=SLIPPAGE * 2.0)
    stressed_spec = RunSpec(cost=cost_2x, cfg=cfg, start=start_ts, end=end_ts)
    stressed = run_portfolio(inds, signals, loaded.bench, stressed_spec)
    jitter_rets, jitter_sharpes = _run_jitters(loaded.etf_frames, loaded.bench, base_spec)
    placebo_max = _run_placebo_max(inds, signals, loaded.bench, base_spec)

    raw_sharpe_val = raw_sharpe(base.equity_curve)
    spread, n_sig, n_inactive = g1_trend_spread(inds, signals, start=start_ts, end=end_ts)
    attribution = compute_residual_attribution(
        base.equity_curve, loaded.bench, start=start, end=end
    )
    wfo = evaluate_block_wfo(base.equity_curve, block_days=BLOCK_DAYS, purge_days=PURGE_DAYS)
    gates, failures = _gates(
        _GateInputs(
            summary=base.summary,
            raw_sharpe_val=raw_sharpe_val,
            spread=spread,
            stressed_ret=stressed.summary.net_return_pct,
            jitter_rets=jitter_rets,
            jitter_sharpes=jitter_sharpes,
            placebo_max=placebo_max,
            attribution=attribution,
            wfo_ratio=float(wfo.positive_ratio),
        )
    )
    stage1_passed = not failures

    fixed_horizons, per_etf_horizons = _fixed_horizon_diag(inds, signals)
    fixed_means = {key: float(val["mean"]) for key, val in fixed_horizons.items()}
    exit_overfit = exit_overfit_flag(fixed_means, base.summary.net_return_pct / PCT_SCALE)

    returns = base.equity_curve["equity"].astype(float).pct_change().dropna().tolist()
    n_trials = count_ledger_trials(args.ledger) + 1
    dsr = deflated_sharpe_ratio(returns, n_trials)
    years = (end - start).days / DAYS_PER_YEAR

    if args.stage2:
        stage2_outcome = _evaluate_stage2(
            _Stage2Request(
                inds=inds,
                signals=signals,
                bench=loaded.bench,
                end=end,
                cfg=cfg,
                cost=cost,
                stage1_passed=stage1_passed,
                dsr=dsr,
                wfo_n=int(wfo.blocks_evaluated),
                wfo_ratio=float(wfo.positive_ratio),
            )
        )
    else:
        stage2_outcome = _Stage2Outcome(
            holdout_summary=None,
            not_tested=["oos_not_evaluated"],
            failures=[],
            passed=False,
            holdout_g0={},
        )

    raw_counts = {code: int(signals[code].sum()) for code in ETF_CODES}
    res = _EvaluationResult(
        summary=base.summary,
        raw_sharpe=raw_sharpe_val,
        stressed_ret=stressed.summary.net_return_pct,
        jitter_rets=jitter_rets,
        jitter_sharpes=jitter_sharpes,
        placebo_max=placebo_max,
        placebo_pool_size=sum(raw_counts.values()),
        attribution=dict(attribution),
        wfo_pos=int(wfo.positive_blocks),
        wfo_n=int(wfo.blocks_evaluated),
        wfo_ratio=float(wfo.positive_ratio),
        spread=spread,
        n_sig=n_sig,
        n_inactive=n_inactive,
        gates=gates,
        failures=failures,
        stage1=stage1_passed,
        stage2=stage2_outcome.passed,
        stage2_mode=bool(args.stage2),
        stage2_failures=stage2_outcome.failures,
        not_tested=stage2_outcome.not_tested,
        holdout_summary=stage2_outcome.holdout_summary,
        n_trials=n_trials,
        dsr=dsr,
        years=years,
        g0=g0,
        fixed_horizons=fixed_horizons,
        per_etf_fixed_horizons=per_etf_horizons,
        exit_overfit=exit_overfit,
        raw_signals_counts=raw_counts,
        diagnostics=base.diagnostics,
        data_manifest=loaded.data_manifest,
        git_commit=_git_commit(),
        holdout_g0=stage2_outcome.holdout_g0,
    )
    payload, report = _append_ledger(args, cfg, res)
    _write_reports(args, report)
    out(json.dumps(_json_safe(payload), ensure_ascii=False))


if __name__ == "__main__":
    main()
