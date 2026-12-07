"""IS 가드·DART/수급 커버리지 중단 규칙이 적용된 H-004 검증 CLI 실행기."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import cast

import pandas as pd

from scripts.backfill_pit_flow import is_krx_common_stock_code
from src.collector.dart_quarterly_pit import (
    build_h004_panels,
    compute_pit_equity_top_n_universe,
    load_quarterly_pit_records,
    resolve_quarterly_rebalance_dates,
)
from src.collector.investor_flow import load_flow_cache_slice, normalize_datetime_frame_index
from src.regime.state_machine import RegimePhase, RegimeStateMachine, scan_regimes
from src.research.h004_validation import H004Config, H004Dataset, H004Report, evaluate_h004

OOS_CUTOFF = date(2024, 1, 1)
MIN_DART_COVERAGE = 0.95
MIN_FLOW_COVERAGE = 0.98
FLOW_LOOKBACK_CALENDAR_DAYS = 45
DEFAULT_LEDGER_PATH = Path("docs/research/experiment_ledger.jsonl")
_ROUND_DECIMALS = 4


@dataclass(frozen=True, slots=True)
class _PreparedRunData:
    """커버리지 검증을 통과한 H-004 실행 입력 묶음."""

    dataset: H004Dataset
    dart_coverage: float
    flow_coverage: float


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """CLI 인자를 파싱한다."""
    parser = argparse.ArgumentParser(description="H-004 DART PEAD + Flow Filter validator")
    parser.add_argument("--etf-data", type=Path, required=True)
    parser.add_argument("--stock-data", type=Path, required=True)
    parser.add_argument("--market-file", type=Path, required=True)
    parser.add_argument("--dart-quarterly", type=Path, required=True)
    parser.add_argument("--dart-manifest", type=Path, default=None)
    parser.add_argument("--flow-cache", type=Path, required=True)
    parser.add_argument("--start", type=str, required=True)
    parser.add_argument("--end", type=str, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--json-out", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER_PATH)
    parser.add_argument("--allow-oos", action="store_true")
    return parser.parse_args(list(argv) if argv is not None else None)


def _load_causal_pickle_frame(path: Path, end: date) -> pd.DataFrame:
    """피클 OHLCV 프레임을 적재해 tz-naive 자정 정렬 및 ``<= end`` 인과 절단을 적용한다."""
    raw = cast(pd.DataFrame, pd.read_pickle(path))
    if raw.empty:
        return raw
    work = normalize_datetime_frame_index(raw)
    return work.loc[work.index <= pd.Timestamp(end)]


def _load_common_stock_prices(stock_dir: Path, end: date) -> dict[str, pd.DataFrame]:
    """KRX 6자리 보통주 피클만 인과 절단(`<= end`)해 적재한다."""
    prices: dict[str, pd.DataFrame] = {}
    for pkl_path in sorted(stock_dir.glob("*.pkl")):
        code = pkl_path.stem
        if not is_krx_common_stock_code(code):
            continue
        frame = _load_causal_pickle_frame(pkl_path, end)
        if not frame.empty:
            prices[code] = frame
    return prices


def _check_dart_manifest_coverage(
    dart_quarterly_path: Path, explicit_manifest: Path | None
) -> float:
    """DART 분기 매니페스트 존재·SHA-256·``coverage >= 95%``를 fail-closed로 검증한다."""
    manifest_path = (
        explicit_manifest
        if explicit_manifest is not None
        else dart_quarterly_path.with_suffix(".manifest.json")
    )
    if not manifest_path.exists():
        raise SystemExit(f"Missing DART manifest: {manifest_path}")
    meta = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_cov = meta.get("coverage")
    if raw_cov is None or isinstance(raw_cov, bool):
        raise SystemExit(f"Invalid DART coverage in manifest: {manifest_path}")
    cov = float(raw_cov)
    if not math.isfinite(cov) or cov < MIN_DART_COVERAGE:
        raise SystemExit(f"DART coverage {cov:.4f} below {MIN_DART_COVERAGE:.2f}")
    expected_sha = meta.get("sha256")
    if not isinstance(expected_sha, str) or not expected_sha.strip():
        raise SystemExit(f"Missing sha256 in DART manifest: {manifest_path}")
    actual_sha = hashlib.sha256(dart_quarterly_path.read_bytes()).hexdigest()
    if actual_sha != expected_sha.strip().lower():
        raise SystemExit(f"DART manifest sha256 mismatch: {manifest_path}")
    return cov


def _prepare_dataset(
    args: argparse.Namespace,
    *,
    start: date,
    end: date,
    cfg: H004Config,
) -> _PreparedRunData:
    """데이터 적재·DART/수급 커버리지 검사·패널 및 레짐 구성을 수행한다."""
    dart_path = Path(args.dart_quarterly)
    if not dart_path.exists():
        raise SystemExit(f"Missing quarterly DART PIT file: {dart_path}")
    dart_cov = _check_dart_manifest_coverage(
        dart_path, Path(args.dart_manifest) if args.dart_manifest is not None else None
    )

    sweep_path = Path(args.etf_data) / f"{cfg.idle_sweep_etf}.pkl"
    market_path = Path(args.market_file)
    if not sweep_path.exists():
        raise SystemExit(f"Missing idle sweep ETF pickle: {sweep_path}")
    if not market_path.exists():
        raise SystemExit(f"Missing benchmark market pickle: {market_path}")

    etf_prices = {cfg.idle_sweep_etf: _load_causal_pickle_frame(sweep_path, end)}
    market_df = _load_causal_pickle_frame(market_path, end)
    stock_prices = _load_common_stock_prices(Path(args.stock_data), end)
    records = load_quarterly_pit_records(dart_path, end=end)

    days = sorted(
        {
            pd.Timestamp(ts).date()
            for frame in stock_prices.values()
            for ts in frame.index
            if start <= pd.Timestamp(ts).date() <= end
        }
    )
    if not days:
        raise SystemExit("No trading days available in requested range")

    rebal_days = resolve_quarterly_rebalance_dates(days, cfg.rebalance_month_days)
    if not rebal_days:
        raise SystemExit("No quarterly rebalance dates available in requested range")

    pit_top_uni = compute_pit_equity_top_n_universe(
        records,
        rebal_days,
        top_n=cfg.pit_equity_top_n,
        valid_codes=frozenset(stock_prices),
    )
    unique_codes = sorted({c for members in pit_top_uni.values() for c in members})
    flow_start = start - timedelta(days=FLOW_LOOKBACK_CALENDAR_DAYS)
    flows: dict[str, pd.DataFrame] = {}
    for code in unique_codes:
        sliced = load_flow_cache_slice(
            code, flow_start, end, cache_dir=str(args.flow_cache)
        )
        if sliced is not None:
            flows[code] = sliced

    panels = build_h004_panels(
        prices=stock_prices,
        days=days,
        rebalance_days=rebal_days,
        records=records,
        flows=flows,
        pit_equity_top_n=cfg.pit_equity_top_n,
        min_adtv20=cfg.min_adtv20,
        max_debt_ratio=cfg.pit_max_debt_ratio,
        freshness_trading_days=cfg.filing_freshness_trading_days,
        flow_window=cfg.flow_window,
        flow_exclude_quantile=cfg.flow_exclude_bottom_quantile,
    )
    if panels.flow_coverage < MIN_FLOW_COVERAGE:
        raise SystemExit(
            f"PIT flow coverage {panels.flow_coverage:.4f} below {MIN_FLOW_COVERAGE:.2f}"
        )

    regime_states = scan_regimes(
        market_df,
        days,
        machine=RegimeStateMachine(
            ma_window=cfg.regime_ma_window,
            buffer=cfg.regime_buffer,
            confirm=cfg.regime_confirm,
            min_stay=cfg.regime_min_stay,
        ),
    )
    regime_exposure = {
        day: (
            0.0
            if (day in regime_states and regime_states[day].phase == RegimePhase.BEARISH)
            else 1.0
        )
        for day in days
    }
    dataset = H004Dataset(
        etf_prices=etf_prices,
        stock_prices=stock_prices,
        stock_universe=panels.eligible_universe,
        factor_panel=panels.sue_op_panel,
        pure_pead_universe=panels.pure_pead_universe,
        pure_pead_panel=panels.pure_pead_panel,
        rebalance_dates=tuple(rebal_days),
        market=market_df,
        days=days,
        regime_exposure=regime_exposure,
    )
    return _PreparedRunData(
        dataset=dataset, dart_coverage=dart_cov, flow_coverage=panels.flow_coverage
    )


def _fmt_num(val: object, decimals: int = _ROUND_DECIMALS) -> str:
    """유한 숫자를 지정 소수점 문자열로 포맷하고 비수치/None은 N/A를 반환한다."""
    if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val)):
        return f"{float(val):.{decimals}f}"
    return "N/A"


def _render_markdown_report(
    report: H004Report,
    *,
    dart_coverage: float,
    flow_coverage: float,
    start: date,
    end: date,
) -> str:
    """H-004 검증 결과 Markdown 요약 리포트를 생성한다."""
    pl = report.placebo_metrics
    attr = report.residual_attribution
    ho = report.holdout_summary
    pure = report.pure_pead_summary

    lines = [
        f"# H-004 검증 리포트 ({start.isoformat()} ~ {end.isoformat()})",
        "",
        f"- Hypothesis ID: `{report.hypothesis_id}`",
        f"- Executor Mode: `{report.executor_mode.value}`",
        f"- Allow OOS: `{report.allow_oos}`",
        f"- DART Quarterly Coverage: `{_fmt_num(dart_coverage)}`",
        f"- PIT Flow Coverage: `{flow_coverage:.4f}`",
        f"- Stage 1 Passed: `{report.stage1_passed}`",
        f"- Stage 2 Passed: `{report.stage2_passed}`",
        f"- Not Tested: `{list(report.not_tested)}`",
        f"- Failures: `{list(report.failure_reasons)}`",
        f"- Config Fingerprint: `{report.config_fingerprint}`",
        "",
        "## 핵심 지표",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Net Return (%) | {report.summary.net_return_pct:.2f} |",
        f"| CAGR (%) | {report.summary.cagr_pct:.2f} |",
        f"| Sharpe Ratio | {report.summary.sharpe_ratio:.2f} |",
        f"| Max Drawdown (%) | {report.summary.max_drawdown_pct:.2f} |",
        f"| Total Trades | {report.summary.total_trades} |",
        f"| Cost 2x Net Return (%) | {report.cost_2x_net_return_pct:.2f} |",
        f"| H60 Rank IC | {report.h60_ic:.4f} (t={report.h60_hac_t_stat:.2f}, "
        f"passed={report.h60_ic_passed}) |",
        f"| Placebo Median | Sharpe={_fmt_num(pl.get('median_sharpe'), 2)}, "
        f"Net={_fmt_num(pl.get('median_net_return_pct'), 2)}% |",
        f"| Residual Alpha (vs 102110) | ann={_fmt_num(attr.get('alpha_annualized'))}, "
        f"t={_fmt_num(attr.get('alpha_t_stat'), 2)} |",
        f"| Block WFO Positive Ratio | {report.block_wfo.positive_ratio:.4f} "
        f"({report.block_wfo.positive_blocks}/{report.block_wfo.blocks_evaluated}) |",
        f"| DSR (n_trials={report.n_trials}) | {report.dsr:.4f} |",
    ]
    if ho is not None:
        lines.append(
            f"| Holdout Standalone | net={ho.net_return_pct:.2f}%, sharpe={ho.sharpe_ratio:.2f} |"
        )

    lines.extend(
        [
            "",
            "## 보조 비교 (`pure_pead` Q1 미배제 · `102110` Buy&Hold)",
            "",
            "| Arm | Net Return (%) | CAGR (%) | Sharpe | MDD (%) | Total Trades |",
            "|---|---|---|---|---|---|",
            f"| H-004 (Q1 배제) | {report.summary.net_return_pct:.2f} | "
            f"{report.summary.cagr_pct:.2f} | {report.summary.sharpe_ratio:.2f} | "
            f"{report.summary.max_drawdown_pct:.2f} | {report.summary.total_trades} |",
            f"| pure_pead | {pure.net_return_pct:.2f} | {pure.cagr_pct:.2f} | "
            f"{pure.sharpe_ratio:.2f} | {pure.max_drawdown_pct:.2f} | {pure.total_trades} |",
            f"| 102110 Buy&Hold | {report.benchmark_net_return_pct:.2f} | - | - | - | - |",
            "",
            "## 파라미터 지터 4종",
            "",
            "| Jitter | Net Return (%) | Total Trades |",
            "|---|---|---|",
        ]
    )
    for key in sorted(report.jitter_outputs):
        entry = report.jitter_outputs[key]
        lines.append(
            f"| {key} | {float(entry['net_return_pct']):.2f} | {int(entry['total_trades'])} |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> None:
    """IS 봉인 가드와 DART/수급 커버리지 중단 규칙을 강제한 H-004 검증 엔트리포인트."""
    args = _parse_args(argv)
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if start > end:
        raise SystemExit("start must be <= end")
    if end >= OOS_CUTOFF and not args.allow_oos:
        raise SystemExit("OOS evaluation blocked without --allow-oos")

    cfg = H004Config()
    prepared = _prepare_dataset(args, start=start, end=end, cfg=cfg)
    report = evaluate_h004(
        prepared.dataset,
        ledger_path=Path(args.ledger),
        config=cfg,
        allow_oos=bool(args.allow_oos),
    )

    json_payload: dict[str, object] = {
        **report.to_dict(),
        "dart_coverage": prepared.dart_coverage,
        "flow_coverage": round(prepared.flow_coverage, 6),
        "start": start.isoformat(),
        "end": end.isoformat(),
    }
    json_out = Path(args.json_out)
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(
        json.dumps(json_payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    md_out = Path(args.out)
    md_out.parent.mkdir(parents=True, exist_ok=True)
    md_out.write_text(
        _render_markdown_report(
            report,
            dart_coverage=prepared.dart_coverage,
            flow_coverage=prepared.flow_coverage,
            start=start,
            end=end,
        ),
        encoding="utf-8",
    )

    summary_line = {
        "hypothesis_id": report.hypothesis_id,
        "executor_mode": report.executor_mode.value,
        "flow_coverage": round(prepared.flow_coverage, _ROUND_DECIMALS),
        "stage1_passed": report.stage1_passed,
        "stage2_passed": report.stage2_passed,
        "n_trials": report.n_trials,
        "sharpe_ratio": round(report.summary.sharpe_ratio, _ROUND_DECIMALS),
        "dsr": round(report.dsr, _ROUND_DECIMALS),
    }
    sys.stdout.write(json.dumps(summary_line, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
