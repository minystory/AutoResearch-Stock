"""IS 가드·무결성 중단 규칙이 적용된 H-003 크로스-에셋 검증 CLI 실행기."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd

from src.collector.investor_flow import normalize_datetime_frame_index
from src.research.h003_validation import H003Config, H003Dataset, H003Report, evaluate_h003

OOS_CUTOFF = date(2024, 1, 1)
DEFAULT_LEDGER_PATH = Path("docs/research/experiment_ledger.jsonl")
_ROUND_DECIMALS = 4


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """CLI 인자를 파싱한다."""
    parser = argparse.ArgumentParser(description="H-003 KRX ETF Cross-Asset Vol-Target validator")
    parser.add_argument("--etf-data", type=Path, required=True)
    parser.add_argument("--market-file", type=Path, default=None)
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


def _validate_single_etf_frame(
    code: str,
    frame: pd.DataFrame,
    days: Sequence[date],
    min_warmup: int,
    *,
    require_open: bool = True,
) -> None:
    """단일 ETF 프레임의 예열 바 수와 평가 구간 무결성을 검증한다."""
    if frame.empty:
        raise SystemExit(f"ETF data integrity failed: {code} frame is empty")
    norm = normalize_datetime_frame_index(frame)
    c_col = _pick_column(norm.columns, "close", "Close")
    if c_col is None:
        raise SystemExit(f"ETF data integrity failed: {code} missing close column")
    o_col = _pick_column(norm.columns, "open", "Open")
    if require_open and o_col is None:
        raise SystemExit(f"ETF data integrity failed: {code} missing open column")

    closes = pd.to_numeric(norm[c_col], errors="coerce")
    warmup_arr = closes.loc[norm.index <= pd.Timestamp(days[0])].to_numpy(dtype=float)
    warmup_cnt = int((np.isfinite(warmup_arr) & (warmup_arr > 0.0)).sum())
    if warmup_cnt < min_warmup:
        raise SystemExit(
            f"ETF data integrity failed: {code} warmup bars {warmup_cnt} < {min_warmup}"
        )

    dates_list = [pd.Timestamp(ts).date() for ts in norm.index]
    close_by_day = dict(zip(dates_list, closes.to_numpy(dtype=float), strict=True))
    open_by_day: dict[date, float] | None = None
    if o_col is not None:
        opens = pd.to_numeric(norm[o_col], errors="coerce")
        open_by_day = dict(zip(dates_list, opens.to_numpy(dtype=float), strict=True))

    for day in days:
        c_val = close_by_day.get(day)
        if c_val is None or not math.isfinite(c_val) or c_val <= 0.0:
            raise SystemExit(
                f"ETF data integrity failed: {code} invalid/missing bar on {day.isoformat()}"
            )
        if open_by_day is not None:
            o_val = open_by_day.get(day)
            if o_val is None or not math.isfinite(o_val) or o_val <= 0.0:
                raise SystemExit(
                    f"ETF data integrity failed: {code} invalid/missing bar on {day.isoformat()}"
                )


def validate_etf_integrity(
    etf_prices: Mapping[str, pd.DataFrame],
    benchmark: pd.DataFrame,
    days: Sequence[date],
    cfg: H003Config,
) -> None:
    """7개 ETF(5 추세·단기자금·벤치마크)의 예열 이력 및 일별 시가/종가 무결성을 검증한다."""
    if not days:
        raise SystemExit("ETF data integrity failed: no trading days in range")
    min_warmup = max(cfg.momentum_lookbacks) + 1
    for code in (*cfg.trend_etfs, cfg.cash_etf):
        _validate_single_etf_frame(
            code, etf_prices.get(code, pd.DataFrame()), days, min_warmup, require_open=True
        )
    _validate_single_etf_frame(
        cfg.benchmark_etf, benchmark, days, min_warmup, require_open=False
    )


def _prepare_dataset(
    args: argparse.Namespace,
    *,
    start: date,
    end: date,
    cfg: H003Config,
) -> H003Dataset:
    """7개 ETF 피클 존재 확인·인과 절단(`<= end`) 및 무결성 검증 후 데이터셋을 구성한다."""
    etf_dir = Path(args.etf_data)
    market_path = (
        Path(args.market_file)
        if args.market_file is not None
        else etf_dir / f"{cfg.benchmark_etf}.pkl"
    )
    etf_paths = {code: etf_dir / f"{code}.pkl" for code in (*cfg.trend_etfs, cfg.cash_etf)}
    for path in (*etf_paths.values(), market_path):
        if not path.exists():
            raise SystemExit(f"ETF data integrity failed: missing {path}")

    etf_prices = {code: _load_causal_pickle_frame(path, end) for code, path in etf_paths.items()}
    benchmark = _load_causal_pickle_frame(market_path, end)
    days = sorted(
        {
            pd.Timestamp(ts).date()
            for frame in (*etf_prices.values(), benchmark)
            for ts in frame.index
            if start <= pd.Timestamp(ts).date() <= end
        }
    )
    if not days:
        raise SystemExit("ETF data integrity failed: no trading days in range")

    validate_etf_integrity(etf_prices, benchmark, days, cfg)
    return H003Dataset(etf_prices=etf_prices, benchmark=benchmark, days=days)


def _fmt_num(val: object, decimals: int = _ROUND_DECIMALS) -> str:
    """숫자 값을 지정 자릿수 문자열로 포맷하며 비수치/None은 N/A로 표기한다."""
    if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val)):
        return f"{float(val):.{decimals}f}"
    return "N/A"


def _render_markdown_report(report: H003Report, *, start: date, end: date) -> str:
    """H-003 검증 결과 Markdown 리포트(핵심 지표·static_ew 비교·지터)를 생성한다."""
    sig = report.trend_signal_metrics
    pl = report.placebo_metrics
    attr = report.residual_attribution
    ho = report.holdout_summary
    sew = report.static_ew_summary

    lines = [
        f"# H-003 검증 리포트 ({start.isoformat()} ~ {end.isoformat()})",
        "",
        f"- Hypothesis ID: `{report.hypothesis_id}`",
        f"- Executor Mode: `{report.executor_mode.value}`",
        f"- Allow OOS: `{report.allow_oos}`",
        f"- Stage 1 Passed: `{report.stage1_passed}`",
        f"- Stage 2 Passed: `{report.stage2_passed}`",
        f"- Not Tested: `{list(report.not_tested)}`",
        f"- Failures: `{list(report.failure_reasons)}`",
        f"- Config Fingerprint: `{report.config_fingerprint}`",
        "",
        "## 핵심 지표 (Stage 1 / Stage 2)",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Net Return (%) | {report.summary.net_return_pct:.2f} |",
        f"| CAGR (%) | {report.summary.cagr_pct:.2f} |",
        f"| Sharpe Ratio | {report.summary.sharpe_ratio:.2f} |",
        f"| Max Drawdown (%) | {report.summary.max_drawdown_pct:.2f} |",
        f"| Total Trades | {report.summary.total_trades} |",
        f"| Cost 2x Net Return (%) | {report.cost_2x_net_return_pct:.2f} |",
        f"| Trend Signal Spread (%) | {_fmt_num(sig.get('spread_pct'))} "
        f"(active={_fmt_num(sig.get('active_mean_excess_pct'))}, "
        f"inactive={_fmt_num(sig.get('inactive_mean_excess_pct'))}, "
        f"passed={sig.get('passed')}) |",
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
            "## 정적 동일비중(`static_ew`) 비교",
            "",
            "| Arm | Net Return (%) | CAGR (%) | Sharpe | MDD (%) | Total Trades |",
            "|---|---|---|---|---|---|",
            f"| H-003 | {report.summary.net_return_pct:.2f} | {report.summary.cagr_pct:.2f} | "
            f"{report.summary.sharpe_ratio:.2f} | {report.summary.max_drawdown_pct:.2f} | "
            f"{report.summary.total_trades} |",
            f"| static_ew | {sew.net_return_pct:.2f} | {sew.cagr_pct:.2f} | "
            f"{sew.sharpe_ratio:.2f} | {sew.max_drawdown_pct:.2f} | {sew.total_trades} |",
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
    """IS 봉인 가드와 7종 ETF 무결성 규칙을 강제한 H-003 검증 엔트리포인트."""
    args = _parse_args(argv)
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if start > end:
        raise SystemExit("start must be <= end")
    if end >= OOS_CUTOFF and not args.allow_oos:
        raise SystemExit("OOS evaluation blocked without --allow-oos")

    cfg = H003Config()
    dataset = _prepare_dataset(args, start=start, end=end, cfg=cfg)
    report = evaluate_h003(
        dataset,
        ledger_path=Path(args.ledger),
        config=cfg,
        allow_oos=bool(args.allow_oos),
    )

    json_payload: dict[str, object] = {
        **report.to_dict(),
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
        _render_markdown_report(report, start=start, end=end), encoding="utf-8"
    )

    summary_line = {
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
