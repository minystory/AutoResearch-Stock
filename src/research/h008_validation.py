"""H-008 KRX 보통주-우선주 괴리 베타중립 Stage 1 / Stage 2 검증 하네스."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from src.backtest.summary import BacktestOutput, BacktestSummary, compute_summary
from src.collector.investor_flow import normalize_datetime_frame_index
from src.portfolio.h008_pair_beta_neutral import (
    DEFAULT_BENCHMARK_ETF,
    DEFAULT_BETA_LOOKBACK,
    DEFAULT_BETA_MAX,
    DEFAULT_BETA_MIN,
    DEFAULT_CAPITAL,
    DEFAULT_CASH_ETF,
    DEFAULT_COMMISSION_RATE,
    DEFAULT_ENTRY_Z,
    DEFAULT_ETF_NO_TRADE_BAND,
    DEFAULT_EXIT_Z,
    DEFAULT_INVERSE_ETF,
    DEFAULT_MAX_POSITIONS,
    DEFAULT_PAIRS,
    DEFAULT_REBALANCE_DAYS,
    DEFAULT_SLIPPAGE_RATE,
    DEFAULT_SLOT_WEIGHT,
    DEFAULT_Z_LOOKBACK,
    H008EngineConfig,
    compute_pair_dislocation_zscores,
    run_h008_backtest,
)
from src.research.allocator_validation import (
    ExecutorMode,
    compute_residual_attribution,
    config_fingerprint,
)
from src.research.validation_v2 import (
    BlockWfoSummary,
    append_experiment_ledger,
    count_ledger_trials,
    deflated_sharpe_ratio,
    evaluate_block_wfo,
)

DEFAULT_HYPOTHESIS_ID = "H-008"
DEFAULT_ARM = "h008_krx_pair_beta_neutral"
DEFAULT_HOLDOUT_START = date(2024, 1, 1)
DEFAULT_JITTERS: tuple[tuple[float, int], ...] = (
    (-0.75, 120),
    (-1.25, 120),
    (-1.0, 90),
    (-1.0, 180),
)
DEFAULT_PLACEBO_SEEDS: tuple[int, ...] = (7, 17, 29, 43, 59)

COST_MULTIPLIER_2X = 2.0
SIGNAL_FWD_HORIZON = 20
MIN_HOLDOUT_DAYS = 2
MIN_BENCHMARK_BARS = 2
PCT_SCALE = 100.0

_MIN_STAGE1_SHARPE = 0.50
_MAX_STAGE1_ABS_MDD = 20.0
_MIN_ALPHA_T_STAT = 2.0
_MIN_STAGE1_WFO_RATIO = 0.50
_MIN_STAGE2_WFO_RATIO = 0.625
_MIN_STAGE2_WFO_BLOCKS = 8
_MIN_STAGE2_DSR = 0.95
_MIN_HOLDOUT_SHARPE = 0.50
_DEFAULT_BLOCK_DAYS = 126
_DEFAULT_PURGE_DAYS = 5
_TRADING_DAYS_PER_YEAR = 252.0


def _jitter_key(entry_z: float, z_lookback: int) -> str:
    """지터 조합 식별 키(`ez075_z120` 형태)를 생성한다."""
    return f"ez{round(abs(entry_z) * PCT_SCALE):03d}_z{z_lookback:03d}"


EXPECTED_JITTER_KEYS: frozenset[str] = frozenset(
    _jitter_key(ez, zl) for ez, zl in DEFAULT_JITTERS
)


@dataclass(frozen=True, slots=True)
class H008Config:
    """H-008 동결 전략·검증 임계치 설정."""

    hypothesis_id: str = DEFAULT_HYPOTHESIS_ID
    capital: int = DEFAULT_CAPITAL
    pairs: tuple[tuple[str, str], ...] = DEFAULT_PAIRS
    inverse_etf: str = DEFAULT_INVERSE_ETF
    cash_etf: str = DEFAULT_CASH_ETF
    benchmark_etf: str = DEFAULT_BENCHMARK_ETF
    z_lookback: int = DEFAULT_Z_LOOKBACK
    entry_z: float = DEFAULT_ENTRY_Z
    exit_z: float = DEFAULT_EXIT_Z
    max_positions: int = DEFAULT_MAX_POSITIONS
    slot_weight: float = DEFAULT_SLOT_WEIGHT
    beta_lookback: int = DEFAULT_BETA_LOOKBACK
    beta_min: float = DEFAULT_BETA_MIN
    beta_max: float = DEFAULT_BETA_MAX
    rebalance_days: int = DEFAULT_REBALANCE_DAYS
    etf_no_trade_band: float = DEFAULT_ETF_NO_TRADE_BAND
    commission_rate: float = DEFAULT_COMMISSION_RATE
    slippage_rate: float = DEFAULT_SLIPPAGE_RATE
    jitters: tuple[tuple[float, int], ...] = DEFAULT_JITTERS
    placebo_seeds: tuple[int, ...] = DEFAULT_PLACEBO_SEEDS
    holdout_start: date = DEFAULT_HOLDOUT_START
    min_sharpe: float = _MIN_STAGE1_SHARPE
    max_abs_mdd_pct: float = _MAX_STAGE1_ABS_MDD
    min_alpha_t_stat: float = _MIN_ALPHA_T_STAT
    min_stage1_wfo_ratio: float = _MIN_STAGE1_WFO_RATIO
    min_stage2_wfo_ratio: float = _MIN_STAGE2_WFO_RATIO
    min_stage2_wfo_blocks: int = _MIN_STAGE2_WFO_BLOCKS
    min_dsr: float = _MIN_STAGE2_DSR
    min_holdout_sharpe: float = _MIN_HOLDOUT_SHARPE
    block_days: int = _DEFAULT_BLOCK_DAYS
    purge_days: int = _DEFAULT_PURGE_DAYS

    def to_engine_config(
        self,
        *,
        entry_z: float | None = None,
        z_lookback: int | None = None,
        cost_multiplier: float = 1.0,
        enable_inverse_hedge: bool = True,
    ) -> H008EngineConfig:
        """엔진 실행용 ``H008EngineConfig``로 변환한다."""
        return H008EngineConfig(
            pairs=self.pairs,
            inverse_etf=self.inverse_etf,
            cash_etf=self.cash_etf,
            benchmark_etf=self.benchmark_etf,
            z_lookback=self.z_lookback if z_lookback is None else z_lookback,
            entry_z=self.entry_z if entry_z is None else entry_z,
            exit_z=self.exit_z,
            max_positions=self.max_positions,
            slot_weight=self.slot_weight,
            beta_lookback=self.beta_lookback,
            beta_min=self.beta_min,
            beta_max=self.beta_max,
            rebalance_days=self.rebalance_days,
            etf_no_trade_band=self.etf_no_trade_band,
            capital=self.capital,
            commission_rate=self.commission_rate,
            slippage_rate=self.slippage_rate,
            cost_multiplier=cost_multiplier,
            enable_inverse_hedge=enable_inverse_hedge,
        )


@dataclass(frozen=True, slots=True)
class H008Dataset:
    """H-008 검증용 개별주·ETF 가격 및 벤치마크 데이터 묶음."""

    stock_prices: Mapping[str, pd.DataFrame]
    inverse_etf: pd.DataFrame
    cash_etf: pd.DataFrame
    benchmark: pd.DataFrame
    days: Sequence[date]


@dataclass(frozen=True, slots=True)
class PlaceboSeedResult:
    """단일 시드 횡단면 Z-score 치환 플라시보 결과."""

    seed: int
    sharpe: float
    net_return_pct: float
    max_drawdown_pct: float


@dataclass(frozen=True, slots=True)
class H008Report:
    """H-008 Stage 1 / Stage 2 검증 결과 리포트."""

    hypothesis_id: str
    executor_mode: ExecutorMode
    allow_oos: bool
    summary: BacktestSummary
    unhedged_long_only: BacktestSummary
    benchmark_summary: BacktestSummary
    holdout_summary: BacktestSummary | None
    signal_spread_metrics: dict[str, float | int | bool]
    cost_2x_net_return_pct: float
    jitters: dict[str, dict[str, float | int]]
    placebo_results: tuple[PlaceboSeedResult, ...]
    placebo_metrics: dict[str, float]
    residual_alpha: dict[str, float | str | None]
    block_wfo: BlockWfoSummary
    dsr: float
    n_trials: int
    not_tested: tuple[str, ...]
    gates: dict[str, bool]
    stage1_passed: bool
    stage2_passed: bool
    failed_gates: tuple[str, ...]
    config_fingerprint: str
    ledger_rows_after: int | None

    def to_dict(self) -> dict[str, object]:
        """리포트 결과를 JSON 직렬화 가능한 딕셔너리로 변환한다."""
        return {
            "hypothesis_id": self.hypothesis_id,
            "executor_mode": self.executor_mode.value,
            "allow_oos": self.allow_oos,
            "summary": self.summary.to_dict(),
            "unhedged_long_only": self.unhedged_long_only.to_dict(),
            "benchmark_summary": self.benchmark_summary.to_dict(),
            "holdout_summary": (
                self.holdout_summary.to_dict()
                if self.holdout_summary is not None
                else None
            ),
            "signal_spread_metrics": dict(self.signal_spread_metrics),
            "cost_2x_net_return_pct": self.cost_2x_net_return_pct,
            "jitters": dict(self.jitters),
            "placebo_results": [asdict(item) for item in self.placebo_results],
            "placebo_metrics": dict(self.placebo_metrics),
            "residual_alpha": dict(self.residual_alpha),
            "block_wfo": asdict(self.block_wfo),
            "dsr": self.dsr,
            "n_trials": self.n_trials,
            "not_tested": list(self.not_tested),
            "gates": dict(self.gates),
            "stage1_passed": self.stage1_passed,
            "stage2_passed": self.stage2_passed,
            "failed_gates": list(self.failed_gates),
            "config_fingerprint": self.config_fingerprint,
            "ledger_rows_after": self.ledger_rows_after,
        }


@dataclass(frozen=True, slots=True)
class _Stage1Metrics:
    """Stage 1 7개 게이트 판정에 필요한 계측치 묶음."""

    signal_spread_passed: bool
    base_summary: BacktestSummary
    cost_2x_net: float
    jitters: Mapping[str, Mapping[str, float | int]]
    placebo_results: Sequence[PlaceboSeedResult]
    residual_alpha: Mapping[str, float | str | None]
    block_wfo: BlockWfoSummary


@dataclass(frozen=True, slots=True)
class _Stage1Artifacts:
    """Stage 1 내부 산출물 묶음."""

    base_output: BacktestOutput
    unhedged_long_only: BacktestSummary
    benchmark_summary: BacktestSummary
    signal_spread_metrics: dict[str, float | int | bool]
    cost_2x_net_return_pct: float
    jitters: dict[str, dict[str, float | int]]
    placebo_results: tuple[PlaceboSeedResult, ...]
    placebo_metrics: dict[str, float]
    residual_alpha: dict[str, float | str | None]
    block_wfo: BlockWfoSummary
    gates: dict[str, bool]
    passed: bool
    failures: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Stage2Inputs:
    """Stage 2 게이트 판정 입력 묶음."""

    stage1_passed: bool
    allow_oos: bool
    not_tested: tuple[str, ...]
    dsr: float
    block_wfo: BlockWfoSummary
    holdout_summary: BacktestSummary | None


@dataclass(frozen=True, slots=True)
class _Stage2Artifacts:
    """Stage 2 및 원장 기록용 산출물 묶음."""

    allow_oos: bool
    fingerprint: str
    years_covered: float
    holdout_summary: BacktestSummary | None
    dsr: float
    n_trials: int
    not_tested: tuple[str, ...]
    stage2_passed: bool
    failed_gates: tuple[str, ...]


def _build_float_price_maps(
    frames: Mapping[str, pd.DataFrame],
    *,
    end_day: date | None = None,
) -> tuple[dict[str, dict[date, float]], dict[str, dict[date, float]]]:
    """종목별 유효 양수 시가·종가를 ``end_day`` 이하로 인과 절단해 딕셔너리로 구성한다."""
    open_map: dict[str, dict[date, float]] = {}
    close_map: dict[str, dict[date, float]] = {}
    for code, frame in frames.items():
        if frame.empty:
            open_map[code] = {}
            close_map[code] = {}
            continue
        norm = normalize_datetime_frame_index(frame)
        if end_day is not None:
            norm = norm.loc[norm.index <= pd.Timestamp(end_day)]
        o_col = "open" if "open" in norm.columns else "Open"
        c_col = "close" if "close" in norm.columns else "Close"
        if o_col not in norm.columns or c_col not in norm.columns:
            open_map[code] = {}
            close_map[code] = {}
            continue
        opens = pd.to_numeric(norm[o_col], errors="coerce").to_numpy(dtype=float)
        closes = pd.to_numeric(norm[c_col], errors="coerce").to_numpy(dtype=float)
        dates = [pd.Timestamp(ts).date() for ts in norm.index]
        open_map[code] = {
            day: float(val)
            for day, val in zip(dates, opens, strict=True)
            if math.isfinite(val) and val > 0.0
        }
        close_map[code] = {
            day: float(val)
            for day, val in zip(dates, closes, strict=True)
            if math.isfinite(val) and val > 0.0
        }
    return open_map, close_map


def _pair_forward_relative_return(
    open_map: Mapping[str, Mapping[date, float]],
    close_map: Mapping[str, Mapping[date, float]],
    pair: tuple[str, str],
    entry_day: date,
    exit_day: date,
) -> float | None:
    """단일 페어의 ``entry_day`` 시가 → ``exit_day`` 종가 상대수익률(우선주-보통주)을 계산한다."""
    common, pref = pair
    p_open = open_map.get(pref, {}).get(entry_day)
    p_close = close_map.get(pref, {}).get(exit_day)
    c_open = open_map.get(common, {}).get(entry_day)
    c_close = close_map.get(common, {}).get(exit_day)
    if p_open is None or p_close is None or c_open is None or c_close is None:
        return None
    rel = ((p_close / p_open) - 1.0) - ((c_close / c_open) - 1.0)
    return rel if math.isfinite(rel) else None


def evaluate_pair_signal_spread(
    stock_prices: Mapping[str, pd.DataFrame],
    days: Sequence[date],
    cfg: H008Config | None = None,
    *,
    horizon: int = SIGNAL_FWD_HORIZON,
) -> dict[str, float | int | bool]:
    """괴리 진입(Z <= entry_z) vs 비진입(Z > exit_z) 20일 선행 상대수익률 스프레드를 검증한다."""
    active_cfg = cfg or H008Config()
    sorted_days = sorted(days)
    end_day = sorted_days[-1] if sorted_days else None
    norm_stocks = {
        code: normalize_datetime_frame_index(df) for code, df in stock_prices.items()
    }
    open_map, close_map = _build_float_price_maps(norm_stocks, end_day=end_day)

    entry_rels: list[float] = []
    exit_rels: list[float] = []
    limit = len(sorted_days) - 1 - horizon
    for idx in range(max(0, limit)):
        if idx % active_cfg.rebalance_days != 0:
            continue
        signal_day = sorted_days[idx]
        entry_day = sorted_days[idx + 1]
        exit_day = sorted_days[idx + 1 + horizon]
        zscores = compute_pair_dislocation_zscores(
            norm_stocks, signal_day, active_cfg.pairs, active_cfg.z_lookback
        )
        for pair in active_cfg.pairs:
            _, pref = pair
            z_val = zscores.get(pref)
            if z_val is None or not math.isfinite(z_val):
                continue
            rel = _pair_forward_relative_return(
                open_map, close_map, pair, entry_day, exit_day
            )
            if rel is None:
                continue
            rel_pct = rel * PCT_SCALE
            if z_val <= active_cfg.entry_z:
                entry_rels.append(rel_pct)
            elif z_val > active_cfg.exit_z:
                exit_rels.append(rel_pct)

    entry_mean = float(np.mean(entry_rels)) if entry_rels else float("nan")
    exit_mean = float(np.mean(exit_rels)) if exit_rels else float("nan")
    spread = (
        entry_mean - exit_mean
        if math.isfinite(entry_mean) and math.isfinite(exit_mean)
        else float("nan")
    )
    passed = (
        len(entry_rels) > 0
        and len(exit_rels) > 0
        and math.isfinite(spread)
        and spread > 0.0
    )
    return {
        "entry_count": len(entry_rels),
        "exit_count": len(exit_rels),
        "entry_mean_pct": round(entry_mean, 4) if math.isfinite(entry_mean) else 0.0,
        "exit_mean_pct": round(exit_mean, 4) if math.isfinite(exit_mean) else 0.0,
        "spread_pct": round(spread, 4) if math.isfinite(spread) else 0.0,
        "passed": passed,
    }


def run_cross_sectional_placebo(
    dataset: H008Dataset,
    *,
    config: H008Config | None = None,
    seeds: Sequence[int] | None = None,
) -> tuple[PlaceboSeedResult, ...]:
    """리밸런싱일별 11쌍 Z-score를 횡단면 치환한 5-시드 플라시보를 실행한다."""
    cfg = config or H008Config()
    engine_cfg = cfg.to_engine_config()
    seed_list = tuple(seeds) if seeds is not None else cfg.placebo_seeds
    sorted_days = sorted(dataset.days)
    rebal_days = [
        day
        for idx, day in enumerate(sorted_days)
        if idx % cfg.rebalance_days == 0 and idx < len(sorted_days) - 1
    ]
    norm_stocks = {
        code: normalize_datetime_frame_index(df) for code, df in dataset.stock_prices.items()
    }
    actual_zscores = {
        day: compute_pair_dislocation_zscores(norm_stocks, day, cfg.pairs, cfg.z_lookback)
        for day in rebal_days
    }
    all_prefs = [pref for _, pref in cfg.pairs]

    results: list[PlaceboSeedResult] = []
    for seed in seed_list:
        rng = np.random.default_rng(seed)
        shuffled_by_day: dict[date, dict[str, float]] = {}
        for day in rebal_days:
            day_z = actual_zscores[day]
            valid_prefs = [pref for pref in all_prefs if pref in day_z]
            if not valid_prefs:
                shuffled_by_day[day] = {}
                continue
            vals = np.array([day_z[pref] for pref in valid_prefs], dtype=float)
            permuted = rng.permutation(vals)
            shuffled_by_day[day] = {
                pref: float(permuted[idx]) for idx, pref in enumerate(valid_prefs)
            }

        out = run_h008_backtest(
            dataset.stock_prices,
            dataset.inverse_etf,
            dataset.cash_etf,
            dataset.benchmark,
            sorted_days,
            config=engine_cfg,
            zscores_by_day=shuffled_by_day,
        )
        results.append(
            PlaceboSeedResult(
                seed=seed,
                sharpe=float(out.summary.sharpe_ratio),
                net_return_pct=float(out.summary.net_return_pct),
                max_drawdown_pct=float(out.summary.max_drawdown_pct),
            )
        )
    return tuple(results)


def _summarize_placebo(results: Sequence[PlaceboSeedResult]) -> dict[str, float]:
    """플라시보 시드 결과 묶음에서 최대·중앙 Sharpe 및 중앙 순수익률을 집계한다."""
    if not results:
        return {
            "max_sharpe": float("nan"),
            "median_sharpe": float("nan"),
            "median_net_return_pct": float("nan"),
        }
    sharpes = [item.sharpe for item in results]
    nets = [item.net_return_pct for item in results]
    return {
        "max_sharpe": float(max(sharpes)),
        "median_sharpe": float(np.median(sharpes)),
        "median_net_return_pct": float(np.median(nets)),
    }


def _compute_benchmark_summary(
    benchmark: pd.DataFrame,
    days: Sequence[date],
    capital: int,
) -> BacktestSummary:
    """벤치마크(102110) Buy & Hold 성과를 ``BacktestSummary``로 계산한다."""
    empty = BacktestSummary(0.0, 0.0, 0.0, 0.0, 0.0, 0, 0, 0, 0.0)
    if not days or benchmark.empty:
        return empty
    sorted_days = sorted(days)
    norm = normalize_datetime_frame_index(benchmark)
    c_col = "close" if "close" in norm.columns else "Close"
    if c_col not in norm.columns:
        return empty

    sliced = norm.loc[
        (norm.index >= pd.Timestamp(sorted_days[0]))
        & (norm.index <= pd.Timestamp(sorted_days[-1]))
    ]
    closes = pd.to_numeric(sliced[c_col], errors="coerce").dropna()
    valid = closes[np.isfinite(closes) & (closes > 0.0)]
    if len(valid) < MIN_BENCHMARK_BARS:
        return empty

    first_close = float(valid.iloc[0])
    equity = [float(capital) * (float(px) / first_close) for px in valid.to_numpy(dtype=float)]
    valid_dates = [pd.Timestamp(ts).date() for ts in valid.index]
    return compute_summary(equity, [], valid_dates, capital, total_fees=0)


def _safe_residual_attribution(
    equity_curve: pd.DataFrame, benchmark: pd.DataFrame, days: Sequence[date]
) -> dict[str, float | str | None]:
    """인덱스 정합성 확보 후 벤치마크(102110) 대비 잔여 알파를 계산한다."""
    if not days or equity_curve.empty or benchmark.empty:
        return {"verdict": "INSUFFICIENT_DATA", "alpha_annualized": None, "alpha_t_stat": None}
    eq_norm = normalize_datetime_frame_index(equity_curve)
    mkt_norm = normalize_datetime_frame_index(benchmark)
    if "close" not in mkt_norm.columns and "Close" in mkt_norm.columns:
        mkt_norm = mkt_norm.rename(columns={"Close": "close"})
    return compute_residual_attribution(eq_norm, mkt_norm, start=days[0], end=days[-1])


def _is_finite_ge(value: object, bound: float) -> bool:
    """유한 실수이면서 ``>= bound`` 인지 판정한다(NaN/비수치는 False)."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) >= bound
    )


def _is_finite_gt(value: object, bound: float) -> bool:
    """유한 실수이면서 ``> bound`` 인지 판정한다(NaN/비수치는 False)."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) > bound
    )


def _evaluate_stage1_gates(
    cfg: H008Config, metrics: _Stage1Metrics
) -> tuple[dict[str, bool], tuple[str, ...]]:
    """Stage 1 7개 게이트 통과 여부와 실패 목록을 산출한다(NaN 지표 fail-closed)."""
    mdd = metrics.base_summary.max_drawdown_pct
    risk_adjusted_ok = (
        _is_finite_ge(metrics.base_summary.sharpe_ratio, cfg.min_sharpe)
        and math.isfinite(mdd)
        and abs(mdd) <= cfg.max_abs_mdd_pct
    )
    cost_2x_ok = _is_finite_gt(metrics.cost_2x_net, 0.0)
    jitters_ok = bool(metrics.jitters) and all(
        _is_finite_gt(entry["net_return_pct"], 0.0) and _is_finite_gt(entry["sharpe"], 0.0)
        for entry in metrics.jitters.values()
    )
    placebo_ok = (
        bool(metrics.placebo_results)
        and all(math.isfinite(item.sharpe) for item in metrics.placebo_results)
        and _is_finite_gt(
            metrics.base_summary.sharpe_ratio,
            max(item.sharpe for item in metrics.placebo_results),
        )
    )
    residual_alpha_ok = _is_finite_gt(
        metrics.residual_alpha.get("alpha_annualized"), 0.0
    ) and _is_finite_ge(metrics.residual_alpha.get("alpha_t_stat"), cfg.min_alpha_t_stat)
    block_wfo_ok = metrics.block_wfo.blocks_evaluated > 0 and _is_finite_ge(
        metrics.block_wfo.positive_ratio, cfg.min_stage1_wfo_ratio
    )

    gates: dict[str, bool] = {
        "stage1:signal_spread": bool(metrics.signal_spread_passed),
        "stage1:risk_adjusted": risk_adjusted_ok,
        "stage1:cost_2x": cost_2x_ok,
        "stage1:param_jitters": jitters_ok,
        "stage1:placebo": placebo_ok,
        "stage1:residual_alpha": residual_alpha_ok,
        "stage1:block_wfo": block_wfo_ok,
    }
    failures = tuple(name for name, passed in gates.items() if not passed)
    return gates, failures


def _run_jitters(
    dataset: H008Dataset, cfg: H008Config, sorted_days: Sequence[date]
) -> dict[str, dict[str, float | int]]:
    """4종 파라미터 지터(entry_z · z_lookback) 백테스트 결과를 집계한다."""
    jitter_outputs: dict[str, dict[str, float | int]] = {}
    for j_entry_z, j_z_lookback in cfg.jitters:
        j_cfg = cfg.to_engine_config(entry_z=j_entry_z, z_lookback=j_z_lookback)
        j_out = run_h008_backtest(
            dataset.stock_prices,
            dataset.inverse_etf,
            dataset.cash_etf,
            dataset.benchmark,
            sorted_days,
            config=j_cfg,
        )
        jitter_outputs[_jitter_key(j_entry_z, j_z_lookback)] = {
            "net_return_pct": float(j_out.summary.net_return_pct),
            "sharpe": float(j_out.summary.sharpe_ratio),
            "max_drawdown_pct": float(j_out.summary.max_drawdown_pct),
            "total_trades": int(j_out.summary.total_trades),
        }
    return jitter_outputs


def _evaluate_stage1(dataset: H008Dataset, cfg: H008Config) -> _Stage1Artifacts:
    """대상 기간 데이터셋에 대해 Stage 1 7개 게이트 및 보조 비교군을 실행한다."""
    sorted_days = sorted(dataset.days)
    base_cfg = cfg.to_engine_config()

    signal_metrics = evaluate_pair_signal_spread(dataset.stock_prices, sorted_days, cfg)
    base_out = run_h008_backtest(
        dataset.stock_prices,
        dataset.inverse_etf,
        dataset.cash_etf,
        dataset.benchmark,
        sorted_days,
        config=base_cfg,
    )
    unhedged_out = run_h008_backtest(
        dataset.stock_prices,
        dataset.inverse_etf,
        dataset.cash_etf,
        dataset.benchmark,
        sorted_days,
        config=cfg.to_engine_config(enable_inverse_hedge=False),
    )
    benchmark_summary = _compute_benchmark_summary(
        dataset.benchmark, sorted_days, cfg.capital
    )
    cost_2x_out = run_h008_backtest(
        dataset.stock_prices,
        dataset.inverse_etf,
        dataset.cash_etf,
        dataset.benchmark,
        sorted_days,
        config=cfg.to_engine_config(cost_multiplier=COST_MULTIPLIER_2X),
    )

    jitters = _run_jitters(dataset, cfg, sorted_days)
    placebo_results = run_cross_sectional_placebo(dataset, config=cfg)
    placebo_metrics = _summarize_placebo(placebo_results)
    residual_alpha = _safe_residual_attribution(
        base_out.equity_curve, dataset.benchmark, sorted_days
    )
    block_wfo = evaluate_block_wfo(
        base_out.equity_curve, block_days=cfg.block_days, purge_days=cfg.purge_days
    )
    gates, failures = _evaluate_stage1_gates(
        cfg,
        _Stage1Metrics(
            signal_spread_passed=bool(signal_metrics["passed"]),
            base_summary=base_out.summary,
            cost_2x_net=float(cost_2x_out.summary.net_return_pct),
            jitters=jitters,
            placebo_results=placebo_results,
            residual_alpha=residual_alpha,
            block_wfo=block_wfo,
        ),
    )
    return _Stage1Artifacts(
        base_output=base_out,
        unhedged_long_only=unhedged_out.summary,
        benchmark_summary=benchmark_summary,
        signal_spread_metrics=signal_metrics,
        cost_2x_net_return_pct=float(cost_2x_out.summary.net_return_pct),
        jitters=jitters,
        placebo_results=placebo_results,
        placebo_metrics=placebo_metrics,
        residual_alpha=residual_alpha,
        block_wfo=block_wfo,
        gates=gates,
        passed=len(failures) == 0,
        failures=failures,
    )


def _run_holdout_standalone(
    dataset: H008Dataset, cfg: H008Config
) -> BacktestSummary | None:
    """홀드아웃 구간(``days >= holdout_start``) 단독 읽기 전용 백테스트 요약을 산출한다."""
    holdout_days = sorted(day for day in dataset.days if day >= cfg.holdout_start)
    if len(holdout_days) < MIN_HOLDOUT_DAYS:
        return None
    out = run_h008_backtest(
        dataset.stock_prices,
        dataset.inverse_etf,
        dataset.cash_etf,
        dataset.benchmark,
        holdout_days,
        config=cfg.to_engine_config(),
    )
    return out.summary


def _collect_stage2_failures(
    cfg: H008Config, inputs: _Stage2Inputs
) -> tuple[str, ...]:
    """Stage 2(DSR·블록 WFO·홀드아웃 단독) 게이트 실패 사유를 수집한다."""
    if not inputs.allow_oos:
        return ("stage2:oos_blocked",)
    failures: list[str] = []
    if not inputs.stage1_passed:
        failures.append("stage2:stage1_failed")
    if inputs.not_tested:
        failures.append("stage2:not_tested")
    if not _is_finite_ge(inputs.dsr, cfg.min_dsr):
        failures.append("stage2:dsr_below_095")
    if (
        inputs.block_wfo.blocks_evaluated < cfg.min_stage2_wfo_blocks
        or not _is_finite_ge(inputs.block_wfo.positive_ratio, cfg.min_stage2_wfo_ratio)
    ):
        failures.append("stage2:block_wfo")
    if inputs.holdout_summary is None:
        failures.append("stage2:holdout_empty")
    elif not _is_finite_gt(
        inputs.holdout_summary.net_return_pct, 0.0
    ) or not _is_finite_ge(inputs.holdout_summary.sharpe_ratio, cfg.min_holdout_sharpe):
        failures.append("stage2:holdout_failed")
    return tuple(failures)


def _append_h008_ledger_row(
    ledger_path: Path,
    cfg: H008Config,
    stage1: _Stage1Artifacts,
    stage2: _Stage2Artifacts,
) -> int:
    """단일 실행 결과를 실험 원장(JSONL)에 정확히 1줄 추가한다."""
    measured_failures = [
        reason for reason in stage2.failed_gates if reason != "stage2:oos_blocked"
    ]
    record: dict[str, object] = {
        "hypothesis_id": cfg.hypothesis_id,
        "arm": DEFAULT_ARM,
        "mode": "oos_holdout" if stage2.allow_oos else "is_only",
        "executor_mode": ExecutorMode.PAPER_ONLY.value,
        "config": asdict(cfg),
        "config_fingerprint": stage2.fingerprint,
        "summary": stage1.base_output.summary.to_dict(),
        "unhedged_long_only": stage1.unhedged_long_only.to_dict(),
        "benchmark_summary": stage1.benchmark_summary.to_dict(),
        "holdout_summary": (
            stage2.holdout_summary.to_dict()
            if stage2.holdout_summary is not None
            else None
        ),
        "signal_spread_metrics": stage1.signal_spread_metrics,
        "cost_2x_net_return_pct": stage1.cost_2x_net_return_pct,
        "jitters": stage1.jitters,
        "placebo_results": [asdict(item) for item in stage1.placebo_results],
        "placebo_metrics": stage1.placebo_metrics,
        "residual_alpha": stage1.residual_alpha,
        "block_wfo": asdict(stage1.block_wfo),
        "gates": stage1.gates,
        "dsr": stage2.dsr,
        "n_trials": stage2.n_trials,
        "not_tested": list(stage2.not_tested),
        "stage1_passed": stage1.passed,
        "stage2_passed": stage2.stage2_passed,
        "measured_failures": measured_failures,
        "years_covered": stage2.years_covered,
    }
    return append_experiment_ledger(ledger_path, record)


def evaluate_h008(
    dataset: H008Dataset,
    config: H008Config | None = None,
    *,
    allow_oos: bool = False,
    ledger_path: Path | None = None,
) -> H008Report:
    """H-008 전략의 Stage 1 / Stage 2(OOS·DSR·홀드아웃) 검증 및 원장 기록을 수행한다."""
    cfg = replace(config) if config is not None else H008Config()
    sorted_days = sorted(dataset.days)
    if sorted_days and max(sorted_days) >= cfg.holdout_start and not allow_oos:
        raise ValueError("OOS period requires explicit allow_oos=True")

    stage1 = _evaluate_stage1(dataset, cfg)
    prior_trials = count_ledger_trials(ledger_path) if ledger_path is not None else 0
    n_trials = prior_trials + 1
    fingerprint = config_fingerprint(asdict(cfg))

    daily_rets = (
        stage1.base_output.equity_curve["equity"]
        .astype(float)
        .pct_change()
        .dropna()
        .tolist()
    )
    dsr = deflated_sharpe_ratio(daily_rets, n_trials=n_trials)
    not_tested: tuple[str, ...] = () if allow_oos else ("oos_not_evaluated",)
    holdout_summary = _run_holdout_standalone(dataset, cfg) if allow_oos else None
    s2_failures = _collect_stage2_failures(
        cfg,
        _Stage2Inputs(
            stage1_passed=stage1.passed,
            allow_oos=allow_oos,
            not_tested=not_tested,
            dsr=dsr,
            block_wfo=stage1.block_wfo,
            holdout_summary=holdout_summary,
        ),
    )
    all_failures = tuple(stage1.failures) + s2_failures
    stage2_passed = stage1.passed and len(s2_failures) == 0

    years_covered = (
        round(len(sorted_days) / _TRADING_DAYS_PER_YEAR, 2) if sorted_days else 0.0
    )
    stage2 = _Stage2Artifacts(
        allow_oos=allow_oos,
        fingerprint=fingerprint,
        years_covered=years_covered,
        holdout_summary=holdout_summary,
        dsr=dsr,
        n_trials=n_trials,
        not_tested=not_tested,
        stage2_passed=stage2_passed,
        failed_gates=all_failures,
    )
    ledger_rows = (
        _append_h008_ledger_row(ledger_path, cfg, stage1, stage2)
        if ledger_path is not None
        else None
    )
    return H008Report(
        hypothesis_id=cfg.hypothesis_id,
        executor_mode=ExecutorMode.PAPER_ONLY,
        allow_oos=allow_oos,
        summary=stage1.base_output.summary,
        unhedged_long_only=stage1.unhedged_long_only,
        benchmark_summary=stage1.benchmark_summary,
        holdout_summary=stage2.holdout_summary,
        signal_spread_metrics=stage1.signal_spread_metrics,
        cost_2x_net_return_pct=stage1.cost_2x_net_return_pct,
        jitters=stage1.jitters,
        placebo_results=stage1.placebo_results,
        placebo_metrics=stage1.placebo_metrics,
        residual_alpha=stage1.residual_alpha,
        block_wfo=stage1.block_wfo,
        dsr=stage2.dsr,
        n_trials=stage2.n_trials,
        not_tested=stage2.not_tested,
        gates=stage1.gates,
        stage1_passed=stage1.passed,
        stage2_passed=stage2.stage2_passed,
        failed_gates=stage2.failed_gates,
        config_fingerprint=fingerprint,
        ledger_rows_after=ledger_rows,
    )
