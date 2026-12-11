"""H-011 RSI(2) 평균회귀 Stage 1 검증 러너 (IS 전용, 원장 1행).

동결 명세(`docs/research/h011-rsi2-tail-capped-prereg-20261209.md`)를 그대로
실행한다. 종가 신호 → 익일 시가 체결, 저장소 CostModel, OOS 봉인.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.backtest.engine import CostModel
from src.backtest.kr_guard import is_open_limit_up
from src.backtest.summary import BacktestOutput, TradeRecord, compute_summary
from src.collector.investor_flow import normalize_datetime_frame_index
from src.research.allocator_validation import compute_residual_attribution
from src.research.validation_v2 import (
    append_experiment_ledger,
    count_ledger_trials,
    deflated_sharpe_ratio,
    evaluate_block_wfo,
)
from src.rule_engine.exit import ExitReason

OOS_CUTOFF = date(2024, 1, 1)
DEFAULT_LEDGER = Path("docs/research/experiment_ledger.jsonl")
CAPITAL = 50_000_000
SLOT_CAPITAL = 25_000_000
PLACEBO_SEEDS = (7, 17, 29, 43, 59)
MIN_SHARPE = 0.5
MAX_ABS_MDD_PCT = 20.0
MIN_ALPHA_T_STAT = 2.0
MIN_WFO_STAGE1 = 0.50
WARMUP_BARS = 200
BLOCK_DAYS = 126
PURGE_DAYS = 5
MIN_PLACEBO_OBS = 2


def out(line: str) -> None:
    """표준 출력 한 줄 기록."""
    sys.stdout.write(line + "\n")


@dataclass(frozen=True, slots=True)
class H011Config:
    """H-011 동결 파라미터 (사전 등록값)."""

    rsi1: float = 10.0
    rsi2: float = 5.0
    ma_long: int = 200
    ma_short: int = 5
    stop_pct: float = 0.05
    time_stop_days: int = 7
    first_leg: float = 0.4


def _load_frame(path: Path, end: date) -> pd.DataFrame:
    """피클 일봉을 정규화하고 인과 절단(`<= end`) 후 돌려준다."""
    raw = pd.read_pickle(path)
    norm = normalize_datetime_frame_index(raw)
    return norm.loc[norm.index <= pd.Timestamp(end)]


def _rsi2_wilder(close: pd.Series) -> pd.Series:
    """Wilder 평활 RSI(2). 과거 봉만 사용하므로 인과적이다."""
    delta = close.diff()
    up = delta.clip(lower=0.0)
    down = -delta.clip(upper=0.0)
    avg_up = up.ewm(alpha=0.5, min_periods=2, adjust=False).mean()
    avg_down = down.ewm(alpha=0.5, min_periods=2, adjust=False).mean()
    rs = avg_up / avg_down.replace(0.0, np.nan)
    return 100.0 - 100.0 / (1.0 + rs)


@dataclass
class _Slot:
    """슬롯별 보유 상태 (현금 또는 1포지션)."""

    qty: int = 0
    avg_buy: float = 0.0
    entry_day: int = -1
    filled_stage2: bool = False


def _exit_due(  # noqa: PLR0913, PLR0917
    close: float,
    ma_short: float,
    avg_buy: float,
    stop_pct: float,
    age_days: int,
    time_stop_days: int,
) -> ExitReason | None:
    """종가 기준 청산 사유 판정 (손절 > 익절 > 시간손절)."""
    if close <= avg_buy * (1.0 - stop_pct):
        return ExitReason.STOP_LOSS
    if close > ma_short:
        return ExitReason.TAKE_PROFIT
    if age_days >= time_stop_days:
        return ExitReason.TIME_STOP
    return None


def _bar(df: pd.DataFrame, day: pd.Timestamp) -> pd.Series | None:
    """해당 일자 봉이 없으면 None."""
    if day not in df.index:
        return None
    return df.loc[day]


def _row(df: pd.DataFrame, day: pd.Timestamp) -> pd.Series | None:
    """지표 행이 없거나 NaN이면 None."""
    if day not in df.index:
        return None
    row = df.loc[day]
    if bool(row.isna().any()):
        return None
    return row


def _indicators(close: pd.Series, cfg: H011Config) -> pd.DataFrame:
    """인과 지표표 (MA·RSI, 과거 봉만 참조)."""
    return pd.DataFrame(
        {
            "close": close,
            "ma_long": close.rolling(cfg.ma_long).mean(),
            "ma_short": close.rolling(cfg.ma_short).mean(),
            "rsi2": _rsi2_wilder(close),
        }
    )


def run_h011(  # noqa: PLR0912, PLR0915
    frames: Mapping[str, pd.DataFrame],
    days: Sequence[pd.Timestamp],
    cfg: H011Config,
    cost: CostModel,
) -> tuple[BacktestOutput, list[tuple[str, str]], dict[str, int]]:
    """두 독립 슬롯 상태머신을 일봉으로 실행한다."""
    closes = {code: df["close"].astype(float) for code, df in frames.items()}
    volumes = {code: df["volume"].astype(float) for code, df in frames.items()}
    codes = [code for code in frames if code != "BENCH"]
    ind = {code: _indicators(closes[code], cfg) for code in codes}
    slots = {code: _Slot() for code in codes}
    cash = float(CAPITAL)
    fees = 0
    trades: list[TradeRecord] = []
    equity: list[float] = []
    last_valid = dict.fromkeys(codes, 0.0)
    entry_signals: list[tuple[str, str]] = []
    skipped = {"halt": 0, "limit": 0, "liq": 0}
    for pos, today in enumerate(days):
        prev = days[pos - 1] if pos > 0 else None
        if prev is not None:
            for code in codes:
                slot = slots[code]
                if slot.qty <= 0:
                    continue
                prow = _row(ind[code], prev)
                if prow is None:
                    continue
                reason = _exit_due(
                    float(prow["close"]),
                    float(prow["ma_short"]),
                    slot.avg_buy,
                    cfg.stop_pct,
                    pos - slot.entry_day,
                    cfg.time_stop_days,
                )
                if reason is None:
                    continue
                brow = _bar(frames[code], today)
                if brow is None or float(brow["open"]) <= 0:
                    skipped["halt"] += 1
                    continue
                px = cost.sell_cost(int(brow["open"]))
                profit = (px - slot.avg_buy) * slot.qty
                fees += int((float(brow["open"]) - px) * slot.qty)
                trades.append(
                    TradeRecord(
                        code=code,
                        entry_date=days[slot.entry_day].date(),
                        exit_date=today.date(),
                        entry_price=int(slot.avg_buy),
                        exit_price=px,
                        exit_reason=reason,
                        return_pct=round((px / slot.avg_buy - 1.0) * 100, 2),
                        profit_krw=int(profit),
                    )
                )
                cash += float(px * slot.qty)
                slots[code] = _Slot()
        if prev is not None:
            for code in codes:
                slot = slots[code]
                prow = _row(ind[code], prev)
                if prow is None:
                    continue
                brow = _bar(frames[code], today)
                if brow is None or float(brow["open"]) <= 0:
                    skipped["halt"] += 1
                    continue
                prev_bar = _bar(frames[code], prev)
                if prev_bar is None or float(prev_bar["close"]) <= 0:
                    skipped["halt"] += 1
                    continue
                if slot.qty > 0:
                    if not slot.filled_stage2 and float(prow["close"]) > float(
                        prow["ma_long"]
                    ) and float(prow["rsi2"]) <= cfg.rsi2:
                        raw = int(brow["open"])
                        buy = cost.buy_cost(raw)
                        add = min(
                            int(SLOT_CAPITAL * (1.0 - cfg.first_leg) // buy),
                            int(cash // buy),
                        )
                        if add > 0:
                            fees += (buy - raw) * add
                            total_qty = slot.qty + add
                            slot.avg_buy = (
                                slot.avg_buy * slot.qty + buy * add
                            ) / total_qty
                            slot.qty = total_qty
                            slot.filled_stage2 = True
                            cash -= float(buy * add)
                    continue
                if not (
                    float(prow["close"]) > float(prow["ma_long"])
                    and float(prow["rsi2"]) <= cfg.rsi1
                ):
                    continue
                if is_open_limit_up(brow, float(prev_bar["close"])):
                    skipped["limit"] += 1
                    continue
                adtv = float(
                    (closes[code].loc[:prev].tail(20) * volumes[code].loc[:prev].tail(20)).mean()
                )
                raw = int(brow["open"])
                buy = cost.buy_cost(raw)
                qty = int(SLOT_CAPITAL * cfg.first_leg // buy)
                if qty <= 0 or buy * qty > adtv * 0.01:
                    skipped["liq"] += 1
                    continue
                if buy * qty > cash:
                    continue
                fees += (buy - raw) * qty
                cash -= float(buy * qty)
                slots[code] = _Slot(qty=qty, avg_buy=float(buy), entry_day=pos)
                entry_signals.append((str(prev.date()), code))
        marked = cash
        for code in codes:
            slot = slots[code]
            if slot.qty <= 0:
                continue
            brow = _bar(frames[code], today)
            if brow is not None and float(brow["close"]) > 0:
                last_valid[code] = float(brow["close"])
            marked += last_valid[code] * slot.qty
        equity.append(marked)
    dates = [day.date() for day in days]
    curve = pd.DataFrame({"equity": equity}, index=pd.DatetimeIndex(list(days)))
    summary = compute_summary(equity, trades, dates, CAPITAL, fees)
    diags = {"skipped_halt": skipped["halt"], "skipped_limit": skipped["limit"],
             "skipped_liq": skipped["liq"]}
    return BacktestOutput(summary=summary, equity_curve=curve, trades=trades,
                          diagnostics=diags), entry_signals, diags


def _forward_spread(
    frames: Mapping[str, pd.DataFrame],
    bench: pd.DataFrame,
    signals: Sequence[tuple[str, str]],
    days: Sequence[pd.Timestamp],
    horizon: int = 5,
) -> tuple[float, int]:
    """진입 신호 후 5거래일 초과수익 평균 (G1 진단, 인과 신호+미래 평가)."""
    idx = {day: i for i, day in enumerate(days)}
    vals: list[float] = []
    closes = {code: frames[code]["close"].astype(float) for code in frames}
    bench_close = bench["close"].astype(float)
    for day_str, code in signals:
        day = pd.Timestamp(day_str)
        i = idx.get(day)
        if i is None or i + horizon >= len(days):
            continue
        future = days[i + horizon]
        if future not in closes[code].index or future not in bench_close.index:
            continue
        stock_ret = float(closes[code].loc[future] / closes[code].loc[day] - 1.0)
        bench_ret = float(bench_close.loc[future] / bench_close.loc[day] - 1.0)
        vals.append(stock_ret - bench_ret)
    if not vals:
        return 0.0, 0
    return float(sum(vals) / len(vals)), len(vals)


def _placebo_sharpe(  # noqa: PLR0912, PLR0913, PLR0915, PLR0917
    frames: Mapping[str, pd.DataFrame],
    days: Sequence[pd.Timestamp],
    cfg: H011Config,
    cost: CostModel,
    seed: int,
    entry_rate: float,
) -> float:
    """동일 청산·비용에서 진입 시점만 난수화한 플라시보 샤프."""
    rng = np.random.default_rng(seed)
    closes = {code: frames[code]["close"].astype(float) for code in frames}
    codes = [code for code in frames if code != "BENCH"]
    ind = {code: _indicators(closes[code], cfg) for code in codes}
    slots = {code: _Slot() for code in codes}
    cash = float(CAPITAL)
    equity = []
    last_valid = dict.fromkeys(codes, 0.0)
    for pos, today in enumerate(days):
        prev = days[pos - 1] if pos > 0 else None
        if prev is not None:
            for code in codes:
                slot = slots[code]
                if slot.qty <= 0:
                    continue
                prow = _row(ind[code], prev)
                if prow is None:
                    continue
                reason = _exit_due(
                    float(prow["close"]),
                    float(prow["ma_short"]),
                    slot.avg_buy,
                    cfg.stop_pct,
                    pos - slot.entry_day,
                    cfg.time_stop_days,
                )
                if reason is None:
                    continue
                brow = _bar(frames[code], today)
                if brow is None or float(brow["open"]) <= 0:
                    continue
                px = cost.sell_cost(int(brow["open"]))
                cash += float(px * slot.qty)
                slots[code] = _Slot()
        if prev is not None:
            for code in codes:
                slot = slots[code]
                prow = _row(ind[code], prev)
                if prow is None:
                    continue
                brow = _bar(frames[code], today)
                if brow is None or float(brow["open"]) <= 0:
                    continue
                if slot.qty > 0:
                    continue
                if float(rng.random()) >= entry_rate:
                    continue
                buy = cost.buy_cost(int(brow["open"]))
                qty = int(SLOT_CAPITAL * cfg.first_leg // buy)
                if qty <= 0 or buy * qty > cash:
                    continue
                cash -= float(buy * qty)
                slots[code] = _Slot(qty=qty, avg_buy=float(buy), entry_day=pos)
        marked = cash
        for code in codes:
            slot = slots[code]
            if slot.qty <= 0:
                continue
            brow = _bar(frames[code], today)
            if brow is not None and float(brow["close"]) > 0:
                last_valid[code] = float(brow["close"])
            marked += last_valid[code] * slot.qty
        equity.append(marked)
    rets = pd.Series(equity).pct_change().dropna()
    if len(rets) < MIN_PLACEBO_OBS or float(rets.std()) <= 0:
        return 0.0
    return float(rets.mean() / rets.std() * math.sqrt(252.0))


def _gates(  # noqa: PLR0913, PLR0917
    summary: Any,
    spread: float,
    stressed_ret: float,
    jitter_rets: Sequence[float],
    placebo_max: float,
    attribution: Mapping[str, object],
    wfo_ratio: float,
) -> tuple[dict[str, bool], list[str]]:
    """7게이트 판정 + 실패 목록."""
    alpha_ann = attribution.get("alpha_annualized")
    alpha_t = attribution.get("alpha_t_stat")
    gates = {
        "g1_spread": spread > 0.0,
        "g2_risk": summary.sharpe_ratio >= MIN_SHARPE
        and abs(summary.max_drawdown_pct) <= MAX_ABS_MDD_PCT,
        "g3_cost2x": stressed_ret > 0.0,
        "g4_jitter": all(value > 0.0 for value in jitter_rets),
        "g5_placebo": summary.sharpe_ratio > placebo_max,
        "g6_alpha": isinstance(alpha_ann, float)
        and isinstance(alpha_t, float)
        and alpha_ann > 0.0
        and alpha_t >= MIN_ALPHA_T_STAT,
        "g7_wfo": wfo_ratio >= MIN_WFO_STAGE1,
    }
    failures = []
    if not gates["g1_spread"]:
        failures.append("signal_spread<=0")
    if summary.sharpe_ratio < MIN_SHARPE:
        failures.append("sharpe<0.5")
    if abs(summary.max_drawdown_pct) > MAX_ABS_MDD_PCT:
        failures.append("mdd>20%")
    if not gates["g3_cost2x"]:
        failures.append("cost_2x_fail")
    if not gates["g4_jitter"]:
        failures.append("jitter_fail")
    if not gates["g5_placebo"]:
        failures.append("placebo_fail")
    if not gates["g6_alpha"]:
        failures.append("residual_alpha_t<2.0")
    if not gates["g7_wfo"]:
        failures.append("block_wfo<0.5")
    return gates, failures


def _write_reports(args: argparse.Namespace, report: dict[str, Any]) -> None:
    """JSON + Markdown 리포트 기록."""
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(
        json.dumps(report["payload"], indent=2, ensure_ascii=False), encoding="utf-8"
    )
    summary = report["summary"]
    lines = [
        "# H-011 Stage 1 검증 리포트 (IS 2016-08-01 ~ 2023-12-31)",
        "",
        f"- Stage 1 Passed: `{report['stage1']}`",
        f"- n_trials: `{report['n_trials']}` (원장 총 `{report['ledger_total']}`행)",
        f"- DSR: `{report['dsr']:.4f}`",
        "",
        "## 핵심 지표",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Net Return (%) | {summary.net_return_pct:.2f} |",
        f"| CAGR (%) | {summary.cagr_pct:.2f} |",
        f"| Sharpe | {summary.sharpe_ratio:.2f} |",
        f"| MDD (%) | {summary.max_drawdown_pct:.2f} |",
        f"| Total Trades | {summary.total_trades} |",
        f"| Fees (KRW) | {summary.total_fees_krw} |",
        f"| 5d Signal Spread | {report['spread']:.4%} (n={report['n_sig']}) |",
        f"| Cost 2x Net (%) | {report['stressed_ret']:.2f} |",
        f"| Placebo | strat {summary.sharpe_ratio:.2f} vs max {report['placebo_max']:.2f} |",
        f"| Alpha ann | {report['alpha_ann']} |",
        f"| Alpha t | {report['alpha_t']} |",
        f"| Block WFO | {report['wfo_ratio']:.4f} ({report['wfo_pos']}/{report['wfo_n']}) |",
        "",
        "## 게이트",
        "",
        f"- G1: `{report['gates']['g1_spread']}`, G2: `{report['gates']['g2_risk']}`",
        f"- G3: `{report['gates']['g3_cost2x']}`, G4: `{report['gates']['g4_jitter']}`",
        f"- G5: `{report['gates']['g5_placebo']}`, G6: `{report['gates']['g6_alpha']}`",
        f"- G7: `{report['gates']['g7_wfo']}`",
        f"- Jitters: `{report['jitters']}`",
        f"- Failures: `{report['failures']}`",
    ]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")


@dataclass
class _Result:
    """게이트 판정까지 끝난 평가 결과 묶음 (리포트·원장용)."""

    summary: Any
    stressed_ret: float
    jitter_rets: list[float]
    placebo_max: float
    attribution: dict[str, Any]
    wfo_pos: float
    wfo_n: int
    wfo_ratio: float
    spread: float
    n_sig: int
    gates: dict[str, bool]
    failures: list[str]
    stage1: bool
    n_trials: int
    dsr: float
    years: float


def _append_ledger(
    args: argparse.Namespace, cfg: H011Config, res: _Result
) -> tuple[dict[str, Any], dict[str, Any]]:
    """원장 1행 기록 후 JSON payload와 리포트 dict를 돌려준다."""
    config = {
        "hypothesis_id": "H-011",
        "capital": CAPITAL,
        "slot_capital": SLOT_CAPITAL,
        "asset_etfs": ["069500", "229200"],
        "benchmark_etf": "102110",
        "rsi1": cfg.rsi1,
        "rsi2": cfg.rsi2,
        "ma_long": cfg.ma_long,
        "ma_short": cfg.ma_short,
        "stop_pct": cfg.stop_pct,
        "time_stop_days": cfg.time_stop_days,
        "first_leg": cfg.first_leg,
        "commission_rate": 0.00015,
        "slippage_rate": 0.002,
        "etf_sell_tax_rate": 0.0,
        "start": args.start,
        "end": args.end,
        "min_sharpe": MIN_SHARPE,
        "max_abs_mdd_pct": MAX_ABS_MDD_PCT,
        "min_alpha_t_stat": MIN_ALPHA_T_STAT,
        "min_stage1_wfo_ratio": MIN_WFO_STAGE1,
        "min_dsr": 0.95,
        "block_days": BLOCK_DAYS,
        "purge_days": PURGE_DAYS,
    }
    record = {
        "hypothesis_id": "H-011",
        "arm": "h011_rsi2_tail_capped",
        "mode": "is_only",
        "executor_mode": "paper_only",
        "config": config,
        "summary": res.summary.to_dict(),
        "trend_signal_metrics": {
            "spread_5d": round(res.spread, 6),
            "n_signals": res.n_sig,
            "passed": res.gates["g1_spread"],
        },
        "cost_2x_net_return_pct": res.stressed_ret,
        "jitters": [round(v, 2) for v in res.jitter_rets],
        "placebo_metrics": {
            "strategy_sharpe": res.summary.sharpe_ratio,
            "max_placebo_sharpe": round(res.placebo_max, 2),
            "seeds": list(PLACEBO_SEEDS),
        },
        "residual_alpha": {
            "alpha_annualized": res.attribution.get("alpha_annualized"),
            "alpha_t_stat": res.attribution.get("alpha_t_stat"),
            "beta_market": res.attribution.get("beta_market"),
        },
        "block_wfo": {"positive_ratio": round(res.wfo_ratio, 4), "blocks": res.wfo_n},
        "dsr": round(res.dsr, 4),
        "n_trials": res.n_trials,
        "years_covered": round(res.years, 2),
        "gates": res.gates,
        "measured_failures": res.failures,
        "not_tested": [],
        "stage1_passed": res.stage1,
        "stage2_passed": False,
    }
    record["config_fingerprint"] = hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    total = append_experiment_ledger(args.ledger, record)
    payload = {
        "hypothesis_id": "H-011",
        "stage1_passed": res.stage1,
        "n_trials": res.n_trials,
        "ledger_rows": total,
        "summary": res.summary.to_dict(),
        "failures": res.failures,
        "dsr": round(res.dsr, 4),
    }
    report = {
        "payload": payload,
        "summary": res.summary,
        "stage1": res.stage1,
        "n_trials": res.n_trials,
        "ledger_total": total,
        "dsr": res.dsr,
        "spread": res.spread,
        "n_sig": res.n_sig,
        "stressed_ret": res.stressed_ret,
        "placebo_max": res.placebo_max,
        "alpha_ann": res.attribution.get("alpha_annualized"),
        "alpha_t": res.attribution.get("alpha_t_stat"),
        "wfo_ratio": res.wfo_ratio,
        "wfo_pos": res.wfo_pos,
        "wfo_n": res.wfo_n,
        "gates": res.gates,
        "jitters": [round(v, 2) for v in res.jitter_rets],
        "failures": res.failures,
    }
    return payload, report


def _load_inputs(
    args: argparse.Namespace,
) -> tuple[dict[str, pd.DataFrame], pd.DataFrame, list[pd.Timestamp], date, date]:
    """ETF·벤치 로드 + OOS 봉인 + 캘린더·예열 무결성 검증."""
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if start > end:
        raise SystemExit("start must be <= end")
    if end >= OOS_CUTOFF and not args.allow_oos:
        raise SystemExit("OOS evaluation blocked without --allow-oos")
    codes = ["069500", "229200"]
    frames = {code: _load_frame(args.etf_data / f"{code}.pkl", end) for code in codes}
    bench = _load_frame(args.etf_data / "102110.pkl", end)
    frames["BENCH"] = bench
    common = sorted(
        set(frames["069500"].index) & set(frames["229200"].index) & set(bench.index)
    )
    days = [day for day in common if pd.Timestamp(start) <= day <= pd.Timestamp(end)]
    if not days:
        raise SystemExit("integrity failed: no common trading days")
    for code in codes:
        warm = frames[code]["close"].loc[: days[0]]
        if len(warm) < WARMUP_BARS or float(warm.tail(WARMUP_BARS).mean()) <= 0:
            raise SystemExit(f"integrity failed: {code} warmup < 200 on {start}")
    return frames, bench, days, start, end


def main(argv: Sequence[str] | None = None) -> None:
    """H-011 Stage 1 IS 평가 1회 실행 + 원장 1행 기록."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--etf-data", type=Path, required=True)
    parser.add_argument("--start", type=str, default="2016-08-01")
    parser.add_argument("--end", type=str, default="2023-12-31")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--json-out", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--allow-oos", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)
    frames, bench, days, start, end = _load_inputs(args)
    codes = ["069500", "229200"]
    cfg = H011Config()
    cost = CostModel()
    base, signals, _ = run_h011(frames, days, cfg, cost)
    summary = base.summary
    spread, n_sig = _forward_spread(frames, bench, signals, days)
    cost2x = CostModel(commission_rate=0.0003, tax_rate_sell=0.0, slippage_rate=0.004)
    stressed, _, _ = run_h011(frames, days, cfg, cost2x)
    jitters = [
        H011Config(rsi1=8.0, rsi2=4.0),
        H011Config(rsi1=12.0, rsi2=6.0),
        H011Config(stop_pct=0.04, time_stop_days=5),
        H011Config(stop_pct=0.06, time_stop_days=9),
    ]
    jitter_rets = [run_h011(frames, days, jcfg, cost)[0].summary.net_return_pct for jcfg in jitters]
    n_flat_days = max(1, len(days) * len(codes))
    entry_rate = max(1, len(signals)) / n_flat_days
    placebo_max = max(
        _placebo_sharpe(frames, days, cfg, cost, seed, entry_rate) for seed in PLACEBO_SEEDS
    )
    attribution = compute_residual_attribution(base.equity_curve, bench, start=start, end=end)
    wfo = evaluate_block_wfo(base.equity_curve, block_days=BLOCK_DAYS, purge_days=PURGE_DAYS)
    gates, failures = _gates(
        summary, spread, stressed.summary.net_return_pct, jitter_rets,
        placebo_max, attribution, wfo.positive_ratio,
    )
    stage1 = not failures
    returns = base.equity_curve["equity"].astype(float).pct_change().dropna().tolist()
    n_trials = count_ledger_trials(args.ledger) + 1
    dsr = deflated_sharpe_ratio(returns, n_trials)
    years = (end - start).days / 365.25
    res = _Result(
        summary=summary,
        stressed_ret=stressed.summary.net_return_pct,
        jitter_rets=jitter_rets,
        placebo_max=placebo_max,
        attribution=dict(attribution),
        wfo_pos=float(wfo.positive_blocks),
        wfo_n=int(wfo.blocks_evaluated),
        wfo_ratio=float(wfo.positive_ratio),
        spread=spread,
        n_sig=n_sig,
        gates=gates,
        failures=failures,
        stage1=stage1,
        n_trials=n_trials,
        dsr=dsr,
        years=years,
    )
    payload, report = _append_ledger(args, cfg, res)
    _write_reports(args, report)
    out(json.dumps(payload, ensure_ascii=False))


if __name__ == "__main__":
    main()
