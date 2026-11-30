"""IS 전용 Hybrid Strategy v3 3-way 비교·검증 CLI.

OOS 구간(``2024-01-01`` 이후)은 ``--allow-oos`` 없이는 ``SystemExit``으로 차단한다.
코어 ETF(``069500/143850/152380/132030`` + ``130730/138230``)와 주식 캐시를 물리적으로
분리 적재(주식 캐시 내 ETF 혼입 즉시 거부)하고, ``Static Core / Defended Core / Hybrid Unified``
3개 암을 동일 자본·동일 기간·전역 시행 횟수로 평가해 Markdown·JSON·실험 원장을 출력한다.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

import pandas as pd

from scripts.compare_kmomentum_s003 import trading_days
from scripts.run_edge_discovery import apply_pit_universe_filter, load_pit_records
from src.backtest.hybrid_portfolio import HybridBacktestConfig
from src.collector.investor_flow import PitFundamentalRecord, load_or_flow_cache
from src.collector.pit_universe_db import build_liquidity_pit_universe
from src.portfolio.hybrid_core import CORE_RISK_ETFS, REGIME_ETF, SAFE_HAVEN_ETFS, HybridCoreConfig
from src.regime.state_machine import RegimePhase, scan_regimes
from src.research.hybrid_validation import (
    HybridArmReport,
    HybridSuiteReport,
    evaluate_hybrid_suite,
)
from src.research.validation_v2 import LONG_SAMPLE_YEARS, TRADING_DAYS_PER_YEAR
from src.rule_engine.factor_library import (
    DEFAULT_MAX_DEBT_RATIO,
    build_composite_panel,
    cross_sectional_zscore,
    panel_flow_persistence_20,
    panel_low_vol_60,
    panel_pit_quality,
)

OOS_CUTOFF = date(2024, 1, 1)
FRESH_HOLDOUT_START = date(2026, 12, 1)
DEFAULT_LEDGER = "docs/research/experiment_ledger.jsonl"
DEFAULT_CAPITAL = 50_000_000
DEFAULT_SATELLITE_MAX_WEIGHT = 0.30
ETF_CONTAMINATION_BLOCKLIST: frozenset[str] = frozenset(
    (*CORE_RISK_ETFS, *SAFE_HAVEN_ETFS, REGIME_ETF)
)


@dataclass(frozen=True, slots=True)
class _ModalitiesContext:
    """새틀라이트 유니버스·스코어 패널·미검증 모달리티 메타데이터 묶음."""

    stock_universe: dict[date, list[str]]
    satellite_panel: pd.DataFrame
    pit_records_count: int
    flow_tickers_count: int
    conditional_not_tested: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _WindowMeta:
    """평가 구간 길이·장기 표본·홀드아웃 충족 메타데이터."""

    years_covered: float
    long_history_ok: bool
    fresh_holdout_ok: bool


def _parse_args() -> argparse.Namespace:
    """CLI 인자를 파싱한다."""
    parser = argparse.ArgumentParser(
        description="IS-guarded Hybrid Strategy v3 3-way evaluation runner"
    )
    parser.add_argument("--etf-data", required=True, help="코어/안전자산 ETF pkl 캐시 디렉터리")
    parser.add_argument("--stock-data", required=True, help="ETF 제외 주식 pkl 캐시 디렉터리")
    parser.add_argument("--market-file", required=True, help="레짐/벤치마크용 시장 지수 pkl 파일")
    parser.add_argument("--start", default="2016-01-01", help="평가 시작일 (YYYY-MM-DD)")
    parser.add_argument("--end", default="2023-12-31", help="평가 종료일 (YYYY-MM-DD)")
    parser.add_argument("--allow-oos", action="store_true", help="OOS(2024-01-01 이후) 실행 허용")
    parser.add_argument("--capital", type=int, default=DEFAULT_CAPITAL, help="초기 자본(KRW)")
    parser.add_argument(
        "--satellite-max-weight",
        type=float,
        default=DEFAULT_SATELLITE_MAX_WEIGHT,
        help="새틀라이트 최대 비중(0.0~1.0)",
    )
    parser.add_argument(
        "--satellite-factor",
        choices=("low_vol_60", "composite"),
        default="low_vol_60",
        help="새틀라이트 횡단면 스코어 팩터",
    )
    parser.add_argument("--pit-file", default=None, help="DART PIT 재무 JSON 파일 경로")
    parser.add_argument(
        "--pit-max-debt-ratio",
        type=float,
        default=DEFAULT_MAX_DEBT_RATIO,
        help="PIT 부정적 스크리닝 최대 부채비율(%%)",
    )
    parser.add_argument("--flow-cache", default=None, help="수급 pkl 캐시 디렉터리")
    parser.add_argument("--out", required=True, help="Markdown 보고서 출력 경로")
    parser.add_argument("--json-out", required=True, help="JSON 요약 출력 경로")
    parser.add_argument("--ledger", default=DEFAULT_LEDGER, help="실험 원장 JSONL 경로")
    return parser.parse_args()


def _enforce_is_guard(start_str: str, end_str: str, *, allow_oos: bool) -> tuple[date, date]:
    """요청 기간을 파싱하고 ``--allow-oos`` 미지정 시 OOS 구간을 즉시 차단한다."""
    start = date.fromisoformat(start_str)
    end = date.fromisoformat(end_str)
    if start > end:
        raise SystemExit(f"invalid date range: start ({start}) > end ({end})")
    if not allow_oos and end >= OOS_CUTOFF:
        raise SystemExit("OOS evaluation blocked without --allow-oos")
    return start, end


def _normalize_ohlcv_index(frame: pd.DataFrame) -> pd.DataFrame:
    """OHLCV DataFrame 인덱스를 정렬된 tz-naive 자정 기준 DatetimeIndex로 정규화한다."""
    idx = pd.to_datetime(frame.index, errors="coerce")
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Seoul").tz_localize(None)
    valid_mask = ~idx.isna()
    if not bool(valid_mask.any()):
        return frame.iloc[0:0].copy()
    normalized = frame.iloc[valid_mask].copy()
    normalized.index = pd.DatetimeIndex(idx[valid_mask])
    if not normalized.index.is_monotonic_increasing:
        normalized = normalized.sort_index(kind="mergesort")
    normalized.index = pd.DatetimeIndex(normalized.index).normalize()
    if normalized.index.has_duplicates:
        normalized = normalized.loc[~normalized.index.duplicated(keep="last")]
    return normalized


def _load_raw_ohlcv_cache(
    cache_dir: str,
    tickers: Sequence[str] | None,
) -> dict[str, pd.DataFrame]:
    """거래정지(open<=0·close<=0) 봉을 보존한 채 로컬 pkl OHLCV 캐시를 적재한다."""
    ticker_filter = set(tickers) if tickers is not None else None
    prices: dict[str, pd.DataFrame] = {}
    for path in sorted(Path(cache_dir).glob("*.pkl")):
        code = path.stem
        if ticker_filter is not None and code not in ticker_filter:
            continue
        raw = pd.read_pickle(path)
        if not isinstance(raw, pd.DataFrame) or raw.empty:
            continue
        normalized = _normalize_ohlcv_index(raw)
        if not normalized.empty:
            prices[code] = normalized
    return prices


def _load_etf_and_stock_caches(
    etf_dir: str,
    stock_dir: str,
) -> tuple[dict[str, pd.DataFrame], dict[str, pd.DataFrame]]:
    """코어 ETF 캐시와 ETF 혼입이 없는 주식 캐시를 분리 적재한다."""
    required_etfs = [*CORE_RISK_ETFS, *SAFE_HAVEN_ETFS]
    etf_prices = _load_raw_ohlcv_cache(etf_dir, required_etfs)
    missing_etfs = [code for code in required_etfs if code not in etf_prices]
    if missing_etfs:
        raise ValueError(f"missing required ETF cache files: {missing_etfs}")

    disk_stems = {path.stem for path in Path(stock_dir).glob("*.pkl")}
    contaminated_disk = sorted(ETF_CONTAMINATION_BLOCKLIST & disk_stems)
    if contaminated_disk:
        raise ValueError(f"ETF tickers found in stock cache: {contaminated_disk}")

    stock_prices = _load_raw_ohlcv_cache(stock_dir, None)
    contaminated_loaded = sorted(ETF_CONTAMINATION_BLOCKLIST & set(stock_prices))
    if contaminated_loaded:
        raise ValueError(f"ETF tickers found in stock cache: {contaminated_loaded}")
    if not stock_prices:
        raise SystemExit("no stock data loaded from --stock-data")

    return etf_prices, stock_prices


def _load_market_frame(market_file: str) -> pd.DataFrame:
    """시장 지수(102110) pkl 파일을 적재해 tz-naive 정렬 인덱스로 정규화한다."""
    market = pd.read_pickle(market_file)
    if not isinstance(market, pd.DataFrame) or market.empty:
        raise SystemExit("market file is empty or invalid")
    normalized = _normalize_ohlcv_index(market)
    if normalized.empty:
        raise SystemExit("market file is empty or invalid")
    return normalized


def _load_flows(
    codes: Sequence[str],
    start: date,
    end: date,
    cache_dir: str | None,
) -> dict[str, pd.DataFrame]:
    """로컬 수급 pkl 캐시만 적재한다(외부 KRX/pykrx 스크래핑 금지)."""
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


def _build_regime_exposure(
    market: pd.DataFrame,
    days: Sequence[date],
) -> dict[date, float]:
    """BEARISH 국면에서만 위성 노출을 0.0으로 차단하고 나머지는 1.0을 반환한다."""
    states = scan_regimes(market, days)
    return {
        day: 0.0 if state.phase is RegimePhase.BEARISH else 1.0 for day, state in states.items()
    }


def _build_satellite_panel(
    stock_prices: Mapping[str, pd.DataFrame],
    days: Sequence[date],
    *,
    args: argparse.Namespace,
    flows: Mapping[str, pd.DataFrame],
    pit_records: Sequence[PitFundamentalRecord],
) -> pd.DataFrame:
    """선택된 팩터 전략과 가용 모달리티로 위성 횡단면 스코어 패널을 생성한다."""
    low_vol_panel = panel_low_vol_60(stock_prices, days)
    if args.satellite_factor == "low_vol_60":
        return cross_sectional_zscore(low_vol_panel)

    components: dict[str, pd.DataFrame] = {"low_vol_60": low_vol_panel}
    if flows:
        components["flow_persistence_20"] = panel_flow_persistence_20(stock_prices, days, flows)
    if pit_records:
        components["pit_quality"] = panel_pit_quality(
            stock_prices, days, pit_records, max_debt_ratio=args.pit_max_debt_ratio
        )
    weight = 1.0 / len(components)
    weights = dict.fromkeys(components, weight)
    return build_composite_panel(components, weights, min_factors=1)


def _prepare_universe_and_modalities(
    stock_prices: Mapping[str, pd.DataFrame],
    days: Sequence[date],
    *,
    start: date,
    end: date,
    args: argparse.Namespace,
) -> _ModalitiesContext:
    """거래대금 기반 PIT 근사 유니버스·선택 모달리티·위성 패널을 구성한다."""
    stock_universe = build_liquidity_pit_universe(stock_prices, days)
    conditional_not_tested: list[str] = []

    pit_records: list[PitFundamentalRecord] = []
    if args.pit_file is not None:
        try:
            pit_records = load_pit_records(args.pit_file)
        except (OSError, ValueError, KeyError) as exc:
            raise SystemExit(f"invalid --pit-file: {exc}") from exc
        if pit_records:
            stock_universe = apply_pit_universe_filter(
                stock_universe, pit_records, max_debt_ratio=args.pit_max_debt_ratio
            )
        else:
            conditional_not_tested.append("pit_quality:skipped_no_data")
    else:
        conditional_not_tested.append("pit_quality:skipped_no_data")

    flows = _load_flows(sorted(stock_prices), start, end, args.flow_cache)
    if not flows:
        conditional_not_tested.append("flow_persistence_20:skipped_no_data")

    satellite_panel = _build_satellite_panel(
        stock_prices,
        days,
        args=args,
        flows=flows,
        pit_records=pit_records,
    )
    return _ModalitiesContext(
        stock_universe=stock_universe,
        satellite_panel=satellite_panel,
        pit_records_count=len(pit_records),
        flow_tickers_count=len(flows),
        conditional_not_tested=tuple(conditional_not_tested),
    )


def _arm_payload(report: HybridArmReport) -> dict[str, object]:
    """단일 암 리포트를 JSON 직렬화 가능한 딕셔너리로 변환한다."""
    return {
        "name": report.name,
        "executor_mode": report.executor_mode.value,
        "stage1_passed": report.stage1_passed,
        "stage2_passed": report.stage2_passed,
        "dsr": report.dsr,
        "measured_failures": list(report.measured_failures),
        "not_tested": list(report.not_tested),
        "summary": report.output.summary.to_dict(),
        "diagnostics": dict(report.output.diagnostics),
        "cost_2x_summary": report.cost_2x_output.summary.to_dict(),
        "jitter_net_returns_pct": [out.summary.net_return_pct for out in report.jitter_outputs],
        "block_wfo": asdict(report.block_wfo),
        "attribution": dict(report.attribution),
    }


def _suite_payload(
    report: HybridSuiteReport,
    *,
    args: argparse.Namespace,
    modalities: _ModalitiesContext,
    meta: _WindowMeta,
) -> dict[str, object]:
    """3-way 하이브리드 검증 결과를 전체 JSON 페이로드로 조립한다."""
    return {
        "config": {
            "start": args.start,
            "end": args.end,
            "oos_cutoff": OOS_CUTOFF.isoformat(),
            "allow_oos": bool(args.allow_oos),
            "capital": args.capital,
            "satellite_max_weight": args.satellite_max_weight,
            "satellite_factor": args.satellite_factor,
            "universe_method": "adtv20_liquidity_proxy",
            "pit_file": args.pit_file,
            "pit_records": modalities.pit_records_count,
            "flow_cache": args.flow_cache,
            "flow_tickers": modalities.flow_tickers_count,
            "ledger": args.ledger,
            "years_covered": meta.years_covered,
            "long_history_ok": meta.long_history_ok,
            "fresh_holdout_ok": meta.fresh_holdout_ok,
        },
        "executor_mode": report.hybrid_unified.executor_mode.value,
        "n_trials": report.n_trials,
        "static_core": _arm_payload(report.static_core),
        "defended_core": _arm_payload(report.defended_core),
        "hybrid_unified": _arm_payload(report.hybrid_unified),
        "deltas": {
            "defense_sharpe_delta": report.defense_sharpe_delta,
            "defense_mdd_delta": report.defense_mdd_delta,
            "satellite_sharpe_delta": report.satellite_sharpe_delta,
            "satellite_mdd_delta": report.satellite_mdd_delta,
        },
        "not_tested": list(report.hybrid_unified.not_tested),
    }


def _write_markdown(
    out_path: Path,
    report: HybridSuiteReport,
    *,
    args: argparse.Namespace,
    years_covered: float,
) -> None:
    """3-way 비교 결과·증분 기여·게이트 분리 판정을 Markdown 파일로 기록한다."""
    mode_tag = "OOS Allowed" if args.allow_oos else "IS"
    lines = [
        f"# Hybrid Strategy v3 Evaluation ({mode_tag})",
        "",
        f"- Window: {args.start}..{args.end} ({years_covered:.2f}y)",
        f"- OOS cutoff: {OOS_CUTOFF.isoformat()}",
        f"- Executor mode: {report.hybrid_unified.executor_mode.value}",
        f"- Capital: {args.capital:,} KRW",
        f"- Satellite max weight: {args.satellite_max_weight:.2f}",
        f"- Satellite factor: {args.satellite_factor}",
        "- Universe method: ADTV20 liquidity proxy (market-cap PIT unavailable)",
        f"- Global trials (n_trials): {report.n_trials}",
        "",
        "## 3-Way Arm Comparison",
        "",
        (
            "| arm | Net% | CAGR% | Sharpe | MDD% | Trades | Price>Slot Skips "
            "| Cost2x Net% | WFO Pos | DSR | Stage1 | Stage2 |"
        ),
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for arm in (report.static_core, report.defended_core, report.hybrid_unified):
        s = arm.output.summary
        skips = arm.output.diagnostics.get("price_exceeds_slot_skips", 0)
        c2x = arm.cost_2x_output.summary.net_return_pct
        lines.append(
            f"| {arm.name} | {s.net_return_pct:.2f} | {s.cagr_pct:.2f} | "
            f"{s.sharpe_ratio:.3f} | {s.max_drawdown_pct:.2f} | {s.total_trades} | "
            f"{skips} | {c2x:.2f} | {arm.block_wfo.positive_ratio:.3f} | "
            f"{arm.dsr:.4f} | {'PASS' if arm.stage1_passed else 'FAIL'} | "
            f"{'PASS' if arm.stage2_passed else 'FAIL'} |"
        )
    lines.extend(
        [
            "",
            "## Incremental Contributions",
            "",
            "| layer | Sharpe Delta | MDD% Delta |",
            "|---|---|---|",
            (
                f"| Defense (defended - static) | {report.defense_sharpe_delta:+.4f} | "
                f"{report.defense_mdd_delta:+.2f} |"
            ),
            (
                f"| Satellite (hybrid - defended) | {report.satellite_sharpe_delta:+.4f} | "
                f"{report.satellite_mdd_delta:+.2f} |"
            ),
            "",
            "## Gate Failures & Not Tested",
            "",
        ]
    )
    for arm in (report.static_core, report.defended_core, report.hybrid_unified):
        measured = ", ".join(arm.measured_failures) or "-"
        not_tested = ", ".join(arm.not_tested) or "-"
        lines.append(f"- {arm.name}: measured_failures=[{measured}], not_tested=[{not_tested}]")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_stdout_summary(report: HybridSuiteReport, *, capital: int) -> None:
    """간결한 ASCII/한글 3-way 비교 요약을 표준출력으로 내보낸다."""
    sys.stdout.write(
        f"[Hybrid v3] capital={capital:,} KRW, "
        f"executor={report.hybrid_unified.executor_mode.value}, n_trials={report.n_trials}\n"
    )
    for arm in (report.static_core, report.defended_core, report.hybrid_unified):
        s = arm.output.summary
        sys.stdout.write(
            f"  {arm.name}: ret={s.net_return_pct:.2f}%, sharpe={s.sharpe_ratio:.3f}, "
            f"mdd={s.max_drawdown_pct:.2f}%, trades={s.total_trades}, "
            f"stage1={'PASS' if arm.stage1_passed else 'FAIL'}, "
            f"stage2={'PASS' if arm.stage2_passed else 'FAIL'}\n"
        )
    sys.stdout.write(
        f"  deltas: defense_sharpe={report.defense_sharpe_delta:+.3f}, "
        f"satellite_sharpe={report.satellite_sharpe_delta:+.3f}\n"
    )


def main() -> None:
    """IS 가드가 적용된 Hybrid Strategy v3 3-way 평가 파이프라인을 실행한다."""
    args = _parse_args()
    start, end = _enforce_is_guard(args.start, args.end, allow_oos=args.allow_oos)

    etf_prices, stock_prices = _load_etf_and_stock_caches(args.etf_data, args.stock_data)
    market = _load_market_frame(args.market_file)

    all_days = sorted({*trading_days(etf_prices), *trading_days(stock_prices)})
    days = [day for day in all_days if start <= day <= end]
    if not days:
        raise SystemExit("no trading days in the requested window")

    modalities = _prepare_universe_and_modalities(
        stock_prices,
        days,
        start=start,
        end=end,
        args=args,
    )
    regime_exposure = _build_regime_exposure(market, days)
    years_covered = len(days) / TRADING_DAYS_PER_YEAR
    long_history_ok = years_covered >= LONG_SAMPLE_YEARS
    fresh_holdout_ok = bool(args.allow_oos and end >= FRESH_HOLDOUT_START)

    cfg = HybridBacktestConfig(
        capital=args.capital,
        satellite_max_weight=args.satellite_max_weight,
        core_config=HybridCoreConfig(max_satellite_weight=args.satellite_max_weight),
    )
    report = evaluate_hybrid_suite(
        etf_prices,
        stock_prices,
        modalities.stock_universe,
        modalities.satellite_panel,
        market,
        days,
        config=cfg,
        regime_exposure=regime_exposure,
        ledger_path=Path(args.ledger),
        years_covered=years_covered,
        long_history_ok=long_history_ok,
        fresh_holdout_ok=fresh_holdout_ok,
        conditional_not_tested=modalities.conditional_not_tested,
    )

    meta = _WindowMeta(
        years_covered=years_covered,
        long_history_ok=long_history_ok,
        fresh_holdout_ok=fresh_holdout_ok,
    )
    payload = _suite_payload(
        report,
        args=args,
        modalities=modalities,
        meta=meta,
    )
    _write_markdown(Path(args.out), report, args=args, years_covered=years_covered)
    json_path = Path(args.json_out)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(payload, indent=1, ensure_ascii=False, default=str) + "\n",
        encoding="utf-8",
    )
    _write_stdout_summary(report, capital=args.capital)


if __name__ == "__main__":
    main()
