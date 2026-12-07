"""IS 가드·무결성 중단 규칙이 적용된 H-009 PIT 시총 Top-150 CAPM 잔차 모멘텀 CLI 실행기."""

from __future__ import annotations

import argparse
import json
import math
import sys
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd

from src.backtest.summary import BacktestSummary
from src.collector.dart_qmj_pit import compute_pit_mcap_universe, load_share_count_records
from src.collector.investor_flow import normalize_datetime_frame_index
from src.research.h009_validation import H009Config, H009Dataset, H009Report, evaluate_h009

OOS_CUTOFF = date(2024, 1, 1)
DEFAULT_LEDGER_PATH = Path("docs/research/experiment_ledger.jsonl")
_ROUND_DECIMALS = 4
_MIN_ETF_WARMUP_BARS = 253
_MIN_STOCK_COVERAGE = 0.80
_STAGE1_GATE_ORDER: tuple[str, ...] = (
    "stage1:ic",
    "stage1:risk_adjusted",
    "stage1:cost_2x",
    "stage1:param_jitters",
    "stage1:placebo",
    "stage1:residual_alpha",
    "stage1:block_wfo",
)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """CLI 인자를 파싱한다."""
    parser = argparse.ArgumentParser(
        description="H-009 PIT_MCap Top-150 residual momentum + 114800 regime hedge validator"
    )
    parser.add_argument("--stock-data", type=Path, required=True)
    parser.add_argument("--pit-mcap-file", type=Path, required=True)
    parser.add_argument("--etf-data", type=Path, required=True)
    parser.add_argument("--inverse-file", type=Path, required=True)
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
    norm = normalize_datetime_frame_index(raw)
    return norm.loc[norm.index <= pd.Timestamp(end)]


def _pick_column(columns: pd.Index, lower: str, upper: str) -> str | None:
    """소문자 또는 TitleCase OHLCV 컬럼명을 찾는다."""
    if lower in columns:
        return lower
    if upper in columns:
        return upper
    return None


def _validate_etf_frame(
    code: str, frame: pd.DataFrame, days: Sequence[date], min_warmup: int
) -> None:
    """ETF의 예열 바 수와 전 평가일 시가/종가 양수·유한 무결성을 검증한다."""
    if frame.empty:
        raise SystemExit(f"H-009 data integrity failed: ETF {code} frame is empty")
    norm = normalize_datetime_frame_index(frame)
    c_col = _pick_column(norm.columns, "close", "Close")
    o_col = _pick_column(norm.columns, "open", "Open")
    if c_col is None or o_col is None:
        raise SystemExit(f"H-009 data integrity failed: ETF {code} missing open/close column")

    closes = pd.to_numeric(norm[c_col], errors="coerce")
    opens = pd.to_numeric(norm[o_col], errors="coerce")
    warm = closes.loc[norm.index <= pd.Timestamp(days[0])].to_numpy(dtype=float)
    warm_cnt = int((np.isfinite(warm) & (warm > 0.0)).sum())
    if warm_cnt < min_warmup:
        raise SystemExit(
            f"H-009 data integrity failed: ETF {code} warmup bars {warm_cnt} < {min_warmup}"
        )

    dates_list = [pd.Timestamp(ts).date() for ts in norm.index]
    open_by_day = dict(zip(dates_list, opens.to_numpy(dtype=float), strict=True))
    close_by_day = dict(zip(dates_list, closes.to_numpy(dtype=float), strict=True))
    for day in days:
        o_val = open_by_day.get(day)
        c_val = close_by_day.get(day)
        if (
            o_val is None
            or c_val is None
            or not math.isfinite(o_val)
            or not math.isfinite(c_val)
            or o_val <= 0.0
            or c_val <= 0.0
        ):
            raise SystemExit(
                f"H-009 data integrity failed: ETF {code} invalid/missing bar on {day.isoformat()}"
            )


def _load_unadjusted_closes(path: Path, end: date) -> dict[str, dict[date, float]]:
    """PIT JSON의 무수정 종가 맵을 적재하며 ``<= end`` 인과 절단 및 유효성 필터를 적용한다."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    raw = payload.get("unadjusted_closes") if isinstance(payload, dict) else None
    if not isinstance(raw, dict) or not raw:
        raise SystemExit("H-009 data integrity failed: PIT file missing unadjusted_closes")
    result: dict[str, dict[date, float]] = {}
    for code, day_map in raw.items():
        if not isinstance(day_map, Mapping):
            continue
        parsed: dict[date, float] = {}
        for key, val in day_map.items():
            if val is None or isinstance(val, bool):
                continue
            day = date.fromisoformat(str(key))
            if day > end:
                continue
            try:
                px = float(val)
            except (TypeError, ValueError):
                continue
            if math.isfinite(px) and px > 0.0:
                parsed[day] = px
        result[str(code)] = parsed
    return result


def _has_valid_eval_bar(frame: pd.DataFrame, days: Sequence[date]) -> bool:
    """프레임이 평가 구간에 유효 양수 종가를 1개 이상 가지는지 판정한다."""
    if frame.empty:
        return False
    c_col = _pick_column(frame.columns, "close", "Close")
    if c_col is None:
        return False
    closes = pd.to_numeric(frame[c_col], errors="coerce")
    mask = (frame.index >= pd.Timestamp(days[0])) & (frame.index <= pd.Timestamp(days[-1]))
    vals = closes.loc[mask].to_numpy(dtype=float)
    return bool((np.isfinite(vals) & (vals > 0.0)).any())


def _build_pit_universe_by_day(
    pit_path: Path,
    days: Sequence[date],
    end: date,
    cfg: H009Config,
) -> tuple[dict[date, list[str]], list[str]]:
    """PIT 시총 스냅샷 커버리지를 검증하고 평가일별 ``<= day`` 인과 이월 유니버스를 생성한다."""
    share_records = load_share_count_records(pit_path, end=end)
    unadj = _load_unadjusted_closes(pit_path, end)
    pit_dates = sorted({day for day_map in unadj.values() for day in day_map if day <= end})
    if not pit_dates:
        raise SystemExit("H-009 data integrity failed: no PIT dates on or before end")

    snapshot = compute_pit_mcap_universe(share_records, unadj, pit_dates, top_n=cfg.top_n_mcap)
    if snapshot.coverage < _MIN_STOCK_COVERAGE:
        raise SystemExit(
            f"H-009 data integrity failed: PIT snapshot coverage "
            f"{snapshot.coverage:.4f} < {_MIN_STOCK_COVERAGE:.2f}"
        )

    valid_pit_dates = sorted(day for day, members in snapshot.top_n_universe.items() if members)
    universe_by_day: dict[date, list[str]] = {}
    for day in days:
        pos = bisect_right(valid_pit_dates, day) - 1
        universe_by_day[day] = (
            list(snapshot.top_n_universe[valid_pit_dates[pos]]) if pos >= 0 else []
        )

    for idx, day in enumerate(days):
        if idx % cfg.stock_rebalance_days == 0 and not universe_by_day.get(day):
            raise SystemExit(
                f"H-009 data integrity failed: empty PIT universe on rebalance day "
                f"{day.isoformat()}"
            )

    codes = sorted({code for members in universe_by_day.values() for code in members})
    if not codes:
        raise SystemExit("H-009 data integrity failed: PIT universe is empty")
    return universe_by_day, codes


def _prepare_dataset(
    args: argparse.Namespace, *, start: date, end: date, cfg: H009Config
) -> H009Dataset:
    """ETF·PIT·개별주 존재 확인, 인과 절단, 무결성(예열·커버리지 80%) 검증 후 구성한다."""
    stock_dir = Path(args.stock_data)
    etf_dir = Path(args.etf_data)
    inverse_path = Path(args.inverse_file)
    pit_path = Path(args.pit_mcap_file)
    cash_path = etf_dir / f"{cfg.cash_etf}.pkl"
    bench_path = etf_dir / f"{cfg.benchmark_etf}.pkl"
    for path in (pit_path, inverse_path, cash_path, bench_path):
        if not path.exists():
            raise SystemExit(f"H-009 data integrity failed: missing {path}")

    inverse_df = _load_causal_pickle_frame(inverse_path, end)
    cash_df = _load_causal_pickle_frame(cash_path, end)
    bench_df = _load_causal_pickle_frame(bench_path, end)
    days = sorted(
        {
            pd.Timestamp(ts).date()
            for frame in (inverse_df, cash_df, bench_df)
            for ts in frame.index
            if start <= pd.Timestamp(ts).date() <= end
        }
    )
    if not days:
        raise SystemExit("H-009 data integrity failed: no trading days in range")
    for code, frame in (
        (cfg.inverse_etf, inverse_df),
        (cfg.cash_etf, cash_df),
        (cfg.benchmark_etf, bench_df),
    ):
        _validate_etf_frame(code, frame, days, _MIN_ETF_WARMUP_BARS)

    universe_by_day, codes = _build_pit_universe_by_day(pit_path, days, end, cfg)

    stock_prices: dict[str, pd.DataFrame] = {}
    valid_cnt = 0
    for code in codes:
        path = stock_dir / f"{code}.pkl"
        if not path.exists():
            continue
        frame = _load_causal_pickle_frame(path, end)
        stock_prices[code] = frame
        if _has_valid_eval_bar(frame, days):
            valid_cnt += 1
    coverage = valid_cnt / len(codes)
    if coverage < _MIN_STOCK_COVERAGE:
        raise SystemExit(
            f"H-009 data integrity failed: PIT stock coverage "
            f"{coverage:.4f} < {_MIN_STOCK_COVERAGE:.2f}"
        )
    return H009Dataset(
        stock_prices=stock_prices,
        universe_by_day=universe_by_day,
        inverse_etf=inverse_df,
        cash_etf=cash_df,
        benchmark=bench_df,
        days=days,
    )


def _fmt_num(val: object, decimals: int = _ROUND_DECIMALS) -> str:
    """숫자 값을 지정 자릿수 문자열로 포맷하며 비수치/None은 N/A로 표기한다."""
    if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val)):
        return f"{float(val):.{decimals}f}"
    return "N/A"


def _render_gates(report: H009Report) -> list[str]:
    """Stage 1 7개 게이트 PASS/FAIL 테이블을 생성한다."""
    lines = ["## Stage 1 게이트 판정 (7종)", "", "| Gate | Result |", "|---|---|"]
    keys = list(_STAGE1_GATE_ORDER) + [
        key for key in sorted(report.gates) if key not in _STAGE1_GATE_ORDER
    ]
    for key in keys:
        if key in report.gates:
            lines.append(f"| `{key}` | {'PASS' if report.gates[key] else 'FAIL'} |")
    return lines


def _summary_row(name: str, s: BacktestSummary) -> str:
    """BacktestSummary 유사 객체를 비교 테이블 한 줄로 변환한다."""
    return (
        f"| {name} | {s.net_return_pct:.2f} | {s.cagr_pct:.2f} | "
        f"{s.sharpe_ratio:.2f} | {s.max_drawdown_pct:.2f} | "
        f"{s.total_trades} | {s.total_fees_krw:,} |"
    )


def _render_placebo(report: H009Report) -> list[str]:
    """5-시드 플라시보 요약 및 시드별 테이블을 생성한다."""
    pl = report.placebo_metrics
    lines = [
        "## 5-시드 횡단면 치환 플라시보",
        "",
        f"- Max Sharpe: `{_fmt_num(pl.get('max_sharpe'), 2)}`",
        f"- Median Sharpe: `{_fmt_num(pl.get('median_sharpe'), 2)}`",
        f"- Median Net Return (%): `{_fmt_num(pl.get('median_net_return_pct'), 2)}`",
        "",
        "| Seed | Sharpe | Net Return (%) | MDD (%) |",
        "|---|---|---|---|",
    ]
    for item in report.placebo_results:
        lines.append(
            f"| {item.seed} | {item.sharpe:.2f} | {item.net_return_pct:.2f} | "
            f"{item.max_drawdown_pct:.2f} |"
        )
    return lines


def _render_holdout(report: H009Report) -> list[str]:
    """Stage 2 홀드아웃(OOS) 섹션을 생성한다."""
    ho = report.holdout_summary
    lines = ["", "## Stage 2 홀드아웃 (OOS)", ""]
    if ho is None:
        lines.append("- Holdout Summary: `N/A` (평가 가능 거래일 부족)")
        return lines
    lines.extend(["| Arm | Net (%) | CAGR (%) | Sharpe | MDD (%) | Trades | Fees (KRW) |"])
    lines.extend(["|---|---|---|---|---|---|---|", _summary_row("holdout", ho)])
    return lines


def _render_markdown_report(report: H009Report, *, start: date, end: date) -> str:
    """H-009 검증 결과 Markdown 리포트를 생성한다."""
    ic = report.ic_metrics
    attr = report.residual_alpha
    beta_val = attr.get("beta_market", attr.get("beta"))
    wfo = report.block_wfo
    lines = [
        f"# H-009 검증 리포트 ({start.isoformat()} ~ {end.isoformat()})",
        "",
        f"- Hypothesis ID: `{report.hypothesis_id}`",
        f"- Executor Mode: `{report.executor_mode.value}`",
        f"- Allow OOS: `{report.allow_oos}`",
        f"- Stage 1 Passed: `{report.stage1_passed}`",
        f"- Stage 2 Passed: `{report.stage2_passed}`",
        f"- Not Tested: `{list(report.not_tested)}`",
        f"- Failed Gates: `{list(report.failed_gates)}`",
        f"- Config Fingerprint: `{report.config_fingerprint}`",
        "",
        *_render_gates(report),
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
        f"| Total Fees (KRW) | {report.summary.total_fees_krw:,} |",
        f"| Cost 2x Net Return (%) | {report.cost_2x_net_return_pct:.2f} |",
        f"| IC (mean_ic / t / n_rebalances) | {_fmt_num(ic.get('mean_ic'), 6)} / "
        f"{_fmt_num(ic.get('ic_t_stat'), 2)} / {ic.get('n_rebalances')} |",
        f"| Residual Alpha (vs 102110) | ann={_fmt_num(attr.get('alpha_annualized'))}, "
        f"t={_fmt_num(attr.get('alpha_t_stat'), 2)}, beta={_fmt_num(beta_val)} |",
        f"| Block WFO | {wfo.positive_blocks}/{wfo.blocks_evaluated} "
        f"(ratio={wfo.positive_ratio:.4f}) |",
        f"| DSR (n_trials={report.n_trials}) | {report.dsr:.4f} |",
        "",
        "## 비교군 (헤지 없는 잔차 모멘텀 / 102110)",
        "",
        "| Arm | Net (%) | CAGR (%) | Sharpe | MDD (%) | Trades | Fees (KRW) |",
        "|---|---|---|---|---|---|---|",
        _summary_row("H-009", report.summary),
        _summary_row("unhedged_resmom", report.unhedged_resmom),
        _summary_row("102110", report.benchmark_summary),
        "",
        "## 파라미터 지터 4종",
        "",
        "| Jitter | Net Return (%) | Sharpe | MDD (%) | Total Trades |",
        "|---|---|---|---|---|",
    ]
    for key in sorted(report.jitters):
        entry = report.jitters[key]
        lines.append(
            f"| {key} | {float(entry['net_return_pct']):.2f} | {float(entry['sharpe']):.2f} | "
            f"{float(entry['max_drawdown_pct']):.2f} | {int(entry['total_trades'])} |"
        )
    lines.extend(["", *_render_placebo(report)])
    if report.allow_oos:
        lines.extend(_render_holdout(report))
    lines.append("")
    return "\n".join(lines)


def _json_safe(value: object) -> object:
    """비유한 실수(NaN/Inf)를 None으로 치환해 엄격한 JSON 직렬화가 가능하도록 정제한다."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def _write_text(path: Path, content: str) -> None:
    """부모 디렉터리를 만들고 UTF-8 텍스트를 기록한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> None:
    """IS 봉인 가드와 PIT·ETF 무결성 규칙을 강제한 H-009 검증 엔트리포인트."""
    args = _parse_args(argv)
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if start > end:
        raise SystemExit("start must be <= end")
    if end >= OOS_CUTOFF and not args.allow_oos:
        raise SystemExit("OOS evaluation blocked without --allow-oos")

    cfg = H009Config()
    dataset = _prepare_dataset(args, start=start, end=end, cfg=cfg)
    report = evaluate_h009(
        dataset,
        config=cfg,
        allow_oos=bool(args.allow_oos),
        ledger_path=Path(args.ledger),
    )

    payload: dict[str, object] = {
        **report.to_dict(),
        "start": start.isoformat(),
        "end": end.isoformat(),
    }
    _write_text(
        Path(args.json_out),
        json.dumps(_json_safe(payload), indent=2, ensure_ascii=False, allow_nan=False),
    )
    _write_text(Path(args.out), _render_markdown_report(report, start=start, end=end))

    summary_line: Mapping[str, object] = {
        "hypothesis_id": report.hypothesis_id,
        "executor_mode": report.executor_mode.value,
        "stage1_passed": report.stage1_passed,
        "stage2_passed": report.stage2_passed,
        "n_trials": report.n_trials,
        "sharpe_ratio": round(report.summary.sharpe_ratio, _ROUND_DECIMALS),
        "dsr": round(report.dsr, _ROUND_DECIMALS),
    }
    sys.stdout.write(json.dumps(summary_line, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
