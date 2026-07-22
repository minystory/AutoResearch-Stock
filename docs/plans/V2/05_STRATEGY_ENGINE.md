# 05_STRATEGY_ENGINE.md

# Strategy Engine Specification

## 문서 상태

- Version: 1.0
- Status: Implementation Specification
- 목적: 전략 신호 생성 엔진의 표준 구조 정의
- 대상: AI Coding Agent
- 의존성:
  - `01_DATA_MODEL.md`
  - `02_PORTFOLIO_MANAGER.md`
  - `03_EXECUTION_SIMULATOR.md`
  - `04_RISK_MANAGER.md`

---

# 1. 목적

Strategy Engine은 시장 데이터를 분석하여 매매 의도를 생성한다.

Strategy Engine의 책임은 다음으로 제한한다.

```text
Market Data
    ↓
Feature Calculation
    ↓
Market State
    ↓
Candidate Detection
    ↓
Entry / Exit Decision
    ↓
Signal

Strategy Engine은 다음을 직접 수행하지 않는다.

주문 제출
체결 처리
현금 차감
포지션 수량 변경
포트폴리오 자산 배분
리스크 한도 결정
거래소 API 호출
2. 핵심 설계 원칙
2.1 전략과 실행을 분리한다

잘못된 구조:

Strategy
    ↓
BUY
    ↓
Order
    ↓
Cash 차감
    ↓
Position 변경

올바른 구조:

Strategy
    ↓
Signal
    ↓
Risk Manager
    ↓
Portfolio Manager
    ↓
Execution Simulator
    ↓
Portfolio State

Strategy Engine은 다음과 같은 질문에만 답한다.

현재 시장 상황에서 어떤 행동을 제안하는가?

예:

BUY
SELL
HOLD

실제 거래 가능 여부는 Strategy Engine의 책임이 아니다.

3. 전체 처리 흐름
┌────────────────────┐
│ Market Data        │
└─────────┬──────────┘
          │
          ▼
┌────────────────────┐
│ Feature Calculator  │
└─────────┬──────────┘
          │
          ▼
┌────────────────────┐
│ Market State        │
└─────────┬──────────┘
          │
          ▼
┌────────────────────┐
│ Candidate Detector  │
└─────────┬──────────┘
          │
          ▼
┌────────────────────┐
│ Entry Policy        │
└─────────┬──────────┘
          │
          ▼
┌────────────────────┐
│ Exit Policy         │
└─────────┬──────────┘
          │
          ▼
┌────────────────────┐
│ Signal              │
└─────────┬──────────┘
          │
          ▼
┌────────────────────┐
│ Risk Manager        │
└────────────────────┘
4. Strategy Engine 구성요소
StrategyEngine
│
├── StrategyContext
│
├── FeatureCalculator
│
├── MarketStateDetector
│
├── CandidateDetector
│
├── EntryPolicy
│
├── ExitPolicy
│
└── SignalGenerator

각 구성요소의 책임은 하나로 제한한다.

5. StrategyContext

StrategyContext는 전략 판단에 필요한 읽기 전용 상태를 제공한다.

@dataclass(frozen=True)
class StrategyContext:

    timestamp: datetime

    symbol: str

    market_data: MarketData

    features: FeatureSnapshot

    market_state: MarketState

    portfolio_state: PortfolioState

    position: Optional[Position]

Strategy는 Context를 통해 현재 상태를 읽는다.

Strategy
    │
    ├── Market Data 읽기
    ├── Features 읽기
    ├── Market State 읽기
    └── Position 상태 읽기

Strategy는 Context를 변경할 수 없다.

6. FeatureSnapshot

FeatureSnapshot은 특정 시점의 계산된 특징값 집합이다.

@dataclass(frozen=True)
class FeatureSnapshot:

    timestamp: datetime

    close: float

    open: float

    high: float

    low: float

    volume: float

    returns_1d: Optional[float]

    returns_3d: Optional[float]

    volatility: Optional[float]

    trend_strength: Optional[float]

    momentum: Optional[float]
중요

FeatureSnapshot은 전략 로직과 분리한다.

잘못된 구조:

if close > moving_average:
    buy()

Strategy 내부에서 직접 지표를 계산하지 않는다.

올바른 구조:

features = feature_calculator.calculate(data)

signal = strategy.evaluate(
    features=features
)
7. Feature 계산 원칙
7.1 미래 데이터를 사용하지 않는다

허용:

t 시점 신호
    ↓
t 시점까지의 데이터 사용

금지:

t 시점 신호
    ↓
t+1 데이터 사용

예:

features[t] = calculate(
    data[:t]
)

금지:

features[t] = calculate(
    data[:t+1]
)
7.2 Feature 계산 시점

기본 규칙:

Bar t 종료
    ↓
Feature 계산
    ↓
Signal 생성
    ↓
다음 거래 가능 시점에 주문

일봉 기준:

Day t Close
    ↓
Signal
    ↓
Day t+1 Open 체결

기본적으로 같은 봉의 종가를 보고 같은 종가에 체결하지 않는다.

8. MarketState

MarketState는 시장의 현재 상태를 표현한다.

class MarketState(Enum):

    UNKNOWN = "UNKNOWN"

    TREND_UP = "TREND_UP"

    TREND_DOWN = "TREND_DOWN"

    RANGE = "RANGE"

    HIGH_VOLATILITY = "HIGH_VOLATILITY"

단, MarketState는 직접 매매 신호가 아니다.

MarketState
    ≠
BUY

예:

TREND_UP
    → BUY 가능

TREND_DOWN
    → BUY 금지 또는 제한

RANGE
    → 전략별 처리

HIGH_VOLATILITY
    → Risk Manager에서 제한 가능
9. MarketStateDetector
class MarketStateDetector:

    def detect(
        self,
        features: FeatureSnapshot
    ) -> MarketState:
        ...

예:

state = detector.detect(features)

중요한 원칙:

MarketStateDetector는 시장 상태만 판정한다.

다음과 같은 코드는 금지한다.

if trend_up:
    return BUY

올바른 구조:

state = TREND_UP

그 다음 EntryPolicy가 판단한다.

10. CandidateDetector

CandidateDetector는 매매 검토 대상이 될 수 있는 종목을 찾는다.

class CandidateDetector:

    def detect(
        self,
        context: StrategyContext
    ) -> Optional[Candidate]:
        ...

Candidate:

@dataclass(frozen=True)
class Candidate:

    symbol: str

    timestamp: datetime

    reason: str

    features: FeatureSnapshot

    market_state: MarketState

Candidate는 BUY 신호가 아니다.

Candidate
    =
검토할 가치가 있는 상태

예:

Candidate 생성
    ↓
EntryPolicy 검토
    ↓
BUY 또는 HOLD
11. EntryPolicy

EntryPolicy는 신규 진입 여부를 결정한다.

class EntryPolicy:

    def evaluate(
        self,
        context: StrategyContext,
        candidate: Candidate
    ) -> EntryDecision:
        ...

EntryDecision:

@dataclass(frozen=True)
class EntryDecision:

    approved: bool

    confidence: float

    reason: str

예:

Candidate
    ↓
EntryPolicy
    │
    ├── approved=True
    │       ↓
    │      BUY
    │
    └── approved=False
            ↓
           HOLD
12. ExitPolicy

ExitPolicy는 보유 포지션의 청산 여부를 결정한다.

class ExitPolicy:

    def evaluate(
        self,
        context: StrategyContext
    ) -> ExitDecision:
        ...

ExitDecision:

@dataclass(frozen=True)
class ExitDecision:

    should_exit: bool

    reason: str

    urgency: ExitUrgency
class ExitUrgency(Enum):

    NORMAL = "NORMAL"

    HIGH = "HIGH"

    EMERGENCY = "EMERGENCY"
13. Entry와 Exit는 반드시 분리한다

잘못된 구조:

def evaluate():
    if condition:
        return BUY

    if condition:
        return SELL

이 구조는 전략이 복잡해질수록 유지보수가 어려워진다.

올바른 구조:

StrategyEngine
│
├── EntryPolicy
│
└── ExitPolicy
entry_decision = entry_policy.evaluate(
    context
)

exit_decision = exit_policy.evaluate(
    context
)
14. Signal

Signal은 Strategy Engine의 최종 출력이다.

class SignalAction(Enum):

    BUY = "BUY"

    SELL = "SELL"

    HOLD = "HOLD"
@dataclass(frozen=True)
class Signal:

    symbol: str

    timestamp: datetime

    action: SignalAction

    reason: str

    confidence: float

    target_weight: Optional[float]

    metadata: dict

예:

Signal(
    symbol="005930",
    timestamp=timestamp,
    action=SignalAction.BUY,
    reason="candidate_approved",
    confidence=0.72,
    target_weight=None,
    metadata={}
)
15. Signal은 주문이 아니다

다음은 잘못된 구조다.

Signal(
    action=BUY,
    quantity=100,
    price=70000
)

Strategy Engine은 주문 수량과 체결 가격을 결정하지 않는다.

Strategy
    ↓
Signal
    ↓
Risk Manager
    ↓
Portfolio Manager
    ↓
Target Position
    ↓
Execution
16. StrategyEngine

StrategyEngine은 전체 전략 흐름을 조정한다.

class StrategyEngine:

    def on_bar(
        self,
        context: StrategyContext
    ) -> Signal:
        ...

기본 흐름:

def on_bar(context):

    if context.position is not None:

        exit_decision = exit_policy.evaluate(
            context
        )

        if exit_decision.should_exit:

            return Signal(
                action=SELL,
                reason=exit_decision.reason
            )

    candidate = candidate_detector.detect(
        context
    )

    if candidate is None:

        return HOLD

    entry_decision = entry_policy.evaluate(
        context,
        candidate
    )

    if not entry_decision.approved:

        return HOLD

    return BUY
17. 신규 진입과 기존 포지션 청산 우선순위

기본 우선순위:

1. Emergency Exit
2. Risk Exit
3. Normal Exit
4. New Entry
5. HOLD

예:

보유 중
    │
    ├── Exit 조건 있음
    │       ↓
    │      SELL
    │
    └── Exit 조건 없음
            ↓
           HOLD

보유 중인 종목에 신규 BUY 신호를 생성하지 않는다.

기본 전략은:

Pyramiding = OFF

로 한다.

18. 기본 전략 제약

초기 버전에서는 다음 기능을 금지한다.

❌ 물타기
❌ 피라미딩
❌ 무제한 재진입
❌ 포지션 평균단가 조정
❌ 전략 내부 현금 관리
❌ 전략 내부 주문 처리
❌ 전략 내부 리스크 한도 계산

이유:

전략의 성과를 측정하려면 전략의 판단과 포트폴리오 효과를 분리해야 한다.

19. 재진입 규칙

기본 규칙:

SELL
 ↓
Cooldown
 ↓
Candidate 재검토

동일 종목의 즉시 재진입을 허용하지 않는다.

@dataclass
class ReentryState:

    last_exit_time: Optional[datetime]

    cooldown_bars: int

기본값:

cooldown_bars = 1

단, 재진입 정책은 Strategy 설정으로 변경 가능해야 한다.

20. Strategy Configuration

전략 설정은 코드에 하드코딩하지 않는다.

@dataclass(frozen=True)
class StrategyConfig:

    min_history_bars: int

    allow_short: bool

    allow_pyramiding: bool

    cooldown_bars: int

    min_confidence: float

예:

strategy:
  min_history_bars: 60
  allow_short: false
  allow_pyramiding: false
  cooldown_bars: 1
  min_confidence: 0.5
21. 전략 파라미터 원칙

모든 파라미터는 다음 조건을 만족해야 한다.

1. 이름이 명확할 것
2. 기본값이 존재할 것
3. 범위가 검증될 것
4. 변경 이력이 기록될 것
5. 백테스트 결과와 연결될 것

금지:

if x > 0.4837:

권장:

if x > config.entry_threshold:
22. Signal Reason

모든 Signal은 이유를 가져야 한다.

Signal(
    action=BUY,
    reason="candidate_approved"
)

권장 이유:

ENTRY_CANDIDATE_APPROVED
EXIT_TREND_REVERSAL
EXIT_VOLATILITY
EXIT_RISK
NO_CANDIDATE
ENTRY_REJECTED
COOLDOWN

이유는 반드시 구조화된 값으로 기록한다.

@dataclass(frozen=True)
class SignalReason:

    code: str

    message: str

    features: dict

예:

{
  "code": "ENTRY_CANDIDATE_APPROVED",
  "features": {
    "trend_strength": 0.62,
    "volatility": 0.021
  }
}
23. Strategy Event Log

모든 전략 판단을 기록한다.

@dataclass(frozen=True)
class StrategyEvent:

    timestamp: datetime

    symbol: str

    event_type: str

    action: str

    reason: str

    features: dict

예:

2024-01-10
005930
CANDIDATE_DETECTED
2024-01-10
005930
ENTRY_REJECTED
2024-01-11
005930
ENTRY_APPROVED

이 데이터는 다음 분석에 사용한다.

Signal
    ↓
Trade
    ↓
Performance
24. Look-Ahead Bias 방지

Strategy Engine은 다음 데이터를 사용할 수 없다.

t 시점에서:

data[t+1]
data[t+2]
future_return
future_high
future_low

특히 다음 값은 전략 실행 시점에서 사용 금지:

MFE
MAE
Future Return
Future High
Future Low

단, 백테스트 분석 단계에서는 사용할 수 있다.

Strategy
    ❌ MFE 사용

Performance Analyzer
    ✅ MFE 계산
25. Strategy와 Backtest의 시간 규칙

기본 규칙:

Bar[t] 종료
     ↓
Feature[t] 계산
     ↓
Strategy[t] 실행
     ↓
Signal[t] 생성
     ↓
Bar[t+1]에서 실행

예:

2024-01-10 Close
        │
        ▼
Signal 생성
        │
        ▼
2024-01-11 Open
        │
        ▼
체결

Strategy Engine은 체결 가격을 알 수 없다.

26. 기본 전략 구현

초기 구현은 최대한 단순하게 유지한다.

Market Data
    ↓
Feature Snapshot
    ↓
Market State
    ↓
Candidate
    ↓
Entry Policy
    ↓
Signal

초기 버전에서 전략은 다음만 구현한다.

1. 후보 종목인지
2. 진입 가능한 상태인지
3. 보유 중이면 청산해야 하는지
27. Strategy Plugin 구조

전략은 Plugin으로 교체 가능해야 한다.

class Strategy(Protocol):

    def on_bar(
        self,
        context: StrategyContext
    ) -> Signal:
        ...

예:

StrategyEngine
    │
    ├── BaselineStrategy
    │
    ├── MeanReversionStrategy
    │
    ├── TrendFollowingStrategy
    │
    └── FutureStrategy

Strategy Engine의 공통 인터페이스는 유지한다.

28. Baseline Strategy

초기 기준 전략은 가장 단순해야 한다.

Market State
    ↓
Candidate
    ↓
Entry Policy
    ↓
BUY

복잡한 조건을 처음부터 추가하지 않는다.

Baseline Strategy의 목적:

전략의 수익성 증명

이 아니라:

엔진 전체의 정상 작동 검증

이다.

29. 전략 실험 규칙

새로운 전략 기능은 반드시 다음 절차를 따른다.

1. 가설 정의
2. 단일 변경
3. Baseline과 비교
4. 동일 데이터
5. 동일 비용
6. 동일 자본
7. 동일 Performance Analyzer
8. Out-of-Sample 검증

한 번에 여러 기능을 추가하지 않는다.

금지:

CCI 추가
+ RSI 추가
+ ATR 추가
+ 새로운 Exit
+ 새로운 Position Sizing

한 번에 모두 변경하는 것.

권장:

Baseline
    ↓
실험 A: Entry 조건 하나 변경
    ↓
검증
    ↓
실험 B: Exit 조건 하나 변경
    ↓
검증
30. 전략 변경 승인 기준

전략 변경은 다음 조건을 모두 만족해야 한다.

1. In-Sample 개선
2. Out-of-Sample 개선
3. MDD 악화 제한
4. 거래 수 급감 없음
5. Cost Sensitivity 통과
6. Parameter Sensitivity 통과

단일 지표만 보고 채택하지 않는다.

예:

Net Return만 상승
    ❌ 채택 불가

다음과 같이 평가한다.

Return
Sharpe
MDD
Expectancy
Trade Count
Cost Sensitivity
OOS
31. Strategy Engine 테스트

최소 테스트:

1. Feature 계산에 미래 데이터가 사용되지 않는가
2. Position이 없을 때 Entry가 작동하는가
3. Position이 있을 때 Entry가 차단되는가
4. Exit가 Entry보다 우선하는가
5. Cooldown이 작동하는가
6. HOLD가 정상적으로 생성되는가
7. Signal이 Portfolio를 직접 변경하지 않는가
8. 동일 입력에 동일 결과가 나오는가
32. Determinism

동일한 입력에 대해 동일한 결과를 생성해야 한다.

signal_a = strategy.on_bar(context)

signal_b = strategy.on_bar(context)

assert signal_a == signal_b

전략 내부에서 다음을 사용하지 않는다.

❌ random
❌ 현재 시스템 시간
❌ 외부 API
❌ 전역 mutable state
33. Strategy Engine의 최종 책임

Strategy Engine의 책임:

Market Data
    ↓
Feature
    ↓
State
    ↓
Candidate
    ↓
Entry / Exit
    ↓
Signal

Strategy Engine의 책임이 아닌 것:

Signal
    ↓
Risk
    ↓
Portfolio
    ↓
Execution

이 부분은 각각 독립 모듈이 담당한다.

34. 최종 인터페이스

최종적으로 Strategy Engine은 다음 인터페이스를 제공한다.

class StrategyEngine(Protocol):

    def on_bar(
        self,
        context: StrategyContext
    ) -> Signal:
        ...

외부에서 보이는 것은 단순해야 한다.

Input:
    StrategyContext

Output:
    Signal

내부 구현은 교체 가능해야 한다.

35. 구현 순서

AI Coding Agent는 다음 순서로 구현한다.

Step 1

Domain Enum 작성:

MarketState
SignalAction
ExitUrgency
Step 2

Data Model 작성:

FeatureSnapshot
Candidate
EntryDecision
ExitDecision
Signal
StrategyEvent
Step 3

FeatureCalculator Interface 작성

Step 4

MarketStateDetector Interface 작성

Step 5

CandidateDetector Interface 작성

Step 6

EntryPolicy Interface 작성

Step 7

ExitPolicy Interface 작성

Step 8

StrategyEngine 구현

Step 9

Unit Test 작성

Step 10

Backtest Engine 연결

36. 절대 금지사항

AI Coding Agent는 다음을 하지 않는다.

❌ 기존 전략 코드 재사용
❌ 기존 전략 로직 복사
❌ 기존 전략의 지표 조합 이식
❌ 전략 내부에서 Portfolio 변경
❌ 전략 내부에서 현금 계산
❌ 전략 내부에서 주문 체결
❌ 미래 데이터 사용
❌ 테스트 없이 전략 변경
❌ 여러 전략 개선을 한 번에 적용
❌ 백테스트 결과를 보고 사후적으로 규칙 추가
37. 최종 설계 철학

Strategy Engine은 똑똑해 보이는 복잡한 시스템이 아니다.

좋은 Strategy Engine은 다음을 만족한다.

입력 명확
    ↓
판정 명확
    ↓
출력 명확
    ↓
검증 가능

최종 구조:

┌────────────────────┐
│   Market Data       │
└──────────┬─────────┘
           │
           ▼
┌────────────────────┐
│ Feature Calculator  │
└──────────┬─────────┘
           │
           ▼
┌────────────────────┐
│ Market State        │
└──────────┬─────────┘
           │
           ▼
┌────────────────────┐
│ Candidate Detector  │
└──────────┬─────────┘
           │
           ▼
┌────────────────────┐
│ Entry / Exit Policy │
└──────────┬─────────┘
           │
           ▼
┌────────────────────┐
│ Signal              │
└──────────┬─────────┘
           │
           ▼
┌────────────────────┐
│ Risk Manager        │
└────────────────────┘

Strategy Engine은 "수익을 내는 코드"가 아니라 "매매 판단을 재현 가능하게 만드는 코드"다.

수익성은 이후:

Strategy
    +
Risk
    +
Portfolio
    +
Execution
    +
Validation

전체 시스템의 결과로 검증한다.