"""IS 가드·수급 커버리지 중단 규칙이 적용된 H-002 검증 CLI 실행기."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd

from scripts.backfill_pit_flow import is_krx_common_stock_code
from scripts.run_edge_discovery import load_pit_records
from src.collector.investor_flow import (
    PitFundamentalRecord,
    load_flow_cache_slice,
    normalize_datetime_frame_index,
)
from src.collector.pit_universe_db import build_liquidity_pit_universe
from src.regime.state_machine import RegimePhase, RegimeStateMachine, scan_regimes
from src.research.h002_validation import H002Config, H002Dataset, H002Report, evaluate_h002
from src.rule_engine.alpha_candidates import (
    filter_pit_fundamentals_indexed,
    index_pit_records,
)
from src.rule_engine.factor_library import panel_h002_flow_persistence

logger = logging.getLogger(__name__)

OOS_CUTOFF = date(2024, 1, 1)
MIN_FLOW_COVERAGE = 0.98

DEFAULT_FLOW_UNIT_SCALE = 1_000_000.0
DEFAULT_FLOW_WINDOW = 20
FLOW_LOOKBACK_CALENDAR_DAYS = 45

DEFAULT_LEDGER_PATH = Path("docs/research/experiment_ledger.jsonl")


@dataclass(frozen=True, slots=True)
class _PreparedRunData:
    """커버리지 검증을 통과한 H-002 실행 입력 묶음."""

    dataset: H002Dataset
    flow_coverage: float


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """CLI 인자를 파싱한다."""
    parser = argparse.ArgumentParser(description="H-002 KRX Flow + DART PIT validator")
    parser.add_argument("--etf-data", type=Path, required=True)
    parser.add_argument("--stock-data", type=Path, required=True)
    parser.add_argument("--market-file", type=Path, required=True)
    parser.add_argument("--pit-file", type=Path, required=True)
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


def _extract_valid_flow_dates(frame: pd.DataFrame) -> set[date]:
    """수급 프레임에서 외국인·기관 순매수 값이 유효한 거래일 집합을 추출한다."""
    if frame.empty:
        return set()
    if "net_sum" in frame.columns:
        series = frame["net_sum"]
    elif {"foreign_net", "inst_net"} <= set(frame.columns):
        series = frame["foreign_net"].astype(float) + frame["inst_net"].astype(float)
    else:
        return set()
    valid = pd.to_numeric(series, errors="coerce").notna()
    return {pd.Timestamp(idx).date() for idx in frame.index[valid]}


def _is_window_covered(
    valid_dates: set[date],
    sorted_valid_days: list[date],
    price_dates: pd.DatetimeIndex | None,
    day: date,
    window: int,
) -> bool:
    """단일 종목의 기준일 이하 최근 ``window`` 거래일 수급 완비 여부를 판정한다."""
    if not valid_dates:
        return False
    if price_dates is not None and not price_dates.empty:
        pos = int(price_dates.searchsorted(pd.Timestamp(day), side="right"))
        if pos < window:
            return False
        trailing = price_dates[pos - window : pos]
        return all(bar_ts.date() in valid_dates for bar_ts in trailing)
    if day not in valid_dates:
        return False
    return bisect_right(sorted_valid_days, day) >= window


def compute_flow_coverage(
    universe: Mapping[date, Sequence[str]],
    flows: Mapping[str, pd.DataFrame],
    *,
    prices: Mapping[str, pd.DataFrame] | None = None,
    window: int = DEFAULT_FLOW_WINDOW,
) -> float:
    """PIT 유동성 유니버스 내 최근 ``window``일 기준 일평균 수급 보유율(`0.0~1.0`)을 계산한다."""
    valid_by_code = {
        code: _extract_valid_flow_dates(frame) for code, frame in flows.items()
    }
    sorted_valid_by_code = {
        code: sorted(dates) for code, dates in valid_by_code.items()
    }
    price_dates_by_code: dict[str, pd.DatetimeIndex] = {}
    if prices is not None:
        for code, frame in prices.items():
            if not frame.empty:
                price_dates_by_code[code] = pd.DatetimeIndex(
                    normalize_datetime_frame_index(frame).index
                )
    daily_ratios: list[float] = []
    for day, members in universe.items():
        if not members:
            continue
        covered = sum(
            1
            for code in members
            if _is_window_covered(
                valid_by_code.get(code, set()),
                sorted_valid_by_code.get(code, []),
                price_dates_by_code.get(code),
                day,
                window,
            )
        )
        daily_ratios.append(covered / len(members))
    if not daily_ratios:
        return 0.0
    return sum(daily_ratios) / len(daily_ratios)


def _build_pit_confirmed_universe(
    liquidity_universe: Mapping[date, list[str]],
    pit_records: Sequence[PitFundamentalRecord],
    *,
    max_debt_ratio: float,
    require_known: bool,
) -> dict[date, list[str]]:
    """유동성 상위 100 보통주에 DART PIT 긍정 확인 필터(흑자·부채상한)를 고속 교차한다."""
    indexed = index_pit_records(pit_records)
    confirmed: dict[date, list[str]] = {}
    for day, members in liquidity_universe.items():
        eligible = filter_pit_fundamentals_indexed(
            members,
            indexed,
            day,
            max_debt_ratio=max_debt_ratio,
            require_known=require_known,
        )
        confirmed[day] = [code for code in members if code in eligible]
    return confirmed


def _mask_panel_to_universe(
    factor_panel: pd.DataFrame, universe: Mapping[date, Sequence[str]]
) -> pd.DataFrame:
    """팩터 패널을 일자별 DART PIT 적격 유니버스로만 엄격히 마스킹한다."""
    active_codes = sorted({code for members in universe.values() for code in members})
    cols = [code for code in active_codes if code in factor_panel.columns]
    if not cols:
        return factor_panel.iloc[:, 0:0].copy()
    masked = factor_panel[cols].copy()
    for row_idx, ts in enumerate(masked.index):
        allowed = set(universe.get(pd.Timestamp(ts).date(), ()))
        keep = np.array([code in allowed for code in cols], dtype=bool)
        if not bool(keep.all()):
            masked.iloc[row_idx, ~keep] = float("nan")
    return masked


def _prepare_dataset(
    args: argparse.Namespace,
    *,
    start: date,
    end: date,
    cfg: H002Config | None = None,
) -> _PreparedRunData:
    """데이터 적재, 수급 커버리지 중단 검사, PIT 필터·팩터 마스킹·레짐 구성을 수행한다."""
    active_cfg = cfg or H002Config()
    etf_path = Path(args.etf_data) / f"{active_cfg.idle_sweep_etf}.pkl"
    if not etf_path.exists():
        raise SystemExit(f"Missing idle sweep ETF pickle: {etf_path}")
    etf_prices = {active_cfg.idle_sweep_etf: _load_causal_pickle_frame(etf_path, end)}
    stock_prices = _load_common_stock_prices(Path(args.stock_data), end)
    market_df = _load_causal_pickle_frame(Path(args.market_file), end)
    pit_records = load_pit_records(str(args.pit_file))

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

    liq_universe = build_liquidity_pit_universe(
        stock_prices,
        days,
        top_n=active_cfg.universe_top_n,
        min_adtv20=active_cfg.min_adtv20,
    )
    unique_codes = sorted({code for members in liq_universe.values() for code in members})
    flow_start = start - timedelta(days=FLOW_LOOKBACK_CALENDAR_DAYS)
    flows: dict[str, pd.DataFrame] = {}
    for code in unique_codes:
        sliced = load_flow_cache_slice(
            code, flow_start, end, cache_dir=str(args.flow_cache)
        )
        if sliced is not None:
            flows[code] = sliced

    flow_coverage = compute_flow_coverage(
        liq_universe,
        flows,
        prices=stock_prices,
        window=active_cfg.flow_window,
    )
    if flow_coverage < MIN_FLOW_COVERAGE:
        raise SystemExit(
            f"PIT flow coverage {flow_coverage:.4f} below {MIN_FLOW_COVERAGE:.2f}"
        )

    confirmed_universe = _build_pit_confirmed_universe(
        liq_universe,
        pit_records,
        max_debt_ratio=active_cfg.pit_max_debt_ratio,
        require_known=active_cfg.pit_require_known,
    )
    raw_panel = panel_h002_flow_persistence(
        stock_prices,
        days,
        flows,
        window=active_cfg.flow_window,
        min_adtv_krw=active_cfg.min_adtv20,
        flow_unit_scale=DEFAULT_FLOW_UNIT_SCALE,
        require_positive_sum=active_cfg.require_positive_net_flow,
    )
    factor_panel = _mask_panel_to_universe(raw_panel, confirmed_universe)
    regime_states = scan_regimes(
        market_df,
        days,
        machine=RegimeStateMachine(
            ma_window=active_cfg.regime_ma_window,
            buffer=active_cfg.regime_buffer,
            confirm=active_cfg.regime_confirm,
            min_stay=active_cfg.regime_min_stay,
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
    dataset = H002Dataset(
        etf_prices=etf_prices,
        stock_prices=stock_prices,
        stock_universe=confirmed_universe,
        factor_panel=factor_panel,
        market=market_df,
        days=days,
        regime_exposure=regime_exposure,
    )
    return _PreparedRunData(dataset=dataset, flow_coverage=flow_coverage)


def _render_markdown_report(
    report: H002Report, *, flow_coverage: float, start: date, end: date
) -> str:
    """H-002 검증 결과 Markdown 요약 리포트를 생성한다."""
    ho = report.holdout_summary
    lines = [
        f"# H-002 검증 리포트 ({start.isoformat()} ~ {end.isoformat()})",
        "",
        f"- Hypothesis ID: `{report.hypothesis_id}`",
        f"- Executor Mode: `{report.executor_mode.value}`",
        f"- Allow OOS: `{report.allow_oos}`",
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
        f"| H20 Rank IC | {report.h20_ic:.4f} (t={report.h20_hac_t_stat:.2f}) |",
        f"| Block WFO Positive Ratio | {report.block_wfo.positive_ratio:.4f} "
        f"({report.block_wfo.positive_blocks}/{report.block_wfo.blocks_evaluated}) |",
        f"| DSR (n_trials={report.n_trials}) | {report.dsr:.4f} |",
    ]
    if ho is not None:
        lines.append(
            f"| Holdout Standalone | net={ho.net_return_pct:.2f}%, sharpe={ho.sharpe_ratio:.2f} |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> None:
    """IS 봉인 가드와 수급 커버리지 98% 규칙을 강제한 H-002 검증 엔트리포인트."""
    args = _parse_args(argv)
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if start > end:
        raise SystemExit("start must be <= end")
    if end >= OOS_CUTOFF and not args.allow_oos:
        raise SystemExit("OOS evaluation blocked without --allow-oos")

    cfg = H002Config()
    prepared = _prepare_dataset(args, start=start, end=end, cfg=cfg)
    report = evaluate_h002(
        prepared.dataset,
        ledger_path=Path(args.ledger),
        config=cfg,
        allow_oos=bool(args.allow_oos),
    )

    json_payload: dict[str, object] = {
        **report.to_dict(),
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
            report, flow_coverage=prepared.flow_coverage, start=start, end=end
        ),
        encoding="utf-8",
    )

    summary_line = {
        "hypothesis_id": report.hypothesis_id,
        "executor_mode": report.executor_mode.value,
        "flow_coverage": round(prepared.flow_coverage, 4),
        "stage1_passed": report.stage1_passed,
        "stage2_passed": report.stage2_passed,
        "n_trials": report.n_trials,
        "dsr": round(report.dsr, 4),
    }
    sys.stdout.write(json.dumps(summary_line, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
