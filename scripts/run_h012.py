"""H-012 미국 멀티에셋 듀얼모멘텀 Stage 1 검증 러너 (IS 전용, 원장 1행).

동결 명세(`docs/research/h012-us-dual-momentum-prereg-20261209.md`)를 그대로
실행한다. 미국종가 신호 → 익일 시가 체결, KRW 환산, D-1 FX, OOS 봉인.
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
PLACEBO_SEEDS = (7, 17, 29, 43, 59)
CODES = ("SPY", "QQQ", "TLT", "GLD", "BIL")
W1, W2, W3 = 0.5, 0.3, 0.2
L1, L2, L3 = 21, 63, 126
COMMISSION = 0.0001
SLIPPAGE = 0.0002
FX_HALF = 0.001
WITHHOLD = 0.15
MIN_SHARPE = 0.5
MAX_ABS_MDD_PCT = 20.0
MIN_ALPHA_T_STAT = 2.0
MIN_WFO_STAGE1 = 0.50
WARMUP_BARS = 126
BLOCK_DAYS = 126
PURGE_DAYS = 5
MIN_PLACEBO_OBS = 2
PARTICIPATION_CAP = 0.01
PARTICIPATION_LOOKBACK = 20


def out(line: str) -> None:
    """표준 출력 한 줄 기록."""
    sys.stdout.write(line + "\n")


@dataclass(frozen=True, slots=True)
class H012Config:
    """H-012 동결 파라미터 (사전 등록값)."""

    w1: float = W1
    w2: float = W2
    w3: float = W3
    l1: int = L1
    l2: int = L2
    l3: int = L3


@dataclass(frozen=True, slots=True)
class H012Cost:
    """미국·FX 비용 (편도 기준, 왕복은 2배)."""

    commission: float = COMMISSION
    slippage: float = SLIPPAGE
    fx_half: float = FX_HALF


@dataclass
class _Slot:
    """단일 전량 포지션 상태."""

    code: str = ""
    qty: int = 0
    avg_buy_usd: float = 0.0
    wh_factor: float = 1.0
    cost_krw: float = 0.0
    entry_day: Any = None
    fx_buy: float = 0.0


def _load_frame(path: Path, end: date) -> pd.DataFrame:
    """피클 일봉을 정규화하고 인과 절단(`<= end`) 후 돌려준다."""
    raw = pd.read_pickle(path)
    norm = normalize_datetime_frame_index(raw)
    return norm.loc[norm.index <= pd.Timestamp(end)]


def _mom(adj: pd.Series, day: pd.Timestamp, look: int) -> float:
    """과거 봉만 쓰는 누적수익률."""
    sub = adj.loc[:day]
    if len(sub) < look + 1:
        return float("nan")
    return float(sub.iloc[-1] / sub.iloc[-look - 1] - 1.0)


def _mscore(adj: pd.Series, day: pd.Timestamp, cfg: H012Config) -> float:
    """가중 다중호라이즌 모멘텀."""
    return (
        cfg.w1 * _mom(adj, day, cfg.l1)
        + cfg.w2 * _mom(adj, day, cfg.l2)
        + cfg.w3 * _mom(adj, day, cfg.l3)
    )


def _bar(df: pd.DataFrame, day: pd.Timestamp) -> pd.Series | None:
    """해당 일자 봉이 없으면 None."""
    if day not in df.index:
        return None
    return df.loc[day]


def _fx_before(fx: pd.Series, day: pd.Timestamp) -> float | None:
    """집행·환산용 D-1 FX (엄격 인과, NaN 차단)."""
    sub = fx.loc[: day - pd.Timedelta(days=1)]
    if sub.empty:
        return None
    value = float(sub.iloc[-1])
    return value if math.isfinite(value) else None


def _fx_mark(fx: pd.Series, day: pd.Timestamp) -> float | None:
    """평가용 당일 이전 최종 FX (NaN 차단)."""
    sub = fx.loc[:day]
    if sub.empty:
        return None
    value = float(sub.iloc[-1])
    return value if math.isfinite(value) else None


def _adv20_usd(frames: Mapping[str, pd.DataFrame], code: str, day: pd.Timestamp) -> float:
    """신호일 기준 직전 20일 평균 달러 거래대금."""
    df = frames[code].loc[:day]
    if len(df) < PARTICIPATION_LOOKBACK:
        return 0.0
    tail = df.tail(PARTICIPATION_LOOKBACK)
    return float((tail["close"] * tail["volume"]).mean())


def _select(
    adj: Mapping[str, pd.Series], day: pd.Timestamp, cfg: H012Config
) -> str | None:
    """월말 신호 선택 (BIL 포함). NaN이면 None."""
    scores: dict[str, float] = {}
    for code in CODES:
        score = _mscore(adj[code], day, cfg)
        if not math.isfinite(score):
            return None
        scores[code] = score
    risk = {k: v for k, v in scores.items() if k != "BIL"}
    raw = max(risk, key=lambda k: risk[k])
    return raw if risk[raw] > scores["BIL"] else "BIL"


def run_h012(  # noqa: PLR0912, PLR0913, PLR0915, PLR0917
    frames: Mapping[str, pd.DataFrame],
    fx: pd.Series,
    days: Sequence[pd.Timestamp],
    exec_map: Mapping[pd.Timestamp, pd.Timestamp],
    cfg: H012Config,
    cost: H012Cost,
) -> tuple[BacktestOutput, list[tuple[str, str]], dict[str, int]]:
    """월간 듀얼모멘텀 + 일간 KRW 평가."""
    adj = {code: frames[code]["adj"].astype(float) for code in frames}
    divs = {code: frames[code]["div"].astype(float) for code in frames}
    slot = _Slot()
    cash_krw = float(CAPITAL)
    fees = 0.0
    trades: list[TradeRecord] = []
    equity: list[float] = []
    last_valid_usd = dict.fromkeys(CODES, 0.0)
    signals: list[tuple[str, str]] = []
    skipped = {"halt": 0, "liq": 0}
    for today in days:
        if today in exec_map:
            sig_day = exec_map[today]
            sel = _select(adj, sig_day, cfg)
            if sel is not None:
                signals.append((str(sig_day.date()), sel))
                if slot.qty > 0 and sel != slot.code:
                    brow = _bar(frames[slot.code], today)
                    fx_r = _fx_before(fx, today)
                    if brow is None or float(brow["open"]) <= 0:
                        skipped["halt"] += 1
                    elif fx_r is None or fx_r <= 0:
                        skipped["liq"] += 1
                    else:
                        px = float(brow["open"])
                        net_usd = px * (1.0 - cost.commission - cost.slippage)
                        krw_got = net_usd * slot.qty * slot.wh_factor * fx_r * (1.0 - cost.fx_half)
                        profit = krw_got - slot.cost_krw
                        fees += px * slot.qty * fx_r - krw_got
                        trades.append(
                            TradeRecord(
                                code=slot.code,
                                entry_date=slot.entry_day.date(),
                                exit_date=today.date(),
                                entry_price=int(slot.avg_buy_usd * slot.fx_buy),
                                exit_price=int(px * fx_r),
                                exit_reason=ExitReason.TIME_STOP,
                                return_pct=round(profit / slot.cost_krw * 100, 2)
                                if slot.cost_krw > 0
                                else 0.0,
                                profit_krw=int(profit),
                            )
                        )
                        cash_krw += krw_got
                        slot = _Slot()
                if slot.qty <= 0:
                    brow = _bar(frames[sel], today)
                    fx_r = _fx_before(fx, today)
                    if brow is None or float(brow["open"]) <= 0:
                        skipped["halt"] += 1
                    elif fx_r is None or fx_r <= 0:
                        skipped["liq"] += 1
                    else:
                        px = float(brow["open"])
                        adv = _adv20_usd(frames, sel, sig_day)
                        usd_avail = cash_krw * (1.0 - cost.fx_half) / fx_r
                        buy_usd = px * (1.0 + cost.commission + cost.slippage)
                        qty = int(usd_avail // buy_usd)
                        if qty <= 0 or qty * buy_usd > adv * PARTICIPATION_CAP:
                            skipped["liq"] += 1
                        else:
                            krw_spent = qty * buy_usd * fx_r / (1.0 - cost.fx_half)
                            krw_spent = min(krw_spent, cash_krw)
                            fees += krw_spent - qty * px * fx_r
                            cash_krw -= krw_spent
                            slot = _Slot(
                                code=sel,
                                qty=qty,
                                avg_buy_usd=buy_usd,
                                cost_krw=krw_spent,
                                entry_day=today,
                                fx_buy=fx_r,
                            )
        if slot.qty > 0:
            brow = _bar(frames[slot.code], today)
            if brow is not None and float(brow["close"]) > 0:
                last_valid_usd[slot.code] = float(brow["close"])
            if float(divs[slot.code].loc[today]) > 0:
                hist = adj[slot.code].loc[:today]
                prev_close = float(hist.iloc[-2]) if len(hist) > 1 else 0.0
                if prev_close > 0:
                    slot.wh_factor *= (
                        1.0 - WITHHOLD * float(divs[slot.code].loc[today]) / prev_close
                    )
        marked = cash_krw
        if slot.qty > 0:
            fx_m = _fx_mark(fx, today)
            if fx_m is not None and fx_m > 0 and last_valid_usd[slot.code] > 0:
                marked += last_valid_usd[slot.code] * slot.qty * slot.wh_factor * fx_m
        equity.append(marked)
    dates = [day.date() for day in days]
    curve = pd.DataFrame({"equity": equity}, index=pd.DatetimeIndex(list(days)))
    summary = compute_summary(equity, trades, dates, CAPITAL, int(fees))
    diags = {"skipped_halt": skipped["halt"], "skipped_liq": skipped["liq"]}
    return BacktestOutput(summary=summary, equity_curve=curve, trades=trades,
                          diagnostics=diags), signals, diags


def _forward_spread(
    signals: Sequence[tuple[str, str]],
    frames: Mapping[str, pd.DataFrame],
    fx: pd.Series,
    bench: pd.DataFrame,
) -> tuple[float, int]:
    """신호 후 1개월 KRW 초과수익 평균 (G1 진단)."""
    adj = {code: frames[code]["adj"].astype(float) for code in frames}
    bench_close = bench["close"].astype(float)
    sig_days = sorted({pd.Timestamp(day) for day, _ in signals})
    idx = {day: i for i, day in enumerate(sig_days)}
    vals: list[float] = []
    for day_str, code in signals:
        day = pd.Timestamp(day_str)
        i = idx.get(day)
        if i is None or i + 1 >= len(sig_days):
            continue
        nxt = sig_days[i + 1]
        if nxt not in adj[code].index:
            continue
        r_usd = float(adj[code].loc[nxt] / adj[code].loc[day] - 1.0)
        fx_day = fx.loc[:day].iloc[-1] if len(fx.loc[:day]) else float("nan")
        fx_nxt = fx.loc[:nxt].iloc[-1] if len(fx.loc[:nxt]) else float("nan")
        b_day = bench_close.loc[:day].iloc[-1] if len(bench_close.loc[:day]) else float("nan")
        b_nxt = bench_close.loc[:nxt].iloc[-1] if len(bench_close.loc[:nxt]) else float("nan")
        if not all(math.isfinite(v) for v in (fx_day, fx_nxt, b_day, b_nxt)) or b_day <= 0:
            continue
        vals.append((1.0 + r_usd) * (fx_nxt / fx_day) - 1.0 - (b_nxt / b_day - 1.0))
    if not vals:
        return 0.0, 0
    return float(sum(vals) / len(vals)), len(vals)


def _placebo_sharpe(  # noqa: PLR0913, PLR0917
    frames: Mapping[str, pd.DataFrame],
    fx: pd.Series,
    days: Sequence[pd.Timestamp],
    exec_map: Mapping[pd.Timestamp, pd.Timestamp],
    cost: H012Cost,
    seed: int,
) -> float:
    """월별 무작위 자산 선택 플라시보 샤프."""
    rng = np.random.default_rng(seed)
    options = list(CODES)
    slot = _Slot()
    cash_krw = float(CAPITAL)
    equity = []
    last_valid_usd = dict.fromkeys(options, 0.0)

    def fx_before(day: pd.Timestamp) -> float | None:
        sub = fx.loc[: day - pd.Timedelta(days=1)]
        if sub.empty:
            return None
        value = float(sub.iloc[-1])
        return value if math.isfinite(value) else None

    def fx_mark(day: pd.Timestamp) -> float | None:
        sub = fx.loc[:day]
        if sub.empty:
            return None
        value = float(sub.iloc[-1])
        return value if math.isfinite(value) else None

    for today in days:
        if today in exec_map:
            sel = options[int(rng.integers(0, len(options)))]
            if sel != slot.code:
                if slot.qty > 0:
                    brow = _bar(frames[slot.code], today)
                    fx_r = fx_before(today)
                    if brow is not None and float(brow["open"]) > 0 and fx_r:
                        px = float(brow["open"])
                        net_usd = px * (1.0 - cost.commission - cost.slippage)
                        cash_krw += net_usd * slot.qty * fx_r * (1.0 - cost.fx_half)
                    slot = _Slot()
                brow = _bar(frames[sel], today)
                fx_r = fx_before(today)
                if brow is not None and float(brow["open"]) > 0 and fx_r and fx_r > 0:
                    px = float(brow["open"])
                    usd = cash_krw * (1.0 - cost.fx_half) / fx_r
                    buy_usd = px * (1.0 + cost.commission + cost.slippage)
                    qty = int(usd // buy_usd)
                    if qty > 0:
                        spent = qty * buy_usd * fx_r / (1.0 - cost.fx_half)
                        cash_krw -= min(spent, cash_krw)
                        slot = _Slot(code=sel, qty=qty, avg_buy_usd=buy_usd)
        if slot.qty > 0:
            brow = _bar(frames[slot.code], today)
            if brow is not None and float(brow["close"]) > 0:
                last_valid_usd[slot.code] = float(brow["close"])
        marked = cash_krw
        if slot.qty > 0:
            fx_m = fx_mark(today)
            if fx_m is not None and fx_m > 0 and last_valid_usd[slot.code] > 0:
                marked += last_valid_usd[slot.code] * slot.qty * fx_m
        equity.append(marked)
    rets = pd.Series(equity).pct_change().dropna()
    if len(rets) < MIN_PLACEBO_OBS or float(rets.std()) <= 0:
        return 0.0
    return float(rets.mean() / rets.std() * math.sqrt(252.0))


def _write_reports(args: argparse.Namespace, report: dict[str, Any]) -> None:
    """JSON + Markdown 리포트 기록."""
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(
        json.dumps(report["payload"], indent=2, ensure_ascii=False), encoding="utf-8"
    )
    summary = report["summary"]
    lines = [
        "# H-012 Stage 1 검증 리포트 (IS 2016-08-01 ~ 2023-12-31)",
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
        f"| 1m Signal Spread | {report['spread']:.4%} (n={report['n_sig']}) |",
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
    """게이트 판정까지 끝낸 평가 결과 묶음."""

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
    args: argparse.Namespace, cfg: H012Config, res: _Result
) -> tuple[dict[str, Any], dict[str, Any]]:
    """원장 1행 기록 후 JSON payload와 리포트 dict를 돌려준다."""
    config = {
        "hypothesis_id": "H-012",
        "capital": CAPITAL,
        "asset_etfs": ["SPY", "QQQ", "TLT", "GLD"],
        "baseline_etf": "BIL",
        "benchmark_etf": "102110",
        "fx": "KRW=X",
        "w1": cfg.w1,
        "w2": cfg.w2,
        "w3": cfg.w3,
        "l1": cfg.l1,
        "l2": cfg.l2,
        "l3": cfg.l3,
        "commission_rate": COMMISSION,
        "slippage_rate": SLIPPAGE,
        "fx_roundtrip": FX_HALF * 2,
        "withholding_rate": WITHHOLD,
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
        "hypothesis_id": "H-012",
        "arm": "h012_us_dual_momentum",
        "mode": "is_only",
        "executor_mode": "paper_only",
        "engine_note": "fx_ffill_fix (trial 32 NaN-MTM artifact corrected)",
        "config": config,
        "summary": res.summary.to_dict(),
        "trend_signal_metrics": {
            "spread_1m": round(res.spread, 6),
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
        "hypothesis_id": "H-012",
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
) -> tuple[dict[str, pd.DataFrame], pd.Series, pd.DataFrame, list[pd.Timestamp],
           dict[pd.Timestamp, pd.Timestamp], date, date]:
    """미국·FX·벤치 로드 + OOS 봉인 + 캘린더·예열·실행맵 검증."""
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if start > end:
        raise SystemExit("start must be <= end")
    if end >= OOS_CUTOFF and not args.allow_oos:
        raise SystemExit("OOS evaluation blocked without --allow-oos")
    frames = {code: _load_frame(args.etf_data / f"{code}.pkl", end) for code in CODES}
    fx_raw = _load_frame(args.etf_data / "KRW_FX.pkl", end)
    # 인과 절단(<= end) 이후 과거값 전달로 결측일을 메운다. 미래 참조 없음.
    fx = fx_raw["close"].astype(float).ffill()
    if fx.loc[: pd.Timestamp(start)].dropna().empty:
        raise SystemExit("integrity failed: no finite FX before start")
    bench = _load_frame(args.bench_file, end)
    common = sorted(set.intersection(*(set(frames[code].index) for code in CODES)))
    days = [day for day in common if pd.Timestamp(start) <= day <= pd.Timestamp(end)]
    if not days:
        raise SystemExit("integrity failed: no common trading days")
    for code in CODES:
        warm = frames[code]["adj"].loc[: days[0]]
        if len(warm) < WARMUP_BARS or float(warm.tail(WARMUP_BARS).mean()) <= 0:
            raise SystemExit(f"integrity failed: {code} warmup < 126 on {start}")
    months: dict[tuple[int, int], pd.Timestamp] = {}
    for day in days:
        months[(day.year, day.month)] = day
    month_ends = sorted(months.values())
    pos_of = {day: i for i, day in enumerate(days)}
    exec_map: dict[pd.Timestamp, pd.Timestamp] = {}
    for month_end in month_ends:
        i = pos_of[month_end]
        if i + 1 < len(days):
            exec_map[days[i + 1]] = month_end
    if not exec_map:
        raise SystemExit("integrity failed: no execution days")
    return frames, fx, bench, days, exec_map, start, end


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


def main(argv: Sequence[str] | None = None) -> None:
    """H-012 Stage 1 IS 평가 1회 실행 + 원장 1행 기록."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--etf-data", type=Path, required=True)
    parser.add_argument("--bench-file", type=Path, required=True)
    parser.add_argument("--start", type=str, default="2016-08-01")
    parser.add_argument("--end", type=str, default="2023-12-31")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--json-out", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--allow-oos", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)
    frames, fx, bench, days, exec_map, start, end = _load_inputs(args)
    cfg = H012Config()
    cost = H012Cost()
    base, signals, _ = run_h012(frames, fx, days, exec_map, cfg, cost)
    summary = base.summary
    spread, n_sig = _forward_spread(signals, frames, fx, bench)
    cost2x = H012Cost(
        commission=COMMISSION * 2, slippage=SLIPPAGE * 2, fx_half=FX_HALF * 2
    )
    stressed, _, _ = run_h012(frames, fx, days, exec_map, cfg, cost2x)
    jitters = [
        H012Config(w1=0.6, w2=0.3, w3=0.1),
        H012Config(w1=0.4, w2=0.4, w3=0.2),
        H012Config(l1=15, l2=45, l3=120),
        H012Config(l1=30, l2=90, l3=180),
    ]
    jitter_rets = [
        run_h012(frames, fx, days, exec_map, jcfg, cost)[0].summary.net_return_pct
        for jcfg in jitters
    ]
    placebo_max = max(
        _placebo_sharpe(frames, fx, days, exec_map, cost, seed) for seed in PLACEBO_SEEDS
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
