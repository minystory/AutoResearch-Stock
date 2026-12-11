"""H-014 주간 CCI(14) 레짐 + 일간 CCI(9) 눌림목 검증 러너 (Stage 1 IS / Stage 2 OOS, 원장 1행).

동결 명세(`docs/research/h014-weekly-cci-pullback-prereg-20261211.md`)를 그대로
실행한다. 완성 주봉 레짐 → 일간 CCI(9) 상향돌파 → 익일 시가 체결, 연도별 매도세,
G0 Pre-Flight, Stage 2 홀드아웃 및 OOS 봉인, 데이터 manifest SHA-256 기록.
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
import math
import pickle
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import structlog

from scripts.backfill_pit_flow import ETF_CONTAMINATION_BLOCKLIST, is_krx_common_stock_code
from src.backtest.kr_guard import LIMIT_UP_THRESHOLD, get_sell_tax_rate, is_open_limit_up
from src.backtest.summary import BacktestOutput, BacktestSummary, TradeRecord, compute_summary
from src.collector.investor_flow import normalize_datetime_frame_index
from src.research import mtf_align
from src.research.allocator_validation import compute_residual_attribution
from src.research.g0_checks import (
    cost_double_count_ok,
    prefix_invariance_ok,
    reentry_gap_ok,
    state_integrity_ok,
)
from src.research.step0_diagnostics import exit_overfit_flag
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
DAILY_CCI_PERIOD = 9
WEEKLY_CCI_PERIOD = 14
MA_PERIOD = 20
ATR_PERIOD = 14
MIN_WEEKLY_BARS = 15
ADTV_LOOKBACK = 20
PLACEBO_SEEDS = (7, 17, 29, 43, 59)
MIN_SHARPE = 0.5
MAX_ABS_MDD_PCT = 25.0
MIN_ALPHA_T_STAT = 2.0
MIN_WFO_STAGE1 = 0.50
STAGE2_MIN_DSR = 0.95
STAGE2_MIN_WFO_RATIO = 5.0 / 8.0
STAGE2_MIN_WFO_BLOCKS = 8
MIN_HOLDOUT_DAYS = 2
WARMUP_BARS = 61
MIN_TRADES = 30
REENTRY_GAP = 1
BLOCK_DAYS = 126
PURGE_DAYS = 5
CACHE_SIZE = 4096
G0_SAMPLE_CODES = 24
G0_MAX_CUTS = 6
FIXED_HORIZONS = (1, 3, 5, 10, 20)
G0_CASH_TOL = 1e-6
SHORT_WEEK_MAX_DAYS = 3
DOW_WEDNESDAY = 2
DOW_FRIDAY = 4
MIN_SHARPE_OBS = 2
TRADING_DAYS_PER_YEAR = 252.0
PCT_SCALE = 100.0
CASH_TOL = 1e-9
ROUND_METRIC_DIGITS = 2
ROUND_RATIO_DIGITS = 4
ROUND_SPREAD_DIGITS = 6
REQUIRED_OHLCV_COLS = frozenset({"open", "high", "low", "close", "volume"})
LOAD_EXCEPTIONS = (
    OSError,
    EOFError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    pickle.UnpicklingError,
)

logger = structlog.get_logger(__name__)


def out(line: str) -> None:
    """표준 출력 한 줄 기록."""
    sys.stdout.write(line + "\n")


@dataclass(frozen=True, slots=True)
class H014Config:
    """H-014 동결 파라미터 (사전 등록값)."""

    weekly_cci_min: float = 0.0
    stop_mult: float = 2.0
    time_stop_days: int = 15
    time_profit: float = 0.02


JITTER_CONFIGS: tuple[H014Config, ...] = (
    H014Config(weekly_cci_min=-20.0),
    H014Config(weekly_cci_min=20.0),
    H014Config(stop_mult=1.5, time_stop_days=12, time_profit=0.015),
    H014Config(stop_mult=2.5, time_stop_days=20, time_profit=0.03),
)


@dataclass(frozen=True, slots=True)
class H014Cost:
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
    """개별 종목 보유 상태 (비용 호출 횟수는 _RunCostTracker가 실측 기록)."""

    code: str = ""
    qty: int = 0
    buy_px: float = 0.0
    avg_cost: float = 0.0
    entry_pos: int = -1
    hmax: float = 0.0
    trail: float = 0.0
    mfe: float = 0.0
    mae: float = 0.0
    entry_cost_n: int = 0
    exit_cost_n: int = 0


@dataclass
class _RunCostTracker:
    """실행 1회 단위 비용 호출 계측기 (G0 cost_double_count_ok 실증용)."""

    cost: H014Cost
    total_buy_calls: int = 0
    total_sell_calls: int = 0

    def quote_buy(self, price: int, year: int) -> int:
        """현금 부족 사전 확인용 비계측 매수가 견적."""
        return self.cost.buy_cost(price, year)

    def buy_fill(self, slot: _Slot, price: int, year: int) -> int:
        """실제 매수 체결 비용 계산 및 슬롯·전역 매수 카운터 증가."""
        px = self.cost.buy_cost(price, year)
        slot.entry_cost_n += 1
        self.total_buy_calls += 1
        return px

    def sell_fill(self, slot: _Slot, price: int, year: int) -> int:
        """실제 매도 체결 비용 계산 및 슬롯·전역 매도 카운터 증가."""
        px = self.cost.sell_cost(price, year)
        slot.exit_cost_n += 1
        self.total_sell_calls += 1
        return px


@dataclass(frozen=True, slots=True)
class _SignalEvent:
    """일간 CCI(9) 돌파 이벤트 (레짐 임계값 필터는 별도 적용)."""

    day: pd.Timestamp
    code: str
    adtv20: float
    atr14: float
    close: float
    weekly_cci: float


@dataclass
class _Trace:
    """G0 검증용 실행 흔적 (현금·익스포저·재진입·실측 비용 호출)."""

    cash: list[float]
    invested: list[float]
    exit_positions: dict[str, list[int]]
    entry_positions: dict[str, list[int]]
    cost_counts: list[tuple[int, int]]
    open_buy_calls: int = 0
    open_sell_calls: int = 0
    total_buy_calls: int = 0
    total_sell_calls: int = 0


def _safe_load_frame(path: Path, end: date) -> tuple[pd.DataFrame | None, str | None]:
    """피클 일봉을 안전 적재·구조 검증·정규화 후 인과 절단(`<= end`)한다.

    손상/비정형 피클은 로깅 후 건너뛰며, pandas 환경 불일치(`NotImplementedError`)는
    즉시 중단되도록 포착하지 않는다.
    """
    try:
        raw = pd.read_pickle(path)
        if not isinstance(raw, pd.DataFrame):
            msg = f"not_dataframe:{type(raw).__name__}"
            raise ValueError(msg)
        missing = sorted(REQUIRED_OHLCV_COLS - set(raw.columns))
        if missing:
            msg = f"missing_columns:{','.join(missing)}"
            raise ValueError(msg)
        if raw.empty:
            return raw.iloc[0:0].copy(), None
        norm = normalize_datetime_frame_index(raw)
        return norm.loc[norm.index <= pd.Timestamp(end)], None
    except LOAD_EXCEPTIONS as exc:
        err = f"{type(exc).__name__}:{exc}"
        logger.warning("corrupt_pickle_skipped", code=path.stem, path=str(path), error=err)
        return None, err


def _load_frame(path: Path, end: date) -> pd.DataFrame:
    """단일 피클 일봉을 로드하고 실패 시 즉시 예외를 발생시킨다."""
    frame, err = _safe_load_frame(path, end)
    if frame is None:
        msg = f"failed to load frame {path}: {err}"
        raise ValueError(msg)
    return frame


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


def _cci(series: pd.Series, period: int) -> pd.Series:
    """클래식 SMA CCI. 과거 봉만 사용하므로 인과적이다."""
    sma = series.rolling(period).mean()
    md = (series - sma).abs().rolling(period).mean()
    return (series - sma) / (CCI_SCALE * md)


def _weekly_regime_and_count(frame: pd.DataFrame) -> tuple[pd.Series, int]:
    """완성 주봉 CCI(14)를 직전 완료 주 값으로 매핑하고 완성 주봉 수를 함께 반환한다."""
    weekly = mtf_align.to_completed_weeks(
        frame[["open", "high", "low", "close", "volume"]].astype(float)
    )
    if weekly.empty:
        return pd.Series(float("nan"), index=frame.index, dtype=float), 0
    weekly_cci = _cci(weekly["close"].astype(float), WEEKLY_CCI_PERIOD)
    mapped = mtf_align.map_prev_completed_week(frame.index, weekly.assign(cci=weekly_cci), "cci")
    return mapped.astype(float), len(weekly)


def _weekly_regime(frame: pd.DataFrame) -> pd.Series:
    """완성 주봉 CCI(14)를 각 일봉에 '직전 완료 주' 값으로 매핑한다."""
    mapped, _n_weeks = _weekly_regime_and_count(frame)
    return mapped


def _build_indicators(frame: pd.DataFrame) -> pd.DataFrame:
    """일봉 OHLCV + MA20·CCI(9)·ATR(14)·ADTV20 지표표를 만든다."""
    close = frame["close"].astype(float)
    high = frame["high"].astype(float)
    low = frame["low"].astype(float)
    volume = frame["volume"].astype(float)
    prev_close = close.shift(1)
    tr = pd.concat(
        [(high - low).abs(), (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)
    tp = (high + low + close) / 3.0
    return pd.DataFrame(
        {
            "open": frame["open"].astype(float),
            "close": close,
            "high": high,
            "low": low,
            "volume": volume,
            "ma20": close.rolling(MA_PERIOD).mean(),
            "cci9": _cci(tp, DAILY_CCI_PERIOD),
            "atr14": tr.rolling(ATR_PERIOD).mean(),
            "adtv20": (close * volume).rolling(ADTV_LOOKBACK).mean(),
        }
    )


@functools.lru_cache(maxsize=CACHE_SIZE)
def _indicators(cache_dir: str, code: str, end_iso: str) -> pd.DataFrame:
    """종목 지표표 (LRU 캐시, 백테스트·플라시보 공용)."""
    frame = _load_frame(Path(cache_dir) / f"{code}.pkl", date.fromisoformat(end_iso))
    return _build_indicators(frame)


def _bar(df: pd.DataFrame, day: pd.Timestamp) -> pd.Series | None:
    """해당 일자 봉이 없으면 None."""
    if day not in df.index:
        return None
    return df.loc[day]


def _price_signal(frame: pd.DataFrame) -> pd.Series:
    """G0 prefix 불변성 검증용 가격 신호 (DART 게이팅 제외)."""
    ind = _build_indicators(frame)
    regime = _weekly_regime(frame)
    signal = (
        regime.notna()
        & (regime > 0.0)
        & (ind["cci9"].shift(1) < CCI_ENTRY)
        & (ind["cci9"] >= CCI_ENTRY)
        & (ind["adtv20"] >= ADTV_MIN)
        & (ind["atr14"] > 0.0)
        & (ind["close"] > 0.0)
    )
    return signal.fillna(False).astype(bool)


def _scan_events(
    codes: Sequence[str],
    cache_dir: str,
    days: Sequence[pd.Timestamp],
    pit: Mapping[str, list[dict[str, Any]]],
    end_iso: str,
) -> tuple[list[_SignalEvent], list[dict[str, str]], int]:
    """전 종목 이벤트 스캔. 레짐 임계값은 그룹화 단계에서, 주간 가드는 주 수 기준으로 적용한다."""
    day_set = set(days)
    end_day = date.fromisoformat(end_iso)
    events: list[_SignalEvent] = []
    corrupt_files: list[dict[str, str]] = []
    readable = 0
    for code in codes:
        if not is_krx_common_stock_code(code) or code in ETF_CONTAMINATION_BLOCKLIST:
            continue
        frame, err = _safe_load_frame(Path(cache_dir) / f"{code}.pkl", end_day)
        if frame is None:
            corrupt_files.append({"code": code, "error": err or "unknown"})
            continue
        readable += 1
        if len(frame) < WARMUP_BARS:
            continue
        ind = _build_indicators(frame)
        regime, n_weeks = _weekly_regime_and_count(frame)
        if n_weeks < MIN_WEEKLY_BARS:
            continue
        cross = (
            (ind["cci9"].shift(1) < CCI_ENTRY)
            & (ind["cci9"] >= CCI_ENTRY)
            & (ind["adtv20"] >= ADTV_MIN)
            & (ind["atr14"] > 0.0)
            & (ind["close"] > 0.0)
        ).fillna(False)
        hits = cross.loc[cross.index.isin(day_set)]
        for day in hits.index[hits]:
            weekly_cci = float(regime.loc[day])
            if not math.isfinite(weekly_cci):
                continue
            if not _fund_ok(pit, code, day.date()):
                continue
            row = ind.loc[day]
            events.append(
                _SignalEvent(
                    day=day,
                    code=code,
                    adtv20=float(row["adtv20"]),
                    atr14=float(row["atr14"]),
                    close=float(row["close"]),
                    weekly_cci=weekly_cci,
                )
            )
    return events, corrupt_files, readable


def _group_signals(
    events: Sequence[_SignalEvent], weekly_cci_min: float
) -> dict[pd.Timestamp, list[tuple[str, float, float, float]]]:
    """주간 레짐 임계값을 적용해 일자별 후보 목록으로 묶는다."""
    grouped: dict[pd.Timestamp, list[tuple[str, float, float, float]]] = {}
    for event in events:
        if event.weekly_cci <= weekly_cci_min:
            continue
        grouped.setdefault(event.day, []).append(
            (event.code, event.adtv20, event.atr14, event.close)
        )
    return grouped


def _locked_limit_down(prev_close: float, open_px: float) -> bool:
    """하한가 잠금 (매도 불가) 판정."""
    if prev_close <= 0:
        return True
    return (prev_close - open_px) / prev_close >= LIMIT_UP_THRESHOLD


def _exit_due(  # noqa: PLR0913, PLR0917
    close: float,
    ma20: float,
    atr: float,
    slot: _Slot,
    age_days: int,
    cfg: H014Config,
) -> tuple[ExitReason | None, float]:
    """청산 사유 판정 (트레일링 > MA20 이탈 > 조건부 시간손절) + 갱신 트레일."""
    trail = max(slot.trail, slot.hmax - cfg.stop_mult * atr) if atr > 0 else slot.trail
    if close <= trail:
        return ExitReason.STOP_LOSS, trail
    if close < ma20:
        return ExitReason.TIME_STOP, trail
    if age_days > cfg.time_stop_days and close / slot.buy_px - 1.0 < cfg.time_profit:
        return ExitReason.TIME_STOP, trail
    return None, trail


def _size_position(  # noqa: PLR0913, PLR0917
    equity_now: float,
    close_d: float,
    atr: float,
    adtv: float,
    open_px: float,
    cfg: H014Config,
) -> int:
    """1% 리스크·15% 종목 상한·1% 참여율 상한으로 수량을 계산한다 (현금 초과는 스킵)."""
    if close_d <= 0 or open_px <= 0 or equity_now <= 0:
        return 0
    risk = equity_now * RISK_PCT
    ref = close_d * REF_GAP
    stop = ref - cfg.stop_mult * atr
    rps = (ref - stop) + ref * EST_COST_RATE
    if rps <= 0:
        return 0
    qty = int(risk // rps)
    qty = min(qty, int(POS_CAP * equity_now // ref))
    qty = min(qty, int(PARTICIPATION_CAP * adtv // open_px))
    return max(qty, 0)


def _record_exit_trade(  # noqa: PLR0913, PLR0917
    trades: list[TradeRecord],
    code: str,
    slot: _Slot,
    entry_day: date,
    exit_day: date,
    sell_px: int,
    raw_px: float,
    reason: ExitReason,
) -> tuple[float, float]:
    """청산 체결을 TradeRecord에 추가하고 손익·수수료를 반환한다."""
    profit = (sell_px - slot.avg_cost) * slot.qty
    fee = (raw_px - sell_px) * slot.qty
    ret_pct = round((sell_px / slot.avg_cost - 1.0) * PCT_SCALE, ROUND_METRIC_DIGITS)
    trades.append(
        TradeRecord(
            code=code,
            entry_date=entry_day,
            exit_date=exit_day,
            entry_price=int(slot.avg_cost),
            exit_price=sell_px,
            exit_reason=reason,
            return_pct=ret_pct if slot.avg_cost > 0 else 0.0,
            profit_krw=int(profit),
            mfe_pct=round(slot.mfe * PCT_SCALE, ROUND_METRIC_DIGITS),
            mae_pct=round(slot.mae * PCT_SCALE, ROUND_METRIC_DIGITS),
        )
    )
    return float(sell_px * slot.qty), float(fee)


def run_h014(  # noqa: PLR0912, PLR0913, PLR0915, PLR0917
    cache_dir: str,
    days: Sequence[pd.Timestamp],
    signals: Mapping[pd.Timestamp, Sequence[tuple[str, float, float, float]]],
    cost: H014Cost,
    cfg: H014Config,
    end_iso: str,
    *,
    cost_tracker: _RunCostTracker | None = None,
) -> tuple[BacktestOutput, list[tuple[str, str]], dict[str, int], _Trace]:
    """H-014 상태머신 일봉 실행 (D 종가 신호 -> D+1 시가 체결)."""
    tracker = cost_tracker if cost_tracker is not None else _RunCostTracker(cost=cost)
    slots: dict[str, _Slot] = {}
    cash_krw = float(CAPITAL)
    fees = 0.0
    trades: list[TradeRecord] = []
    equity_hist: list[float] = []
    cash_hist: list[float] = []
    invested_hist: list[float] = []
    last_valid: dict[str, float] = {}
    entry_signals: list[tuple[str, str]] = []
    last_exit_pos: dict[str, int] = {}
    exit_pos_by_code: dict[str, list[int]] = {}
    entry_pos_by_code: dict[str, list[int]] = {}
    cost_counts: list[tuple[int, int]] = []
    skipped = {
        "halt": 0,
        "liq": 0,
        "full": 0,
        "nolimit": 0,
        "locked": 0,
        "stale": 0,
        "cash": 0,
        "gap": 0,
    }
    for pos, today in enumerate(days):
        prev = days[pos - 1] if pos > 0 else None
        if prev is not None:
            for code in list(slots):
                slot = slots[code]
                ind = _indicators(cache_dir, code, end_iso)
                brow = _bar(ind, today)
                if (
                    brow is None
                    or not math.isfinite(float(brow["open"]))
                    or float(brow["open"]) <= 0
                ):
                    skipped["halt"] += 1
                    continue
                if prev not in ind.index:
                    continue
                prow = ind.loc[prev]
                if bool(prow[["close", "high", "low", "ma20", "atr14"]].isna().any()):
                    continue
                slot.hmax = max(slot.hmax, float(prow["high"]))
                slot.mfe = max(slot.mfe, float(prow["high"]) / slot.buy_px - 1.0)
                slot.mae = min(slot.mae, float(prow["low"]) / slot.buy_px - 1.0)
                reason, trail = _exit_due(
                    float(prow["close"]),
                    float(prow["ma20"]),
                    float(prow["atr14"]),
                    slot,
                    pos - 1 - slot.entry_pos,  # 신호일(D=prev) 기준 보유일수 (prereg §4)
                    cfg,
                )
                slot.trail = trail
                if reason is None:
                    continue
                if _locked_limit_down(float(prow["close"]), float(brow["open"])):
                    skipped["locked"] += 1
                    continue
                px = tracker.sell_fill(slot, int(brow["open"]), today.year)
                proceeds, fee = _record_exit_trade(
                    trades,
                    code,
                    slot,
                    days[slot.entry_pos].date(),
                    today.date(),
                    px,
                    float(brow["open"]),
                    reason,
                )
                fees += fee
                cash_krw += proceeds
                cost_counts.append((slot.entry_cost_n, slot.exit_cost_n))
                last_exit_pos[code] = pos
                exit_pos_by_code.setdefault(code, []).append(pos)
                last_valid.pop(code, None)
                del slots[code]
        if prev is not None and prev in signals:
            cands = sorted(signals[prev], key=lambda t: (-t[1], t[0]))
            for code, adtv, atr, close_d in cands:
                if len(slots) >= MAX_NAMES:
                    skipped["full"] += 1
                    break
                if code in slots:
                    continue
                last_exit = last_exit_pos.get(code)
                if last_exit is not None and pos - last_exit < REENTRY_GAP:
                    skipped["gap"] += 1
                    continue
                frame = _indicators(cache_dir, code, end_iso)
                brow = _bar(frame, today)
                if (
                    brow is None
                    or not math.isfinite(float(brow["open"]))
                    or float(brow["open"]) <= 0
                ):
                    skipped["halt"] += 1
                    continue
                if is_open_limit_up(brow, close_d):
                    skipped["nolimit"] += 1
                    continue
                equity_now = cash_krw + sum(
                    last_valid.get(c, s.buy_px) * s.qty for c, s in slots.items()
                )
                lot = int(brow["open"])
                qty = _size_position(equity_now, close_d, atr, adtv, float(lot), cfg)
                if qty <= 0:
                    skipped["liq"] += 1
                    continue
                quote_buy = tracker.quote_buy(lot, today.year)
                if quote_buy * qty > cash_krw + CASH_TOL:
                    skipped["cash"] += 1
                    continue
                slot = _Slot(
                    code=code,
                    qty=qty,
                    buy_px=float(lot),
                    entry_pos=pos,
                    hmax=float(lot),
                    trail=float(lot - cfg.stop_mult * atr),
                )
                buy = tracker.buy_fill(slot, lot, today.year)
                slot.avg_cost = float(buy)
                fees += (buy - lot) * qty
                cash_krw -= float(buy * qty)
                slots[code] = slot
                last_valid[code] = float(lot)
                entry_pos_by_code.setdefault(code, []).append(pos)
                entry_signals.append((str(prev.date()), code))
        invested = 0.0
        for code, slot in slots.items():
            mark_px = last_valid.get(code, slot.buy_px)
            brow = _bar(_indicators(cache_dir, code, end_iso), today)
            if (
                brow is not None
                and math.isfinite(float(brow["close"]))
                and float(brow["close"]) > 0
            ):
                mark_px = float(brow["close"])
                last_valid[code] = mark_px
            invested += mark_px * slot.qty
        equity_hist.append(cash_krw + invested)
        cash_hist.append(cash_krw)
        invested_hist.append(invested)
    for code, slot in list(slots.items()):
        brow = _bar(_indicators(cache_dir, code, end_iso), days[-1])
        if brow is None or not math.isfinite(float(brow["close"])) or float(brow["close"]) <= 0:
            skipped["stale"] += 1
            continue
        px = tracker.sell_fill(slot, int(brow["close"]), days[-1].year)
        proceeds, fee = _record_exit_trade(
            trades,
            code,
            slot,
            days[slot.entry_pos].date(),
            days[-1].date(),
            px,
            float(brow["close"]),
            ExitReason.TIME_STOP,
        )
        fees += fee
        cash_krw += proceeds
        cost_counts.append((slot.entry_cost_n, slot.exit_cost_n))
        exit_pos_by_code.setdefault(code, []).append(len(days) - 1)
        last_valid.pop(code, None)
        del slots[code]
    if equity_hist:
        residual = sum(last_valid.get(c, s.buy_px) * s.qty for c, s in slots.items())
        equity_hist[-1] = cash_krw + residual
        cash_hist[-1] = cash_krw
        invested_hist[-1] = residual
    dates = [day.date() for day in days]
    curve = pd.DataFrame({"equity": equity_hist}, index=pd.DatetimeIndex(list(days)))
    summary = compute_summary(equity_hist, trades, dates, CAPITAL, int(fees))
    diags = {k: int(v) for k, v in skipped.items()}
    diags["open_positions"] = len(slots)
    output = BacktestOutput(
        summary=summary,
        equity_curve=curve,
        trades=trades,
        invested=tuple(invested_hist),
        diagnostics=diags,
    )
    trace = _Trace(
        cash=cash_hist,
        invested=invested_hist,
        exit_positions=exit_pos_by_code,
        entry_positions=entry_pos_by_code,
        cost_counts=cost_counts,
        open_buy_calls=sum(s.entry_cost_n for s in slots.values()),
        open_sell_calls=sum(s.exit_cost_n for s in slots.values()),
        total_buy_calls=tracker.total_buy_calls,
        total_sell_calls=tracker.total_sell_calls,
    )
    return output, entry_signals, diags, trace


def _forward_spread(  # noqa: PLR0913, PLR0917
    signals: Sequence[tuple[str, str]],
    cache_dir: str,
    end_iso: str,
    bench: pd.DataFrame,
    days: Sequence[pd.Timestamp],
    horizon: int = 5,
) -> tuple[float, int]:
    """진입 신호 후 실행 시점(D+1 시가 -> D+1+5 종가) 초과수익 평균 (G1 진단)."""
    if not signals:
        return 0.0, 0
    bench_open = bench["open"].astype(float)
    bench_close = bench["close"].astype(float)
    day_pos = {day: i for i, day in enumerate(days)}
    by_code: dict[str, list[pd.Timestamp]] = {}
    for day_str, code in signals:
        by_code.setdefault(code, []).append(pd.Timestamp(day_str))
    vals: list[float] = []
    for code, sig_days in by_code.items():
        ind = _indicators(cache_dir, code, end_iso)
        opens = ind["open"]
        closes = ind["close"]
        for day in sig_days:
            pos = day_pos.get(day)
            if pos is None or pos + 1 + horizon >= len(days):
                continue
            entry_day = days[pos + 1]
            future = days[pos + 1 + horizon]
            if entry_day not in opens.index or future not in closes.index:
                continue
            if entry_day not in bench_open.index or future not in bench_close.index:
                continue
            s_entry = float(opens.loc[entry_day])
            s_exit = float(closes.loc[future])
            b_entry = float(bench_open.loc[entry_day])
            b_exit = float(bench_close.loc[future])
            if not all(math.isfinite(v) and v > 0 for v in (s_entry, s_exit, b_entry, b_exit)):
                continue
            vals.append((s_exit / s_entry - 1.0) - (b_exit / b_entry - 1.0))
    if not vals:
        return 0.0, 0
    return float(sum(vals) / len(vals)), len(vals)


def _fixed_horizon_diag(
    entry_signals: Sequence[tuple[str, str]],
    cache_dir: str,
    end_iso: str,
    horizons: Sequence[int] = FIXED_HORIZONS,
) -> dict[int, dict[str, float | int]]:
    """청산식 미적용 고정호라이즌 진단 (진입가=D+1 시가, Step0 정의와 동일)."""
    by_code: dict[str, list[pd.Timestamp]] = {}
    for day_str, code in entry_signals:
        by_code.setdefault(code, []).append(pd.Timestamp(day_str))
    bucket: dict[int, list[float]] = {int(h): [] for h in horizons}
    for code, sig_days in by_code.items():
        ind = _indicators(cache_dir, code, end_iso)
        pos_of = {day: i for i, day in enumerate(ind.index)}
        opens = ind["open"]
        closes = ind["close"]
        for day in sig_days:
            i = pos_of.get(day)
            if i is None or i + 1 >= len(ind):
                continue
            entry_px = float(opens.iloc[i + 1])
            if not math.isfinite(entry_px) or entry_px <= 0:
                continue
            for horizon in horizons:
                j = i + 1 + int(horizon)
                if j >= len(ind):
                    continue
                exit_px = float(closes.iloc[j])
                if math.isfinite(exit_px) and exit_px > 0:
                    bucket[int(horizon)].append(exit_px / entry_px - 1.0)
    result: dict[int, dict[str, float | int]] = {}
    for horizon, values in bucket.items():
        if values:
            result[horizon] = {
                "mean": float(np.mean(values)),
                "median": float(np.median(values)),
                "n": len(values),
            }
        else:
            result[horizon] = {"mean": float("nan"), "median": float("nan"), "n": 0}
    return result


def _raw_sharpe(equity_curve: pd.DataFrame) -> float:
    """비반올림 일간 수익률 연율화 Sharpe 비율을 계산한다."""
    if equity_curve.empty or "equity" not in equity_curve.columns:
        return 0.0
    rets = equity_curve["equity"].astype(float).pct_change().dropna()
    if len(rets) < MIN_SHARPE_OBS:
        return 0.0
    std = float(rets.std())
    if not math.isfinite(std) or std <= 0.0:
        return 0.0
    return float(rets.mean() / std * math.sqrt(TRADING_DAYS_PER_YEAR))


def _placebo_signals(
    signals: Sequence[tuple[str, str]],
    days: Sequence[pd.Timestamp],
    seed: int,
) -> list[tuple[str, str]]:
    """동일 종목·동일 건수를 익일 체결 가능한 무작위 일자(`days[:-1]`)로 재배치한다."""
    rng = np.random.default_rng(seed)
    pool = list(days[:-1])
    if not pool:
        return []
    return [(str(rng.choice(pool)), code) for _day_str, code in signals]


def _placebo_sharpe(  # noqa: PLR0913, PLR0917
    cache_dir: str,
    days: Sequence[pd.Timestamp],
    signals: Sequence[tuple[str, str]],
    cost: H014Cost,
    cfg: H014Config,
    seed: int,
    end_iso: str,
) -> float:
    """무작위 시점 진입 플라시보 미반올림 샤프 (동일 실행 엔진·비용 재사용)."""
    shuffled = _placebo_signals(signals, days, seed)
    day_set = set(days)
    grouped: dict[pd.Timestamp, list[tuple[str, float, float, float]]] = {}
    for day_str, code in shuffled:
        day = pd.Timestamp(day_str)
        if day not in day_set:
            continue
        ind = _indicators(cache_dir, code, end_iso)
        if day not in ind.index:
            continue
        row = ind.loc[day]
        if bool(row[["close", "atr14", "adtv20"]].isna().any()):
            continue
        if float(row["atr14"]) <= 0 or float(row["adtv20"]) < ADTV_MIN:
            continue
        grouped.setdefault(day, []).append(
            (code, float(row["adtv20"]), float(row["atr14"]), float(row["close"]))
        )
    output, _signals, _diags, _trace = run_h014(cache_dir, days, grouped, cost, cfg, end_iso)
    return _raw_sharpe(output.equity_curve)


def _g0_cuts(index: pd.DatetimeIndex) -> list[int]:
    """수요일·금요일·단축 주 마지막 날을 포함한 G0 절단점 목록 (`iloc[:cut]` 기준)."""
    n = len(index)
    lo = max(WARMUP_BARS, 1)
    cuts: set[int] = set()
    for fraction in (0.25, 0.5, 0.75):
        cut = int(n * fraction)
        if lo < cut < n:
            cuts.add(cut)
    for dow in (DOW_WEDNESDAY, DOW_FRIDAY):
        for i in range(lo, n - 1):
            if index[i].day_of_week == dow:
                cuts.add(i + 1)
                break
    iso = index.isocalendar()
    counts = iso.groupby(["year", "week"]).size()
    short_weeks = set(counts[counts <= SHORT_WEEK_MAX_DAYS].index)
    for i in range(n - 2, lo, -1):
        current = (index[i].isocalendar().year, index[i].isocalendar().week)
        nxt = index[i + 1]
        next_key = (nxt.isocalendar().year, nxt.isocalendar().week)
        if current != next_key and current in short_weeks:
            cuts.add(i + 1)
            break
    return sorted(cut for cut in cuts if lo < cut < n)[:G0_MAX_CUTS]


def _g0_checks(
    cache_dir: str, codes: Sequence[str], end_iso: str
) -> tuple[dict[str, tuple[bool, str]], list[dict[str, str]]]:
    """G0 Pre-Flight prefix 불변성 점검 (표본 종목 기반, 손상 피클 안전 스킵)."""
    results: dict[str, tuple[bool, str]] = {}
    end = date.fromisoformat(end_iso)
    step = max(1, len(codes) // G0_SAMPLE_CODES)
    sample = list(codes[::step])[:G0_SAMPLE_CODES]
    prefix_ok = True
    prefix_reason = "ok"
    checked = 0
    corrupt: list[dict[str, str]] = []
    for code in sample:
        path = Path(cache_dir) / f"{code}.pkl"
        if not path.exists():
            continue
        frame, err = _safe_load_frame(path, end)
        if frame is None:
            corrupt.append({"code": code, "error": err or "unknown"})
            continue
        if len(frame) < WARMUP_BARS + MIN_WEEKLY_BARS:
            continue
        cuts = _g0_cuts(frame.index)
        if not cuts:
            continue
        ok, reason = prefix_invariance_ok(_price_signal, frame, cuts)
        checked += 1
        if not ok:
            prefix_ok = False
            prefix_reason = f"{code}:{reason}"
            break
    if checked == 0:
        results["prefix_invariance_ok"] = (False, "no_eligible_sample")
    else:
        results["prefix_invariance_ok"] = (prefix_ok, prefix_reason)
    return results, corrupt


def _verify_g0(trace: _Trace) -> dict[str, tuple[bool, str]]:
    """실행 흔적 기반 G0 3종 (현금·실측 비용 호출·재진입) 판정."""
    results: dict[str, tuple[bool, str]] = {}
    equity = [cash + invested for cash, invested in zip(trace.cash, trace.invested, strict=True)]
    results["state_integrity_ok"] = state_integrity_ok(
        equity, trace.cash, trace.invested, tol=G0_CASH_TOL
    )
    cost_ok, cost_reason = cost_double_count_ok(trace.cost_counts)
    if cost_ok:
        closed_buys = sum(entry_n for entry_n, _ in trace.cost_counts)
        closed_sells = sum(exit_n for _, exit_n in trace.cost_counts)
        if (
            closed_buys + trace.open_buy_calls != trace.total_buy_calls
            or closed_sells != trace.total_sell_calls
            or trace.open_sell_calls != 0
        ):
            cost_ok = False
            cost_reason = (
                f"cost_call_mismatch:buy={closed_buys}+{trace.open_buy_calls}"
                f"!={trace.total_buy_calls},sell={closed_sells}+{trace.open_sell_calls}"
                f"!={trace.total_sell_calls}"
            )
    results["cost_double_count_ok"] = (cost_ok, cost_reason)
    reentry_ok = True
    reentry_reason = "ok"
    for code, exits in trace.exit_positions.items():
        entries = trace.entry_positions.get(code, [])
        ok, reason = reentry_gap_ok(exits, entries, REENTRY_GAP)
        if not ok:
            reentry_ok = False
            reentry_reason = f"{code}:{reason}"
            break
    results["reentry_gap_ok"] = (reentry_ok, reentry_reason)
    return results


def _sha256_file(path: Path) -> tuple[str, int]:
    """파일의 SHA-256 해시와 바이트 크기를 반환한다."""
    with path.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    return digest, path.stat().st_size


def _git_commit() -> str:
    """현재 Git HEAD의 단축 커밋 해시를 안전하게 조회한다."""
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return proc.stdout.strip() or "unknown"


def _build_data_manifest(
    codes: Sequence[str],
    cache_dir: str,
    pit_file: Path,
    bench_file: Path,
    corrupt_files: Sequence[Mapping[str, str]],
) -> dict[str, Any]:
    """PIT·벤치마크·종목 피클 전체의 SHA-256 데이터 manifest를 생성한다."""
    pit_sha, pit_bytes = _sha256_file(pit_file)
    pit_manifest_path = pit_file.with_suffix(".manifest.json")
    if pit_manifest_path.exists():
        meta = json.loads(pit_manifest_path.read_text(encoding="utf-8"))
        expected_sha = meta.get("sha256")
        if expected_sha and expected_sha != pit_sha:
            msg = f"PIT manifest sha256 mismatch: {pit_manifest_path}"
            raise SystemExit(msg)
    bench_sha, bench_bytes = _sha256_file(bench_file)
    stock_entries: list[dict[str, Any]] = []
    total_bytes = 0
    root = Path(cache_dir)
    for code in sorted(codes):
        pkl_path = root / f"{code}.pkl"
        try:
            sha, size = _sha256_file(pkl_path)
            total_bytes += size
            stock_entries.append({"code": code, "bytes": size, "sha256": sha})
        except OSError as exc:
            stock_entries.append({"code": code, "bytes": 0, "sha256": None, "error": str(exc)})
    stocks_manifest_sha256 = hashlib.sha256(
        json.dumps(stock_entries, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).hexdigest()
    return {
        "pit_file": {"name": pit_file.name, "sha256": pit_sha, "bytes": pit_bytes},
        "bench_file": {"name": bench_file.name, "sha256": bench_sha, "bytes": bench_bytes},
        "stocks_dir": {
            "name": root.name,
            "file_count": len(stock_entries),
            "total_bytes": total_bytes,
            "manifest_sha256": stocks_manifest_sha256,
        },
        "corrupt_files": list(corrupt_files),
    }


def _has_passed_stage1(ledger_path: Path, hypothesis_id: str) -> bool:
    """원장에 해당 가설의 Stage 1 통과 이력이 존재하는지 확인한다."""
    if not ledger_path.exists():
        return False
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("hypothesis_id") == hypothesis_id and row.get("stage1_passed") is True:
            return True
    return False


def _stage1_fingerprint(ledger_path: Path, hypothesis_id: str) -> str | None:
    """Stage 1 통과 원장 행의 strategy_fingerprint를 반환한다 (없으면 None)."""
    if not ledger_path.exists():
        return None
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line) if line.strip() else {}
        except json.JSONDecodeError:
            continue
        if row.get("hypothesis_id") == hypothesis_id and row.get("stage1_passed") is True:
            return str(row.get("strategy_fingerprint"))
    return None


def _strategy_fingerprint(cfg: H014Config) -> str:
    """동결 전략 규칙만의 SHA-256 (기간·stage2 제외)."""
    return hashlib.sha256(
        json.dumps(_frozen_strategy_config(cfg), sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()


def _write_reports(args: argparse.Namespace, report: dict[str, Any]) -> None:
    """JSON + Markdown 리포트 기록."""
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(
        json.dumps(_json_safe(report["payload"]), indent=2, ensure_ascii=False, allow_nan=False),
        encoding="utf-8",
    )
    summary = report["summary"]
    diags = report["diagnostics"]
    stage_label = "Stage 2 OOS" if report["stage2_mode"] else "Stage 1 IS"
    lines = [
        f"# H-014 {stage_label} 검증 리포트 ({report['start']} ~ {report['end']})",
        "",
        f"- Mode: `{report['mode']}`",
        f"- Stage 1 Passed: `{report['stage1']}`",
        f"- Stage 2 Passed: `{report['stage2']}`",
        f"- Not Tested: `{report['not_tested']}`",
        f"- n_trials: `{report['n_trials']}` (원장 총 `{report['ledger_total']}`행)",
        f"- DSR: `{report['dsr']:.4f}`",
        f"- Git Commit: `{report['git_commit']}`",
        f"- Config Fingerprint: `{report['config_fingerprint']}`",
        f"- Strategy Fingerprint: `{report['strategy_fingerprint']}`",
        f"- G0: `{report['g0']}`",
        "",
        "## 핵심 지표",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Net Return (%) | {summary.net_return_pct:.2f} |",
        f"| CAGR (%) | {summary.cagr_pct:.2f} |",
        f"| Sharpe (summary / raw) | {summary.sharpe_ratio:.2f} / {report['raw_sharpe']:.4f} |",
        f"| MDD (%) | {summary.max_drawdown_pct:.2f} |",
        f"| Total Trades | {summary.total_trades} |",
        f"| Fees (KRW) | {summary.total_fees_krw} |",
        f"| 5d Execution Spread | {report['spread']:.4%} (n={report['n_sig']}) |",
        f"| Signal Days / Entry Signals | {report['signal_days']} / {report['entry_signals']} |",
        f"| Cost 2x Net (%) | {report['stressed_ret']:.2f} |",
        (
            f"| Placebo (raw Sharpe) | strat {report['raw_sharpe']:.4f}"
            f" vs max {report['placebo_max']:.4f} |"
        ),
        f"| Alpha ann | {report['alpha_ann']} |",
        f"| Alpha t | {report['alpha_t']} |",
        f"| Block WFO | {report['wfo_ratio']:.4f} ({report['wfo_pos']}/{report['wfo_n']}) |",
        "",
        "## 게이트 및 진단",
        "",
        f"- G1: `{report['gates']['g1_spread']}`, G2: `{report['gates']['g2_risk']}`",
        f"- G3: `{report['gates']['g3_cost2x']}`, G4: `{report['gates']['g4_jitter']}`",
        f"- G5: `{report['gates']['g5_placebo']}`, G6: `{report['gates']['g6_alpha']}`",
        f"- G7: `{report['gates']['g7_wfo']}`",
        f"- Jitters: `{report['jitters']}`",
        f"- Fixed Horizons: `{report['fixed_horizons']}`",
        f"- exit_overfit_flag: `{report['exit_overfit_flag']}`",
        f"- Diagnostics: `{diags}`",
        f"- Data Manifest: `{report['data_manifest']}`",
        f"- Failures: `{report['failures']}`",
    ]
    if report["stage2_failures"]:
        lines.append(f"- Stage 2 Failures: `{report['stage2_failures']}`")
    if diags.get("stale", 0) > 0 or diags.get("open_positions", 0) > 0:
        lines.append(
            f"- 미평가 잔존 경고: stale={diags.get('stale', 0)}, "
            f"open_positions={diags.get('open_positions', 0)} "
            "(최종일 종가 부재로 강제청산 보류)"
        )
    corrupt_files = report["data_manifest"].get("corrupt_files", [])
    if corrupt_files:
        lines.append(f"- 손상 피클 스킵 ({len(corrupt_files)}건): `{corrupt_files}`")
    holdout = report.get("holdout_summary")
    if report["stage2_mode"]:
        lines.extend(["", "## Stage 2 홀드아웃 (OOS 단독)", ""])
        if holdout is None:
            lines.append("- Holdout Summary: `N/A` (평가 가능 거래일 부족)")
        else:
            lines.extend(
                [
                    "| Metric | Value |",
                    "|---|---|",
                    f"| Net Return (%) | {holdout.net_return_pct:.2f} |",
                    f"| CAGR (%) | {holdout.cagr_pct:.2f} |",
                    f"| Sharpe | {holdout.sharpe_ratio:.2f} |",
                    f"| MDD (%) | {holdout.max_drawdown_pct:.2f} |",
                    f"| Total Trades | {holdout.total_trades} |",
                    f"| Fees (KRW) | {holdout.total_fees_krw} |",
                ]
            )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _json_safe(value: object) -> object:
    """비유한 실수(NaN/Inf)를 None으로 치환해 엄격한 JSON 직렬화를 보장한다."""
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        num = float(value)
        return num if math.isfinite(num) else None
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


@dataclass
class _Result:
    """게이트 판정까지 끝난 평가 결과 묶음."""

    summary: Any
    raw_sharpe: float
    stressed_ret: float
    jitter_rets: list[float]
    jitter_sharpes: list[float]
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
    stage2: bool
    stage2_mode: bool
    stage2_failures: list[str]
    not_tested: list[str]
    holdout_summary: BacktestSummary | None
    n_trials: int
    dsr: float
    years: float
    g0: dict[str, tuple[bool, str]]
    fixed_horizons: dict[int, dict[str, float | int]]
    exit_overfit: bool
    n_events: int
    n_base_events: int
    signal_days: int
    entry_signals_count: int
    diagnostics: dict[str, int]
    data_manifest: dict[str, Any]
    git_commit: str
    placebo_pool_size: int = 0
    corrupt_count: int = 0
    holdout_g0: dict[str, tuple[bool, str]] = field(default_factory=dict)


def _frozen_strategy_config(cfg: H014Config) -> dict[str, Any]:
    """기간·실행 모드를 제외한 순수 동결 전략 규칙 설정 사전."""
    return {
        "hypothesis_id": "H-014",
        "capital": CAPITAL,
        "max_names": MAX_NAMES,
        "pos_cap": POS_CAP,
        "risk_pct": RISK_PCT,
        "ref_gap": REF_GAP,
        "est_cost_rate": EST_COST_RATE,
        "weekly_cci_min": cfg.weekly_cci_min,
        "weekly_cci_period": WEEKLY_CCI_PERIOD,
        "daily_cci_period": DAILY_CCI_PERIOD,
        "cci_entry": CCI_ENTRY,
        "cci_scale": CCI_SCALE,
        "ma_period": MA_PERIOD,
        "atr_period": ATR_PERIOD,
        "adtv_lookback": ADTV_LOOKBACK,
        "adtv_min": ADTV_MIN,
        "participation_cap": PARTICIPATION_CAP,
        "fresh_days": FRESH_DAYS,
        "debt_max": DEBT_MAX,
        "warmup_bars": WARMUP_BARS,
        "min_weekly_bars": MIN_WEEKLY_BARS,
        "stop_mult": cfg.stop_mult,
        "time_stop_days": cfg.time_stop_days,
        "time_profit": cfg.time_profit,
        "commission_rate": COMMISSION,
        "slippage_rate": SLIPPAGE,
        "reentry_gap": REENTRY_GAP,
        "min_sharpe": MIN_SHARPE,
        "max_abs_mdd_pct": MAX_ABS_MDD_PCT,
        "min_alpha_t_stat": MIN_ALPHA_T_STAT,
        "min_stage1_wfo_ratio": MIN_WFO_STAGE1,
        "min_dsr": STAGE2_MIN_DSR,
        "min_trades": MIN_TRADES,
        "block_days": BLOCK_DAYS,
        "purge_days": PURGE_DAYS,
    }


def _append_ledger(
    args: argparse.Namespace, cfg: H014Config, res: _Result
) -> tuple[dict[str, Any], dict[str, Any]]:
    """원장 1행 기록 후 JSON payload와 리포트 dict를 돌려준다."""
    strategy_cfg = _frozen_strategy_config(cfg)
    config = {
        **strategy_cfg,
        "start": args.start,
        "end": args.end,
        "stage2": bool(args.stage2),
        "allow_oos": bool(args.allow_oos),
    }
    strategy_fingerprint = _strategy_fingerprint(cfg)
    config_fingerprint = hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    mode = "oos_holdout" if res.stage2_mode else "is_only"
    diags = {**res.diagnostics, "corrupt_files": res.corrupt_count}
    measured_failures = (
        list(res.failures) + list(res.stage2_failures) if res.stage2_mode else list(res.failures)
    )
    record: dict[str, Any] = {
        "hypothesis_id": "H-014",
        "arm": "h014_weekly_cci_pullback",
        "mode": mode,
        "executor_mode": "paper_only",
        "git_commit": res.git_commit,
        "config": config,
        "config_fingerprint": config_fingerprint,
        "strategy_fingerprint": strategy_fingerprint,
        "data_manifest": res.data_manifest,
        "summary": res.summary.to_dict(),
        "holdout_summary": (
            res.holdout_summary.to_dict() if res.holdout_summary is not None else None
        ),
        "diagnostics": diags,
        "signal_diagnostics": {
            "events_total": res.n_events,
            "base_events": res.n_base_events,
            "signal_days": res.signal_days,
            "entry_signals_count": res.entry_signals_count,
            "spread_observations": res.n_sig,
        },
        "g0": {key: {"passed": value[0], "detail": value[1]} for key, value in res.g0.items()},
        "trend_signal_metrics": {
            "spread_5d_exec": round(res.spread, ROUND_SPREAD_DIGITS),
            "n_signals": res.n_sig,
            "passed": res.gates["g1_spread"],
        },
        "fixed_horizon_returns": _json_safe(
            {str(key): value for key, value in res.fixed_horizons.items()}
        ),
        "exit_overfit_flag": res.exit_overfit,
        "cost_2x_net_return_pct": res.stressed_ret,
        "jitters": [
            {
                "net_return_pct": round(ret, ROUND_METRIC_DIGITS),
                "sharpe": round(sharpe, ROUND_METRIC_DIGITS),
            }
            for ret, sharpe in zip(res.jitter_rets, res.jitter_sharpes, strict=True)
        ],
        "placebo_metrics": {
            "strategy_sharpe": res.summary.sharpe_ratio,
            "strategy_sharpe_raw": round(res.raw_sharpe, ROUND_RATIO_DIGITS),
            "max_placebo_sharpe": round(res.placebo_max, ROUND_METRIC_DIGITS),
            "max_placebo_sharpe_raw": round(res.placebo_max, ROUND_RATIO_DIGITS),
            "pool_size": res.placebo_pool_size,
            "seeds": list(PLACEBO_SEEDS),
        },
        "residual_alpha": {
            "alpha_annualized": res.attribution.get("alpha_annualized"),
            "alpha_t_stat": res.attribution.get("alpha_t_stat"),
            "beta_market": res.attribution.get("beta_market"),
        },
        "block_wfo": {
            "positive_ratio": round(res.wfo_ratio, ROUND_RATIO_DIGITS),
            "blocks": res.wfo_n,
        },
        "dsr": round(res.dsr, ROUND_RATIO_DIGITS),
        "n_trials": res.n_trials,
        "years_covered": round(res.years, ROUND_METRIC_DIGITS),
        "gates": res.gates,
        "measured_failures": measured_failures,
        "stage2_failures": res.stage2_failures,
        "not_tested": res.not_tested,
        "stage1_passed": res.stage1,
        "stage2_passed": res.stage2,
    }
    total = append_experiment_ledger(args.ledger, record)
    payload: dict[str, Any] = {
        "hypothesis_id": "H-014",
        "mode": mode,
        "stage1_passed": res.stage1,
        "stage2_passed": res.stage2,
        "not_tested": res.not_tested,
        "n_trials": res.n_trials,
        "ledger_rows": total,
        "git_commit": res.git_commit,
        "config_fingerprint": config_fingerprint,
        "strategy_fingerprint": strategy_fingerprint,
        "data_manifest": res.data_manifest,
        "summary": res.summary.to_dict(),
        "holdout_summary": (
            res.holdout_summary.to_dict() if res.holdout_summary is not None else None
        ),
        "diagnostics": diags,
        "signal_diagnostics": record["signal_diagnostics"],
        "events_total": res.n_events,
        "g0": {key: value[0] for key, value in res.g0.items()},
        "failures": measured_failures,
        "stage2_failures": res.stage2_failures,
        "dsr": round(res.dsr, ROUND_RATIO_DIGITS),
    }
    report = {
        "payload": payload,
        "mode": mode,
        "start": args.start,
        "end": args.end,
        "summary": res.summary,
        "holdout_summary": res.holdout_summary,
        "raw_sharpe": res.raw_sharpe,
        "stage1": res.stage1,
        "stage2": res.stage2,
        "stage2_mode": res.stage2_mode,
        "stage2_failures": res.stage2_failures,
        "not_tested": res.not_tested,
        "n_trials": res.n_trials,
        "ledger_total": total,
        "dsr": res.dsr,
        "g0": {key: value[0] for key, value in res.g0.items()},
        "git_commit": res.git_commit,
        "config_fingerprint": config_fingerprint,
        "strategy_fingerprint": strategy_fingerprint,
        "data_manifest": res.data_manifest,
        "diagnostics": diags,
        "events_total": res.n_events,
        "base_events": res.n_base_events,
        "signal_days": res.signal_days,
        "entry_signals": res.entry_signals_count,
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
        "jitters": [
            {
                "net_return_pct": round(ret, ROUND_METRIC_DIGITS),
                "sharpe": round(sharpe, ROUND_METRIC_DIGITS),
            }
            for ret, sharpe in zip(res.jitter_rets, res.jitter_sharpes, strict=True)
        ],
        "fixed_horizons": res.fixed_horizons,
        "exit_overfit_flag": res.exit_overfit,
        "failures": res.failures,
    }
    return payload, report


def _load_inputs(
    args: argparse.Namespace,
) -> tuple[
    list[str],
    str,
    pd.DataFrame,
    list[pd.Timestamp],
    dict[str, list[dict[str, Any]]],
    date,
    date,
]:
    """주식 파일 목록·벤치·PIT 로드 + OOS/Stage 2 봉인 + 캘린더 검증."""
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if start > end:
        raise SystemExit("start must be <= end")
    if end >= OOS_CUTOFF and (not args.allow_oos or not args.stage2):
        raise SystemExit("OOS evaluation blocked without --allow-oos and --stage2")
    if args.stage2:
        if not args.allow_oos:
            raise SystemExit("--stage2 requires --allow-oos")
        if end < OOS_CUTOFF:
            raise SystemExit("--stage2 requires --end >= 2024-01-01")
        if not _has_passed_stage1(args.ledger, "H-014"):
            raise SystemExit("Stage 2 blocked without prior Stage 1 pass in ledger")
    codes = sorted(
        path.stem
        for path in Path(args.stocks_dir).glob("*.pkl")
        if is_krx_common_stock_code(path.stem) and path.stem not in ETF_CONTAMINATION_BLOCKLIST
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
    pit_last = max(str(rec["available_date"]) for recs in pit.values() for rec in recs)
    if end > date.fromisoformat(pit_last) + timedelta(days=FRESH_DAYS):
        raise SystemExit(f"integrity failed: PIT coverage ends {pit_last} before --end {end}")
    return codes, args.stocks_dir, bench, days, pit, start, end


def _gates(  # noqa: PLR0913, PLR0917
    summary: Any,
    raw_sharpe: float,
    spread: float,
    stressed_ret: float,
    jitter_rets: Sequence[float],
    jitter_sharpes: Sequence[float],
    placebo_max: float,
    attribution: Mapping[str, object],
    wfo_ratio: float,
) -> tuple[dict[str, bool], list[str]]:
    """7게이트 판정 (G2에 최소거래 30건, G5에 미반올림 Sharpe 비교 포함)."""
    alpha_ann = attribution.get("alpha_annualized")
    alpha_t = attribution.get("alpha_t_stat")
    gates = {
        "g1_spread": spread > 0.0,
        "g2_risk": (
            summary.sharpe_ratio >= MIN_SHARPE
            and abs(summary.max_drawdown_pct) <= MAX_ABS_MDD_PCT
            and summary.total_trades >= MIN_TRADES
        ),
        "g3_cost2x": stressed_ret > 0.0,
        "g4_jitter": all(
            ret > 0.0 and sharpe > 0.0
            for ret, sharpe in zip(jitter_rets, jitter_sharpes, strict=True)
        ),
        "g5_placebo": raw_sharpe > placebo_max,
        "g6_alpha": isinstance(alpha_ann, float)
        and isinstance(alpha_t, float)
        and alpha_ann > 0.0
        and alpha_t >= MIN_ALPHA_T_STAT,
        "g7_wfo": wfo_ratio >= MIN_WFO_STAGE1,
    }
    failures: list[str] = []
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


def _evaluate_stage2(  # noqa: PLR0913, PLR0917
    cache_dir: str,
    days: Sequence[pd.Timestamp],
    signals: Mapping[pd.Timestamp, Sequence[tuple[str, float, float, float]]],
    cost: H014Cost,
    cfg: H014Config,
    end_iso: str,
    *,
    stage1_passed: bool,
    dsr: float,
    wfo_n: int,
    wfo_ratio: float,
) -> tuple[BacktestSummary | None, list[str], list[str], bool, dict[str, tuple[bool, str]]]:
    """Stage 2(OOS 단독 홀드아웃·DSR·Full WFO) 판정을 수행한다."""
    holdout_days = [day for day in days if day >= pd.Timestamp(OOS_CUTOFF)]
    not_tested: list[str] = []
    holdout_summary: BacktestSummary | None = None
    holdout_g0: dict[str, tuple[bool, str]] = {}
    if len(holdout_days) < MIN_HOLDOUT_DAYS:
        not_tested.append("holdout_missing")
    else:
        holdout_signals = {
            day: rows for day, rows in signals.items() if day >= pd.Timestamp(OOS_CUTOFF)
        }
        holdout_out, _hs, _hd, holdout_trace = run_h014(
            cache_dir, holdout_days, holdout_signals, cost, cfg, end_iso
        )
        holdout_g0 = _verify_g0(holdout_trace)
        failed_ho_g0 = [key for key, value in holdout_g0.items() if not value[0]]
        if failed_ho_g0:
            details = ", ".join(f"{key}:{holdout_g0[key][1]}" for key in failed_ho_g0)
            raise SystemExit(f"Holdout G0 failed: {details}")
        holdout_summary = holdout_out.summary
    if wfo_n < STAGE2_MIN_WFO_BLOCKS:
        not_tested.append("long_history_missing")
    failures: list[str] = []
    if not stage1_passed:
        failures.append("stage2:stage1_failed")
    if not_tested:
        failures.append("stage2:not_tested")
    if dsr < STAGE2_MIN_DSR:
        failures.append("stage2:dsr<0.95")
    if wfo_n < STAGE2_MIN_WFO_BLOCKS or wfo_ratio < STAGE2_MIN_WFO_RATIO:
        failures.append("stage2:block_wfo<5/8")
    if holdout_summary is None:
        failures.append("stage2:holdout_missing")
    elif holdout_summary.net_return_pct <= 0.0 or holdout_summary.sharpe_ratio < MIN_SHARPE:
        failures.append("stage2:holdout_failed")
    stage2_passed = stage1_passed and not failures and not not_tested
    return holdout_summary, not_tested, failures, stage2_passed, holdout_g0


def main(argv: Sequence[str] | None = None) -> None:  # noqa: PLR0915
    """H-014 Stage 1 / Stage 2 평가 1회 실행 + 원장 1행 기록."""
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
    parser.add_argument("--stage2", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)
    codes, cache_dir, bench, days, pit, start, end = _load_inputs(args)
    end_iso = end.isoformat()
    cfg = H014Config()
    cost = H014Cost()
    if args.stage2 and _stage1_fingerprint(args.ledger, "H-014") != _strategy_fingerprint(cfg):
        raise SystemExit("Stage 2 blocked: strategy fingerprint differs from Stage 1 row")
    g0, corrupt_g0 = _g0_checks(cache_dir, codes, end_iso)
    failed_prefix = [key for key, value in g0.items() if not value[0]]
    if failed_prefix:
        details = ", ".join(f"{key}:{g0[key][1]}" for key in failed_prefix)
        raise SystemExit(f"G0 failed: {details}")
    events, corrupt_scan, readable = _scan_events(codes, cache_dir, days, pit, end_iso)
    if readable == 0:
        raise SystemExit("integrity failed: no readable common-stock frames")
    corrupt_all = list({row["code"]: row for row in [*corrupt_g0, *corrupt_scan]}.values())
    data_manifest = _build_data_manifest(
        codes, cache_dir, Path(args.pit_file), Path(args.bench_file), corrupt_all
    )
    signals = _group_signals(events, cfg.weekly_cci_min)
    base, entry_signals, diags, trace = run_h014(cache_dir, days, signals, cost, cfg, end_iso)
    g0.update(_verify_g0(trace))
    failed_g0 = [key for key, value in g0.items() if not value[0]]
    if failed_g0:
        details = ", ".join(f"{key}:{g0[key][1]}" for key in failed_g0)
        raise SystemExit(f"G0 failed: {details}")
    summary = base.summary
    raw_sharpe = _raw_sharpe(base.equity_curve)
    spread, n_sig = _forward_spread(entry_signals, cache_dir, end_iso, bench, days)
    fixed_horizons = _fixed_horizon_diag(entry_signals, cache_dir, end_iso)
    fixed_means = {key: float(value["mean"]) for key, value in fixed_horizons.items()}
    exit_overfit = exit_overfit_flag(fixed_means, summary.net_return_pct / PCT_SCALE)
    cost2x = H014Cost(commission=COMMISSION * 2, slippage=SLIPPAGE * 2)
    stressed, _sig2, _diag2, _trace2 = run_h014(cache_dir, days, signals, cost2x, cfg, end_iso)
    jitter_rets: list[float] = []
    jitter_sharpes: list[float] = []
    for jcfg in JITTER_CONFIGS:
        jsignals = (
            signals
            if jcfg.weekly_cci_min == cfg.weekly_cci_min
            else _group_signals(events, jcfg.weekly_cci_min)
        )
        out_j, _sj, _dj, _tj = run_h014(cache_dir, days, jsignals, cost, jcfg, end_iso)
        jitter_rets.append(out_j.summary.net_return_pct)
        jitter_sharpes.append(out_j.summary.sharpe_ratio)
    placebo_pool = [
        (str(day.date()), row[0]) for day, rows in sorted(signals.items()) for row in rows
    ]
    placebo_max = max(
        _placebo_sharpe(cache_dir, days, placebo_pool, cost, cfg, seed, end_iso)
        for seed in PLACEBO_SEEDS
    )
    attribution = compute_residual_attribution(base.equity_curve, bench, start=start, end=end)
    wfo = evaluate_block_wfo(base.equity_curve, block_days=BLOCK_DAYS, purge_days=PURGE_DAYS)
    gates, failures = _gates(
        summary,
        raw_sharpe,
        spread,
        stressed.summary.net_return_pct,
        jitter_rets,
        jitter_sharpes,
        placebo_max,
        attribution,
        wfo.positive_ratio,
    )
    stage1 = not failures
    returns = base.equity_curve["equity"].astype(float).pct_change().dropna().tolist()
    n_trials = count_ledger_trials(args.ledger) + 1
    dsr = deflated_sharpe_ratio(returns, n_trials)
    years = (end - start).days / 365.25
    if args.stage2:
        holdout_summary, not_tested, stage2_failures, stage2_passed, holdout_g0 = _evaluate_stage2(
            cache_dir,
            days,
            signals,
            cost,
            cfg,
            end_iso,
            stage1_passed=stage1,
            dsr=dsr,
            wfo_n=int(wfo.blocks_evaluated),
            wfo_ratio=float(wfo.positive_ratio),
        )
    else:
        holdout_summary = None
        not_tested = ["oos_not_evaluated"]
        stage2_failures = []
        stage2_passed = False
        holdout_g0 = {}
    res = _Result(
        summary=summary,
        raw_sharpe=raw_sharpe,
        stressed_ret=stressed.summary.net_return_pct,
        jitter_rets=jitter_rets,
        jitter_sharpes=jitter_sharpes,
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
        stage2=stage2_passed,
        stage2_mode=bool(args.stage2),
        stage2_failures=stage2_failures,
        not_tested=not_tested,
        holdout_summary=holdout_summary,
        n_trials=n_trials,
        dsr=dsr,
        years=years,
        g0=g0,
        fixed_horizons=fixed_horizons,
        exit_overfit=exit_overfit,
        n_events=len(events),
        n_base_events=sum(len(rows) for rows in signals.values()),
        signal_days=len(signals),
        entry_signals_count=len(entry_signals),
        diagnostics=diags,
        data_manifest=data_manifest,
        git_commit=_git_commit(),
        placebo_pool_size=len(placebo_pool),
        corrupt_count=len(corrupt_all),
        holdout_g0=holdout_g0,
    )
    payload, report = _append_ledger(args, cfg, res)
    _write_reports(args, report)
    out(json.dumps(payload, ensure_ascii=False))


if __name__ == "__main__":
    main()
