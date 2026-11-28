"""Strategy Discovery v2 — IS 전용 멀티모달 팩터 발굴·2단계 승격 게이트.

OOS(2024-01-01 이후)는 `--allow-oos` 없이는 거부한다. 사전 등록 팩터
카탈로그를 Rank IC(HAC) → 단면 백테스트 → 포트폴리오 매칭 플라시보 →
지터/비용 스트레스 → DSR/블록 WFO 2단계 게이트 순으로 평가하고,
모든 시도는 실험 원장(JSONL)에 기록한다.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import cast

import pandas as pd

from scripts.compare_kmomentum_s003 import load_cache, make_universe, trading_days
from scripts.run_edge_discovery import apply_pit_universe_filter, load_pit_records
from src.backtest.cross_sectional import run_cross_sectional_backtest
from src.backtest.engine import CostModel
from src.backtest.summary import BacktestOutput
from src.collector.investor_flow import PitFundamentalRecord, load_or_flow_cache
from src.regime.state_machine import RegimePhase, scan_regimes
from src.research.edge_stress import (
    EdgeStressReport,
    evaluate_edge_stress,
    run_placebo_baseline,
)
from src.research.factor_ic import FactorIcReport, evaluate_factor_ic
from src.research.validation_v2 import (
    StrategyV2GateReport,
    append_experiment_ledger,
    count_ledger_trials,
    evaluate_strategy_v2_gate,
)
from src.rule_engine.factor_library import (
    DEFAULT_OHLCV_FACTORS,
    PRE_REGISTERED_COMPOSITES,
    FactorSpec,
    build_composite_panel,
    panel_dist_52w_high,
    panel_flow_persistence_20,
    panel_idio_vol_60,
    panel_low_vol_60,
    panel_mom_6_1,
    panel_pit_quality,
    panel_rev_20,
)

OOS_CUTOFF = date(2024, 1, 1)
DEFAULT_LEDGER = "docs/research/experiment_ledger.jsonl"
FLOW_FACTOR = FactorSpec(
    "flow_persistence_20",
    1,
    20,
    "flow",
    "외국인·기관 순매수 지속성이 단기 초과수익을 예측한다.",
)
PIT_FACTOR = FactorSpec(
    "pit_quality",
    1,
    20,
    "pit_fundamental",
    "공시 접수일 기준 영업이익·부채비율 품질이 방어적 알파를 만든다.",
)
PLACEBO_MAX_ENTRY_PROB = 0.5
PLACEBO_MIN_ENTRY_PROB = 0.001
TRADING_DAYS_PER_YEAR = 252.0


def _window_days(
    prices: dict[str, pd.DataFrame], start: date, end: date
) -> list[date]:
    """IS 탐색 구간 거래일 목록."""
    return [day for day in trading_days(prices) if start <= day <= end]


def _load_flows(
    codes: Sequence[str], start: date, end: date, cache_dir: str | None
) -> dict[str, pd.DataFrame]:
    """수급 캐시만 적재한다(네트워크 수집 없음)."""
    if cache_dir is None:
        return {}
    flows: dict[str, pd.DataFrame] = {}
    start_tag = start.strftime("%Y%m%d")
    end_tag = end.strftime("%Y%m%d")
    for code in codes:
        hit = load_or_flow_cache(code, start_tag, end_tag, cache_dir=cache_dir)
        if hit is not None:
            flows[code] = hit
    return flows


def _build_panels(  # noqa: PLR0913 — 파이프라인 입력 묶음
    prices: dict[str, pd.DataFrame],
    days: list[date],
    market: pd.DataFrame,
    flows: Mapping[str, pd.DataFrame],
    pit_records: Sequence[PitFundamentalRecord],
    *,
    pit_max_debt_ratio: float,
) -> tuple[
    dict[str, pd.DataFrame],
    dict[str, FactorSpec],
    dict[str, tuple[str, ...]],
]:
    """OHLCV·합성·수급·PIT 패널과 사전 등록 스펙을 조립한다."""
    panels: dict[str, pd.DataFrame] = {
        "mom_6_1": panel_mom_6_1(prices, days),
        "low_vol_60": panel_low_vol_60(prices, days),
        "rev_20": panel_rev_20(prices, days),
        "dist_52w_high": panel_dist_52w_high(prices, days),
        "idio_vol_60": panel_idio_vol_60(prices, days, market),
    }
    specs: dict[str, FactorSpec] = {
        spec.name: spec for spec in DEFAULT_OHLCV_FACTORS
    }
    constituents: dict[str, tuple[str, ...]] = {}
    for name, (spec, weights) in PRE_REGISTERED_COMPOSITES.items():
        components = {key: panels[key] for key in weights}
        panels[name] = build_composite_panel(components, weights, min_factors=2)
        specs[name] = spec
        constituents[name] = tuple(weights)
    if flows:
        panels[FLOW_FACTOR.name] = panel_flow_persistence_20(
            prices, days, flows, window=20
        )
        specs[FLOW_FACTOR.name] = FLOW_FACTOR
    if pit_records:
        panels[PIT_FACTOR.name] = panel_pit_quality(
            prices,
            days,
            pit_records,
            max_debt_ratio=pit_max_debt_ratio,
        )
        specs[PIT_FACTOR.name] = PIT_FACTOR
    return panels, specs, constituents


def _build_regime_exposure(
    market: pd.DataFrame, days: Sequence[date]
) -> dict[date, float]:
    """BEARISH 국면만 0.0, 나머지는 1.0인 일별 노출 상한."""
    states = scan_regimes(market, days)
    return {
        day: 0.0 if state.phase is RegimePhase.BEARISH else 1.0
        for day, state in states.items()
    }


def _run_cross(  # noqa: PLR0913 — CLI 옵션 전달
    prices: dict[str, pd.DataFrame],
    universe: dict[date, list[str]],
    panel: pd.DataFrame,
    args: argparse.Namespace,
    *,
    top_k: int | None = None,
    cost: CostModel | None = None,
    exposure: Mapping[date, float] | None = None,
) -> BacktestOutput:
    """CLI 설정을 반영한 단면 백테스트 1회."""
    return run_cross_sectional_backtest(
        prices,
        universe,
        panel,
        top_k=args.top_k if top_k is None else top_k,
        buffer_rank=args.buffer_rank,
        rebalance_days=args.rebalance_days,
        capital=args.capital,
        cost=cost,
        limit_up_mode=args.limit_up_mode,
        regime_exposure=exposure,
        weight_scheme=args.weight_scheme,
    )


def _summary_payload(output: BacktestOutput) -> dict[str, object]:
    """백테스트 요약·진단을 JSON 친화 dict로 변환한다."""
    summary = output.summary
    return {
        "net_return_pct": summary.net_return_pct,
        "cagr_pct": summary.cagr_pct,
        "max_drawdown_pct": summary.max_drawdown_pct,
        "sharpe_ratio": summary.sharpe_ratio,
        "hit_ratio_pct": summary.hit_ratio_pct,
        "total_trades": summary.total_trades,
        "total_fees_krw": summary.total_fees_krw,
        "avg_hold_days": summary.avg_hold_days,
        "profit_factor": summary.profit_factor,
        "diagnostics": dict(output.diagnostics),
    }


def _ic_payload(report: FactorIcReport) -> dict[str, object]:
    """IC 리포트를 JSON 친화 dict로 변환한다."""
    return {
        "factor": report.factor_name,
        "passed_fast_fail": report.passed_fast_fail,
        "horizons": [
            {
                "horizon": metrics.horizon,
                "days_evaluated": metrics.days_evaluated,
                "mean_ic": metrics.mean_ic,
                "ic_std": metrics.ic_std,
                "ic_ir": metrics.ic_ir,
                "ic_t_stat": metrics.ic_t_stat,
                "hac_t_stat": metrics.hac_t_stat,
                "monotonicity": metrics.monotonicity,
                "q5_minus_q1_bps": metrics.q5_minus_q1_bps,
            }
            for metrics in report.horizons
        ],
    }


def _stress_payload(report: EdgeStressReport) -> dict[str, object]:
    """스트레스 게이트 결과를 JSON 친화 dict로 변환한다."""
    return {
        "passed": report.passed,
        "beats_placebo": report.beats_placebo,
        "cost_2x_positive": report.cost_2x_positive,
        "jitter_stable": report.jitter_stable,
        "residual_alpha_ok": report.residual_alpha_ok,
        "details": report.details,
    }


def _gate_payload(report: StrategyV2GateReport) -> dict[str, object]:
    """2단계 게이트 결과를 JSON 친화 dict로 변환한다."""
    return {
        "strategy": report.strategy,
        "stage1_passed": report.stage1_passed,
        "stage2_passed": report.stage2_passed,
        "executor_mode": report.executor_mode.value,
        "dsr": report.dsr,
        "block_wfo": asdict(report.block_wfo),
        "measured_failures": list(report.measured_failures),
        "not_tested": list(report.not_tested),
        "power_warnings": list(report.power_warnings),
        "details": report.details,
    }


def _candidate_allowed(
    name: str,
    ic_reports: Mapping[str, FactorIcReport],
    constituents: Mapping[str, tuple[str, ...]],
    run_all: bool,
) -> bool:
    """단일 팩터·합성팩터의 백테스트 진입 허용 여부."""
    if run_all:
        return True
    if ic_reports[name].passed_fast_fail:
        return True
    if name in constituents:
        return any(
            ic_reports[component].passed_fast_fail
            for component in constituents[name]
        )
    return False


def _family_trial_count(
    prior_trials: int, n_factors: int, regime_defense: bool
) -> int:
    """패밀리 전체 시도 수(IC 탈락·순수/방어 변형 포함).

    후보 평가 순서와 무관하게 같은 값을 모든 후보의 DSR ``n_trials``로
    사용해 순서 의존성을 제거한다.
    """
    variants = 2 if regime_defense else 1
    return prior_trials + n_factors * variants


def _entry_probability(
    output: BacktestOutput, n_days: int, max_positions: int
) -> tuple[float, int]:
    """전략 회전율에 맞춘 슬롯별 플라시보 진입확률·보유일.

    분모는 전체 슬롯-일에서 전략이 점유한 슬롯-일을 뺀 자유 슬롯-일이다.
    자유 슬롯에서만 신규 진입이 일어나는 플라시보 구조와 일치시킨다.
    """
    summary = output.summary
    hold_days = max(1, round(summary.avg_hold_days))
    free_slot_days = max(
        1.0,
        float(
            n_days * max(1, max_positions)
            - summary.total_trades * hold_days
        ),
    )
    probability = summary.total_trades / free_slot_days
    probability = min(
        PLACEBO_MAX_ENTRY_PROB, max(PLACEBO_MIN_ENTRY_PROB, probability)
    )
    return probability, hold_days


def _evaluate_candidate(  # noqa: PLR0913, PLR0917 — 후보 평가 컨텍스트
    name: str,
    panel: pd.DataFrame,
    spec: FactorSpec,
    args: argparse.Namespace,
    prices: dict[str, pd.DataFrame],
    universe: dict[date, list[str]],
    market: pd.DataFrame,
    regime_exposure: Mapping[date, float] | None,
    ic_report: FactorIcReport,
    *,
    n_trials: int,
    years_covered: float,
) -> tuple[
    dict[str, object],
    dict[str, object],
    dict[str, object],
    int,
]:
    """후보 1개의 백테스트·스트레스·게이트·원장 기록을 수행한다."""
    pure = _run_cross(prices, universe, panel, args)
    base = pure
    defended: BacktestOutput | None = None
    if regime_exposure is not None:
        defended = _run_cross(
            prices, universe, panel, args, exposure=regime_exposure
        )
        base = defended
    entry_prob, hold_days = _entry_probability(base, len(universe), args.top_k)
    placebo = run_placebo_baseline(
        prices,
        universe,
        entry_prob=entry_prob,
        hold_days=hold_days,
        max_positions=args.top_k,
        capital=args.capital,
        limit_up_mode=args.limit_up_mode,
        regime_exposure=regime_exposure,
    )
    jitter_top_ks = sorted(
        {max(2, args.top_k - 2), args.top_k, args.top_k + 2}
    )
    jitter_outputs = [
        _run_cross(
            prices,
            universe,
            panel,
            args,
            top_k=top_k,
            exposure=regime_exposure,
        )
        for top_k in jitter_top_ks
    ]

    def cost_runner(cost: CostModel) -> BacktestOutput:
        return _run_cross(
            prices, universe, panel, args, cost=cost, exposure=regime_exposure
        )

    stress = evaluate_edge_stress(
        name,
        base,
        market,
        runner_with_cost=cost_runner,
        jitter_outputs=jitter_outputs,
        placebo_summary=placebo,
    )
    gate = evaluate_strategy_v2_gate(
        name,
        base,
        market,
        stress,
        ic_passed=ic_report.passed_fast_fail,
        n_trials=n_trials,
        years_covered=years_covered,
        long_history_ok=False,
        fresh_holdout_ok=False,
    )
    candidate_payload: dict[str, object] = {
        "status": "evaluated",
        "modality": spec.modality,
        "expected_sign": spec.expected_sign,
        "rebalance_days": spec.rebalance_days,
        "ic_passed": ic_report.passed_fast_fail,
        "pure": _summary_payload(pure),
        "regime_defended": (
            _summary_payload(defended) if defended is not None else None
        ),
        "placebo": placebo,
        "placebo_entry_prob": entry_prob,
        "placebo_hold_days": hold_days,
        "jitter_top_k": jitter_top_ks,
        "n_trials": n_trials,
    }
    ledger_record: dict[str, object] = {
        "strategy": name,
        "modality": spec.modality,
        "config": {
            "start": args.start,
            "end": args.end,
            "top_k": args.top_k,
            "buffer_rank": args.buffer_rank,
            "rebalance_days": args.rebalance_days,
            "limit_up_mode": args.limit_up_mode,
            "weight_scheme": args.weight_scheme,
            "regime_defense": bool(regime_exposure is not None),
            "capital": args.capital,
        },
        "n_trials": n_trials,
        "ic_passed": ic_report.passed_fast_fail,
        "metrics": candidate_payload["pure"],
        "regime_defended_metrics": candidate_payload["regime_defended"],
        "gate": _gate_payload(gate),
    }
    append_experiment_ledger(Path(args.ledger), ledger_record)
    return candidate_payload, _stress_payload(stress), _gate_payload(gate), n_trials


def _skipped_payloads() -> tuple[dict[str, object], dict[str, object]]:
    """Fast-Fail 탈락 후보의 상태 payload."""
    return (
        {"passed": False, "status": "failed_fast_fail_gate", "details": {}},
        {"status": "failed_fast_fail_gate"},
    )


def _as_mapping(value: object) -> Mapping[str, object]:
    """object 값을 읽기 전용 매핑으로 안전 변환한다."""
    if isinstance(value, Mapping):
        return cast("Mapping[str, object]", value)
    return {}


def _as_mapping_list(value: object) -> list[Mapping[str, object]]:
    """object 리스트를 매핑 리스트로 안전 변환한다."""
    if not isinstance(value, list):
        return []
    return [
        cast("Mapping[str, object]", item)
        for item in value
        if isinstance(item, Mapping)
    ]


def _as_strings(value: object) -> list[str]:
    """object 리스트를 문자열 리스트로 안전 변환한다."""
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item) for item in value]


def _format_number(value: object, digits: int) -> str:
    """숫자면 고정 소수점, 아니면 '-'."""
    if isinstance(value, (int, float)):
        return f"{float(value):.{digits}f}"
    return "-"


def _write_markdown(  # noqa: PLR0913, PLR0917 — 보고서 섹션 입력
    path: Path,
    args: argparse.Namespace,
    ic_payloads: Mapping[str, Mapping[str, object]],
    candidates: Mapping[str, Mapping[str, object]],
    stress_gates: Mapping[str, Mapping[str, object]],
    gates: Mapping[str, Mapping[str, object]],
) -> None:
    """사람이 읽을 Markdown 보고서를 쓴다."""
    lines = [
        "# Strategy Discovery v2 (IS)",
        "",
        f"- Window: {args.start}..{args.end}",
        f"- OOS cutoff: {OOS_CUTOFF.isoformat()} (not evaluated)",
        "- Execution: paper_only",
        f"- Limit-up mode: {args.limit_up_mode}",
        f"- Weight scheme: {args.weight_scheme}",
        "",
        "## Rank IC (HAC t-stat)",
        "",
        "| factor | fast-fail | "
        + " | ".join(f"H{h}" for h in (1, 5, 10, 20))
        + " |",
        "|---|---|---|---|---|---|",
    ]
    for name, report in ic_payloads.items():
        horizons = _as_mapping_list(report.get("horizons"))
        cells = [
            f"{_format_number(item.get('mean_ic'), 3)}"
            f"(t={_format_number(item.get('hac_t_stat'), 1)})"
            for item in horizons
        ]
        lines.append(
            f"| {name} | {'PASS' if report['passed_fast_fail'] else 'FAIL'} | "
            + " | ".join(cells)
            + " |"
        )
    lines += [
        "",
        "## Candidates",
        "",
        "| candidate | status | pure Sharpe | pure MDD% | defended Sharpe | trades |",
        "|---|---|---|---|---|---|",
    ]
    for name, row in candidates.items():
        if row.get("status") != "evaluated":
            lines.append(f"| {name} | {row.get('status')} | - | - | - | - |")
            continue
        pure = _as_mapping(row.get("pure"))
        defended = _as_mapping(row.get("regime_defended"))
        defended_sharpe = _format_number(defended.get("sharpe_ratio"), 2)
        lines.append(
            f"| {name} | evaluated | "
            f"{_format_number(pure.get('sharpe_ratio'), 2)} | "
            f"{_format_number(pure.get('max_drawdown_pct'), 2)} | "
            f"{defended_sharpe} | {_format_number(pure.get('total_trades'), 0)} |"
        )
    lines += [
        "",
        "## Stress gates",
        "",
        "| candidate | passed | placebo | cost2x | jitter | alpha |",
        "|---|---|---|---|---|---|",
    ]
    for name, row in stress_gates.items():
        lines.append(
            f"| {name} | {'PASS' if row.get('passed') else 'FAIL'} | "
            f"{row.get('beats_placebo', '-')} | {row.get('cost_2x_positive', '-')} | "
            f"{row.get('jitter_stable', '-')} | {row.get('residual_alpha_ok', '-')} |"
        )
    lines += [
        "",
        "## Two-stage gate",
        "",
        "| candidate | Stage1 | Stage2 | DSR | WFO pos ratio | measured failures | not tested |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, row in gates.items():
        if "stage1_passed" not in row:
            lines.append(f"| {name} | skipped | skipped | - | - | - | - |")
            continue
        wfo = _as_mapping(row.get("block_wfo"))
        measured = ", ".join(_as_strings(row.get("measured_failures"))) or "-"
        not_tested = ", ".join(_as_strings(row.get("not_tested"))) or "-"
        lines.append(
            f"| {name} | {'PASS' if row.get('stage1_passed') else 'FAIL'} | "
            f"{'PASS' if row.get('stage2_passed') else 'FAIL'} | "
            f"{_format_number(row.get('dsr'), 4)} | "
            f"{_format_number(wfo.get('positive_ratio'), 3)} | "
            f"{measured} | {not_tested} |"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _parse_args() -> argparse.Namespace:
    """CLI 인자를 파싱한다."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", required=True)
    parser.add_argument("--market-file", required=True)
    parser.add_argument("--tickers", default=None)
    parser.add_argument("--start", default="2021-01-01")
    parser.add_argument("--end", default="2023-12-31")
    parser.add_argument("--allow-oos", action="store_true")
    parser.add_argument("--out", required=True)
    parser.add_argument("--json-out", required=True)
    parser.add_argument("--capital", type=int, default=50_000_000)
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--buffer-rank", type=int, default=25)
    parser.add_argument("--rebalance-days", type=int, default=20)
    parser.add_argument(
        "--limit-up-mode", choices=("open", "close"), default="open"
    )
    parser.add_argument(
        "--weight-scheme", choices=("equal", "inv_vol"), default="equal"
    )
    parser.add_argument("--regime-defense", action="store_true")
    parser.add_argument("--pit-file", default=None)
    parser.add_argument("--pit-max-debt-ratio", type=float, default=300.0)
    parser.add_argument("--flow-cache", default=None)
    parser.add_argument("--min-cross-section", type=int, default=10)
    parser.add_argument("--run-all-candidates", action="store_true")
    parser.add_argument("--ledger", default=DEFAULT_LEDGER)
    return parser.parse_args()


def main() -> None:  # noqa: PLR0915 — CLI 오케스트레이션은 단일 진입점이다.
    """IS 전용 Strategy Discovery v2 파이프라인을 실행한다."""
    args = _parse_args()
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if not args.allow_oos and end >= OOS_CUTOFF:
        raise SystemExit("OOS exploration blocked without --allow-oos")

    tickers = None
    if args.tickers:
        tickers = json.loads(Path(args.tickers).read_text(encoding="utf-8"))
    prices = load_cache(args.data, tickers)
    days = _window_days(prices, start, end)
    if not days:
        raise SystemExit("no trading days in the requested window")
    market = pd.read_pickle(args.market_file)
    universe = make_universe(prices, days, start, end)

    pit_records: list[PitFundamentalRecord] = []
    if args.pit_file:
        try:
            pit_records = load_pit_records(args.pit_file)
        except (OSError, ValueError, KeyError) as exc:
            raise SystemExit(f"invalid --pit-file: {exc}") from exc
        universe = apply_pit_universe_filter(
            universe, pit_records, max_debt_ratio=args.pit_max_debt_ratio
        )
        if not universe:
            raise SystemExit("PIT filter removed every universe day")

    flows = _load_flows(sorted(prices), start, end, args.flow_cache)
    panels, specs, constituents = _build_panels(
        prices,
        days,
        market,
        flows,
        pit_records,
        pit_max_debt_ratio=args.pit_max_debt_ratio,
    )
    ic_reports: dict[str, FactorIcReport] = {}
    for name, panel in panels.items():
        ic_reports[name] = evaluate_factor_ic(
            name,
            panel,
            prices,
            min_cross_section=args.min_cross_section,
            expected_sign=specs[name].expected_sign,
            use_hac=True,
            limit_up_mode=args.limit_up_mode,
        )
    ic_payloads = {
        name: _ic_payload(report) for name, report in ic_reports.items()
    }
    sys.stdout.write(
        "IC: "
        + ", ".join(
            f"{name}={'PASS' if report.passed_fast_fail else 'FAIL'}"
            for name, report in ic_reports.items()
        )
        + "\n"
    )

    regime_exposure = (
        _build_regime_exposure(market, days) if args.regime_defense else None
    )
    ledger_path = Path(args.ledger)
    prior_trials = count_ledger_trials(ledger_path)
    family_trials = _family_trial_count(
        prior_trials, len(panels), args.regime_defense
    )
    years_covered = len(days) / TRADING_DAYS_PER_YEAR
    candidates: dict[str, dict[str, object]] = {}
    stress_gates: dict[str, dict[str, object]] = {}
    gates: dict[str, dict[str, object]] = {}
    for name, spec in specs.items():
        if not _candidate_allowed(
            name, ic_reports, constituents, args.run_all_candidates
        ):
            stress_payload, gate_payload = _skipped_payloads()
            candidates[name] = {"status": "failed_fast_fail_gate"}
            stress_gates[name] = stress_payload
            gates[name] = gate_payload
            continue
        candidate_payload, stress_payload, gate_payload, _ = _evaluate_candidate(
            name,
            panels[name],
            spec,
            args,
            prices,
            universe,
            market,
            regime_exposure,
            ic_reports[name],
            n_trials=family_trials,
            years_covered=years_covered,
        )
        candidates[name] = candidate_payload
        stress_gates[name] = stress_payload
        gates[name] = gate_payload
        sys.stdout.write(
            f"  {name}: gate="
            f"{'PASS' if gate_payload.get('stage2_passed') else 'FAIL'}\n"
        )

    payload: dict[str, object] = {
        "config": {
            "start": args.start,
            "end": args.end,
            "oos_cutoff": OOS_CUTOFF.isoformat(),
            "capital": args.capital,
            "top_k": args.top_k,
            "buffer_rank": args.buffer_rank,
            "rebalance_days": args.rebalance_days,
            "limit_up_mode": args.limit_up_mode,
            "weight_scheme": args.weight_scheme,
            "regime_defense": bool(args.regime_defense),
            "min_cross_section": args.min_cross_section,
            "run_all_candidates": bool(args.run_all_candidates),
            "pit_file": args.pit_file,
            "pit_records": len(pit_records),
            "pit_max_debt_ratio": args.pit_max_debt_ratio,
            "flow_cache": args.flow_cache,
            "flow_tickers": len(flows),
            "ledger": args.ledger,
            "ledger_trials_before": prior_trials,
            "family_trials": family_trials,
            "years_covered": years_covered,
        },
        "ic_reports": ic_payloads,
        "candidates": candidates,
        "stress_gates": stress_gates,
        "gates": gates,
        "ledger_trials": count_ledger_trials(ledger_path),
        "executor_mode": "paper_only",
    }
    out_path = Path(args.out)
    json_path = Path(args.json_out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    _write_markdown(
        out_path, args, ic_payloads, candidates, stress_gates, gates
    )
    json_path.write_text(
        json.dumps(payload, indent=1, ensure_ascii=False, default=str) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
