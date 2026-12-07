"""H-009 분기 CAPM 잔차 모멘텀 + 레짐 조건부 베타헤지 Stage 1 / Stage 2 검증 하네스."""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from src.backtest.summary import BacktestOutput, BacktestSummary, compute_summary
from src.collector.investor_flow import normalize_datetime_frame_index
from src.portfolio.h009_residual_mom import (
    DEFAULT_BENCHMARK_ETF,
    DEFAULT_BETA_LOOKBACK,
    DEFAULT_BETA_MAX,
    DEFAULT_BETA_MIN,
    DEFAULT_BUFFER_RANK,
    DEFAULT_CAPITAL,
    DEFAULT_CASH_ETF,
    DEFAULT_COMMISSION_RATE,
    DEFAULT_EQUITY_BUDGET,
    DEFAULT_ETF_NO_TRADE_BAND,
    DEFAULT_HEDGE_REBALANCE_DAYS,
    DEFAULT_INVERSE_ETF,
    DEFAULT_MAX_STOCK_WEIGHT,
    DEFAULT_MIN_ADTV20_KRW,
    DEFAULT_MIN_REG_DAYS,
    DEFAULT_REG_LOOKBACK,
    DEFAULT_REGIME_MA_DAYS,
    DEFAULT_SKIP_DAYS,
    DEFAULT_SLIPPAGE_RATE,
    DEFAULT_STOCK_REBALANCE_DAYS,
    DEFAULT_TOP_K,
    DEFAULT_TOP_N_MCAP,
    DEFAULT_VOL_FLOOR,
    DEFAULT_VOL_LOOKBACK,
    H009EngineConfig,
    build_normalized_price_cache,
    compute_residual_momentum_scores,
    run_h009_backtest,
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

DEFAULT_HYPOTHESIS_ID = "H-009"
DEFAULT_ARM = "h009_residual_mom_hedged"
DEFAULT_HOLDOUT_START = date(2024, 1, 1)
DEFAULT_JITTERS: tuple[tuple[int, int], ...] = (
    (10, 120),
    (20, 120),
    (15, 90),
    (15, 180),
)
DEFAULT_PLACEBO_SEEDS: tuple[int, ...] = (7, 17, 29, 43, 59)

COST_MULTIPLIER_2X = 2.0
IC_FWD_HORIZON = 60
MIN_IC_STOCKS = 10
MIN_IC_REBALANCES = 2
MIN_IC_T_STAT = 1.5
MIN_HOLDOUT_DAYS = 2
MIN_BENCHMARK_BARS = 2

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


def _jitter_key(top_k: int, regime_ma_days: int) -> str:
    """지터 조합 식별 키(`k10_ma120` 형태)를 생성한다."""
    return f"k{top_k:02d}_ma{regime_ma_days:03d}"


EXPECTED_JITTER_KEYS: frozenset[str] = frozenset(
    _jitter_key(top_k, ma_days) for top_k, ma_days in DEFAULT_JITTERS
)


@dataclass(frozen=True, slots=True)
class H009Config:
    """H-009 동결 전략·검증 임계치 설정."""

    hypothesis_id: str = DEFAULT_HYPOTHESIS_ID
    capital: int = DEFAULT_CAPITAL
    inverse_etf: str = DEFAULT_INVERSE_ETF
    cash_etf: str = DEFAULT_CASH_ETF
    benchmark_etf: str = DEFAULT_BENCHMARK_ETF
    top_n_mcap: int = DEFAULT_TOP_N_MCAP
    min_adtv20_krw: float = DEFAULT_MIN_ADTV20_KRW
    reg_lookback: int = DEFAULT_REG_LOOKBACK
    skip_days: int = DEFAULT_SKIP_DAYS
    min_reg_days: int = DEFAULT_MIN_REG_DAYS
    top_k: int = DEFAULT_TOP_K
    buffer_rank: int = DEFAULT_BUFFER_RANK
    equity_budget: float = DEFAULT_EQUITY_BUDGET
    max_stock_weight: float = DEFAULT_MAX_STOCK_WEIGHT
    vol_lookback: int = DEFAULT_VOL_LOOKBACK
    vol_floor: float = DEFAULT_VOL_FLOOR
    stock_rebalance_days: int = DEFAULT_STOCK_REBALANCE_DAYS
    hedge_rebalance_days: int = DEFAULT_HEDGE_REBALANCE_DAYS
    regime_ma_days: int = DEFAULT_REGIME_MA_DAYS
    beta_lookback: int = DEFAULT_BETA_LOOKBACK
    beta_min: float = DEFAULT_BETA_MIN
    beta_max: float = DEFAULT_BETA_MAX
    etf_no_trade_band: float = DEFAULT_ETF_NO_TRADE_BAND
    commission_rate: float = DEFAULT_COMMISSION_RATE
    slippage_rate: float = DEFAULT_SLIPPAGE_RATE
    jitters: tuple[tuple[int, int], ...] = DEFAULT_JITTERS
    placebo_seeds: tuple[int, ...] = DEFAULT_PLACEBO_SEEDS
    holdout_start: date = DEFAULT_HOLDOUT_START
    min_ic_t_stat: float = MIN_IC_T_STAT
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
        top_k: int | None = None,
        regime_ma_days: int | None = None,
        cost_multiplier: float = 1.0,
        enable_bear_hedge: bool = True,
    ) -> H009EngineConfig:
        """엔진 실행용 ``H009EngineConfig``로 변환한다."""
        resolved_top_k = self.top_k if top_k is None else top_k
        return H009EngineConfig(
            inverse_etf=self.inverse_etf,
            cash_etf=self.cash_etf,
            benchmark_etf=self.benchmark_etf,
            top_n_mcap=self.top_n_mcap,
            min_adtv20_krw=self.min_adtv20_krw,
            reg_lookback=self.reg_lookback,
            skip_days=self.skip_days,
            min_reg_days=self.min_reg_days,
            top_k=resolved_top_k,
            buffer_rank=max(self.buffer_rank, resolved_top_k),
            equity_budget=self.equity_budget,
            max_stock_weight=self.max_stock_weight,
            vol_lookback=self.vol_lookback,
            vol_floor=self.vol_floor,
            stock_rebalance_days=self.stock_rebalance_days,
            hedge_rebalance_days=self.hedge_rebalance_days,
            regime_ma_days=(self.regime_ma_days if regime_ma_days is None else regime_ma_days),
            beta_lookback=self.beta_lookback,
            beta_min=self.beta_min,
            beta_max=self.beta_max,
            etf_no_trade_band=self.etf_no_trade_band,
            capital=self.capital,
            commission_rate=self.commission_rate,
            slippage_rate=self.slippage_rate,
            cost_multiplier=cost_multiplier,
            enable_bear_hedge=enable_bear_hedge,
        )


@dataclass(frozen=True, slots=True)
class H009Dataset:
    """H-009 검증용 개별주·유니버스·ETF·벤치마크 데이터 묶음."""

    stock_prices: Mapping[str, pd.DataFrame]
    universe_by_day: Mapping[date, Sequence[str]]
    inverse_etf: pd.DataFrame
    cash_etf: pd.DataFrame
    benchmark: pd.DataFrame
    days: Sequence[date]


@dataclass(frozen=True, slots=True)
class PlaceboSeedResult:
    """단일 시드 분기 잔차 모멘텀 횡단면 치환 플라시보 결과."""

    seed: int
    sharpe: float
    net_return_pct: float
    max_drawdown_pct: float


@dataclass(frozen=True, slots=True)
class H009Report:
    """H-009 Stage 1 / Stage 2 검증 결과 리포트."""

    hypothesis_id: str
    executor_mode: ExecutorMode
    allow_oos: bool
    summary: BacktestSummary
    unhedged_resmom: BacktestSummary
    benchmark_summary: BacktestSummary
    holdout_summary: BacktestSummary | None
    ic_metrics: dict[str, float | int | bool]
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
            "unhedged_resmom": self.unhedged_resmom.to_dict(),
            "benchmark_summary": self.benchmark_summary.to_dict(),
            "holdout_summary": (
                self.holdout_summary.to_dict() if self.holdout_summary is not None else None
            ),
            "ic_metrics": dict(self.ic_metrics),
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

    ic_passed: bool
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
    unhedged_resmom: BacktestSummary
    benchmark_summary: BacktestSummary
    ic_metrics: dict[str, float | int | bool]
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


def _normalize_dataset(dataset: H009Dataset) -> H009Dataset:
    """가격·ETF·벤치마크 DataFrame을 1회 일괄 정규화한 데이터셋을 반환한다."""
    return H009Dataset(
        stock_prices=build_normalized_price_cache(dataset.stock_prices),
        universe_by_day=dataset.universe_by_day,
        inverse_etf=normalize_datetime_frame_index(dataset.inverse_etf),
        cash_etf=normalize_datetime_frame_index(dataset.cash_etf),
        benchmark=normalize_datetime_frame_index(dataset.benchmark),
        days=dataset.days,
    )


def _resolve_universe_for_day(
    universe_by_day: Mapping[date, Sequence[str]],
    day: date,
    sorted_keys: Sequence[date] | None = None,
) -> tuple[str, ...]:
    """기준일 ``day`` 이하(``<= day``)의 최신 인과 PIT 유니버스를 조회한다."""
    if day in universe_by_day:
        return tuple(universe_by_day[day])
    keys = sorted(universe_by_day) if sorted_keys is None else sorted_keys
    if not keys:
        return ()
    pos = bisect_right(keys, day) - 1
    if pos < 0:
        return ()
    return tuple(universe_by_day[keys[pos]])


def _precompute_scores_by_day(
    norm_dataset: H009Dataset,
    sorted_days: Sequence[date],
    engine_cfg: H009EngineConfig,
) -> dict[date, dict[str, float]]:
    """분기 주식 리밸런싱일별 CAPM 잔차 모멘텀 점수를 1회 사전 계산한다."""
    scores_by_day: dict[date, dict[str, float]] = {}
    sorted_univ_keys = sorted(norm_dataset.universe_by_day)
    last_signal_idx = len(sorted_days) - 1
    for day_idx, day in enumerate(sorted_days):
        if day_idx >= last_signal_idx or day_idx % engine_cfg.stock_rebalance_days != 0:
            continue
        candidates = _resolve_universe_for_day(norm_dataset.universe_by_day, day, sorted_univ_keys)
        scores_by_day[day] = compute_residual_momentum_scores(
            norm_dataset.stock_prices,
            norm_dataset.benchmark,
            candidates,
            day,
            engine_cfg,
        )
    return scores_by_day


def _build_float_price_maps(
    frames: Mapping[str, pd.DataFrame],
    *,
    end_day: date | None = None,
) -> tuple[dict[str, dict[date, float]], dict[str, dict[date, float]]]:
    """종목별 유효 양수 시가·종가를 ``end_day`` 이하로 인과 절단해 딕셔너리로 구성한다."""
    open_map: dict[str, dict[date, float]] = {}
    close_map: dict[str, dict[date, float]] = {}
    end_ts = pd.Timestamp(end_day) if end_day is not None else None
    for code, frame in frames.items():
        if frame.empty:
            open_map[code] = {}
            close_map[code] = {}
            continue
        norm = normalize_datetime_frame_index(frame)
        if end_ts is not None:
            norm = norm.loc[norm.index <= end_ts]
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


def _spearman_rank_corr(xs: Sequence[float], ys: Sequence[float]) -> float:
    """외부 scipy 의존성 없이 pandas 순위 상관계수로 Spearman IC를 계산한다."""
    s_x = pd.Series(xs, dtype=float).rank()
    s_y = pd.Series(ys, dtype=float).rank()
    return float(s_x.corr(s_y))


def _cross_sectional_ic(
    day_scores: Mapping[str, float],
    open_map: Mapping[str, Mapping[date, float]],
    close_map: Mapping[str, Mapping[date, float]],
    entry_day: date,
    exit_day: date,
) -> float | None:
    """단일 리밸런싱일의 유효 종목 ``ResMom`` 점수와 선행 수익률 간 Spearman IC를 계산한다."""
    xs: list[float] = []
    ys: list[float] = []
    for code, raw_score in day_scores.items():
        score_val = float(raw_score)
        if not math.isfinite(score_val):
            continue
        entry_open = open_map.get(code, {}).get(entry_day)
        exit_close = close_map.get(code, {}).get(exit_day)
        if entry_open is None or exit_close is None or entry_open <= 0.0:
            continue
        fwd_ret = (exit_close / entry_open) - 1.0
        if math.isfinite(fwd_ret):
            xs.append(score_val)
            ys.append(fwd_ret)

    if len(xs) < MIN_IC_STOCKS:
        return None
    ic_val = _spearman_rank_corr(xs, ys)
    return ic_val if math.isfinite(ic_val) else None


def evaluate_residual_mom_ic(
    dataset: H009Dataset,
    cfg: H009Config | None = None,
    *,
    horizon: int = IC_FWD_HORIZON,
    scores_by_day: Mapping[date, Mapping[str, float]] | None = None,
) -> dict[str, float | int | bool]:
    """분기 리밸런싱일 ``ResMom`` vs 선행 60거래일 수익률 횡단면 Spearman IC를 검증한다."""
    active_cfg = cfg or H009Config()
    sorted_days = sorted(dataset.days)
    if not sorted_days or horizon < 1:
        return {"mean_ic": 0.0, "ic_t_stat": 0.0, "n_rebalances": 0, "passed": False}

    norm_stocks = build_normalized_price_cache(dataset.stock_prices)
    norm_bench = normalize_datetime_frame_index(dataset.benchmark)
    engine_cfg = active_cfg.to_engine_config()
    open_map, close_map = _build_float_price_maps(norm_stocks, end_day=sorted_days[-1])

    ics: list[float] = []
    limit = len(sorted_days) - 1 - horizon
    for day_idx in range(max(0, limit)):
        if day_idx % active_cfg.stock_rebalance_days != 0:
            continue
        signal_day = sorted_days[day_idx]
        if scores_by_day is not None and signal_day in scores_by_day:
            day_scores = scores_by_day[signal_day]
        else:
            candidates = dataset.universe_by_day.get(signal_day, ())
            day_scores = compute_residual_momentum_scores(
                norm_stocks,
                norm_bench,
                candidates,
                signal_day,
                engine_cfg,
            )

        ic_val = _cross_sectional_ic(
            day_scores,
            open_map,
            close_map,
            sorted_days[day_idx + 1],
            sorted_days[day_idx + 1 + horizon],
        )
        if ic_val is not None:
            ics.append(ic_val)

    n_rebalances = len(ics)
    if n_rebalances >= MIN_IC_REBALANCES:
        mean_ic = float(np.mean(ics))
        std_ic = float(np.std(ics, ddof=1))
        ic_t_stat = (
            float(mean_ic / (std_ic / math.sqrt(n_rebalances)))
            if math.isfinite(std_ic) and std_ic > 0.0
            else float("nan")
        )
    else:
        mean_ic = float("nan")
        ic_t_stat = float("nan")

    passed = (
        n_rebalances >= MIN_IC_REBALANCES
        and math.isfinite(mean_ic)
        and mean_ic > 0.0
        and math.isfinite(ic_t_stat)
        and ic_t_stat >= active_cfg.min_ic_t_stat
    )
    return {
        "mean_ic": round(mean_ic, 6) if math.isfinite(mean_ic) else 0.0,
        "ic_t_stat": round(ic_t_stat, 4) if math.isfinite(ic_t_stat) else 0.0,
        "n_rebalances": n_rebalances,
        "passed": passed,
    }


def run_cross_sectional_placebo(
    dataset: H009Dataset,
    *,
    config: H009Config | None = None,
    seeds: Sequence[int] | None = None,
    scores_by_day: Mapping[date, Mapping[str, float]] | None = None,
) -> tuple[PlaceboSeedResult, ...]:
    """분기 리밸런싱일별 ``ResMom`` 점수를 횡단면 치환한 5-시드 플라시보를 실행한다."""
    cfg = config or H009Config()
    engine_cfg = cfg.to_engine_config()
    seed_list = tuple(seeds) if seeds is not None else cfg.placebo_seeds
    sorted_days = sorted(dataset.days)
    norm_ds = _normalize_dataset(dataset)
    actual_scores: Mapping[date, Mapping[str, float]] = (
        scores_by_day
        if scores_by_day is not None
        else _precompute_scores_by_day(norm_ds, sorted_days, engine_cfg)
    )
    rebal_days = [
        day
        for idx, day in enumerate(sorted_days)
        if idx % cfg.stock_rebalance_days == 0 and idx < len(sorted_days) - 1
    ]

    results: list[PlaceboSeedResult] = []
    for seed in seed_list:
        rng = np.random.default_rng(seed)
        shuffled_by_day: dict[date, dict[str, float]] = {}
        for day in rebal_days:
            day_scores = actual_scores.get(day, {})
            valid_codes = sorted(day_scores)
            if not valid_codes:
                shuffled_by_day[day] = {}
                continue
            vals = np.array([day_scores[code] for code in valid_codes], dtype=float)
            permuted = rng.permutation(vals)
            shuffled_by_day[day] = {
                code: float(permuted[idx]) for idx, code in enumerate(valid_codes)
            }

        out = run_h009_backtest(
            norm_ds.stock_prices,
            norm_ds.universe_by_day,
            norm_ds.inverse_etf,
            norm_ds.cash_etf,
            norm_ds.benchmark,
            sorted_days,
            config=engine_cfg,
            scores_by_day=shuffled_by_day,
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
        (norm.index >= pd.Timestamp(sorted_days[0])) & (norm.index <= pd.Timestamp(sorted_days[-1]))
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
    cfg: H009Config, metrics: _Stage1Metrics
) -> tuple[dict[str, bool], tuple[str, ...]]:
    """Stage 1 7개 게이트 통과 여부와 실패 목록을 산출한다(NaN 지표 fail-closed)."""
    mdd = metrics.base_summary.max_drawdown_pct
    risk_adjusted_ok = (
        _is_finite_ge(metrics.base_summary.sharpe_ratio, cfg.min_sharpe)
        and math.isfinite(mdd)
        and abs(mdd) <= cfg.max_abs_mdd_pct
    )
    cost_2x_ok = _is_finite_gt(metrics.cost_2x_net, 0.0)
    expected_jitter_keys = {_jitter_key(k, ma) for k, ma in cfg.jitters}
    jitters_ok = (
        bool(metrics.jitters)
        and set(metrics.jitters) == expected_jitter_keys
        and all(
            _is_finite_gt(entry["net_return_pct"], 0.0) and _is_finite_gt(entry["sharpe"], 0.0)
            for entry in metrics.jitters.values()
        )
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
        "stage1:ic": bool(metrics.ic_passed),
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
    norm_dataset: H009Dataset,
    cfg: H009Config,
    sorted_days: Sequence[date],
    scores_by_day: Mapping[date, Mapping[str, float]],
) -> dict[str, dict[str, float | int]]:
    """4종 파라미터 지터(top_k · regime_ma_days) 백테스트 결과를 집계한다."""
    jitter_outputs: dict[str, dict[str, float | int]] = {}
    for j_top_k, j_regime_ma in cfg.jitters:
        j_cfg = cfg.to_engine_config(top_k=j_top_k, regime_ma_days=j_regime_ma)
        j_out = run_h009_backtest(
            norm_dataset.stock_prices,
            norm_dataset.universe_by_day,
            norm_dataset.inverse_etf,
            norm_dataset.cash_etf,
            norm_dataset.benchmark,
            sorted_days,
            config=j_cfg,
            scores_by_day=scores_by_day,
        )
        jitter_outputs[_jitter_key(j_top_k, j_regime_ma)] = {
            "net_return_pct": float(j_out.summary.net_return_pct),
            "sharpe": float(j_out.summary.sharpe_ratio),
            "max_drawdown_pct": float(j_out.summary.max_drawdown_pct),
            "total_trades": int(j_out.summary.total_trades),
        }
    return jitter_outputs


def _evaluate_stage1(norm_dataset: H009Dataset, cfg: H009Config) -> _Stage1Artifacts:
    """대상 기간 데이터셋에 대해 Stage 1 7개 게이트 및 보조 비교군을 실행한다."""
    sorted_days = sorted(norm_dataset.days)
    base_cfg = cfg.to_engine_config()
    actual_scores_by_day = _precompute_scores_by_day(norm_dataset, sorted_days, base_cfg)

    ic_metrics = evaluate_residual_mom_ic(norm_dataset, cfg, scores_by_day=actual_scores_by_day)
    base_out = run_h009_backtest(
        norm_dataset.stock_prices,
        norm_dataset.universe_by_day,
        norm_dataset.inverse_etf,
        norm_dataset.cash_etf,
        norm_dataset.benchmark,
        sorted_days,
        config=base_cfg,
        scores_by_day=actual_scores_by_day,
    )
    unhedged_out = run_h009_backtest(
        norm_dataset.stock_prices,
        norm_dataset.universe_by_day,
        norm_dataset.inverse_etf,
        norm_dataset.cash_etf,
        norm_dataset.benchmark,
        sorted_days,
        config=cfg.to_engine_config(enable_bear_hedge=False),
        scores_by_day=actual_scores_by_day,
    )
    benchmark_summary = _compute_benchmark_summary(norm_dataset.benchmark, sorted_days, cfg.capital)
    cost_2x_out = run_h009_backtest(
        norm_dataset.stock_prices,
        norm_dataset.universe_by_day,
        norm_dataset.inverse_etf,
        norm_dataset.cash_etf,
        norm_dataset.benchmark,
        sorted_days,
        config=cfg.to_engine_config(cost_multiplier=COST_MULTIPLIER_2X),
        scores_by_day=actual_scores_by_day,
    )

    jitters = _run_jitters(norm_dataset, cfg, sorted_days, actual_scores_by_day)
    placebo_results = run_cross_sectional_placebo(
        norm_dataset, config=cfg, scores_by_day=actual_scores_by_day
    )
    placebo_metrics = _summarize_placebo(placebo_results)
    residual_alpha = _safe_residual_attribution(
        base_out.equity_curve, norm_dataset.benchmark, sorted_days
    )
    block_wfo = evaluate_block_wfo(
        base_out.equity_curve, block_days=cfg.block_days, purge_days=cfg.purge_days
    )
    gates, failures = _evaluate_stage1_gates(
        cfg,
        _Stage1Metrics(
            ic_passed=bool(ic_metrics["passed"]),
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
        unhedged_resmom=unhedged_out.summary,
        benchmark_summary=benchmark_summary,
        ic_metrics=ic_metrics,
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


def _run_holdout_standalone(norm_dataset: H009Dataset, cfg: H009Config) -> BacktestSummary | None:
    """홀드아웃 구간(``days >= holdout_start``) 단독 읽기 전용 백테스트 요약을 산출한다."""
    holdout_days = sorted(day for day in norm_dataset.days if day >= cfg.holdout_start)
    if len(holdout_days) < MIN_HOLDOUT_DAYS:
        return None
    sorted_univ_keys = sorted(norm_dataset.universe_by_day)
    holdout_universe = {
        day: _resolve_universe_for_day(norm_dataset.universe_by_day, day, sorted_univ_keys)
        for day in holdout_days
    }
    out = run_h009_backtest(
        norm_dataset.stock_prices,
        holdout_universe,
        norm_dataset.inverse_etf,
        norm_dataset.cash_etf,
        norm_dataset.benchmark,
        holdout_days,
        config=cfg.to_engine_config(),
    )
    return out.summary


def _collect_stage2_failures(cfg: H009Config, inputs: _Stage2Inputs) -> tuple[str, ...]:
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
    if inputs.block_wfo.blocks_evaluated < cfg.min_stage2_wfo_blocks or not _is_finite_ge(
        inputs.block_wfo.positive_ratio, cfg.min_stage2_wfo_ratio
    ):
        failures.append("stage2:block_wfo")
    if inputs.holdout_summary is None:
        failures.append("stage2:holdout_empty")
    elif not _is_finite_gt(inputs.holdout_summary.net_return_pct, 0.0) or not _is_finite_ge(
        inputs.holdout_summary.sharpe_ratio, cfg.min_holdout_sharpe
    ):
        failures.append("stage2:holdout_failed")
    return tuple(failures)


def _append_h009_ledger_row(
    ledger_path: Path,
    cfg: H009Config,
    stage1: _Stage1Artifacts,
    stage2: _Stage2Artifacts,
) -> int:
    """단일 실행 결과를 실험 원장(JSONL)에 정확히 1줄 추가한다."""
    measured_failures = [reason for reason in stage2.failed_gates if reason != "stage2:oos_blocked"]
    record: dict[str, object] = {
        "hypothesis_id": cfg.hypothesis_id,
        "arm": DEFAULT_ARM,
        "mode": "oos_holdout" if stage2.allow_oos else "is_only",
        "executor_mode": ExecutorMode.PAPER_ONLY.value,
        "config": asdict(cfg),
        "config_fingerprint": stage2.fingerprint,
        "summary": stage1.base_output.summary.to_dict(),
        "unhedged_resmom": stage1.unhedged_resmom.to_dict(),
        "benchmark_summary": stage1.benchmark_summary.to_dict(),
        "holdout_summary": (
            stage2.holdout_summary.to_dict() if stage2.holdout_summary is not None else None
        ),
        "ic_metrics": stage1.ic_metrics,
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


def evaluate_h009(
    dataset: H009Dataset,
    config: H009Config | None = None,
    *,
    allow_oos: bool = False,
    ledger_path: Path | None = None,
) -> H009Report:
    """H-009 전략의 Stage 1 / Stage 2(OOS·DSR·홀드아웃) 검증 및 원장 기록을 수행한다."""
    cfg = replace(config) if config is not None else H009Config()
    sorted_days = sorted(dataset.days)
    if sorted_days and max(sorted_days) >= cfg.holdout_start and not allow_oos:
        raise ValueError("OOS period requires explicit allow_oos=True")

    norm_dataset = _normalize_dataset(dataset)
    stage1 = _evaluate_stage1(norm_dataset, cfg)
    prior_trials = count_ledger_trials(ledger_path) if ledger_path is not None else 0
    n_trials = prior_trials + 1
    fingerprint = config_fingerprint(asdict(cfg))

    daily_rets = (
        stage1.base_output.equity_curve["equity"].astype(float).pct_change().dropna().tolist()
    )
    dsr = deflated_sharpe_ratio(daily_rets, n_trials=n_trials)
    not_tested: tuple[str, ...] = () if allow_oos else ("oos_not_evaluated",)
    holdout_summary = _run_holdout_standalone(norm_dataset, cfg) if allow_oos else None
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

    years_covered = round(len(sorted_days) / _TRADING_DAYS_PER_YEAR, 2) if sorted_days else 0.0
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
        _append_h009_ledger_row(ledger_path, cfg, stage1, stage2)
        if ledger_path is not None
        else None
    )
    return H009Report(
        hypothesis_id=cfg.hypothesis_id,
        executor_mode=ExecutorMode.PAPER_ONLY,
        allow_oos=allow_oos,
        summary=stage1.base_output.summary,
        unhedged_resmom=stage1.unhedged_resmom,
        benchmark_summary=stage1.benchmark_summary,
        holdout_summary=stage2.holdout_summary,
        ic_metrics=stage1.ic_metrics,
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
