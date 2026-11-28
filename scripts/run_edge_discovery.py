"""IS 전용 엣지 탐색 파이프라인 (Rank IC → 후보 백테스트 → 4중 스트레스 게이트).

OOS 구간(`2024-01-01` 이후) 탐색을 `--allow-oos` 명시 없이는 거부한다.
통과 기준을 만족하지 못한 후보는 백테스트 단계로 넘기지 않는다(Fast-Fail).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any, cast

import pandas as pd

from scripts.compare_kmomentum_s003 import load_cache, make_universe, trading_days
from src.backtest.cross_sectional import run_cross_sectional_backtest
from src.backtest.engine import CostModel, run_backtest
from src.backtest.summary import BacktestOutput
from src.collector.investor_flow import (
    PitFundamentalRecord,
    fetch_investor_flow,
    load_or_flow_cache,
)
from src.research.edge_stress import evaluate_edge_stress, run_placebo_baseline
from src.research.factor_ic import evaluate_factor_ic
from src.rule_engine.alpha_candidates import (
    filter_pit_fundamentals,
    score_flow_drift,
    score_risk_adj_momentum,
    score_short_reversion,
)

OOS_CUTOFF = date(2024, 1, 1)
DEFAULT_FLOW_WINDOW = 5


def _window_days(prices: dict[str, pd.DataFrame], start: date, end: date) -> list[date]:
    """IS 탐색 구간 거래일 목록."""
    return [day for day in trading_days(prices) if start <= day <= end]


def _score_panel(
    prices: dict[str, pd.DataFrame],
    days: list[date],
    scorer: Any,
) -> pd.DataFrame:
    """일자별 횡단면 스코어 패널(index=date, columns=code)."""
    rows: dict[pd.Timestamp, dict[str, float]] = {}
    for day in days:
        ts = pd.Timestamp(day)
        row: dict[str, float] = {}
        for code, df in prices.items():
            window = df[df.index <= ts]
            if window.empty:
                continue
            try:
                value = scorer(window)
            except (ValueError, KeyError, IndexError):
                continue
            if value is not None and not pd.isna(value):
                row[code] = float(value)
        rows[ts] = row
    return pd.DataFrame(rows).T.sort_index()


def _flow_panel(
    prices: dict[str, pd.DataFrame],
    days: list[date],
    flows: dict[str, pd.DataFrame],
    window: int,
) -> pd.DataFrame:
    """수급 스코어 패널."""
    rows: dict[pd.Timestamp, dict[str, float]] = {}
    for day in days:
        ts = pd.Timestamp(day)
        row: dict[str, float] = {}
        for code, df in prices.items():
            ohlcv = df[df.index <= ts]
            flow = flows.get(code)
            if flow is None or ohlcv.empty:
                continue
            try:
                value = score_flow_drift(ohlcv, flow.loc[:ts], window=window)
            except (ValueError, KeyError, IndexError):
                continue
            if value is not None and not pd.isna(value):
                row[code] = float(value)
        rows[ts] = row
    return pd.DataFrame(rows).T.sort_index()


def load_pit_records(path: str) -> list[PitFundamentalRecord]:
    """JSON PIT 파일을 읽어 레코드 목록으로 돌려준다."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("pit file must contain a JSON list")
    records: list[PitFundamentalRecord] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("pit record must be an object")
        code = str(item.get("code", "")).strip()
        if not code:
            raise ValueError("pit record missing code")
        available = date.fromisoformat(str(item["available_date"]))
        operating = item.get("operating_income")
        debt = item.get("debt_ratio")
        records.append(
            PitFundamentalRecord(
                code=code,
                available_date=available,
                operating_income=None if operating is None else float(operating),
                debt_ratio=None if debt is None else float(debt),
            )
        )
    return records


def apply_pit_universe_filter(
    universe: dict[date, list[str]],
    records: Sequence[PitFundamentalRecord],
    *,
    max_debt_ratio: float,
) -> dict[date, list[str]]:
    """일자별 유니버스를 PIT 부정 스크리닝으로 축소한다."""
    filtered: dict[date, list[str]] = {}
    for day, codes in universe.items():
        kept = filter_pit_fundamentals(codes, records, day, max_debt_ratio=max_debt_ratio)
        if kept:
            filtered[day] = sorted(kept)
    return filtered


def _universe_with_pit_filter(
    args: argparse.Namespace,
    universe: dict[date, list[str]],
) -> tuple[dict[date, list[str]], list[PitFundamentalRecord]]:
    """`--pit-file` 지정 시 일자별 PIT 스크리닝을 적용한다."""
    if args.pit_file is None:
        return universe, []
    try:
        records = load_pit_records(args.pit_file)
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(f"invalid --pit-file: {exc}") from exc
    return (
        apply_pit_universe_filter(
            universe, records, max_debt_ratio=args.pit_max_debt_ratio
        ),
        records,
    )


def _load_flows(
    codes: list[str], start: date, end: date, cache_dir: str | None, fetch: bool
) -> dict[str, pd.DataFrame]:
    """수급 캐시 적재(미보유·미요청 시 빈 dict로 후보 스킵)."""
    flows: dict[str, pd.DataFrame] = {}
    if cache_dir is None:
        return flows
    start_tag = start.strftime("%Y%m%d")
    end_tag = end.strftime("%Y%m%d")
    for code in codes:
        hit = load_or_flow_cache(code, start_tag, end_tag, cache_dir=cache_dir)
        if hit is not None:
            flows[code] = hit
            continue
        if fetch:
            try:
                flows[code] = fetch_investor_flow(
                    code, start_tag, end_tag, cache_dir=cache_dir
                )
            except (ValueError, KeyError, RuntimeError, OSError) as exc:
                sys.stdout.write(f"  {code} flow fetch failed: {exc}\n")
    return flows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--market-file", required=True)
    ap.add_argument("--tickers", default=None)
    ap.add_argument("--start", default="2021-01-01")
    ap.add_argument("--end", default="2023-12-31")
    ap.add_argument("--out", required=True)
    ap.add_argument("--json-out", required=True)
    ap.add_argument("--min-cross-section", type=int, default=10)
    ap.add_argument("--run-all-candidates", action="store_true")
    ap.add_argument("--flow-cache", default=None)
    ap.add_argument("--fetch-flow", action="store_true")
    ap.add_argument("--allow-oos", action="store_true")
    ap.add_argument("--top-k", type=int, default=10)
    ap.add_argument("--buffer-rank", type=int, default=25)
    ap.add_argument("--rebalance-days", type=int, default=10)
    ap.add_argument("--pit-file", default=None)
    ap.add_argument("--pit-max-debt-ratio", type=float, default=300.0)
    args = ap.parse_args()

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if not args.allow_oos and end >= OOS_CUTOFF:
        raise SystemExit("OOS exploration blocked without --allow-oos")

    tickers = None
    if args.tickers:
        tickers = json.loads(Path(args.tickers).read_text(encoding="utf-8"))
    prices = load_cache(args.data, tickers)
    days = _window_days(prices, start, end)
    universe, pit_records = _universe_with_pit_filter(
        args, make_universe(prices, days, start, end)
    )
    market = pd.read_pickle(args.market_file)

    flows = _load_flows(sorted(prices), start, end, args.flow_cache, args.fetch_flow)

    panels: dict[str, pd.DataFrame] = {
        "short_reversion": _score_panel(prices, days, score_short_reversion),
        "risk_adj_momentum": _score_panel(prices, days, score_risk_adj_momentum),
    }
    if flows:
        panels["flow_drift"] = _flow_panel(prices, days, flows, DEFAULT_FLOW_WINDOW)

    ic_reports: list[dict[str, Any]] = []
    for name, panel in panels.items():
        report = evaluate_factor_ic(
            name, panel, prices, min_cross_section=args.min_cross_section
        )
        ic_reports.append(
            {
                "factor": report.factor_name,
                "passed_fast_fail": report.passed_fast_fail,
                "horizons": [
                    {
                        "horizon": m.horizon,
                        "days_evaluated": m.days_evaluated,
                        "mean_ic": m.mean_ic,
                        "ic_t_stat": m.ic_t_stat,
                        "q5_minus_q1_bps": m.q5_minus_q1_bps,
                    }
                    for m in report.horizons
                ],
            }
        )
    passed = {r["factor"] for r in ic_reports if r["passed_fast_fail"]}
    sys.stdout.write(
        "IC: "
        + ", ".join(
            f"{r['factor']}={'PASS' if r['passed_fast_fail'] else 'FAIL'}"
            for r in ic_reports
        )
        + "\n"
    )

    candidates: dict[str, dict[str, object]] = {}
    stress_gates: dict[str, dict[str, object]] = {}

    def run_base(name: str, cost: CostModel | None = None) -> BacktestOutput:
        if name == "short_reversion":
            if cost is None:
                return run_backtest(
                    prices, universe, strategy="short_reversion",
                    use_kmomentum=True, year_tax_table=True,
                )
            return run_backtest(
                prices, universe, strategy="short_reversion",
                use_kmomentum=True, year_tax_table=True, cost=cost,
            )
        panel = panels[name]
        if cost is None:
            return run_cross_sectional_backtest(
                prices, universe, panel, top_k=args.top_k,
                buffer_rank=args.buffer_rank, rebalance_days=args.rebalance_days,
                year_tax_table=True,
            )
        return run_cross_sectional_backtest(
            prices, universe, panel, top_k=args.top_k,
            buffer_rank=args.buffer_rank, rebalance_days=args.rebalance_days,
            year_tax_table=True, cost=cost,
        )

    def run_jitter(name: str, spec: dict[str, Any]) -> BacktestOutput:
        if name == "short_reversion":
            params = cast("dict[str, float]", spec["strategy_params"])
            return run_backtest(
                prices, universe, strategy="short_reversion",
                use_kmomentum=True, year_tax_table=True, strategy_params=params,
            )
        if name == "risk_adj_momentum":
            return run_cross_sectional_backtest(
                prices, universe, panels[name],
                top_k=cast(int, spec["top_k"]),
                buffer_rank=args.buffer_rank, rebalance_days=args.rebalance_days,
                year_tax_table=True,
            )
        return run_cross_sectional_backtest(
            prices, universe,
            _flow_panel(prices, days, flows, window=cast(int, spec["window"])),
            top_k=args.top_k, buffer_rank=args.buffer_rank,
            rebalance_days=args.rebalance_days, year_tax_table=True,
        )

    jitter_specs: dict[str, list[dict[str, Any]]] = {
        "short_reversion": [
            {"strategy_params": {"rsi2_max": 10.0}},
            {"strategy_params": {"rsi2_max": 15.0}},
            {"strategy_params": {"rsi2_max": 20.0}},
        ],
        "risk_adj_momentum": [
            {"top_k": 8},
            {"top_k": 10},
            {"top_k": 12},
        ],
        "flow_drift": [
            {"window": 3},
            {"window": 5},
            {"window": 7},
        ],
    }

    for name in ("short_reversion", "risk_adj_momentum", "flow_drift"):
        if name == "flow_drift" and name not in panels:
            candidates[name] = {"status": "skipped_no_flow_data"}
            stress_gates[name] = {
                "passed": False, "status": "skipped_no_flow_data",
                "beats_placebo": False, "cost_2x_positive": False,
                "jitter_stable": False, "residual_alpha_ok": False,
                "details": {},
            }
            continue
        if name not in passed and not args.run_all_candidates:
            candidates[name] = {"status": "failed_fast_fail_gate"}
            stress_gates[name] = {
                "passed": False, "status": "failed_fast_fail_gate",
                "beats_placebo": False, "cost_2x_positive": False,
                "jitter_stable": False, "residual_alpha_ok": False,
                "details": {},
            }
            continue
        base = run_base(name)
        summary = base.summary
        entry_prob = summary.total_trades * max(summary.avg_hold_days, 1.0) / max(len(days), 1)
        entry_prob = min(0.5, max(0.01, entry_prob))
        hold_days = max(1, round(summary.avg_hold_days))
        placebo = run_placebo_baseline(
            prices, universe, entry_prob=entry_prob, hold_days=hold_days
        )
        jitter_outputs = (
            [run_jitter(name, spec) for spec in jitter_specs[name]]
            if base.summary.total_trades > 0
            else []
        )
        def _cost_runner(cost: CostModel, _name: str = name) -> BacktestOutput:
            return run_base(_name, cost)

        gate_report = evaluate_edge_stress(
            name, base, market,
            runner_with_cost=_cost_runner,
            jitter_outputs=jitter_outputs,
            placebo_summary=placebo,
        )
        candidates[name] = {
            "status": "evaluated",
            "net_return_pct": summary.net_return_pct,
            "sharpe_ratio": summary.sharpe_ratio,
            "total_trades": summary.total_trades,
            "avg_hold_days": summary.avg_hold_days,
        }
        stress_gates[name] = {
            "passed": gate_report.passed,
            "beats_placebo": gate_report.beats_placebo,
            "cost_2x_positive": gate_report.cost_2x_positive,
            "jitter_stable": gate_report.jitter_stable,
            "residual_alpha_ok": gate_report.residual_alpha_ok,
            "details": gate_report.details,
        }
        sys.stdout.write(f"  {name}: gate={'PASS' if gate_report.passed else 'FAIL'}\n")

    payload = {
        "config": {
            "start": args.start, "end": args.end,
            "min_cross_section": args.min_cross_section,
            "run_all_candidates": args.run_all_candidates,
            "top_k": args.top_k, "buffer_rank": args.buffer_rank,
            "rebalance_days": args.rebalance_days,
            "pit_file": args.pit_file,
            "pit_records": len(pit_records),
            "pit_max_debt_ratio": args.pit_max_debt_ratio,
        },
        "ic_reports": ic_reports,
        "candidates": candidates,
        "stress_gates": stress_gates,
    }
    lines = [
        "# Edge Discovery (IS)",
        "",
        f"- Window: {args.start}..{args.end}",
        "",
        "## Rank IC",
        "",
        "| factor | fast-fail | " + " | ".join(f"H{h}" for h in (1, 5, 10, 20)) + " |",
        "|---|---|---|---|---|---|",
    ]
    for rep in ic_reports:
        cells = [f"{m['mean_ic']:.3f}(t={m['ic_t_stat']:.1f})" for m in rep["horizons"]]
        lines.append(
            f"| {rep['factor']} | {'PASS' if rep['passed_fast_fail'] else 'FAIL'} | "
            + " | ".join(cells)
            + " |"
        )
    lines += ["", "## Stress gates", ""]
    for name, gate in stress_gates.items():
        lines.append(f"- {name}: {'PASS' if gate['passed'] else 'FAIL'}")
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    Path(args.json_out).write_text(
        json.dumps(payload, indent=1, ensure_ascii=False, default=str) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
