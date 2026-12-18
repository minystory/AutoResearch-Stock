"""
AutoResearchStock — Backtest engine with transaction cost model.

Simulates a trading strategy over historical OHLCV data, computing:
  - Net return (after costs)
  - Maximum drawdown (MDD)
  - Sharpe ratio
  - Hit ratio (win rate)
  - Total trades, turnover

Entry is evaluated at day D close, executed at day D+1 open.
Exit is evaluated at day D close, executed at day D close.
All costs (commission 0.015%, tax 0.3% on sell, slippage 0.2%) are applied.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from src.backtest.kr_guard import (
    adjust_buy_price,
    get_sell_tax_rate,
    is_limit_up,
    is_vi_suspect,
)
from src.rule_engine.advanced import CooldownTracker, compute_trailing_stop, is_weekly_trending
from src.rule_engine.alpha_candidates import (
    SHORT_REVERSION_MAX_HOLD as SHORT_REVERSION_MAX_HOLD_BARS,
)
from src.rule_engine.alpha_candidates import (
    SHORT_REVERSION_STOP_PCT as SHORT_REVERSION_STOP_LOSS_PCT,
)
from src.rule_engine.alpha_candidates import exit_short_reversion, signal_short_reversion
from src.rule_engine.ensemble import active_strategies, build_market_index, regime_history
from src.rule_engine.entry import evaluate_entry
from src.rule_engine.exit import ExitReason, ExitSignal, Position, evaluate_exit
from src.rule_engine.kmomentum import (
    dispatch as kmomentum_dispatch,
    exit_avwap_pullback,
    exit_growth,
    exit_volume_momentum,
    exit_vcp,
)
from src.rule_engine.s003_proxy import STOP_LOSS_PCT as S003_STOP_PCT
from src.rule_engine.s003_proxy import exit_s003, signal_s003
from src.indicators.technical import resolve_anchor
from src.regime.state import (
    ATR_RATIO_BARS,
    MarketState,
    adapt_parameters,
    atr_ratio_of,
    compute_atr_stop_distance,
    position_scale_of,
)
from src.portfolio.allocation import AllocationTarget, AllocatorConfig
from src.portfolio.risk import PortfolioRiskManager, RiskAction, RiskDecision
from src.regime.core_regime import (
    DEFAULT_CORE_REGIME_CONFIG,
    CoreRegimeConfig,
    RegimeSnapshot,
    evaluate_series,
)
from src.regime.state_machine import RegimeState, scan_regimes
from src.backtest.summary import (
    BacktestOutput,
    BacktestSummary,
    TradeRecord,
    build_equity_curve,
    compute_summary,
    empty_output,
)

MIN_DATA_LENGTH = 60
OVERLAY_RECOVERY_MA_WINDOW = 20

# ── Cost model ───────────────────────────────────────────────────────

COMMISSION_RATE = 0.00015  # 0.015%
TAX_RATE_SELL = 0.003      # 0.3% (sell only, KOSPI/KOSDAQ)
SLIPPAGE_RATE = 0.002      # 0.2% per side


@dataclass(frozen=True, slots=True)
class CostModel:
    """Transaction cost parameters."""

    commission_rate: float = COMMISSION_RATE
    tax_rate_sell: float = TAX_RATE_SELL
    slippage_rate: float = SLIPPAGE_RATE

    def buy_cost(self, price: int) -> int:
        """Apply commission + slippage to a buy price. Returns adjusted price."""
        return int(price * (1.0 + self.commission_rate + self.slippage_rate))

    def sell_cost(self, price: int) -> int:
        """Apply commission + tax + slippage to a sell price."""
        return int(price * (1.0 - self.commission_rate - self.tax_rate_sell - self.slippage_rate))


# ── Backtest engine ──────────────────────────────────────────────────

@dataclass
class _OpenPosition:
    """Internal mutable representation of an open position."""

    code: str
    entry_date: date
    entry_price: int
    quantity: int
    # Locked at entry — not recomputed daily
    sl_pct: float = 0.03
    tp_pct: float = 0.10
    hold_limit: int = 20
    cci_period: int = 9
    trailing_atr_mult: float = 3.0
    entry_type: str = "OVERSOLD"
    adx_at_entry: float = 0.0
    prev_trailing_stop: int = 0
    mfe_pct: float = 0.0
    mae_pct: float = 0.0
    fixed_sl: bool = False  # When True, use fixed % SL only (disable ATR/CCI hybrid stops)
    at_risk: bool = False  # Day3: ER<0.3 & ret<0 -> AT_RISK state
    at_risk_er3: float = 0.0  # Saved ER at Day3 for trend comparison
    scaled_level: int = 0  # 0=initial 30%, 1=day1+30%, 2=day3+40%
    km_strategy: str = ""  # Sub-strategy for ensemble positions
    anchor_date: date | None = None  # Fixed AVWAP anchor for pullback exits

    def to_position(self) -> Position:
        return Position(self.code, self.entry_date, self.entry_price, self.quantity)


_KM_EXIT = {
    "growth": exit_growth,
    "vcp": exit_vcp,
    "avwap_pullback": exit_avwap_pullback,
    "volume_momentum": exit_volume_momentum,
}


def allocator_quantity(leg_weight: float, equity: float, price: int, slots_per_leg: int) -> int:
    """목표 leg 비중을 슬롯 수로 나눈 주문 수량."""
    return int((leg_weight * equity / slots_per_leg) // price)


def _position_value(pos: _OpenPosition, prices: dict[str, pd.DataFrame], day: date) -> int:
    """전일 종가 기준 포지션 평가액 (정지 봉이면 직전 종가로 대체)."""
    df = prices.get(pos.code)
    if df is not None:
        window = df.loc[: pd.Timestamp(day)]
        if not window.empty:
            return int(window["close"].iloc[-1]) * pos.quantity
    return pos.entry_price * pos.quantity


def _cost_for_year(base: CostModel, year: int) -> CostModel:
    """Year-aware sell tax; falls back to the base rate outside the table."""
    try:
        rate = get_sell_tax_rate(year)
    except KeyError:
        rate = base.tax_rate_sell
    if rate == base.tax_rate_sell:
        return base
    return CostModel(
        commission_rate=base.commission_rate,
        tax_rate_sell=rate,
        slippage_rate=base.slippage_rate,
    )


def _universe_bench_ret(
    prices: dict[str, pd.DataFrame], codes: list[str], cutoff: date, lookback: int = 20
) -> float | None:
    """Equal-weight mean 20-day return over codes with full history (percent)."""
    rets: list[float] = []
    for code in codes:
        df = prices.get(code)
        if df is None:
            continue
        sub = df[df.index <= pd.Timestamp(cutoff)]
        if len(sub) < lookback + 1:
            continue
        rets.append(float(sub["close"].iloc[-1] / sub["close"].iloc[-lookback - 1] - 1.0) * 100.0)
    if not rets:
        return None
    return sum(rets) / len(rets)


def _kmomentum_exit_reason(entry_price: int, df: pd.DataFrame, exit_close: int) -> ExitReason:
    """Classify a K-momentum exit: ATR stop vs trend/rule exit (approximation).

    The exit functions only report EXIT/HOLD, so the ATR stop is
    re-checked here with the same 2.0 multiplier for the record.
    Prices, not reasons, drive P&L — this affects diagnostics only.
    """
    stop_dist = compute_atr_stop_distance(df, atr_mult=2.0) or 0
    if stop_dist and exit_close <= entry_price - stop_dist:
        return ExitReason.STOP_LOSS
    return ExitReason.TREND_EXHAUST


def run_backtest(
    prices: dict[str, pd.DataFrame],
    universe: dict[date, list[str]],
    capital: int = 10_000_000,
    max_positions: int = 5,
    position_size_pct: float = 0.2,
    risk_pct: float = 0.01,
    cost: CostModel | None = None,
    hold_limit: int = 20,
    cci_period: int = 9,
    sl_pct: float = 0.03,
    tp_pct: float = 0.10,
    sl_override: float | None = None,
    block_bearish_entry: bool = False,
    use_regime_entry: bool = False,  # If set, overrides adaptive SL
    weekly_filter: bool = True,
    cooldown_days: int = 0,
    trailing_atr_mult: float = 3.0,
    debug_stops: bool = False,
    debug_equity: bool = False,
    block_bearish_strict: bool = False,
    early_fail_enabled: bool = False,
    early_fail_day: int = 3,
    early_fail_ratio: float = 0.3,
    profit_protect_mfe: float = 0,
    profit_protect_sl: float = 0,
    profit_protect_trailing: bool = False,
    profit_protect_tiers: str = "",
    require_reversal: bool = False,
    entry_quality_min_score: int = 0,
    scaled_entry: bool = False,
    strategy: str = "cci",
    use_kmomentum: bool = False,
    year_tax_table: bool = False,
    allocator: AllocatorConfig | None = None,
    strategy_params: dict[str, float] | None = None,
    core_regime_market: pd.DataFrame | None = None,
    core_regime_config: CoreRegimeConfig | None = None,
) -> BacktestOutput:
    """Run a full backtest over multi-stock OHLCV data.

    Args:
        prices: {code: DataFrame} with DatetimeIndex and
            OHLCV columns (open, high, low, close, volume).
        universe: {date: [codes]} mapping each trading date to
            the list of stock codes available that day
            (survivorship-bias-free universe).
        capital: Starting capital in KRW (default 10M).
        max_positions: Maximum concurrent open positions.
        position_size_pct: Fraction of current equity per position.
        cost: Transaction cost model (uses defaults if None).
        hold_limit: Maximum holding days before time-stop exit.
        cci_period: CCI lookback period for entry/exit signals.
        sl_pct: Stop-loss percentage below entry.
        tp_pct: Take-profit percentage above entry.
        weekly_filter: Enable multi-timeframe weekly trend filter.
        cooldown_days: Days before re-entering same stock.
        trailing_atr_mult: ATR multiplier for trailing stop (0 = disabled).
        strategy: K-momentum strategy id ("growth", "vcp", "avwap_pullback",
            "volume_momentum", "s003" paper-strategy proxy, "ensemble" regime
            switching, or "allocator" regime-based capital allocation);
            "cci" keeps the legacy path.
        use_kmomentum: Route entries/exits through the K-momentum module.
        year_tax_table: Apply yearly sell-tax table at each sale.
        allocator: Regime allocation config; required only when
            strategy == "allocator" (market index, policy, machine, risk factory).

    Returns:
        BacktestOutput with summary, equity curve, and trade log.
    """
    cost = cost or CostModel()

    if use_kmomentum and use_regime_entry:
        raise ValueError("use_kmomentum and use_regime_entry are mutually exclusive")
    if strategy == "allocator":
        if allocator is None:
            raise ValueError("allocator config is required for strategy='allocator'")
        if not use_kmomentum:
            raise ValueError("strategy='allocator' requires use_kmomentum=True")
        if scaled_entry:
            raise ValueError("strategy='allocator' does not support scaled_entry=True")
    elif allocator is not None:
        raise ValueError("allocator config requires strategy='allocator'")
    if use_kmomentum and strategy not in _KM_EXIT and strategy not in (
        "s003",
        "ensemble",
        "allocator",
        "short_reversion",
    ):
        raise ValueError(f"unknown k-momentum strategy: {strategy}")
    if strategy_params is not None:
        unknown_params = set(strategy_params) - {"rsi2_max", "r5_max"}
        if unknown_params or strategy != "short_reversion":
            raise ValueError(f"unsupported strategy_params: {sorted(strategy_params)}")

    all_dates = sorted(universe.keys())
    if not all_dates:
        return empty_output(capital)

    equity: list[float] = [float(capital)]
    invested_track: list[float] = [0.0]
    trades: list[TradeRecord] = []
    positions: list[_OpenPosition] = []
    dates_processed: list[date] = [all_dates[0]]
    cooldown = CooldownTracker(cooldown_days=cooldown_days)
    _cash: int = capital  # actual cash on hand, updated on buy/sell only

    # Ensemble: pre-compute the market regime for every window date. The
    # synthetic index uses full price history, so each decision only sees
    # data up to that day (no look-ahead).
    ensemble_regimes: dict[date, tuple[str, float]] = {}
    if use_kmomentum and strategy == "ensemble":
        ensemble_regimes = regime_history(build_market_index(prices), all_dates)

    _fees: int = 0  # 누적 거래비용 원장 (매수 수수료·슬리피지 + 매도 비용)
    diagnostics: dict[str, int] = {
        "price_exceeds_slot_skips": 0,
        "all_legs_full_skips": 0,
    }
    overlay_qty: int = 0  # CoreOverlay 보유 ETF 수량 (주식 max_positions와 분리 추적)
    overlay_last_close: int = 0  # CoreOverlay 평가용 직전 종가 (시장 결측일 대비)

    # allocator 사전 계산: 전 구간 레짐 상태와 리스크 매니저.
    allocator_states: dict[date, RegimeState] = {}
    allocator_risk: PortfolioRiskManager | None = None
    if allocator is not None:
        allocator_states = scan_regimes(allocator.market, all_dates, allocator.machine)
        allocator_risk = allocator.risk_factory()

    # CoreRegimeEngine 사전 계산: D일 종가 확정 스냅샷 (D+1 시가 집행).
    core_snaps: dict[date, RegimeSnapshot] = {}
    if core_regime_market is not None:
        core_snaps = {
            snap.asof: snap
            for snap in evaluate_series(
                core_regime_market,
                cfg=core_regime_config or DEFAULT_CORE_REGIME_CONFIG,
            )
        }

    _stop_debug: list[dict] = [] if debug_stops else []
    _equity_debug: list[dict] = [] if debug_equity else []
    _cumulative_realized_pnl: int = 0

    for i, today in enumerate(all_dates[1:], start=1):
        prev_date = all_dates[i - 1]
        today_codes = universe.get(today, [])
        # allocator 현금 가드 기준: 청산(종가) 이전의 일자 시작 현금.
        cash_at_open = _cash

        # ── allocator: 전일 확정 레짐과 리스크로 오늘의 목표·진입 가부 결정 ──
        risk_decision = RiskDecision(RiskAction.ENTER)
        alloc_target: AllocationTarget | None = None
        strategy_values: dict[str, float] = {}
        prev_exposure = 1.0
        positions_value_prev = 0
        intraday_buy_value = 0
        overlay_cash_freed = 0
        # CoreOverlay 회복 신호: 시장 종가가 20일 이동평균 위에 있으면 준비 완료.
        recovery_ready = False
        if allocator is not None and "close" in allocator.market.columns:
            mhist = allocator.market.loc[
                allocator.market.index <= pd.Timestamp(prev_date), "close"
            ]
            if len(mhist) >= OVERLAY_RECOVERY_MA_WINDOW:
                recovery_ready = float(mhist.iloc[-1]) > float(
                    mhist.iloc[-OVERLAY_RECOVERY_MA_WINDOW:].mean()
                )
        if allocator is not None and allocator_risk is not None:
            regime_state = allocator_states.get(prev_date)
            if regime_state is None:
                risk_decision = RiskDecision(RiskAction.STOP_NEW_ENTRIES)
            else:
                alloc_target = allocator.policy.target(regime_state.phase)
                risk_decision = allocator_risk.evaluate(
                    regime_state, equity, recovery_ready=recovery_ready
                )
            # 전일 종가 기준 노출·전략별 평가액 (당일 종가 미사용 — 룩어헤드 없음)
            for pos in positions:
                value = _position_value(pos, prices, prev_date)
                positions_value_prev += value
                key = pos.km_strategy or strategy
                strategy_values[key] = strategy_values.get(key, 0.0) + value
            if equity[-1] > 0:
                prev_exposure = positions_value_prev / equity[-1]

        core_snap = core_snaps.get(prev_date) if core_regime_market is not None else None
        core_block = core_regime_market is not None and (
            core_snap is None
            or not core_snap.allow_new_entry
            or core_snap.max_gross_exposure <= 0.0
        )
        core_crisis = core_snap is not None and core_snap.forced_reduce_pct >= 1.0
        if core_regime_market is not None and allocator is None:
            for pos in positions:
                positions_value_prev += _position_value(pos, prices, prev_date)
            if equity[-1] > 0:
                prev_exposure = positions_value_prev / equity[-1]

        # ── Check exits on existing positions (using today's close) ──
        new_positions: list[_OpenPosition] = []
        for pos in positions:
            df = _get_price_df(prices, pos.code, today)
            if df is None or len(df) < MIN_DATA_LENGTH:
                new_positions.append(pos)
                continue

            # Track MFE/MAE (High/Low) BEFORE exit check (include today)
            if pd.Timestamp(today) in df.index:
                row = df.loc[[pd.Timestamp(today)]]
                day_high = int(row["high"].iloc[0])
                day_low = int(row["low"].iloc[0])
                high_pct = (day_high / pos.entry_price - 1.0) * 100
                low_pct = (day_low / pos.entry_price - 1.0) * 100
                if high_pct > pos.mfe_pct:
                    pos.mfe_pct = high_pct
                if low_pct < pos.mae_pct:
                    pos.mae_pct = low_pct

            days_held = (today - pos.entry_date).days

            if profit_protect_tiers:
                for tier_str in profit_protect_tiers.split(","):
                    parts = tier_str.split(":")
                    if len(parts) == 2:
                        tier_mfe = float(parts[0])
                        tier_sl = float(parts[1])
                        if pos.mfe_pct >= tier_mfe:
                            pos.sl_pct = tier_sl
            elif profit_protect_mfe > 0 and pos.mfe_pct >= profit_protect_mfe:
                pos.sl_pct = profit_protect_sl
                if profit_protect_trailing:
                    pos.trailing_atr_mult = max(pos.trailing_atr_mult, 2.0)

            pos_today = Position(pos.code, pos.entry_date, pos.entry_price, pos.quantity)

            early_fail_signal = None
            if early_fail_enabled:
                current_price = int(df["close"].iloc[-1])
                er = pos.mfe_pct / abs(pos.mae_pct) if pos.mae_pct < 0 else 999
                ret = (current_price / pos.entry_price - 1.0) * 100

                if days_held == early_fail_day:
                    if er < early_fail_ratio and ret < 0:
                        pos.at_risk = True
                        pos.at_risk_er3 = er

                if pos.at_risk and days_held >= early_fail_day + 2:
                    er_degrading = er < pos.at_risk_er3
                    still_down = ret < 0
                    if er_degrading and still_down:
                        early_fail_signal = ExitSignal(ExitReason.EARLY_FAIL, current_price)

            signal = early_fail_signal
            if signal is None:
                if use_kmomentum:
                    if strategy == "s003":
                        if exit_s003(pos.entry_price, df, pos.entry_date, today) == "EXIT":
                            exit_close = int(df["close"].iloc[-1])
                            reason = (
                                ExitReason.STOP_LOSS
                                if exit_close <= pos.entry_price * (1 - S003_STOP_PCT)
                                else ExitReason.TIME_STOP
                            )
                            signal = ExitSignal(reason, exit_close)
                    else:
                        if (
                            pos.km_strategy == "avwap_pullback"
                            and pos.anchor_date is not None
                        ):
                            km_action = exit_avwap_pullback(
                                pos.entry_price, df, pos.anchor_date
                            )
                        elif (pos.km_strategy or strategy) == "short_reversion":
                            if exit_short_reversion(pos.entry_price, df, days_held) == "EXIT":
                                exit_close = int(df["close"].iloc[-1])
                                if exit_close <= pos.entry_price * (
                                    1 - SHORT_REVERSION_STOP_LOSS_PCT
                                ):
                                    reason = ExitReason.STOP_LOSS
                                elif days_held >= SHORT_REVERSION_MAX_HOLD_BARS:
                                    reason = ExitReason.TIME_STOP
                                else:
                                    reason = ExitReason.TAKE_PROFIT
                                signal = ExitSignal(reason, exit_close)
                            km_action = "HOLD"
                        else:
                            km_exit = _KM_EXIT[pos.km_strategy or strategy]
                            km_action = km_exit(pos.entry_price, df)
                        if km_action == "EXIT":
                            exit_close = int(df["close"].iloc[-1])
                            signal = ExitSignal(
                                _kmomentum_exit_reason(pos.entry_price, df, exit_close),
                                exit_close,
                            )
                else:
                    signal = evaluate_exit(pos_today, df, hold_limit=pos.hold_limit,
                                       sl_pct=pos.sl_pct, tp_pct=pos.tp_pct,
                                       cci_period=pos.cci_period,
                                       entry_type=pos.entry_type, adx_at_entry=pos.adx_at_entry,
                                       days_held=days_held,
                                       fixed_sl_only=pos.fixed_sl)

            # Trailing stop
            if pos.trailing_atr_mult > 0 and signal is None:
                trail = compute_trailing_stop(df, pos.entry_price,
                                               entry_date=pd.Timestamp(pos.entry_date),
                                               atr_mult=pos.trailing_atr_mult)
                if trail is not None:
                    trail = max(trail, pos.prev_trailing_stop)  # ratchet: never go down
                    pos.prev_trailing_stop = trail
                    current_price = int(df["close"].iloc[-1])
                    if current_price <= trail:
                        signal = ExitSignal(ExitReason.STOP_LOSS, current_price)

            # allocator: DD 스톱 발동 시 전 포지션을 당일 종가에 강제 청산.
            if risk_decision.action is RiskAction.REDUCE:
                exit_close = int(df["close"].iloc[-1])
                if exit_close > 0:
                    signal = ExitSignal(ExitReason.PORTFOLIO_STOP, exit_close)

            # CoreRegimeEngine CRISIS: 전일 확정 위기 시 당일 시가로 강제 청산.
            if core_crisis:
                crisis_open = int(df["open"].iloc[-1]) if "open" in df.columns else 0
                crisis_px = crisis_open if crisis_open > 0 else int(df["close"].iloc[-1])
                if crisis_px > 0:
                    signal = ExitSignal(ExitReason.PORTFOLIO_STOP, crisis_px)

            if debug_stops:
                prev_close = df["close"].shift(1)
                tr = pd.concat([
                    (df["high"] - df["low"]).abs(),
                    (df["high"] - prev_close).abs(),
                    (df["low"] - prev_close).abs(),
                ], axis=1).max(axis=1)
                atr_series = tr.rolling(window=14, min_periods=14).mean()
                atr_for_debug = float(atr_series.iloc[-1]) if not pd.isna(atr_series.iloc[-1]) else 0.0
                fixed_sl_price = int(pos.entry_price * (1.0 - pos.sl_pct))
                trail_val = pos.prev_trailing_stop if pos.trailing_atr_mult > 0 else 0
                trigger = signal.reason.value if signal else "NONE"
                _stop_debug.append({
                    "date": today, "code": pos.code, "entry_price": pos.entry_price,
                    "atr": atr_for_debug, "fixed_sl_pct": pos.sl_pct,
                    "fixed_sl_price": fixed_sl_price,
                    "trailing_atr_mult": pos.trailing_atr_mult,
                    "trailing_stop": trail_val,
                    "current_price": int(df["close"].iloc[-1]),
                    "exit_trigger": trigger,
                })
            if signal is not None and signal.exit_price > 0:
                sell_cost = cost if not year_tax_table else _cost_for_year(cost, today.year)
                sell_price = sell_cost.sell_cost(signal.exit_price)
                _fees += (signal.exit_price - sell_price) * pos.quantity  # 매도 비용 원장
                profit = (sell_price - pos.entry_price) * pos.quantity

                trades.append(
                    TradeRecord(
                        code=pos.code,
                        entry_date=pos.entry_date,
                        exit_date=today,
                        entry_price=pos.entry_price,
                        exit_price=sell_price,
                        exit_reason=signal.reason,
                        return_pct=round((sell_price / pos.entry_price - 1.0) * 100, 2),
                        profit_krw=profit,
                        mfe_pct=round(pos.mfe_pct, 2),
                        mae_pct=round(pos.mae_pct, 2),
                    )
                )
                cooldown.record_exit(pos.code, today)
                _cumulative_realized_pnl += profit
                _cash += sell_price * pos.quantity
            else:
                new_positions.append(pos)

        positions = new_positions

        # Scaled entry add-ons
        if scaled_entry:
            for pos in positions:
                if pos.scaled_level >= 3:
                    continue
                df_today = _get_price_df(prices, pos.code, today)
                if df_today is None or len(df_today) < 1: continue
                current_price = int(df_today["close"].iloc[-1])
                days_held = (today - pos.entry_date).days

                should_add = False
                add_ratio = 0.0
                if pos.scaled_level == 1 and days_held >= 1 and current_price >= pos.entry_price:
                    should_add = True; add_ratio = 0.3 / 0.3  # +30% (same as initial)
                elif pos.scaled_level == 2 and pos.mfe_pct >= 2.0:
                    should_add = True; add_ratio = 0.4 / 0.6  # +40% of full

                if should_add:
                    add_qty = max(1, int(pos.quantity * add_ratio))
                    buy_price_raw = int(df_today["close"].iloc[-1])
                    buy_price = cost.buy_cost(buy_price_raw)
                    _fees += (buy_price - buy_price_raw) * add_qty  # 분할 매수 비용 원장
                    pos.quantity += add_qty
                    pos.entry_price = int((pos.entry_price * (pos.quantity - add_qty) + buy_price * add_qty) / pos.quantity)
                    pos.scaled_level += 1
                    _cash -= buy_price * add_qty

        # ── CoreOverlay: 유휴 목표 익스포저의 ETF 운용 (당일 시가 체결·종가 평가) ──
        overlay_ratio = allocator.overlay_ratio if allocator is not None else 0.0
        overlay_open = 0
        overlay_close = 0
        if overlay_ratio > 0.0 and allocator is not None and len(allocator.market) > 0:
            mkt_hist = allocator.market.loc[
                allocator.market.index <= pd.Timestamp(today)
            ]
            if len(mkt_hist) > 0:
                overlay_close = int(mkt_hist["close"].iloc[-1])
                if mkt_hist.index[-1] == pd.Timestamp(today):
                    overlay_open = int(mkt_hist["open"].iloc[-1])
        if overlay_close > 0:
            overlay_last_close = overlay_close
        if allocator is not None and allocator.overlay_tax_exempt:
            overlay_sell_cost = CostModel(
                commission_rate=cost.commission_rate,
                tax_rate_sell=0.0,
                slippage_rate=cost.slippage_rate,
            )
        elif year_tax_table:
            overlay_sell_cost = _cost_for_year(cost, today.year)
        else:
            overlay_sell_cost = cost
        # BEARISH(목표 0) 또는 DD 스톱 시 ETF를 당일 종가에 전량 청산한다.
        if (
            overlay_ratio > 0.0
            and overlay_qty > 0
            and alloc_target is not None
            and overlay_close > 0
            and (
                risk_decision.action is RiskAction.REDUCE
                or alloc_target.exposure <= 0.0
            )
        ):
            overlay_net = overlay_sell_cost.sell_cost(overlay_close)
            _fees += (overlay_close - overlay_net) * overlay_qty
            _cash += overlay_net * overlay_qty
            overlay_qty = 0

        # ── Check entries: evaluate at prev day close, buy at today's open ──
        if len(positions) < max_positions:
            current_equity = equity[-1]
            risk_budget = int(current_equity * risk_pct)

            # allocator: 목표 노출을 전일 종가 기준으로 판정해 신규 진입을 차단.
            alloc_block = allocator is not None and (
                risk_decision.action is not RiskAction.ENTER
                or alloc_target is None
                or alloc_target.exposure <= 0.0
                or prev_exposure >= alloc_target.exposure
            )

            # S-003 benchmark (universe mean) is per-day, not per-code.
            bench_ret: float | None = None
            if use_kmomentum and strategy == "s003":
                bench_ret = _universe_bench_ret(prices, list(today_codes), prev_date)

            for code in today_codes:
                if code in {p.code for p in positions}:
                    continue
                if alloc_block or core_block:
                    continue
                # 같은 날 이미 집행한 매수까지 반영해 목표 노출을 재검사한다.
                if (
                    allocator is not None
                    and alloc_target is not None
                    and equity[-1] > 0
                    and (positions_value_prev + intraday_buy_value) / equity[-1]
                    >= alloc_target.exposure
                ):
                    continue
                if (
                    core_snap is not None
                    and equity[-1] > 0
                    and (positions_value_prev + intraday_buy_value) / equity[-1]
                    >= core_snap.max_gross_exposure
                ):
                    continue
                if len(positions) >= max_positions:
                    break

                # Evaluate entry using data up to prev day
                prev_df = _get_price_df(prices, code, prev_date)
                if prev_df is None or len(prev_df) < 60:
                    continue

                if use_kmomentum and not block_bearish_entry:
                    # K-momentum consumes only the ATR-based position scale;
                    # skip the CCI/ADX/RSI regime state. Sizing is identical
                    # (same atr_ratio_of/position_scale_of as adapt_parameters).
                    ap: dict[str, Any] = {
                        "sl_pct": 0.05,
                        "tp_pct": 0.10,
                        "hold_limit": 20,
                        "cci_period": 9,
                        "trailing_atr_mult": 0.0,
                        "position_scale": position_scale_of(
                            atr_ratio_of(prev_df.iloc[-ATR_RATIO_BARS:])
                        ),
                    }
                else:
                    state = MarketState(prev_df)
                    ap = adapt_parameters(state)
                    if sl_override is not None:
                        ap["sl_pct"] = sl_override
                    if block_bearish_entry and state.trend_direction < 0.45:
                        continue

                anchor_date: date | None = None
                if use_kmomentum:
                    km_strategy = strategy
                    if strategy == "s003":
                        if bench_ret is None or signal_s003(prev_df, bench_ret) != "BUY":
                            continue
                    elif strategy == "ensemble":
                        regime = ensemble_regimes.get(prev_date)
                        active = active_strategies(*regime) if regime is not None else ()
                        chosen = next(
                            (
                                sub
                                for sub in active
                                if kmomentum_dispatch(prev_df, sub) == "BUY"
                            ),
                            None,
                        )
                        if chosen is None:
                            continue
                        km_strategy = chosen
                    elif strategy == "allocator":
                        if alloc_target is None:
                            continue
                        legs = alloc_target.legs
                        ordered = sorted(legs, key=lambda leg: legs[leg], reverse=True)
                        # 만석 leg를 먼저 걸러내고 여유 leg에서만 신호를 평가한다.
                        # 한 leg가 가득 찼다고 다른 활성 leg 진입까지 막지 않는다.
                        if allocator is not None:
                            leg_open_counts: dict[str, int] = {}
                            for pos in positions:
                                key = pos.km_strategy or strategy
                                leg_open_counts[key] = leg_open_counts.get(key, 0) + 1
                            available = [
                                sub
                                for sub in ordered
                                if leg_open_counts.get(sub, 0) < allocator.slots_per_leg
                            ]
                            if not available:
                                diagnostics["all_legs_full_skips"] += 1
                                continue
                        else:
                            available = ordered
                        chosen = next(
                            (
                                sub
                                for sub in available
                                if kmomentum_dispatch(prev_df, sub) == "BUY"
                            ),
                            None,
                        )
                        if chosen is None:
                            continue
                        km_strategy = chosen
                    elif strategy == "short_reversion":
                        entry_kwargs = dict(strategy_params) if strategy_params else {}
                        if signal_short_reversion(prev_df, **entry_kwargs) != "BUY":
                            continue
                    elif kmomentum_dispatch(prev_df, strategy) != "BUY":
                        continue
                    if km_strategy == "avwap_pullback":
                        anchor_date = prev_df.index[resolve_anchor(prev_df)].date()
                    entry_cci = float("nan")
                    entry_adx = 0.0
                    entry_type = "REVERSAL"
                elif use_regime_entry:
                    from src.rule_engine.regime_entry import evaluate_regime_entry
                    if not evaluate_regime_entry(prev_df, state):
                        continue
                    if block_bearish_strict:
                        from src.regime.detector import Regime, detect_regime
                        if detect_regime(prev_df) == Regime.BEARISH_TREND:
                            continue
                elif evaluate_entry(prev_df, cci_period=ap["cci_period"]) != "BUY":
                    continue

                if not use_kmomentum:
                    from src.indicators.technical import cci as _cci, adx as _adx
                    entry_cci = _cci(prev_df, period=ap["cci_period"]).iloc[-1]
                    entry_adx = float(_adx(prev_df, period=14).iloc[-1])
                    entry_type = "OVERSOLD" if (not pd.isna(entry_cci) and entry_cci < -100) else "REVERSAL"

                if not use_kmomentum and require_reversal:
                    prev_cci = _cci(prev_df, period=ap["cci_period"]).iloc[-2] if len(prev_df) >= 2 else entry_cci
                    prev_close = float(prev_df["close"].iloc[-2]) if len(prev_df) >= 2 else 0
                    curr_close = float(prev_df["close"].iloc[-1])
                    cci_rising = not pd.isna(prev_cci) and entry_cci > prev_cci
                    price_rising = curr_close > prev_close if prev_close > 0 else False
                    if not (cci_rising and price_rising):
                        continue

                if not use_kmomentum and entry_quality_min_score > 0:
                    score = 0
                    from src.indicators.technical import rsi as _rsi
                    _rs = _rsi(prev_df, 14); _c = entry_cci
                    rsi_val = float(_rs.iloc[-1]) if not pd.isna(_rs.iloc[-1]) else 50
                    prev_c = float(_cci(prev_df, period=ap["cci_period"]).iloc[-2]) if len(prev_df) >= 2 else _c
                    cl = float(prev_df["close"].iloc[-1])
                    op = float(prev_df["open"].iloc[-1])
                    pc = float(prev_df["close"].iloc[-2]) if len(prev_df) >= 2 else cl
                    ph = float(prev_df["high"].iloc[-2]) if len(prev_df) >= 2 else cl
                    low5 = float(prev_df["low"].iloc[-5:].min()) if len(prev_df) >= 5 else cl
                    ret3 = (cl / float(prev_df["close"].iloc[-4]) - 1) * 100 if len(prev_df) >= 4 else 0
                    ret1 = (cl / pc - 1) * 100
                    ret2 = (pc / float(prev_df["close"].iloc[-3]) - 1) * 100 if len(prev_df) >= 3 else 0
                    # Oversold base
                    if not pd.isna(_c) and _c < -100: score += 10
                    if rsi_val < 40: score += 5
                    # Reversal
                    if not pd.isna(_c) and not pd.isna(prev_c) and _c > prev_c: score += 10
                    if cl > pc: score += 10
                    if cl > op: score += 5
                    if cl > ph: score += 10
                    # Downside exhaustion
                    if abs(ret1) < abs(ret2): score += 10
                    if cl >= low5: score += 10
                    if cl > low5 * 1.01: score += 5
                    # Falling knife penalty
                    if ret1 < 0 and ret2 < 0 and (cl < float(prev_df["close"].iloc[-3]) if len(prev_df) >= 3 else True): score -= 10
                    if cl <= low5: score -= 15
                    if ret1 < ret2 and ret2 < 0: score -= 10
                    if ret3 < -5: score -= 5
                    if score < entry_quality_min_score:
                        continue

                if not cooldown.can_enter(code, today):
                    continue

                # Execute buy at today's open
                today_df = prices.get(code)
                if today_df is None:
                    continue
                if pd.Timestamp(today) in today_df.index:
                    today_row = today_df.loc[[pd.Timestamp(today)]]
                else:
                    today_row = None
                if today_row is None or today_row.empty:
                    # Some dates may not have data for this stock
                    continue
                buy_price_raw = int(today_row["open"].iloc[0])
                if buy_price_raw <= 0:
                    # Suspended/halted bar (pykrx emits zero prices): no fill.
                    continue
                if use_kmomentum:
                    # KR execution rules. Limit-up check uses today's close
                    # (conservative: skips fills that a market-on-open might
                    # have caught before the lock; disclosed approximation).
                    # VI suspicion uses the signal day's bar (known at decision
                    # time — no intraday lookahead).
                    prev_close = float(prev_df["close"].iloc[-1])
                    if is_limit_up(today_row.iloc[0], prev_close):
                        continue  # limit-up day: no fill, defer
                    if is_vi_suspect(prev_df.iloc[-1]):
                        buy_price_raw = adjust_buy_price(buy_price_raw, True)
                buy_price = cost.buy_cost(buy_price_raw)
                stop_dist = compute_atr_stop_distance(prev_df, atr_mult=2.0) or max(int(buy_price_raw * ap["sl_pct"]), 1)
                if allocator is not None and alloc_target is not None:
                    qty = allocator_quantity(
                        alloc_target.legs[km_strategy],
                        equity[-1],
                        buy_price,
                        allocator.slots_per_leg,
                    )
                else:
                    qty = int((risk_budget * ap["position_scale"]) // stop_dist)
                    if core_snap is not None:
                        qty = int(qty * core_snap.max_gross_exposure)
                if qty <= 0:
                    # 슬롯 배정액보다 주가가 높으면 주문 자체가 성립하지 않는다.
                    # 기회 부족과 단가 제약을 분리 계측한다.
                    if allocator is not None and alloc_target is not None:
                        diagnostics["price_exceeds_slot_skips"] += 1
                    continue

                if scaled_entry:
                    qty = max(1, int(qty * 0.3))  # 30% initial position

                # CoreOverlay: 주식 매수분만큼 ETF를 대체 환매한다(F2 수정).
                # 부족분만 환매하면 주식+ETF 합산이 목표를 초과하므로,
                # 매수 금액 전액을 ETF에서 먼저 조달해 합산 노출을 목표에 묶는다.
                # 보유분으로 모자란 나머지는 기존 현금 가드로 처리한다.
                if (
                    overlay_ratio > 0.0
                    and overlay_qty > 0
                    and overlay_open > 0
                ):
                    need = buy_price * qty
                    overlay_net = overlay_sell_cost.sell_cost(overlay_open)
                    if overlay_net > 0:
                        redeem = min(
                            overlay_qty, (need + overlay_net - 1) // overlay_net
                        )
                        if redeem > 0:
                            _fees += (overlay_open - overlay_net) * redeem
                            _cash += overlay_net * redeem
                            overlay_qty -= redeem
                            overlay_cash_freed += overlay_net * redeem

                # allocator: 일자 시작 현금에서 당일 기집행분을 뺀 가용 현금으로 제한한다.
                # CoreOverlay 환매분은 가용 현금에 합산한다 (비활성 시 0이라 동일).
                if (
                    allocator is not None
                    and buy_price * qty
                    > cash_at_open - intraday_buy_value + overlay_cash_freed
                ):
                    continue

                # 후보 주문까지 포함해 목표 노출을 넘으면 진입하지 않는다.
                if (
                    allocator is not None
                    and alloc_target is not None
                    and equity[-1] > 0
                    and positions_value_prev
                    + intraday_buy_value
                    + buy_price * qty
                    > alloc_target.exposure * equity[-1]
                ):
                    continue
                if (
                    core_snap is not None
                    and equity[-1] > 0
                    and positions_value_prev
                    + intraday_buy_value
                    + buy_price * qty
                    > core_snap.max_gross_exposure * equity[-1]
                ):
                    continue

                # allocator: 전략 leg 상한(전일 종가 평가액 기준) 초과 주문은 건너뛴다.
                if allocator is not None and alloc_target is not None:
                    leg_weight = alloc_target.legs[km_strategy]
                    leg_value = strategy_values.get(km_strategy, 0.0)
                    if leg_value + buy_price * qty > leg_weight * equity[-1]:
                        continue

                _fees += (buy_price - buy_price_raw) * qty  # 매수 비용 원장
                # Initialize MFE/MAE with entry day's high/low
                entry_mfe = 0.0
                entry_mae = 0.0
                if pd.Timestamp(today) in today_df.index:
                    day_high = int(today_row["high"].iloc[0])
                    day_low = int(today_row["low"].iloc[0])
                    high_pct = (day_high / buy_price - 1.0) * 100
                    low_pct = (day_low / buy_price - 1.0) * 100
                    entry_mfe = max(0.0, high_pct)
                    entry_mae = min(0.0, low_pct)

                positions.append(_OpenPosition(
                    code, today, buy_price, qty,
                    sl_pct=ap["sl_pct"], tp_pct=ap["tp_pct"],
                    hold_limit=ap["hold_limit"], cci_period=ap["cci_period"],
                    # K-momentum exits are authoritative; no legacy trailing stop.
                    trailing_atr_mult=0.0 if use_kmomentum else ap["trailing_atr_mult"],
                    entry_type=entry_type, adx_at_entry=entry_adx,
                    mfe_pct=entry_mfe, mae_pct=entry_mae,
                    fixed_sl=(sl_override is not None),
                    scaled_level=1 if scaled_entry else 0,
                    km_strategy=km_strategy if use_kmomentum else "",
                    anchor_date=anchor_date,
                ))
                _cash -= buy_price * qty
                if allocator is not None or core_snap is not None:
                    # 같은 날 후속 진입이 leg·노출 상한을 보도록 즉시 누적한다.
                    spent = buy_price * qty
                    intraday_buy_value += spent
                    if allocator is not None:
                        strategy_values[km_strategy] = (
                            strategy_values.get(km_strategy, 0.0) + spent
                        )

        # ── CoreOverlay: 목표 대비 잔여 여유가 1주 이상이면 당일 시가에 매수 ──
        if (
            overlay_ratio > 0.0
            and allocator is not None
            and alloc_target is not None
            and risk_decision.action is RiskAction.ENTER
            and alloc_target.exposure > 0.0
            and overlay_open > 0
            and equity[-1] > 0
        ):
            target_overlay_value = (
                max(
                    0.0,
                    alloc_target.exposure * equity[-1]
                    - (positions_value_prev + intraday_buy_value),
                )
                * overlay_ratio
            )
            current_overlay_value = overlay_qty * overlay_last_close
            spare = target_overlay_value - current_overlay_value
            overlay_buy_px = cost.buy_cost(overlay_open)
            if spare >= overlay_open and overlay_buy_px > 0:
                add = min(int(spare // overlay_buy_px), _cash // overlay_buy_px)
                if add > 0:
                    _fees += (overlay_buy_px - overlay_open) * add
                    _cash -= overlay_buy_px * add
                    overlay_qty += add

        # ── Record daily equity ──
        positions_value = 0
        for pos in positions:
            df = prices.get(pos.code)
            if df is not None and pd.Timestamp(today) in df.index:
                current_price = int(df.loc[[pd.Timestamp(today)]]["close"].iloc[0])
            else:
                current_price = pos.entry_price
            positions_value += current_price * pos.quantity
        overlay_value = overlay_qty * overlay_last_close

        equity.append(float(_cash + positions_value + overlay_value))
        invested_track.append(float(positions_value + overlay_value))
        dates_processed.append(today)

        if debug_equity:
            pos_cost = sum(p.entry_price * p.quantity for p in positions)
            pos_mtm = positions_value
            unrealized = pos_mtm - pos_cost
            _equity_debug.append({
                "date": today,
                "equity": int(equity[-1]),
                "cash": _cash,
                "position_cost": int(pos_cost),
                "position_mtm": int(pos_mtm),
                "unrealized_pnl": int(unrealized),
                "realized_pnl_cum": _cumulative_realized_pnl,
                "num_positions": len(positions),
            })

    # ── Close remaining positions at last close ──
    last_date = all_dates[-1]
    liquidated: set[str] = set()
    for pos in positions:
        df = _get_price_df(prices, pos.code, last_date)
        if df is None:
            continue
        raw_exit_price = int(df["close"].iloc[-1])
        if raw_exit_price <= 0:
            continue  # suspended/halted final bar: leave position unvalued
        sell_cost = cost if not year_tax_table else _cost_for_year(cost, last_date.year)
        exit_price = sell_cost.sell_cost(raw_exit_price)
        _fees += (raw_exit_price - exit_price) * pos.quantity  # 강제 청산 비용 원장
        profit = (exit_price - pos.entry_price) * pos.quantity
        trades.append(
            TradeRecord(
                code=pos.code,
                entry_date=pos.entry_date,
                exit_date=last_date,
                entry_price=pos.entry_price,
                exit_price=exit_price,
                exit_reason=ExitReason.TIME_STOP,
                return_pct=round((exit_price / pos.entry_price - 1.0) * 100, 2),
                profit_krw=profit,
            )
        )
        _cumulative_realized_pnl += profit
        _cash += exit_price * pos.quantity
        liquidated.add(pos.code)

    # CoreOverlay: 종료일에 잔여 ETF를 최종 종가로 강제 청산하고 현금에 동기화한다.
    if overlay_qty > 0 and overlay_last_close > 0:
        if allocator is not None and allocator.overlay_tax_exempt:
            overlay_final_cost = CostModel(
                commission_rate=cost.commission_rate,
                tax_rate_sell=0.0,
                slippage_rate=cost.slippage_rate,
            )
        elif year_tax_table:
            overlay_final_cost = _cost_for_year(cost, last_date.year)
        else:
            overlay_final_cost = cost
        overlay_final_net = overlay_final_cost.sell_cost(overlay_last_close)
        _fees += (overlay_last_close - overlay_final_net) * overlay_qty
        _cash += overlay_final_net * overlay_qty
        overlay_qty = 0

    # 최종 청산 후 매도 비용과 잔여 미청산 평가액을 equity[-1]에 동기화한다.
    # 투자 기록도 같은 기준으로 동기화한다(F1: 강제 청산분은 0, 정지 봉 잔여만 유지).
    remaining_value = sum(
        _position_value(pos, prices, last_date)
        for pos in positions
        if pos.code not in liquidated
    )
    equity[-1] = float(_cash + remaining_value)
    invested_track[-1] = float(remaining_value)

    summary = compute_summary(equity, trades, all_dates, capital, total_fees=_fees)
    eq_df = build_equity_curve(all_dates, equity)

    if debug_stops and _stop_debug:
        import csv
        from pathlib import Path
        out_dir = Path("reports")
        out_dir.mkdir(exist_ok=True)
        path = out_dir / "debug_stops.csv"
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=_stop_debug[0].keys())
            w.writeheader()
            w.writerows(_stop_debug)

    if debug_equity and _equity_debug:
        import csv
        from pathlib import Path
        out_dir = Path("reports")
        out_dir.mkdir(exist_ok=True)
        path = out_dir / "debug_equity.csv"
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=_equity_debug[0].keys())
            w.writeheader()
            w.writerows(_equity_debug)

    return BacktestOutput(
        summary=summary,
        equity_curve=eq_df,
        trades=trades,
        invested=tuple(invested_track),
        diagnostics=diagnostics,
    )


# ── Helpers ──────────────────────────────────────────────────────────


def _get_price_df(prices: dict[str, pd.DataFrame], code: str, cutoff: date) -> pd.DataFrame | None:
    """Get price data for a stock up to (and including) cutoff date."""
    df = prices.get(code)
    if df is None:
        return None
    cutoff_ts = pd.Timestamp(cutoff)
    return df.loc[df.index <= cutoff_ts]
