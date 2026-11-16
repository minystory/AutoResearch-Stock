# Ensemble Capital Allocator Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 기존 K-모멘텀 신호 모듈 위에 레짐 기반 자본배분·리스크·검증 게이트를 구현하고, 앙상블을 paper-only 검증 경로에 묶는다.

**Architecture:** `RegimeStateMachine`(TIGER 200 ETF 기준) → `AllocationPolicy`(국면 고정 배분) → `PortfolioRiskManager`(일간 손실·DD·국면 차단)가 `run_backtest`의 진입 규모와 시점을 제한한다. 기존 `exit_*`·S-003 D20/-7% 규칙은 유지한다. 실거래 주문 경로는 이 계획에서 만들지 않는다.

**Tech Stack:** Python 3.13+, pandas, pytest.

**Spec:** `docs/superpowers/specs/2026-11-15-ensemble-allocator-design.md`

**Audit:** `docs/audit/2026-11-15-REDTEAM-STRATEGY-ENSEMBLE.md`

## Global Constraints

- `from __future__ import annotations` 사용. `type: ignore`, `as any`, 빈 `except` 금지.
- S-003 v1.0 임계값(r20>0, r5<=-5, D20, -7%)과 고정 10주는 변경하지 않는다.
- AVWAP은 ADR-033 상태 유지: 활성 후보·앙상블·AllocationPolicy 어디에도 넣지 않는다.
- AllocationPolicy 비율, 확인 2일, 최소 체류 5일, 일간 손실 3%, DD 12%는 spec 고정값이다. 성과 개선을 이유로 바꾸지 않는다.
- 신규 외부 의존성 추가 금지. 표준 라이브러리와 기존 pandas/pytest만 쓴다.
- `.env` 값, KIS/Kiwoom 키, 계좌번호를 코드·로그·테스트·문서에 출력하지 않는다.
- 각 Task는 독립 커밋 1개. 커밋 전 해당 Task 테스트와 `ruff` 신규 위반 0을 확인한다.
- 커밋·푸시는 사용자 승인 후에만 한다. 이 계획의 실행 자체가 커밋 승인은 아니다.
- 새 코드의 주석·docstring은 한국어로 쓴다(`AGENT_GUIDELINES.md` P0-7). 계획서 스니펫의 영어 docstring은
  구현 시 한국어로 바꾼다.

## Resolved Design Decisions (spec §3.6)

- `TRANSITION`: 새 구간이 1일 확인됐지만 2일 확인 또는 최소 체류를 아직 통과하지 못한 대기 상태.
- `BULLISH_STRONG/WEAK`: 상향 구간을 2일 확인한 시점의 `trend_strength`로 한 번만 분류하고 다음 구간 전이까지 유지한다.
- `AllocationPolicy.legs`: 전체 자본 대비 절대 비중. 합은 `exposure`와 같다.
- `RiskDecision.REDUCE`: `reduction_pct=1.0`은 전 포지션 전량 청산. 국면 전환에 따른 초과분은 강제 매도가 아니라 신규 진입 차단으로 줄인다.
- S-003 live-fidelity 벤치마크: 5종목 **종가 단순평균 지수**의 20일 수익률. 종목별 수익률 평균이 아니다.
- 레짐 기준 자산: TIGER 200(102110). 없으면 실패하고 합성 지수로 대체하지 않는다.

## Review Focus

- 레짐 전환 중 기존 포지션은 하위 전략 청산 규칙으로만 정리되는가?
- MA ±2% 대역을 하루 이탈했다가 돌아오면 확정 상태가 유지되고, 대기 중에는 TRANSITION으로 위험만 축소되는가?
- DD stop이 발동하면 전량 청산되고, 비-BULLISH에서 BULLISH로 새로 전이할 때만 재진입하는가?
- `legs` 상한 때문에 목표 익스포저를 넘는 신규 진입이 차단되는가?
- 비용 원장 합계가 실제 체결가 조정액과 일치하고, 무비용 모델에서는 0인가?

## Execution Order

Task 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9. Task 6은 2~5가 모두 끝난 뒤에만 시작한다. Task 7~8은 6과 독립이지만 같은 브랜치에서 순서대로 커밋한다.

---

### Task 1: 정지 봉 필터 (D1)

**Files:**
- Modify: `src/collector/price.py`
- Test: `tests/test_collector_price.py`

**Interfaces:**
- Produces: `is_suspended_bar(open_price: int, high_price: int, low_price: int) -> bool`
- Consumes: `PriceCollector._fetch_ticker_sync`의 pykrx DataFrame 행.

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_collector_price.py`에 추가:

```python
from src.collector.price import is_suspended_bar


def test_is_suspended_bar_flags_zero_prices() -> None:
    assert is_suspended_bar(0, 0, 0) is True
    assert is_suspended_bar(1000, 0, 990) is True
    assert is_suspended_bar(1000, 1010, 0) is True
    assert is_suspended_bar(1000, 1010, 990) is False


def test_fetch_ticker_sync_skips_suspended_bars() -> None:
    frame = pd.DataFrame(
        {
            "시가": [1000, 0],
            "고가": [1010, 0],
            "저가": [990, 0],
            "종가": [1000, 0],
            "거래량": [1000, 0],
        },
        index=pd.to_datetime(["2024-01-02", "2024-01-03"]),
    )
    mock_pykrx = MagicMock()
    mock_pykrx.stock.get_market_ohlcv_by_date.return_value = frame

    rows = PriceCollector._fetch_ticker_sync(
        mock_pykrx, "005930", date(2024, 1, 2), date(2024, 1, 3)
    )

    assert [row.date for row in rows] == [date(2024, 1, 2)]
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/test_collector_price.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: FAIL. `is_suspended_bar` ImportError, 정지 봉 테스트는 2행 반환으로 실패.

- [ ] **Step 3: 최소 구현**

`src/collector/price.py`에 추가:

```python
def is_suspended_bar(open_price: int, high_price: int, low_price: int) -> bool:
    """True when a daily bar has a zero price (거래정지·결측 봉)."""
    return min(open_price, high_price, low_price) <= 0
```

`_fetch_ticker_sync`에서 행을 `PriceRow`로 만들기 전에 검사한다:

```python
open_price = int(row["시가"])
high_price = int(row["고가"])
low_price = int(row["저가"])
if is_suspended_bar(open_price, high_price, low_price):
    continue
```

`PriceRow` 생성 시 이미 계산한 값을 재사용한다.

- [ ] **Step 4: 통과·회귀 확인**

Run: `python -m pytest tests/test_collector_price.py tests/test_backtest_engine.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: PASS. `python -m ruff check src/collector/price.py` 신규 위반 0.

- [ ] **Step 5: 커밋**

```bash
git add src/collector/price.py tests/test_collector_price.py
git commit -m "fix: drop suspended zero-price bars in the price collector"
```

---

### Task 2: 비용 원장·연도별 세율 (D1)

**Files:**
- Modify: `src/backtest/kr_guard.py`
- Modify: `src/backtest/engine.py`
- Test: `tests/test_kr_guard.py`
- Test: `tests/test_backtest_engine.py`

**Interfaces:**
- Produces: `SELL_TAX_BY_YEAR`에 2021~2023 추가, `summary.total_fees_krw > 0` when a round trip occurs.
- Consumes: `CostModel.buy_cost`, `CostModel.sell_cost`, `_cost_for_year`.

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_kr_guard.py`에 추가:

```python
def test_sell_tax_table_covers_research_years() -> None:
    assert get_sell_tax_rate(2021) == pytest.approx(0.0023)
    assert get_sell_tax_rate(2022) == pytest.approx(0.0023)
    assert get_sell_tax_rate(2023) == pytest.approx(0.0020)
    assert get_sell_tax_rate(2024) == pytest.approx(0.0018)
    assert get_sell_tax_rate(2025) == pytest.approx(0.0015)
    assert get_sell_tax_rate(2026) == pytest.approx(0.0020)
```

`tests/test_backtest_engine.py`에 추가:

```python
def _s003_round_trip_prices() -> dict[str, pd.DataFrame]:
    dates = pd.date_range(start="2024-01-01", periods=110, freq="D")
    close = [10000.0] * 80
    close += [10000.0 * (1.0 + 0.01 * i) for i in range(1, 21)]
    last = close[-1]
    close += [last * (1.0 - 0.013 * i) for i in range(1, 6)]
    close += [close[-1]] * 5
    frame = pd.DataFrame(
        {
            "open": close,
            "high": [c * 1.01 for c in close],
            "low": [c * 0.99 for c in close],
            "close": close,
            "volume": [1_000_000] * len(close),
        },
        index=dates,
    )
    return {"005930": frame}


def test_total_fees_are_recorded_for_a_round_trip() -> None:
    prices = _s003_round_trip_prices()
    universe = {d.date(): ["005930"] for d in prices["005930"].index}
    out = run_backtest(
        prices, universe, strategy="s003", use_kmomentum=True, year_tax_table=True
    )
    assert out.summary.total_trades == 1
    assert out.summary.total_fees_krw > 0


def test_zero_cost_model_records_zero_fees() -> None:
    prices = _s003_round_trip_prices()
    universe = {d.date(): ["005930"] for d in prices["005930"].index}
    zero = CostModel(commission_rate=0.0, tax_rate_sell=0.0, slippage_rate=0.0)
    out = run_backtest(
        prices,
        universe,
        strategy="s003",
        use_kmomentum=True,
        year_tax_table=False,
        cost=zero,
    )
    assert out.summary.total_fees_krw == 0
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/test_kr_guard.py tests/test_backtest_engine.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: FAIL. 2021~2023 `KeyError`, `total_fees_krw == 0`.

- [ ] **Step 3: 최소 구현**

`src/backtest/kr_guard.py`의 표를 확장한다:

```python
SELL_TAX_BY_YEAR: dict[int, float] = {
    2021: 0.0023,
    2022: 0.0023,
    2023: 0.0020,
    2024: 0.0018,
    2025: 0.0015,
    2026: 0.0020,
}
```

`src/backtest/engine.py`에서 `_fees: int = 0`를 `total_fees` 초기화 지점에 추가하고, 체결가 조정액을 누적한다.

- 매수: `qty` 계산과 `scaled_entry` 조정이 끝난 뒤 `_fees += (buy_price - buy_price_raw) * qty` (line 614 직후, 포지션 추가 전)
- 분할 매수: `_fees += (buy_price - buy_price_raw) * add_qty` (line 442 직후)
- 매도: `_fees += (signal.exit_price - sell_price) * pos.quantity` (line 397 직후)
- 마지막 강제 청산: raw 종가를 먼저 보존하고 차액을 누적한다.

```python
raw_exit_price = int(df["close"].iloc[-1])
exit_price = sell_cost.sell_cost(raw_exit_price)
_fees += (raw_exit_price - exit_price) * pos.quantity
```

마지막에 `compute_summary(..., total_fees=_fees)`로 전달한다. 기존 `total_fees = 0` 변수는 `_fees`로 교체한다.

- [ ] **Step 4: 통과·회귀 확인**

Run: `python -m pytest tests/test_kr_guard.py tests/test_backtest_engine.py tests/test_kmomentum_backtest.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: PASS. 회귀가 나면 S-003·K-모멘텀 손익 계산이 아니라 비용 누적 위치만 수정한다.

- [ ] **Step 5: 커밋**

```bash
git add src/backtest/kr_guard.py src/backtest/engine.py tests/test_kr_guard.py tests/test_backtest_engine.py
git commit -m "fix: ledger transaction costs and add historical sell-tax rates"
```

---

### Task 3: RegimeStateMachine (D2)

**Files:**
- Create: `src/regime/state_machine.py`
- Test: `tests/test_regime_state_machine.py`

**Interfaces:**
- Produces:
  - `RegimePhase(StrEnum)`: `BULLISH_STRONG`, `BULLISH_WEAK`, `TRANSITION`, `RANGE`, `BEARISH`
  - `RegimeState(phase: RegimePhase, since: date, trend_strength: float)`
  - `RegimeStateMachine(ma_window=200, buffer=0.02, confirm=2, min_stay=5, strong_threshold=0.5)`
  - `RegimeStateMachine.reset() -> None`
  - `RegimeStateMachine.evaluate(history: pd.DataFrame, asof: date) -> RegimeState`
  - `scan_regimes(index: pd.DataFrame, dates: Sequence[date], machine: RegimeStateMachine | None = None) -> dict[date, RegimeState]`
- Consumes: `src.regime.detector.compute_metrics`.

- [ ] **Step 1: 실패 테스트 작성**

```python
from datetime import date

import pandas as pd

from src.regime.state_machine import (
    RegimePhase,
    RegimeStateMachine,
    scan_regimes,
)


def _index(closes: list[float]) -> pd.DataFrame:
    idx = pd.date_range("2024-01-01", periods=len(closes), freq="D")
    return pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1000},
        index=idx,
    )


def _machine(
    ma_window: int = 5,
    buffer: float = 0.02,
    confirm: int = 2,
    min_stay: int = 1,
    strong_threshold: float = 0.0,
) -> RegimeStateMachine:
    return RegimeStateMachine(
        ma_window=ma_window,
        buffer=buffer,
        confirm=confirm,
        min_stay=min_stay,
        strong_threshold=strong_threshold,
    )


def test_single_above_band_day_is_transition() -> None:
    index = _index([100.0] * 70 + [105.0])
    states = scan_regimes(index, list(index.index.date), _machine())
    assert states[index.index[-1].date()].phase is RegimePhase.TRANSITION


def test_two_above_band_days_confirm_bullish() -> None:
    index = _index([100.0] * 70 + [105.0, 105.0])
    states = scan_regimes(index, list(index.index.date), _machine())
    assert states[index.index[-1].date()].phase is RegimePhase.BULLISH_STRONG


def test_single_inside_day_does_not_revert_confirmed_bullish() -> None:
    index = _index([100.0] * 70 + [105.0, 105.0, 100.0])
    states = scan_regimes(index, list(index.index.date), _machine())
    assert states[index.index[-1].date()].phase is RegimePhase.TRANSITION


def test_min_stay_waits_in_transition_before_confirming_reversal() -> None:
    index = _index([100.0] * 70 + [105.0, 105.0, 100.0, 100.0])
    states = scan_regimes(index, list(index.index.date), _machine(min_stay=3))
    assert states[index.index[-1].date()].phase is RegimePhase.TRANSITION

    index = _index([100.0] * 70 + [105.0, 105.0, 100.0, 100.0, 100.0])
    states = scan_regimes(index, list(index.index.date), _machine(min_stay=3))
    assert states[index.index[-1].date()].phase is RegimePhase.RANGE


def test_scan_regimes_warms_up_before_the_requested_window() -> None:
    index = _index([100.0] * 70 + [100.0 * (1.02**i) for i in range(1, 31)])
    window = list(index.index.date)[-3:]
    states = scan_regimes(index, window, _machine())
    assert states[window[0]].phase is RegimePhase.BULLISH_STRONG


def test_bearish_confirms_below_band() -> None:
    index = _index([100.0] * 70 + [95.0, 95.0])
    states = scan_regimes(index, list(index.index.date), _machine())
    assert states[index.index[-1].date()].phase is RegimePhase.BEARISH
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/test_regime_state_machine.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: FAIL, `ModuleNotFoundError: src.regime.state_machine`.

- [ ] **Step 3: 최소 구현**

`src/regime/state_machine.py`:

```python
"""Regime state machine with 2-day confirmation and minimum stay."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

import pandas as pd

from src.regime.detector import compute_metrics

class RegimePhase(StrEnum):
    BULLISH_STRONG = "BULLISH_STRONG"
    BULLISH_WEAK = "BULLISH_WEAK"
    TRANSITION = "TRANSITION"
    RANGE = "RANGE"
    BEARISH = "BEARISH"


@dataclass(frozen=True, slots=True)
class RegimeState:
    phase: RegimePhase
    since: date
    trend_strength: float


class RegimeStateMachine:
    def __init__(
        self,
        ma_window: int = 200,
        buffer: float = 0.02,
        confirm: int = 2,
        min_stay: int = 5,
        strong_threshold: float = 0.5,
    ) -> None:
        self.ma_window = ma_window
        self.buffer = buffer
        self.confirm = confirm
        self.min_stay = min_stay
        self.strong_threshold = strong_threshold
        self.reset()

    def reset(self) -> None:
        self._confirmed_zone = "inside"
        self._pending_zone: str | None = None
        self._pending_days = 0
        self._phase = RegimePhase.RANGE
        self._since = date.min
        self._strength = 0.0

    def evaluate(self, history: pd.DataFrame, asof: date) -> RegimeState:
        window = history.loc[: pd.Timestamp(asof)]
        if len(window) == 0:
            return RegimeState(self._phase, self._since, self._strength)
        if self._since == date.min:
            self._since = window.index[0].date()
        if len(window) < self.ma_window + 1:
            return RegimeState(self._phase, self._since, self._strength)

        close = float(window["close"].iloc[-1])
        ma = float(window["close"].rolling(self.ma_window).mean().iloc[-1])
        if close > ma * (1.0 + self.buffer):
            zone = "above"
        elif close < ma * (1.0 - self.buffer):
            zone = "below"
        else:
            zone = "inside"

        if zone == self._confirmed_zone:
            self._pending_zone = None
            self._pending_days = 0
            return RegimeState(self._phase, self._since, self._strength)

        if zone != self._pending_zone:
            self._pending_zone = zone
            self._pending_days = 1
        else:
            self._pending_days += 1

        bars_since = int((window.index > pd.Timestamp(self._since)).sum())
        if bars_since < self.min_stay:
            # 최소 체류 전에는 이전 확정 국면 대신 TRANSITION으로 위험을 축소한다.
            return RegimeState(RegimePhase.TRANSITION, self._since, self._strength)

        if self._pending_days >= self.confirm:
            self._confirmed_zone = zone
            self._pending_zone = None
            self._pending_days = 0
            self._since = asof
            self._strength = float(compute_metrics(window).get("trend_strength", 0.0))
            self._phase = self._phase_for(zone, self._strength)
            return RegimeState(self._phase, self._since, self._strength)

        return RegimeState(RegimePhase.TRANSITION, self._since, self._strength)

    def _phase_for(self, zone: str, strength: float) -> RegimePhase:
        if zone == "above":
            return (
                RegimePhase.BULLISH_STRONG
                if strength >= self.strong_threshold
                else RegimePhase.BULLISH_WEAK
            )
        if zone == "below":
            return RegimePhase.BEARISH
        return RegimePhase.RANGE


def scan_regimes(
    index: pd.DataFrame,
    dates: Sequence[date],
    machine: RegimeStateMachine | None = None,
) -> dict[date, RegimeState]:
    """요청 구간 이전 시장 데이터로 예열해 창 시작 시점 레짐을 맞춘다."""
    runner = machine or RegimeStateMachine()
    runner.reset()
    wanted = set(dates)
    if not wanted:
        return {}
    last = max(wanted)
    out: dict[date, RegimeState] = {}
    for ts in index.index:
        day = ts.date()
        if day > last:
            break
        state = runner.evaluate(index, day)
        if day in wanted:
            out[day] = state
    return out
```

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/test_regime_state_machine.py tests/test_regime_state.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/regime/state_machine.py tests/test_regime_state_machine.py
git commit -m "feat: add regime state machine with confirmation and minimum stay"
```

---

### Task 4: AllocationPolicy (D2)

**Files:**
- Create: `src/portfolio/allocation.py`
- Test: `tests/test_allocation_policy.py`

**Interfaces:**
- Produces:
  - `AllocationTarget(exposure: float, legs: dict[str, float])`
  - `AllocationPolicy` Protocol with `target(phase: RegimePhase) -> AllocationTarget`
  - `FixedAllocationPolicy` 구현체
  - `AllocatorConfig(market: pd.DataFrame, policy: AllocationPolicy, machine: RegimeStateMachine, risk_factory: Callable[[], PortfolioRiskManager])`

- [ ] **Step 1: 실패 테스트 작성**

```python
import pytest

from src.portfolio.allocation import FixedAllocationPolicy
from src.regime.state_machine import RegimePhase


def test_allocation_table_is_fixed() -> None:
    policy = FixedAllocationPolicy()
    strong = policy.target(RegimePhase.BULLISH_STRONG)
    assert strong.exposure == pytest.approx(0.70)
    assert strong.legs == {"growth": 0.40, "vcp": 0.30}
    assert sum(strong.legs.values()) == pytest.approx(strong.exposure)


def test_all_regimes_are_defined_and_avwap_is_absent() -> None:
    policy = FixedAllocationPolicy()
    for phase in RegimePhase:
        target = policy.target(phase)
        assert "avwap_pullback" not in target.legs
        assert sum(target.legs.values()) == pytest.approx(target.exposure)


def test_bearish_has_zero_exposure() -> None:
    assert FixedAllocationPolicy().target(RegimePhase.BEARISH).exposure == 0.0
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/test_allocation_policy.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: FAIL, `ModuleNotFoundError`.

- [ ] **Step 3: 최소 구현**

`src/portfolio/allocation.py`:

```python
"""Fixed regime allocation policy and per-run allocator configuration."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

import pandas as pd

from src.regime.state_machine import RegimePhase, RegimeStateMachine

if TYPE_CHECKING:
    from src.portfolio.risk import PortfolioRiskManager


@dataclass(frozen=True, slots=True)
class AllocationTarget:
    exposure: float
    legs: dict[str, float]


class AllocationPolicy(Protocol):
    def target(self, phase: RegimePhase) -> AllocationTarget: ...


class FixedAllocationPolicy:
    """Spec §3.2 table. Frozen: do not tune on OOS results."""

    _TABLE: dict[RegimePhase, AllocationTarget] = {
        RegimePhase.BULLISH_STRONG: AllocationTarget(0.70, {"growth": 0.40, "vcp": 0.30}),
        RegimePhase.BULLISH_WEAK: AllocationTarget(0.40, {"vcp": 0.40}),
        RegimePhase.TRANSITION: AllocationTarget(0.30, {"volume_momentum": 0.30}),
        RegimePhase.RANGE: AllocationTarget(0.40, {"vcp": 0.40}),
        RegimePhase.BEARISH: AllocationTarget(0.00, {}),
    }

    def target(self, phase: RegimePhase) -> AllocationTarget:
        return self._TABLE[phase]


@dataclass(frozen=True, slots=True)
class AllocatorConfig:
    market: pd.DataFrame
    policy: AllocationPolicy
    machine: RegimeStateMachine
    risk_factory: Callable[[], "PortfolioRiskManager"]
```

`src/portfolio/__init__.py`는 수정하지 않는다(기존 `PortfolioManager` export 유지).

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/test_allocation_policy.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: PASS. `TYPE_CHECKING` import 덕분에 Task 4는 Task 5보다 먼저 실행할 수 있다.

- [ ] **Step 5: 커밋**

```bash
git add src/portfolio/allocation.py tests/test_allocation_policy.py
git commit -m "feat: add fixed regime allocation policy"
```

---

### Task 5: PortfolioRiskManager (D3)

**Files:**
- Create/Modify: `src/portfolio/risk.py`
- Test: `tests/test_portfolio_risk_manager.py`

**Interfaces:**
- Produces:
  - `RiskAction(StrEnum)`: `ENTER`, `HOLD`, `REDUCE`, `STOP_NEW_ENTRIES`
  - `RiskDecision(action: RiskAction, reduction_pct: float)`
  - `PortfolioRiskManager(max_daily_loss_pct=0.03, portfolio_dd_stop=0.12)`
  - `PortfolioRiskManager.evaluate(state: RegimeState, equity: Sequence[float]) -> RiskDecision`

- [ ] **Step 1: 실패 테스트 작성**

```python
from datetime import date

import pytest

from src.portfolio.risk import PortfolioRiskManager, RiskAction
from src.regime.state_machine import RegimePhase, RegimeState


def _state(phase: RegimePhase) -> RegimeState:
    return RegimeState(phase, date(2024, 1, 1), 0.5)


def test_bearish_blocks_new_entries_without_forced_selling() -> None:
    decision = PortfolioRiskManager().evaluate(_state(RegimePhase.BEARISH), [1_000_000.0])
    assert decision.action is RiskAction.STOP_NEW_ENTRIES
    assert decision.reduction_pct == 0.0


def test_daily_loss_stops_entries_without_liquidating() -> None:
    manager = PortfolioRiskManager()
    decision = manager.evaluate(_state(RegimePhase.BULLISH_STRONG), [1_000_000.0, 970_000.0])
    assert decision.action is RiskAction.STOP_NEW_ENTRIES
    assert decision.reduction_pct == 0.0


def test_drawdown_liquidates_until_new_bullish_transition() -> None:
    manager = PortfolioRiskManager()
    assert manager.evaluate(_state(RegimePhase.RANGE), [1_000_000.0]).action is RiskAction.ENTER

    drawdown = manager.evaluate(_state(RegimePhase.RANGE), [1_000_000.0, 870_000.0])
    assert drawdown.action is RiskAction.REDUCE
    assert drawdown.reduction_pct == pytest.approx(1.0)

    still_latched = manager.evaluate(_state(RegimePhase.RANGE), [870_000.0, 880_000.0])
    assert still_latched.action is RiskAction.REDUCE

    returned = manager.evaluate(
        _state(RegimePhase.BULLISH_STRONG), [880_000.0, 890_000.0]
    )
    assert returned.action is RiskAction.ENTER


def test_drawdown_latch_holds_when_already_bullish() -> None:
    manager = PortfolioRiskManager()
    manager.evaluate(_state(RegimePhase.BULLISH_STRONG), [1_000_000.0])
    manager.evaluate(_state(RegimePhase.BULLISH_STRONG), [1_000_000.0, 870_000.0])

    decision = manager.evaluate(
        _state(RegimePhase.BULLISH_STRONG), [870_000.0, 880_000.0]
    )
    assert decision.action is RiskAction.REDUCE
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/test_portfolio_risk_manager.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: FAIL, `ImportError` 또는 `AttributeError`.

- [ ] **Step 3: 최소 구현**

```python
"""Portfolio-level risk decisions: daily loss, drawdown latch, regime gate."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from src.regime.state_machine import RegimePhase, RegimeState

BULLISH = (RegimePhase.BULLISH_STRONG, RegimePhase.BULLISH_WEAK)


class RiskAction(StrEnum):
    ENTER = "ENTER"
    HOLD = "HOLD"
    REDUCE = "REDUCE"
    STOP_NEW_ENTRIES = "STOP_NEW_ENTRIES"


@dataclass(frozen=True, slots=True)
class RiskDecision:
    action: RiskAction
    reduction_pct: float = 0.0


class PortfolioRiskManager:
    def __init__(
        self,
        max_daily_loss_pct: float = 0.03,
        portfolio_dd_stop: float = 0.12,
    ) -> None:
        self.max_daily_loss_pct = max_daily_loss_pct
        self.portfolio_dd_stop = portfolio_dd_stop
        self._dd_latched = False
        self._last_phase: RegimePhase | None = None

    def evaluate(self, state: RegimeState, equity: Sequence[float]) -> RiskDecision:
        values = [float(v) for v in equity if v > 0]
        if not values:
            return RiskDecision(RiskAction.ENTER)

        peak = max(values)
        drawdown = values[-1] / peak - 1.0
        was_latched = self._dd_latched
        if drawdown <= -self.portfolio_dd_stop:
            self._dd_latched = True

        was_non_bullish = self._last_phase is not None and self._last_phase not in BULLISH
        self._last_phase = state.phase
        if was_latched and was_non_bullish and state.phase in BULLISH:
            self._dd_latched = False

        if self._dd_latched:
            return RiskDecision(RiskAction.REDUCE, 1.0)

        if len(values) >= 2 and values[-1] / values[-2] - 1.0 <= -self.max_daily_loss_pct:
            return RiskDecision(RiskAction.STOP_NEW_ENTRIES)
        if state.phase is RegimePhase.BEARISH:
            return RiskDecision(RiskAction.STOP_NEW_ENTRIES)
        return RiskDecision(RiskAction.ENTER)
```

- [ ] **Step 4: 통과·회귀 확인**

Run: `python -m pytest tests/test_portfolio_risk_manager.py tests/test_allocation_policy.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/portfolio/risk.py tests/test_portfolio_risk_manager.py
git commit -m "feat: add portfolio risk decisions for daily loss and drawdown"
```

---

### Task 6: 엔진 allocator 통합 (D3)

**Files:**
- Modify: `src/backtest/engine.py`
- Modify: `src/rule_engine/exit.py`
- Modify: `src/portfolio/allocation.py` (import only, no new logic)
- Test: `tests/test_allocator_engine.py`

**Interfaces:**
- Consumes: Task 2 `_fees`, Task 3 `scan_regimes`, Task 4 `AllocatorConfig`, Task 5 `RiskAction`.
- Produces: `run_backtest(..., allocator: AllocatorConfig | None = None)`; `strategy="allocator"`; `ExitReason.PORTFOLIO_STOP`.

- [ ] **Step 1: 실패 테스트 작성**

```python
from datetime import date

import pandas as pd
import pytest

import src.backtest.engine as engine
from src.portfolio.allocation import AllocationTarget, AllocatorConfig
from src.portfolio.risk import PortfolioRiskManager, RiskAction, RiskDecision
from src.backtest.engine import run_backtest
from src.rule_engine.exit import ExitReason
from src.regime.state_machine import RegimePhase, RegimeStateMachine


class _Policy:
    def __init__(self, target: AllocationTarget) -> None:
        self._target = target

    def target(self, phase: RegimePhase) -> AllocationTarget:
        return self._target


def _market(closes: list[float]) -> pd.DataFrame:
    idx = pd.date_range("2024-01-01", periods=len(closes), freq="D")
    return pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1000},
        index=idx,
    )


def _prices(days: int = 90) -> dict[str, pd.DataFrame]:
    idx = pd.date_range("2024-01-01", periods=days, freq="D")
    close = [10000.0] * days
    return {
        "005930": pd.DataFrame(
            {
                "open": close,
                "high": [c * 1.01 for c in close],
                "low": [c * 0.99 for c in close],
                "close": close,
                "volume": [1_000_000] * days,
            },
            index=idx,
        )
    }


def _run(monkeypatch, policy, risk_factory, closes):
    monkeypatch.setattr(engine, "kmomentum_dispatch", lambda df, s: "BUY")
    prices = _prices()
    universe = {d.date(): ["005930"] for d in prices["005930"].index}
    config = AllocatorConfig(
        market=_market(closes),
        policy=policy,
        machine=RegimeStateMachine(
            ma_window=5, buffer=0.02, confirm=2, min_stay=1, strong_threshold=0.0
        ),
        risk_factory=risk_factory,
    )
    return run_backtest(
        prices,
        universe,
        strategy="allocator",
        use_kmomentum=True,
        allocator=config,
    )


def test_zero_exposure_blocks_all_entries(monkeypatch) -> None:
    closes = [100.0] * 70 + [105.0] * 20
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.0, {})),
        PortfolioRiskManager,
        closes,
    )
    assert out.summary.total_trades == 0


def test_target_exposure_caps_entries(monkeypatch) -> None:
    closes = [100.0] * 70 + [105.0] * 20
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.05, {"growth": 0.05})),
        PortfolioRiskManager,
        closes,
    )
    assert out.summary.total_trades == 0


def test_reduce_liquidates_at_close_and_blocks_same_day_entries(monkeypatch) -> None:
    class _ReduceAfterThirdDay:
        def __init__(self) -> None:
            self.calls = 0

        def evaluate(self, state, equity):
            self.calls += 1
            # Entries only become possible once 60 bars of history exist.
            if self.calls >= 65:
                return RiskDecision(RiskAction.REDUCE, 1.0)
            return RiskDecision(RiskAction.ENTER)

    closes = [100.0] * 70 + [105.0] * 20
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.70, {"growth": 0.70})),
        _ReduceAfterThirdDay,
        closes,
    )
    assert out.summary.total_trades == 1
    assert out.trades[0].exit_reason is ExitReason.PORTFOLIO_STOP
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/test_allocator_engine.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: FAIL. `run_backtest`에 `allocator` 인자 없음, `ExitReason.PORTFOLIO_STOP` 없음.

- [ ] **Step 3: 최소 구현**

`src/rule_engine/exit.py`의 `ExitReason`에 `PORTFOLIO_STOP = "portfolio_stop"` 추가.

`src/backtest/engine.py`:

1. import 추가:
```python
from src.portfolio.allocation import AllocatorConfig
from src.portfolio.risk import RiskAction, RiskDecision
from src.regime.state_machine import RegimeState, scan_regimes
```

2. 시그니처에 `allocator: AllocatorConfig | None = None` 추가. 검증:
```python
if strategy == "allocator":
    if allocator is None:
        raise ValueError("allocator config is required for strategy='allocator'")
    if not use_kmomentum:
        raise ValueError("strategy='allocator' requires use_kmomentum=True")
else:
    if allocator is not None:
        raise ValueError("allocator config requires strategy='allocator'")
if use_kmomentum and strategy not in _KM_EXIT and strategy not in ("s003", "ensemble", "allocator"):
    raise ValueError(f"unknown k-momentum strategy: {strategy}")
```

3. 루프 전에 상태·리스크 매니저 생성:
```python
allocator_states: dict[date, RegimeState] = {}
risk_manager = None
if allocator is not None:
    allocator_states = scan_regimes(allocator.market, all_dates, allocator.machine)
    risk_manager = allocator.risk_factory()
```

4. 일자 루프 시작 직후(청산 처리 전)에 결정:
```python
risk_decision = RiskDecision(RiskAction.ENTER)
alloc_target = None
if allocator is not None and risk_manager is not None:
    state = allocator_states.get(prev_date)
    if state is None:
        risk_decision = RiskDecision(RiskAction.STOP_NEW_ENTRIES)
    else:
        alloc_target = allocator.policy.target(state.phase)
        risk_decision = risk_manager.evaluate(state, equity)
```

5. 일자 루프 시작 직후, 청산 처리 **이전**에 전일 종가 기준 노출과 전략별 평가액을 계산한다. 여기서 `equity[-1]`은 전일 종가 순자산이고, `positions`는 전일까지 보유한 포지션이다(룩어헤드 없음). 헬퍼를 `engine.py`에 추가:

```python
def _position_value(pos: _OpenPosition, prices: dict[str, pd.DataFrame], day: date) -> int:
    df = prices.get(pos.code)
    if df is not None:
        window = df.loc[: pd.Timestamp(day)]
        if not window.empty:
            return int(window["close"].iloc[-1]) * pos.quantity
    return pos.entry_price * pos.quantity
```

위치(청산 루프 전):

```python
strategy_values: dict[str, float] = {}
prev_exposure = 1.0
if allocator is not None:
    positions_value_prev = 0
    for pos in positions:
        value = _position_value(pos, prices, prev_date)
        positions_value_prev += value
        key = pos.km_strategy or strategy
        strategy_values[key] = strategy_values.get(key, 0.0) + value
    if equity[-1] > 0:
        prev_exposure = positions_value_prev / equity[-1]
```

진입 차단은 `if len(positions) < max_positions:` 블록 안에서 계산한다:

```python
alloc_block = (
    risk_decision.action is not RiskAction.ENTER
    or alloc_target is None
    or alloc_target.exposure <= 0.0
    or prev_exposure >= alloc_target.exposure
)
```

`for code in today_codes:` 루프 안, 중복 포지션 검사 직후에 `if alloc_block: continue`를 둔다.
일자 루프에 `continue`를 걸면 당일 equity 기록이 누락되므로 반드시 종목 루프 안에서 건너뛴다.

6. 청산 루프에서 트레일링 스톱 블록 직후, `if debug_stops:` **이전**에 강제 청산을 덮어쓴다:
```python
if risk_decision.action is RiskAction.REDUCE:
    exit_close = int(df["close"].iloc[-1])
    if exit_close > 0:
        signal = ExitSignal(ExitReason.PORTFOLIO_STOP, exit_close)
```
기존 청산 블록을 그대로 재사용하므로 비용·거래기록·현금 갱신이 동일하다. `exit_close <= 0`(정지 봉)이면 청산하지 않고 다음 날로 넘긴다.

7. 전략 선택을 `target.legs` 기준으로 교체:
```python
elif strategy == "allocator":
    assert alloc_target is not None
    ordered = sorted(alloc_target.legs, key=alloc_target.legs.get, reverse=True)
    chosen = next(
        (sub for sub in ordered if kmomentum_dispatch(prev_df, sub) == "BUY"),
        None,
    )
    if chosen is None:
        continue
    km_strategy = chosen
```

8. 수량 계산과 `scaled_entry` 조정이 끝난 직후, 포지션 추가 **이전**에 후보 주문을 포함한 노출 상한과 leg 상한을 검사한다(전일 종가 기준):
```python
if (
    positions_value_prev + intraday_buy_value + buy_price * qty
    > alloc_target.exposure * equity[-1]
):
    continue

leg_weight = alloc_target.legs[km_strategy]
leg_value = strategy_values.get(km_strategy, 0.0)
if leg_value + buy_price * qty > leg_weight * equity[-1]:
    continue
```

9. 진입이 체결되면 같은 날 후속 종목이 상한을 보도록 즉시 누적한다:
```python
spent = buy_price * qty
intraday_buy_value += spent
strategy_values[km_strategy] = strategy_values.get(km_strategy, 0.0) + spent
```
`alloc_target`이 `None`인 워밍업 구간은 진입하지 않는다. `scaled_entry=True`는 allocator와
함께 쓸 수 없으며 `run_backtest`가 `ValueError`로 거부한다(분할 매수가 상한·리스크 게이트를
우회하기 때문).

- [ ] **Step 4: 통과·회귀 확인**

Run: `python -m pytest tests/test_allocator_engine.py tests/test_backtest_engine.py tests/test_kmomentum_backtest.py tests/test_ensemble.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: PASS. 기존 `strategy` 경로의 결과가 바뀌지 않아야 한다.

- [ ] **Step 5: 커밋**

```bash
git add src/backtest/engine.py src/rule_engine/exit.py src/portfolio/allocation.py tests/test_allocator_engine.py
git commit -m "feat: run allocator exposure, risk gates and regime strategy selection"
```

---

### Task 7: S-003 live-fidelity 비교기 (D4)

**Files:**
- Create: `src/research/s003_fidelity.py`
- Test: `tests/test_s003_fidelity.py`

**Interfaces:**
- Produces:
  - `FIXED_BENCHMARK_CODES = ("005930", "000660", "005380", "000270", "035420")`
  - `fixed_lot_quantity() -> int` (10)
  - `benchmark_return_20d(closes: Mapping[str, pd.Series], asof: date, lookback: int = 20) -> float | None`
  - `net_pnl(entry_open: float, exit_close: float, qty: int = 10) -> float`
  - `FidelityTrade`, `FidelityResult`
  - `run_fixed_lot(prices: Mapping[str, pd.DataFrame], start: date, end: date, capital: float = 10_000_000.0) -> FidelityResult`
- Consumes: `src.rule_engine.s003_proxy.signal_s003`(신호 로직 재사용, 변경 없음).

- [ ] **Step 1: 실패 테스트 작성**

```python
from datetime import date

import pandas as pd
import pytest

from src.research.s003_fidelity import (
    FIXED_BENCHMARK_CODES,
    benchmark_return_20d,
    fixed_lot_quantity,
    net_pnl,
    run_fixed_lot,
)


def test_live_fidelity_constants_match_paper_trading() -> None:
    assert FIXED_BENCHMARK_CODES == ("005930", "000660", "005380", "000270", "035420")
    assert fixed_lot_quantity() == 10


def test_benchmark_uses_mean_of_closes_not_mean_of_returns() -> None:
    idx = pd.date_range("2024-01-01", periods=21, freq="D")
    a = pd.Series([1000.0] * 20 + [1100.0], index=idx)
    b = pd.Series([100.0] * 21, index=idx)
    closes = {code: (a if code == "005930" else b) for code in FIXED_BENCHMARK_CODES}

    result = benchmark_return_20d(closes, date(2024, 1, 21))

    assert result == pytest.approx((600.0 / 550.0 - 1.0) * 100.0)


def test_missing_symbol_returns_none() -> None:
    idx = pd.date_range("2024-01-01", periods=21, freq="D")
    closes = {
        code: pd.Series([100.0] * 21, index=idx)
        for code in FIXED_BENCHMARK_CODES
        if code != "035420"
    }
    assert benchmark_return_20d(closes, date(2024, 1, 21)) is None


def test_net_pnl_replicates_live_cost_model() -> None:
    assert net_pnl(10000.0, 11000.0, 10) == pytest.approx(9659.95)


def _ohlcv(closes: list[float]) -> pd.DataFrame:
    idx = pd.date_range("2024-01-01", periods=len(closes), freq="D")
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": [1_000_000] * len(closes),
        },
        index=idx,
    )


def _s003_path() -> list[float]:
    close = [10000.0] * 80
    close += [10000.0 * (1.0 + 0.01 * i) for i in range(1, 21)]
    last = close[-1]
    close += [last * (1.0 - 0.013 * i) for i in range(1, 6)]
    close += [close[-1]] * 5
    return close


def test_run_fixed_lot_enters_all_five_with_live_costs() -> None:
    prices = {code: _ohlcv(_s003_path()) for code in FIXED_BENCHMARK_CODES}
    result = run_fixed_lot(prices, date(2024, 1, 1), date(2024, 12, 31))

    assert len(result.trades) == 5
    for trade in result.trades:
        assert trade.net_pnl == pytest.approx(net_pnl(trade.entry_open, trade.exit_close))
    assert result.net_pnl == pytest.approx(sum(t.net_pnl for t in result.trades))
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/test_s003_fidelity.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: FAIL, `ModuleNotFoundError`.

- [ ] **Step 3: 최소 구현**

```python
"""S-003 live-fidelity benchmark and cost comparator (no signal changes)."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

import pandas as pd

from src.rule_engine.s003_proxy import MIN_HISTORY_BARS, signal_s003

FIXED_BENCHMARK_CODES = ("005930", "000660", "005380", "000270", "035420")
QUANTITY = 10
FEE_RATE = 0.000176923
TAX_RATE = 0.0018
SLIPPAGE_RATE = 0.0005
HOLD_DAYS = 20
STOP_LOSS_PCT = 0.07


def fixed_lot_quantity() -> int:
    return QUANTITY


def benchmark_return_20d(
    closes: Mapping[str, pd.Series],
    asof: date,
    lookback: int = 20,
) -> float | None:
    """Live S-003 benchmark: mean-of-closes index 20-day return, in percent."""
    now: list[float] = []
    then: list[float] = []
    for code in FIXED_BENCHMARK_CODES:
        series = closes.get(code)
        if series is None:
            return None
        sub = series[series.index <= pd.Timestamp(asof)]
        if len(sub) < lookback + 1:
            return None
        now.append(float(sub.iloc[-1]))
        then.append(float(sub.iloc[-lookback - 1]))
    return (sum(now) / len(now) / (sum(then) / len(then)) - 1.0) * 100.0


def net_pnl(entry_open: float, exit_close: float, qty: int = QUANTITY) -> float:
    """Net P&L using position_tracker.py's fill, fee, tax and slippage rules."""
    actual_entry = round(entry_open * (1.0 + SLIPPAGE_RATE), 2)
    actual_exit = round(exit_close * (1.0 - SLIPPAGE_RATE), 2)
    buy_fee = round(actual_entry * qty * FEE_RATE, 2)
    sell_fee = round(actual_exit * qty * FEE_RATE, 2)
    tax = round(actual_exit * qty * TAX_RATE, 2)
    gross = round((actual_exit - actual_entry) * qty, 2)
    return round(gross - buy_fee - sell_fee - tax, 2)


@dataclass(frozen=True, slots=True)
class FidelityTrade:
    code: str
    entry_date: date
    exit_date: date
    entry_open: float
    exit_close: float
    net_pnl: float


@dataclass(frozen=True, slots=True)
class FidelityResult:
    trades: tuple[FidelityTrade, ...]
    net_pnl: float
    return_pct: float


def run_fixed_lot(
    prices: Mapping[str, pd.DataFrame],
    start: date,
    end: date,
    capital: float = 10_000_000.0,
) -> FidelityResult:
    """Replay S-003 on the fixed five symbols with live sizing and costs.

    Signals come from the unchanged s003_proxy; only sizing (fixed 10 shares)
    and the live cost model differ from the engine backtest.
    """
    missing = [code for code in FIXED_BENCHMARK_CODES if code not in prices]
    if missing:
        raise ValueError(f"missing fixed benchmark symbols: {missing}")

    closes = {code: prices[code]["close"] for code in FIXED_BENCHMARK_CODES}
    days = sorted(
        {
            ts.date()
            for code in FIXED_BENCHMARK_CODES
            for ts in prices[code].index
            if start <= ts.date() <= end
        }
    )
    open_pos: dict[str, tuple[date, float, int]] = {}
    trades: list[FidelityTrade] = []

    def close_trade(code: str, day: date, close: float) -> None:
        entry_date, entry_open, _ = open_pos.pop(code)
        trades.append(
            FidelityTrade(
                code=code,
                entry_date=entry_date,
                exit_date=day,
                entry_open=entry_open,
                exit_close=close,
                net_pnl=net_pnl(entry_open, close, QUANTITY),
            )
        )

    for i, day in enumerate(days):
        bench = benchmark_return_20d(closes, day)
        for code in FIXED_BENCHMARK_CODES:
            df = prices[code]
            ts = pd.Timestamp(day)
            if ts not in df.index:
                continue
            idx = int(df.index.get_loc(ts))

            if code in open_pos:
                _, entry_open, entry_idx = open_pos[code]
                close = float(df["close"].iloc[idx])
                held = idx - entry_idx
                if close <= entry_open * (1.0 - STOP_LOSS_PCT) or held >= HOLD_DAYS:
                    close_trade(code, day, close)
                continue

            if i + 1 >= len(days):
                continue
            history = df.iloc[: idx + 1]
            if len(history) < MIN_HISTORY_BARS or bench is None:
                continue
            if signal_s003(history, bench) != "BUY":
                continue
            next_ts = pd.Timestamp(days[i + 1])
            if next_ts not in df.index:
                continue
            entry_open = float(df.loc[next_ts, "open"])
            if entry_open <= 0:
                continue
            open_pos[code] = (days[i + 1], entry_open, int(df.index.get_loc(next_ts)))

    for code in list(open_pos):
        window = prices[code][prices[code].index <= pd.Timestamp(days[-1])]
        if window.empty:
            continue
        close_trade(code, window.index[-1].date(), float(window["close"].iloc[-1]))

    total = round(sum(t.net_pnl for t in trades), 2)
    return FidelityResult(
        trades=tuple(trades),
        net_pnl=total,
        return_pct=round(total / capital * 100.0, 2),
    )
```

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/test_s003_fidelity.py tests/test_s003_proxy.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: PASS. `net_pnl`이 9659.95와 다르면 반올림 순서를 `position_tracker.py`와 대조한다.

- [ ] **Step 5: 커밋**

```bash
git add src/research/s003_fidelity.py tests/test_s003_fidelity.py
git commit -m "feat: add S-003 live-fidelity benchmark and cost comparator"
```

---

### Task 8: 검증 게이트·매니페스트 (D5)

**Files:**
- Create: `src/research/allocator_validation.py`
- Test: `tests/test_allocator_validation.py`

**Interfaces:**
- Produces:
  - `ExecutorMode(StrEnum)`: `PAPER_ONLY`
  - `GateInput(oos_sharpe, folds, positive_folds, min_trades_per_fold, max_mdd, long_history_ok, new_oos_ok)`
  - `GateReport(passed: bool, failures: tuple[str, ...])`
  - `evaluate_gate(inp: GateInput) -> GateReport`
  - `build_gate_input(fold_sharpes: Sequence[float], fold_trades: Sequence[int], fold_mdd_pcts: Sequence[float], long_history_ok: bool, new_oos_ok: bool) -> GateInput`
  - `resolve_execution_mode(passed_gate: bool) -> ExecutorMode`
  - `config_fingerprint(payload: Mapping[str, object]) -> str`
  - `build_manifest(...) -> dict[str, object]`

- [ ] **Step 1: 실패 테스트 작성**

```python
from dataclasses import replace

import pytest

from src.research.allocator_validation import (
    ExecutorMode,
    GateInput,
    build_gate_input,
    build_manifest,
    config_fingerprint,
    evaluate_gate,
    resolve_execution_mode,
)


def _passing() -> GateInput:
    return GateInput(
        oos_sharpe=0.6,
        folds=8,
        positive_folds=5,
        min_trades_per_fold=20,
        max_mdd=0.20,
        long_history_ok=True,
        new_oos_ok=True,
    )


def test_gate_passes_only_when_all_conditions_hold() -> None:
    assert evaluate_gate(_passing()).passed is True


def test_gate_reports_each_failed_condition() -> None:
    bad = replace(
        _passing(),
        oos_sharpe=0.4,
        folds=6,
        positive_folds=3,
        min_trades_per_fold=19,
        max_mdd=0.30,
        long_history_ok=False,
        new_oos_ok=False,
    )
    report = evaluate_gate(bad)
    assert report.passed is False
    assert set(report.failures) == {
        "oos_sharpe<0.5",
        "folds<8",
        "positive_folds<5/8",
        "min_trades_per_fold<20",
        "max_mdd>0.25",
        "long_history_missing",
        "new_oos_missing",
    }


def test_execution_mode_is_paper_only_regardless_of_gate() -> None:
    assert resolve_execution_mode(False) is ExecutorMode.PAPER_ONLY
    assert resolve_execution_mode(True) is ExecutorMode.PAPER_ONLY


def test_gate_input_uses_min_trades_and_mean_sharpe() -> None:
    inp = build_gate_input(
        fold_sharpes=[0.2, -0.1, 0.6, 0.1],
        fold_trades=[30, 21, 19, 40],
        fold_mdd_pcts=[10.0, 12.0, 15.0, 11.0],
        long_history_ok=True,
        new_oos_ok=False,
    )
    assert inp.oos_sharpe == pytest.approx(0.2)
    assert inp.folds == 4
    assert inp.positive_folds == 3
    assert inp.min_trades_per_fold == 19
    assert inp.max_mdd == pytest.approx(0.15)


def test_gate_input_uses_absolute_drawdown() -> None:
    inp = build_gate_input(
        fold_sharpes=[0.1, 0.2],
        fold_trades=[30, 30],
        fold_mdd_pcts=[-12.0, -8.0],
        long_history_ok=True,
        new_oos_ok=True,
    )
    assert inp.max_mdd == pytest.approx(0.12)


def test_fingerprint_is_order_independent() -> None:
    assert config_fingerprint({"a": 1, "b": 2}) == config_fingerprint({"b": 2, "a": 1})
    assert config_fingerprint({"a": 1}) != config_fingerprint({"a": 2})


def test_manifest_is_paper_only() -> None:
    manifest = build_manifest(
        gate=evaluate_gate(_passing()),
        config={"policy": "fixed", "market": "102110"},
    )
    assert manifest["step"] == "D5"
    assert manifest["executor_mode"] == "paper_only"
    assert manifest["gate_passed"] is True
    assert len(str(manifest["config_fingerprint"])) == 64
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/test_allocator_validation.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: FAIL, `ModuleNotFoundError`.

- [ ] **Step 3: 최소 구현**

`src/research/allocator_validation.py`:

```python
"""Adoption gate and reproducible manifest. Never enables live trading."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

MIN_FOLDS = 8
MIN_OOS_SHARPE = 0.5
MIN_TRADES_PER_FOLD = 20
MAX_MDD = 0.25


class ExecutorMode(StrEnum):
    PAPER_ONLY = "paper_only"


@dataclass(frozen=True, slots=True)
class GateInput:
    oos_sharpe: float
    folds: int
    positive_folds: int
    min_trades_per_fold: int
    max_mdd: float
    long_history_ok: bool
    new_oos_ok: bool


@dataclass(frozen=True, slots=True)
class GateReport:
    passed: bool
    failures: tuple[str, ...]


def evaluate_gate(inp: GateInput) -> GateReport:
    failures: list[str] = []
    if inp.oos_sharpe < MIN_OOS_SHARPE:
        failures.append("oos_sharpe<0.5")
    if inp.folds < MIN_FOLDS:
        failures.append("folds<8")
    required_positive = (5 * inp.folds + 7) // 8
    if inp.positive_folds < required_positive:
        failures.append("positive_folds<5/8")
    if inp.min_trades_per_fold < MIN_TRADES_PER_FOLD:
        failures.append("min_trades_per_fold<20")
    if inp.max_mdd > MAX_MDD:
        failures.append("max_mdd>0.25")
    if not inp.long_history_ok:
        failures.append("long_history_missing")
    if not inp.new_oos_ok:
        failures.append("new_oos_missing")
    return GateReport(not failures, tuple(failures))


def build_gate_input(
    fold_sharpes: Sequence[float],
    fold_trades: Sequence[int],
    fold_mdd_pcts: Sequence[float],
    long_history_ok: bool,
    new_oos_ok: bool,
) -> GateInput:
    if not fold_sharpes or len(fold_sharpes) != len(fold_trades) or len(fold_sharpes) != len(fold_mdd_pcts):
        raise ValueError("fold_sharpes, fold_trades and fold_mdd_pcts must be non-empty and equal length")
    return GateInput(
        oos_sharpe=sum(fold_sharpes) / len(fold_sharpes),
        folds=len(fold_sharpes),
        positive_folds=sum(1 for value in fold_sharpes if value > 0),
        min_trades_per_fold=min(fold_trades),
        max_mdd=max(abs(mdd) for mdd in fold_mdd_pcts) / 100.0,
        long_history_ok=long_history_ok,
        new_oos_ok=new_oos_ok,
    )
```

구현은 위 스니펫보다 강화한다: `fold_mdd_pcts`는 퍼센트 단위이며(분수 금지) `math.isfinite`로
NaN·무한대를 거부하고 `|mdd| > 100`을 `ValueError`로 막는다. `evaluate_gate`도 비유한 샤프·MDD를
실패로 처리한다(게이트는 fail-closed).

```python
def resolve_execution_mode(passed_gate: bool) -> ExecutorMode:
    """Live orders are always disabled here; a gate pass only permits paper."""
    del passed_gate
    return ExecutorMode.PAPER_ONLY


def config_fingerprint(payload: Mapping[str, object]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_manifest(gate: GateReport, config: Mapping[str, object]) -> dict[str, object]:
    return {
        "step": "D5",
        "executor_mode": ExecutorMode.PAPER_ONLY.value,
        "gate_passed": gate.passed,
        "gate_failures": list(gate.failures),
        "config_fingerprint": config_fingerprint(config),
        "config": dict(config),
    }
```

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/test_allocator_validation.py -q --no-cov -p no:cacheprovider -o addopts=""`

Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/research/allocator_validation.py tests/test_allocator_validation.py
git commit -m "feat: add paper-only allocator validation gate and manifest"
```

---

### Task 9: 검증 실행·리포트 (D5, 코드 수정 최소)

**Files:**
- Modify: `scripts/compare_kmomentum_s003.py`
- Create: `scripts/run_s003_fidelity.py`
- Out: `docs/research/allocator-validation-20261115.md`
- Out: `docs/research/allocator-validation-20261115.json`
- Out: `docs/research/s003-fidelity-20261115.json`

**Interfaces:**
- Consumes: `run_backtest(..., allocator=...)`, `build_gate_input`, `evaluate_gate`, `build_manifest`, `run_fixed_lot`.
- Produces: OOS/WFO 표, S-003 fidelity 표, gate JSON, paper-only 판정.

- [ ] **Step 1: 러너에 allocator 경로 추가**

`scripts/compare_kmomentum_s003.py`:

1. 전략 목록을 두 개로 나눈다. 기본 목록은 그대로 두고 허용 목록에만 allocator를 넣는다:
```python
DEFAULT_STRATEGIES = ("growth", "vcp", "avwap_pullback", "volume_momentum", "s003", "ensemble")
STRATEGIES = DEFAULT_STRATEGIES + ("allocator",)
```
`ap.add_argument("--strategies", default=",".join(DEFAULT_STRATEGIES), ...)`로 기본 실행을 바꾸지 않는다.
2. CLI 추가:
```python
ap.add_argument("--market-file", default=None, help="TIGER 200 (102110) OHLCV pkl")
```
3. `run_strategy`에 `allocator: AllocatorConfig | None = None` 인자를 추가하고 `run_backtest(..., allocator=allocator)`로 전달.
4. `main`에서 `"allocator" in selected and not args.market_file`이면 `SystemExit("--market-file is required for allocator")`로 거부.
5. 파일 로드:
```python
market = pd.read_pickle(args.market_file)
if market.empty:
    raise SystemExit("market file is empty")
if not {"open", "high", "low", "close"}.issubset(market.columns):
    raise SystemExit("market file must contain OHLC columns")
if not isinstance(market.index, pd.DatetimeIndex):
    raise SystemExit("market file index must be DatetimeIndex")
if not market.index.is_monotonic_increasing or market.index.has_duplicates:
    raise SystemExit("market file index must be monotonic increasing without duplicates")
if market.index.min().date() > days[0] or market.index.max().date() < days[-1]:
    raise SystemExit("market file must cover the full backtest period")
```
6. `AllocatorConfig` 생성:
```python
allocator = AllocatorConfig(
    market=market,
    policy=FixedAllocationPolicy(),
    machine=RegimeStateMachine(),
    risk_factory=PortfolioRiskManager,
)
```
7. 단일 IS/OOS와 WFO의 `run_backtest` 호출에 `allocator=allocator if strat == "allocator" else None`을 전달.
8. WFO fold row에 `oos_trades`를 추가한다:
```python
"oos_trades": oos_out.summary.total_trades,
```
9. JSON config에 `"market_file": os.path.basename(args.market_file or "")`를 기록한다.
10. 리포트 생성기의 비용 문구를 새 연도표로 바꾼다:
```python
"- Costs: yearly sell tax (2021-2022 0.23%, 2023 0.20%, 2024 0.18%, "
"2025 0.15%, 2026 0.20%), commission 0.015%/side, slippage 0.2%/side.",
```

- [ ] **Step 2: 문법·CLI 확인**

Run: `python scripts/compare_kmomentum_s003.py --help`

Expected: `--market-file`, `--strategies` 표시, exit code 0.

- [ ] **Step 3: 소규모 스모크 실행**

Run:
```bash
PYTHONPATH=. python scripts/compare_kmomentum_s003.py \
  --data "C:/Users/jismm/AppData/Local/Temp/opencode/sdd-k-momentum/data/kospi_ohlcv" \
  --tickers "C:/Users/jismm/AppData/Local/Temp/opencode/sdd-k-momentum/data/kospi200_top20.json" \
  --market-file "C:/Users/jismm/AppData/Local/Temp/opencode/sdd-k-momentum/data/etf/102110.pkl" \
  --strategies allocator \
  --wfo-step 0 \
  --out docs/research/allocator-smoke-20261115.md
```
Expected: 완료, 거래 수·Sharpe 출력. 데이터 파일이 없으면 `SystemExit`으로 중단하고 파일 경로를 보고한다(합성 지수 대체 금지).

- [ ] **Step 4: 전체 WFO 실행**

Run:
```bash
PYTHONPATH=. python scripts/compare_kmomentum_s003.py \
  --data "C:/Users/jismm/AppData/Local/Temp/opencode/sdd-k-momentum/data/kospi_ohlcv" \
  --tickers "C:/Users/jismm/AppData/Local/Temp/opencode/sdd-k-momentum/data/kospi200_top20.json" \
  --market-file "C:/Users/jismm/AppData/Local/Temp/opencode/sdd-k-momentum/data/etf/102110.pkl" \
  --strategies allocator \
  --out docs/research/allocator-validation-20261115.md \
  --json-out docs/research/allocator-validation-20261115.json \
  --wfo-is-days 365 --wfo-oos-days 90 --wfo-step 90
```
Expected: 8폴드 내외. 폴드별 `oos_sharpe`, `oos_trades`, `oos_mdd_pct` 저장.

- [ ] **Step 5: 게이트 판정·매니페스트 생성**

`docs/research/allocator-validation-20261115.json`을 읽어 실행한다:

```python
import json
from datetime import date

from src.research.allocator_validation import (
    build_gate_input, build_manifest, evaluate_gate,
)

path = "docs/research/allocator-validation-20261115.json"
with open(path, encoding="utf-8") as fh:
    payload = json.load(fh)

folds = next(row for row in payload["wfo"] if row["strategy"] == "allocator")["fold_detail"]
oos_end = date.fromisoformat(payload["config"]["oos_end"])

gate_input = build_gate_input(
    fold_sharpes=[row["oos_sharpe"] for row in folds],
    fold_trades=[row["oos_trades"] for row in folds],
    fold_mdd_pcts=[row["oos_mdd_pct"] for row in folds],
    long_history_ok=False,   # 이번 실행은 2021~2026만 포함
    new_oos_ok=date(2026, 11, 1) <= oos_end,  # 현재 데이터는 2026-10-31 종료
)
report = evaluate_gate(gate_input)
manifest = build_manifest(report, {"market": "102110", "policy": "fixed", "step": "D5"})

payload["gate"] = manifest
with open(path, "w", encoding="utf-8") as fh:
    json.dump(payload, fh, indent=1)
print(json.dumps(manifest, indent=1, ensure_ascii=False))
```

`long_history_ok=False`는 2015~2020을 allocator 규칙으로 다시 돌리지 않았기 때문이다.
장기 ETF 검증 문서(`sector-rotation-long-history-20261115.md`)는 회전 전략 검증이며
이 allocator의 통과 근거로 쓰지 않는다.

- [ ] **Step 6: S-003 live-fidelity 표 생성**

`scripts/run_s003_fidelity.py`:

```python
"""Run the S-003 live-fidelity comparison over IS/OOS windows."""
from __future__ import annotations

import argparse
import json
import os
from datetime import date

import pandas as pd

from src.research.s003_fidelity import FIXED_BENCHMARK_CODES, run_fixed_lot


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--is-start", default="2021-01-01")
    ap.add_argument("--is-end", default="2023-12-31")
    ap.add_argument("--oos-start", default="2024-01-01")
    ap.add_argument("--oos-end", default="2026-10-31")
    args = ap.parse_args()

    prices = {}
    for code in FIXED_BENCHMARK_CODES:
        df = pd.read_pickle(os.path.join(args.data, f"{code}.pkl"))
        valid = (df[["open", "high", "low"]] > 0).all(axis=1)
        prices[code] = df.loc[valid]

    rows = {}
    for label, start, end in (
        ("is", args.is_start, args.is_end),
        ("oos", args.oos_start, args.oos_end),
    ):
        result = run_fixed_lot(prices, date.fromisoformat(start), date.fromisoformat(end))
        rows[label] = {
            "trades": len(result.trades),
            "net_pnl": result.net_pnl,
            "return_pct": result.return_pct,
        }

    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, indent=1)
    print(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
```

Run:
```bash
PYTHONPATH=. python scripts/run_s003_fidelity.py \
  --data "C:/Users/jismm/AppData/Local/Temp/opencode/sdd-k-momentum/data/kospi_ohlcv" \
  --out docs/research/s003-fidelity-20261115.json
```

Expected: `is`/`oos`의 거래 수·순손익·수익률 출력. 고정 5종목 중 캐시에 없는 종목이 있으면
`ValueError`로 실패하고 종목 코드를 보고한다(대체 종목 사용 금지).

- [ ] **Step 7: 리포트 작성**

`docs/research/allocator-validation-20261115.md`에 다음을 쓴다.

- 실행 기간·유니버스·비용·데이터 파일 경로
- OOS 단일 구간 표: allocator vs growth/vcp/volume/s003 기존 수치
- WFO 폴드 표: fold, IS Sharpe, OOS Sharpe, OOS MDD, trades
- S-003 fidelity 표: IS/OOS 거래 수, 순손익, 수익률(고정 10주·실전 비용)
- gate `passed`, `failures`, `config_fingerprint`
- 판정: gate FAIL이면 "paper only, 실거래 금지"를 명시
- 한계: PIT 업종분류 미확보, 2026-11 이후 OOS 부재, 생존편향

- [ ] **Step 8: 커밋**

```bash
git add scripts/compare_kmomentum_s003.py scripts/run_s003_fidelity.py \
  docs/research/allocator-validation-20261115.md \
  docs/research/allocator-validation-20261115.json \
  docs/research/s003-fidelity-20261115.json
git commit -m "docs: validate the regime allocator and record paper-only gate result"
```

---

## Deferred (별도 승인 필요)

### Task 10: paper-bridge 실행 연결

이 계획에서는 구현하지 않는다. `src/executor/paper_allocator.py`와 실주문 경로는
Task 9의 gate 결과와 사용자 별도 승인 후 새 계획으로 작성한다. KIS/Kiwoom 주문 전송,
멱등키, 취소·재시도, 포지션 대조는 이 계획의 범위 밖이다.

## 완료 정의

- Task 1~8의 테스트가 모두 통과하고 `ruff`·`mypy` 신규 위반이 0이다.
- `strategy="allocator"`가 기존 전략 결과를 바꾸지 않고 별도 경로로만 동작한다.
- `docs/research/allocator-validation-20261115.md`에 gate 결과와 한계가 기록된다.
- `docs/research/s003-fidelity-20261115.json`에 IS/OOS 고정 10주·실전 비용 결과가 기록된다.
- `executor_mode`는 gate 통과 여부와 무관하게 항상 `paper_only`다.
- AVWAP은 코드·정책·리포트 어디에서도 활성화되지 않는다.
- 새 OOS(2026-11-01 이후)와 2015~2020 장기 검증이 없으면 gate는 FAIL로 기록한다.
