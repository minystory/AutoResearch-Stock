10_SIGNAL_ENGINE.md
# 10_SIGNAL_ENGINE.md

# Signal Engine 개발 가이드

> 본 문서는 신규 트레이딩 시스템의 Signal Engine 구현을 위한 개발 명세서다.
>
> 핵심 원칙:
>
> - Signal Engine은 시장 데이터를 매매 신호로 변환한다.
> - Signal Engine은 주문을 생성하지 않는다.
> - Signal Engine은 포지션 크기를 결정하지 않는다.
> - Signal Engine은 리스크 한도를 결정하지 않는다.
> - Signal Engine은 전략의 진입/청산 조건만 판단한다.
> - 모든 신호는 재현 가능해야 한다.
> - 모든 판단은 해당 시점에 이용 가능한 데이터만 사용해야 한다.
> - 미래 데이터 사용(Look-ahead)은 절대 허용하지 않는다.

---

# 1. Signal Engine의 책임

## 1.1 담당 범위

Signal Engine은 다음 역할만 수행한다.

```text
Market Data
    │
    ▼
Feature Snapshot
    │
    ▼
Signal Engine
    │
    ├── ENTRY_SIGNAL
    ├── EXIT_SIGNAL
    └── NO_SIGNAL

Signal Engine은 다음을 판단한다.

진입
현재 종목이 전략의 진입 조건을 만족하는가?
청산
현재 보유 포지션이 청산 조건을 만족하는가?
1.2 담당하지 않는 영역

다음 로직은 Signal Engine에 구현하지 않는다.

❌ 주문 생성
❌ 주문 실행
❌ 현금 잔액 관리
❌ 포지션 수량 계산
❌ 포트폴리오 비중 계산
❌ 최대 손실 계산
❌ 거래 가능 여부 최종 승인
❌ 수수료 계산
❌ 슬리피지 계산
❌ 체결 가격 결정
❌ 백테스트 결과 계산

구조:

Signal Engine
    │
    │ Signal
    ▼
Risk Manager
    │
    │ Approved / Rejected
    ▼
Portfolio Manager
    │
    │ Target Position
    ▼
Execution Simulator
    │
    │ Fill
    ▼
Portfolio State
2. 핵심 설계 원칙
2.1 Signal Engine은 순수 함수에 가깝게 설계한다

권장:

signal = signal_engine.evaluate(
    features=feature_snapshot,
    position=position_state,
    context=context
)

동일한 입력:

동일한 Feature Snapshot
+
동일한 Position State
+
동일한 Context

→ 항상 동일한 Signal을 반환해야 한다.

2.2 Signal Engine은 상태를 직접 변경하지 않는다

금지:

def evaluate(...):
    self.cash -= amount
    self.position += quantity

허용:

def evaluate(...):
    return Signal(...)

상태 변경은 외부 컴포넌트가 담당한다.

Signal Engine
    │
    ▼
Signal
    │
    ▼
Risk Manager
    │
    ▼
Portfolio Manager
    │
    ▼
Execution
3. Signal 종류

Signal은 최소한 다음 세 가지로 구성한다.

class SignalType(Enum):

    ENTRY = "ENTRY"

    EXIT = "EXIT"

    HOLD = "HOLD"

그러나 실제 시스템에서는 원인을 반드시 보존해야 한다.

class SignalReason(Enum):

    ENTRY_SETUP = "ENTRY_SETUP"

    EXIT_SIGNAL = "EXIT_SIGNAL"

    STOP_LOSS = "STOP_LOSS"

    TAKE_PROFIT = "TAKE_PROFIT"

    TIME_EXIT = "TIME_EXIT"

    NO_SIGNAL = "NO_SIGNAL"
4. Signal 객체
4.1 기본 구조
@dataclass(frozen=True)
class Signal:

    signal_type: SignalType

    reason: SignalReason

    code: str

    timestamp: datetime

    strength: float

    confidence: float

    metadata: dict
4.2 Signal 예시
진입
Signal(
    signal_type=SignalType.ENTRY,
    reason=SignalReason.ENTRY_SETUP,
    code="005930",
    timestamp=datetime(...),
    strength=0.72,
    confidence=0.68,
    metadata={
        "setup": "TREND_PULLBACK",
        "score": 72,
    }
)
청산
Signal(
    signal_type=SignalType.EXIT,
    reason=SignalReason.EXIT_SIGNAL,
    code="005930",
    timestamp=datetime(...),
    strength=1.0,
    confidence=0.91,
    metadata={
        "exit_type": "TREND_FAILURE",
    }
)
5. Signal Engine 내부 구조

Signal Engine은 여러 개의 작은 판단기로 구성한다.

SignalEngine
    │
    ├── EntrySignalDetector
    │
    ├── ExitSignalDetector
    │
    ├── StopSignalDetector
    │
    └── SignalResolver

권장 구조:

signal_engine/
│
├── __init__.py
│
├── engine.py
│
├── entry_signal.py
│
├── exit_signal.py
│
├── stop_signal.py
│
├── resolver.py
│
├── models.py
│
└── tests/
    ├── test_entry_signal.py
    ├── test_exit_signal.py
    ├── test_stop_signal.py
    └── test_resolver.py
6. Entry Signal
6.1 Entry Signal의 역할

Entry Signal은 다음 질문에 답한다.

현재 시점에 신규 포지션을 시작할 수 있는가?

Entry Signal은 다음을 직접 판단하지 않는다.

❌ 얼마를 매수할 것인가
❌ 몇 주를 매수할 것인가
❌ 포트폴리오에서 몇 %를 차지할 것인가
❌ 실제 주문 가능한가
6.2 기본 Entry 구조

초기 버전에서는 복잡한 점수 시스템을 사용하지 않는다.

Market Condition
        │
        ▼
Candidate Setup
        │
        ▼
Entry Condition
        │
        ▼
ENTRY SIGNAL
7. 기본 전략 구조

신규 전략은 다음 구조를 기본으로 한다.

Trend
  │
  ▼
Pullback
  │
  ▼
Re-entry

즉:

1. 장기적으로 상승 추세
2. 단기 조정 발생
3. 추세가 아직 훼손되지 않음
4. 진입 조건 충족
7.1 Trend Filter

예시:

trend_ok = (
    close > ma_200
    and ma_50 > ma_200
)

추세 조건은 하나의 지표에 의존하지 않는다.

최소 조건:

장기 추세:
    Close > MA200

중기 추세:
    MA50 > MA200

단, 모든 전략에서 반드시 동일하게 사용할 필요는 없다.

전략 파라미터로 분리한다.

@dataclass(frozen=True)
class TrendConfig:

    long_ma_period: int = 200

    medium_ma_period: int = 50

    require_price_above_long_ma: bool = True

    require_medium_above_long: bool = True
7.2 Pullback Detection

상승 추세 내 조정 여부를 판단한다.

예시:

pullback = (
    close < recent_high
    and close > ma_200
)

또는:

pullback_pct = (
    close / recent_high - 1.0
)

범위:

최소 조정: -3%
최대 조정: -15%

예:

pullback_ok = (
    -0.15 <= pullback_pct <= -0.03
)

중요:

과도한 하락 = 정상 조정이 아닐 수 있음

따라서 단순히:

많이 떨어졌으므로 매수

하지 않는다.

7.3 Entry Trigger

진입은 단순한 반전 확인이 아니라,
추세와 조정이 동시에 충족된 후 발생해야 한다.

예:

entry_trigger = (
    close > previous_high
)

또는:

entry_trigger = (
    close > previous_close
    and close > short_ma
)

단, Trigger는 전략의 핵심 실험 대상이다.

8. Entry Signal 기본 구현
class EntrySignalDetector:

    def evaluate(
        self,
        features: FeatureSnapshot,
    ) -> Optional[Signal]:

        if not self._trend_ok(features):
            return None

        if not self._pullback_ok(features):
            return None

        if not self._trigger_ok(features):
            return None

        return Signal(
            signal_type=SignalType.ENTRY,
            reason=SignalReason.ENTRY_SETUP,
            code=features.code,
            timestamp=features.timestamp,
            strength=1.0,
            confidence=1.0,
            metadata={
                "setup": "TREND_PULLBACK",
            },
        )
9. Exit Signal

Exit Signal은 보유 포지션에 대해서만 평가한다.

Position
    │
    ▼
ExitSignalDetector
    │
    ├── Trend Failure
    ├── Time Exit
    └── Signal Reversal
9.1 Exit Signal은 Stop과 분리한다

중요:

Strategy Exit
≠
Risk Stop

예:

가격 -2%
    │
    ▼
Risk Manager
    │
    ▼
STOP LOSS

반면:

추세 훼손
    │
    ▼
Signal Engine
    │
    ▼
STRATEGY EXIT
9.2 Trend Failure

예:

trend_failure = (
    close < ma_200
)

또는:

trend_failure = (
    ma_50 < ma_200
)

단기 일시적인 가격 하락만으로 청산하지 않는다.

9.3 Time Exit

전략에 시간 기반 청산이 필요할 경우:

holding_days >= max_holding_days

예:

if holding_days >= 60:
    return EXIT

시간 청산은 반드시 별도 실험한다.

10. Stop Signal과의 관계

Signal Engine은 Stop 가격을 계산하지 않는다.

잘못된 구조:

Signal Engine
    │
    ├── Entry
    ├── Stop Loss
    ├── Take Profit
    └── Position Size

올바른 구조:

Signal Engine
    │
    ├── Entry Signal
    └── Exit Signal

Risk Manager
    │
    ├── Stop Loss
    ├── Max Risk
    └── Exposure Limit
11. Signal Resolver

같은 시점에 여러 Signal이 발생할 수 있다.

예:

ENTRY
+
EXIT

또는:

EXIT SIGNAL
+
STOP LOSS

따라서 우선순위를 정의해야 한다.

11.1 우선순위
1. STOP LOSS
2. RISK EXIT
3. STRATEGY EXIT
4. ENTRY
5. HOLD

즉:

priority = {
    "STOP_LOSS": 100,
    "RISK_EXIT": 90,
    "STRATEGY_EXIT": 80,
    "ENTRY": 50,
    "HOLD": 0,
}
11.2 Resolver
class SignalResolver:

    def resolve(
        self,
        signals: list[Signal],
    ) -> Signal:

        if not signals:
            return HOLD_SIGNAL

        return max(
            signals,
            key=lambda signal: self.priority(signal)
        )
12. Signal Engine 전체 흐름
Market Data
    │
    ▼
Data Pipeline
    │
    ▼
Feature Engine
    │
    ▼
Feature Snapshot
    │
    ▼
Signal Engine
    │
    ├──────────────────┐
    ▼                  ▼
Entry Detector    Exit Detector
    │                  │
    └────────┬─────────┘
             ▼
      Signal Resolver
             │
             ▼
          Signal
             │
             ▼
       Risk Manager
13. Look-ahead Bias 방지

Signal Engine에서 가장 중요한 규칙이다.

금지
current_close = df.iloc[t]["close"]

future_high = df.iloc[t+1:]["high"].max()

if future_high > current_close:
    signal = ENTRY

절대 금지.

허용
features = feature_engine.calculate(
    data=df.iloc[:t+1]
)

또는:

features = df.iloc[t]

원칙:

Signal(t)는 t 시점까지의 데이터만 사용한다.
14. Bar Timing Convention

모든 전략은 다음 규칙을 명시해야 한다.

Bar t 종가 확정
        │
        ▼
Signal 계산
        │
        ▼
Bar t+1에서 주문 실행

즉:

Close[t]
    ↓
Signal[t]
    ↓
Execute[t+1]

이 규칙을 모든 백테스트에서 동일하게 사용한다.

15. Signal과 Execution 분리

Signal:

Signal(
    type=ENTRY,
    code="005930",
)

Execution:

Order(
    code="005930",
    side="BUY",
    quantity=100,
)

두 객체를 혼합하지 않는다.

16. Signal Strength

Signal Strength는 초기에는 단순하게 유지한다.

0.0 ~ 1.0

예:

strength = 1.0

초기 버전에서는 복잡한 점수 시스템을 만들지 않는다.

금지:

CCI +10
RSI +5
ADX +15
Momentum +20
...

이러한 점수는 충분한 검증 없이 도입하지 않는다.

17. Confidence와 Strength의 차이
Strength
= 조건 충족 정도

Confidence
= 신호의 신뢰도

초기 버전에서는 둘을 동일하게 사용하지 않는다.

권장:

초기 버전:
    strength = 1.0
    confidence = 1.0

추후 충분한 통계 데이터가 축적되면 확장한다.

18. Signal Metadata

모든 Signal은 분석 가능한 Metadata를 남겨야 한다.

예:

metadata = {
    "trend_state": "UPTREND",

    "pullback_pct": -0.082,

    "ma_50": 72000,

    "ma_200": 65000,

    "trigger": "BREAK_PREVIOUS_HIGH",
}

목적:

왜 진입했는가?
왜 청산했는가?

를 나중에 재현할 수 있어야 한다.

19. Signal Logging

모든 Signal은 기록한다.

signal_log

권장 필드:

id
code
timestamp
signal_type
reason
strength
confidence
feature_snapshot_id
strategy_version
created_at
20. Signal Engine 테스트
20.1 Trend Test
가격 > MA200
MA50 > MA200

→ Trend OK

20.2 Pullback Test
상승 추세
최근 고점 대비 -8%

→ Pullback OK

20.3 Entry Test
Trend OK
+
Pullback OK
+
Trigger OK

→ ENTRY

20.4 No Entry Test
Trend FAIL

→ NO SIGNAL

20.5 Look-ahead Test

다음 데이터가 추가되어도 과거 Signal은 변경되지 않아야 한다.

signal_before = evaluate(data_until_t)

signal_after = evaluate(data_until_t_plus_10)

assert signal_before == signal_after
21. 전략 버전 관리

모든 Signal에는 Strategy Version을 기록한다.

strategy_version = "v1.0.0"

전략 변경:

v1.0.0
    │
    ▼
v1.1.0

변경 사항:

- Entry trigger 변경
- Pullback 범위 변경
- Exit 조건 변경

을 반드시 기록한다.

22. 초기 구현 범위

첫 번째 Signal Engine은 다음만 구현한다.

[1] Trend Filter

[2] Pullback Detection

[3] Entry Trigger

[4] Strategy Exit

[5] Signal Resolver

[6] Signal Logging

처음부터 구현하지 않는다.

❌ ML Signal
❌ AI Signal
❌ 복합 점수
❌ 자동 파라미터 최적화
❌ 다중 전략 앙상블
❌ Regime 분류기
❌ 복잡한 시장 국면 모델
23. 구현 순서
Step 1

Signal 모델 작성

Signal
SignalType
SignalReason
Step 2

EntrySignalDetector 작성

Trend
    ↓
Pullback
    ↓
Trigger
Step 3

ExitSignalDetector 작성

Trend Failure
Time Exit
Step 4

SignalResolver 작성

Priority
Conflict Resolution
Step 5

SignalEngine 통합

Feature Snapshot
    ↓
Signal Engine
    ↓
Signal
Step 6

Unit Test

최소 테스트:

Entry Signal
No Entry
Exit Signal
Conflict
Look-ahead
Determinism
24. 완료 조건

Signal Engine은 다음 조건을 모두 만족해야 한다.

[ ] 동일 입력에 동일 결과

[ ] 미래 데이터 사용 없음

[ ] 주문 실행 로직 없음

[ ] 포트폴리오 상태 변경 없음

[ ] 리스크 계산 없음

[ ] 진입/청산 이유 기록

[ ] Signal 우선순위 명확

[ ] Unit Test 통과

[ ] 전략 버전 기록

[ ] 모든 Signal 재현 가능
25. 최종 아키텍처
┌──────────────────────────────┐
│        DATA PIPELINE          │
└──────────────┬───────────────┘
               │
               ▼
┌──────────────────────────────┐
│       FEATURE ENGINE          │
└──────────────┬───────────────┘
               │
               ▼
┌──────────────────────────────┐
│        SIGNAL ENGINE          │
│                              │
│  ┌──────────┐  ┌──────────┐  │
│  │  ENTRY   │  │  EXIT    │  │
│  │ DETECTOR │  │ DETECTOR │  │
│  └────┬─────┘  └────┬─────┘  │
│       └──────┬───────┘       │
│              ▼               │
│       SIGNAL RESOLVER        │
└──────────────┬───────────────┘
               │
               ▼
┌──────────────────────────────┐
│        RISK MANAGER           │
└──────────────┬───────────────┘
               │
               ▼
┌──────────────────────────────┐
│      PORTFOLIO MANAGER        │
└──────────────┬───────────────┘
               │
               ▼
┌──────────────────────────────┐
│     EXECUTION SIMULATOR       │
└──────────────────────────────┘
핵심 결론

Signal Engine의 첫 버전은 작고 단순해야 한다.

추세
  ↓
조정
  ↓
진입 조건
  ↓
Signal

이 정도로 시작한다.

복잡한 전략을 만들기 전에 반드시 다음을 확인한다.

이 단순한 진입 구조 자체가
장기적으로 양의 기대값을 갖는가?

만약 양의 기대값이 없다면:

점수 추가
+
AI 추가
+
Regime 추가
+
ML 추가

를 하지 않는다.

먼저:

진입 구조 자체를 폐기하거나
수정한다.

복잡성을 추가하는 것은 단순한 전략의 통계적 유효성이 확인된 이후에만 허용한다.