"""IS 가드·QMJ/MCap/수급 커버리지 중단 규칙이 적용된 H-006 검증 CLI 실행기."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import cast

import pandas as pd

from scripts.backfill_pit_flow import is_krx_common_stock_code
from src.collector.dart_qmj_pit import (
    ShareCountPitRecord,
    compute_pit_mcap_universe,
    load_qmj_pit_records,
    resolve_quarterly_rebalance_dates,
)
from src.collector.h006_signal_pit import build_h006_panels
from src.collector.investor_flow import load_flow_cache_slice, normalize_datetime_frame_index
from src.portfolio.h006_voltarget_engine import compute_h006_regime_scale
from src.research.h006_validation import H006Config, H006Dataset, H006Report, evaluate_h006

OOS_CUTOFF = date(2024, 1, 1)
MIN_QMJ_COVERAGE = 0.95
MIN_MCAP_COVERAGE = 0.95
MIN_FLOW_COVERAGE = 0.98
FLOW_LOOKBACK_CALENDAR_DAYS = 110
DEFAULT_LEDGER_PATH = Path("docs/research/experiment_ledger.jsonl")
_ROUND_DECIMALS = 4
_COVERAGE_DECIMALS = 6


@dataclass(frozen=True, slots=True)
class _PreparedRunData:
    """커버리지 검증을 통과한 H-006 실행 입력 묶음."""

    dataset: H006Dataset
    qmj_coverage: float
    mcap_coverage: float
    flow_coverage: float


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """CLI 인자를 파싱한다."""
    parser = argparse.ArgumentParser(
        description="H-006 PIT MCap + Flow/LowVol + VolTarget validator"
    )
    parser.add_argument("--etf-data", type=Path, required=True)
    parser.add_argument("--stock-data", type=Path, required=True)
    parser.add_argument("--market-file", type=Path, required=True)
    parser.add_argument("--dart-qmj", type=Path, required=True)
    parser.add_argument("--qmj-manifest", type=Path, default=None)
    parser.add_argument("--pit-mcap", type=Path, required=True)
    parser.add_argument("--mcap-manifest", type=Path, default=None)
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
    """KRX 6자리 보통주 피클만 인과 절단(``<= end``)해 적재한다."""
    prices: dict[str, pd.DataFrame] = {}
    for pkl_path in sorted(stock_dir.glob("*.pkl")):
        code = pkl_path.stem
        if not is_krx_common_stock_code(code):
            continue
        frame = _load_causal_pickle_frame(pkl_path, end)
        if not frame.empty:
            prices[code] = frame
    return prices


def _check_manifest_coverage(
    data_path: Path,
    explicit_manifest: Path | None,
    *,
    label: str,
    min_coverage: float,
) -> float:
    """데이터 파일과 매니페스트 존재·SHA-256·최소 커버리지를 fail-closed로 검증한다."""
    if not data_path.exists():
        raise SystemExit(f"Missing {label} file: {data_path}")
    manifest_path = (
        explicit_manifest
        if explicit_manifest is not None
        else data_path.with_suffix(".manifest.json")
    )
    if not manifest_path.exists():
        raise SystemExit(f"Missing {label} manifest: {manifest_path}")
    try:
        meta_obj = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Invalid {label} manifest JSON: {manifest_path}") from exc
    if not isinstance(meta_obj, Mapping):
        raise SystemExit(f"Invalid {label} manifest format: {manifest_path}")

    raw_cov = meta_obj.get("coverage")
    if isinstance(raw_cov, bool) or not isinstance(raw_cov, (int, float, str)):
        raise SystemExit(f"Invalid {label} coverage in manifest: {manifest_path}")
    try:
        cov = float(raw_cov)
    except ValueError as exc:
        raise SystemExit(f"Invalid {label} coverage in manifest: {manifest_path}") from exc
    if not math.isfinite(cov) or cov < min_coverage:
        raise SystemExit(f"{label} coverage {cov:.4f} below {min_coverage:.2f}")

    expected_sha = meta_obj.get("sha256")
    if not isinstance(expected_sha, str) or not expected_sha.strip():
        raise SystemExit(f"Missing sha256 in {label} manifest: {manifest_path}")
    actual_sha = hashlib.sha256(data_path.read_bytes()).hexdigest()
    if actual_sha != expected_sha.strip().lower():
        raise SystemExit(f"{label} manifest sha256 mismatch: {manifest_path}")
    return cov


def _parse_share_records(
    raw_items: object,
    *,
    end: date,
    source_path: Path,
) -> list[ShareCountPitRecord]:
    """주식총수 레코드 배열을 파싱하고 ``available_date <= end``로 인과 절단한다."""
    if not isinstance(raw_items, list):
        raise SystemExit(f"Invalid share_records in PIT MCap payload: {source_path}")
    records: list[ShareCountPitRecord] = []
    for item in raw_items:
        if not isinstance(item, Mapping):
            continue
        try:
            rec = ShareCountPitRecord.from_dict(item)
        except (KeyError, TypeError, ValueError) as exc:
            raise SystemExit(f"Invalid share record in PIT MCap payload: {source_path}") from exc
        if rec.available_date <= end:
            records.append(rec)
    return records


def _parse_positive_unadjusted_px(px_raw: object) -> float | None:
    """무수정 종가 값을 유한 양수 실수로 변환하며 유효하지 않으면 ``None``을 반환한다."""
    if isinstance(px_raw, bool) or not isinstance(px_raw, (int, float, str)):
        return None
    try:
        px = float(px_raw)
    except ValueError:
        return None
    return px if math.isfinite(px) and px > 0.0 else None


def _parse_unadjusted_closes(
    raw_closes: object,
    *,
    end: date,
    source_path: Path,
) -> dict[str, dict[date, float]]:
    """종목별 무수정 종가 맵을 ``day <= end`` 및 유한 양수 가격으로 필터링해 파싱한다."""
    if not isinstance(raw_closes, Mapping):
        raise SystemExit(f"Missing unadjusted_closes in PIT MCap payload: {source_path}")
    unadjusted_closes: dict[str, dict[date, float]] = {}
    for code_raw, day_map in raw_closes.items():
        code = str(code_raw).strip()
        if not code or not isinstance(day_map, Mapping):
            continue
        parsed_days: dict[date, float] = {}
        for day_str, px_raw in day_map.items():
            try:
                day = date.fromisoformat(str(day_str))
            except ValueError as exc:
                raise SystemExit(
                    f"Invalid date in PIT MCap unadjusted_closes: {day_str!r}"
                ) from exc
            if day > end:
                continue
            px = _parse_positive_unadjusted_px(px_raw)
            if px is not None:
                parsed_days[day] = px
        if parsed_days:
            unadjusted_closes[code] = parsed_days
    return unadjusted_closes


def _load_pit_mcap_payload(
    pit_mcap_path: Path,
    *,
    end: date,
) -> tuple[list[ShareCountPitRecord], dict[str, dict[date, float]]]:
    """``pit_mcap`` JSON을 1회 파싱해 주식총수 레코드와 ``<= end`` 양수 원주가를 적재한다."""
    try:
        payload = json.loads(pit_mcap_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Invalid PIT MCap JSON: {pit_mcap_path}") from exc
    if not isinstance(payload, Mapping):
        raise SystemExit(f"Invalid PIT MCap payload format: {pit_mcap_path}")

    raw_items = (
        payload["share_records"] if "share_records" in payload else payload.get("records", [])
    )
    share_records = _parse_share_records(raw_items, end=end, source_path=pit_mcap_path)
    unadjusted_closes = _parse_unadjusted_closes(
        payload.get("unadjusted_closes"), end=end, source_path=pit_mcap_path
    )
    return share_records, unadjusted_closes


def _build_active_codes_by_day(
    stock_prices: Mapping[str, pd.DataFrame],
    rebalance_days: Sequence[date],
) -> dict[date, set[str]]:
    """리밸런싱 기준일별 유효 OHLCV 및 양수 종가를 가진 활성 보통주 집합을 추출한다."""
    rebal_set = set(rebalance_days)
    active: dict[date, set[str]] = {day: set() for day in rebal_set}
    for code, frame in stock_prices.items():
        if frame.empty or not {"open", "close", "volume"} <= set(frame.columns):
            continue
        closes = pd.to_numeric(frame["close"], errors="coerce").astype(float)
        for ts, val in zip(frame.index, closes.to_numpy(dtype=float), strict=True):
            obs_day = pd.Timestamp(ts).date()
            px = float(val)
            if obs_day in rebal_set and math.isfinite(px) and px > 0.0:
                active[obs_day].add(code)
    return active


def _prepare_dataset(
    args: argparse.Namespace,
    *,
    start: date,
    end: date,
    cfg: H006Config,
) -> _PreparedRunData:
    """데이터 적재·QMJ/MCap/수급 커버리지 검사·패널 및 레짐 구성을 수행한다."""
    qmj_path = Path(args.dart_qmj)
    qmj_cov = _check_manifest_coverage(
        qmj_path,
        Path(args.qmj_manifest) if args.qmj_manifest is not None else None,
        label="DART QMJ",
        min_coverage=MIN_QMJ_COVERAGE,
    )
    mcap_path = Path(args.pit_mcap)
    # 2,400+ 전 종목 분모의 panels.mcap_coverage 대신 PIT MCap 매니페스트 커버리지를 검증한다.
    mcap_cov = _check_manifest_coverage(
        mcap_path,
        Path(args.mcap_manifest) if args.mcap_manifest is not None else None,
        label="PIT MCap",
        min_coverage=MIN_MCAP_COVERAGE,
    )

    sweep_path = Path(args.etf_data) / f"{cfg.idle_sweep_etf}.pkl"
    market_path = Path(args.market_file)
    stock_dir = Path(args.stock_data)
    if not sweep_path.exists():
        raise SystemExit(f"Missing idle sweep ETF pickle: {sweep_path}")
    if not market_path.exists():
        raise SystemExit(f"Missing benchmark market pickle: {market_path}")
    if not stock_dir.is_dir():
        raise SystemExit(f"Missing stock data directory: {stock_dir}")

    share_records, unadjusted_closes = _load_pit_mcap_payload(mcap_path, end=end)
    etf_prices = {cfg.idle_sweep_etf: _load_causal_pickle_frame(sweep_path, end)}
    market_df = _load_causal_pickle_frame(market_path, end)
    stock_prices = _load_common_stock_prices(stock_dir, end)
    try:
        qmj_records = load_qmj_pit_records(qmj_path, end=end)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SystemExit(f"Invalid DART QMJ payload: {qmj_path}") from exc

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

    active_codes_by_day = _build_active_codes_by_day(stock_prices, rebal_days)
    pit_snap = compute_pit_mcap_universe(
        share_records,
        unadjusted_closes,
        rebal_days,
        top_n=cfg.pit_mcap_top_n,
        valid_codes=frozenset(stock_prices),
        active_codes_by_day=active_codes_by_day,
    )
    unique_codes = sorted({c for members in pit_snap.top_n_universe.values() for c in members})
    flow_start = start - timedelta(days=FLOW_LOOKBACK_CALENDAR_DAYS)
    flows: dict[str, pd.DataFrame] = {}
    for code in unique_codes:
        sliced = load_flow_cache_slice(code, flow_start, end, cache_dir=str(args.flow_cache))
        if sliced is not None:
            flows[code] = sliced

    panels = build_h006_panels(
        prices=stock_prices,
        unadjusted_prices=unadjusted_closes,
        days=days,
        rebalance_days=rebal_days,
        qmj_records=qmj_records,
        share_records=share_records,
        flows=flows,
        pit_mcap_top_n=cfg.pit_mcap_top_n,
        min_adtv20=cfg.min_adtv20,
        max_debt_ratio=cfg.pit_max_debt_ratio,
        freshness_trading_days=cfg.filing_freshness_trading_days,
        flow_window=cfg.flow_window,
        min_flow_consistency=cfg.min_flow_consistency,
        winsor_limits=cfg.winsor_limits,
    )
    if panels.flow_coverage < MIN_FLOW_COVERAGE:
        raise SystemExit(
            f"PIT flow coverage {panels.flow_coverage:.4f} below {MIN_FLOW_COVERAGE:.2f}"
        )

    regime_scale_by_day = compute_h006_regime_scale(
        market_df,
        days,
        ma_window=cfg.regime_ma_window,
        buffer=cfg.regime_buffer,
        confirm=cfg.regime_confirm,
        min_stay=cfg.regime_min_stay,
        trend_window=cfg.regime_trend_window,
    )
    dataset = H006Dataset(
        etf_prices=etf_prices,
        stock_prices=stock_prices,
        investable_universe=panels.investable_universe,
        long_eligible_universe=panels.long_eligible_universe,
        ic_score_panel=panels.ic_score_panel,
        long_score_panel=panels.long_score_panel,
        rebalance_dates=tuple(rebal_days),
        market=market_df,
        days=days,
        regime_scale_by_day=regime_scale_by_day,
    )
    return _PreparedRunData(
        dataset=dataset,
        qmj_coverage=qmj_cov,
        mcap_coverage=mcap_cov,
        flow_coverage=panels.flow_coverage,
    )


def _json_safe(value: object) -> object:
    """비유한 실수(NaN/Inf)를 ``None``으로 치환해 엄격한 JSON 직렬화를 보장한다."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _fmt_num(val: object, decimals: int = _ROUND_DECIMALS) -> str:
    """유한 숫자를 지정 소수점 문자열로 포맷하고 비수치/None은 N/A를 반환한다."""
    if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val)):
        return f"{float(val):.{decimals}f}"
    return "N/A"


def _render_markdown_report(
    report: H006Report,
    prepared: _PreparedRunData,
    *,
    start: date,
    end: date,
) -> str:
    """H-006 검증 결과 Markdown 요약 리포트를 생성한다."""
    pl = report.placebo_metrics
    attr = report.residual_attribution
    ho = report.holdout_summary
    unscaled = report.unscaled_summary

    lines = [
        f"# H-006 검증 리포트 ({start.isoformat()} ~ {end.isoformat()})",
        "",
        f"- Hypothesis ID: `{report.hypothesis_id}`",
        f"- Executor Mode: `{report.executor_mode.value}`",
        f"- Allow OOS: `{report.allow_oos}`",
        f"- DART QMJ Coverage: `{_fmt_num(prepared.qmj_coverage)}`",
        f"- PIT MCap Coverage: `{_fmt_num(prepared.mcap_coverage)}`",
        f"- PIT Flow Coverage: `{prepared.flow_coverage:.4f}`",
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
        f"| H60 Rank IC (IC Pool) | {report.h60_ic:.4f} (t={report.h60_hac_t_stat:.2f}, "
        f"passed={report.h60_ic_passed}) |",
        f"| Long Eligible H60 IC (Aux) | {report.long_h60_ic:.4f} "
        f"(t={report.long_h60_hac_t_stat:.2f}) |",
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
            "## 보조 비교 (unscaled_100pct · 102110 Buy&Hold)",
            "",
            "| Arm | Net Return (%) | CAGR (%) | Sharpe | MDD (%) | Total Trades |",
            "|---|---|---|---|---|---|",
            f"| H-006 (Vol-Target 10%) | {report.summary.net_return_pct:.2f} | "
            f"{report.summary.cagr_pct:.2f} | {report.summary.sharpe_ratio:.2f} | "
            f"{report.summary.max_drawdown_pct:.2f} | {report.summary.total_trades} |",
            f"| unscaled_100pct | {unscaled.net_return_pct:.2f} | {unscaled.cagr_pct:.2f} | "
            f"{unscaled.sharpe_ratio:.2f} | {unscaled.max_drawdown_pct:.2f} | "
            f"{unscaled.total_trades} |",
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
    """IS 봉인 가드와 QMJ/MCap/수급 커버리지 중단 규칙을 강제한 H-006 검증 엔트리포인트."""
    args = _parse_args(argv)
    try:
        start = date.fromisoformat(args.start)
        end = date.fromisoformat(args.end)
    except ValueError as exc:
        raise SystemExit(f"Invalid ISO date argument: {exc}") from exc
    if start > end:
        raise SystemExit("start must be <= end")
    if end >= OOS_CUTOFF and not args.allow_oos:
        raise SystemExit("OOS evaluation blocked without --allow-oos")

    cfg = H006Config()
    prepared = _prepare_dataset(args, start=start, end=end, cfg=cfg)
    report = evaluate_h006(
        prepared.dataset,
        ledger_path=Path(args.ledger),
        config=cfg,
        allow_oos=bool(args.allow_oos),
    )

    json_payload: dict[str, object] = {
        **report.to_dict(),
        "qmj_coverage": round(prepared.qmj_coverage, _COVERAGE_DECIMALS),
        "mcap_coverage": round(prepared.mcap_coverage, _COVERAGE_DECIMALS),
        "flow_coverage": round(prepared.flow_coverage, _COVERAGE_DECIMALS),
        "start": start.isoformat(),
        "end": end.isoformat(),
    }
    json_out = Path(args.json_out)
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(
        json.dumps(_json_safe(json_payload), indent=2, ensure_ascii=False, allow_nan=False),
        encoding="utf-8",
    )

    md_out = Path(args.out)
    md_out.parent.mkdir(parents=True, exist_ok=True)
    md_out.write_text(
        _render_markdown_report(
            report,
            prepared,
            start=start,
            end=end,
        ),
        encoding="utf-8",
    )

    summary_line = {
        "hypothesis_id": report.hypothesis_id,
        "executor_mode": report.executor_mode.value,
        "qmj_coverage": round(prepared.qmj_coverage, _ROUND_DECIMALS),
        "mcap_coverage": round(prepared.mcap_coverage, _ROUND_DECIMALS),
        "flow_coverage": round(prepared.flow_coverage, _ROUND_DECIMALS),
        "stage1_passed": report.stage1_passed,
        "stage2_passed": report.stage2_passed,
        "n_trials": report.n_trials,
        "sharpe_ratio": round(report.summary.sharpe_ratio, _ROUND_DECIMALS),
        "dsr": round(report.dsr, _ROUND_DECIMALS),
    }
    sys.stdout.write(
        json.dumps(_json_safe(summary_line), ensure_ascii=False, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    main()
