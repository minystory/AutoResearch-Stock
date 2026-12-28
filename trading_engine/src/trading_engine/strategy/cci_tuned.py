"""4계층 CCI 튜닝 전략 — 다중 기간 CCI 선정·타이밍 고도화·청산 정합성 개선 (ADR-040)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from trading_engine.strategy.breakout import BreakoutCandidate, BreakoutParameters
from trading_engine.strategy.candidate import CandidateDetector
from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.engine import StrategyEngine
from trading_engine.strategy.entry_policy import EntryPolicy
from trading_engine.strategy.exit_policy import ExitPolicy
from trading_engine.strategy.models import (
    Candidate,
    EntryDecision,
    ExitDecision,
    MarketState,
    StrategyConfig,
)
from trading_engine.strategy.trend_exit import TrendExitParameters, TrendTrailingExitPolicy
from trading_engine.strategy_def.schemas import CciTuningParameters, StrategyDefinition


def _to_finite_float(raw: object) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) else None
    if isinstance(raw, str):
        try:
            val = float(raw)
        except ValueError:
            return None
        return val if math.isfinite(val) else None
    return None


class CciTunedCandidate(CandidateDetector):
    """4종 CCI 타이밍 모드 기반 매수 후보 검출기."""

    def __init__(self, params: CciTuningParameters | None = None) -> None:
        self._p = params or CciTuningParameters()

    def detect(self, context: StrategyContext) -> Candidate | None:  # noqa: PLR0911, PLR0912
        if not context.has_sufficient_history or context.position_held:
            return None
        f = context.features or {}

        cur_fast = _to_finite_float(f.get("cci_fast", f.get(f"cci_{self._p.cci_fast_period}")))
        prev_fast = _to_finite_float(
            f.get("cci_fast_prev", f.get(f"cci_{self._p.cci_fast_period}_prev"))
        )
        if cur_fast is None or prev_fast is None:
            return None

        # 최근 K봉(D-lookback..D-1) 최소 CCI_fast (없으면 prev_fast로 대체)
        recent_min = _to_finite_float(f.get("cci_fast_recent_min"))
        if recent_min is None:
            recent_min = prev_fast

        mode = self._p.timing_mode
        timing_ok = False
        if mode == "a2_cross":
            timing_ok = prev_fast <= self._p.cci_entry < cur_fast
        elif mode == "a2_confirm":
            timing_ok = (
                prev_fast <= self._p.cci_entry < cur_fast and cur_fast > self._p.cci_confirm
            )
        elif mode == "hook_rebound":
            fresh_ok = not self._p.require_fresh_confirm_cross or prev_fast <= self._p.cci_confirm
            timing_ok = (
                recent_min <= self._p.cci_entry
                and fresh_ok
                and prev_fast < cur_fast
                and cur_fast > self._p.cci_confirm
            )
        elif mode == "multi_cci_sync":
            fresh_ok = not self._p.require_fresh_confirm_cross or prev_fast <= self._p.cci_confirm
            timing_ok = (
                recent_min <= self._p.cci_entry
                and fresh_ok
                and prev_fast < cur_fast
                and cur_fast > self._p.cci_confirm
            )
            slow_val = _to_finite_float(
                f.get("cci_slow", f.get(f"cci_{self._p.cci_slow_period}"))
            )
            if slow_val is None or slow_val < self._p.cci_slow_min:
                return None

        if not timing_ok:
            return None
        if self._p.cci_entry_max is not None and cur_fast > self._p.cci_entry_max:
            return None

        # 거래량 동반 확인
        vol_ratio = _to_finite_float(f.get("volume_ratio_20"))
        if vol_ratio is None or vol_ratio < self._p.volume_ratio_min:
            return None

        # 캔들 마감 위치 확인 (윗꼬리·음봉 페이크 돌파 차단)
        if self._p.close_position_min > 0.0:
            close_pos = _to_finite_float(f.get("close_position"))
            if close_pos is None or close_pos < self._p.close_position_min:
                return None

        # 양봉 필터 (선택)
        if self._p.require_bullish_bar:
            body_pct = _to_finite_float(f.get("body_pct"))
            if body_pct is None or body_pct <= 0.0:
                return None

        # MA60 중기 추세 필터 (선택)
        if self._p.require_above_ma60:
            close_ma60 = _to_finite_float(f.get("close_ma60"))
            if close_ma60 is None or close_ma60 <= 0.0:
                return None

        return Candidate(
            symbol=context.symbol,
            timestamp=context.timestamp,
            reason=(
                f"cci_tuned({mode}): prev={prev_fast:.1f}->cur={cur_fast:.1f}, "
                f"vol={vol_ratio:.2f}"
            ),
            market_state=context.market_state,
        )


class CciTunedEntryPolicy(EntryPolicy):
    """시장 레짐 및 락아웃 가드."""

    def __init__(
        self,
        blocked_states: tuple[MarketState, ...] = (
            MarketState.TREND_DOWN,
            MarketState.HIGH_VOLATILITY,
        ),
    ) -> None:
        self._blocked = blocked_states

    def evaluate(self, context: StrategyContext, candidate: Candidate) -> EntryDecision:
        if context.market_state in self._blocked:
            return EntryDecision(
                approved=False,
                reason=f"regime_blocked: {context.market_state.value}",
            )
        return EntryDecision(approved=True, reason=candidate.reason, confidence=0.7)


@dataclass
class _PositionTrailState:
    """종목 포지션별 TP1 래치 및 트레일링 스탑 상태."""

    entry_key: datetime | float
    peak_close: float
    tp1_taken: bool = False
    trail_level: float | None = None


class CciTunedExitPolicy(ExitPolicy):
    """진입-청산 일관성을 보장하는 4단계 청산 정책.

    1) ATR 손절
    2) 진입 유예(min_hold_before_trend_exit) 이후 추세 붕괴(CCI_slow 이탈 또는 MA20 이탈)
    3) 단기 CCI 과열(평균회귀 익절 또는 TP1 부분 익절 + 잔량 트레일링 스탑)
    4) 시간 손절
    """

    def __init__(
        self,
        params: CciTuningParameters | None = None,
        *,
        min_stop_pct: float = 0.02,
    ) -> None:
        self._p = params or CciTuningParameters()
        self._min_stop_pct = max(0.0, min_stop_pct)
        self._trail_states: dict[str, _PositionTrailState] = {}

    def confirm_tp1_fill(self, symbol: str) -> bool:
        """실제 매도 체결 확정 시에만 tp1_taken=True를 확정한다."""
        st = self._trail_states.get(symbol)
        if st is None:
            return False
        st.tp1_taken = True
        return True

    def get_trail_state(
        self, symbol: str
    ) -> tuple[datetime | float, float, bool, float | None] | None:
        """종목의 현재 TP1/트레일링 상태를 읽기 전용 튜플로 반환한다 (R-2C-01)."""
        st = self._trail_states.get(symbol)
        if st is None:
            return None
        return (st.entry_key, st.peak_close, st.tp1_taken, st.trail_level)

    def restore_trail_state(
        self,
        symbol: str,
        *,
        entry_key: datetime | float,
        peak_close: float,
        tp1_taken: bool,
        trail_level: float | None,
    ) -> None:
        """영속 저장소에서 복원한 TP1/트레일링 상태를 주입한다 (R-2C-01)."""
        self._trail_states[symbol] = _PositionTrailState(
            entry_key=entry_key,
            peak_close=peak_close,
            tp1_taken=tp1_taken,
            trail_level=trail_level,
        )

    def _get_or_init_trail_state(self, context: StrategyContext) -> _PositionTrailState:
        """진입 식별자 기반 상태를 반환한다. 식별자가 변경되면 기존 상태를 교체(GC)한다."""
        entry_key: datetime | float = (
            context.entry_timestamp
            if context.entry_timestamp is not None
            else context.entry_price
        )
        state = self._trail_states.get(context.symbol)
        if state is None or state.entry_key != entry_key:
            init_peak = max(context.entry_price, context.current_price)
            state = _PositionTrailState(entry_key=entry_key, peak_close=init_peak)
            self._trail_states[context.symbol] = state
        elif context.current_price > 0.0:
            state.peak_close = max(state.peak_close, context.current_price)
        return state

    def _resolve_trail_atr(self, f: dict[str, object]) -> float | None:
        """트레일링 스탑용 raw ATR 비율 (진입 고정 ATR 우선, 없으면 당일 ATR)."""
        entry_atr = _to_finite_float(f.get("entry_atr_pct"))
        if entry_atr is not None and entry_atr > 0.0:
            return entry_atr
        cur_atr = _to_finite_float(f.get("atr_pct"))
        return cur_atr if cur_atr is not None and cur_atr > 0.0 else None

    def _resolve_stop_limit(self, f: dict[str, object]) -> tuple[float | None, str]:
        """진입 고정 ATR(우선) 또는 당일 ATR 기반 손절폭·라벨을 계산한다."""
        entry_atr = _to_finite_float(f.get("entry_atr_pct"))
        atr_pct = (
            entry_atr
            if entry_atr is not None and entry_atr > 0.0
            else _to_finite_float(f.get("atr_pct"))
        )
        raw_atr_stop = (
            self._p.atr_stop_mult * atr_pct
            if atr_pct is not None and atr_pct > 0.0
            else None
        )
        atr_stop = max(raw_atr_stop, self._min_stop_pct) if raw_atr_stop is not None else None
        max_cap = self._p.max_stop_loss_pct
        candidates = [v for v in (atr_stop, max_cap) if v is not None]
        stop_limit: float | None = (
            min(candidates)
            if candidates
            else (self._min_stop_pct if self._min_stop_pct > 0.0 else None)
        )
        label = (
            "hard_stop"
            if max_cap is not None and (atr_stop is None or max_cap < atr_stop)
            else "atr_stop"
        )
        return stop_limit, label

    def evaluate(self, context: StrategyContext) -> ExitDecision:  # noqa: PLR0911, PLR0912
        f = context.features or {}
        tp1_ratio = self._p.tp1_sell_ratio
        trail_mult = self._p.trail_atr_mult
        trail_enabled = tp1_ratio is not None or trail_mult is not None
        state: _PositionTrailState | None = (
            self._get_or_init_trail_state(context) if trail_enabled else None
        )

        # 1) 진입 고정 ATR(우선) 또는 당일 ATR 기반 손절 + min_stop_pct 하한 + 결측 fail-safe
        if context.entry_price > 0.0 and context.current_price > 0.0:
            pnl_pct = (context.current_price - context.entry_price) / context.entry_price
            stop_limit, label = self._resolve_stop_limit(f)
            if stop_limit is not None and pnl_pct <= -stop_limit:
                return ExitDecision(
                    should_exit=True,
                    reason=f"{label}: pnl={pnl_pct:.2%}, limit={-stop_limit:.2%}",
                )

        # 2) 진입 유예 이후 추세 붕괴 청산 (눌림 바닥 직후 당일 손절 모순 방지)
        if context.bars_since_entry >= self._p.min_hold_before_trend_exit:
            if self._p.cci_trend_exit is not None:
                slow_val = _to_finite_float(
                    f.get("cci_slow", f.get(f"cci_{self._p.cci_slow_period}"))
                )
                if slow_val is not None and slow_val < self._p.cci_trend_exit:
                    return ExitDecision(
                        should_exit=True,
                        reason=f"cci_trend_break: slow={slow_val:.1f}",
                    )
            if self._p.use_ma20_exit:
                close_ma20 = _to_finite_float(f.get("close_ma20"))
                if close_ma20 is not None and close_ma20 < 0.0:
                    return ExitDecision(
                        should_exit=True,
                        reason=f"trend_break: close_ma20={close_ma20:.3f}",
                    )

        # 3) 단기 CCI 과열(평균회귀 목표 달성) 또는 TP1 부분 익절 + 잔량 트레일링 스탑
        cur_fast = _to_finite_float(f.get("cci_fast", f.get(f"cci_{self._p.cci_fast_period}")))
        if tp1_ratio is None or tp1_ratio == 1.0:
            if (
                context.bars_since_entry >= self._p.min_hold_bars_for_tp
                and cur_fast is not None
                and cur_fast > self._p.cci_exit
            ):
                return ExitDecision(
                    should_exit=True,
                    reason=f"cci_overbought: {cur_fast:.1f}",
                )
        elif state is not None and context.entry_price > 0.0 and context.current_price > 0.0:
            if not state.tp1_taken:
                if (
                    context.bars_since_entry >= self._p.min_hold_bars_for_tp
                    and cur_fast is not None
                    and cur_fast > self._p.cci_exit
                ):
                    if self._p.tp1_require_net_profit:
                        est_net_pnl = (
                            context.current_price / context.entry_price
                            - 1.0
                            - self._p.tp1_cost_buffer_pct
                        )
                        if est_net_pnl <= 0.0:
                            return ExitDecision(
                                should_exit=True,
                                reason=(
                                    f"cci_overbought_bailout: cci={cur_fast:.1f},"
                                    f" est_net={est_net_pnl:.2%}"
                                ),
                                sell_ratio=1.0,
                            )
                    if not self._p.defer_tp1_latch:
                        state.tp1_taken = True
                    return ExitDecision(
                        should_exit=True,
                        reason=f"tp1_partial: {cur_fast:.1f}",
                        sell_ratio=tp1_ratio,
                    )
            elif trail_mult is not None:
                atr_ref = self._resolve_trail_atr(f)
                if atr_ref is not None:
                    cand = state.peak_close - trail_mult * atr_ref * context.entry_price
                    if self._p.trail_breakeven_floor:
                        floor_px = context.entry_price * (1.0 + self._p.tp1_cost_buffer_pct)
                        cand = max(cand, floor_px)
                    state.trail_level = (
                        cand if state.trail_level is None else max(state.trail_level, cand)
                    )
                    if context.current_price <= state.trail_level:
                        return ExitDecision(
                            should_exit=True,
                            reason=(
                                f"trailing_stop: px={context.current_price:.0f}"
                                f"<=lvl={state.trail_level:.0f}"
                            ),
                        )
            elif (
                context.bars_since_entry >= self._p.min_hold_bars_for_tp
                and cur_fast is not None
                and cur_fast > self._p.cci_exit
            ):
                # TP1 단독 설정(trail_atr_mult=None) fallback: 다음 과열에서 잔량 전량 청산
                return ExitDecision(
                    should_exit=True,
                    reason=f"cci_overbought: {cur_fast:.1f}",
                    sell_ratio=1.0,
                )

        # 4) 시간 손절 (time_stop_only_before_tp1=True면 TP1 이후 추세 잔량 보호)
        skip_time_stop = (
            self._p.time_stop_only_before_tp1 and state is not None and state.tp1_taken
        )
        if not skip_time_stop and context.bars_since_entry >= self._p.time_stop_bars:
            return ExitDecision(
                should_exit=True,
                reason=f"time_stop: bars={context.bars_since_entry}",
            )

        return ExitDecision(should_exit=False, reason="holding")


def create_cci_tuned(params: CciTuningParameters | None = None) -> StrategyEngine:
    """4계층 CCI 튜닝 전략 팩토리 (ADR-040)."""
    cfg = params or CciTuningParameters()
    return StrategyEngine(
        candidate_detector=CciTunedCandidate(cfg),
        entry_policy=CciTunedEntryPolicy(),
        exit_policy=CciTunedExitPolicy(cfg),
        config=StrategyConfig(
            min_history_bars=120,
            allow_short=False,
            allow_pyramiding=False,
            cooldown_bars=max(1, cfg.stop_lockout_bars),
            min_confidence=0.5,
        ),
    )


def create_default_strategy(params: CciTuningParameters | None = None) -> StrategyEngine:
    """엔진 기본 전략 진입점 — 4계층 CCI 튜닝 전략을 반환한다(ADR-040)."""
    return create_cci_tuned(params)


def _build_trend_exit_policy(defn: StrategyDefinition) -> TrendTrailingExitPolicy:
    ex = defn.exit
    return TrendTrailingExitPolicy(
        TrendExitParameters(
            atr_stop_mult=ex.atr_stop_mult,
            min_stop_pct=ex.min_stop_pct,
            max_stop_loss_pct=ex.max_stop_loss_pct,
            step_stop_trigger_atr=ex.step_stop_trigger_atr,
            step_stop_target_atr=ex.step_stop_target_atr,
            use_dist_day_stop=ex.use_dist_day_stop,
            dist_day_body_max=ex.dist_day_body_max,
            dist_day_rvol_min=ex.dist_day_rvol_min,
            dist_day_clv_max=ex.dist_day_clv_max,
            stale_time_stop_bars=ex.stale_time_stop_bars,
            stale_profit_hold_bars=ex.stale_profit_hold_bars,
            stale_profit_min_pnl=ex.stale_profit_min_pnl,
            stale_profit_floor=ex.stale_profit_floor,
            profit_activate_pct=ex.profit_activate_pct,
            profit_lock_pct=ex.profit_lock_pct,
            trail_atr_mult=ex.trail_atr_mult,
            trail_use_current_atr=ex.trail_use_current_atr,
            supertrend_atr_mult=ex.supertrend_atr_mult,
            exit_channel_bars=ex.exit_channel_bars,
            require_both_trend_breaks=ex.require_both_trend_breaks,
            tp1_sell_ratio=ex.tp1_sell_ratio,
            tp1_trigger_pct=ex.tp1_trigger_pct,
            defer_tp1_latch=ex.defer_tp1_latch,
        )
    )


def create_strategy_for_definition(defn: StrategyDefinition) -> StrategyEngine:
    """진입 모듈과 비-CCI 기계적 청산 모듈을 직교 조합해 공용 StrategyEngine을 생성한다."""
    use_mechanical_exit = (
        defn.strategy_kind in ("breakout", "quality_uptrend_rebalance")
        or defn.exit.use_trend_exit
    )
    if not use_mechanical_exit:
        return create_cci_tuned(defn.cci_tuning)

    candidate: CandidateDetector
    if defn.strategy_kind == "breakout":
        b = defn.breakout
        candidate = BreakoutCandidate(
            BreakoutParameters(
                lookback_bars=b.lookback_bars,
                min_rvol_med20=b.min_rvol_med20,
                min_close_position=b.min_close_position,
                require_bullish_bar=b.require_bullish_bar,
                max_extension_atr=b.max_extension_atr,
            )
        )
    else:
        candidate = CciTunedCandidate(defn.cci_tuning)

    return StrategyEngine(
        candidate_detector=candidate,
        entry_policy=CciTunedEntryPolicy(),
        exit_policy=_build_trend_exit_policy(defn),
        config=StrategyConfig(
            min_history_bars=defn.universe.min_history_bars,
            allow_short=False,
            allow_pyramiding=False,
            cooldown_bars=max(1, defn.cci_tuning.stop_lockout_bars),
            min_confidence=0.5,
        ),
    )
