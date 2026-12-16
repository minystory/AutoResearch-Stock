"""H-015 ZLR(Zero Line Reject) ETF 전략 핵심 설정·비용·지표·신호 모듈.

사전 등록 명세(H-015)의 동결 상수, 설정·비용 데이터클래스, 인과적 지표 계산
및 진입 신호 필터링 순수 함수를 제공한다.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from src.backtest.summary import BacktestSummary, TradeRecord, compute_summary
from src.research.zlr_signals import classic_cci, zlr_entry_bars
from src.rule_engine.exit import ExitReason

# 포트폴리오 초기 자본 및 슬롯/거래비용 상수(동결).
CAPITAL = 50_000_000
COMMISSION = 0.00015
SLIPPAGE = 0.002

# 유동성·예열·재진입 락아웃 상수(동결).
ADTV_WINDOW = 20
ADTV_FLOOR = 2_000_000_000.0
WARMUP_BARS = 30
REENTRY_LOCKOUT = 5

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
FIXED_HORIZONS = (1, 3, 5, 10, 20)

PRICE_COLUMNS = ("open", "high", "low", "close", "volume")


@dataclass(frozen=True, slots=True)
class H015Config:
    """H-015 ZLR 전략 하이퍼파라미터 설정(동결 기본값)."""

    cci_period: int = 9
    trend_level: float = 100.0
    hook_max: float = 150.0
    trend_window: int = 20
    sustain_window: int = 6
    min_position: int = 25
    max_hold_days: int = 20
    reentry_lockout: int = 5


DEFAULT_CONFIG = H015Config()

# 사전 등록된 지터 4종 설정.
JITTER_CONFIGS: tuple[H015Config, ...] = (
    H015Config(cci_period=10),
    H015Config(trend_level=110.0),
    H015Config(sustain_window=5),
    H015Config(max_hold_days=15),
)


@dataclass(frozen=True, slots=True)
class H015Cost:
    """ETF 왕복 거래비용 모델(매도세 0, 수수료+슬리피지 반영 정수 체결가)."""

    commission: float = COMMISSION
    slippage: float = SLIPPAGE

    def buy_price(self, price: int) -> int:
        """매수 호가 기준 수수료·슬리피지를 가산한 체결가를 반환한다."""
        return int(price * (1.0 + self.commission + self.slippage))

    def sell_price(self, price: int) -> int:
        """매도 호가 기준 수수료·슬리피지를 차감한 체결가를 반환한다(ETF 매도세 0)."""
        return int(price * (1.0 - self.commission - self.slippage))


def compute_indicators(frame: pd.DataFrame, cfg: H015Config = DEFAULT_CONFIG) -> pd.DataFrame:
    """OHLCV 일봉에 인과적 지표(CCI, ADTV20, 거래가능, 원시 ZLR 신호)를 계산해 붙인다.

    모든 지표와 신호는 현재 봉까지의 과거 데이터만 참조한다(미래참조 0).

    Args:
        frame: ``open``, ``high``, ``low``, ``close``, ``volume`` 컬럼을 포함한 일봉 DataFrame.
        cfg: ZLR 및 CCI 파라미터 설정. 기본값은 동결 설정(:data:`DEFAULT_CONFIG`).

    Returns:
        입력 인덱스와 기존 컬럼(OHLCV는 float 강제)을 보존하고 ``cci9``, ``adtv20``,
        ``tradable``(bool), ``signal_raw``(bool) 컬럼을 추가한 DataFrame 복사본.
    """
    out = frame.copy()
    for column in PRICE_COLUMNS:
        out[column] = pd.to_numeric(out[column], errors="coerce").astype(float)

    typical = (out["high"] + out["low"] + out["close"]) / 3.0
    cci9 = classic_cci(typical, cfg.cci_period)
    adtv20 = (out["close"] * out["volume"]).rolling(ADTV_WINDOW).mean()

    ohlc = out[["open", "high", "low", "close"]].to_numpy(dtype=float)
    finite_ohlc = pd.Series(np.isfinite(ohlc).all(axis=1), index=out.index, dtype=bool)
    tradable = (
        ((out["open"] > 0.0) & finite_ohlc & (out["volume"] > 0.0)).fillna(False).astype(bool)
    )

    zlr = zlr_entry_bars(
        cci9,
        trend_level=cfg.trend_level,
        hook_max=cfg.hook_max,
        trend_window=cfg.trend_window,
        sustain_window=cfg.sustain_window,
        min_position=cfg.min_position,
    )
    signal_raw = (zlr & (adtv20 >= ADTV_FLOOR) & tradable).fillna(False).astype(bool)

    out["cci9"] = cci9
    out["adtv20"] = adtv20
    out["tradable"] = tradable
    out["signal_raw"] = signal_raw
    return out


def compute_signal_series(
    frame: pd.DataFrame,
    cfg: H015Config,
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
) -> pd.Series:
    """주어진 기간 ``[start, end]`` 내 유효한 원시 ZLR 진입 신호 bool Series를 반환한다.

    Args:
        frame: OHLCV 일봉 DataFrame.
        cfg: 지터 평가 등을 포함한 H-015 전략 설정.
        start: 포함할 시작 타임스탬프(inclusive).
        end: 포함할 종료 타임스탬프(inclusive).

    Returns:
        ``frame.index``를 보존하는 bool Series. ``start <= index <= end`` 및
        ``signal_raw``가 모두 참인 봉만 True다.
    """
    ind = compute_indicators(frame, cfg)
    in_window = pd.Series((ind.index >= start) & (ind.index <= end), index=ind.index, dtype=bool)
    return (ind["signal_raw"] & in_window).fillna(False).astype(bool)


DIAGNOSTIC_KEYS: tuple[str, ...] = (
    "lockout_rejected",
    "no_next_bar",
    "untradable_entry_skipped",
    "halt",
    "stale",
    "entries",
    "hook_exits",
    "time_stop_exits",
    "forced_exits",
    "locked_cap_entries",
)


@dataclass(frozen=True, slots=True)
class SlotResult:
    """단일 ETF 슬롯의 IS 백테스트 시뮬레이션 결과."""

    equity: pd.Series
    trades: list[TradeRecord]
    entry_signal_positions: list[int]
    exit_fill_positions: list[int]
    cost_counts: list[tuple[int, int]]
    total_buy_calls: int
    total_sell_calls: int
    cash: list[float]
    invested: list[float]
    diagnostics: dict[str, int]
    total_fees: int


@dataclass(frozen=True, slots=True)
class PortfolioResult:
    """슬롯 결합 포트폴리오 백테스트 요약 및 자산곡선 결과."""

    summary: BacktestSummary
    equity_curve: pd.DataFrame
    trades: list[TradeRecord]
    total_fees: int
    diagnostics: dict[str, int]


class _RunCostTracker:
    """실제 체결된 매수·매도 비용 호출 횟수를 계측하는 내부 추적기."""

    def __init__(self, cost: H015Cost) -> None:
        self._cost = cost
        self.total_buy_calls: int = 0
        self.total_sell_calls: int = 0

    def quote_buy(self, price: int) -> int:
        """카운터를 증가시키지 않고 매수 예상 체결가를 계산한다."""
        return self._cost.buy_price(price)

    def buy_fill(self, price: int) -> int:
        """실제 매수 체결 시 호출하며 매수 비용 적용 횟수를 1 증가시킨다."""
        self.total_buy_calls += 1
        return self._cost.buy_price(price)

    def sell_fill(self, price: int) -> int:
        """실제 매도 체결 시 호출되며 매도 비용 적용 횟수를 1 증가시킨다."""
        self.total_sell_calls += 1
        return self._cost.sell_price(price)


@dataclass(slots=True)
class _OpenPosition:
    """보유 중인 단일 슬롯 포지션 상태."""

    qty: int
    entry_price: int
    entry_fee: int
    entry_date: date
    entry_fill_pos: int
    entry_cost_n: int
    last_valid_close: float


@dataclass(slots=True)
class _SimState:
    """슬롯 일별 시뮬레이션 진행 상태 및 누적 결과."""

    code: str
    cfg: H015Config
    tracker: _RunCostTracker
    cash: float
    pos: _OpenPosition | None = None
    exit_fill_pos: int | None = None
    pending_entry_signal_pos: int | None = None
    pending_exit_reason: ExitReason | None = None
    trades: list[TradeRecord] = field(default_factory=list)
    entry_signal_positions: list[int] = field(default_factory=list)
    exit_fill_positions: list[int] = field(default_factory=list)
    cost_counts: list[tuple[int, int]] = field(default_factory=list)
    equity_vals: list[float] = field(default_factory=list)
    cash_vals: list[float] = field(default_factory=list)
    invested_vals: list[float] = field(default_factory=list)
    diagnostics: dict[str, int] = field(default_factory=lambda: dict.fromkeys(DIAGNOSTIC_KEYS, 0))
    total_fees: int = 0


def _close_position(
    state: _SimState,
    bar_idx: int,
    raw_exit_px: int,
    exit_date_val: date,
    exit_reason: ExitReason,
) -> None:
    """보유 포지션을 청산 체결하고 상태·거래·비용·진단 지표를 갱신한다."""
    pos = state.pos
    if pos is None:
        return
    sell_px = state.tracker.sell_fill(raw_exit_px)
    state.cash += float(sell_px * pos.qty)
    exit_fee = (raw_exit_px - sell_px) * pos.qty
    state.total_fees += pos.entry_fee + exit_fee
    ret_pct = round((sell_px / pos.entry_price - 1.0) * 100.0, 2)
    profit_krw = (sell_px - pos.entry_price) * pos.qty
    state.trades.append(
        TradeRecord(
            code=state.code,
            entry_date=pos.entry_date,
            exit_date=exit_date_val,
            entry_price=pos.entry_price,
            exit_price=sell_px,
            exit_reason=exit_reason,
            return_pct=ret_pct,
            profit_krw=profit_krw,
        )
    )
    state.cost_counts.append((pos.entry_cost_n, 1))
    state.exit_fill_positions.append(bar_idx)
    if exit_reason == ExitReason.TREND_EXHAUST:
        state.diagnostics["hook_exits"] += 1
    elif exit_reason == ExitReason.TIME_STOP:
        state.diagnostics["time_stop_exits"] += 1
    else:
        state.diagnostics["forced_exits"] += 1
    state.exit_fill_pos = bar_idx
    state.pos = None
    state.pending_exit_reason = None


def _handle_open_phase(
    state: _SimState,
    bar_idx: int,
    bar_date: date,
    arrays: tuple[np.ndarray, np.ndarray, np.ndarray],
) -> None:
    """장 시작(시가) 단계에서 예약된 청산 또는 진입 주문을 처리한다."""
    open_arr, adtv20_arr, tradable_arr = arrays
    open_val = float(open_arr[bar_idx])
    is_tradable = bool(tradable_arr[bar_idx]) and math.isfinite(open_val) and open_val > 0.0

    if state.pos is not None and state.pending_exit_reason is not None:
        if not is_tradable:
            state.diagnostics["halt"] += 1
            return
        _close_position(state, bar_idx, round(open_val), bar_date, state.pending_exit_reason)
        return

    if state.pos is None and state.pending_entry_signal_pos is not None:
        d_pos = state.pending_entry_signal_pos
        state.pending_entry_signal_pos = None
        adtv_val = float(adtv20_arr[d_pos])
        if not is_tradable or not math.isfinite(adtv_val) or adtv_val <= 0.0:
            state.diagnostics["untradable_entry_skipped"] += 1
            return
        open_px = round(open_val)
        adtv_cap = 0.01 * adtv_val
        cap = min(state.cash, adtv_cap)
        quote_buy = state.tracker.quote_buy(open_px)
        qty = math.floor(cap / quote_buy) if quote_buy > 0 else 0
        if qty <= 0:
            return
        buy_px = state.tracker.buy_fill(open_px)
        if adtv_cap < state.cash:
            state.diagnostics["locked_cap_entries"] += 1
        state.cash -= float(buy_px * qty)
        state.pos = _OpenPosition(
            qty=qty,
            entry_price=buy_px,
            entry_fee=(buy_px - open_px) * qty,
            entry_date=bar_date,
            entry_fill_pos=bar_idx,
            entry_cost_n=1,
            last_valid_close=float(buy_px),
        )
        state.entry_signal_positions.append(d_pos)
        state.diagnostics["entries"] += 1


def _handle_close_phase(
    state: _SimState,
    bar_idx: int,
    bar_date: date,
    is_last_bar: bool,
    arrays: tuple[np.ndarray, np.ndarray, np.ndarray],
) -> None:
    """장 마감(종가) 단계에서 청산/강제청산 및 신규 진입 예약을 판정한다."""
    close_arr, cci_arr, sig_arr = arrays
    forced_closed_today = False
    if state.pos is not None:
        if is_last_bar:
            close_val = float(close_arr[bar_idx])
            if math.isfinite(close_val) and close_val > 0.0:
                _close_position(
                    state, bar_idx, round(close_val), bar_date, ExitReason.PORTFOLIO_STOP
                )
                forced_closed_today = True
            else:
                state.diagnostics["stale"] += 1
                state.pending_exit_reason = None
        elif state.pending_exit_reason is None:
            curr_cci = float(cci_arr[bar_idx])
            prev_cci = float(cci_arr[bar_idx - 1]) if bar_idx > 0 else math.nan
            hook = (
                bar_idx > 0
                and math.isfinite(curr_cci)
                and math.isfinite(prev_cci)
                and curr_cci < prev_cci
            )
            held_days = bar_idx - state.pos.entry_fill_pos + 1
            if hook:
                state.pending_exit_reason = ExitReason.TREND_EXHAUST
            elif held_days >= state.cfg.max_hold_days:
                state.pending_exit_reason = ExitReason.TIME_STOP

    if state.pos is None and not forced_closed_today and bool(sig_arr[bar_idx]):
        in_lockout = (
            state.exit_fill_pos is not None
            and (bar_idx - state.exit_fill_pos) <= state.cfg.reentry_lockout
        )
        if in_lockout:
            state.diagnostics["lockout_rejected"] += 1
        elif is_last_bar:
            state.diagnostics["no_next_bar"] += 1
        else:
            state.pending_entry_signal_pos = bar_idx


def _record_mark_to_market(state: _SimState, close_val: float) -> None:
    """일별 마감 시점의 현금·평가액·총자산을 기록한다."""
    if state.pos is None:
        state.cash_vals.append(state.cash)
        state.invested_vals.append(0.0)
        state.equity_vals.append(state.cash)
        return
    if math.isfinite(close_val) and close_val > 0.0:
        state.pos.last_valid_close = close_val
        mark_px = close_val
    else:
        mark_px = state.pos.last_valid_close
    inv = float(state.pos.qty) * mark_px
    state.cash_vals.append(state.cash)
    state.invested_vals.append(inv)
    state.equity_vals.append(state.cash + inv)


def run_slot(  # noqa: PLR0913, PLR0917 — 태스크 명세 공개 시그니처 유지
    ind: pd.DataFrame,
    signals: pd.Series,
    cost: H015Cost,
    cfg: H015Config,
    slot_capital: float,
    code: str,
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
) -> SlotResult:
    """단일 ETF 슬롯을 인과적 D+1 시가 체결 규칙으로 시뮬레이션한다.

    Args:
        ind: ``open/high/low/close/volume/cci9/adtv20/tradable`` 컬럼을 포함한 지표 DataFrame.
        signals: ``ind.index``와 정렬된 bool 진입 신호 Series.
        cost: 매수·매도 거래비용 모델.
        cfg: H-015 전략 파라미터 설정.
        slot_capital: 슬롯 배정 초기 현금(원).
        code: 종목/ETF 코드.
        start: 시뮬레이션 시작 타임스탬프(inclusive).
        end: 시뮬레이션 종료 타임스탬프(inclusive).

    Returns:
        IS 달력 기준 일별 자산곡선, 체결 거래, 실측 비용 호출 수 및
        진단 지표가 담긴 :class:`SlotResult`.
    """
    cal = pd.DatetimeIndex(ind.index[(ind.index >= start) & (ind.index <= end)])
    n = len(cal)
    state = _SimState(
        code=code,
        cfg=cfg,
        tracker=_RunCostTracker(cost),
        cash=float(slot_capital),
    )
    if n == 0:
        return SlotResult(
            equity=pd.Series(dtype=float, index=cal),
            trades=state.trades,
            entry_signal_positions=state.entry_signal_positions,
            exit_fill_positions=state.exit_fill_positions,
            cost_counts=state.cost_counts,
            total_buy_calls=0,
            total_sell_calls=0,
            cash=state.cash_vals,
            invested=state.invested_vals,
            diagnostics=state.diagnostics,
            total_fees=0,
        )

    sub_ind = ind.loc[cal]
    sig_arr = signals.reindex(cal, fill_value=False).fillna(False).to_numpy(dtype=bool)
    open_arr = pd.to_numeric(sub_ind["open"], errors="coerce").to_numpy(dtype=float)
    close_arr = pd.to_numeric(sub_ind["close"], errors="coerce").to_numpy(dtype=float)
    cci_arr = pd.to_numeric(sub_ind["cci9"], errors="coerce").to_numpy(dtype=float)
    adtv20_arr = pd.to_numeric(sub_ind["adtv20"], errors="coerce").to_numpy(dtype=float)
    tradable_arr = sub_ind["tradable"].fillna(False).to_numpy(dtype=bool)
    bar_dates = [pd.Timestamp(ts).date() for ts in cal]

    open_arrays = (open_arr, adtv20_arr, tradable_arr)
    close_arrays = (close_arr, cci_arr, sig_arr)
    for t in range(n):
        _handle_open_phase(state, t, bar_dates[t], open_arrays)
        _handle_close_phase(state, t, bar_dates[t], t == n - 1, close_arrays)
        _record_mark_to_market(state, float(close_arr[t]))

    return SlotResult(
        equity=pd.Series(state.equity_vals, index=cal, dtype=float),
        trades=state.trades,
        entry_signal_positions=state.entry_signal_positions,
        exit_fill_positions=state.exit_fill_positions,
        cost_counts=state.cost_counts,
        total_buy_calls=state.tracker.total_buy_calls,
        total_sell_calls=state.tracker.total_sell_calls,
        cash=state.cash_vals,
        invested=state.invested_vals,
        diagnostics=state.diagnostics,
        total_fees=state.total_fees,
    )


def combine_slots(
    slots: Mapping[str, SlotResult],
    calendar: pd.DatetimeIndex,
    starting_capital: int,
) -> PortfolioResult:
    """여러 ETF 슬롯 결과를 마스터 달력에 정렬·합산하여 포트폴리오 요약을 생성한다.

    각 슬롯 자산곡선은 ``calendar``로 재색인 후 순방향 채움(``ffill``)만 적용하며,
    상장 전 선행 구간은 역방향 채움(``bfill``) 없이 해당 슬롯 초기 자본으로 채운다.
    """
    diagnostics: dict[str, int] = dict.fromkeys(DIAGNOSTIC_KEYS, 0)
    for slot in slots.values():
        for key, value in slot.diagnostics.items():
            diagnostics[key] = diagnostics.get(key, 0) + int(value)

    all_trades = sorted(
        (trade for slot in slots.values() for trade in slot.trades),
        key=lambda t: (t.entry_date, t.exit_date, t.code),
    )
    total_fees = sum(slot.total_fees for slot in slots.values())

    if len(calendar) == 0:
        empty_summary = BacktestSummary(0.0, 0.0, 0.0, 0.0, 0.0, 0, 0, total_fees, 0.0)
        empty_curve = pd.DataFrame({"equity": pd.Series(dtype=float)}, index=calendar)
        return PortfolioResult(
            summary=empty_summary,
            equity_curve=empty_curve,
            trades=all_trades,
            total_fees=total_fees,
            diagnostics=diagnostics,
        )

    if not slots:
        total_equity = pd.Series(float(starting_capital), index=calendar, dtype=float)
    else:
        default_slot_cap = float(starting_capital) / len(slots)
        total_equity = pd.Series(0.0, index=calendar, dtype=float)
        for slot in slots.values():
            if slot.cash:
                slot_cap = float(slot.cash[0])
            elif not slot.equity.empty:
                slot_cap = float(slot.equity.iloc[0])
            else:
                slot_cap = default_slot_cap
            aligned = slot.equity.astype(float).reindex(calendar).ffill().fillna(slot_cap)
            total_equity = total_equity + aligned

    dates = [pd.Timestamp(ts).date() for ts in calendar]
    equity_list = [float(val) for val in total_equity.to_numpy(dtype=float)]
    summary = compute_summary(
        equity=equity_list,
        trades=all_trades,
        dates=dates,
        starting_capital=starting_capital,
        total_fees=total_fees,
    )
    equity_curve = pd.DataFrame({"equity": total_equity.astype(float)}, index=calendar)
    return PortfolioResult(
        summary=summary,
        equity_curve=equity_curve,
        trades=all_trades,
        total_fees=total_fees,
        diagnostics=diagnostics,
    )
