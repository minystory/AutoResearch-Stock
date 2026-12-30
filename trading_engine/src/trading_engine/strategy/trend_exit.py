"""진입 지표 비의존 2분리 기계적 청산 정책 (손실 청산 vs 수익 청산 엄격 분리, P0-10/P0-11)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.exit_policy import ExitPolicy
from trading_engine.strategy.models import ExitDecision


def _to_finite(raw: object) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        v = float(raw)
        return v if math.isfinite(v) else None
    return None


@dataclass(frozen=True)
class TrendExitParameters:
    """손실 청산(최소 손실 방어)과 수익 청산(최대 이익 회수) 분리 파라미터."""

    # 1) 손실 청산 구간 (수익권 침범 금지)
    atr_stop_mult: float = 2.5
    min_stop_pct: float = 0.02
    max_stop_loss_pct: float | None = 0.15
    step_stop_trigger_atr: float | None = 1.2
    step_stop_target_atr: float = 1.0
    use_dist_day_stop: bool = True
    dist_day_body_max: float = -0.025
    dist_day_rvol_min: float = 2.0
    dist_day_clv_max: float = 0.25
    stale_time_stop_bars: int | None = 15
    stale_profit_min_pnl: float = 0.008
    # 2) 수익 청산 구간 (초기 수익 유예 + 추세 수익 이중 이탈)
    stale_profit_hold_bars: int | None = 25
    stale_profit_floor: float = 0.003
    profit_activate_pct: float = 0.05
    profit_lock_pct: float = 0.020
    trail_atr_mult: float | None = None
    trail_use_current_atr: bool = True
    supertrend_atr_mult: float | None = 2.5
    exit_channel_bars: int | None = 10
    require_both_trend_breaks: bool = True
    tp1_sell_ratio: float | None = None
    tp1_trigger_pct: float | None = None
    defer_tp1_latch: bool = False


@dataclass
class _ZoneTrailState:
    entry_key: datetime | float
    peak_close: float
    tp1_taken: bool = False
    trail_level: float | None = None
    supertrend_level: float | None = None


class TrendTrailingExitPolicy(ExitPolicy):
    """가격·ATR·거래량·Donchian·SuperTrend 기반 진입 지표 비의존 2분리 청산 정책."""

    def __init__(self, params: TrendExitParameters | None = None) -> None:
        self._p = params or TrendExitParameters()
        self._states: dict[str, _ZoneTrailState] = {}

    def get_trail_state(
        self, symbol: str
    ) -> tuple[datetime | float, float, bool, float | None] | None:
        """종목의 현재 트레일링 상태(entry_key, peak_close, tp1_taken, trail_level)를 반환한다."""
        st = self._states.get(symbol)
        if st is None:
            return None
        return (st.entry_key, st.peak_close, st.tp1_taken, st.trail_level)

    def get_trend_band_state(self, symbol: str) -> float | None:
        """종목의 단조 상향 SuperTrend 추세 하단 밴드를 반환한다."""
        st = self._states.get(symbol)
        return st.supertrend_level if st is not None else None

    def restore_trail_state(
        self,
        symbol: str,
        *,
        entry_key: datetime | float,
        peak_close: float,
        tp1_taken: bool,
        trail_level: float | None,
    ) -> None:
        """영속 저장소에서 복원한 트레일링 상태를 주입한다."""
        self._states[symbol] = _ZoneTrailState(
            entry_key=entry_key,
            peak_close=peak_close,
            tp1_taken=tp1_taken,
            trail_level=trail_level,
        )

    def restore_trend_band_state(self, symbol: str, level: float | None) -> None:
        """기존 복원 이후 SuperTrend 밴드 수준만 별도 주입한다."""
        st = self._states.get(symbol)
        if st is not None and level is not None:
            st.supertrend_level = level

    def confirm_tp1_fill(self, symbol: str) -> bool:
        """실제 매도 체결 확정 시에만 tp1_taken=True를 영속 래치한다."""
        st = self._states.get(symbol)
        if st is None:
            return False
        st.tp1_taken = True
        return True

    def _get_or_init_state(self, context: StrategyContext) -> _ZoneTrailState:
        entry_key: datetime | float = (
            context.entry_timestamp
            if context.entry_timestamp is not None
            else context.entry_price
        )
        st = self._states.get(context.symbol)
        if st is None or st.entry_key != entry_key:
            init_peak = max(context.entry_price, context.current_price)
            st = _ZoneTrailState(entry_key=entry_key, peak_close=init_peak)
            self._states[context.symbol] = st
        elif context.current_price > 0.0:
            st.peak_close = max(st.peak_close, context.current_price)
        return st

    def _resolve_entry_atr(self, f: dict[str, object]) -> float | None:
        entry_atr = _to_finite(f.get("entry_atr_pct"))
        if entry_atr is not None and entry_atr > 0.0:
            return entry_atr
        cur_atr = _to_finite(f.get("atr_pct"))
        return cur_atr if cur_atr is not None and cur_atr > 0.0 else None

    def _resolve_trail_atr(self, f: dict[str, object]) -> float | None:
        if self._p.trail_use_current_atr:
            cur_atr = _to_finite(f.get("atr_pct"))
            if cur_atr is not None and cur_atr > 0.0:
                return cur_atr
            return self._resolve_entry_atr(f)
        return self._resolve_entry_atr(f)

    def _resolve_stop_limit(
        self,
        f: dict[str, object],
        st: _ZoneTrailState,
        entry_price: float,
    ) -> tuple[float | None, str]:
        atr_pct = self._resolve_entry_atr(f)
        raw_atr_stop = (
            self._p.atr_stop_mult * atr_pct
            if atr_pct is not None and atr_pct > 0.0
            else None
        )
        atr_stop = (
            max(raw_atr_stop, self._p.min_stop_pct) if raw_atr_stop is not None else None
        )
        max_cap = self._p.max_stop_loss_pct
        candidates = [v for v in (atr_stop, max_cap) if v is not None]
        stop_limit = (
            min(candidates)
            if candidates
            else (self._p.min_stop_pct if self._p.min_stop_pct > 0.0 else None)
        )
        label = (
            "hard_stop"
            if max_cap is not None and (atr_stop is None or max_cap < atr_stop)
            else "atr_stop"
        )
        # StepHalf: 초기 MFE >= 1.2*ATR 도달 시 손절선만 -1.0*ATR로 완충 상향(본전컷 배제)
        if (
            self._p.step_stop_trigger_atr is not None
            and atr_pct is not None
            and atr_pct > 0.0
            and entry_price > 0.0
            and stop_limit is not None
        ):
            mfe_pct = (st.peak_close - entry_price) / entry_price
            if mfe_pct >= self._p.step_stop_trigger_atr * atr_pct:
                stepped = self._p.step_stop_target_atr * atr_pct
                if stepped < stop_limit:
                    return stepped, "step_atr_stop"
        return stop_limit, label

    def _eval_loss_exit(
        self,
        context: StrategyContext,
        f: dict[str, object],
        pnl_pct: float | None,
    ) -> ExitDecision:
        # 1) 투매봉 선제 손절: 엄격히 손실 구간(current_price < entry_price)에서만 발동
        if (
            self._p.use_dist_day_stop
            and context.bars_since_entry >= 1
            and context.entry_price > 0.0
            and context.current_price > 0.0
            and context.current_price < context.entry_price
        ):
            body = _to_finite(f.get("body_pct"))
            rvol = _to_finite(f.get("rvol_med_20"))
            cpos = _to_finite(f.get("close_position"))
            if (
                body is not None
                and rvol is not None
                and cpos is not None
                and body <= self._p.dist_day_body_max
                and rvol >= self._p.dist_day_rvol_min
                and cpos <= self._p.dist_day_clv_max
            ):
                return ExitDecision(
                    should_exit=True,
                    reason=(
                        f"dist_day_stop: body={body:.2%}, rvol={rvol:.2f}, clv={cpos:.2f}"
                    ),
                )

        # 2) P0-11: 손실·무수익 정체 시간손절은 stale_profit_min_pnl 이하 포지션만 정리
        is_loss_or_flat = pnl_pct is None or pnl_pct <= self._p.stale_profit_min_pnl
        if (
            is_loss_or_flat
            and self._p.stale_time_stop_bars is not None
            and context.bars_since_entry >= self._p.stale_time_stop_bars
        ):
            return ExitDecision(
                should_exit=True,
                reason=f"stale_loss_time_stop: bars={context.bars_since_entry}",
            )
        return ExitDecision(should_exit=False, reason="holding_loss_zone")

    def _eval_initial_profit_hold(
        self, context: StrategyContext, pnl_pct: float
    ) -> ExitDecision:
        """P0-11: 초기 수익권(stale_profit_min_pnl < pnl < profit_activate_pct) 전용 보호·유예."""
        if (
            self._p.stale_time_stop_bars is not None
            and context.bars_since_entry >= self._p.stale_time_stop_bars
        ):
            # 호환 필드: loader가 floor <= min_pnl 불변식을 검증하므로 현재 구간에서는 방어적 유지
            if pnl_pct <= self._p.stale_profit_floor:
                return ExitDecision(
                    should_exit=True,
                    reason=(
                        f"stale_profit_floor: pnl={pnl_pct:.2%}, "
                        f"bars={context.bars_since_entry}"
                    ),
                )
            if (
                self._p.stale_profit_hold_bars is not None
                and context.bars_since_entry >= self._p.stale_profit_hold_bars
            ):
                return ExitDecision(
                    should_exit=True,
                    reason=f"stale_profit_time_stop: bars={context.bars_since_entry}",
                )
        return ExitDecision(should_exit=False, reason="holding_initial_profit")

    def _eval_trend_profit_exit(
        self, context: StrategyContext, f: dict[str, object], st: _ZoneTrailState
    ) -> ExitDecision:
        floor_px = context.entry_price * (1.0 + self._p.profit_lock_pct)
        cand = floor_px
        atr_ref = self._resolve_trail_atr(f)
        if self._p.trail_atr_mult is not None and atr_ref is not None:
            cand = max(
                cand,
                st.peak_close - self._p.trail_atr_mult * atr_ref * context.entry_price,
            )
        prev_lvl = st.trail_level if st.trail_level is not None else floor_px
        st.trail_level = max(prev_lvl, cand)

        # 단조 상향 SuperTrend 추세 밴드 갱신 (hl2 존재 시에만 갱신)
        hl2_val = _to_finite(f.get("hl2"))
        if (
            self._p.supertrend_atr_mult is not None
            and atr_ref is not None
            and hl2_val is not None
            and context.current_price > 0.0
        ):
            st_cand = hl2_val - self._p.supertrend_atr_mult * atr_ref * context.current_price
            st.supertrend_level = (
                st_cand
                if st.supertrend_level is None
                else max(st.supertrend_level, st_cand)
            )

        if context.current_price <= st.trail_level:
            return ExitDecision(
                should_exit=True,
                reason=(
                    f"profit_trailing_stop: px={context.current_price:.0f}"
                    f"<=lvl={st.trail_level:.0f}"
                ),
            )

        trend_dec = self._check_trend_band_break(context, f, st)
        if trend_dec is not None:
            return trend_dec

        return self._check_profit_tp1(context, st)

    def _check_trend_band_break(
        self, context: StrategyContext, f: dict[str, object], st: _ZoneTrailState
    ) -> ExitDecision | None:
        ch_bars = self._p.exit_channel_bars
        prev_low = _to_finite(f.get(f"prev_low_{ch_bars}")) if ch_bars is not None else None
        don_broken = prev_low is not None and context.current_price < prev_low
        st_active = self._p.supertrend_atr_mult is not None and st.supertrend_level is not None
        st_broken = st_active and st.supertrend_level is not None and (
            context.current_price <= st.supertrend_level
        )

        if ch_bars is not None and st_active and self._p.require_both_trend_breaks:
            if don_broken and st_broken:
                return ExitDecision(
                    should_exit=True,
                    reason=(
                        f"dual_trend_exit_{ch_bars}: px={context.current_price:.0f}"
                        f"<low={prev_low:.0f}, st={st.supertrend_level:.0f}"
                    ),
                )
            return None

        if don_broken:
            return ExitDecision(
                should_exit=True,
                reason=(
                    f"donchian_exit_{ch_bars}: px={context.current_price:.0f}"
                    f"<low={prev_low:.0f}"
                ),
            )
        if st_broken and st.supertrend_level is not None:
            return ExitDecision(
                should_exit=True,
                reason=(
                    f"supertrend_exit: px={context.current_price:.0f}"
                    f"<=st={st.supertrend_level:.0f}"
                ),
            )
        return None

    def _check_profit_tp1(
        self, context: StrategyContext, st: _ZoneTrailState
    ) -> ExitDecision:
        tp1_ratio = self._p.tp1_sell_ratio
        if (
            tp1_ratio is not None
            and self._p.tp1_trigger_pct is not None
            and not st.tp1_taken
            and context.entry_price > 0.0
        ):
            pnl_pct = (context.current_price - context.entry_price) / context.entry_price
            if pnl_pct >= self._p.tp1_trigger_pct and pnl_pct > self._p.profit_lock_pct:
                if not self._p.defer_tp1_latch:
                    st.tp1_taken = True
                return ExitDecision(
                    should_exit=True,
                    reason=f"profit_tp1_partial: pnl={pnl_pct:.2%}",
                    sell_ratio=tp1_ratio,
                )
        return ExitDecision(should_exit=False, reason="holding_profit_zone")

    def evaluate(self, context: StrategyContext) -> ExitDecision:
        """손실 청산과 수익 청산을 P0-11 원칙에 따라 엄격히 분리해 판정한다."""
        if not math.isfinite(context.current_price) or context.current_price <= 0.0:
            return ExitDecision(should_exit=False, reason="invalid_nonpositive_price")
        f = context.features or {}
        st = self._get_or_init_state(context)

        pnl_pct: float | None = None
        if context.entry_price > 0.0 and context.current_price > 0.0:
            pnl_pct = (context.current_price - context.entry_price) / context.entry_price
            stop_limit, label = self._resolve_stop_limit(f, st, context.entry_price)
            if stop_limit is not None and pnl_pct <= -stop_limit:
                return ExitDecision(
                    should_exit=True,
                    reason=f"{label}: pnl={pnl_pct:.2%}, limit={-stop_limit:.2%}",
                )

        # 추세 수익 구간 전환 래치
        if st.trail_level is None and context.entry_price > 0.0:
            peak_gain = (st.peak_close - context.entry_price) / context.entry_price
            if peak_gain >= self._p.profit_activate_pct:
                st.trail_level = context.entry_price * (1.0 + self._p.profit_lock_pct)

        if st.trail_level is not None:
            return self._eval_trend_profit_exit(context, f, st)
        if pnl_pct is not None and pnl_pct > self._p.stale_profit_min_pnl:
            return self._eval_initial_profit_hold(context, pnl_pct)
        return self._eval_loss_exit(context, f, pnl_pct)
