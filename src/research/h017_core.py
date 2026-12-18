"""H-017 KRX 지수 ETF Donchian 20일 돌파 + 40/30/30 ATR 분할 매수 + 2단 ATR 청산 코어.

사전 등록 명세(`docs/research/h017-krx-etf-donchian-split-atr-prereg-20261217.md`)의
동결 상수, 인과적 지표·신호, 자본금 독립 비율 배분·예약 현금(`reserved_cash`),
FIFO 하위 로트 비용 정산 및 `TradeRecord` 1포지션 1행 집계 엔진을 제공한다.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

import numpy as np
import pandas as pd

from src.backtest.kr_guard import is_open_limit_up
from src.backtest.summary import BacktestSummary, TradeRecord, compute_summary
from src.research.flow_tier_signals import compute_atr14, compute_tradable
from src.rule_engine.exit import ExitReason

# 포트폴리오 초기 자본·자본 배분·거래비용 상수(동결).
CAPITAL = 50_000_000
COMMISSION = 0.00015
SLIPPAGE = 0.002
BASE_ROUNDTRIP_COST = 2.0 * (COMMISSION + SLIPPAGE)
W_MAX = 0.50
S_MIN = 1_000_000.0
PARTICIPATION_CAP = 0.005

# 분할 매수 트랑슈 비중 및 번호 상수(동결).
_TRANCHE_1 = 1
_TRANCHE_2 = 2
_TRANCHE_3 = 3
_TRANCHE_1_WEIGHT = 0.40
_TRANCHE_ADD_WEIGHT = 0.30

# 유동성·예열·재진입 락아웃 상수(동결).
ADTV_WINDOW = 20
ADTV_FLOOR = 2_000_000_000.0
WARMUP_BARS = 65
STOP_LOCKOUT_BARS = 5
PROFIT_LOCKOUT_BARS = 1

# 플라시보·OOS·Stage 1/2 게이트 및 WFO 상수(동결).
PLACEBO_SEEDS = (7, 17, 29, 43, 59)
OOS_CUTOFF = date(2024, 1, 1)
MIN_SHARPE = 0.5
MAX_ABS_MDD_PCT = 20.0
MIN_TRADES = 30
MIN_ALPHA_T_STAT = 2.0
MIN_WFO_STAGE1 = 0.5
STAGE2_MIN_DSR = 0.95
STAGE2_MIN_WFO_RATIO = 5.0 / 8.0
STAGE2_MIN_WFO_BLOCKS = 8
BLOCK_DAYS = 126
PURGE_DAYS = 5
FIXED_HORIZONS = (5, 10, 20, 40)
G1_HORIZON = 21  # D+1 시가 -> D+21 종가 (보유 20영업일)

PRICE_COLUMNS = ("open", "high", "low", "close", "volume")
LIMIT_DOWN_THRESHOLD = -0.299
_MIN_SHARPE_SAMPLES = 2
_TRADING_DAYS_PER_YEAR = 252.0


@dataclass(frozen=True, slots=True)
class H017Config:
    """H-017 전략 하이퍼파라미터 설정(동결 기본값)."""

    donchian_window: int = 20
    ma_long: int = 60
    atr_period: int = 14
    min_position: int = WARMUP_BARS
    k_buy1: float = 0.75
    k_buy2: float = 1.50
    max_scale_in_days: int = 20
    tail_cap_pct: float = 0.10
    k_sl: float = 2.00
    k_arm: float = 1.00
    k_tp1: float = 2.50
    k_trail: float = 2.00
    safety_margin: float = 0.0010
    max_hold: int = 40
    hard_max_hold: int = 80
    market_crash_pct: float = 0.05
    w_max: float = W_MAX
    s_min: float = S_MIN
    participation_cap: float = PARTICIPATION_CAP
    stop_lockout_bars: int = STOP_LOCKOUT_BARS
    profit_lockout_bars: int = PROFIT_LOCKOUT_BARS
    entry_mode: Literal["split_40_30_30", "single_100"] = "split_40_30_30"


DEFAULT_CONFIG = H017Config()

# 사전 등록된 G4 4종 지터 설정(4종 이내 제한).
JITTER_CONFIGS: tuple[H017Config, ...] = (
    H017Config(k_buy1=0.50, k_buy2=1.00),
    H017Config(k_sl=2.50),
    H017Config(k_tp1=2.00),
    H017Config(k_trail=2.50),
)


@dataclass(frozen=True, slots=True)
class H017Cost:
    """왕복 거래비용 모델(기본 ETF 매도세 0, 개별주 시 ``sell_tax`` 지정 가능)."""

    commission: float = COMMISSION
    slippage: float = SLIPPAGE
    sell_tax: float = 0.0

    @property
    def roundtrip_cost(self) -> float:
        """왕복 총비용률(수수료*2 + 슬리피지*2 + 매도세)을 반환한다."""
        return 2.0 * (self.commission + self.slippage) + self.sell_tax

    def buy_price(self, price: int) -> int:
        """매수 호가 기준 수수료·슬리피지를 가산한 정수 체결가를 반환한다."""
        return int(price * (1.0 + self.commission + self.slippage))

    def sell_price(self, price: int) -> int:
        """매도 호가 기준 수수료·슬리피지·매도세를 차감한 정수 체결가를 반환한다."""
        return int(price * (1.0 - self.commission - self.slippage - self.sell_tax))


@dataclass(frozen=True, slots=True)
class RunSpec:
    """포트폴리오 시뮬레이션 실행 스펙(비용·설정·구간·초기자본)."""

    cost: H017Cost
    cfg: H017Config
    start: pd.Timestamp
    end: pd.Timestamp
    starting_capital: int = CAPITAL


def strategy_fingerprint(cfg: H017Config) -> str:
    """전략 동결 설정의 결정적 SHA-256 지문을 반환한다."""
    payload: dict[str, object] = {
        "donchian_window": cfg.donchian_window,
        "ma_long": cfg.ma_long,
        "atr_period": cfg.atr_period,
        "min_position": cfg.min_position,
        "k_buy1": cfg.k_buy1,
        "k_buy2": cfg.k_buy2,
        "max_scale_in_days": cfg.max_scale_in_days,
        "tail_cap_pct": cfg.tail_cap_pct,
        "k_sl": cfg.k_sl,
        "k_arm": cfg.k_arm,
        "k_tp1": cfg.k_tp1,
        "k_trail": cfg.k_trail,
        "safety_margin": cfg.safety_margin,
        "max_hold": cfg.max_hold,
        "hard_max_hold": cfg.hard_max_hold,
        "market_crash_pct": cfg.market_crash_pct,
        "w_max": cfg.w_max,
        "s_min": cfg.s_min,
        "participation_cap": cfg.participation_cap,
        "stop_lockout_bars": cfg.stop_lockout_bars,
        "profit_lockout_bars": cfg.profit_lockout_bars,
    }
    if cfg.entry_mode != "split_40_30_30":
        payload["entry_mode"] = cfg.entry_mode
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compute_indicators(frame: pd.DataFrame, cfg: H017Config = DEFAULT_CONFIG) -> pd.DataFrame:
    """OHLCV 일봉에 인과적 지표(MA60, Donchian20, ATR14, ADTV20, 원시 신호)를 붙인다.

    모든 지표와 신호는 현재 봉 ``D`` 이하 확정 종가까지만 참조한다(미래참조 0).
    """
    out = frame.copy()
    for column in PRICE_COLUMNS:
        out[column] = pd.to_numeric(out[column], errors="coerce").astype(float)

    close = out["close"]
    ma_long = close.rolling(cfg.ma_long, min_periods=cfg.ma_long).mean()
    prev_high = close.shift(1).rolling(cfg.donchian_window, min_periods=cfg.donchian_window).max()
    prev_prev_high = (
        close.shift(2).rolling(cfg.donchian_window, min_periods=cfg.donchian_window).max()
    )
    brk = (close > prev_high) & (close.shift(1) <= prev_prev_high)
    atr14 = compute_atr14(out, period=cfg.atr_period)
    adtv20 = (close * out["volume"]).rolling(ADTV_WINDOW, min_periods=ADTV_WINDOW).mean()
    tradable = compute_tradable(out)
    pos_ok = pd.Series(np.arange(len(out)) >= cfg.min_position, index=out.index, dtype=bool)
    atr_finite = pd.Series(
        np.isfinite(atr14.to_numpy(dtype=float)) & (atr14.to_numpy(dtype=float) > 0.0),
        index=out.index,
        dtype=bool,
    )
    geom_ok = (cfg.k_buy2 * atr14) < (cfg.tail_cap_pct * close)

    base_ok = pos_ok & tradable & (adtv20 >= ADTV_FLOOR)
    signal_raw = (
        (base_ok & (close > ma_long) & brk & atr_finite & geom_ok).fillna(False).astype(bool)
    )

    out["ma60"] = ma_long
    out["prev_high20"] = prev_high
    out["atr14"] = atr14
    out["adtv20"] = adtv20
    out["tradable"] = tradable
    out["signal_raw"] = signal_raw
    return out


def compute_signal_series(
    frame: pd.DataFrame,
    cfg: H017Config,
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
) -> pd.Series:
    """주어진 기간 ``[start, end]`` 내 유효한 원시 Donchian20 진입 신호 bool Series를 반환한다."""
    ind = compute_indicators(frame, cfg)
    in_window = pd.Series((ind.index >= start) & (ind.index <= end), index=ind.index, dtype=bool)
    return (ind["signal_raw"] & in_window).fillna(False).astype(bool)


DIAGNOSTIC_KEYS: tuple[str, ...] = (
    "lockout_rejected",
    "geometry_skipped",
    "no_next_bar",
    "untradable_entry_skipped",
    "halt",
    "stale",
    "entries",
    "scale_in_2_fills",
    "scale_in_3_fills",
    "tp1_partial_exits",
    "stop_loss_exits",
    "time_stop_exits",
    "trailing_exits",
    "floor_exits",
    "kill_switch_triggers",
    "kill_switch_exits",
    "forced_exits",
    "locked_cap_entries",
    "gap_emergency_exits",
)


@dataclass(frozen=True, slots=True)
class FifoLotRecord:
    """FIFO 정산이 완료된 하위 로트 1건의 비용·수량 검증 레코드."""

    code: str
    qty: int
    entry_cost_n: int
    exit_cost_n: int
    entry_fee: float
    exit_fee: float


@dataclass(frozen=True, slots=True)
class PortfolioRunResult:
    """단일 포트폴리오(공유 현금·예약 현금) 시뮬레이션 전체 결과."""

    summary: BacktestSummary
    equity_curve: pd.DataFrame
    trades: list[TradeRecord]
    equity: pd.Series
    available_cash: list[float]
    reserved_cash: list[float]
    total_cash: list[float]
    invested: list[float]
    entry_signal_positions_by_code: dict[str, list[int]]
    exit_fill_positions_by_code: dict[str, list[int]]
    stop_exit_fill_positions_by_code: dict[str, list[int]]
    fifo_lots: list[FifoLotRecord]
    cost_counts: list[tuple[int, int]]
    total_buy_calls: int
    total_sell_calls: int
    total_buy_qty: int
    total_sell_qty: int
    total_fees: int
    diagnostics: dict[str, int]


class _RunCostTracker:
    """실제 체결된 매수·매도 비용 호출 횟수 및 수량을 계측하는 내부 추적기."""

    def __init__(self, cost: H017Cost) -> None:
        self._cost = cost
        self.total_buy_calls: int = 0
        self.total_sell_calls: int = 0
        self.total_buy_qty: int = 0
        self.total_sell_qty: int = 0

    @property
    def roundtrip_cost(self) -> float:
        """왕복 총비용률을 반환한다."""
        return self._cost.roundtrip_cost

    def quote_buy(self, price: int) -> int:
        """카운터를 증가시키지 않고 매수 예상 체결가를 계산한다."""
        return self._cost.buy_price(price)

    def buy_fill(self, price: int, qty: int) -> int:
        """실제 매수 체결 시 호출하며 매수 횟수·수량을 누적한다."""
        self.total_buy_calls += 1
        self.total_buy_qty += qty
        return self._cost.buy_price(price)

    def sell_fill(self, price: int, qty: int) -> int:
        """실제 매도 체결 시 호출하며 매도 횟수·수량을 누적한다."""
        self.total_sell_calls += 1
        self.total_sell_qty += qty
        return self._cost.sell_price(price)


@dataclass(slots=True)
class _OpenLot:
    """미청산 FIFO 하위 로트."""

    qty: int
    raw_entry_px: int
    buy_px: int
    entry_fee: float
    entry_cost_n: int = 1


@dataclass(slots=True)
class _ActivePosition:
    """종목별 분할 매수·2단 ATR 하이브리드 청산 상태 머신."""

    code: str
    entry_date: date
    entry_fill_pos: int
    p1: float
    atr_entry: float
    filled_tranches: int
    scale_in_complete: bool
    res_2: float
    res_3: float
    lots: list[_OpenLot]
    qty: int
    total_bought_qty: int
    total_raw_cost: float
    total_buy_cost_krw: int
    total_entry_fees: float
    total_sell_proceeds_krw: int
    total_exit_fees: float
    avg_raw_entry: float
    emergency_stop: float
    atr_stop: float
    arm_px: float
    tp1_px: float
    floor_px: float
    stop_px: float
    h_max_close: float
    last_valid_close: float
    armed: bool = False
    tp1_taken: bool = False
    tp1_executed: bool = False
    pending_scale_in_target: int | None = None
    pending_tp1: bool = False
    pending_exit_reason: ExitReason | None = None
    mfe_pct: float = 0.0
    mae_pct: float = 0.0

    @property
    def reserved_krw(self) -> float:
        """현재 이 포지션에 잠긴 총 예약 현금."""
        return self.res_2 + self.res_3


@dataclass(frozen=True, slots=True)
class _BarCtx:
    """현재 거래일 바의 인덱스·날짜·말일 여부 컨텍스트."""

    idx: int
    day: date
    is_last: bool


@dataclass(slots=True)
class _TickerData:
    """달력 정렬된 단일 종목 수치 배열 묶음."""

    code: str
    open_arr: np.ndarray
    high_arr: np.ndarray
    low_arr: np.ndarray
    close_arr: np.ndarray
    atr_arr: np.ndarray
    adtv20_arr: np.ndarray
    tradable_arr: np.ndarray
    sig_arr: np.ndarray


@dataclass(slots=True)
class _PortfolioState:
    """공유 포트폴리오 시뮬레이션 가변 상태."""

    codes: tuple[str, ...]
    cfg: H017Config
    tracker: _RunCostTracker
    available_cash: float
    reserved_cash: float = 0.0
    ref_equity: float = float(CAPITAL)
    positions: dict[str, _ActivePosition | None] = field(default_factory=dict)
    pending_entries: dict[str, tuple[int, float] | None] = field(default_factory=dict)
    last_exit_fill_pos: dict[str, int | None] = field(default_factory=dict)
    last_exit_is_stop: dict[str, bool] = field(default_factory=dict)
    trades: list[TradeRecord] = field(default_factory=list)
    fifo_lots: list[FifoLotRecord] = field(default_factory=list)
    entry_signal_positions: dict[str, list[int]] = field(default_factory=dict)
    exit_fill_positions: dict[str, list[int]] = field(default_factory=dict)
    stop_exit_fill_positions: dict[str, list[int]] = field(default_factory=dict)
    bar_dates: tuple[date, ...] = ()
    entry_scores: Mapping[tuple[date, str], float] | None = None
    equity_vals: list[float] = field(default_factory=list)
    avail_cash_vals: list[float] = field(default_factory=list)
    res_cash_vals: list[float] = field(default_factory=list)
    total_cash_vals: list[float] = field(default_factory=list)
    invested_vals: list[float] = field(default_factory=list)
    diagnostics: dict[str, int] = field(default_factory=lambda: dict.fromkeys(DIAGNOSTIC_KEYS, 0))
    total_fees: int = 0


def _recompute_thresholds(
    pos: _ActivePosition,
    cfg: H017Config,
    roundtrip_cost: float = BASE_ROUNDTRIP_COST,
) -> None:
    """현재 가중평균 원가(``avg_raw_entry``)와 고정 ``atr_entry``로 기준선을 재계산한다."""
    avg_px = pos.avg_raw_entry
    pos.atr_stop = max(
        avg_px - cfg.k_sl * pos.atr_entry,
        avg_px * (1.0 - cfg.tail_cap_pct),
    )
    pos.arm_px = avg_px + max(
        2.0 * roundtrip_cost * avg_px,
        cfg.k_arm * pos.atr_entry,
    )
    pos.tp1_px = avg_px + max(
        3.0 * roundtrip_cost * avg_px,
        cfg.k_tp1 * pos.atr_entry,
    )
    pos.floor_px = float(math.ceil(avg_px * (1.0 + roundtrip_cost + cfg.safety_margin)))


def _release_reserve(state: _PortfolioState, pos: _ActivePosition) -> None:
    """포지션에 묶인 예약 현금을 즉시 ``available_cash``로 복귀시킨다."""
    rel = pos.reserved_krw
    if rel > 0.0:
        state.reserved_cash = max(0.0, state.reserved_cash - rel)
        state.available_cash += rel
    pos.res_2 = 0.0
    pos.res_3 = 0.0


def _consume_fifo_lots(
    state: _PortfolioState,
    pos: _ActivePosition,
    sell_qty: int,
    raw_exit_px: int,
    sell_px: int,
) -> float:
    """FIFO 순서로 하위 로트를 차감하며 정산 레코드를 기록하고 매도 수수료 합을 반환한다."""
    remaining = sell_qty
    total_sell_fee = 0.0
    while remaining > 0 and pos.lots:
        lot = pos.lots[0]
        take = min(remaining, lot.qty)
        if take == lot.qty:
            lot_entry_fee = lot.entry_fee
            pos.lots.pop(0)
        else:
            ratio = take / lot.qty
            lot_entry_fee = lot.entry_fee * ratio
            lot.entry_fee -= lot_entry_fee
            lot.qty -= take
        lot_exit_fee = float((raw_exit_px - sell_px) * take)
        total_sell_fee += lot_exit_fee
        state.fifo_lots.append(
            FifoLotRecord(
                code=pos.code,
                qty=take,
                entry_cost_n=lot.entry_cost_n,
                exit_cost_n=1,
                entry_fee=lot_entry_fee,
                exit_fee=lot_exit_fee,
            )
        )
        remaining -= take
    return total_sell_fee


def _is_open_limit_down(open_px: float, prev_close: float) -> bool:
    """시가 기준 하한가 잠금 여부를 인과적으로 판정한다."""
    if not math.isfinite(prev_close) or prev_close <= 0.0:
        return False
    return (open_px / prev_close - 1.0) <= LIMIT_DOWN_THRESHOLD


def _is_buy_blocked_at_open(
    td: _TickerData,
    bar_idx: int,
    open_val: float,
    prev_close: float,
) -> bool:
    """시가 매수 체결 불가(거래불가·상한가 잠금) 여부를 판정한다."""
    if not bool(td.tradable_arr[bar_idx]) or not math.isfinite(open_val) or open_val <= 0.0:
        return True
    if math.isfinite(prev_close) and prev_close > 0.0:
        row = pd.Series({"open": open_val})
        if is_open_limit_up(row, prev_close):
            return True
    return False


def _is_sell_blocked_at_open(
    td: _TickerData,
    bar_idx: int,
    open_val: float,
    prev_close: float,
) -> bool:
    """시가 매도 체결 불가(거래불가·하한가 잠금) 여부를 판정한다."""
    if not bool(td.tradable_arr[bar_idx]) or not math.isfinite(open_val) or open_val <= 0.0:
        return True
    return _is_open_limit_down(open_val, prev_close)


def _record_exit_diagnostic(state: _PortfolioState, exit_reason: ExitReason) -> None:
    """청산 사유에 해당하는 진단 카운터를 1 증가시킨다."""
    reason_key_map = {
        ExitReason.STOP_LOSS: "stop_loss_exits",
        ExitReason.TIME_STOP: "time_stop_exits",
        ExitReason.TAKE_PROFIT: "floor_exits",
        ExitReason.TREND_EXHAUST: "trailing_exits",
        ExitReason.PORTFOLIO_STOP: "kill_switch_exits",
    }
    key = reason_key_map.get(exit_reason, "forced_exits")
    state.diagnostics[key] += 1


def _close_position_full(
    state: _PortfolioState,
    pos: _ActivePosition,
    bar: _BarCtx,
    raw_exit_px: int,
    exit_reason: ExitReason,
) -> None:
    """보유 포지션 잔량 전량을 매도 체결하고 원 포지션 1건의 ``TradeRecord``를 기록한다."""
    _release_reserve(state, pos)
    sell_qty = pos.qty
    sell_px = state.tracker.sell_fill(raw_exit_px, sell_qty)
    proceeds = sell_px * sell_qty
    state.available_cash += float(proceeds)
    exit_fee = _consume_fifo_lots(state, pos, sell_qty, raw_exit_px, sell_px)
    pos.total_sell_proceeds_krw += proceeds
    pos.total_exit_fees += exit_fee

    denom = max(1, pos.total_bought_qty)
    avg_buy_px = round(pos.total_buy_cost_krw / denom)
    avg_sell_px = round(pos.total_sell_proceeds_krw / denom)
    profit_krw = pos.total_sell_proceeds_krw - pos.total_buy_cost_krw
    ret_pct = round((pos.total_sell_proceeds_krw / pos.total_buy_cost_krw - 1.0) * 100.0, 2)

    state.total_fees += round(pos.total_entry_fees + pos.total_exit_fees)
    state.trades.append(
        TradeRecord(
            code=pos.code,
            entry_date=pos.entry_date,
            exit_date=bar.day,
            entry_price=avg_buy_px,
            exit_price=avg_sell_px,
            exit_reason=exit_reason,
            return_pct=ret_pct,
            profit_krw=profit_krw,
            mfe_pct=round(pos.mfe_pct * 100.0, 2),
            mae_pct=round(pos.mae_pct * 100.0, 2),
        )
    )
    state.exit_fill_positions[pos.code].append(bar.idx)
    is_stop = exit_reason in (
        ExitReason.STOP_LOSS,
        ExitReason.TIME_STOP,
        ExitReason.PORTFOLIO_STOP,
    )
    if is_stop:
        state.stop_exit_fill_positions[pos.code].append(bar.idx)
    state.last_exit_fill_pos[pos.code] = bar.idx
    state.last_exit_is_stop[pos.code] = is_stop
    _record_exit_diagnostic(state, exit_reason)
    state.positions[pos.code] = None


def _execute_open_exits(
    state: _PortfolioState,
    tickers: Mapping[str, _TickerData],
    bar: _BarCtx,
) -> None:
    """시가 단계에서 예약된 전량 청산과 시초가 갭하락 비상 손절을 먼저 처리한다."""
    for code in state.codes:
        pos = state.positions[code]
        if pos is None:
            continue
        td = tickers[code]
        open_val = float(td.open_arr[bar.idx])
        prev_close = float(td.close_arr[bar.idx - 1]) if bar.idx > 0 else pos.last_valid_close
        gap_emergency = (
            math.isfinite(open_val) and open_val > 0.0 and open_val <= pos.emergency_stop
        )
        reason = pos.pending_exit_reason
        if gap_emergency and reason is None:
            reason = ExitReason.STOP_LOSS
            pos.pending_scale_in_target = None
            pos.pending_tp1 = False
            state.diagnostics["gap_emergency_exits"] += 1
        if reason is None:
            continue
        if _is_sell_blocked_at_open(td, bar.idx, open_val, prev_close):
            state.diagnostics["halt"] += 1
            pos.pending_exit_reason = reason
            continue
        _close_position_full(state, pos, bar, round(open_val), reason)


def _execute_open_tp1(
    state: _PortfolioState,
    tickers: Mapping[str, _TickerData],
    bar_idx: int,
) -> None:
    """시가 단계에서 Phase 2 도달 포지션의 50% 부분 익절을 집행한다."""
    for code in state.codes:
        pos = state.positions[code]
        if pos is None or not pos.pending_tp1:
            continue
        td = tickers[code]
        open_val = float(td.open_arr[bar_idx])
        prev_close = float(td.close_arr[bar_idx - 1]) if bar_idx > 0 else pos.last_valid_close
        if _is_sell_blocked_at_open(td, bar_idx, open_val, prev_close):
            state.diagnostics["halt"] += 1
            continue

        pos.pending_tp1 = False
        raw_px = round(open_val)
        adtv_prev = float(td.adtv20_arr[bar_idx - 1]) if bar_idx > 0 else float("nan")
        qty_half = pos.qty // 2
        if qty_half <= 0:
            pos.tp1_executed = True
            continue

        cap_qty = qty_half
        if math.isfinite(adtv_prev) and adtv_prev > 0.0 and raw_px > 0:
            cap_qty = min(qty_half, math.floor((state.cfg.participation_cap * adtv_prev) / raw_px))
        if cap_qty <= 0:
            pos.tp1_executed = True
            continue

        sell_px = state.tracker.sell_fill(raw_px, cap_qty)
        proceeds = sell_px * cap_qty
        state.available_cash += float(proceeds)
        exit_fee = _consume_fifo_lots(state, pos, cap_qty, raw_px, sell_px)
        pos.qty -= cap_qty
        pos.total_sell_proceeds_krw += proceeds
        pos.total_exit_fees += exit_fee
        pos.tp1_executed = True
        state.diagnostics["tp1_partial_exits"] += 1


def _pop_scale_in_budget(
    state: _PortfolioState,
    pos: _ActivePosition,
    target_tranche: int,
) -> tuple[float, str]:
    """예약된 2·3차 분할 매수 예산을 해제해 가용 현금으로 전환하고 금액·진단키를 반환한다."""
    if target_tranche == _TRANCHE_3 and pos.filled_tranches == _TRANCHE_1:
        budget = pos.res_2 + pos.res_3
        pos.res_2 = 0.0
        pos.res_3 = 0.0
        diag_key = "scale_in_3_fills"
    elif target_tranche == _TRANCHE_3:
        budget = pos.res_3
        pos.res_3 = 0.0
        diag_key = "scale_in_3_fills"
    else:
        budget = pos.res_2
        pos.res_2 = 0.0
        diag_key = "scale_in_2_fills"
    state.reserved_cash = max(0.0, state.reserved_cash - budget)
    state.available_cash += budget
    return budget, diag_key


def _apply_scale_in_fill(
    state: _PortfolioState,
    pos: _ActivePosition,
    open_px: int,
    qty_add: int,
    diag_key: str,
) -> None:
    """추가 매수 체결 수량을 기존 포지션·FIFO 로트·평단·임계선에 반영한다."""
    buy_px = state.tracker.buy_fill(open_px, qty_add)
    cost_add = buy_px * qty_add
    entry_fee = float((buy_px - open_px) * qty_add)
    state.available_cash -= float(cost_add)
    pos.lots.append(
        _OpenLot(
            qty=qty_add,
            raw_entry_px=open_px,
            buy_px=buy_px,
            entry_fee=entry_fee,
            entry_cost_n=1,
        )
    )
    pos.qty += qty_add
    pos.total_bought_qty += qty_add
    pos.total_raw_cost += float(open_px * qty_add)
    pos.total_buy_cost_krw += cost_add
    pos.total_entry_fees += entry_fee
    pos.avg_raw_entry = pos.total_raw_cost / pos.qty
    _recompute_thresholds(pos, state.cfg, state.tracker.roundtrip_cost)
    state.diagnostics[diag_key] += 1


def _execute_open_scale_ins(
    state: _PortfolioState,
    tickers: Mapping[str, _TickerData],
    bar_idx: int,
) -> None:
    """시가 단계에서 예약된 2차·3차 분할 추가 매수를 집행한다."""
    for code in state.codes:
        pos = state.positions[code]
        if pos is None or pos.pending_scale_in_target is None:
            continue
        if pos.armed or pos.scale_in_complete:
            pos.pending_scale_in_target = None
            _release_reserve(state, pos)
            continue

        td = tickers[code]
        open_val = float(td.open_arr[bar_idx])
        prev_close = float(td.close_arr[bar_idx - 1]) if bar_idx > 0 else pos.last_valid_close
        if _is_buy_blocked_at_open(td, bar_idx, open_val, prev_close):
            state.diagnostics["halt"] += 1
            continue

        target_tranche = pos.pending_scale_in_target
        pos.pending_scale_in_target = None
        budget, diag_key = _pop_scale_in_budget(state, pos, target_tranche)

        open_px = round(open_val)
        quote_buy = state.tracker.quote_buy(open_px)
        adtv_prev = float(td.adtv20_arr[bar_idx - 1]) if bar_idx > 0 else float("nan")
        cap_krw = (
            state.cfg.participation_cap * adtv_prev
            if math.isfinite(adtv_prev) and adtv_prev > 0.0
            else budget
        )
        eff_budget = min(budget, state.available_cash, cap_krw)
        qty_add = math.floor(eff_budget / quote_buy) if quote_buy > 0 else 0
        if cap_krw < min(budget, state.available_cash):
            state.diagnostics["locked_cap_entries"] += 1
        if qty_add >= 1:
            _apply_scale_in_fill(state, pos, open_px, qty_add, diag_key)

        pos.filled_tranches = _TRANCHE_3 if target_tranche == _TRANCHE_3 else _TRANCHE_2
        if pos.filled_tranches >= _TRANCHE_3 or pos.res_3 <= 0.0:
            _release_reserve(state, pos)
            pos.scale_in_complete = True


def _compute_initial_tranche_qty(
    state: _PortfolioState,
    open_px: int,
    target_krw: float,
    cap_krw: float,
) -> tuple[int, bool, float, float]:
    """1차(40%) 매수 수량·소액 폴백 여부·2·3차 예약 금액을 계산한다."""
    quote_buy = state.tracker.quote_buy(open_px)
    if target_krw <= 0.0 or quote_buy <= 0:
        return 0, True, 0.0, 0.0
    if state.cfg.entry_mode == "single_100":
        qty_all = math.floor(min(target_krw, cap_krw, state.available_cash) / quote_buy)
        if cap_krw < target_krw:
            state.diagnostics["locked_cap_entries"] += 1
        return qty_all, True, 0.0, 0.0
    alloc_1 = target_krw * _TRANCHE_1_WEIGHT
    qty_1 = math.floor(min(alloc_1, cap_krw, state.available_cash) / quote_buy)
    if cap_krw < alloc_1:
        state.diagnostics["locked_cap_entries"] += 1
    if qty_1 <= 0:
        qty_all = math.floor(min(target_krw, cap_krw, state.available_cash) / quote_buy)
        return qty_all, True, 0.0, 0.0
    add_amt = target_krw * _TRANCHE_ADD_WEIGHT
    return qty_1, False, add_amt, add_amt


def _open_single_entry(
    state: _PortfolioState,
    td: _TickerData,
    pending: tuple[int, float],
    bar: _BarCtx,
) -> None:
    """단일 종목의 1차(40%) 신규 진입 체결 및 포지션 초기화를 수행한다."""
    d_pos, atr_entry = pending
    open_val = float(td.open_arr[bar.idx])
    open_px = round(open_val)
    p1 = float(open_px)
    if (
        state.cfg.entry_mode != "single_100"
        and state.cfg.k_buy2 * atr_entry >= state.cfg.tail_cap_pct * p1
    ):
        state.diagnostics["geometry_skipped"] += 1
        return

    target_krw = min(
        state.available_cash,
        max(state.cfg.s_min, state.ref_equity * state.cfg.w_max),
    )
    adtv_d = float(td.adtv20_arr[d_pos])
    cap_krw = (
        state.cfg.participation_cap * adtv_d
        if math.isfinite(adtv_d) and adtv_d > 0.0
        else target_krw
    )
    qty_1, scale_complete, res_2, res_3 = _compute_initial_tranche_qty(
        state, open_px, target_krw, cap_krw
    )
    if qty_1 <= 0:
        return

    buy_px = state.tracker.buy_fill(open_px, qty_1)
    cost_1 = buy_px * qty_1
    entry_fee_1 = float((buy_px - open_px) * qty_1)
    state.available_cash -= float(cost_1)

    if not scale_complete:
        res_2 = min(res_2, state.available_cash)
        res_3 = min(res_3, max(0.0, state.available_cash - res_2))
        total_res = res_2 + res_3
        state.available_cash -= total_res
        state.reserved_cash += total_res
        if res_2 <= 0.0 and res_3 <= 0.0:
            scale_complete = True

    em_stop = p1 * (1.0 - state.cfg.tail_cap_pct)
    init_close = float(td.close_arr[bar.idx])
    h_init = init_close if (math.isfinite(init_close) and init_close > 0.0) else p1
    pos = _ActivePosition(
        code=td.code,
        entry_date=bar.day,
        entry_fill_pos=bar.idx,
        p1=p1,
        atr_entry=atr_entry,
        filled_tranches=_TRANCHE_1,
        scale_in_complete=scale_complete,
        res_2=res_2,
        res_3=res_3,
        lots=[
            _OpenLot(
                qty=qty_1,
                raw_entry_px=open_px,
                buy_px=buy_px,
                entry_fee=entry_fee_1,
                entry_cost_n=1,
            )
        ],
        qty=qty_1,
        total_bought_qty=qty_1,
        total_raw_cost=float(open_px * qty_1),
        total_buy_cost_krw=cost_1,
        total_entry_fees=entry_fee_1,
        total_sell_proceeds_krw=0,
        total_exit_fees=0.0,
        avg_raw_entry=p1,
        emergency_stop=em_stop,
        atr_stop=em_stop,
        arm_px=p1,
        tp1_px=p1,
        floor_px=p1,
        stop_px=em_stop,
        h_max_close=h_init,
        last_valid_close=p1,
    )
    _recompute_thresholds(pos, state.cfg, state.tracker.roundtrip_cost)
    if pos.scale_in_complete:
        pos.stop_px = max(pos.stop_px, pos.atr_stop)
    state.positions[td.code] = pos
    state.entry_signal_positions[td.code].append(d_pos)
    state.diagnostics["entries"] += 1


def _ordered_pending_entry_codes(state: _PortfolioState) -> list[str]:
    """신규 진입 예약 종목을 ``entry_scores`` 내림차순(미지정 시 코드 오름차순)으로 정렬한다."""
    candidates = [code for code in state.codes if state.pending_entries[code] is not None]
    if state.entry_scores is None:
        return candidates

    scores = state.entry_scores

    def _sort_key(code: str) -> tuple[float, str]:
        pending = state.pending_entries[code]
        if pending is None:
            return (float("inf"), code)
        d_pos = pending[0]
        sig_day = state.bar_dates[d_pos] if 0 <= d_pos < len(state.bar_dates) else None
        raw = scores.get((sig_day, code), float("-inf")) if sig_day is not None else float("-inf")
        score = float(raw) if math.isfinite(raw) else float("-inf")
        return (-score, code)

    return sorted(candidates, key=_sort_key)


def _execute_open_new_entries(
    state: _PortfolioState,
    tickers: Mapping[str, _TickerData],
    bar: _BarCtx,
) -> None:
    """시가 단계에서 예약된 1차 신규 진입 주문을 우선순위 순으로 집행한다."""
    for code in _ordered_pending_entry_codes(state):
        pending = state.pending_entries[code]
        if pending is None:
            continue
        if state.positions[code] is not None:
            state.pending_entries[code] = None
            continue

        td = tickers[code]
        open_val = float(td.open_arr[bar.idx])
        prev_close = float(td.close_arr[bar.idx - 1]) if bar.idx > 0 else float("nan")
        if _is_buy_blocked_at_open(td, bar.idx, open_val, prev_close):
            state.diagnostics["halt"] += 1
            continue

        state.pending_entries[code] = None
        _open_single_entry(state, td, pending, bar)


def _handle_open_phase(
    state: _PortfolioState,
    tickers: Mapping[str, _TickerData],
    bar: _BarCtx,
) -> None:
    """장 시작(시가) 단계 전체 주문을 우선순위대로 집행한다."""
    _execute_open_exits(state, tickers, bar)
    _execute_open_tp1(state, tickers, bar.idx)
    _execute_open_scale_ins(state, tickers, bar.idx)
    _execute_open_new_entries(state, tickers, bar)


def _update_latches_and_stop(
    state: _PortfolioState,
    pos: _ActivePosition,
    td: _TickerData,
    bar_idx: int,
) -> float:
    """보유 포지션의 MFE/MAE·수익 래치·단조 상향 스탑선을 갱신하고 종가를 반환한다."""
    close_val = float(td.close_arr[bar_idx])
    high_val = float(td.high_arr[bar_idx])
    low_val = float(td.low_arr[bar_idx])
    if math.isfinite(high_val) and pos.avg_raw_entry > 0.0:
        pos.mfe_pct = max(pos.mfe_pct, high_val / pos.avg_raw_entry - 1.0)
    if math.isfinite(low_val) and pos.avg_raw_entry > 0.0:
        pos.mae_pct = min(pos.mae_pct, low_val / pos.avg_raw_entry - 1.0)

    if math.isfinite(close_val) and close_val > 0.0:
        pos.h_max_close = max(pos.h_max_close, close_val)
        if close_val >= pos.arm_px:
            pos.armed = True
            _release_reserve(state, pos)
            pos.scale_in_complete = True
        if close_val >= pos.tp1_px:
            pos.armed = True
            pos.tp1_taken = True
            _release_reserve(state, pos)
            pos.scale_in_complete = True

    candidate = pos.emergency_stop
    if pos.scale_in_complete:
        candidate = max(candidate, pos.atr_stop)
    if pos.armed:
        candidate = max(candidate, pos.floor_px)
    atr_now = float(td.atr_arr[bar_idx])
    if pos.tp1_taken and math.isfinite(atr_now) and atr_now > 0.0:
        candidate = max(candidate, pos.h_max_close - state.cfg.k_trail * atr_now)
    pos.stop_px = max(pos.stop_px, candidate)
    return close_val


def _update_position_close(
    state: _PortfolioState,
    pos: _ActivePosition,
    td: _TickerData,
    bar: _BarCtx,
) -> None:
    """종가 시점 단일 보유 포지션의 청산·부분익절·분할매수 예약을 판정한다."""
    close_val = _update_latches_and_stop(state, pos, td, bar.idx)
    if math.isfinite(close_val) and close_val > 0.0 and close_val <= pos.stop_px:
        _release_reserve(state, pos)
        pos.pending_tp1 = False
        pos.pending_scale_in_target = None
        if pos.tp1_taken:
            pos.pending_exit_reason = ExitReason.TREND_EXHAUST
        elif pos.armed:
            pos.pending_exit_reason = ExitReason.TAKE_PROFIT
        else:
            pos.pending_exit_reason = ExitReason.STOP_LOSS
        return

    held_days = bar.idx - pos.entry_fill_pos + 1
    stale_hold = not pos.tp1_taken and held_days >= state.cfg.max_hold
    if stale_hold or held_days >= state.cfg.hard_max_hold:
        _release_reserve(state, pos)
        pos.pending_tp1 = False
        pos.pending_scale_in_target = None
        pos.pending_exit_reason = ExitReason.TIME_STOP
        return

    if pos.tp1_taken and not pos.tp1_executed:
        pos.pending_tp1 = True

    if pos.armed or pos.scale_in_complete:
        return
    if held_days >= state.cfg.max_scale_in_days:
        _release_reserve(state, pos)
        pos.scale_in_complete = True
    elif not bar.is_last and pos.pending_scale_in_target is None and math.isfinite(close_val):
        lv_3 = pos.p1 - state.cfg.k_buy2 * pos.atr_entry
        lv_2 = pos.p1 - state.cfg.k_buy1 * pos.atr_entry
        if pos.filled_tranches < _TRANCHE_3 and close_val <= lv_3:
            pos.pending_scale_in_target = _TRANCHE_3
        elif pos.filled_tranches == _TRANCHE_1 and close_val <= lv_2:
            pos.pending_scale_in_target = _TRANCHE_2


def _force_close_end_of_window(
    state: _PortfolioState,
    tickers: Mapping[str, _TickerData],
    bar: _BarCtx,
) -> None:
    """평가 구간 최종 봉에서 잔여 포지션을 강제 청산한다."""
    for code in state.codes:
        state.pending_entries[code] = None
        pos = state.positions[code]
        if pos is None:
            continue
        close_val = float(tickers[code].close_arr[bar.idx])
        if math.isfinite(close_val) and close_val > 0.0:
            _close_position_full(state, pos, bar, round(close_val), ExitReason.EARLY_FAIL)
        else:
            state.diagnostics["stale"] += 1
            _release_reserve(state, pos)
            pos.pending_exit_reason = None


def _queue_new_entries(
    state: _PortfolioState,
    tickers: Mapping[str, _TickerData],
    bar: _BarCtx,
) -> None:
    """종가 시점 미보유 종목의 1차 진입 신호 및 재진입 락아웃을 판정해 예약한다."""
    for code in state.codes:
        if state.positions[code] is not None:
            continue
        td = tickers[code]
        if not bool(td.sig_arr[bar.idx]):
            continue
        last_exit = state.last_exit_fill_pos[code]
        if last_exit is not None:
            diff = bar.idx - last_exit
            blocked = (
                diff <= state.cfg.stop_lockout_bars
                if state.last_exit_is_stop[code]
                else diff < state.cfg.profit_lockout_bars
            )
            if blocked:
                state.diagnostics["lockout_rejected"] += 1
                continue
        atr_val = float(td.atr_arr[bar.idx])
        if not math.isfinite(atr_val) or atr_val <= 0.0:
            state.diagnostics["geometry_skipped"] += 1
            continue
        state.pending_entries[code] = (bar.idx, atr_val)


def _handle_close_phase(
    state: _PortfolioState,
    tickers: Mapping[str, _TickerData],
    bench_ret_arr: np.ndarray,
    bar: _BarCtx,
) -> None:
    """장 마감(종가) 단계에서 말일 강제청산, Kill-Switch, 포지션 관리, 신규 진입을 판정한다."""
    if bar.is_last:
        _force_close_end_of_window(state, tickers, bar)
        return

    bench_ret = float(bench_ret_arr[bar.idx])
    if math.isfinite(bench_ret) and bench_ret <= -state.cfg.market_crash_pct:
        state.diagnostics["kill_switch_triggers"] += 1
        for code in state.codes:
            state.pending_entries[code] = None
            pos = state.positions[code]
            if pos is not None:
                _release_reserve(state, pos)
                pos.pending_tp1 = False
                pos.pending_scale_in_target = None
                if pos.pending_exit_reason is None:
                    pos.pending_exit_reason = ExitReason.PORTFOLIO_STOP
        return

    for code in state.codes:
        pos = state.positions[code]
        if pos is not None and pos.pending_exit_reason is None:
            _update_position_close(state, pos, tickers[code], bar)

    _queue_new_entries(state, tickers, bar)


def _record_mark_to_market(
    state: _PortfolioState,
    tickers: Mapping[str, _TickerData],
    bar_idx: int,
) -> None:
    """일별 마감 시점의 가용·예약·총현금, 평가액 및 총자산을 기록한다."""
    invested = 0.0
    for code in state.codes:
        pos = state.positions[code]
        if pos is None:
            continue
        close_val = float(tickers[code].close_arr[bar_idx])
        if math.isfinite(close_val) and close_val > 0.0:
            pos.last_valid_close = close_val
            mark_px = close_val
        else:
            mark_px = pos.last_valid_close
        invested += float(pos.qty) * mark_px

    total_cash = state.available_cash + state.reserved_cash
    total_equity = total_cash + invested
    state.ref_equity = total_equity
    state.avail_cash_vals.append(state.available_cash)
    state.res_cash_vals.append(state.reserved_cash)
    state.total_cash_vals.append(total_cash)
    state.invested_vals.append(invested)
    state.equity_vals.append(total_equity)


def run_portfolio(
    inds: Mapping[str, pd.DataFrame],
    signals: Mapping[str, pd.Series],
    bench: pd.DataFrame,
    spec: RunSpec,
    *,
    entry_scores: Mapping[tuple[date, str], float] | None = None,
) -> PortfolioRunResult:
    """공유 포트폴리오 자본 위에서 분할/일괄 매수·2단 ATR 하이브리드 청산을 실행한다."""
    codes = tuple(sorted(inds))
    cal = pd.DatetimeIndex(bench.index[(bench.index >= spec.start) & (bench.index <= spec.end)])
    n = len(cal)
    bar_dates = [pd.Timestamp(ts).date() for ts in cal]
    state = _PortfolioState(
        codes=codes,
        cfg=spec.cfg,
        tracker=_RunCostTracker(spec.cost),
        available_cash=float(spec.starting_capital),
        ref_equity=float(spec.starting_capital),
        positions=dict.fromkeys(codes),
        pending_entries=dict.fromkeys(codes),
        last_exit_fill_pos=dict.fromkeys(codes),
        last_exit_is_stop=dict.fromkeys(codes, False),
        entry_signal_positions={c: [] for c in codes},
        exit_fill_positions={c: [] for c in codes},
        stop_exit_fill_positions={c: [] for c in codes},
        bar_dates=tuple(bar_dates),
        entry_scores=entry_scores,
    )

    if n == 0:
        empty_summary = BacktestSummary(0.0, 0.0, 0.0, 0.0, 0.0, 0, 0, 0, 0.0)
        empty_curve = pd.DataFrame({"equity": pd.Series(dtype=float)}, index=cal)
        return PortfolioRunResult(
            summary=empty_summary,
            equity_curve=empty_curve,
            trades=[],
            equity=pd.Series(dtype=float, index=cal),
            available_cash=[],
            reserved_cash=[],
            total_cash=[],
            invested=[],
            entry_signal_positions_by_code=state.entry_signal_positions,
            exit_fill_positions_by_code=state.exit_fill_positions,
            stop_exit_fill_positions_by_code=state.stop_exit_fill_positions,
            fifo_lots=[],
            cost_counts=[],
            total_buy_calls=0,
            total_sell_calls=0,
            total_buy_qty=0,
            total_sell_qty=0,
            total_fees=0,
            diagnostics=state.diagnostics,
        )

    tickers: dict[str, _TickerData] = {}
    for code in codes:
        aligned = inds[code].reindex(cal)
        sig_aligned = signals[code].reindex(cal, fill_value=False).fillna(False)
        tickers[code] = _TickerData(
            code=code,
            open_arr=pd.to_numeric(aligned["open"], errors="coerce").to_numpy(dtype=float),
            high_arr=pd.to_numeric(aligned["high"], errors="coerce").to_numpy(dtype=float),
            low_arr=pd.to_numeric(aligned["low"], errors="coerce").to_numpy(dtype=float),
            close_arr=pd.to_numeric(aligned["close"], errors="coerce").to_numpy(dtype=float),
            atr_arr=pd.to_numeric(aligned["atr14"], errors="coerce").to_numpy(dtype=float),
            adtv20_arr=pd.to_numeric(aligned["adtv20"], errors="coerce").to_numpy(dtype=float),
            tradable_arr=aligned["tradable"].fillna(False).to_numpy(dtype=bool),
            sig_arr=sig_aligned.to_numpy(dtype=bool),
        )

    # 벤치마크 직전 거래일 종가 수익률은 구간 시작 직전 봉까지 포함해 인과적으로 계산한다.
    bench_closes = pd.to_numeric(bench["close"], errors="coerce").astype(float)
    bench_ret_arr = bench_closes.pct_change().reindex(cal).to_numpy(dtype=float)

    for bar_idx in range(n):
        bar = _BarCtx(idx=bar_idx, day=bar_dates[bar_idx], is_last=(bar_idx == n - 1))
        _handle_open_phase(state, tickers, bar)
        _handle_close_phase(state, tickers, bench_ret_arr, bar)
        _record_mark_to_market(state, tickers, bar_idx)

    trades_sorted = sorted(
        state.trades,
        key=lambda t: (t.entry_date, t.exit_date, t.code),
    )
    summary = compute_summary(
        equity=state.equity_vals,
        trades=trades_sorted,
        dates=bar_dates,
        starting_capital=spec.starting_capital,
        total_fees=state.total_fees,
    )
    eq_series = pd.Series(state.equity_vals, index=cal, dtype=float)
    equity_curve = pd.DataFrame({"equity": eq_series}, index=cal)
    cost_counts = [(lot.entry_cost_n, lot.exit_cost_n) for lot in state.fifo_lots]

    return PortfolioRunResult(
        summary=summary,
        equity_curve=equity_curve,
        trades=trades_sorted,
        equity=eq_series,
        available_cash=state.avail_cash_vals,
        reserved_cash=state.res_cash_vals,
        total_cash=state.total_cash_vals,
        invested=state.invested_vals,
        entry_signal_positions_by_code=state.entry_signal_positions,
        exit_fill_positions_by_code=state.exit_fill_positions,
        stop_exit_fill_positions_by_code=state.stop_exit_fill_positions,
        fifo_lots=state.fifo_lots,
        cost_counts=cost_counts,
        total_buy_calls=state.tracker.total_buy_calls,
        total_sell_calls=state.tracker.total_sell_calls,
        total_buy_qty=state.tracker.total_buy_qty,
        total_sell_qty=state.tracker.total_sell_qty,
        total_fees=state.total_fees,
        diagnostics=state.diagnostics,
    )


def g1_trend_spread(
    inds: Mapping[str, pd.DataFrame],
    masks: Mapping[str, pd.Series],
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
    horizon: int = G1_HORIZON,
) -> tuple[float, int, int]:
    """IS 구간 내 활성 신호와 비겹침 비신호일의 20영업일 선도 수익률 스프레드를 계산한다."""
    active_rets: list[float] = []
    inactive_rets: list[float] = []

    for code, ind in inds.items():
        if ind.empty or code not in masks:
            continue
        idx = ind.index
        n = len(idx)
        in_is = np.asarray((idx >= start) & (idx <= end), dtype=bool)
        sig = masks[code].reindex(idx, fill_value=False).fillna(False).to_numpy(dtype=bool)
        open_arr = pd.to_numeric(ind["open"], errors="coerce").to_numpy(dtype=float)
        close_arr = pd.to_numeric(ind["close"], errors="coerce").to_numpy(dtype=float)

        occupied = np.zeros(n, dtype=bool)
        for pos in range(n):
            if in_is[pos] and sig[pos]:
                occupied[pos + 1 : min(pos + horizon + 1, n)] = True

        for pos in range(n):
            if not in_is[pos] or pos + horizon >= n:
                continue
            if idx[pos + horizon] > end:
                continue
            o1 = float(open_arr[pos + 1])
            c_end = float(close_arr[pos + horizon])
            if not (math.isfinite(o1) and o1 > 0.0 and math.isfinite(c_end) and c_end > 0.0):
                continue
            ret = c_end / o1 - 1.0
            if sig[pos]:
                active_rets.append(ret)
            elif not bool(occupied[pos + 1 : pos + horizon + 1].any()):
                inactive_rets.append(ret)

    n_active = len(active_rets)
    n_inactive = len(inactive_rets)
    if n_active == 0 or n_inactive == 0:
        return (float("nan"), n_active, n_inactive)
    return (float(np.mean(active_rets) - np.mean(inactive_rets)), n_active, n_inactive)


def raw_sharpe(equity_curve: pd.DataFrame) -> float:
    """자산곡선 DataFrame에서 반올림 없는 연율화 일간 Sharpe 비율을 계산한다."""
    if equity_curve.empty or "equity" not in equity_curve.columns:
        return 0.0
    rets = pd.to_numeric(equity_curve["equity"], errors="coerce").pct_change().dropna()
    rets = rets[np.isfinite(rets)]
    if len(rets) < _MIN_SHARPE_SAMPLES:
        return 0.0
    std = float(rets.std())
    if not math.isfinite(std) or std <= 0.0:
        return 0.0
    mean = float(rets.mean())
    if not math.isfinite(mean):
        return 0.0
    return float(mean / std * math.sqrt(_TRADING_DAYS_PER_YEAR))


def placebo_masks(
    inds: Mapping[str, pd.DataFrame],
    masks: Mapping[str, pd.Series],
    seed: int,
    window: tuple[pd.Timestamp, pd.Timestamp],
    min_position: int = WARMUP_BARS,
) -> dict[str, pd.Series]:
    """종목별 유효 IS 달력(``position >= min_position``)에서 원 신호 건수만큼 비복원 추출한다."""
    start, end = window
    rng = random.Random(seed)
    out: dict[str, pd.Series] = {}
    for code in sorted(inds):
        ind = inds[code]
        orig_mask = masks[code]
        pos_ok = np.arange(len(ind)) >= min_position
        is_mask = pd.Series(
            ((ind.index >= start) & (ind.index <= end)) & pos_ok,
            index=ind.index,
            dtype=bool,
        )
        aligned_orig = orig_mask.reindex(ind.index, fill_value=False).fillna(False).astype(bool)
        k = int((aligned_orig & is_mask).sum())
        is_dates = list(ind.index[is_mask])
        sampled = rng.sample(is_dates, k) if k > 0 else []
        out[code] = pd.Series(
            orig_mask.index.isin(sampled),
            index=orig_mask.index,
            dtype=bool,
        )
    return out


def prefix_cuts(n: int) -> tuple[int, ...]:
    """길이 ``n``의 달력에서 사용할 prefix 절단 길이 ``(n//2, 2n//3, 4n//5)``를 반환한다."""
    return tuple(dict.fromkeys(c for c in (n // 2, (2 * n) // 3, (4 * n) // 5) if 0 < c < n))
