"""H-005(PIT 시총 상위 150 · QMJ 복합 팩터 · 60일 수급 Q1 배제) Stage 1 / Stage 2 검증 하네스."""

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
from src.backtest.hybrid_portfolio import HybridBacktestConfig, run_hybrid_backtest
from src.backtest.summary import BacktestOutput, BacktestSummary
from src.collector.dart_qmj_pit import (
    DEFAULT_FLOW_EXCLUDE_QUANTILE,
    DEFAULT_FLOW_WINDOW,
    DEFAULT_FRESHNESS_TRADING_DAYS,
    DEFAULT_MAX_DEBT_RATIO,
    DEFAULT_MIN_ADTV20,
    DEFAULT_PIT_MCAP_TOP_N,
    DEFAULT_QMJ_WINSOR_LIMITS,
    DEFAULT_REBALANCE_MONTH_DAYS,
)
from src.collector.investor_flow import normalize_datetime_frame_index
from src.portfolio.hybrid_core import HybridCoreConfig
from src.research.allocator_validation import (
    ExecutorMode,
    compute_residual_attribution,
    config_fingerprint,
)
from src.research.factor_ic import FactorIcReport, evaluate_factor_ic
from src.research.h002_validation import shuffle_panel_cross_section
from src.research.validation_v2 import (
    BlockWfoSummary,
    append_experiment_ledger,
    count_ledger_trials,
    deflated_sharpe_ratio,
    evaluate_block_wfo,
)

DEFAULT_HYPOTHESIS_ID = "H-005"
DEFAULT_ARM = "h005_pitmcap_qmj_negflow"
DEFAULT_HOLDOUT_START = date(2024, 1, 1)
DEFAULT_CAPITAL = 100_000_000
DEFAULT_TOP_K = 25
DEFAULT_BUFFER_RANK = 40
DEFAULT_NO_TRADE_BAND = 0.05
DEFAULT_WEIGHT_SCHEME: Literal["inv_vol", "equal"] = "inv_vol"
DEFAULT_VOL_LOOKBACK = 60
DEFAULT_IDLE_SWEEP_ETF = "130730"
DEFAULT_REGIME_ETF = "102110"
DEFAULT_REGIME_MA_WINDOW = 200
DEFAULT_REGIME_BUFFER = 0.02
DEFAULT_REGIME_CONFIRM = 2
DEFAULT_REGIME_MIN_STAY = 5
DEFAULT_LIMIT_UP_MODE: Literal["open", "close"] = "open"
DEFAULT_QMJ_PILLARS: tuple[str, ...] = ("profitability", "safety", "growth")
DEFAULT_JITTERS: tuple[tuple[int, int], ...] = ((20, 40), (30, 40), (25, 35), (25, 45))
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

_MIN_H60_IC = 0.02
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
_TRADING_DAYS_PER_YEAR = 252.0

EXPECTED_JITTER_KEYS: frozenset[str] = frozenset(
    f"k{top_k}_b{buf}" for top_k, buf in DEFAULT_JITTERS
)


@dataclass(frozen=True, slots=True)
class H005Config:
    """H-005 동결 전략·검증 임계치 설정 (Spec §9 28항목 + 게이트)."""

    hypothesis_id: str = DEFAULT_HYPOTHESIS_ID
    capital: int = DEFAULT_CAPITAL
    pit_mcap_top_n: int = DEFAULT_PIT_MCAP_TOP_N
    min_adtv20: float = DEFAULT_MIN_ADTV20
    pit_max_debt_ratio: float = DEFAULT_MAX_DEBT_RATIO
    filing_freshness_trading_days: int = DEFAULT_FRESHNESS_TRADING_DAYS
    require_positive_ttm_oi: bool = True
    qmj_pillars: tuple[str, ...] = DEFAULT_QMJ_PILLARS
    qmj_winsor_limits: tuple[float, float] = DEFAULT_QMJ_WINSOR_LIMITS
    flow_window: int = DEFAULT_FLOW_WINDOW
    flow_exclude_bottom_quantile: float = DEFAULT_FLOW_EXCLUDE_QUANTILE
    rebalance_month_days: tuple[str, ...] = DEFAULT_REBALANCE_MONTH_DAYS
    top_k: int = DEFAULT_TOP_K
    buffer_rank: int = DEFAULT_BUFFER_RANK
    weight_scheme: Literal["inv_vol", "equal"] = DEFAULT_WEIGHT_SCHEME
    vol_lookback: int = DEFAULT_VOL_LOOKBACK
    regime_benchmark_etf: str = DEFAULT_REGIME_ETF
    regime_ma_window: int = DEFAULT_REGIME_MA_WINDOW
    regime_buffer: float = DEFAULT_REGIME_BUFFER
    regime_confirm: int = DEFAULT_REGIME_CONFIRM
    regime_min_stay: int = DEFAULT_REGIME_MIN_STAY
    idle_sweep_etf: str = DEFAULT_IDLE_SWEEP_ETF
    no_trade_band: float = DEFAULT_NO_TRADE_BAND
    limit_up_mode: Literal["open", "close"] = DEFAULT_LIMIT_UP_MODE
    commission_rate: float = BASE_COMMISSION_RATE
    slippage_rate: float = BASE_SLIPPAGE_RATE
    etf_sell_tax_rate: float = 0.0
    ic_horizon_days: int = TARGET_IC_HORIZON
    jitters: tuple[tuple[int, int], ...] = DEFAULT_JITTERS
    placebo_seeds: tuple[int, ...] = DEFAULT_PLACEBO_SEEDS
    holdout_start: date = DEFAULT_HOLDOUT_START
    min_ic: float = _MIN_H60_IC
    min_ic_t_stat: float = _MIN_ALPHA_T_STAT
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
class H005Dataset:
    """H-005 검증용 OHLCV · QMJ 팩터 패널 · 순수 QMJ 비교군 · 레짐 데이터 묶음."""

    etf_prices: Mapping[str, pd.DataFrame]
    stock_prices: Mapping[str, pd.DataFrame]
    stock_universe: Mapping[date, list[str]]
    factor_panel: pd.DataFrame
    pure_qmj_universe: Mapping[date, list[str]]
    pure_qmj_panel: pd.DataFrame
    rebalance_dates: Sequence[date]
    market: pd.DataFrame
    days: Sequence[date]
    regime_exposure: Mapping[date, float] | None = None


@dataclass(frozen=True, slots=True)
class H005Report:
    """H-005 Stage 1 / Stage 2 검증 결과 리포트."""

    hypothesis_id: str
    executor_mode: ExecutorMode
    allow_oos: bool
    summary: BacktestSummary
    pure_qmj_summary: BacktestSummary
    benchmark_net_return_pct: float
    holdout_summary: BacktestSummary | None
    h60_ic: float
    h60_hac_t_stat: float
    h60_ic_passed: bool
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
            "pure_qmj_summary": self.pure_qmj_summary.to_dict(),
            "benchmark_net_return_pct": self.benchmark_net_return_pct,
            "holdout_summary": (
                self.holdout_summary.to_dict() if self.holdout_summary is not None else None
            ),
            "h60_ic": self.h60_ic,
            "h60_hac_t_stat": self.h60_hac_t_stat,
            "h60_ic_passed": self.h60_ic_passed,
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
    pure_qmj_summary: BacktestSummary
    benchmark_net_return_pct: float
    h60_ic: float
    h60_hac_t_stat: float
    h60_ic_passed: bool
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


def build_h005_backtest_config(
    cfg: H005Config,
    *,
    rebalance_dates: Sequence[date],
    top_k: int | None = None,
    buffer_rank: int | None = None,
    cost_multiplier: float = 1.0,
) -> HybridBacktestConfig:
    """H-005 동결 설정을 ``HybridBacktestConfig``(연 4회 캘린더·inv_vol·130730 스윕)로 변환한다."""
    core_cfg = HybridCoreConfig(
        max_satellite_weight=1.0,
        risk_etfs=(cfg.idle_sweep_etf,),
        safe_haven_etfs=(cfg.idle_sweep_etf,),
    )
    cost = CostModel(
        commission_rate=cfg.commission_rate * cost_multiplier,
        tax_rate_sell=BASE_TAX_RATE_SELL,
        slippage_rate=cfg.slippage_rate * cost_multiplier,
    )
    return HybridBacktestConfig(
        capital=cfg.capital,
        rebalance_dates=frozenset(rebalance_dates),
        no_trade_band=cfg.no_trade_band,
        satellite_max_weight=1.0,
        satellite_top_k=cfg.top_k if top_k is None else top_k,
        satellite_buffer_rank=cfg.buffer_rank if buffer_rank is None else buffer_rank,
        satellite_weight_scheme=cfg.weight_scheme,
        vol_lookback=cfg.vol_lookback,
        cost=cost,
        sell_tax_multiplier=cost_multiplier,
        core_config=core_cfg,
    )


def _run_h005_backtest(
    dataset: H005Dataset,
    bt_cfg: HybridBacktestConfig,
    days: Sequence[date],
    *,
    universe: Mapping[date, list[str]] | None = None,
    factor_panel: pd.DataFrame | None = None,
) -> BacktestOutput:
    """데이터셋의 지정 유니버스·패널·구간으로 하이브리드 백테스트를 실행한다."""
    return run_hybrid_backtest(
        dataset.etf_prices,
        dataset.stock_prices,
        dataset.stock_universe if universe is None else universe,
        dataset.factor_panel if factor_panel is None else factor_panel,
        days,
        config=bt_cfg,
        regime_exposure=dataset.regime_exposure,
        mode="hybrid",
    )


def _slice_panel_by_days(panel: pd.DataFrame, target_days: Sequence[date]) -> pd.DataFrame:
    """패널에서 지정 거래일 시퀀스 행만 인덱스 타입에 무관하게 추출한다."""
    if panel.empty or not target_days:
        return panel.iloc[0:0].copy()
    target_set = set(target_days)
    keep_mask = [pd.Timestamp(idx).date() in target_set for idx in panel.index]
    return panel.loc[keep_mask]


def run_rank_shuffled_placebo(
    dataset: H005Dataset,
    *,
    config: H005Config | None = None,
    seeds: Sequence[int] | None = None,
) -> dict[str, float]:
    """동일 적격 유니버스·연 4회 일정에서 ``QMJ`` 순위만 셔플한 플라시보 중앙값을 계산한다."""
    cfg = config or H005Config()
    seed_list = tuple(seeds) if seeds is not None else cfg.placebo_seeds
    sorted_days = sorted(dataset.days)
    rebal_in_scope = [
        d
        for d in sorted(set(dataset.rebalance_dates))
        if sorted_days and sorted_days[0] <= d < sorted_days[-1]
    ]
    bt_cfg = build_h005_backtest_config(cfg, rebalance_dates=rebal_in_scope)
    sharpes: list[float] = []
    nets: list[float] = []
    for seed in seed_list:
        shuffled_panel = shuffle_panel_cross_section(dataset.factor_panel, seed=seed)
        out = _run_h005_backtest(
            dataset,
            bt_cfg,
            sorted_days,
            factor_panel=shuffled_panel,
        )
        sharpes.append(float(out.summary.sharpe_ratio))
        nets.append(float(out.summary.net_return_pct))
    return {
        "median_sharpe": float(np.median(sharpes)) if sharpes else 0.0,
        "median_net_return_pct": float(np.median(nets)) if nets else 0.0,
    }


def _extract_h60_metrics(report: FactorIcReport, cfg: H005Config) -> tuple[float, float, bool]:
    """FactorIcReport에서 H60 지평 평균 IC, HAC t-통계량, Fast-Fail 통과 여부를 추출한다."""
    for metric in report.horizons:
        if metric.horizon == cfg.ic_horizon_days:
            mean_ic = float(metric.mean_ic)
            hac_t = float(metric.hac_t_stat)
            passed = (
                bool(report.passed_fast_fail)
                and math.isfinite(mean_ic)
                and math.isfinite(hac_t)
                and mean_ic >= cfg.min_ic
                and hac_t >= cfg.min_ic_t_stat
            )
            return mean_ic, hac_t, passed
    return 0.0, 0.0, False


def _evaluate_h60_ic(
    dataset: H005Dataset,
    cfg: H005Config,
    rebal_in_scope: Sequence[date],
    end_day: date,
) -> tuple[float, float, bool]:
    """리밸런싱 시점 ``QMJ`` 스코어의 60거래일 전방 Rank IC와 HAC t-통계량을 계산한다."""
    ic_panel = _slice_panel_by_days(dataset.factor_panel, rebal_in_scope)
    if not ic_panel.empty:
        ic_panel = ic_panel.copy()
        ic_panel.index = pd.DatetimeIndex(
            [pd.Timestamp(pd.Timestamp(idx).date()) for idx in ic_panel.index]
        )
    active_cols = [str(col) for col in ic_panel.columns if bool(ic_panel[col].notna().any())]
    if active_cols:
        ic_panel = ic_panel[active_cols]
    cutoff_ts = pd.Timestamp(end_day)
    ic_prices: dict[str, pd.DataFrame] = {}
    for code in active_cols:
        if code in dataset.stock_prices and not dataset.stock_prices[code].empty:
            norm = normalize_datetime_frame_index(dataset.stock_prices[code])
            ic_prices[code] = norm.loc[norm.index <= cutoff_ts]

    ic_report = evaluate_factor_ic(
        "h005_qmj",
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


def _collect_stage1_failures(cfg: H005Config, metrics: _Stage1Metrics) -> tuple[str, ...]:
    """Stage 1 7종 게이트 실패 사유 목록을 수집한다(NaN 지표 fail-closed)."""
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
    if metrics.block_wfo.blocks_evaluated == 0 or not _is_finite_ge(
        metrics.block_wfo.positive_ratio, cfg.min_stage1_wfo_ratio
    ):
        failures.append("stage1:block_wfo")
    return tuple(failures)


def _run_jitter_suite(
    dataset: H005Dataset,
    cfg: H005Config,
    sorted_days: Sequence[date],
    rebal_in_scope: Sequence[date],
) -> dict[str, dict[str, float | int]]:
    """사전 등록된 4종 ``(top_k, buffer_rank)`` 지터 백테스트를 일괄 실행한다."""
    jitter_outputs: dict[str, dict[str, float | int]] = {}
    for j_top_k, j_buf in cfg.jitters:
        j_out = _run_h005_backtest(
            dataset,
            build_h005_backtest_config(
                cfg,
                rebalance_dates=rebal_in_scope,
                top_k=j_top_k,
                buffer_rank=j_buf,
            ),
            sorted_days,
        )
        jitter_outputs[f"k{j_top_k}_b{j_buf}"] = {
            "net_return_pct": float(j_out.summary.net_return_pct),
            "total_trades": int(j_out.summary.total_trades),
        }
    return jitter_outputs


def _evaluate_stage1(dataset: H005Dataset, cfg: H005Config) -> _Stage1Artifacts:
    """대상 기간 데이터셋에 대해 Stage 1 7종 게이트 및 보조 참고 지표를 실행한다."""
    sorted_days = sorted(dataset.days)
    end_day = sorted_days[-1]
    rebal_in_scope = [
        d for d in sorted(set(dataset.rebalance_dates)) if sorted_days[0] <= d < end_day
    ]

    h60_ic, h60_hac_t, h60_ic_passed = _evaluate_h60_ic(dataset, cfg, rebal_in_scope, end_day)
    base_bt_cfg = build_h005_backtest_config(cfg, rebalance_dates=rebal_in_scope)
    base_out = _run_h005_backtest(dataset, base_bt_cfg, sorted_days)
    pure_qmj_out = _run_h005_backtest(
        dataset,
        base_bt_cfg,
        sorted_days,
        universe=dataset.pure_qmj_universe,
        factor_panel=dataset.pure_qmj_panel,
    )
    cost_2x_out = _run_h005_backtest(
        dataset,
        build_h005_backtest_config(
            cfg, rebalance_dates=rebal_in_scope, cost_multiplier=COST_MULTIPLIER_2X
        ),
        sorted_days,
    )
    jitter_outputs = _run_jitter_suite(dataset, cfg, sorted_days, rebal_in_scope)
    placebo_metrics = run_rank_shuffled_placebo(dataset, config=cfg)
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
        pure_qmj_summary=pure_qmj_out.summary,
        benchmark_net_return_pct=benchmark_bh,
        h60_ic=h60_ic,
        h60_hac_t_stat=h60_hac_t,
        h60_ic_passed=h60_ic_passed,
        cost_2x_net_return_pct=float(cost_2x_out.summary.net_return_pct),
        jitter_outputs=jitter_outputs,
        placebo_metrics=placebo_metrics,
        residual_attribution=attribution,
        block_wfo=block_wfo,
        passed=len(failures) == 0,
        failures=failures,
    )


def _run_holdout_standalone(dataset: H005Dataset, cfg: H005Config) -> BacktestSummary | None:
    """홀드아웃 구간(``days >= holdout_start``) 단독 읽기 전용 백테스트 요약을 산출한다."""
    holdout_days = sorted(d for d in dataset.days if d >= cfg.holdout_start)
    if len(holdout_days) < MIN_HOLDOUT_DAYS:
        return None
    holdout_rebal = [
        d for d in sorted(set(dataset.rebalance_dates)) if holdout_days[0] <= d < holdout_days[-1]
    ]
    holdout_universe = {
        d: dataset.stock_universe[d] for d in holdout_rebal if d in dataset.stock_universe
    }
    holdout_panel = _slice_panel_by_days(dataset.factor_panel, holdout_rebal)
    holdout_exposure = (
        {d: dataset.regime_exposure[d] for d in holdout_days if d in dataset.regime_exposure}
        if dataset.regime_exposure is not None
        else None
    )
    holdout_ds = H005Dataset(
        etf_prices=dataset.etf_prices,
        stock_prices=dataset.stock_prices,
        stock_universe=holdout_universe,
        factor_panel=holdout_panel,
        pure_qmj_universe=holdout_universe,
        pure_qmj_panel=holdout_panel,
        rebalance_dates=holdout_rebal,
        market=dataset.market,
        days=holdout_days,
        regime_exposure=holdout_exposure,
    )
    out = _run_h005_backtest(
        holdout_ds,
        build_h005_backtest_config(cfg, rebalance_dates=holdout_rebal),
        holdout_days,
    )
    return out.summary


def _collect_stage2_failures(cfg: H005Config, inputs: _Stage2Inputs) -> tuple[str, ...]:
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


def _append_h005_ledger_row(
    ledger_path: Path,
    cfg: H005Config,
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
        "pure_qmj_summary": stage1.pure_qmj_summary.to_dict(),
        "benchmark_net_return_pct": stage1.benchmark_net_return_pct,
        "holdout_summary": (
            stage2.holdout_summary.to_dict() if stage2.holdout_summary is not None else None
        ),
        "h60_ic": stage1.h60_ic,
        "h60_hac_t_stat": stage1.h60_hac_t_stat,
        "h60_ic_passed": stage1.h60_ic_passed,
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


def evaluate_h005(
    dataset: H005Dataset,
    *,
    ledger_path: Path,
    config: H005Config | None = None,
    allow_oos: bool = False,
) -> H005Report:
    """H-005 전략의 Stage 1 / Stage 2(OOS·DSR·홀드아웃) 검증 및 원장 기록을 수행한다."""
    cfg = config or H005Config()
    sorted_days = sorted(dataset.days)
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
        failure_reasons=all_failures,
    )
    ledger_rows = _append_h005_ledger_row(ledger_path, cfg, stage1, stage2)
    return H005Report(
        hypothesis_id=cfg.hypothesis_id,
        executor_mode=ExecutorMode.PAPER_ONLY,
        allow_oos=allow_oos,
        summary=stage1.base_output.summary,
        pure_qmj_summary=stage1.pure_qmj_summary,
        benchmark_net_return_pct=stage1.benchmark_net_return_pct,
        holdout_summary=stage2.holdout_summary,
        h60_ic=stage1.h60_ic,
        h60_hac_t_stat=stage1.h60_hac_t_stat,
        h60_ic_passed=stage1.h60_ic_passed,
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
