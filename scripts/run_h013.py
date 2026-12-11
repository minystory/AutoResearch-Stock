"""H-013 CCI(9) 눌림목 Stage 1 검증 러너 (IS 전용, 원장 1행).

동결 명세(`docs/research/h013-cci9-pullback-prereg-20261209.md`)를 그대로
실행한다. 종가 신호 → 익일 시가 체결, 연도별 매도세, OOS 봉인.
"""

from __future__ import annotations

import argparse
import functools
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

from scripts.backfill_pit_flow import ETF_CONTAMINATION_BLOCKLIST, is_krx_common_stock_code
from src.backtest.kr_guard import LIMIT_UP_THRESHOLD, get_sell_tax_rate, is_open_limit_up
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
MAX_NAMES = 10
POS_CAP = 0.15
RISK_PCT = 0.01
REF_GAP = 1.03
EST_COST_RATE = 0.0063
COMMISSION = 0.00015
SLIPPAGE = 0.002
ADTV_MIN = 5_000_000_000.0
PARTICIPATION_CAP = 0.01
FRESH_DAYS = 95
DEBT_MAX = 200.0
CCI_ENTRY = -100.0
CCI_SCALE = 0.015
WILDER_ALPHA = 0.5
RSI_MIN_PERIODS = 2
PLACEBO_SEEDS = (7, 17, 29, 43, 59)
MIN_SHARPE = 0.5
MAX_ABS_MDD_PCT = 25.0
MIN_ALPHA_T_STAT = 2.0
MIN_WFO_STAGE1 = 0.50
WARMUP_BARS = 61
BLOCK_DAYS = 126
PURGE_DAYS = 5
MIN_TRADES = 30
MIN_PLACEBO_OBS = 2
CACHE_SIZE = 256
ADTV_LOOKBACK = 20


def out(line: str) -> None:
    """표준 출력 한 줄 기록."""
    sys.stdout.write(line + "\n")


@dataclass(frozen=True, slots=True)
class H013Config:
    """H-013 동결 파라미터 (사전 등록값)."""

    rsi1: float = 10.0
    stop_mult: float = 2.0
    time_stop_days: int = 15
    time_profit: float = 0.02


@dataclass(frozen=True, slots=True)
class H013Cost:
    """주식 비용 (편도 기준, 매도세는 연도별)."""

    commission: float = COMMISSION
    slippage: float = SLIPPAGE

    def buy_cost(self, price: int, year: int) -> int:
        """매수 체결가 (수수료+슬리피지)."""
        del year
        return int(price * (1.0 + self.commission + self.slippage))

    def sell_cost(self, price: int, year: int) -> int:
        """매도 체결가 (수수료+슬리피지+연도별 매도세)."""
        return int(price * (1.0 - self.commission - self.slippage - get_sell_tax_rate(year)))


@dataclass
class _Slot:
    """개별 종목 보유 상태."""

    code: str = ""
    qty: int = 0
    buy_px: float = 0.0
    avg_cost: float = 0.0
    entry_pos: int = -1
    hmax: float = 0.0
    trail: float = 0.0
    mfe: float = 0.0
    mae: float = 0.0


def _load_frame(path: Path, end: date) -> pd.DataFrame:
    """피클 일봉을 정규화하고 인과 절단(`<= end`) 후 돌려준다."""
    raw = pd.read_pickle(path)
    norm = normalize_datetime_frame_index(raw)
    return norm.loc[norm.index <= pd.Timestamp(end)]


def _load_pit(path: Path) -> dict[str, list[dict[str, Any]]]:
    """분기 PIT JSON을 종목별 available_date 정렬로 적재한다."""
    rows = json.loads(path.read_text(encoding="utf-8"))
    by_code: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_code.setdefault(str(row["code"]), []).append(row)
    for records in by_code.values():
        records.sort(key=lambda r: (str(r["available_date"]), str(r.get("rcept_no", ""))))
    return by_code


def _fund_ok(records: Mapping[str, list[dict[str, Any]]], code: str, day: date) -> bool:
    """최신 공시 기준 OP 흑자·부채비율·신선도 판정."""
    recs = records.get(code)
    if not recs:
        return False
    iso = day.isoformat()
    best = -1
    for i, rec in enumerate(recs):
        if str(rec["available_date"]) <= iso:
            best = i
        else:
            break
    if best < 0:
        return False
    last = recs[best]
    if (day - date.fromisoformat(str(last["available_date"]))).days > FRESH_DAYS:
        return False
    op = last.get("operating_income")
    debt = last.get("debt_ratio")
    if op is None or float(op) <= 0:
        return False
    return not (debt is None or float(debt) > DEBT_MAX)


def _rsi2_wilder(close: pd.Series) -> pd.Series:
    """Wilder 평활 RSI(2). 과거 봉만 사용하므로 인과적이다."""
    delta = close.diff()
    up = delta.clip(lower=0.0)
    down = -delta.clip(upper=0.0)
    avg_up = up.ewm(alpha=WILDER_ALPHA, min_periods=RSI_MIN_PERIODS, adjust=False).mean()
    avg_down = down.ewm(alpha=WILDER_ALPHA, min_periods=RSI_MIN_PERIODS, adjust=False).mean()
    rs = avg_up / avg_down.replace(0.0, np.nan)
    return 100.0 - 100.0 / (1.0 + rs)


def _cci9(df: pd.DataFrame) -> pd.Series:
    """클래식 SMA CCI(9). 과거 봉만 사용하므로 인과적이다."""
    tp = (df["high"] + df["low"] + df["close"]) / 3.0
    sma = tp.rolling(9).mean()
    md = (tp - sma).abs().rolling(9).mean()
    return (tp - sma) / (CCI_SCALE * md)


@functools.lru_cache(maxsize=CACHE_SIZE)
def _indicators(cache_dir: str, code: str, end_iso: str) -> pd.DataFrame:
    """종목 지표표 (MA·RSI·CCI·ATR·ADTV, LRU 캐시)."""
    df = _load_frame(Path(cache_dir) / f"{code}.pkl", date.fromisoformat(end_iso))
    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    prev_close = close.shift(1)
    tr = pd.concat(
        [(high - low).abs(), (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)
    return pd.DataFrame(
        {
            "open": df["open"].astype(float),
            "close": close,
            "high": high,
            "low": low,
            "volume": df["volume"].astype(float),
            "ma5": close.rolling(5).mean(),
            "ma20": close.rolling(20).mean(),
            "ma60": close.rolling(60).mean(),
            "rsi2": _rsi2_wilder(close),
            "cci": _cci9(df),
            "vol_ma20": df["volume"].astype(float).rolling(20).mean(),
            "atr14": tr.rolling(14).mean(),
            "adtv20": (close * df["volume"].astype(float)).rolling(20).mean(),
        }
    )


def _bar(df: pd.DataFrame, day: pd.Timestamp) -> pd.Series | None:
    """해당 일자 봉이 없으면 None."""
    if day not in df.index:
        return None
    return df.loc[day]


def _adv20(frame: pd.DataFrame, day: pd.Timestamp) -> float:
    """해당일 기준 직전 20일 평균 거래대금."""
    sub = frame.loc[:day]
    if len(sub) < ADTV_LOOKBACK:
        return 0.0
    tail = sub.tail(ADTV_LOOKBACK)
    return float((tail["close"] * tail["volume"]).mean())


def _scan_signals(  # noqa: PLR0913, PLR0917
    codes: Sequence[str],
    cache_dir: str,
    days: Sequence[pd.Timestamp],
    bench_ma20: pd.Series,
    bench_close: pd.Series,
    pit: Mapping[str, list[dict[str, Any]]],
    end_iso: str,
    rsi_thr: float,
) -> dict[pd.Timestamp, list[tuple[str, float, float, float]]]:
    """전 종목 신호 스캔. 일자별 (종목, ADTV20, ATR14, 종가) 목록."""
    day_set = set(days)
    signals: dict[pd.Timestamp, list[tuple[str, float, float, float]]] = {}
    for code in codes:
        if not is_krx_common_stock_code(code) or code in ETF_CONTAMINATION_BLOCKLIST:
            continue
        ind = _indicators(cache_dir, code, end_iso)
        sub = ind.loc[ind.index.isin(day_set)]
        if sub.empty:
            continue
        sig = (
            (sub["close"] > sub["ma20"])
            & (sub["ma5"] > sub["ma20"])
            & (sub["ma20"] > sub["ma60"])
            & (sub["ma20"] > sub["ma20"].shift(1))
            & (sub["cci"].shift(1) < CCI_ENTRY)
            & (sub["cci"] >= CCI_ENTRY)
            & (sub["volume"] > sub["vol_ma20"])
            & (sub["close"] > sub["open"])
            & (sub["adtv20"] >= ADTV_MIN)
            & (sub["rsi2"] <= rsi_thr)
        )
        for day in sub.index[sig.fillna(False)]:
            if not (math.isfinite(bench_close.get(day, float("nan")))
                    and math.isfinite(bench_ma20.get(day, float("nan")))):
                continue
            if bench_close.loc[day] <= bench_ma20.loc[day]:
                continue
            if not _fund_ok(pit, code, day.date()):
                continue
            row = sub.loc[day]
            if float(row["atr14"]) <= 0:
                continue
            signals.setdefault(day, []).append(
                (code, float(row["adtv20"]), float(row["atr14"]), float(row["close"]))
            )
    return signals


def _exit_due(  # noqa: PLR0913, PLR0917
    close: float,
    ma20: float,
    atr: float,
    slot: _Slot,
    age_days: int,
    cfg: H013Config,
) -> tuple[ExitReason | None, float]:
    """청산 사유 판정 (손절 > 추세이탈 > 시간손절) + 갱신된 트레일."""
    trail = max(slot.trail, slot.hmax - cfg.stop_mult * atr) if atr > 0 else slot.trail
    if close <= trail:
        return ExitReason.STOP_LOSS, trail
    if close < ma20:
        return ExitReason.TIME_STOP, trail
    if age_days > cfg.time_stop_days and close / slot.buy_px - 1.0 < cfg.time_profit:
        return ExitReason.TIME_STOP, trail
    return None, trail


def _locked_limit_down(prev_close: float, open_px: float) -> bool:
    """하한가 잠금 (매도 불가) 판정."""
    if prev_close <= 0:
        return True
    return (prev_close - open_px) / prev_close >= LIMIT_UP_THRESHOLD


def run_h013(  # noqa: PLR0912, PLR0913, PLR0915, PLR0917
    cache_dir: str,
    days: Sequence[pd.Timestamp],
    signals: Mapping[pd.Timestamp, Sequence[tuple[str, float, float, float]]],
    cost: H013Cost,
    cfg: H013Config,
    end_iso: str,
) -> tuple[BacktestOutput, list[tuple[str, str]], dict[str, int]]:
    """H-013 상태머신 일봉 실행."""
    slots: dict[str, _Slot] = {}
    cash_krw = float(CAPITAL)
    fees = 0.0
    trades: list[TradeRecord] = []
    equity: list[float] = []
    last_valid: dict[str, float] = {}
    entry_signals: list[tuple[str, str]] = []
    skipped = {"halt": 0, "liq": 0, "full": 0, "nolimit": 0, "locked": 0, "stale": 0}
    for pos, today in enumerate(days):
        prev = days[pos - 1] if pos > 0 else None
        if prev is not None:
            for code in list(slots):
                slot = slots[code]
                ind = _indicators(cache_dir, code, end_iso)
                brow = _bar(ind, today)
                if brow is None or float(brow["open"]) <= 0:
                    skipped["halt"] += 1
                    continue
                prev_bar = _bar(ind, prev)
                if prev_bar is None:
                    continue
                prow = ind.loc[prev] if prev in ind.index else None
                if prow is None or bool(prow.isna().any()):
                    continue
                slot.hmax = max(slot.hmax, float(brow["high"]))
                reason, trail = _exit_due(
                    float(prow["close"]),
                    float(prow["ma20"]),
                    float(prow["atr14"]),
                    slot,
                    pos - slot.entry_pos,
                    cfg,
                )
                slot.trail = trail
                if reason is None:
                    slot.mfe = max(slot.mfe, float(brow["high"]) / slot.buy_px - 1.0)
                    slot.mae = min(slot.mae, float(brow["low"]) / slot.buy_px - 1.0)
                    continue
                if _locked_limit_down(float(prev_bar["close"]), float(brow["open"])):
                    skipped["locked"] += 1
                    continue
                px = cost.sell_cost(int(brow["open"]), today.year)
                profit = (px - slot.avg_cost) * slot.qty
                fees += (float(brow["open"]) - px) * slot.qty
                trades.append(
                    TradeRecord(
                        code=code,
                        entry_date=days[slot.entry_pos].date(),
                        exit_date=today.date(),
                        entry_price=int(slot.avg_cost),
                        exit_price=px,
                        exit_reason=reason,
                        return_pct=round((px / slot.avg_cost - 1.0) * 100, 2)
                        if slot.avg_cost > 0
                        else 0.0,
                        profit_krw=int(profit),
                        mfe_pct=round(slot.mfe * 100, 2),
                        mae_pct=round(slot.mae * 100, 2),
                    )
                )
                cash_krw += float(px * slot.qty)
                del slots[code]
            for code in list(slots):
                frame = _indicators(cache_dir, code, end_iso)
                brow = _bar(frame, today)
                if brow is not None and float(brow["close"]) > 0:
                    last_valid[code] = float(brow["close"])
        if prev is not None and prev in signals and len(slots) < MAX_NAMES:
            cands = sorted(signals[prev], key=lambda t: (-t[1], t[0]))
            for code, _adtv, atr, close_d in cands:
                if code in slots or len(slots) >= MAX_NAMES:
                    continue
                frame = _indicators(cache_dir, code, end_iso)
                brow = _bar(frame, today)
                if brow is None or float(brow["open"]) <= 0:
                    skipped["halt"] += 1
                    continue
                if is_open_limit_up(brow, close_d):
                    skipped["nolimit"] += 1
                    continue
                equity_now = cash_krw + sum(
                    last_valid.get(c, 0.0) * s.qty for c, s in slots.items()
                )
                risk = equity_now * RISK_PCT
                ref = close_d * REF_GAP
                stop = ref - cfg.stop_mult * atr
                rps = (ref - stop) + ref * EST_COST_RATE
                if rps <= 0:
                    continue
                qty = int(risk // rps)
                if ref > 0:
                    qty = min(qty, int(POS_CAP * equity_now // ref))
                lot = int(brow["open"])
                if lot <= 0:
                    continue
                qty = min(qty, int(PARTICIPATION_CAP * _adv20(frame, prev) // lot))
                qty = min(qty, int(cash_krw // cost.buy_cost(lot, today.year)))
                if qty <= 0:
                    skipped["liq"] += 1
                    continue
                buy = cost.buy_cost(lot, today.year)
                fees += (buy - lot) * qty
                cash_krw -= float(buy * qty)
                slots[code] = _Slot(
                    code=code,
                    qty=qty,
                    buy_px=float(lot),
                    avg_cost=float(buy),
                    entry_pos=pos,
                    hmax=float(lot),
                    trail=float(lot - cfg.stop_mult * atr),
                    mfe=0.0,
                    mae=0.0,
                )
                entry_signals.append((str(prev.date()), code))
        marked = cash_krw
        for code, slot in slots.items():
            mark_px = last_valid.get(code, 0.0)
            brow = _bar(_indicators(cache_dir, code, end_iso), today)
            if brow is not None and float(brow["close"]) > 0:
                mark_px = float(brow["close"])
                last_valid[code] = mark_px
            marked += mark_px * slot.qty
        equity.append(marked)
    for code, slot in list(slots.items()):
        frame = _indicators(cache_dir, code, end_iso)
        brow = _bar(frame, days[-1])
        if brow is None or float(brow["close"]) <= 0:
            continue
        px = cost.sell_cost(int(brow["close"]), days[-1].year)
        profit = (px - slot.avg_cost) * slot.qty
        fees += (float(brow["close"]) - px) * slot.qty
        trades.append(
            TradeRecord(
                code=code,
                entry_date=days[slot.entry_pos].date(),
                exit_date=days[-1].date(),
                entry_price=int(slot.avg_cost),
                exit_price=px,
                exit_reason=ExitReason.TIME_STOP,
                return_pct=round((px / slot.avg_cost - 1.0) * 100, 2)
                if slot.avg_cost > 0
                else 0.0,
                profit_krw=int(profit),
            )
        )
        cash_krw += float(px * slot.qty)
        del slots[code]
    dates = [day.date() for day in days]
    curve = pd.DataFrame({"equity": equity}, index=pd.DatetimeIndex(list(days)))
    summary = compute_summary(equity, trades, dates, CAPITAL, int(fees))
    if slots:
        skipped["stale"] = len(slots)
    diags = {k: int(v) for k, v in skipped.items()}
    diags["open_positions"] = len(slots)
    return BacktestOutput(summary=summary, equity_curve=curve, trades=trades,
                          diagnostics=diags), entry_signals, diags


def _forward_spread(
    signals: Sequence[tuple[str, str]],
    cache_dir: str,
    end_iso: str,
    bench: pd.DataFrame,
    horizon: int = 5,
) -> tuple[float, int]:
    """진입 신호 후 5거래일 초과수익 평균 (G1 진단)."""
    bench_close = bench["close"].astype(float)
    by_day: dict[pd.Timestamp, list[str]] = {}
    for day_str, code in signals:
        by_day.setdefault(pd.Timestamp(day_str), []).append(code)
    sig_days = sorted(by_day)
    closes: dict[str, pd.Series] = {}
    for _day_str, code in signals:
        if code not in closes:
            closes[code] = _indicators(cache_dir, code, end_iso)["close"]
    vals: list[float] = []
    for i, day in enumerate(sig_days):
        if i + horizon >= len(sig_days):
            continue
        future = sig_days[i + horizon]
        for code in by_day[day]:
            series = closes.get(code)
            if series is None or future not in series.index or day not in series.index:
                continue
            if future not in bench_close.index or day not in bench_close.index:
                continue
            stock_ret = float(series.loc[future] / series.loc[day] - 1.0)
            bench_ret = float(bench_close.loc[future] / bench_close.loc[day] - 1.0)
            vals.append(stock_ret - bench_ret)
    if not vals:
        return 0.0, 0
    return float(sum(vals) / len(vals)), len(vals)


def _placebo_signals(
    signals: Sequence[tuple[str, str]],
    days: Sequence[pd.Timestamp],
    seed: int,
) -> list[tuple[str, str]]:
    """동일 종목·동일 건수를 무작위 일자로 재배치한 플라시보 신호."""
    rng = np.random.default_rng(seed)
    pool = list(days[1:])
    return [(str(rng.choice(pool)), code) for _day_str, code in signals]


def _placebo_sharpe(  # noqa: PLR0912, PLR0913, PLR0915, PLR0917
    cache_dir: str,
    days: Sequence[pd.Timestamp],
    signals: Sequence[tuple[str, str]],
    pit: Mapping[str, list[dict[str, Any]]],
    cost: H013Cost,
    cfg: H013Config,
    seed: int,
    end_iso: str,
) -> float:
    """무작위 시점 진입 플라시보 샤프 (동일 청산·비용)."""
    shuffled = _placebo_signals(signals, days, seed)
    sig_by_day: dict[pd.Timestamp, list[str]] = {}
    for day_str, code in shuffled:
        sig_by_day.setdefault(pd.Timestamp(day_str), []).append(code)
    slots: dict[str, _Slot] = {}
    cash_krw = float(CAPITAL)
    equity = []
    last_valid: dict[str, float] = {}
    for pos, today in enumerate(days):
        prev = days[pos - 1] if pos > 0 else None
        if prev is not None:
            for code in list(slots):
                slot = slots[code]
                ind = _indicators(cache_dir, code, end_iso)
                brow = _bar(ind, today)
                if brow is None or float(brow["open"]) <= 0:
                    continue
                prev_bar = _bar(ind, prev)
                if prev_bar is None:
                    continue
                prow = ind.loc[prev] if prev in ind.index else None
                if prow is None or bool(prow.isna().any()):
                    continue
                reason, trail = _exit_due(
                    float(prow["close"]), float(prow["ma20"]), float(prow["atr14"]),
                    slot, pos - slot.entry_pos, cfg,
                )
                slot.trail = trail
                if reason is None:
                    continue
                if _locked_limit_down(float(prev_bar["close"]), float(brow["open"])):
                    continue
                px = cost.sell_cost(int(brow["open"]), today.year)
                cash_krw += float(px * slot.qty)
                del slots[code]
        if prev is not None and prev in sig_by_day and len(slots) < MAX_NAMES:
            for code in sorted(set(sig_by_day[prev])):
                if code in slots or len(slots) >= MAX_NAMES:
                    continue
                if not _fund_ok(pit, code, prev.date()):
                    continue
                ind = _indicators(cache_dir, code, end_iso)
                brow = _bar(ind, today)
                if brow is None or float(brow["open"]) <= 0:
                    continue
                equity_now = cash_krw + sum(
                    last_valid.get(c, 0.0) * s.qty for c, s in slots.items()
                )
                ref = float(ind.loc[prev]["close"]) * REF_GAP if prev in ind.index else 0.0
                if ref <= 0:
                    continue
                risk = equity_now * RISK_PCT
                atr = float(ind.loc[prev]["atr14"]) if prev in ind.index else 0.0
                rps = (cfg.stop_mult * atr) + ref * EST_COST_RATE
                if rps <= 0:
                    continue
                qty = int(risk // rps)
                lot = int(brow["open"])
                if lot <= 0:
                    continue
                qty = min(qty, int(POS_CAP * equity_now // ref))
                qty = min(qty, int(PARTICIPATION_CAP * _adv20(ind, prev) // lot))
                qty = min(qty, int(cash_krw // cost.buy_cost(lot, today.year)))
                if qty <= 0:
                    continue
                buy = cost.buy_cost(lot, today.year)
                cash_krw -= float(buy * qty)
                slots[code] = _Slot(code=code, qty=qty, buy_px=float(lot),
                                    avg_cost=float(buy), entry_pos=pos,
                                    hmax=float(lot), trail=float(lot - cfg.stop_mult * atr))
        marked = cash_krw
        for code, slot in slots.items():
            mark_px = last_valid.get(code, 0.0)
            brow = _bar(_indicators(cache_dir, code, end_iso), today)
            if brow is not None and float(brow["close"]) > 0:
                mark_px = float(brow["close"])
                last_valid[code] = mark_px
            marked += mark_px * slot.qty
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
        "# H-013 Stage 1 검증 리포트 (IS 2016-05-16 ~ 2023-12-31)",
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
    """게이트 판정까지 끝난 평가 결과 묶음."""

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
    args: argparse.Namespace, cfg: H013Config, res: _Result
) -> tuple[dict[str, Any], dict[str, Any]]:
    """원장 1행 기록 후 JSON payload와 리포트 dict를 돌려준다."""
    config = {
        "hypothesis_id": "H-013",
        "capital": CAPITAL,
        "max_names": MAX_NAMES,
        "pos_cap": POS_CAP,
        "risk_pct": RISK_PCT,
        "rsi1": cfg.rsi1,
        "stop_mult": cfg.stop_mult,
        "time_stop_days": cfg.time_stop_days,
        "time_profit": cfg.time_profit,
        "commission_rate": COMMISSION,
        "slippage_rate": SLIPPAGE,
        "start": args.start,
        "end": args.end,
        "min_sharpe": MIN_SHARPE,
        "max_abs_mdd_pct": MAX_ABS_MDD_PCT,
        "min_alpha_t_stat": MIN_ALPHA_T_STAT,
        "min_stage1_wfo_ratio": MIN_WFO_STAGE1,
        "min_dsr": 0.95,
        "min_trades": MIN_TRADES,
        "block_days": BLOCK_DAYS,
        "purge_days": PURGE_DAYS,
    }
    record = {
        "hypothesis_id": "H-013",
        "arm": "h013_cci9_pullback",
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
        "hypothesis_id": "H-013",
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
) -> tuple[list[str], str, pd.DataFrame, list[pd.Timestamp], dict[str, list[dict[str, Any]]],
           date, date]:
    """주식 파일 목록·벤치·PIT 로드 + OOS 봉인 + 캘린더 검증."""
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if start > end:
        raise SystemExit("start must be <= end")
    if end >= OOS_CUTOFF and not args.allow_oos:
        raise SystemExit("OOS evaluation blocked without --allow-oos")
    codes = sorted(
        path.stem
        for path in Path(args.stocks_dir).glob("*.pkl")
        if is_krx_common_stock_code(path.stem)
        and path.stem not in ETF_CONTAMINATION_BLOCKLIST
    )
    if not codes:
        raise SystemExit("integrity failed: no common-stock codes")
    bench = _load_frame(args.bench_file, end)
    days = [day for day in bench.index if pd.Timestamp(start) <= day <= pd.Timestamp(end)]
    if len(days) < WARMUP_BARS:
        raise SystemExit("integrity failed: bench warmup < 61")
    pit = _load_pit(Path(args.pit_file))
    if not pit:
        raise SystemExit("integrity failed: empty PIT records")
    return codes, args.stocks_dir, bench, days, pit, start, end


def _gates(  # noqa: PLR0913, PLR0917
    summary: Any,
    spread: float,
    stressed_ret: float,
    jitter_rets: Sequence[float],
    placebo_max: float,
    attribution: Mapping[str, object],
    wfo_ratio: float,
) -> tuple[dict[str, bool], list[str]]:
    """7게이트 + 최소거래 판정."""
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
        failures.append("mdd>25%")
    if summary.total_trades < MIN_TRADES:
        failures.append("trades<30")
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
    """H-013 Stage 1 IS 평가 1회 실행 + 원장 1행 기록."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--stocks-dir", type=str, required=True)
    parser.add_argument("--pit-file", type=Path, required=True)
    parser.add_argument("--bench-file", type=Path, required=True)
    parser.add_argument("--start", type=str, default="2016-05-16")
    parser.add_argument("--end", type=str, default="2023-12-31")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--json-out", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--allow-oos", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)
    codes, cache_dir, bench, days, pit, start, end = _load_inputs(args)
    end_iso = end.isoformat()
    bench_close = bench["close"].astype(float)
    bench_ma20 = bench_close.rolling(20).mean()
    cfg = H013Config()
    cost = H013Cost()
    signals = _scan_signals(codes, cache_dir, days, bench_ma20, bench_close, pit, end_iso,
                            cfg.rsi1)
    base, entry_signals, _ = run_h013(cache_dir, days, signals, cost, cfg, end_iso)
    summary = base.summary
    spread, n_sig = _forward_spread(entry_signals, cache_dir, end_iso, bench)
    cost2x = H013Cost(commission=COMMISSION * 2, slippage=SLIPPAGE * 2)
    stressed, _, _ = run_h013(cache_dir, days, signals, cost2x, cfg, end_iso)
    jitters = [
        H013Config(rsi1=8.0),
        H013Config(rsi1=12.0),
        H013Config(stop_mult=1.5, time_stop_days=12, time_profit=0.015),
        H013Config(stop_mult=2.5, time_stop_days=20, time_profit=0.03),
    ]
    jitter_rets = []
    for jcfg in jitters:
        jsignals = _scan_signals(codes, cache_dir, days, bench_ma20, bench_close, pit,
                                 end_iso, jcfg.rsi1)
        out_j, _, _ = run_h013(cache_dir, days, jsignals, cost, jcfg, end_iso)
        jitter_rets.append(out_j.summary.net_return_pct)
    placebo_max = max(
        _placebo_sharpe(cache_dir, days, entry_signals, pit, cost, cfg, seed, end_iso)
        for seed in PLACEBO_SEEDS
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
