11_STRATEGY_DEFINITION.md
# 11_STRATEGY_DEFINITION.md

# Strategy Definition Specification

## 문서 상태

- 문서 버전: 1.0.0
- 상태: 설계
- 목적: 전략 정의 표준화
- 대상: AI 코딩 에이전트
- 구현 언어: Python
- 전략 실행 방식: Event-Driven
- 전략 정의와 실행 엔진 분리: 필수

---

# 1. 문서 목적

본 문서는 트레이딩 전략을 코드 내부에 하드코딩하지 않고,
명확한 구조와 인터페이스를 통해 정의하기 위한 규격이다.

전략은 다음 구성요소의 조합으로 정의한다.


Market Data
↓
Feature Engine
↓
Signal Engine
↓
Strategy Definition
↓
Portfolio Manager
↓
Risk Manager
↓
Execution Simulator
↓
Portfolio / Trade Result


전략 정의는 다음을 결정한다.

- 어떤 시장을 거래하는가
- 어떤 종목을 거래하는가
- 어떤 시간 프레임을 사용하는가
- 어떤 조건에서 진입하는가
- 어떤 조건에서 포지션을 유지하는가
- 어떤 조건에서 청산하는가
- 어떤 리스크 정책을 사용하는가
- 어떤 자금 배분 방식을 사용하는가

---

# 2. 핵심 설계 원칙

## 2.1 전략은 엔진을 직접 제어하지 않는다

전략은 다음과 같은 명령을 직접 실행해서는 안 된다.

```python
broker.buy(...)
broker.sell(...)
portfolio.cash -= ...
database.insert(...)

전략은 오직 의사결정만 생성한다.

Market Data
    ↓
Feature
    ↓
Signal
    ↓
Strategy Decision
    ↓
Portfolio Manager
    ↓
Risk Manager
    ↓
Execution

전략의 역할:

"매수할 것인가?"
"매도할 것인가?"
"아무것도 하지 않을 것인가?"

실행의 역할:

"얼마를 매수할 것인가?"
"주문을 허용할 것인가?"
"실제 체결 가격은 얼마인가?"

이 둘을 혼합하지 않는다.

3. 전략 계층 구조

전략은 다음 계층으로 구성한다.

Strategy
│
├── Universe
│
├── Entry Rules
│
├── Position Rules
│
├── Exit Rules
│
├── Risk Rules
│
└── Parameters

예:

Strategy
│
├── Universe
│   ├── KOSPI
│   ├── KOSDAQ
│   └── Market Cap Filter
│
├── Entry
│   ├── Signal A
│   └── Signal B
│
├── Position
│   └── Hold
│
├── Exit
│   ├── Stop Loss
│   ├── Take Profit
│   └── Signal Exit
│
├── Risk
│   ├── Position Size
│   └── Portfolio Exposure
│
└── Parameters
4. Strategy Definition 객체
4.1 기본 인터페이스
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional


class StrategyDefinition(ABC):

    @property
    @abstractmethod
    def strategy_id(self) -> str:
        pass

    @property
    @abstractmethod
    def version(self) -> str:
        pass

    @abstractmethod
    def evaluate_entry(self, context):
        pass

    @abstractmethod
    def evaluate_position(self, context):
        pass

    @abstractmethod
    def evaluate_exit(self, context):
        pass
5. Strategy ID와 Version

모든 전략은 고유한 ID와 버전을 가져야 한다.

strategy_id = "mean_reversion_v1"
version = "1.0.0"
버전 규칙
MAJOR

전략의 핵심 철학 변경

1.0.0 → 2.0.0

예:

Mean Reversion
→ Trend Following
MINOR

새로운 기능 또는 선택적 조건 추가

1.0.0 → 1.1.0

예:

새로운 필터 추가
새로운 exit rule 추가
PATCH

버그 수정 또는 계산 수정

1.0.0 → 1.0.1

예:

RSI 계산 오류 수정
신호 중복 버그 수정
6. 전략 구성요소

전략은 다음 5개 구성요소로 분리한다.

StrategyDefinition
│
├── UniverseDefinition
├── EntryDefinition
├── PositionDefinition
├── ExitDefinition
└── RiskDefinition
7. Universe Definition

거래 대상 종목을 정의한다.

@dataclass
class UniverseDefinition:

    market: str

    symbols: list[str]

    min_price: Optional[float] = None

    max_price: Optional[float] = None

    min_market_cap: Optional[float] = None

    max_market_cap: Optional[float] = None

예:

universe = UniverseDefinition(
    market="KRX",
    symbols=[
        "005930",
        "000660",
        "000270",
    ]
)
7.1 Universe 원칙

Universe는 전략 신호와 분리한다.

잘못된 구조:

if rsi < 30 and market_cap > 1_000_000_000_000:
    buy()

올바른 구조:

Universe Filter
        ↓
Eligible Symbols
        ↓
Feature Calculation
        ↓
Signal Generation
8. Entry Definition

진입 규칙은 Entry Signal을 입력으로 받는다.

@dataclass
class EntryDecision:

    action: str

    confidence: float

    reason: str

    signal_id: str

가능한 Action:

ENTER
SKIP
WAIT
8.1 Entry Decision 예시
EntryDecision(
    action="ENTER",
    confidence=0.72,
    reason="mean_reversion_signal",
    signal_id="MR_001"
)

전략은 다음과 같이 작성한다.

def evaluate_entry(self, context):

    signal = context.signal

    if signal.is_valid:

        return EntryDecision(
            action="ENTER",
            confidence=signal.strength,
            reason=signal.reason,
            signal_id=signal.signal_id
        )

    return EntryDecision(
        action="SKIP",
        confidence=0.0,
        reason="no_valid_signal",
        signal_id=None
    )
9. Entry Rule 설계 원칙
9.1 Boolean 조건을 과도하게 결합하지 않는다

나쁜 예:

if (
    rsi < 35
    and cci < -100
    and macd > 0
    and adx > 20
    and volume > average_volume
    and trend_direction > 0.5
    and ...
):
    enter()

이 방식의 문제:

- 조건이 지나치게 복잡해짐
- 거래 수가 급감
- 조건 간 중복
- 과최적화 가능성 증가
- 실패 원인 분석 어려움
9.2 Signal은 점수와 조건을 분리한다
Raw Features
     ↓
Signal Components
     ↓
Signal Score
     ↓
Decision

예:

signal = Signal(
    signal_id="MR_001",
    score=0.72,
    direction="LONG",
    confidence=0.72
)

전략은 점수를 해석한다.

if signal.score >= entry_threshold:

    return ENTER
10. Position Definition

포지션 보유 중의 행동을 정의한다.

class PositionDefinition:

    def evaluate(self, context):

        if context.position is None:

            return "NO_POSITION"

        return "HOLD"

가능한 결과:

HOLD
ADD
REDUCE
CLOSE
10.1 Position Decision
@dataclass
class PositionDecision:

    action: str

    target_weight: Optional[float]

    reason: str

예:

PositionDecision(
    action="HOLD",
    target_weight=0.10,
    reason="signal_still_valid"
)
11. Exit Definition

청산 규칙은 반드시 독립적으로 정의한다.

@dataclass
class ExitDecision:

    action: str

    reason: str

    priority: int

가능한 Action:

HOLD
EXIT
REDUCE
12. Exit 우선순위

청산 조건이 여러 개 동시에 발생할 수 있다.

따라서 명확한 우선순위가 필요하다.

1. HARD RISK EXIT
2. STOP LOSS
3. LIQUIDATION / SYSTEM EXIT
4. STRATEGY EXIT
5. TAKE PROFIT
6. TRAILING PROTECTION

단, 실제 우선순위는 전략 설정으로 명시한다.

예:

EXIT_PRIORITY = [
    "STOP_LOSS",
    "RISK_LIMIT",
    "TAKE_PROFIT",
    "TREND_EXHAUSTION",
]
13. Exit Reason은 반드시 명시한다

단순히:

exit()

라고 기록하면 안 된다.

반드시:

ExitDecision(
    action="EXIT",
    reason="STOP_LOSS",
    priority=1
)

처럼 기록한다.

필수 Exit Reason:

STOP_LOSS
TAKE_PROFIT
TRAILING_STOP
SIGNAL_EXIT
TIME_EXIT
RISK_EXIT
SYSTEM_EXIT
14. 전략과 Risk Manager의 경계

이 부분은 매우 중요하다.

Strategy
"청산하고 싶다"

를 결정한다.

Risk Manager
"반드시 청산해야 한다"

를 결정할 수 있다.

예:

Strategy:
    Signal 약화
    → EXIT

Risk Manager:
    최대 손실 초과
    → FORCE EXIT

최종 의사결정:

Strategy Decision
        +
Risk Decision
        ↓
Final Order Decision

Risk Manager는 전략의 결정을 override할 수 있다.

전략은 Risk Manager를 override할 수 없다.

15. Strategy Context

전략은 모든 시스템 객체에 직접 접근하지 않는다.

대신 StrategyContext를 받는다.

@dataclass
class StrategyContext:

    timestamp: datetime

    symbol: str

    features: dict

    signals: dict

    position: Optional[object]

    portfolio: object

    market_state: object
15.1 Context에 포함하지 말아야 할 것

다음은 직접 노출하지 않는다.

Database Connection
Broker API
Execution Engine
Raw SQL
File System

전략은 데이터베이스를 알 필요가 없다.

16. Strategy Decision Flow
Market Event
     ↓
Feature Engine
     ↓
Signal Engine
     ↓
Create StrategyContext
     ↓
Strategy.evaluate_entry()
     ↓
Entry Decision
     ↓
Portfolio Manager
     ↓
Risk Manager
     ↓
Execution Simulator
17. 전략 실행 흐름
17.1 신규 진입
1. Universe 확인
2. Feature 확인
3. Signal 확인
4. Entry Rule 평가
5. Entry Decision 생성
6. Portfolio Manager 전달
7. Risk Manager 검증
8. Order 생성
9. Execution Simulator 체결
17.2 보유 포지션
1. 현재 포지션 확인
2. 보호 조건 확인
3. Strategy Exit 평가
4. Risk Exit 평가
5. 우선순위 비교
6. 최종 주문 생성
7. 체결
18. Strategy Definition 예시
class ExampleStrategy(StrategyDefinition):

    strategy_id = "example_strategy"

    version = "1.0.0"

    def evaluate_entry(self, context):

        signal = context.signals.get("primary")

        if signal is None:

            return EntryDecision(
                action="SKIP",
                confidence=0.0,
                reason="no_signal",
                signal_id=None
            )

        if signal.direction != "LONG":

            return EntryDecision(
                action="SKIP",
                confidence=signal.confidence,
                reason="wrong_direction",
                signal_id=signal.signal_id
            )

        if signal.confidence < 0.60:

            return EntryDecision(
                action="WAIT",
                confidence=signal.confidence,
                reason="insufficient_confidence",
                signal_id=signal.signal_id
            )

        return EntryDecision(
            action="ENTER",
            confidence=signal.confidence,
            reason="valid_entry_signal",
            signal_id=signal.signal_id
        )

    def evaluate_position(self, context):

        return PositionDecision(
            action="HOLD",
            target_weight=None,
            reason="no_position_change"
        )

    def evaluate_exit(self, context):

        signal = context.signals.get("primary")

        if signal is None:

            return ExitDecision(
                action="HOLD",
                reason="no_exit_signal",
                priority=99
            )

        if signal.direction == "SHORT":

            return ExitDecision(
                action="EXIT",
                reason="signal_reversal",
                priority=10
            )

        return ExitDecision(
            action="HOLD",
            reason="signal_valid",
            priority=99
        )
19. 전략 정의와 파라미터 분리

전략 로직과 파라미터를 분리한다.

잘못된 방식:

if rsi < 32:

권장:

@dataclass
class StrategyParameters:

    rsi_threshold: float = 32.0

사용:

if rsi < self.params.rsi_threshold:
20. Parameter Definition
@dataclass
class StrategyParameters:

    entry_threshold: float

    exit_threshold: float

    stop_loss_pct: float

    take_profit_pct: float

    max_holding_days: int

예:

params = StrategyParameters(

    entry_threshold=0.60,

    exit_threshold=0.40,

    stop_loss_pct=0.02,

    take_profit_pct=0.05,

    max_holding_days=20,
)
21. Parameter 변경 규칙

파라미터는 다음과 같이 관리한다.

Strategy Logic
       ↓
Parameter Set
       ↓
Backtest

예:

strategy_v1
    │
    ├── params_default
    ├── params_conservative
    └── params_aggressive
22. 전략 실험 규칙

전략 변경은 반드시 하나의 가설을 기반으로 한다.

잘못된 실험:

RSI 변경
+ CCI 변경
+ SL 변경
+ TP 변경
+ 새로운 필터 추가

이 경우 결과를 해석할 수 없다.

올바른 실험
Baseline
    ↓
가설 1개 변경
    ↓
Backtest
    ↓
비교

예:

Baseline:
    RSI < 30

Variant:
    RSI < 35

변경:

1개
23. 전략 실험 기록

모든 실험은 다음 정보를 기록한다.

@dataclass
class StrategyExperiment:

    experiment_id: str

    strategy_id: str

    base_version: str

    change_description: str

    hypothesis: str

    parameters: dict

    data_period: str

    result: dict

예:

StrategyExperiment(

    experiment_id="EXP_001",

    strategy_id="mean_reversion",

    base_version="1.0.0",

    change_description="RSI threshold 30 → 35",

    hypothesis="더 넓은 과매도 영역에서 회복 기회를 포착한다",

    parameters={
        "rsi_threshold": 35
    },

    data_period="2023-01-01/2024-12-31",

    result={}
)
24. 전략 성과와 전략 정의의 분리

전략 정의:

무엇을 할 것인가

성과 분석:

잘했는가

따라서 Strategy Definition은 다음을 포함하지 않는다.

Sharpe Ratio
MDD
Profit Factor
CAGR
Win Rate

이러한 지표는:

Performance Analyzer

의 책임이다.

25. 전략의 순수성

전략 함수는 가능한 한 순수 함수에 가깝게 유지한다.

입력:

Context

출력:

Decision

예:

decision = strategy.evaluate_entry(context)

동일한 Context가 주어지면 동일한 Decision이 나와야 한다.

전략 내부에서 다음을 수행하지 않는다.

- 현재 시간 조회
- 랜덤 값 생성
- 외부 API 호출
- DB 조회
- 파일 저장
- 주문 실행
26. Deterministic Strategy

백테스트와 실거래에서 동일한 입력이 주어지면
동일한 결과가 나와야 한다.

Backtest:

Data
 ↓
Features
 ↓
Signals
 ↓
Strategy
 ↓
Decision

실거래:

Data
 ↓
Features
 ↓
Signals
 ↓
Strategy
 ↓
Decision

두 경로의 전략 코드는 동일해야 한다.

27. Strategy State

전략은 상태를 가질 수 있다.

그러나 상태는 명시적으로 관리한다.

예:

@dataclass
class StrategyState:

    last_signal_id: Optional[str]

    entry_timestamp: Optional[datetime]

    bars_since_entry: int

전략 내부의 암묵적인 상태:

self.previous_value
self.last_signal
self.counter

는 최소화한다.

28. Strategy State 저장

백테스트와 실거래 모두 상태 복구가 가능해야 한다.

Strategy State
      ↓
Serialize
      ↓
Storage

필수:

- 저장 가능
- 복구 가능
- 버전 호환
29. Multi-Strategy 지원

엔진은 여러 전략을 지원할 수 있어야 한다.

Strategy Registry
│
├── mean_reversion_v1
├── trend_following_v1
└── breakout_v1

등록:

strategy_registry.register(
    "mean_reversion_v1",
    MeanReversionStrategy
)

실행:

strategy = registry.get("mean_reversion_v1")
30. 전략 간 격리

각 전략은 서로의 내부 상태를 공유하지 않는다.

잘못된 구조:

Strategy A
    ↓
Global Signal State
    ↑
Strategy B

권장:

Strategy A
    ↓
Own Context
    ↓
Own State

Strategy B
    ↓
Own Context
    ↓
Own State
31. Strategy Configuration 예시
strategy:
  id: mean_reversion_v1
  version: 1.0.0

universe:
  market: KRX
  symbols:
    - "005930"
    - "000660"

parameters:
  entry_threshold: 0.60
  exit_threshold: 0.40
  stop_loss_pct: 0.02
  take_profit_pct: 0.05
  max_holding_days: 20
32. 전략 정의 파일 구조

권장:

strategies/
│
├── registry.py
│
├── definitions/
│   ├── base.py
│   ├── mean_reversion.py
│   └── trend_following.py
│
├── schemas/
│   ├── strategy.py
│   ├── parameters.py
│   └── decisions.py
│
└── configs/
    ├── mean_reversion.yaml
    └── trend_following.yaml
33. Strategy Definition 테스트

모든 전략은 단위 테스트를 가져야 한다.

tests/
└── strategies/
    └── test_mean_reversion.py

필수 테스트:

1. 유효한 신호 → ENTER
2. 약한 신호 → WAIT
3. 잘못된 방향 → SKIP
4. 포지션 보유 → HOLD
5. Exit 조건 → EXIT
6. 동일 입력 → 동일 결과
34. 전략 테스트 예시
def test_valid_entry():

    context = make_context(
        signal_direction="LONG",
        confidence=0.80
    )

    decision = strategy.evaluate_entry(context)

    assert decision.action == "ENTER"
35. 전략 변경 금지 사항

다음 변경은 단독으로 허용하지 않는다.

❌ 성과가 나빠서 조건을 무작정 추가
❌ 거래 수가 적어서 조건 완화
❌ 특정 종목 결과에 맞춘 조건 추가
❌ 과거 특정 거래를 제거하기 위한 예외 조건
❌ 백테스트 결과에 맞춘 파라미터 반복 조정
36. 전략 개발 순서

새로운 전략은 반드시 다음 순서로 개발한다.

1. 전략 가설 정의
        ↓
2. 최소 Entry Rule 구현
        ↓
3. 최소 Exit Rule 구현
        ↓
4. Backtest
        ↓
5. 거래별 분석
        ↓
6. 실패 원인 분류
        ↓
7. 단일 변경 실험
        ↓
8. Out-of-Sample 검증
        ↓
9. Walk-Forward 검증
        ↓
10. 전략 버전 확정
37. 전략 개발 금지 순서

다음 방식은 금지한다.

지표 10개 추가
        ↓
조건 20개 조합
        ↓
백테스트
        ↓
수익률이 좋은 조합 선택

이 방식은:

Overfitting
Data Snooping
Multiple Testing Bias

위험이 매우 높다.

38. 최종 전략 정의 체크리스트
Architecture
 전략이 실행 엔진을 직접 호출하지 않는가?
 전략이 Portfolio Manager를 직접 수정하지 않는가?
 전략이 Risk Manager를 우회하지 않는가?
 전략이 DB에 직접 접근하지 않는가?
Entry
 Entry Decision이 명확한가?
 진입 이유가 기록되는가?
 Signal ID가 기록되는가?
 동일 입력에서 동일 결과가 나오는가?
Position
 HOLD / ADD / REDUCE / CLOSE가 구분되는가?
 포지션 크기는 Portfolio Manager가 결정하는가?
Exit
 Exit Reason이 명확한가?
 Exit Priority가 정의되어 있는가?
 Risk Exit과 Strategy Exit이 분리되어 있는가?
Experiment
 가설이 있는가?
 한 번에 하나만 변경했는가?
 동일 데이터로 비교했는가?
 Out-of-Sample 검증을 했는가?
39. 최종 설계 원칙

전략 정의는 복잡해질수록 좋은 것이 아니다.

좋은 전략 정의는 다음 조건을 만족해야 한다.

단순하다
    ↓
측정 가능하다
    ↓
재현 가능하다
    ↓
실험 가능하다
    ↓
검증 가능하다

최종 구조:

DATA
  ↓
FEATURE
  ↓
SIGNAL
  ↓
STRATEGY DEFINITION
  ↓
PORTFOLIO DECISION
  ↓
RISK DECISION
  ↓
EXECUTION
  ↓
PERFORMANCE

각 계층은 자신의 책임만 수행한다.

전략은:

"무엇을 할 것인가"

만 결정한다.

전략이 다음을 동시에 결정하기 시작하면 구조가 무너진다.

진입
+ 포지션 크기
+ 손절
+ 주문 체결
+ 현금 관리
+ 성과 계산

이러한 책임은 각각의 독립된 엔진에 위임한다.