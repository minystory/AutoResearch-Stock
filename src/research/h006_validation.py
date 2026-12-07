"""H-006(PIT 시총 상위 150 · 60일 수급/저변동 · 2계층 변동성 타게팅) Stage 1/2 검증 하네스."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd

from src.backtest.engine import CostModel
from src.backtest.summary import BacktestOutput, BacktestSummary
from src.collector.h006_signal_pit import (
    DEFAULT_FLOW_WINDOW,
    DEFAULT_FRESHNESS_TRADING_DAYS,
    DEFAULT_MAX_DEBT_RATIO,
    DEFAULT_MIN_ADTV20,
    DEFAULT_MIN_FLOW_CONSISTENCY,
    DEFAULT_PIT_MCAP_TOP_N,
    DEFAULT_REBALANCE_MONTH_DAYS,
    DEFAULT_WINSOR_LIMITS,
)
from src.collector.investor_flow import normalize_datetime_frame_index
from src.portfolio.h006_voltarget_engine import StockVolTargetConfig, run_h006_backtest
from src.research.allocator_validation import (
    ExecutorMode,
    compute_residual_attribution,
    config_fingerprint,
)
from src.research.factor_ic import FactorIcReport, evaluate_factor_ic
from src.research.validation_v2 import (
    BlockWfoSummary,
    append_experiment_ledger,
    count_ledger_trials,
    deflated_sharpe_ratio,
    evaluate_block_wfo,
)

DEFAULT_HYPOTHESIS_ID = "H-006"
DEFAULT_ARM = "h006_pitmcap_flow_lowvol_voltarget"
DEFAULT_HOLDOUT_START = date(2024, 1, 1)
DEFAULT_CAPITAL = 100_000_000
DEFAULT_TOP_K = 15
DEFAULT_BUFFER_RANK = 25
DEFAULT_WEIGHT_SCHEME: Literal["inv_vol", "equal"] = "inv_vol"
DEFAULT_VOL_REBALANCE_DAYS = 20
DEFAULT_VOL_LOOKBACK = 60
DEFAULT_TARGET_VOL = 0.10
DEFAULT_VOL_FLOOR = 0.05
DEFAULT_EXPOSURE_DEADBAND = 0.10
DEFAULT_QUARTERLY_TRIM_BAND = 0.02
DEFAULT_CASH_SWEEP_BAND = 0.05
DEFAULT_IDLE_SWEEP_ETF = "130730"
DEFAULT_REGIME_ETF = "102110"
DEFAULT_REGIME_MA_WINDOW = 200
DEFAULT_REGIME_BUFFER = 0.02
DEFAULT_REGIME_CONFIRM = 2
DEFAULT_REGIME_MIN_STAY = 5
DEFAULT_REGIME_TREND_WINDOW = 60
DEFAULT_LIMIT_UP_MODE: Literal["open", "close"] = "open"
DEFAULT_ALPHA_WEIGHTS: tuple[tuple[str, float], ...] = (
    ("flow_accum60", 0.5),
    ("low_vol60", 0.5),
)
DEFAULT_JITTERS: tuple[tuple[int, int, float], ...] = (
    (12, 25, 0.10),
    (18, 25, 0.10),
    (15, 25, 0.08),
    (15, 25, 0.12),
)
DEFAULT_PLACEBO_SEEDS: tuple[int, ...] = (7, 17, 29, 43, 59)

BASE_COMMISSION_RATE = 0.00015
BASE_TAX_RATE_SELL = 0.0023
BASE_SLIPPAGE_RATE = 0.002

TARGET_IC_HORIZON = 60
MIN_CROSS_SECTION = 10
COST_MULTIPLIER_2X = 2.0
MIN_HOLDOUT_DAYS = 2
_PCT_SCALE = 100.0
_MIN_BH_CLOSES = 2
_TRADING_DAYS_PER_YEAR = 252.0

_MIN_H60_IC = 0.02
_MIN_IC_T_STAT = 2.0
_MIN_STAGE1_SHARPE = 0.50
_MAX_STAGE1_ABS_MDD = 25.0
_MIN_ALPHA_T_STAT = 2.0
_MIN_STAGE1_WFO_RATIO = 0.50
_MIN_STAGE2_WFO_RATIO = 0.625
_MIN_STAGE2_WFO_BLOCKS = 8
_MIN_STAGE2_DSR = 0.95
_MIN_HOLDOUT_SHARPE = 0.50
_DEFAULT_BLOCK_DAYS = 126
_DEFAULT_PURGE_DAYS = 5

EXPECTED_JITTER_KEYS: frozenset[str] = frozenset(
    f"k{j_top_k}_b{j_buf}_tv{round(j_tv * _PCT_SCALE):02d}"
    for j_top_k, j_buf, j_tv in DEFAULT_JITTERS
)


@dataclass(frozen=True, slots=True)
class H006Config:
    """H-006 사전 등록 30개 전략 파라미터 및 Stage 1/2 검증 게이트 임계치."""

    hypothesis_id: str = DEFAULT_HYPOTHESIS_ID
    capital: int = DEFAULT_CAPITAL
    pit_mcap_top_n: int = DEFAULT_PIT_MCAP_TOP_N
    min_adtv20: float = DEFAULT_MIN_ADTV20
    pit_max_debt_ratio: float = DEFAULT_MAX_DEBT_RATIO
    filing_freshness_trading_days: int = DEFAULT_FRESHNESS_TRADING_DAYS
    require_positive_ttm_oi: bool = True
    alpha_weights: tuple[tuple[str, float], ...] = DEFAULT_ALPHA_WEIGHTS
    winsor_limits: tuple[float, float] = DEFAULT_WINSOR_LIMITS
    flow_window: int = DEFAULT_FLOW_WINDOW
    min_flow_consistency: float = DEFAULT_MIN_FLOW_CONSISTENCY
    require_positive_net_flow: bool = True
    rebalance_month_days: tuple[str, ...] = DEFAULT_REBALANCE_MONTH_DAYS
    top_k: int = DEFAULT_TOP_K
    buffer_rank: int = DEFAULT_BUFFER_RANK
    weight_scheme: Literal["inv_vol", "equal"] = DEFAULT_WEIGHT_SCHEME
    vol_rebalance_days: int = DEFAULT_VOL_REBALANCE_DAYS
    vol_lookback: int = DEFAULT_VOL_LOOKBACK
    target_vol: float = DEFAULT_TARGET_VOL
    vol_floor: float = DEFAULT_VOL_FLOOR
    exposure_deadband: float = DEFAULT_EXPOSURE_DEADBAND
    quarterly_trim_band: float = DEFAULT_QUARTERLY_TRIM_BAND
    cash_sweep_band: float = DEFAULT_CASH_SWEEP_BAND
    idle_sweep_etf: str = DEFAULT_IDLE_SWEEP_ETF
    regime_benchmark_etf: str = DEFAULT_REGIME_ETF
    regime_ma_window: int = DEFAULT_REGIME_MA_WINDOW
    regime_buffer: float = DEFAULT_REGIME_BUFFER
    regime_confirm: int = DEFAULT_REGIME_CONFIRM
    regime_min_stay: int = DEFAULT_REGIME_MIN_STAY
    regime_trend_window: int = DEFAULT_REGIME_TREND_WINDOW
    limit_up_mode: Literal["open", "close"] = DEFAULT_LIMIT_UP_MODE
    commission_rate: float = BASE_COMMISSION_RATE
    slippage_rate: float = BASE_SLIPPAGE_RATE
    etf_sell_tax_rate: float = 0.0
    ic_horizon_days: int = TARGET_IC_HORIZON
    jitters: tuple[tuple[int, int, float], ...] = DEFAULT_JITTERS
    placebo_seeds: tuple[int, ...] = DEFAULT_PLACEBO_SEEDS
    holdout_start: date = DEFAULT_HOLDOUT_START
    min_ic: float = _MIN_H60_IC
    min_ic_t_stat: float = _MIN_IC_T_STAT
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


@dataclass(frozen=True, slots=True)
class H006Dataset:
    """H-006 검증용 OHLCV · 알파 패널 · 레짐 데이터 묶음."""

    etf_prices: Mapping[str, pd.DataFrame]
    stock_prices: Mapping[str, pd.DataFrame]
    investable_universe: Mapping[date, list[str]]
    long_eligible_universe: Mapping[date, list[str]]
    ic_score_panel: pd.DataFrame
    long_score_panel: pd.DataFrame
    rebalance_dates: Sequence[date]
    market: pd.DataFrame
    days: Sequence[date]
    regime_scale_by_day: Mapping[date, float] | None = None


@dataclass(frozen=True, slots=True)
class H006Report:
    """H-006 Stage 1 / Stage 2 검증 결과 리포트."""

    hypothesis_id: str
    executor_mode: ExecutorMode
    allow_oos: bool
    summary: BacktestSummary
    unscaled_summary: BacktestSummary
    benchmark_net_return_pct: float
    holdout_summary: BacktestSummary | None
    h60_ic: float
    h60_hac_t_stat: float
    h60_ic_passed: bool
    long_h60_ic: float
    long_h60_hac_t_stat: float
    cost_2x_net_return_pct: float
    jitter_outputs: dict[str, dict[str, float | int]]
    placebo_metrics: dict[str, float]
    residual_attribution: dict[str, float | str | None]
    block_wfo: BlockWfoSummary
    dsr: float
    n_trials: int
    not_tested: tuple[str, ...]
    stage1_passed: bool
    stage2_passed: bool
    failure_reasons: tuple[str, ...]
    config_fingerprint: str
    ledger_rows_after: int

    def to_dict(self) -> dict[str, object]:
        """리포트 결과를 JSON 직렬화 가능한 딕셔너리로 변환한다."""
        return {
            "hypothesis_id": self.hypothesis_id,
            "executor_mode": self.executor_mode.value,
            "allow_oos": self.allow_oos,
            "summary": self.summary.to_dict(),
            "unscaled_summary": self.unscaled_summary.to_dict(),
            "benchmark_net_return_pct": self.benchmark_net_return_pct,
            "holdout_summary": (
                self.holdout_summary.to_dict() if self.holdout_summary is not None else None
            ),
            "h60_ic": self.h60_ic,
            "h60_hac_t_stat": self.h60_hac_t_stat,
            "h60_ic_passed": self.h60_ic_passed,
            "long_h60_ic": self.long_h60_ic,
            "long_h60_hac_t_stat": self.long_h60_hac_t_stat,
            "cost_2x_net_return_pct": self.cost_2x_net_return_pct,
            "jitter_outputs": dict(self.jitter_outputs),
            "placebo_metrics": dict(self.placebo_metrics),
            "residual_attribution": dict(self.residual_attribution),
            "block_wfo": asdict(self.block_wfo),
            "dsr": self.dsr,
            "n_trials": self.n_trials,
            "not_tested": list(self.not_tested),
            "stage1_passed": self.stage1_passed,
            "stage2_passed": self.stage2_passed,
            "failure_reasons": list(self.failure_reasons),
            "config_fingerprint": self.config_fingerprint,
            "ledger_rows_after": self.ledger_rows_after,
        }


@dataclass(frozen=True, slots=True)
class _Stage1Metrics:
    """Stage 1 게이트 판정에 필요한 계측치 묶음."""

    h60_ic_passed: bool
    base_summary: BacktestSummary
    cost_2x_net: float
    jitter_outputs: Mapping[str, Mapping[str, float | int]]
    placebo_metrics: Mapping[str, float]
    attribution: Mapping[str, float | str | None]
    block_wfo: BlockWfoSummary


@dataclass(frozen=True, slots=True)
class _Stage1Artifacts:
    """Stage 1 내부 실행 결과 묶음."""

    base_output: BacktestOutput
    unscaled_summary: BacktestSummary
    benchmark_net_return_pct: float
    h60_ic: float
    h60_hac_t_stat: float
    h60_ic_passed: bool
    long_h60_ic: float
    long_h60_hac_t_stat: float
    cost_2x_net_return_pct: float
    jitter_outputs: dict[str, dict[str, float | int]]
    placebo_metrics: dict[str, float]
    residual_attribution: dict[str, float | str | None]
    block_wfo: BlockWfoSummary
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
    failure_reasons: tuple[str, ...]


def build_h006_backtest_config(  # noqa: PLR0913 — 태스크 명세 공개 시그니처 유지
    cfg: H006Config,
    *,
    rebalance_dates: Sequence[date],
    top_k: int | None = None,
    buffer_rank: int | None = None,
    target_vol: float | None = None,
    enable_vol_target: bool = True,
    cost_multiplier: float = 1.0,
) -> StockVolTargetConfig:
    """H-006 동결 설정을 ``StockVolTargetConfig`` 실행 설정으로 변환한다."""
    cost = CostModel(
        commission_rate=cfg.commission_rate * cost_multiplier,
        tax_rate_sell=BASE_TAX_RATE_SELL,
        slippage_rate=cfg.slippage_rate * cost_multiplier,
    )
    return StockVolTargetConfig(
        capital=cfg.capital,
        top_k=cfg.top_k if top_k is None else top_k,
        buffer_rank=cfg.buffer_rank if buffer_rank is None else buffer_rank,
        alpha_rebalance_dates=frozenset(rebalance_dates),
        vol_rebalance_days=cfg.vol_rebalance_days,
        vol_lookback=cfg.vol_lookback,
        target_vol=cfg.target_vol if target_vol is None else target_vol,
        vol_floor=cfg.vol_floor,
        enable_vol_target=enable_vol_target,
        exposure_deadband=cfg.exposure_deadband,
        quarterly_trim_band=cfg.quarterly_trim_band,
        cash_sweep_band=cfg.cash_sweep_band,
        cash_etf=cfg.idle_sweep_etf,
        cost=cost,
        sell_tax_multiplier=cost_multiplier,
    )


def _run_h006_backtest(
    dataset: H006Dataset,
    bt_cfg: StockVolTargetConfig,
    days: Sequence[date],
    *,
    universe: Mapping[date, list[str]] | None = None,
    factor_panel: pd.DataFrame | None = None,
) -> BacktestOutput:
    """지정 유니버스·패널로 H-006 변동성 타게팅 백테스트를 실행한다."""
    return run_h006_backtest(
        dataset.etf_prices,
        dataset.stock_prices,
        dataset.long_eligible_universe if universe is None else universe,
        dataset.long_score_panel if factor_panel is None else factor_panel,
        days,
        config=bt_cfg,
        regime_scale_by_day=dataset.regime_scale_by_day,
    )


def _slice_panel_by_days(panel: pd.DataFrame, target_days: Sequence[date]) -> pd.DataFrame:
    """패널에서 지정 거래일 시퀀스 행만 인덱스 타입에 무관하게 추출한다."""
    if panel.empty or not target_days:
        return panel.iloc[0:0].copy()
    norm = normalize_datetime_frame_index(panel)
    if norm.empty:
        return norm
    target_ts = {pd.Timestamp(d) for d in target_days}
    return norm.loc[norm.index.isin(target_ts)]


def _build_placebo_inputs(
    dataset: H006Dataset,
    rebal_in_scope: Sequence[date],
    *,
    seed: int,
) -> tuple[dict[date, list[str]], pd.DataFrame]:
    """분기별 적격 풀에서 ``m(D)``개를 무작위 비복원 추출한 플라시보 입력을 만든다."""
    rng = np.random.default_rng(seed)
    ic_panel = (
        normalize_datetime_frame_index(dataset.ic_score_panel)
        if not dataset.ic_score_panel.empty
        else dataset.ic_score_panel
    )
    long_panel = (
        normalize_datetime_frame_index(dataset.long_score_panel)
        if not dataset.long_score_panel.empty
        else dataset.long_score_panel
    )

    placebo_universe: dict[date, list[str]] = {}
    all_picked_cols: set[str] = set()
    for rebal_day in rebal_in_scope:
        ts = pd.Timestamp(rebal_day)
        pool = sorted(
            c
            for c in dict.fromkeys(dataset.investable_universe.get(rebal_day, []))
            if ts in ic_panel.index
            and c in ic_panel.columns
            and pd.notna(ic_panel.at[ts, c])
            and math.isfinite(float(ic_panel.at[ts, c]))
        )
        long_count = sum(
            1
            for c in dict.fromkeys(dataset.long_eligible_universe.get(rebal_day, []))
            if ts in long_panel.index
            and c in long_panel.columns
            and pd.notna(long_panel.at[ts, c])
            and math.isfinite(float(long_panel.at[ts, c]))
        )
        m = min(len(pool), long_count)
        if m > 0:
            perm_idx = rng.permutation(len(pool))[:m]
            picked = [pool[int(idx)] for idx in perm_idx]
            placebo_universe[rebal_day] = picked
            all_picked_cols.update(picked)
        else:
            placebo_universe[rebal_day] = []

    panel_index = pd.DatetimeIndex([pd.Timestamp(d) for d in rebal_in_scope])
    placebo_panel = pd.DataFrame(
        float("nan"),
        index=panel_index,
        columns=sorted(all_picked_cols),
        dtype=float,
    )
    for rebal_day in rebal_in_scope:
        picked = placebo_universe[rebal_day]
        if not picked:
            continue
        ts = pd.Timestamp(rebal_day)
        m = len(picked)
        for rank_idx, code in enumerate(picked):
            placebo_panel.at[ts, code] = float(m - rank_idx)

    return placebo_universe, placebo_panel


def run_breadth_matched_placebo(
    dataset: H006Dataset,
    *,
    config: H006Config | None = None,
    seeds: Sequence[int] | None = None,
) -> dict[str, float]:
    """분기별 ``m(D)`` 브레드스를 일치시킨 무작위 비복원 플라시보 중앙 성과를 계산한다."""
    cfg = config or H006Config()
    seed_list = tuple(seeds) if seeds is not None else cfg.placebo_seeds
    if not seed_list:
        return {"median_sharpe": 0.0, "median_net_return_pct": 0.0}

    sorted_days = sorted(dict.fromkeys(dataset.days))
    rebal_in_scope = [
        d
        for d in sorted(set(dataset.rebalance_dates))
        if sorted_days and sorted_days[0] <= d < sorted_days[-1]
    ]
    bt_cfg = build_h006_backtest_config(cfg, rebalance_dates=rebal_in_scope)
    sharpes: list[float] = []
    nets: list[float] = []
    for seed in seed_list:
        placebo_universe, placebo_panel = _build_placebo_inputs(dataset, rebal_in_scope, seed=seed)
        out = _run_h006_backtest(
            dataset,
            bt_cfg,
            sorted_days,
            universe=placebo_universe,
            factor_panel=placebo_panel,
        )
        sharpes.append(float(out.summary.sharpe_ratio))
        nets.append(float(out.summary.net_return_pct))
    return {
        "median_sharpe": float(np.median(sharpes)),
        "median_net_return_pct": float(np.median(nets)),
    }


def _normalize_ic_price_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Rank IC 전방 수익률 계산용 가격 프레임의 인덱스와 소문자 OHLC 컬럼을 정규화한다."""
    norm = normalize_datetime_frame_index(df)
    if norm.empty:
        return norm
    rename_map: dict[object, str] = {}
    existing_cols = {str(col) for col in norm.columns}
    for col in norm.columns:
        low = str(col).lower()
        if (
            str(col) != low
            and low in {"open", "high", "low", "close", "volume"}
            and low not in existing_cols
            and low not in rename_map.values()
        ):
            rename_map[col] = low
    return norm.rename(columns=rename_map) if rename_map else norm


def _extract_h60_metrics(report: FactorIcReport, cfg: H006Config) -> tuple[float, float, bool]:
    """FactorIcReport에서 H60 지평 평균 IC, HAC t-통계량, Fast-Fail 통과 여부를 추출한다."""
    for metric in report.horizons:
        if metric.horizon == cfg.ic_horizon_days:
            mean_ic = float(metric.mean_ic)
            hac_t = float(metric.hac_t_stat)
            if not (math.isfinite(mean_ic) and math.isfinite(hac_t)):
                return 0.0, 0.0, False
            passed = (
                bool(report.passed_fast_fail)
                and mean_ic >= cfg.min_ic
                and hac_t >= cfg.min_ic_t_stat
            )
            return mean_ic, hac_t, passed
    return 0.0, 0.0, False


def _evaluate_panel_h60_ic(  # noqa: PLR0913 — 패널별 H60 IC 공용 헬퍼
    panel: pd.DataFrame,
    stock_prices: Mapping[str, pd.DataFrame],
    cfg: H006Config,
    rebal_in_scope: Sequence[date],
    end_day: date,
    *,
    factor_name: str,
) -> tuple[float, float, bool]:
    """지정 스코어 패널의 60거래일 전방 Rank IC와 HAC t-통계량을 안전하게 계산한다."""
    if panel.empty or not rebal_in_scope:
        return 0.0, 0.0, False
    ic_panel = _slice_panel_by_days(panel, rebal_in_scope)
    if ic_panel.empty:
        return 0.0, 0.0, False

    active_cols = [str(col) for col in ic_panel.columns if bool(ic_panel[col].notna().any())]
    if not active_cols:
        return 0.0, 0.0, False
    ic_panel = ic_panel[active_cols]
    if int(ic_panel.notna().sum(axis=1).max()) < MIN_CROSS_SECTION:
        return 0.0, 0.0, False

    cutoff_ts = pd.Timestamp(end_day)
    ic_prices: dict[str, pd.DataFrame] = {}
    for code in active_cols:
        df = stock_prices.get(code)
        if df is None or df.empty:
            continue
        norm = _normalize_ic_price_frame(df)
        if norm.empty or "open" not in norm.columns or "close" not in norm.columns:
            continue
        sliced = norm.loc[norm.index <= cutoff_ts]
        if not sliced.empty:
            ic_prices[code] = sliced

    if len(ic_prices) < MIN_CROSS_SECTION:
        return 0.0, 0.0, False

    ic_report = evaluate_factor_ic(
        factor_name,
        ic_panel,
        ic_prices,
        horizons=(cfg.ic_horizon_days,),
        min_cross_section=MIN_CROSS_SECTION,
        expected_sign=1,
        use_hac=True,
        limit_up_mode=cfg.limit_up_mode,
    )
    return _extract_h60_metrics(ic_report, cfg)


def _safe_residual_attribution(
    equity_curve: pd.DataFrame, market: pd.DataFrame, days: Sequence[date]
) -> dict[str, float | str | None]:
    """인덱스 정합성 확보 후 벤치마크(102110) 대비 잔여 알파를 계산한다."""
    if not days or equity_curve.empty or market.empty:
        return {"verdict": "INSUFFICIENT_DATA", "alpha_annualized": None, "alpha_t_stat": None}
    eq_norm = normalize_datetime_frame_index(equity_curve)
    mkt_norm = normalize_datetime_frame_index(market)
    if "close" not in mkt_norm.columns and "Close" in mkt_norm.columns:
        mkt_norm = mkt_norm.rename(columns={"Close": "close"})
    if "close" not in mkt_norm.columns:
        return {"verdict": "INSUFFICIENT_DATA", "alpha_annualized": None, "alpha_t_stat": None}
    return compute_residual_attribution(eq_norm, mkt_norm, start=days[0], end=days[-1])


def _compute_buy_and_hold_pct(market: pd.DataFrame, days: Sequence[date]) -> float:
    """평가 구간 ``[days[0], days[-1]]`` 내 벤치마크(102110) 단순 보유 수익률(%)을 산출한다."""
    if len(days) < _MIN_BH_CLOSES or market.empty:
        return 0.0
    mkt_norm = normalize_datetime_frame_index(market)
    c_col = "close" if "close" in mkt_norm.columns else "Close"
    if c_col not in mkt_norm.columns:
        return 0.0
    sliced = mkt_norm.loc[
        (mkt_norm.index >= pd.Timestamp(days[0])) & (mkt_norm.index <= pd.Timestamp(days[-1]))
    ]
    closes = pd.to_numeric(sliced[c_col], errors="coerce").dropna()
    closes = closes[np.isfinite(closes) & (closes > 0.0)]
    if len(closes) < _MIN_BH_CLOSES:
        return 0.0
    return round(((float(closes.iloc[-1]) / float(closes.iloc[0])) - 1.0) * _PCT_SCALE, 2)


def _as_finite_float(value: object) -> float | None:
    """``bool``을 제외한 수치 값을 유한 실수로 변환하며 NaN·비수치는 ``None``을 반환한다."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        if math.isfinite(number):
            return number
    return None


def _is_finite_ge(value: object, bound: float) -> bool:
    """유한 실수이면서 ``>= bound`` 인지 판정한다(NaN/비수치는 False)."""
    number = _as_finite_float(value)
    return number is not None and number >= bound


def _is_finite_gt(value: object, bound: float) -> bool:
    """유한 실수이면서 ``> bound`` 인지 판정한다(NaN/비수치는 False)."""
    number = _as_finite_float(value)
    return number is not None and number > bound


def _is_valid_jitter_entry(entry: Mapping[str, float | int]) -> bool:
    """단일 지터 결과가 유한 양수 순수익률(%)과 1건 이상의 체결 수를 갖는지 확인한다."""
    trades = entry.get("total_trades")
    return (
        _is_finite_gt(entry.get("net_return_pct"), 0.0)
        and isinstance(trades, int)
        and not isinstance(trades, bool)
        and trades > 0
    )


def _collect_stage1_failures(cfg: H006Config, metrics: _Stage1Metrics) -> tuple[str, ...]:
    """Stage 1 8종 게이트 실패 사유 목록을 수집한다(NaN 지표 fail-closed)."""
    failures: list[str] = []
    if not metrics.h60_ic_passed:
        failures.append("stage1:h60_rank_ic")
    if not _is_finite_ge(metrics.base_summary.sharpe_ratio, cfg.min_sharpe):
        failures.append("stage1:sharpe_below_min")
    mdd = _as_finite_float(metrics.base_summary.max_drawdown_pct)
    if mdd is None or abs(mdd) > cfg.max_abs_mdd_pct:
        failures.append("stage1:mdd_exceeds_limit")
    if not _is_finite_gt(metrics.cost_2x_net, 0.0):
        failures.append("stage1:cost_2x_non_positive")
    jitter_ok = set(metrics.jitter_outputs) == EXPECTED_JITTER_KEYS and all(
        _is_valid_jitter_entry(entry) for entry in metrics.jitter_outputs.values()
    )
    if not jitter_ok:
        failures.append("stage1:jitter_failed")
    med_sharpe = _as_finite_float(metrics.placebo_metrics.get("median_sharpe"))
    med_net = _as_finite_float(metrics.placebo_metrics.get("median_net_return_pct"))
    placebo_ok = (
        med_sharpe is not None
        and med_net is not None
        and _is_finite_gt(metrics.base_summary.sharpe_ratio, med_sharpe)
        and _is_finite_gt(metrics.base_summary.net_return_pct, med_net)
    )
    if not placebo_ok:
        failures.append("stage1:placebo_not_beaten")
    alpha_valid = _is_finite_gt(metrics.attribution.get("alpha_annualized"), 0.0) and _is_finite_ge(
        metrics.attribution.get("alpha_t_stat"), cfg.min_alpha_t_stat
    )
    if not alpha_valid:
        failures.append("stage1:residual_alpha")
    if metrics.block_wfo.blocks_evaluated <= 0 or not _is_finite_ge(
        metrics.block_wfo.positive_ratio, cfg.min_stage1_wfo_ratio
    ):
        failures.append("stage1:block_wfo")
    return tuple(failures)


def _run_jitter_suite(
    dataset: H006Dataset,
    cfg: H006Config,
    sorted_days: Sequence[date],
    rebal_in_scope: Sequence[date],
) -> dict[str, dict[str, float | int]]:
    """사전 등록된 4종 ``(top_k, buffer_rank, target_vol)`` 지터 백테스트를 일괄 실행한다."""
    jitter_outputs: dict[str, dict[str, float | int]] = {}
    for j_top_k, j_buf, j_tv in cfg.jitters:
        j_out = _run_h006_backtest(
            dataset,
            build_h006_backtest_config(
                cfg,
                rebalance_dates=rebal_in_scope,
                top_k=j_top_k,
                buffer_rank=j_buf,
                target_vol=j_tv,
            ),
            sorted_days,
        )
        key = f"k{j_top_k}_b{j_buf}_tv{round(j_tv * _PCT_SCALE):02d}"
        jitter_outputs[key] = {
            "net_return_pct": float(j_out.summary.net_return_pct),
            "total_trades": int(j_out.summary.total_trades),
        }
    return jitter_outputs


def _evaluate_stage1(dataset: H006Dataset, cfg: H006Config) -> _Stage1Artifacts:
    """대상 기간 데이터셋에 대해 Stage 1 게이트와 보조 비교군을 실행한다."""
    sorted_days = sorted(dict.fromkeys(dataset.days))
    end_day = sorted_days[-1]
    rebal_in_scope = [
        d for d in sorted(set(dataset.rebalance_dates)) if sorted_days[0] <= d < end_day
    ]

    h60_ic, h60_hac_t, h60_ic_passed = _evaluate_panel_h60_ic(
        dataset.ic_score_panel,
        dataset.stock_prices,
        cfg,
        rebal_in_scope,
        end_day,
        factor_name="h006_flow_lowvol",
    )
    long_h60_ic, long_h60_hac_t, _ = _evaluate_panel_h60_ic(
        dataset.long_score_panel,
        dataset.stock_prices,
        cfg,
        rebal_in_scope,
        end_day,
        factor_name="h006_flow_lowvol_long",
    )

    base_bt_cfg = build_h006_backtest_config(cfg, rebalance_dates=rebal_in_scope)
    base_out = _run_h006_backtest(dataset, base_bt_cfg, sorted_days)

    unscaled_regime = (
        {
            d: (0.0 if float(scale) <= 0.0 else 1.0)
            for d, scale in dataset.regime_scale_by_day.items()
        }
        if dataset.regime_scale_by_day is not None
        else None
    )
    unscaled_out = run_h006_backtest(
        dataset.etf_prices,
        dataset.stock_prices,
        dataset.long_eligible_universe,
        dataset.long_score_panel,
        sorted_days,
        config=build_h006_backtest_config(
            cfg, rebalance_dates=rebal_in_scope, enable_vol_target=False
        ),
        regime_scale_by_day=unscaled_regime,
    )

    cost_2x_out = _run_h006_backtest(
        dataset,
        build_h006_backtest_config(
            cfg, rebalance_dates=rebal_in_scope, cost_multiplier=COST_MULTIPLIER_2X
        ),
        sorted_days,
    )
    jitter_outputs = _run_jitter_suite(dataset, cfg, sorted_days, rebal_in_scope)
    placebo_metrics = run_breadth_matched_placebo(dataset, config=cfg)
    attribution = _safe_residual_attribution(base_out.equity_curve, dataset.market, sorted_days)
    block_wfo = evaluate_block_wfo(
        base_out.equity_curve, block_days=cfg.block_days, purge_days=cfg.purge_days
    )
    benchmark_bh = _compute_buy_and_hold_pct(dataset.market, sorted_days)

    failures = _collect_stage1_failures(
        cfg,
        _Stage1Metrics(
            h60_ic_passed=h60_ic_passed,
            base_summary=base_out.summary,
            cost_2x_net=float(cost_2x_out.summary.net_return_pct),
            jitter_outputs=jitter_outputs,
            placebo_metrics=placebo_metrics,
            attribution=attribution,
            block_wfo=block_wfo,
        ),
    )
    return _Stage1Artifacts(
        base_output=base_out,
        unscaled_summary=unscaled_out.summary,
        benchmark_net_return_pct=benchmark_bh,
        h60_ic=h60_ic,
        h60_hac_t_stat=h60_hac_t,
        h60_ic_passed=h60_ic_passed,
        long_h60_ic=long_h60_ic,
        long_h60_hac_t_stat=long_h60_hac_t,
        cost_2x_net_return_pct=float(cost_2x_out.summary.net_return_pct),
        jitter_outputs=jitter_outputs,
        placebo_metrics=placebo_metrics,
        residual_attribution=attribution,
        block_wfo=block_wfo,
        passed=len(failures) == 0,
        failures=failures,
    )


def _run_holdout_standalone(dataset: H006Dataset, cfg: H006Config) -> BacktestSummary | None:
    """홀드아웃 구간(``days >= holdout_start``) 단독 읽기 전용 백테스트 요약을 산출한다."""
    holdout_days = sorted(d for d in dict.fromkeys(dataset.days) if d >= cfg.holdout_start)
    if len(holdout_days) < MIN_HOLDOUT_DAYS:
        return None
    holdout_rebal = [
        d for d in sorted(set(dataset.rebalance_dates)) if holdout_days[0] <= d < holdout_days[-1]
    ]
    holdout_universe = {
        d: dataset.long_eligible_universe[d]
        for d in holdout_rebal
        if d in dataset.long_eligible_universe
    }
    holdout_panel = _slice_panel_by_days(dataset.long_score_panel, holdout_rebal)
    holdout_regime = (
        {
            d: dataset.regime_scale_by_day[d]
            for d in holdout_days
            if d in dataset.regime_scale_by_day
        }
        if dataset.regime_scale_by_day is not None
        else None
    )
    out = run_h006_backtest(
        dataset.etf_prices,
        dataset.stock_prices,
        holdout_universe,
        holdout_panel,
        holdout_days,
        config=build_h006_backtest_config(cfg, rebalance_dates=holdout_rebal),
        regime_scale_by_day=holdout_regime,
    )
    return out.summary


def _collect_stage2_failures(cfg: H006Config, inputs: _Stage2Inputs) -> tuple[str, ...]:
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


def _append_h006_ledger_row(
    ledger_path: Path,
    cfg: H006Config,
    stage1: _Stage1Artifacts,
    stage2: _Stage2Artifacts,
) -> int:
    """단일 실행 결과를 실험 원장(JSONL)에 정확히 1줄 추가한다."""
    measured_failures = [
        reason for reason in stage2.failure_reasons if reason != "stage2:oos_blocked"
    ]
    record: dict[str, object] = {
        "hypothesis_id": cfg.hypothesis_id,
        "arm": DEFAULT_ARM,
        "mode": "oos_holdout" if stage2.allow_oos else "is_only",
        "executor_mode": ExecutorMode.PAPER_ONLY.value,
        "config": asdict(cfg),
        "config_fingerprint": stage2.fingerprint,
        "summary": stage1.base_output.summary.to_dict(),
        "unscaled_summary": stage1.unscaled_summary.to_dict(),
        "benchmark_net_return_pct": stage1.benchmark_net_return_pct,
        "holdout_summary": (
            stage2.holdout_summary.to_dict() if stage2.holdout_summary is not None else None
        ),
        "h60_ic": stage1.h60_ic,
        "h60_hac_t_stat": stage1.h60_hac_t_stat,
        "h60_ic_passed": stage1.h60_ic_passed,
        "long_h60_ic": stage1.long_h60_ic,
        "long_h60_hac_t_stat": stage1.long_h60_hac_t_stat,
        "cost_2x_net_return_pct": stage1.cost_2x_net_return_pct,
        "jitter_outputs": stage1.jitter_outputs,
        "placebo_metrics": stage1.placebo_metrics,
        "attribution": stage1.residual_attribution,
        "block_wfo": asdict(stage1.block_wfo),
        "dsr": stage2.dsr,
        "n_trials": stage2.n_trials,
        "not_tested": list(stage2.not_tested),
        "stage1_passed": stage1.passed,
        "stage2_passed": stage2.stage2_passed,
        "measured_failures": measured_failures,
        "years_covered": stage2.years_covered,
    }
    return append_experiment_ledger(ledger_path, record)


def evaluate_h006(
    dataset: H006Dataset,
    *,
    ledger_path: Path,
    config: H006Config | None = None,
    allow_oos: bool = False,
) -> H006Report:
    """H-006 전략의 Stage 1 / Stage 2(OOS·DSR·홀드아웃) 검증 및 원장 기록을 수행한다."""
    cfg = config or H006Config()
    sorted_days = sorted(dict.fromkeys(dataset.days))
    if not sorted_days:
        raise ValueError("dataset.days must not be empty")
    if not allow_oos and any(day >= cfg.holdout_start for day in sorted_days):
        raise ValueError(
            f"OOS dates (>= {cfg.holdout_start.isoformat()}) present when allow_oos=False"
        )
    stage1 = _evaluate_stage1(dataset, cfg)

    prior_trials = count_ledger_trials(ledger_path)
    n_trials = prior_trials + 1
    fingerprint = config_fingerprint(asdict(cfg))

    daily_rets = (
        stage1.base_output.equity_curve["equity"].astype(float).pct_change().dropna().tolist()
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

    years_covered = round(len(sorted_days) / _TRADING_DAYS_PER_YEAR, 2)
    stage2 = _Stage2Artifacts(
        allow_oos=allow_oos,
        fingerprint=fingerprint,
        years_covered=years_covered,
        holdout_summary=holdout_summary,
        dsr=dsr,
        n_trials=n_trials,
        not_tested=not_tested,
        stage2_passed=stage2_passed,
        failure_reasons=all_failures,
    )
    ledger_rows = _append_h006_ledger_row(ledger_path, cfg, stage1, stage2)
    return H006Report(
        hypothesis_id=cfg.hypothesis_id,
        executor_mode=ExecutorMode.PAPER_ONLY,
        allow_oos=allow_oos,
        summary=stage1.base_output.summary,
        unscaled_summary=stage1.unscaled_summary,
        benchmark_net_return_pct=stage1.benchmark_net_return_pct,
        holdout_summary=stage2.holdout_summary,
        h60_ic=stage1.h60_ic,
        h60_hac_t_stat=stage1.h60_hac_t_stat,
        h60_ic_passed=stage1.h60_ic_passed,
        long_h60_ic=stage1.long_h60_ic,
        long_h60_hac_t_stat=stage1.long_h60_hac_t_stat,
        cost_2x_net_return_pct=stage1.cost_2x_net_return_pct,
        jitter_outputs=stage1.jitter_outputs,
        placebo_metrics=stage1.placebo_metrics,
        residual_attribution=stage1.residual_attribution,
        block_wfo=stage1.block_wfo,
        dsr=stage2.dsr,
        n_trials=stage2.n_trials,
        not_tested=stage2.not_tested,
        stage1_passed=stage1.passed,
        stage2_passed=stage2.stage2_passed,
        failure_reasons=stage2.failure_reasons,
        config_fingerprint=fingerprint,
        ledger_rows_after=ledger_rows,
    )
