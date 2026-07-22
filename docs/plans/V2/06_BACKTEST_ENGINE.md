
# 06_BACKTEST_ENGINE.md

# Backtest Engine Specification

## 문서 상태

- Version: 1.0
- Status: Implementation Specification
- 목적: 과거 시장 데이터를 이용한 결정론적 백테스트 실행 엔진 정의
- 대상: AI Coding Agent
- 의존성:
  - `01_DATA_MODEL.md`
  - `02_PORTFOLIO_MANAGER.md`
  - `03_EXECUTION_SIMULATOR.md`
  - `04_RISK_MANAGER.md`
  - `05_STRATEGY_ENGINE.md`

---

# 1. 목적

Backtest Engine은 과거 시장 데이터를 시간 순서대로 재생하여 다음 모듈을 연결한다.

```text
Historical Market Data
        │
        ▼
┌───────────────────┐
│ Strategy Engine   │
└─────────┬─────────┘
          │ Signal
          ▼
┌───────────────────┐
│ Risk Manager      │
└─────────┬─────────┘
          │ Decision
          ▼
┌───────────────────┐
│ Portfolio Manager  │
└─────────┬─────────┘
          │ Target Position
          ▼
┌───────────────────┐
│ Execution Simulator│
└─────────┬─────────┘
          │ Fill
          ▼
┌───────────────────┐
│ Portfolio State    │
└───────────────────┘

Backtest Engine은 다음 질문에 답한다.

동일한 과거 데이터를 동일한 규칙으로 재생했을 때 시스템은 어떤 거래를 생성하고 어떤 결과를 얻었는가?

2. 핵심 설계 원칙
2.1 Backtest Engine은 전략을 구현하지 않는다

잘못된 구조:

if rsi < 30:
    buy()

if profit > 5:
    sell()

이러한 전략 판단은 Strategy Engine의 책임이다.

올바른 구조:

Backtest Engine
    │
    ├── Market Data 제공
    ├── 시간 흐름 관리
    ├── 모듈 호출 순서 관리
    └── 결과 기록
2.2 Backtest Engine은 모듈 오케스트레이터다
Backtest Engine
│
├── Data Feed
├── Clock
├── Strategy Engine
├── Risk Manager
├── Portfolio Manager
├── Execution Simulator
└── Result Recorder

각 모듈의 내부 로직을 직접 구현하지 않는다.

3. 전체 백테스트 처리 흐름

기본 실행 흐름:

Bar[t]
  │
  ▼
Market Snapshot
  │
  ▼
Feature Calculation
  │
  ▼
Strategy Signal
  │
  ▼
Risk Decision
  │
  ▼
Portfolio Decision
  │
  ▼
Execution Simulation
  │
  ▼
Portfolio Update
  │
  ▼
Mark-to-Market
  │
  ▼
Record Result
4. 시간 모델
4.1 기본 시간 흐름

일봉 기준:

Day[t] Close
     │
     ▼
Feature 계산
     │
     ▼
Strategy 판단
     │
     ▼
Signal 생성
     │
     ▼
Day[t+1] Open
     │
     ▼
주문 체결

기본 원칙:

신호를 생성한 봉의 가격으로 체결하지 않는다.

4.2 기본 실행 시점
┌──────────────┐
│ Bar[t]       │
│ OHLCV        │
└──────┬───────┘
       │
       ▼
Bar[t] 종료
       │
       ▼
Feature[t]
       │
       ▼
Signal[t]
       │
       ▼
┌──────────────┐
│ Bar[t+1]     │
│ Execution    │
└──────────────┘
5. Backtest Clock

Backtest Clock은 시간 진행을 관리한다.

class BacktestClock:

    current_timestamp: datetime

    def advance(self) -> None:
        ...

    def has_next(self) -> bool:
        ...

Backtest Engine은 시스템 현재 시간을 사용하지 않는다.

금지:

datetime.now()

허용:

clock.current_timestamp
6. Market Data Feed

Data Feed는 과거 데이터를 순차적으로 제공한다.

class HistoricalDataFeed:

    def get_timestamps(self) -> list[datetime]:
        ...

    def get_market_data(
        self,
        timestamp: datetime
    ) -> MarketSnapshot:
        ...

기본 규칙:

현재 시점 이전 데이터만 Strategy에 제공
7. Multi-Symbol Data 처리

여러 종목을 동시에 처리할 경우 모든 종목의 동일 시점 데이터를 묶는다.

Timestamp: 2024-01-10
│
├── 005930
├── 000660
├── 005380
└── 035420

그 다음:

Market Snapshot
      │
      ▼
Strategy
      │
      ▼
각 종목 Signal
8. 데이터 정렬 규칙

모든 데이터는 다음 기준으로 정렬한다.

1. timestamp ASC
2. symbol ASC

예:

2024-01-01
    005930
    000660
    005380

2024-01-02
    005930
    000660
    005380

동일한 데이터와 동일한 설정에서는 항상 동일한 실행 순서를 보장해야 한다.

9. BacktestState

BacktestState는 전체 백테스트 실행 상태를 보유한다.

@dataclass
class BacktestState:

    timestamp: datetime

    portfolio_state: PortfolioState

    pending_orders: list[Order]

    open_positions: dict[str, Position]

    completed_trades: list[Trade]

    equity_curve: list[EquityPoint]

    events: list[BacktestEvent]

단, 각 도메인 객체의 변경은 해당 모듈을 통해 수행한다.

10. 단일 Bar 실행 루프

기본 루프:

for timestamp in timeline:

    # 1. 현재 시점 시장 데이터
    market_data = data_feed.get_market_data(
        timestamp
    )

    # 2. 이전 시점 주문 체결
    fills = execution_simulator.process(
        market_data
    )

    # 3. 체결 결과 반영
    portfolio_manager.apply_fills(
        fills
    )

    # 4. 현재 포트폴리오 평가
    portfolio_manager.mark_to_market(
        market_data
    )

    # 5. 전략 판단
    signal = strategy_engine.on_bar(
        context
    )

    # 6. 리스크 검증
    risk_decision = risk_manager.evaluate(
        signal,
        portfolio_state
    )

    # 7. 승인된 신호 처리
    if risk_decision.approved:

        target = portfolio_manager.process_signal(
            signal
        )

        execution_simulator.submit(
            target
        )

    # 8. 결과 기록
    recorder.record(...)

단, 실제 구현에서는 신호 생성 시점과 체결 시점이 반드시 분리되어야 한다.

11. 권장 실행 순서

일봉 기준 권장 순서:

┌─────────────────────────────┐
│ 1. Timestamp t 시작          │
└──────────────┬──────────────┘
               ▼
┌─────────────────────────────┐
│ 2. t 시점 체결 가능 주문 처리 │
└──────────────┬──────────────┘
               ▼
┌─────────────────────────────┐
│ 3. Portfolio State 갱신       │
└──────────────┬──────────────┘
               ▼
┌─────────────────────────────┐
│ 4. t 시점 Market Data 제공    │
└──────────────┬──────────────┘
               ▼
┌─────────────────────────────┐
│ 5. Strategy Signal 생성      │
└──────────────┬──────────────┘
               ▼
┌─────────────────────────────┐
│ 6. Risk Manager 승인          │
└──────────────┬──────────────┘
               ▼
┌─────────────────────────────┐
│ 7. Portfolio Target 계산     │
└──────────────┬──────────────┘
               ▼
┌─────────────────────────────┐
│ 8. 다음 실행 시점 주문 예약   │
└──────────────┬──────────────┘
               ▼
┌─────────────────────────────┐
│ 9. Equity 기록               │
└─────────────────────────────┘
12. 주문의 생명주기

주문은 다음 상태를 가진다.

SIGNAL
  │
  ▼
RISK_CHECK
  │
  ├── REJECTED
  │
  └── APPROVED
          │
          ▼
      ORDER_CREATED
          │
          ▼
      PENDING
          │
          ▼
      FILLED

또는:

PENDING
   │
   ├── FILLED
   ├── CANCELLED
   └── EXPIRED
13. Signal과 Order 분리

Strategy:

BUY

Risk Manager:

APPROVED

Portfolio Manager:

Target Position = 10%

Execution Simulator:

BUY 100 shares

각 단계는 서로 다른 책임을 가진다.

Signal
    ↓
Risk Decision
    ↓
Target Position
    ↓
Order
    ↓
Fill
14. Backtest Engine은 직접 주문을 체결하지 않는다

금지:

portfolio.cash -= price * quantity
position.quantity += quantity

Backtest Engine은 다음만 호출한다.

fills = execution_simulator.execute(
    orders,
    market_data
)

그 다음:

portfolio_manager.apply_fills(
    fills
)
15. Portfolio Update

체결 결과는 Portfolio Manager를 통해 반영한다.

Execution Simulator
        │
        ▼
Fill
        │
        ▼
Portfolio Manager
        │
        ├── Cash Update
        ├── Position Update
        └── Trade Update

Backtest Engine은 포트폴리오 내부 계산을 수행하지 않는다.

16. Mark-to-Market

각 시간 단위마다 포트폴리오 평가액을 계산한다.

Equity
=
Cash
+
Market Value of Positions
equity = portfolio_manager.calculate_equity(
    market_data
)

기본 규칙:

실현손익과 미실현손익을 분리하여 기록한다.

17. Equity Curve

각 시점마다 다음을 기록한다.

@dataclass
class EquityPoint:

    timestamp: datetime

    cash: float

    invested_value: float

    total_equity: float

    realized_pnl: float

    unrealized_pnl: float

    exposure: float

예:

Timestamp   Cash      Invested    Equity
2024-01-01  10.0M     0.0M        10.0M
2024-01-02  8.0M      2.0M        10.1M
2024-01-03  8.0M      2.2M        10.2M
18. Initial Capital

백테스트 시작 시 초기 자본을 명확하게 정의한다.

initial_capital = 10_000_000

초기 상태:

Cash
    = Initial Capital

Positions
    = Empty

Realized P&L
    = 0

Unrealized P&L
    = 0
19. Cash Accounting

현금은 실제 현금흐름으로 추적한다.

매수:

Cash
    -=
Trade Value
+
Transaction Costs

매도:

Cash
    +=
Trade Value
-
Transaction Costs

절대 금지:

cash = equity - sum(position_values)

현금은 실제 거래 흐름의 결과로 계산해야 한다.

20. 거래 비용

Execution Simulator가 거래 비용을 계산한다.

Execution
    │
    ├── Commission
    ├── Tax
    └── Slippage

Backtest Engine은 비용을 직접 계산하지 않는다.

21. Transaction Cost 적용 순서
Order
  │
  ▼
Execution Price
  │
  ▼
Slippage
  │
  ▼
Gross Trade Value
  │
  ▼
Commission
  │
  ▼
Tax
  │
  ▼
Net Fill

정확한 계산은 03_EXECUTION_SIMULATOR.md의 규칙을 따른다.

22. Position Valuation

보유 포지션의 평가액:

Position Value
=
Quantity
×
Current Market Price

포트폴리오:

Total Equity
=
Cash
+
Σ Position Value
23. Trade Lifecycle

하나의 거래는 다음 생명주기를 가진다.

ENTRY SIGNAL
    │
    ▼
RISK APPROVED
    │
    ▼
ENTRY ORDER
    │
    ▼
ENTRY FILL
    │
    ▼
OPEN POSITION
    │
    ▼
EXIT SIGNAL
    │
    ▼
EXIT ORDER
    │
    ▼
EXIT FILL
    │
    ▼
CLOSED TRADE
24. Trade Record

각 거래는 다음 정보를 기록한다.

@dataclass
class Trade:

    trade_id: str

    symbol: str

    entry_timestamp: datetime

    entry_price: float

    entry_quantity: float

    exit_timestamp: Optional[datetime]

    exit_price: Optional[float]

    exit_reason: Optional[str]

    gross_pnl: Optional[float]

    net_pnl: Optional[float]

    commission: float

    tax: float

    slippage: float
25. Backtest Event Log

모든 중요한 이벤트를 기록한다.

@dataclass
class BacktestEvent:

    timestamp: datetime

    event_type: str

    symbol: Optional[str]

    payload: dict

예:

SIGNAL_GENERATED
RISK_APPROVED
RISK_REJECTED
ORDER_CREATED
ORDER_FILLED
POSITION_OPENED
POSITION_CLOSED
EQUITY_UPDATED
26. Error Handling

하나의 종목 데이터 오류 때문에 전체 백테스트가 조용히 왜곡되어서는 안 된다.

오류 종류:

DATA_ERROR
EXECUTION_ERROR
PORTFOLIO_ERROR
STRATEGY_ERROR
RISK_ERROR

기본 정책:

Critical Error
    ↓
Backtest 중단

또는 명시적인 설정에 따라:

Non-Critical Error
    ↓
해당 종목 Skip
    ↓
Error Log 기록

조용한 예외 무시는 금지한다.

금지:

try:
    ...
except Exception:
    pass
27. 데이터 부족 처리

전략에 필요한 최소 데이터가 부족한 경우:

Insufficient Data
      ↓
Strategy
      ↓
HOLD

예:

if len(history) < min_history_bars:

    return Signal(
        action=HOLD,
        reason="INSUFFICIENT_DATA"
    )
28. 거래 중단일

특정 종목의 데이터가 없는 경우:

Market Data 없음
      ↓
신호 생성하지 않음
      ↓
기존 포지션 평가 정책 적용

기본적으로 데이터가 없다고 가격을 0으로 처리하지 않는다.

금지:

price = data.get(symbol, 0)
29. 동일 시점 주문 충돌

같은 종목에 다음 신호가 동시에 발생하는 경우:

BUY + SELL

우선순위:

1. Emergency Exit
2. Exit
3. Entry
4. HOLD

보유 중인 종목은 기본적으로 신규 BUY를 생성하지 않는다.

30. 포트폴리오 전체 처리

다중 종목 처리 순서:

Timestamp t
    │
    ▼
모든 종목의 Market Data 수집
    │
    ▼
모든 기존 주문 체결
    │
    ▼
Portfolio 업데이트
    │
    ▼
각 종목 Strategy 실행
    │
    ▼
모든 Signal 수집
    │
    ▼
Risk Manager 평가
    │
    ▼
Portfolio Manager 자금 배분
    │
    ▼
Order 생성
    │
    ▼
다음 실행 시점 대기

중요:

종목 A의 신호가 먼저 실행되었다고 해서 종목 B가 불리한 순서로 처리되어서는 안 된다.

가능하면:

Signal Generation
    ↓
전체 종목 완료
    ↓
Risk Evaluation
    ↓
Portfolio Allocation
    ↓
Order Creation

의 배치 처리를 사용한다.

31. Batch Processing

권장 구조:

for timestamp in timeline:

    # Phase 1: Execute Previous Orders
    fills = execution.process(timestamp)

    # Phase 2: Apply Fills
    portfolio.apply_fills(fills)

    # Phase 3: Mark to Market
    portfolio.mark_to_market(timestamp)

    # Phase 4: Generate Signals
    signals = []

    for symbol in symbols:

        context = build_context(
            symbol,
            timestamp
        )

        signal = strategy.on_bar(
            context
        )

        signals.append(signal)

    # Phase 5: Risk Evaluation
    decisions = risk.evaluate_batch(
        signals,
        portfolio
    )

    # Phase 6: Portfolio Allocation
    targets = portfolio.process_batch(
        decisions
    )

    # Phase 7: Create Orders
    orders = create_orders(
        targets
    )

    # Phase 8: Queue Orders
    execution.submit(
        orders
    )

    # Phase 9: Record
    recorder.record(...)
32. Look-Ahead Bias 방지

Backtest Engine은 다음을 엄격하게 금지한다.

현재 시점 t에서:

❌ t+1 Open
❌ t+1 High
❌ t+1 Low
❌ t+1 Close
❌ 미래 수익률
❌ 미래 거래 결과

다음은 허용된다.

t까지의 OHLCV
t까지의 Feature
t까지의 Portfolio State
33. 미래 데이터 접근 방지

Data Feed는 가능하면 현재 시점 이후 데이터를 노출하지 않는다.

권장:

class HistoricalDataFeed:

    def get_history_until(
        self,
        timestamp
    ):
        return data[data.index <= timestamp]

금지:

strategy receives full_dataframe

Strategy에 전체 데이터프레임을 전달하지 않는다.

34. Backtest와 Live Trading 공통 구조

백테스트:

Historical Data
      ↓
Strategy
      ↓
Risk
      ↓
Portfolio
      ↓
Execution Simulator

실거래:

Live Data
      ↓
Strategy
      ↓
Risk
      ↓
Portfolio
      ↓
Broker Adapter

차이:

Execution Layer

만 달라야 한다.

35. Backtest Result

Backtest 결과는 다음을 포함한다.

@dataclass
class BacktestResult:

    initial_capital: float

    final_equity: float

    total_return: float

    realized_pnl: float

    unrealized_pnl: float

    trades: list[Trade]

    equity_curve: list[EquityPoint]

    events: list[BacktestEvent]

단, Sharpe, MDD 등의 분석 지표는 별도의 Performance Analyzer에서 계산하는 것을 권장한다.

36. Backtest Engine과 Performance Analyzer 분리

잘못된 구조:

Backtest Engine
    ├── Trade
    ├── Equity
    ├── Sharpe
    ├── MDD
    ├── CAGR
    └── Sortino

올바른 구조:

Backtest Engine
    ↓
Raw Backtest Result
    ↓
Performance Analyzer
    ↓
Performance Report

Backtest Engine은 원시 결과를 생성한다.

37. Determinism

동일한 입력에 대해 동일한 결과를 생성해야 한다.

result_a = run_backtest(config, data)

result_b = run_backtest(config, data)

assert result_a == result_b

다음은 결과에 영향을 주면 안 된다.

❌ 시스템 시간
❌ 랜덤
❌ 외부 API
❌ 파일 순서
❌ Dictionary 비결정적 순서
38. Backtest Configuration
@dataclass(frozen=True)
class BacktestConfig:

    initial_capital: float

    start_date: datetime

    end_date: datetime

    symbols: list[str]

    execution_config: ExecutionConfig

    strategy_config: StrategyConfig

    risk_config: RiskConfig

    portfolio_config: PortfolioConfig

모든 백테스트는 설정을 기록해야 한다.

39. Configuration Snapshot

결과에는 실행 당시 설정을 포함한다.

{
  "initial_capital": 10000000,
  "start_date": "2023-01-01",
  "end_date": "2024-12-31",
  "symbols": [
    "005930",
    "000660"
  ],
  "strategy_version": "1.0.0",
  "execution_version": "1.0.0",
  "risk_version": "1.0.0"
}

목적:

동일한 백테스트를 나중에 재현할 수 있어야 한다.

40. Backtest Version

모든 결과는 다음 정보를 기록한다.

Strategy Version
Data Version
Execution Model Version
Risk Model Version
Portfolio Model Version

예:

Strategy: 1.0.0
Data: KRX-2026-01
Execution: 1.0.0
Risk: 1.0.0
Portfolio: 1.0.0
41. 기본 테스트

AI Coding Agent는 최소한 다음 테스트를 구현한다.

Test 1: 빈 데이터
Input:
    Empty Data

Expected:
    정상 종료
    거래 0건
Test 2: 초기 자본
Input:
    Initial Capital = 10,000,000

Expected:
    Initial Equity = 10,000,000
Test 3: 거래 없는 기간
Expected:
    Cash = Initial Capital
    Equity = Initial Capital
Test 4: 단일 매수/매도
BUY
    ↓
FILL
    ↓
SELL
    ↓
FILL

Expected:

Realized P&L
Cash
Equity

이 모두가 일관되어야 한다.

Test 5: 비용 반영
Gross P&L
    >
Net P&L

거래 비용이 정상적으로 반영되어야 한다.

Test 6: Look-Ahead

미래 가격을 제거했을 때 과거 신호가 변경되어서는 안 된다.

Data A:
    t까지만 존재

Data B:
    t 이후 데이터 추가

Signal[t]

두 결과는 동일해야 한다.

Test 7: 결정론성

동일 입력:

Run A
Run B

결과:

Run A == Run B
42. 절대 금지사항

AI Coding Agent는 다음을 하지 않는다.

❌ Backtest Engine 내부에 전략 조건 하드코딩
❌ Backtest Engine 내부에 지표 계산
❌ Backtest Engine 내부에 주문 체결 로직 구현
❌ Backtest Engine 내부에 현금 계산
❌ 미래 데이터 접근
❌ 현재 봉 종가를 보고 같은 봉 종가에 체결
❌ 거래 비용 생략
❌ 거래 없는 기간의 Equity 누락
❌ 오류를 조용히 무시
❌ 결과만 보고 원시 거래 데이터 삭제
43. 구현 순서

AI Coding Agent는 다음 순서로 구현한다.

Step 1

BacktestConfig

Step 2

BacktestClock

Step 3

HistoricalDataFeed

Step 4

BacktestState

Step 5

BacktestEvent

Step 6

단일 Symbol Backtest Loop

Step 7

Execution Simulator 연결

Step 8

Portfolio Manager 연결

Step 9

Risk Manager 연결

Step 10

Strategy Engine 연결

Step 11

Multi-Symbol Batch Processing

Step 12

Result Recorder

Step 13

Determinism Test

Step 14

Look-Ahead Test

44. 최종 아키텍처
┌──────────────────────────┐
│ Historical Data Feed     │
└────────────┬─────────────┘
             │
             ▼
┌──────────────────────────┐
│ Backtest Clock           │
└────────────┬─────────────┘
             │
             ▼
┌──────────────────────────┐
│ Strategy Engine          │
└────────────┬─────────────┘
             │ Signal
             ▼
┌──────────────────────────┐
│ Risk Manager             │
└────────────┬─────────────┘
             │ Approved
             ▼
┌──────────────────────────┐
│ Portfolio Manager        │
└────────────┬─────────────┘
             │ Target
             ▼
┌──────────────────────────┐
│ Execution Simulator      │
└────────────┬─────────────┘
             │ Fill
             ▼
┌──────────────────────────┐
│ Portfolio State          │
└────────────┬─────────────┘
             │
             ▼
┌──────────────────────────┐
│ Result Recorder          │
└──────────────────────────┘
45. 최종 설계 원칙

Backtest Engine은 복잡할 필요가 없다.

가장 중요한 것은 다음 네 가지다.

1. 시간 순서를 정확하게 지킬 것

2. 모듈 책임을 침범하지 않을 것

3. 미래 데이터를 사용하지 않을 것

4. 동일한 입력에 동일한 결과를 낼 것

최종적으로 백테스트 엔진은 다음 구조를 유지해야 한다.

Data
  ↓
Time
  ↓
Strategy
  ↓
Risk
  ↓
Portfolio
  ↓
Execution
  ↓
State
  ↓
Result

Backtest Engine의 품질은 복잡한 전략이 아니라, 과거를 얼마나 정직하게 재현하는가로 결정된다.


다음 단계는 **`07_PERFORMANCE_ANALYZER.md`**입니다.

`06_BACKTEST_ENGINE.md`가 생성하는 원시 결과를 바탕으로:

```text
Trade Records
      +
Equity Curve
      +
Portfolio History
      ↓
Performance Analyzer
      ↓
Performance Report

를 정의하게 됩니다.