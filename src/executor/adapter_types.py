"""V2 전략 어댑터 공통 타입·헬퍼 모듈."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Protocol

import pandas as pd
from trading_engine.execution.execution_models import OrderIntent
from trading_engine.krx_calendar import is_krx_trading_day as _is_krx_trading_day
from trading_engine.strategy.models import MarketState, SignalAction

from src.core.settings import get_settings
from src.executor.order_store import OrderStore
from src.regime.core_regime import EngineRegime


def canonical_entry_timestamp(entry_date: date) -> datetime:
    """재시작 간 `entry_key` 일치를 위한 UTC 자정 정규화 진입 시각 (R-2C-02)."""
    return datetime.combine(entry_date, time.min, tzinfo=UTC)


# Stage 2 PASS 검증을 통과한 전략 config_fingerprint 화이트리스트 (기본 비어 있음 -> fail-closed)
STAGE2_PASSED_WHITELIST: frozenset[str] = frozenset()


__all__ = [
    "STAGE2_PASSED_WHITELIST",
    "_OPEN_LIMIT_UP_THRESHOLD",
    "AdapterDecision",
    "BatchEvalRequest",
    "MarketDataFeed",
    "SymbolEvalInput",
    "canonical_entry_timestamp",
    "enforce_real_account_safety",
    "is_krx_trading_day",
    "map_engine_regime_to_market_state",
]


class MarketDataFeed(Protocol):
    """매일 15:45 시점 2,800+종목 <= D 확정 일봉을 로컬 배치 저장소에서 공급."""

    def load_daily_bars(
        self,
        *,
        as_of: date,
        warmup_bars: int = 120,
    ) -> dict[str, pd.DataFrame]: ...

    def load_benchmark_bars(self, *, as_of: date, symbol: str = "102110") -> pd.DataFrame: ...


def enforce_real_account_safety(  # noqa: PLR0913
    broker: object,
    *,
    using_v2_ssot_bridge: bool,
    strategy_fingerprint: str = "",
    allow_real_trading: bool = False,
    tp1_enabled: bool = False,
    order_store: OrderStore | None = None,
    account_type_override: str | None = None,
) -> None:
    """이중 실계좌 차단 + PAPER_ONLY / Stage 2 PASS 화이트리스트 fail-closed 가드."""
    acct = (
        account_type_override
        if account_type_override is not None
        else get_settings().kis_account_type
    )
    is_real = acct.strip().lower() == "real" or not getattr(broker, "is_paper", False)
    if not is_real:
        return
    if not using_v2_ssot_bridge:
        raise RuntimeError(
            "SAFETY BLOCK: Legacy src/rule_engine/ is forbidden on real account."
        )
    if tp1_enabled and order_store is None:
        raise RuntimeError(
            "SAFETY BLOCK: TP1/trailing requires persistent OrderStore on real account."
        )
    if not (allow_real_trading and strategy_fingerprint in STAGE2_PASSED_WHITELIST):
        raise RuntimeError(
            f"SAFETY BLOCK: Strategy {strategy_fingerprint[:12]} is PAPER_ONLY "
            "(Stage 2 PASS whitelist + allow_real_trading=True required)."
        )


def map_engine_regime_to_market_state(state: EngineRegime) -> MarketState:
    """`CoreRegimeEngine` 국면을 V2 `MarketState`로 매핑한다."""
    if state in (EngineRegime.CRISIS, EngineRegime.BEAR):
        return MarketState.TREND_DOWN
    if state == EngineRegime.STRESS:
        return MarketState.HIGH_VOLATILITY
    if state == EngineRegime.NORMAL_TREND:
        return MarketState.TREND_UP
    if state == EngineRegime.NORMAL_RANGE:
        return MarketState.RANGE
    return MarketState.UNKNOWN


def is_krx_trading_day(day: date) -> bool:
    """KRX 거래일 여부를 반환한다(`trading_engine.krx_calendar` SSOT 위임)."""
    return _is_krx_trading_day(day)


@dataclass(frozen=True)
class SymbolEvalInput:
    """다종목 배치 평가 시 개별 종목 입력 스냅샷."""

    symbol: str
    features: dict[str, object]
    current_price: float
    position_qty: Decimal = Decimal("0")
    entry_price: float = 0.0
    entry_timestamp: datetime | None = None
    bars_since_entry: int = 0
    adtv_20: float | None = None
    atr_pct: float | None = None
    sector: str = ""


@dataclass(frozen=True)
class BatchEvalRequest:
    """다종목 배치 예약 평가 요청 파라미터 객체."""

    ts: datetime
    market_state: MarketState
    forced_reduce_pct: float
    exposure_scale: float
    equity: Decimal
    cash: Decimal
    current_total_exposure: Decimal | None = None
    ranked_symbols: Sequence[str] = ()
    items: Mapping[str, SymbolEvalInput] = field(default_factory=dict)
    allow_new_buy: bool = True
    position_count: int | None = None
    drawdown: Decimal = Decimal("0")
    peak_equity: Decimal | None = None
    sector_exposures: Mapping[str, Decimal] | None = None
    sector_counts: Mapping[str, int] | None = None


_OPEN_LIMIT_UP_THRESHOLD = 0.299


@dataclass(frozen=True)
class AdapterDecision:
    """단일 종목·일자의 V2 어댑터 산출 결과."""

    symbol: str
    as_of: date
    action: SignalAction
    reason: str
    market_state: MarketState
    intent: OrderIntent | None = None
    sell_ratio: float = 1.0
    is_tp1_partial: bool = False
    triggers_stop_lockout: bool = False
    reference_price: Decimal = Decimal("0")
    sector: str = ""
    entry_atr_pct: float | None = None
    lower_limit: int | None = None
    upper_limit: int | None = None
