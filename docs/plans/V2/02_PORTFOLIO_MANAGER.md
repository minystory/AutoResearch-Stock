# 02_PORTFOLIO_MANAGER.md

# Portfolio Manager 구현 가이드

## 문서 상태

- 상태: Implementation Specification
- 대상: AI Coding Agent
- 우선순위: Core
- 의존성:
  - 01_DATA_MODEL_AND_COMMON_TYPES.md
- 후속 의존성:
  - Risk Manager
  - Strategy Engine
  - Execution Engine
  - Backtest Engine

---

# 1. 목적

Portfolio Manager는 현재 투자 자산의 상태를 관리한다.

Portfolio Manager의 책임은 다음과 같다.

1. 전체 자산 상태 관리
2. 현금 잔고 관리
3. 보유 포지션 관리
4. 포지션별 평균 매입가 계산
5. 포지션 평가금액 계산
6. 전체 Equity 계산
7. 실현 손익(Realized P&L) 계산
8. 미실현 손익(Unrealized P&L) 계산
9. 거래 가능 현금 계산
10. 포지션 수량 및 비중 조회
11. 포트폴리오 스냅샷 생성
12. 거래 이벤트 반영

Portfolio Manager는 다음을 수행하지 않는다.

- 매수 신호 생성
- 매도 신호 생성
- 기술적 지표 계산
- 시장 국면 판정
- 종목 선정
- 손절가 결정
- 익절가 결정
- 주문 전송
- 거래소 API 호출
- 전략 파라미터 최적화

---

# 2. 핵심 설계 원칙

## 2.1 Portfolio Manager는 전략을 모른다

금지:

```python
if rsi < 30:
    buy()
	
금지:

if regime == "BULLISH":
    increase_position()

Portfolio Manager는 오직 다음만 처리한다.

외부에서 받은 OrderIntent
        ↓
자금 및 포지션 상태 검증
        ↓
거래 가능 여부 판단
        ↓
포트폴리오 상태 변경
2.2 Portfolio Manager는 주문을 실행하지 않는다

Portfolio Manager:

OrderIntent
    ↓
Portfolio validation
    ↓
Accepted / Rejected

Execution Engine:

Accepted OrderIntent
    ↓
Exchange API
    ↓
Order Result

Portfolio Manager는 주문을 거래소에 보내지 않는다.

2.3 단일 진실 공급원

Portfolio 상태는 하나의 Portfolio Manager가 관리한다.

다음과 같은 중복 상태를 금지한다.

Strategy 내부 cash
Trader 내부 cash
Backtest 내부 cash
Portfolio Manager 내부 cash

금지.

PortfolioManager
    └── cash

현금 상태는 Portfolio Manager만 소유한다.

3. 전체 구조
┌─────────────────────────┐
│      Strategy Engine    │
│                         │
│   Signal / OrderIntent  │
└────────────┬────────────┘
             │
             ▼
┌─────────────────────────┐
│    Portfolio Manager    │
│                         │
│  Cash                   │
│  Positions              │
│  Equity                 │
│  P&L                    │
│  Exposure               │
└────────────┬────────────┘
             │
             ▼
┌─────────────────────────┐
│     Risk Manager        │
│                         │
│  Position Size          │
│  Risk Limit             │
│  Portfolio Limit        │
└────────────┬────────────┘
             │
             ▼
┌─────────────────────────┐
│    Execution Engine     │
└─────────────────────────┘
4. Portfolio 상태 모델

Portfolio는 다음 상태를 가진다.

Portfolio
├── cash
├── positions
├── realized_pnl
├── fees_paid
├── taxes_paid
├── total_equity
├── peak_equity
├── current_drawdown
└── timestamp
5. Money 타입

금액을 일반적인 float로 처리하지 않는다.

금지
cash: float
권장
cash: Decimal

금융 계산에서는 가능한 한 Decimal을 사용한다.

from decimal import Decimal
5.1 금액 계산 규칙
cash = Decimal("10000000")
price = Decimal("70000")
quantity = Decimal("10")

value = price * quantity

금지:

cash = 10000000.0
price = 70000.0
6. Position 모델
@dataclass
class Position:
    symbol: str
    quantity: Decimal
    average_entry_price: Decimal
    current_price: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    entry_timestamp: datetime
    updated_at: datetime
7. Position의 핵심 규칙
7.1 수량
quantity > 0

현물 Long-only 시스템에서는 음수 수량을 허용하지 않는다.

if quantity < 0:
    raise InvalidPositionError
7.2 평균 매입가

추가 매수 시:

new_average_price =
    (
        old_quantity × old_average_price
        +
        new_quantity × new_price
    )
    /
    total_quantity

예시:

기존:
10주 × 100원 = 1,000원

추가:
10주 × 120원 = 1,200원

총:
20주
총 원가: 2,200원

평균 매입가:
110원
8. Position 추가 매수
def add_position(
    symbol: str,
    quantity: Decimal,
    price: Decimal,
    timestamp: datetime,
) -> None:
    ...

처리:

기존 포지션 없음
        ↓
새 Position 생성

또는:

기존 Position 있음
        ↓
수량 합산
        ↓
평균 매입가 재계산
8.1 평균 매입가 계산
total_cost = (
    old_quantity * old_average_price
    + new_quantity * new_price
)

new_quantity = old_quantity + new_quantity

new_average_price = (
    total_cost / new_quantity
)
9. Position 매도
def reduce_position(
    symbol: str,
    quantity: Decimal,
    price: Decimal,
    fee: Decimal,
    tax: Decimal,
    timestamp: datetime,
) -> TradeResult:
    ...
9.1 매도 검증

매도 수량이 보유 수량보다 많으면 거부한다.

requested_quantity > position.quantity
        ↓
REJECT

금지:

보유 10주
매도 15주
→ 자동으로 10주만 매도

이런 자동 보정은 버그를 숨긴다.

10. Realized P&L

실현 손익은 매도 시점에 계산한다.

gross_proceeds
    = sell_price × quantity

cost_basis
    = average_entry_price × quantity

realized_pnl
    = gross_proceeds
    - cost_basis
    - fee
    - tax

예시:

매입:
100원 × 10주

매도:
120원 × 10주

총 매도금액:
1,200원

매입원가:
1,000원

비용:
10원

실현손익:
190원
11. Unrealized P&L

미실현 손익은 현재 가격 기준으로 계산한다.

unrealized_pnl =
    (
        current_price
        - average_entry_price
    )
    × quantity

비용까지 반영하는 경우:

net_unrealized_pnl =
    gross_unrealized_pnl
    - estimated_exit_cost

초기 구현에서는 다음을 명확히 구분한다.

Gross Unrealized P&L
Net Unrealized P&L
12. Cash 관리

현금은 거래 이벤트에 따라 변경된다.

매수
cash
    -= buy_value
    + fee
매도
cash
    += sell_value
    - fee
    - tax
13. Cash 불변식

Portfolio Manager는 항상 다음 조건을 만족해야 한다.

cash >= 0

현금이 음수가 되는 거래는 거부한다.

if required_cash > cash:
    raise InsufficientCashError
14. Equity 계산

전체 Equity:

equity =
    cash
    +
    sum(position_market_value)

포지션 시장가치:

position_market_value =
    quantity × current_price
중요

Equity는 다음과 같이 계산하지 않는다.

equity = initial_cash + cumulative_profit

이 방식은 현금 흐름과 포지션 가치를 혼동할 수 있다.

정확한 계산:

Equity
=
현금
+
현재 보유 포지션의 시장 가치
15. Portfolio P&L
Realized P&L

이미 매도한 거래의 손익.

Realized P&L
=
누적 매도 손익
Unrealized P&L

현재 보유 포지션의 평가손익.

Unrealized P&L
=
현재 포지션 평가손익
Total P&L
Total P&L
=
Realized P&L
+
Unrealized P&L

단, 초기 자본 기준 Equity 변화와 반드시 검증한다.

Equity
-
Initial Capital
=
Total P&L

거래 비용이 이미 반영된 경우 위 관계가 성립해야 한다.

16. Portfolio Snapshot

시점별 Portfolio 상태를 저장한다.

@dataclass
class PortfolioSnapshot:
    timestamp: datetime
    cash: Decimal
    equity: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    total_exposure: Decimal
    position_count: int
    peak_equity: Decimal
    drawdown: Decimal
17. Exposure

전체 투자금액:

gross_exposure =
    sum(
        position.quantity
        × position.current_price
    )

투자 비중:

exposure_ratio =
    gross_exposure / equity

현물 Long-only 시스템에서는:

0.0 <= exposure_ratio <= 1.0
18. Position Weight

개별 종목 비중:

position_weight =
    position_market_value
    / total_equity

예:

전체 Equity: 10,000,000원
삼성전자: 2,000,000원

비중:
20%
19. Portfolio Manager API
class PortfolioManager:

    def get_cash(self) -> Decimal:
        ...

    def get_equity(self) -> Decimal:
        ...

    def get_position(
        self,
        symbol: str,
    ) -> Position | None:
        ...

    def get_positions(
        self,
    ) -> list[Position]:
        ...

    def get_position_count(self) -> int:
        ...

    def get_total_exposure(
        self,
        prices: dict[str, Decimal],
    ) -> Decimal:
        ...

    def get_position_weight(
        self,
        symbol: str,
        prices: dict[str, Decimal],
    ) -> Decimal:
        ...

    def apply_buy(
        self,
        fill: Fill,
    ) -> TradeResult:
        ...

    def apply_sell(
        self,
        fill: Fill,
    ) -> TradeResult:
        ...

    def mark_to_market(
        self,
        prices: dict[str, Decimal],
        timestamp: datetime,
    ) -> PortfolioSnapshot:
        ...

    def snapshot(
        self,
    ) -> PortfolioSnapshot:
        ...
20. Fill 모델

Portfolio Manager는 Order가 아니라 Fill을 반영한다.

@dataclass
class Fill:
    order_id: str
    symbol: str
    side: Side
    quantity: Decimal
    price: Decimal
    fee: Decimal
    tax: Decimal
    timestamp: datetime
21. Order와 Fill을 구분
Order
원하는 거래
BUY 005930
Quantity: 10
Fill
실제로 체결된 거래
BUY 005930
Quantity: 10
Price: 70,000
Fee: 105

Portfolio Manager는 Fill을 기반으로 상태를 변경한다.

22. OrderIntent와 Portfolio Manager

전략이 생성:

OrderIntent

예:

OrderIntent(
    symbol="005930",
    side=BUY,
    target_weight=0.10,
)

Portfolio Manager는:

현재 Portfolio
    +
OrderIntent
    ↓
거래 가능 여부
    ↓
Position Sizing 결과

다만 초기 버전에서는 Position Sizing을 별도의 Risk Manager로 분리하는 것을 권장한다.

23. 권장 흐름
Signal
    ↓
OrderIntent
    ↓
Risk Manager
    ↓
SizedOrderIntent
    ↓
Portfolio Manager
    ↓
Validation
    ↓
Execution Engine
    ↓
Fill
    ↓
Portfolio Manager
    ↓
State Update
24. Portfolio Manager의 상태 변경 원칙

Portfolio 상태는 Fill이 발생했을 때만 변경한다.

금지
BUY signal 발생
    ↓
Portfolio cash 감소

아직 체결되지 않았으므로 잘못된 처리다.

올바른 처리
BUY signal
    ↓
Order
    ↓
Fill
    ↓
Cash 감소
    ↓
Position 증가
25. Backtest에서의 처리

Backtest는 Execution Simulator가 Fill을 생성한다.

Signal
    ↓
OrderIntent
    ↓
Execution Simulator
    ↓
Simulated Fill
    ↓
Portfolio Manager

Portfolio Manager는 실제 거래인지 백테스트인지 알지 못해야 한다.

PortfolioManager
    ↓
Fill

이 구조는 매우 중요하다.

26. Live Trading에서의 처리
Signal
    ↓
OrderIntent
    ↓
Risk Manager
    ↓
Exchange API
    ↓
Actual Fill
    ↓
Portfolio Manager

Backtest와 Live의 차이는 Fill을 생성하는 부분뿐이다.

27. State Invariants

모든 테스트에서 다음 조건을 검증한다.

현금
cash >= 0
포지션
quantity >= 0
Equity
equity
=
cash
+
market_value
Position Value
position_value
=
quantity × current_price
P&L
equity
-
initial_capital
=
realized_pnl
+
unrealized_pnl

거래 비용이 모두 반영되어야 한다.

28. 반드시 작성할 테스트
Test 1: 최초 매수
Initial Cash: 1,000,000
Buy:
10 × 10,000

Expected:
Cash: 900,000 - fee
Position: 10
Average Price: 10,000
Test 2: 추가 매수
Buy:
10 × 10,000

Buy:
10 × 12,000

Expected:
Quantity: 20
Average Price: 11,000
Test 3: 부분 매도
Position:
20 shares
Average Price:
11,000

Sell:
10 shares
Price:
12,000

Expected:
Remaining:
10 shares

Realized P&L:
+10,000
before costs
Test 4: 전량 매도
Position:
10 shares

Sell:
10 shares

Expected:
Position does not exist

또는:

Position quantity = 0

프로젝트 전체에서 하나의 정책을 선택한다.

권장:

quantity == 0
    ↓
Position 제거
Test 5: 현금 부족
Cash:
100,000

Buy:
200,000

Expected:

Rejected

Portfolio 상태는 변경되지 않는다.

Test 6: 과도한 매도
Position:
10 shares

Sell:
20 shares

Expected:

Rejected

자동으로 10주만 매도하지 않는다.

Test 7: Equity Mark-to-Market
Cash:
500,000

Position:
10 × 50,000

Equity:
1,000,000

가격이 60,000으로 상승:

Equity:
1,100,000
Test 8: 거래 비용

매수와 매도에 각각 비용을 적용하고:

Equity
=
Cash
+
Position Value

이 성립하는지 확인한다.

29. 파일 구조

권장 구조:

src/
└── portfolio/
    ├── __init__.py
    ├── portfolio_manager.py
    ├── position.py
    ├── portfolio_snapshot.py
    ├── portfolio_errors.py
    └── tests/
        ├── test_position.py
        ├── test_portfolio_manager.py
        └── test_portfolio_invariants.py
30. 책임 분리
Portfolio Manager
현금
포지션
평균 매입가
실현 손익
미실현 손익
Equity
Exposure
Risk Manager
종목당 최대 비중
전체 최대 투자 비중
최대 보유 종목 수
거래당 리스크
포지션 크기
Strategy Engine
진입 신호
청산 신호
Execution Engine
주문 전송
체결 확인
체결 가격
체결 수량
31. AI Coding Agent 작업 순서

AI Agent는 다음 순서로 구현한다.

Step 1

기존 코드에서 Portfolio 관련 구현을 검색한다.

단, 기존 전략 로직을 재사용하지 않는다.

검색 대상:
- cash
- equity
- position
- portfolio
- realized_pnl
- unrealized_pnl
Step 2

새로운 src/portfolio/ 패키지를 생성한다.

Step 3

Position부터 구현한다.

Step 4

Position 단위 테스트를 작성한다.

Step 5

PortfolioManager를 구현한다.

Step 6

현금 및 Equity 불변식 테스트를 작성한다.

Step 7

모든 테스트를 실행한다.

Step 8

기존 전략 코드를 연결하지 않는다.

Portfolio Manager 단독으로 테스트를 완료해야 한다.

32. 금지사항

AI Agent는 다음을 하지 않는다.

기존 전략 코드 복사
기존 Portfolio 구현을 부분적으로 수정하여 재사용
Strategy 로직 추가
Regime 로직 추가
Indicator 계산 추가
자동 포지션 사이징 추가
자동 손절 추가
거래소 API 호출
float 기반 금융 계산
테스트 없이 다음 모듈로 이동
33. 완료 조건

Portfolio Manager는 다음 조건을 모두 만족해야 한다.

 최초 매수 가능
 추가 매수 가능
 평균 매입가 정확
 부분 매도 가능
 전량 매도 가능
 과도한 매도 거부
 현금 부족 거래 거부
 Realized P&L 계산
 Unrealized P&L 계산
 Equity 계산
 Exposure 계산
 Position Weight 계산
 거래 비용 반영
 Portfolio Snapshot 생성
 모든 불변식 테스트 통과
 기존 전략 코드와 독립
 Backtest Fill과 Live Fill 모두 수용 가능한 구조
34. 최종 구현 목표

Portfolio Manager는 다음처럼 단순해야 한다.

Fill
  ↓
Portfolio Manager
  ↓
Portfolio State

그리고:

Portfolio State
=
Cash
+
Positions
+
P&L
+
Equity

이 모듈은 똑똑할 필요가 없다.

오히려 다음과 같은 구조가 가장 좋다.

Strategy:
    판단

Risk:
    제한

Portfolio:
    기록 및 계산

Execution:
    실행

각 모듈이 자기 역할만 수행해야 한다.


---

## 다음 순서

다음은 **`03_DATA_COLLECTOR.md`**가 아니라, 저는 **`03_EXECUTION_SIMULATOR.md`**를 먼저 만드는 것을 권장합니다.

이유는 Portfolio Manager가 실제로 검증되려면:

```text
OrderIntent
    ↓
Execution Simulator
    ↓
Fill
    ↓
Portfolio Manager

라는 완전한 거래 흐름이 먼저 필요하기 때문입니다.

그 후에 실제 데이터 수집기와 전략을 붙이는 편이 안전합니다.

권장 순서는:

01_DATA_MODEL
      ↓
02_PORTFOLIO_MANAGER
      ↓
03_EXECUTION_SIMULATOR
      ↓
04_RISK_MANAGER
      ↓
05_FEATURE_ENGINE
      ↓
06_REGIME_ENGINE
      ↓
07_ENTRY_ENGINE
      ↓
08_EXIT_ENGINE
      ↓
09_BACKTEST_ENGINE
      ↓
10_LIVE_EXECUTION