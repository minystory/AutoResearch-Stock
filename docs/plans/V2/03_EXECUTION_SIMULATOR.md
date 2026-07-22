# 03_EXECUTION_SIMULATOR.md

# Execution Simulator 구현 가이드

## 문서 상태

* 상태: Implementation Specification
* 대상: AI Coding Agent
* 우선순위: Core
* 의존성:

  * 01_DATA_MODEL_AND_COMMON_TYPES.md
  * 02_PORTFOLIO_MANAGER.md
* 후속 의존성:

  * Risk Manager
  * Backtest Engine
  * Live Execution Adapter

---

# 1. 목적

Execution Simulator는 백테스트 환경에서 주문을 체결시켜 `Fill`을 생성한다.

전체 흐름:

```text
OrderIntent
    ↓
Execution Simulator
    ↓
Fill
    ↓
Portfolio Manager
```

Execution Simulator의 책임:

1. 주문 접수
2. 주문 유효성 검증
3. 체결 가격 결정
4. 체결 수량 결정
5. 수수료 계산
6. 거래세 계산
7. 슬리피지 적용
8. 체결 결과 생성
9. 주문 및 체결 기록

Execution Simulator는 다음을 수행하지 않는다.

* 매수 신호 생성
* 매도 신호 생성
* 종목 선정
* 포지션 크기 결정
* 손절가 결정
* 익절가 결정
* 시장 국면 판정
* 기술적 지표 계산
* Portfolio 상태 변경

---

# 2. 핵심 설계 원칙

## 2.1 Execution Simulator는 Fill을 생성한다

Execution Simulator의 최종 결과는 `Fill`이다.

```text
OrderIntent
    ↓
[Execution Simulator]
    ↓
Fill
```

Portfolio Manager는 `Fill`을 받아 포트폴리오를 변경한다.

```text
Fill
    ↓
Portfolio Manager
    ↓
Cash / Position / P&L
```

---

## 2.2 Execution Simulator는 Portfolio를 직접 변경하지 않는다

금지:

```python
simulator.execute(order)
# 내부에서 portfolio.cash 변경
```

권장:

```python
fill = simulator.execute(
    order_intent,
    market_data,
)

portfolio_manager.apply_fill(fill)
```

각 모듈의 책임은 다음과 같다.

```text
Execution Simulator:
    체결 결과 생성

Portfolio Manager:
    체결 결과 반영
```

---

# 3. 주문 흐름

```text
┌─────────────────────┐
│    OrderIntent      │
│                     │
│  Symbol             │
│  Side               │
│  Quantity           │
│  Order Type         │
└──────────┬──────────┘
           │
           ▼
┌─────────────────────┐
│ Execution Simulator │
│                     │
│ Validation          │
│ Price Model         │
│ Slippage             │
│ Fee                  │
│ Tax                  │
└──────────┬──────────┘
           │
           ▼
┌─────────────────────┐
│        Fill         │
└──────────┬──────────┘
           │
           ▼
┌─────────────────────┐
│  Portfolio Manager  │
└─────────────────────┘
```

---

# 4. OrderIntent

Execution Simulator가 받는 입력은 `OrderIntent`다.

```python
@dataclass(frozen=True)
class OrderIntent:
    order_id: str
    symbol: str
    side: Side
    quantity: Decimal
    order_type: OrderType
    created_at: datetime
```

초기 버전에서 지원하는 주문 유형:

```python
class OrderType(Enum):
    MARKET = "MARKET"
```

초기 버전에서는 Market Order만 지원한다.

---

# 5. Fill

체결 결과:

```python
@dataclass(frozen=True)
class Fill:
    fill_id: str
    order_id: str
    symbol: str
    side: Side
    quantity: Decimal
    price: Decimal
    gross_value: Decimal
    fee: Decimal
    tax: Decimal
    slippage: Decimal
    timestamp: datetime
```

---

# 6. 주문과 체결의 구분

## OrderIntent

전략이 원하는 것:

```text
005930
BUY
100주
```

## Fill

실제로 체결된 것:

```text
005930
BUY
100주
70,100원
슬리피지 포함
수수료 포함
```

따라서 다음이 가능하다.

```text
OrderIntent Quantity
    ≠
Fill Quantity
```

초기 버전에서는 부분 체결을 지원하지 않고 다음 정책을 사용한다.

```text
OrderIntent
    ↓
Full Fill
또는
Rejected
```

---

# 7. 체결 시점 규칙

일봉 백테스트에서 가장 중요한 부분이다.

초기 버전의 기본 규칙:

```text
Signal 생성
    ↓
다음 거래일 시가 체결
```

예:

```text
Day 1 Close
    ↓
Signal 생성

Day 2 Open
    ↓
Order Execution
```

이 규칙을 사용한다.

---

## 7.1 Same-Bar Execution 금지

다음 구조를 금지한다.

```text
Day 1 Close
    ↓
Signal 생성
    ↓
Day 1 Close 가격으로 즉시 체결
```

이것은 Look-ahead Bias를 발생시킬 수 있다.

---

## 7.2 기본 체결 가격

매수:

```text
execution_price =
    next_day_open
    ×
    (1 + slippage_rate)
```

매도:

```text
execution_price =
    next_day_open
    ×
    (1 - slippage_rate)
```

---

# 8. 슬리피지 모델

초기 기본값:

```text
slippage_rate = 0.0005
```

즉:

```text
0.05%
```

---

## 매수

```text
executed_price =
    market_price
    ×
    (1 + slippage)
```

예:

```text
시장 가격:
70,000원

슬리피지:
0.05%

체결 가격:
70,035원
```

---

## 매도

```text
executed_price =
    market_price
    ×
    (1 - slippage)
```

예:

```text
시장 가격:
70,000원

체결 가격:
69,965원
```

---

# 9. 거래 비용 모델

초기 기본값:

```text
fee_rate = 0.00015
tax_rate = 0.0018
slippage_rate = 0.0005
```

단, 모든 비용은 설정으로 변경 가능해야 한다.

```python
@dataclass(frozen=True)
class CostModel:
    fee_rate: Decimal
    tax_rate: Decimal
    slippage_rate: Decimal
```

---

# 10. 수수료 계산

```text
fee =
    execution_value
    ×
    fee_rate
```

```python
fee = gross_value * fee_rate
```

수수료는 매수와 매도 모두 적용한다.

---

# 11. 거래세 계산

초기 현물 주식 모델:

```text
tax =
    sell_gross_value
    ×
    tax_rate
```

매수:

```text
tax = 0
```

매도:

```text
tax > 0
```

---

# 12. 총 현금 흐름

## 매수

```text
cash_outflow =
    gross_value
    +
    fee
```

---

## 매도

```text
cash_inflow =
    gross_value
    -
    fee
    -
    tax
```

Execution Simulator는 이 값을 `Fill`에 담는다.

Portfolio Manager가 실제 현금 변경을 수행한다.

---

# 13. 체결 가격과 비용 분리

다음 두 가지를 혼동하지 않는다.

```text
시장 가격
```

```text
체결 가격
```

예:

```text
Market Price:
70,000

Slippage:
35

Execution Price:
70,035
```

그리고:

```text
Gross Value:
700,350

Fee:
105.05
```

---

# 14. Price Source

Execution Simulator는 시장 데이터에서 다음 가격을 사용한다.

```python
@dataclass(frozen=True)
class ExecutionBar:
    symbol: str
    timestamp: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
```

---

# 15. 기본 체결 규칙

## Market Buy

```text
execution_price =
    next_bar.open
    ×
    (1 + slippage)
```

---

## Market Sell

```text
execution_price =
    next_bar.open
    ×
    (1 - slippage)
```

---

# 16. 주문 유효성 검증

Execution Simulator는 다음을 검증한다.

## 수량

```text
quantity > 0
```

아니면:

```text
Rejected
```

---

## 가격

```text
market_price > 0
```

아니면:

```text
Rejected
```

---

## 데이터

다음 거래일 데이터가 없으면:

```text
Rejected
```

또는:

```text
Unfilled
```

초기 버전에서는 `Rejected`로 처리한다.

---

# 17. ExecutionResult

주문 처리 결과를 명시적으로 구분한다.

```python
class ExecutionStatus(Enum):
    FILLED = "FILLED"
    REJECTED = "REJECTED"
```

```python
@dataclass(frozen=True)
class ExecutionResult:
    status: ExecutionStatus
    order_id: str
    fill: Fill | None
    reason: str | None
```

---

# 18. Execution Simulator API

```python
class ExecutionSimulator:

    def execute(
        self,
        order: OrderIntent,
        bar: ExecutionBar,
    ) -> ExecutionResult:
        ...
```

예:

```python
result = simulator.execute(
    order=order_intent,
    bar=next_day_bar,
)
```

성공:

```python
if result.status == ExecutionStatus.FILLED:
    portfolio_manager.apply_fill(result.fill)
```

실패:

```python
if result.status == ExecutionStatus.REJECTED:
    logger.warning(result.reason)
```

---

# 19. 전체 백테스트 흐름

```text
Day 1
─────

Market Data
    ↓
Strategy
    ↓
OrderIntent
    ↓
Pending Order


Day 2
─────

Next Day Open
    ↓
Execution Simulator
    ↓
Fill
    ↓
Portfolio Manager
    ↓
Portfolio State Update
```

---

# 20. 주문 지연

OrderIntent가 생성된 당일에는 체결하지 않는다.

```text
Signal Date:
2024-01-10

Execution Date:
2024-01-11
```

주문 객체에는 다음 정보가 있어야 한다.

```python
@dataclass(frozen=True)
class OrderIntent:
    created_at: datetime
    eligible_execution_at: datetime
```

---

# 21. Look-ahead Bias 방지

다음 데이터를 사용하여 생성한 신호:

```text
2024-01-10 Close
```

체결 가능 시점:

```text
2024-01-11 Open
```

금지:

```text
2024-01-10 Close
```

에서 생성한 신호로:

```text
2024-01-10 Close
```

에 체결.

---

# 22. Gap 처리

다음 날 시가가 전일 종가와 크게 차이날 수 있다.

예:

```text
Signal:
100원

Next Open:
90원
```

매수 체결:

```text
90원
```

예:

```text
Signal:
100원

Next Open:
110원
```

매수 체결:

```text
110원
```

Execution Simulator는 가격을 임의로 보정하지 않는다.

---

# 23. Stop Order는 별도 모델

초기 버전에서는 다음을 Execution Simulator에 넣지 않는다.

```text
Stop Loss
Take Profit
Trailing Stop
```

이들은 Exit Engine이 생성한 OrderIntent로 취급한다.

```text
Exit Engine
    ↓
SELL OrderIntent
    ↓
Execution Simulator
```

이 구조가 중요하다.

Execution Simulator가:

```python
if price < stop_loss:
    sell()
```

를 수행하면 전략과 실행 로직이 다시 결합된다.

---

# 24. 동일 날짜 다중 주문

초기 버전에서는 다음 정책을 사용한다.

```text
한 종목
하루
최대 1개 주문
```

예:

```text
BUY
SELL
```

같은 종목에 같은 날짜에 두 개의 주문이 생성되면:

```text
REJECT
```

또는 명시적 순서가 필요하다.

초기에는 단순하게:

```text
1 symbol × 1 execution date
    = 최대 1개 OrderIntent
```

를 사용한다.

---

# 25. 주문 중복 방지

동일한 `order_id`는 한 번만 처리한다.

```text
order_id:
abc123

첫 번째:
FILLED

두 번째:
REJECTED
```

사유:

```text
DUPLICATE_ORDER
```

---

# 26. 체결 기록

모든 Execution Result를 기록한다.

```python
@dataclass(frozen=True)
class ExecutionRecord:
    order_id: str
    symbol: str
    side: Side
    requested_quantity: Decimal
    filled_quantity: Decimal
    market_price: Decimal
    execution_price: Decimal
    slippage: Decimal
    fee: Decimal
    tax: Decimal
    status: ExecutionStatus
    timestamp: datetime
```

---

# 27. 체결 비용 검증

모든 Fill에 대해 다음을 검증한다.

## 매수

```text
execution_price >= market_price
```

슬리피지가 양수인 경우.

---

## 매도

```text
execution_price <= market_price
```

---

## 비용

```text
fee >= 0
tax >= 0
```

---

# 28. 결정론적 실행

같은 입력은 항상 같은 결과를 생성해야 한다.

```text
Same OrderIntent
+
Same ExecutionBar
+
Same CostModel
=
Same Fill
```

랜덤 슬리피지를 초기 버전에 사용하지 않는다.

---

# 29. 파일 구조

```text
src/
└── execution/
    ├── __init__.py
    ├── execution_simulator.py
    ├── cost_model.py
    ├── execution_models.py
    ├── execution_errors.py
    └── tests/
        ├── test_cost_model.py
        ├── test_market_execution.py
        ├── test_slippage.py
        ├── test_tax.py
        └── test_execution_invariants.py
```

---

# 30. 테스트 요구사항

## Test 1: Market Buy

```text
Market Price:
70,000

Slippage:
0.05%

Expected:
Execution Price:
70,035
```

---

## Test 2: Market Sell

```text
Market Price:
70,000

Slippage:
0.05%

Expected:
Execution Price:
69,965
```

---

## Test 3: Buy Fee

```text
Gross Value:
1,000,000

Fee:
0.015%
```

Expected:

```text
Fee:
150
```

---

## Test 4: Sell Tax

```text
Gross Value:
1,000,000

Tax:
0.18%
```

Expected:

```text
Tax:
1,800
```

---

## Test 5: Buy Total Cost

```text
Gross Value:
1,000,000
Fee:
150
```

Expected:

```text
Total Cost:
1,000,150
```

---

## Test 6: Sell Net Proceeds

```text
Gross Value:
1,000,000
Fee:
150
Tax:
1,800
```

Expected:

```text
Net Proceeds:
998,050
```

---

## Test 7: Invalid Quantity

```text
quantity = 0
```

Expected:

```text
REJECTED
```

---

## Test 8: Duplicate Order

같은 `order_id`를 두 번 실행한다.

Expected:

```text
첫 번째:
FILLED

두 번째:
REJECTED
```

---

## Test 9: Missing Market Data

다음 거래일의 가격이 없는 경우:

```text
REJECTED
```

---

## Test 10: Determinism

동일한 입력을 두 번 실행한다.

```text
result_1 == result_2
```

이어야 한다.

---

# 31. Portfolio Manager 연동 테스트

Execution Simulator 단독 테스트 외에 다음 통합 테스트를 작성한다.

```text
OrderIntent
    ↓
Execution Simulator
    ↓
Fill
    ↓
Portfolio Manager
```

검증:

```text
Initial Cash
    ↓
Buy
    ↓
Cash 감소
    ↓
Position 증가
```

그리고:

```text
Sell
    ↓
Cash 증가
    ↓
Position 감소
    ↓
Realized P&L 증가/감소
```

---

# 32. Backtest 연결 규칙

Execution Simulator는 Backtest Engine에 직접 의존하지 않는다.

권장:

```text
Backtest Engine
    ├── Strategy
    ├── Execution Simulator
    └── Portfolio Manager
```

Execution Simulator는 다음만 받는다.

```text
OrderIntent
ExecutionBar
CostModel
```

---

# 33. Live Execution과의 호환성

향후 Live Execution은 다음 인터페이스를 구현한다.

```python
class ExecutionProvider(Protocol):

    def execute(
        self,
        order: OrderIntent,
    ) -> ExecutionResult:
        ...
```

Backtest:

```text
ExecutionSimulator
```

Live:

```text
LiveExecutionAdapter
```

두 시스템 모두 결과는:

```text
ExecutionResult
    ↓
Fill
```

이어야 한다.

---

# 34. 초기 버전에서 하지 않을 것

AI Agent는 다음을 구현하지 않는다.

* 랜덤 슬리피지
* 부분 체결
* 호가창 시뮬레이션
* 유동성 모델
* 시장 충격 모델
* VWAP 실행
* TWAP 실행
* 지정가 주문
* Stop Order
* Trailing Stop
* 거래소 API
* 전략별 예외 처리
* 종목별 수동 보정

초기 모델은 단순하고 결정론적이어야 한다.

---

# 35. 구현 순서

AI Coding Agent는 다음 순서로 구현한다.

## Step 1

`OrderIntent`, `Fill`, `ExecutionResult` 타입을 확인한다.

---

## Step 2

`CostModel`을 구현한다.

---

## Step 3

매수 체결을 구현한다.

---

## Step 4

매도 체결을 구현한다.

---

## Step 5

수수료와 세금을 구현한다.

---

## Step 6

슬리피지를 구현한다.

---

## Step 7

중복 주문 방지를 구현한다.

---

## Step 8

모든 단위 테스트를 작성한다.

---

## Step 9

Portfolio Manager와 통합 테스트를 작성한다.

---

## Step 10

기존 전략 엔진과 연결하지 않는다.

전략 연결은 Backtest Engine 구현 단계에서 수행한다.

---

# 36. 완료 조건

다음 조건을 모두 만족해야 한다.

* [ ] OrderIntent를 입력받을 수 있음
* [ ] Market Buy 지원
* [ ] Market Sell 지원
* [ ] 체결 가격 계산
* [ ] 매수 슬리피지 적용
* [ ] 매도 슬리피지 적용
* [ ] 매수 수수료 계산
* [ ] 매도 수수료 계산
* [ ] 매도 거래세 계산
* [ ] Fill 생성
* [ ] ExecutionResult 생성
* [ ] 중복 주문 차단
* [ ] 잘못된 수량 차단
* [ ] 시장 데이터 누락 처리
* [ ] 결정론적 결과 보장
* [ ] Portfolio Manager 연동 테스트 통과
* [ ] 기존 전략 코드와 독립

---

# 37. 최종 구조

최종적으로 Execution Simulator는 다음처럼 단순해야 한다.

```text
OrderIntent
    │
    ▼
┌─────────────────────┐
│ Execution Simulator │
│                     │
│ Price               │
│ Slippage            │
│ Fee                 │
│ Tax                 │
└──────────┬──────────┘
           │
           ▼
          Fill
           │
           ▼
┌─────────────────────┐
│  Portfolio Manager  │
│                     │
│ Cash                │
│ Position            │
│ P&L                 │
│ Equity              │
└─────────────────────┘
```

Execution Simulator의 성공 기준은 복잡한 기능이 아니다.

```text
같은 주문
+
같은 시장 데이터
+
같은 비용 모델
=
항상 같은 체결 결과
```

이 조건을 만족하는 것이 가장 중요하다.
