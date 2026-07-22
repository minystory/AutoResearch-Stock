# 04_RISK_MANAGER.md

# Risk Manager 구현 가이드

## 1. 문서 목적

Risk Manager는 전략의 매매 신호를 생성하지 않는다.

Risk Manager의 역할은 다음과 같다.

> "이 거래를 실행해도 되는가?"
> "얼마나 투자할 수 있는가?"
> "현재 포트폴리오가 추가 위험을 감당할 수 있는가?"

를 판단하는 것이다.

---

## 2. 핵심 설계 원칙

### 2.1 Risk Manager는 전략을 알지 못한다

Risk Manager는 다음을 알면 안 된다.

* RSI
* CCI
* MACD
* 이동평균
* 진입 전략명
* 특정 종목의 매수 이유
* 특정 전략의 기대수익률

Risk Manager는 오직 다음만 사용한다.

```text
Portfolio State
Market State
Proposed Order
Risk Configuration
```

---

### 2.2 Risk Manager는 신호를 생성하지 않는다

잘못된 구조:

```text
Signal
  ↓
Risk Manager
  ├── RSI 확인
  ├── CCI 확인
  └── 매수 여부 결정
```

올바른 구조:

```text
Strategy
  ↓
Proposed Order
  ↓
Risk Manager
  ├── 주문 가능 여부
  ├── 주문 규모 제한
  ├── 포트폴리오 위험 확인
  └── 최종 승인/거부
  ↓
Execution Simulator
```

---

### 2.3 Risk Manager는 보수적으로 실패해야 한다

데이터가 불완전하거나 계산할 수 없는 경우:

```text
Risk Check 실패
        ↓
주문 거부
```

절대로:

```text
데이터 없음
    ↓
기본값 사용
    ↓
주문 허용
```

을 하지 않는다.

---

# 3. 책임 범위

Risk Manager는 다음만 책임진다.

## 3.1 주문 가능 여부

```text
Can this order be accepted?
```

---

## 3.2 주문 크기 제한

```text
How much capital may be allocated?
```

---

## 3.3 포트폴리오 집중도 제한

```text
Is this portfolio becoming too concentrated?
```

---

## 3.4 현금 및 유동성 제한

```text
Can the portfolio afford this order?
```

---

## 3.5 동시 위험 제한

```text
Are too many positions exposed to risk simultaneously?
```

---

## 3.6 신규 포지션과 기존 포지션 위험 분리

Risk Manager는 신규 주문 위험과 기존 포지션 위험을 혼동하지 않는다.

```text
New Order Risk
        ↓
Entry Risk Check

Existing Position Risk
        ↓
Portfolio Risk Check
```

---

# 4. 입력 인터페이스

Risk Manager는 명확한 입력만 받는다.

```python
@dataclass
class RiskCheckRequest:
    order: ProposedOrder
    portfolio: PortfolioSnapshot
    market: MarketSnapshot
    risk_config: RiskConfig
```

---

## 4.1 ProposedOrder

```python
@dataclass
class ProposedOrder:
    symbol: str
    side: OrderSide
    quantity: Decimal
    estimated_price: Decimal
    order_type: OrderType
    signal_id: str
    strategy_id: str
    timestamp: datetime
```

Risk Manager는 `signal_id`, `strategy_id`를 기록용으로만 사용한다.

전략 내부 로직을 해석하지 않는다.

---

## 4.2 PortfolioSnapshot

```python
@dataclass
class PortfolioSnapshot:
    equity: Decimal
    cash: Decimal
    invested_value: Decimal
    positions: list[PositionSnapshot]
    open_orders: list[OrderSnapshot]
    daily_pnl: Decimal
    total_pnl: Decimal
```

---

## 4.3 MarketSnapshot

```python
@dataclass
class MarketSnapshot:
    symbol: str
    last_price: Decimal
    daily_volume: Decimal
    average_volume: Decimal
    volatility: Optional[Decimal]
    market_status: MarketStatus
```

---

# 5. 출력 인터페이스

Risk Manager는 단순한 `True/False`를 반환하지 않는다.

```python
@dataclass
class RiskDecision:
    approved: bool
    approved_quantity: Decimal
    original_quantity: Decimal
    decision: RiskDecisionType
    reasons: list[RiskReason]
    risk_metrics: RiskMetrics
    timestamp: datetime
```

---

## 5.1 Decision Type

```python
class RiskDecisionType(Enum):
    APPROVE = "APPROVE"
    REDUCE = "REDUCE"
    REJECT = "REJECT"
```

---

## 5.2 예시

### 승인

```text
APPROVE
Requested: 100 shares
Approved: 100 shares
Reason:
- Cash sufficient
- Position limit satisfied
- Concentration limit satisfied
```

---

### 축소

```text
REDUCE
Requested: 100 shares
Approved: 40 shares
Reason:
- Maximum position allocation exceeded
```

---

### 거부

```text
REJECT
Requested: 100 shares
Approved: 0 shares
Reason:
- Daily loss limit reached
```

---

# 6. Risk Check Pipeline

Risk Manager는 반드시 동일한 순서로 검사한다.

```text
1. Input Validation
        ↓
2. Market Status Check
        ↓
3. Cash / Buying Power Check
        ↓
4. Position Limit Check
        ↓
5. Portfolio Concentration Check
        ↓
6. Sector / Group Exposure Check
        ↓
7. Daily Risk Limit Check
        ↓
8. Order Size Calculation
        ↓
9. Final Decision
```

---

# 7. 1단계: Input Validation

검사 항목:

```python
if order.quantity <= 0:
    REJECT

if order.estimated_price <= 0:
    REJECT

if portfolio.equity <= 0:
    REJECT

if portfolio.cash < 0:
    REJECT
```

---

## 필수 검증

```text
symbol 존재
quantity > 0
price > 0
equity > 0
timestamp 존재
market status 정상
```

---

# 8. 2단계: Market Status Check

다음 상황에서는 신규 주문을 거부한다.

```text
MARKET_CLOSED
TRADING_HALTED
PRICE_UNAVAILABLE
STALE_DATA
INVALID_MARKET_DATA
```

---

## Stale Data

시장 데이터가 오래된 경우:

```python
if now - market.timestamp > max_data_age:
    REJECT
```

초기 버전에서는 단순하게 한다.

```text
데이터 신선도 문제
    ↓
주문 거부
```

추정 가격으로 주문을 허용하지 않는다.

---

# 9. 3단계: Cash / Buying Power Check

매수 주문의 기본 계산:

```text
Order Value
= Quantity × Estimated Price
```

거래 비용 포함:

```text
Required Cash
= Order Value + Estimated Fees
```

---

## 현금 부족

```text
Required Cash > Available Cash
        ↓
주문 수량 축소
```

예:

```text
Requested: 1,000,000 KRW
Available: 700,000 KRW

→ 700,000 KRW 이하로 축소
```

단, 최소 주문 금액 미만이면:

```text
REJECT
```

---

# 10. 4단계: Position Limit

종목별 최대 투자 비중을 제한한다.

```text
Position Value / Portfolio Equity
```

예:

```text
Portfolio Equity: 10,000,000
Max Position: 20%

Maximum Position Value = 2,000,000
```

현재 보유:

```text
1,500,000
```

신규 주문 가능:

```text
500,000
```

따라서:

```text
Requested: 1,000,000
Approved: 500,000
```

---

# 11. 기본 Risk Configuration

초기 버전은 설정을 단순하게 유지한다.

```python
@dataclass
class RiskConfig:
    max_position_pct: Decimal = Decimal("0.20")
    max_total_invested_pct: Decimal = Decimal("0.95")
    min_cash_pct: Decimal = Decimal("0.05")
    max_positions: int = 10
    max_daily_loss_pct: Decimal = Decimal("0.03")
    max_order_pct: Decimal = Decimal("0.10")
```

---

## 중요한 원칙

초기 버전에서 다음을 추가하지 않는다.

```text
동적 변동성 기반 포지션 사이징
ATR 기반 위험 계산
Kelly Criterion
VaR
CVaR
Monte Carlo Risk
상관계수 기반 동적 배분
```

이 기능들은 기본 Risk Manager가 안정화된 후 별도 실험한다.

---

# 12. 5단계: Portfolio Concentration

종목별 집중도를 제한한다.

```text
Symbol Exposure
= Position Market Value / Equity
```

예:

```text
Equity: 10M

삼성전자: 3M
SK하이닉스: 2M
현금: 5M
```

설정:

```text
max_position_pct = 20%
```

결과:

```text
삼성전자 30%
→ 초과

SK하이닉스 20%
→ 한도 도달
```

---

# 13. 6단계: Total Investment Limit

전체 투자금액을 제한한다.

```text
Total Invested Value / Equity
```

예:

```text
Equity: 10M
Invested: 8.5M
Max Invested: 95%
```

추가 매수 가능:

```text
1.0M
```

---

## 현금 버퍼

항상 최소 현금을 유지한다.

```text
Minimum Cash
= Equity × min_cash_pct
```

예:

```text
Equity: 10M
min_cash_pct: 5%

Minimum Cash: 500K
```

---

# 14. 7단계: Maximum Position Count

신규 종목 진입 시:

```python
if symbol not in current_positions:
    if position_count >= max_positions:
        REJECT
```

기존 포지션 추가 매수는:

```text
Position Count 증가 없음
```

이므로 별도 처리한다.

---

# 15. 8단계: Daily Loss Limit

일일 손실 제한을 둔다.

```text
Daily Loss
= Current Equity - Start-of-Day Equity
```

예:

```text
Start Equity: 10M
Current Equity: 9.6M

Daily Loss: -4%
```

설정:

```text
max_daily_loss_pct = 3%
```

결과:

```text
신규 매수 금지
```

---

## 중요

Daily Loss Limit은 기존 포지션 청산을 막지 않는다.

```text
신규 매수       ❌
기존 포지션 매도 ✅
위험 축소        ✅
```

---

# 16. Order Sizing

Risk Manager는 요청 주문을 그대로 승인하지 않을 수 있다.

최종 승인 수량:

```text
Approved Quantity
=
min(
    Requested Quantity,
    Cash Limit,
    Position Limit,
    Portfolio Limit,
    Order Limit
)
```

---

## Order Limit

단일 주문이 전체 자산의 일정 비율을 넘지 않도록 한다.

```text
Max Order Value
= Equity × max_order_pct
```

예:

```text
Equity: 10M
max_order_pct: 10%

Max Order: 1M
```

요청:

```text
2M
```

결과:

```text
Approved: 1M
```

---

# 17. Risk Check 우선순위

Risk Manager는 다음 우선순위를 따른다.

```text
Hard Reject
    ↓
Hard Limit
    ↓
Order Reduction
    ↓
Approve
```

---

## Hard Reject

```text
Invalid Input
Market Halt
Stale Price
No Equity
Daily Loss Limit
```

---

## Order Reduction

```text
Cash Limit
Position Limit
Order Size Limit
Total Investment Limit
```

---

# 18. Risk Reason은 반드시 기록한다

나중에 백테스트 분석을 위해 모든 결정은 설명 가능해야 한다.

```python
@dataclass
class RiskReason:
    code: str
    message: str
    severity: str
    value: Optional[Decimal]
    limit: Optional[Decimal]
```

예:

```text
POSITION_LIMIT_EXCEEDED
Current: 1,500,000
Requested: 1,000,000
Maximum: 2,000,000
Approved: 500,000
```

---

# 19. Risk Manager는 포지션 청산을 결정하지 않는다

잘못된 구조:

```text
Risk Manager
    ↓
"이 종목은 위험하다"
    ↓
SELL
```

Risk Manager가 해야 하는 것:

```text
신규 매수 거부
매수 수량 축소
```

기존 포지션의 매도는:

```text
Strategy Exit
또는
Emergency Risk Rule
```

로 분리한다.

---

# 20. Emergency Risk Rule

단, 시스템 전체 보호를 위한 비상 규칙은 허용한다.

예:

```text
Portfolio Drawdown > 15%
        ↓
신규 매수 중지
```

또는:

```text
Broker / Exchange 오류
        ↓
신규 주문 중지
```

초기 버전에서는 다음만 구현한다.

```text
Daily Loss Limit
Maximum Drawdown Lock
Market Halt Protection
```

---

# 21. Risk Manager 핵심 API

```python
class RiskManager:

    def evaluate(
        self,
        request: RiskCheckRequest
    ) -> RiskDecision:
        ...
```

내부 구조:

```python
class RiskManager:

    def evaluate(self, request):

        self._validate_input(request)

        self._check_market(request)

        self._check_daily_loss(request)

        limits = self._calculate_limits(request)

        approved_qty = self._calculate_approved_quantity(
            request,
            limits
        )

        return self._build_decision(
            request,
            approved_qty,
            limits
        )
```

---

# 22. 순수 함수 우선

위험 계산은 가능한 한 순수 함수로 작성한다.

```python
def calculate_position_limit(
    equity: Decimal,
    current_value: Decimal,
    max_position_pct: Decimal
) -> Decimal:
    max_value = equity * max_position_pct
    return max(Decimal("0"), max_value - current_value)
```

이 함수는:

```text
DB 접근 ❌
API 호출 ❌
전역 상태 ❌
```

를 하지 않는다.

---

# 23. 테스트 필수 항목

## 23.1 현금 부족

```text
Cash = 100,000
Order = 500,000
```

기대 결과:

```text
REDUCE
```

---

## 23.2 포지션 한도 초과

```text
Equity = 10M
Current Position = 1.9M
Max = 20%
Order = 500K
```

기대:

```text
Approved = 100K
```

---

## 23.3 최대 포지션 수 초과

```text
Current Positions = 10
New Symbol
```

기대:

```text
REJECT
```

---

## 23.4 일일 손실 제한

```text
Start Equity = 10M
Current Equity = 9.6M
Limit = 3%
```

기대:

```text
신규 매수 REJECT
```

---

## 23.5 기존 포지션 매도

```text
Daily Loss Limit 도달
SELL 요청
```

기대:

```text
APPROVE
```

---

## 23.6 Stale Data

```text
Price Timestamp > Max Data Age
```

기대:

```text
REJECT
```

---

# 24. 금지 사항

Risk Manager에 다음을 넣지 않는다.

```text
❌ CCI
❌ RSI
❌ MACD
❌ Regime 판단
❌ 진입 신호 생성
❌ 매수 타이밍 판단
❌ 종목 추천
❌ ML 예측
❌ 백테스트 로직
❌ 전략별 예외 처리
```

Risk Manager는 전략을 평가하지 않는다.

---

# 25. 구현 순서

## Step 1

도메인 모델 정의:

```text
RiskCheckRequest
RiskDecision
RiskReason
RiskMetrics
RiskConfig
```

---

## Step 2

순수 계산 함수 구현:

```text
calculate_position_limit()
calculate_cash_limit()
calculate_order_limit()
calculate_total_investment_limit()
```

---

## Step 3

Hard Reject 구현:

```text
Invalid Input
Market Halt
Stale Data
Daily Loss Limit
```

---

## Step 4

Order Reduction 구현:

```text
Cash
Position
Order
Portfolio
```

---

## Step 5

RiskDecision 생성

모든 결정에:

```text
approved
approved_quantity
decision
reasons
metrics
```

를 포함한다.

---

## Step 6

단위 테스트

최소:

```text
20개 이상의 Risk Unit Test
```

를 작성한다.

---

# 26. 완료 조건

Risk Manager는 다음을 만족해야 한다.

```text
[ ] 전략 지표에 의존하지 않음
[ ] 전략 코드를 import하지 않음
[ ] 주문 승인/축소/거부 가능
[ ] 현금 한도 작동
[ ] 종목별 포지션 한도 작동
[ ] 전체 투자 한도 작동
[ ] 최대 포지션 수 작동
[ ] 일일 손실 제한 작동
[ ] Stale Data 차단
[ ] 모든 결정에 이유 기록
[ ] 순수 계산 함수 테스트 완료
[ ] 최소 20개 단위 테스트 통과
```

---

# 27. 최종 아키텍처

```text
┌──────────────────────────┐
│       Strategy            │
│  "I want to buy 100"     │
└────────────┬─────────────┘
             │
             ▼
┌──────────────────────────┐
│      Risk Manager         │
│                          │
│  Cash Check              │
│  Position Limit          │
│  Portfolio Limit         │
│  Daily Loss Limit        │
│  Order Size Limit        │
└────────────┬─────────────┘
             │
       APPROVE / REDUCE
             │
             ▼
┌──────────────────────────┐
│   Execution Simulator     │
│                          │
│  Fill                    │
│  Slippage                │
│  Commission              │
│  Tax                     │
│  Cash Update             │
│  Position Update         │
└──────────────────────────┘
```

---

# 핵심 원칙

Risk Manager의 가장 중요한 원칙은 이것이다.

> Risk Manager는 수익을 만들지 않는다.
> Risk Manager는 전략이 만든 위험이 계좌를 파괴하지 못하도록 제한한다.

그리고 초기 구현에서는 **단순한 고정 한도**가 가장 중요하다.

```text
전략이 복잡해질수록
Risk Manager는 단순해야 한다.
```

복잡한 위험 모델은 기본 엔진이 안정화된 이후 별도의 실험 대상으로 추가한다.
