# 12_TESTING_AND_VALIDATION.md

# Testing & Validation Coding Guide

## 1. 문서 목적

본 문서는 신규 트레이딩 시스템의 테스트 및 검증 체계를 정의한다.

이 문서의 목표는 다음과 같다.

1. 각 컴포넌트의 기능적 정확성 검증
2. 컴포넌트 간 통합 동작 검증
3. 백테스트 결과의 신뢰성 검증
4. Look-ahead Bias 방지
5. 데이터 누수 방지
6. 실행 순서 오류 방지
7. 과최적화 및 과적합 검증
8. Walk-Forward 성능 검증
9. 실거래 전환 전 최종 품질 보증

---

# 2. 핵심 원칙

## 2.1 테스트 없는 전략 개선은 허용하지 않는다

다음과 같은 변경은 반드시 테스트를 동반해야 한다.

* 진입 조건 변경
* 청산 조건 변경
* 손절 조건 변경
* 포지션 사이징 변경
* 포트폴리오 배분 변경
* 비용 모델 변경
* 데이터 처리 변경
* Feature 계산 변경
* Signal 생성 변경
* 백테스트 실행 순서 변경

다음과 같은 형태의 변경은 허용하지 않는다.

```text
전략 변경
    ↓
백테스트 실행
    ↓
수익률 상승
    ↓
좋은 변경으로 판단
```

반드시 다음 구조를 사용한다.

```text
가설
    ↓
구현
    ↓
단위 테스트
    ↓
통합 테스트
    ↓
백테스트
    ↓
검증 데이터 테스트
    ↓
Walk-Forward
    ↓
결론
```

---

# 3. 테스트 계층 구조

전체 테스트는 다음 5개 계층으로 구성한다.

```text
                    ┌──────────────────────┐
                    │  Live Readiness Test │
                    └──────────┬───────────┘
                               │
                    ┌──────────▼───────────┐
                    │ Walk-Forward Test    │
                    └──────────┬───────────┘
                               │
                    ┌──────────▼───────────┐
                    │ Backtest Validation  │
                    └──────────┬───────────┘
                               │
                    ┌──────────▼───────────┐
                    │ Integration Test     │
                    └──────────┬───────────┘
                               │
                    ┌──────────▼───────────┐
                    │ Unit Test            │
                    └──────────────────────┘
```

---

# 4. 테스트 디렉터리 구조

```text
tests/
│
├── unit/
│   ├── test_data_pipeline.py
│   ├── test_feature_engine.py
│   ├── test_signal_engine.py
│   ├── test_strategy_definition.py
│   ├── test_strategy_engine.py
│   ├── test_risk_manager.py
│   ├── test_portfolio_manager.py
│   ├── test_execution_simulator.py
│   ├── test_backtest_engine.py
│   └── test_performance_analyzer.py
│
├── integration/
│   ├── test_strategy_flow.py
│   ├── test_order_flow.py
│   ├── test_portfolio_flow.py
│   └── test_full_backtest.py
│
├── validation/
│   ├── test_no_lookahead.py
│   ├── test_data_leakage.py
│   ├── test_execution_order.py
│   ├── test_cost_model.py
│   ├── test_determinism.py
│   └── test_accounting.py
│
├── walk_forward/
│   ├── test_walk_forward.py
│   ├── test_regime_stability.py
│   └── test_parameter_stability.py
│
└── fixtures/
    ├── sample_ohlcv.csv
    ├── sample_features.csv
    ├── expected_signals.json
    └── expected_trades.json
```

---

# 5. Unit Test

## 5.1 Unit Test 목적

각 컴포넌트가 독립적으로 정확하게 동작하는지 검증한다.

Unit Test는 다음 조건을 만족해야 한다.

* 외부 API 사용 금지
* 실제 DB 사용 금지
* 네트워크 사용 금지
* 실행 결과 결정적이어야 함
* 하나의 기능만 검증

---

# 6. Data Pipeline Test

## 6.1 데이터 정렬 테스트

```python
def test_ohlcv_sorted_by_datetime():
    data = load_fixture()

    assert data["datetime"].is_monotonic_increasing
```

---

## 6.2 중복 데이터 테스트

```python
def test_no_duplicate_datetime():
    data = load_fixture()

    assert not data["datetime"].duplicated().any()
```

---

## 6.3 OHLC 무결성 테스트

다음 조건을 항상 만족해야 한다.

```text
High >= Open
High >= Close
High >= Low

Low <= Open
Low <= Close
Low <= High
```

```python
def test_ohlcv_integrity(df):
    assert (df["high"] >= df["open"]).all()
    assert (df["high"] >= df["close"]).all()
    assert (df["low"] <= df["open"]).all()
    assert (df["low"] <= df["close"]).all()
```

---

## 6.4 미래 데이터 유입 테스트

Feature 계산 시 미래 데이터가 사용되어서는 안 된다.

```text
Feature[t]
    ↓
Signal[t]
    ↓
Order[t+1]
```

허용되지 않는 구조:

```text
Close[t]
    ↓
Signal[t]
    ↓
Execution[t]
```

기본 원칙:

```text
Signal 계산 시점
    = Candle[t] 종료 후

Execution 시점
    = Candle[t+1] 이후
```

---

# 7. Feature Engine Test

## 7.1 Feature 계산 재현성

동일한 입력은 항상 동일한 Feature를 생성해야 한다.

```python
features_a = feature_engine.calculate(data)
features_b = feature_engine.calculate(data)

assert features_a.equals(features_b)
```

---

## 7.2 Feature 시프트 테스트

Feature가 미래 가격을 사용하지 않는지 검증한다.

방법:

```text
원본 데이터
    ↓
Feature 계산
    ↓
결과 A

마지막 데이터 제거
    ↓
Feature 계산
    ↓
결과 B
```

과거 구간의 Feature가 변경되면 데이터 누수 가능성이 있다.

```python
full = calculate(data)
partial = calculate(data.iloc[:-1])

assert full.iloc[:-1].equals(partial)
```

---

# 8. Signal Engine Test

## 8.1 Signal 결정성

```python
signal_1 = signal_engine.generate(features)
signal_2 = signal_engine.generate(features)

assert signal_1 == signal_2
```

---

## 8.2 Signal 시간 검증

Signal은 미래 데이터에 영향을 받아서는 안 된다.

```text
Signal[t]는 다음 데이터에 접근 불가

Price[t+1]
Price[t+2]
Feature[t+1]
Signal[t+1]
```

---

## 8.3 Signal 경계값 테스트

모든 조건의 경계값을 테스트한다.

예:

```text
RSI = 30
RSI = 29.99
RSI = 30.01

CCI = -100
CCI = -100.01
CCI = -99.99
```

경계값에서 의도하지 않은 Signal 변화가 발생하지 않는지 확인한다.

---

# 9. Strategy Definition Test

Strategy Definition은 순수한 조건 정의 계층이어야 한다.

```text
Input:
    MarketState
    Signal
    PortfolioState
    RiskState

Output:
    Intent
```

테스트 예:

```python
def test_strategy_generates_buy_intent():
    state = create_valid_buy_state()

    intent = strategy.evaluate(state)

    assert intent.action == Action.BUY
```

---

# 10. Risk Manager Test

Risk Manager는 반드시 독립적으로 테스트한다.

## 10.1 포지션 크기 제한

```python
position = risk_manager.calculate_position_size(
    equity=1_000_000,
    risk_per_trade=0.01
)

assert position <= max_position
```

---

## 10.2 최대 손실 제한

```text
예상 손실
    <=
허용 손실
```

항상 다음 조건을 만족해야 한다.

```python
assert expected_loss <= max_allowed_loss
```

---

## 10.3 동시 포지션 제한

```python
assert open_positions <= max_positions
```

---

## 10.4 총 노출 제한

```python
assert total_exposure <= max_portfolio_exposure
```

---

# 11. Portfolio Manager Test

## 11.1 현금 회계 불변식

가장 중요한 테스트 중 하나다.

```text
Initial Cash
+ Realized P&L
+ Unrealized P&L
=
Equity
```

또는:

```text
Equity
=
Cash
+
Market Value
```

항상 다음이 성립해야 한다.

```python
assert abs(
    equity - (cash + market_value)
) < tolerance
```

---

## 11.2 매수 회계

매수 시:

```text
Cash 감소
Position 증가
Equity 변화 없음
```

수수료가 있는 경우:

```text
Cash 감소
Position 증가
Fee 감소
Equity 감소
```

---

## 11.3 매도 회계

매도 시:

```text
Position 감소
Cash 증가
Realized P&L 기록
```

---

## 11.4 현금 이중 계산 방지

다음과 같은 구현은 금지한다.

```python
cash = equity - position_value
```

동시에:

```python
cash += sell_proceeds
```

이러한 구조는 현금이 중복 반영될 수 있다.

현금은 하나의 명확한 Source of Truth여야 한다.

```text
_cash
    ↓
매수
    ↓
_cash 감소

매도
    ↓
_cash 증가
```

---

# 12. Execution Simulator Test

## 12.1 실행 가격 검증

일봉 백테스트의 기본 실행 순서는 다음과 같다.

```text
Candle[t] 종료
    ↓
Signal 계산
    ↓
Order 생성
    ↓
Candle[t+1] Open
    ↓
Execution
```

---

## 12.2 Stop Loss 테스트

```text
Entry = 100
SL = 98
```

다음 Candle:

```text
Open = 99
Low = 95
Close = 97
```

Stop Loss가 발생하면:

```text
Execution Price = 99
```

갭 하락 시 SL 가격인 98에서 체결된 것으로 처리해서는 안 된다.

---

## 12.3 Take Profit 테스트

```text
Entry = 100
TP = 105
```

다음 Candle:

```text
Open = 103
High = 107
Low = 102
```

TP 체결:

```text
Price = 105
```

---

## 12.4 동일 봉 충돌 테스트

하나의 Candle에서 다음이 모두 발생할 수 있다.

```text
High >= TP
Low <= SL
```

일봉 데이터만으로는 어느 것이 먼저 발생했는지 알 수 없다.

따라서 반드시 명시적인 정책을 사용한다.

권장:

```text
Conservative Mode:
    SL 우선

Optimistic Mode:
    TP 우선

Unknown Mode:
    해당 거래 제외
```

기본 백테스트는:

```text
SL 우선
```

으로 설정한다.

---

# 13. Backtest Engine Test

## 13.1 단일 거래 테스트

테스트 데이터:

```text
Day 1:
Entry Signal

Day 2:
Entry

Day 3:
TP

```

예상 결과:

```text
Trades = 1
Position = 0
Realized P&L = Expected
```

---

## 13.2 여러 종목 테스트

```text
Stock A
Stock B
Stock C
```

각 종목의 포지션이 서로 영향을 주지 않는지 확인한다.

---

## 13.3 현금 부족 테스트

```text
Cash = 100,000
Order = 200,000
```

예상:

```text
Order Rejected
```

또는:

```text
Order Resized
```

전략 설정에 따라 하나의 명확한 정책을 사용한다.

---

# 14. Accounting Validation

백테스트에서 가장 중요한 검증 영역이다.

## 14.1 기본 회계 공식

```text
Equity
=
Cash
+
Σ(Position Quantity × Current Price)
```

---

## 14.2 실현손익 검증

```text
Total Realized P&L
=
Σ(Sell Value - Buy Cost - Fees - Taxes - Slippage)
```

---

## 14.3 최종 수익 검증

```text
Final Equity
-
Initial Equity
=
Total Profit
```

반드시 다음이 성립해야 한다.

```python
assert abs(
    final_equity
    - initial_equity
    - total_profit
) < tolerance
```

---

# 15. Cost Model Validation

비용 모델은 백테스트 결과에 직접적인 영향을 준다.

검증 항목:

```text
Commission
Tax
Slippage
Exchange Fee
```

---

## 15.1 비용 계산 테스트

예:

```text
Buy Price = 100
Quantity = 100
Commission = 0.015%
```

예상:

```text
Commission = 1.5
```

---

## 15.2 비용 적용 방향

매수:

```text
Cash
    ↓
Trade Value
+ Commission
```

매도:

```text
Trade Value
- Commission
- Tax
- Slippage
```

---

## 15.3 현실성 검증

Cost Model은 시장 환경에 맞게 설정한다.

다음 값은 고정된 진리가 아니다.

```text
Commission
Tax
Slippage
```

따라서 다음 시나리오를 비교한다.

```text
Optimistic Cost
Base Cost
Conservative Cost
```

전략이 Base와 Conservative 모두에서 완전히 붕괴하는 경우:

```text
전략 Edge가 약할 가능성이 높음
```

---

# 16. Look-ahead Bias Test

Look-ahead Bias는 가장 위험한 오류다.

## 16.1 기본 규칙

```text
At Time t
```

사용 가능한 데이터:

```text
Data <= t
```

사용 불가:

```text
Data > t
```

---

## 16.2 미래 데이터 차단 테스트

```python
data_a = full_data
data_b = full_data.copy()

# 미래 데이터 변경
data_b.loc[data_b.index > test_date, "close"] *= 10

result_a = run_backtest(data_a)
result_b = run_backtest(data_b)

assert result_a.before(test_date) == result_b.before(test_date)
```

미래 가격을 변경했는데 과거 결과가 변경되면:

```text
LOOK-AHEAD BIAS
```

---

# 17. Data Leakage Test

Machine Learning을 사용할 경우 특히 중요하다.

## 금지

```text
Train:
    2023~2024

Test:
    2023~2024
```

또는:

```text
Scaler.fit(all_data)
```

---

## 올바른 구조

```text
Train Data
    ↓
Fit Scaler
    ↓
Transform Train

Test Data
    ↓
Transform using Train Scaler
```

Test 데이터로 다시 Fit하면 안 된다.

---

# 18. Determinism Test

동일한 데이터와 설정으로 실행하면 동일한 결과가 나와야 한다.

```python
result_1 = run_backtest(config, data)
result_2 = run_backtest(config, data)

assert result_1 == result_2
```

허용되지 않는 결과:

```text
Run 1: +2.1%
Run 2: +1.7%
Run 3: -0.3%
```

Random 요소가 필요한 경우:

```text
Random Seed 고정
```

---

# 19. Integration Test

## 19.1 전체 전략 흐름

```text
Market Data
    ↓
Data Pipeline
    ↓
Feature Engine
    ↓
Signal Engine
    ↓
Strategy Definition
    ↓
Strategy Engine
    ↓
Risk Manager
    ↓
Portfolio Manager
    ↓
Execution Simulator
    ↓
Performance Analyzer
```

전체 흐름이 정상적으로 연결되는지 검증한다.

---

## 19.2 최소 통합 테스트

최소 하나의 테스트는 다음을 검증해야 한다.

```text
Data
    ↓
Signal
    ↓
Buy Intent
    ↓
Risk Check
    ↓
Order
    ↓
Execution
    ↓
Position
    ↓
Exit
    ↓
Realized P&L
```

---

# 20. Backtest Validation

백테스트 결과는 다음 항목을 반드시 검증한다.

```text
Trade Count
Win Rate
Average Win
Average Loss
Expectancy
Profit Factor
Maximum Drawdown
Total Return
Total Cost
```

---

## 20.1 Expectancy

```text
Expectancy
=
(Win Rate × Average Win)
-
(Loss Rate × Average Loss)
```

Expectancy가 음수이면:

```text
장기적으로 손실 구조
```

---

## 20.2 Profit Factor

```text
Profit Factor
=
Gross Profit / Gross Loss
```

해석:

```text
> 1.0
    수익 구조

< 1.0
    손실 구조
```

---

# 21. Trade-Level Validation

각 거래는 다음 정보를 기록해야 한다.

```text
Trade ID
Symbol
Entry Time
Entry Price
Exit Time
Exit Price
Position Size
Entry Reason
Exit Reason
Gross P&L
Fees
Tax
Slippage
Net P&L
MFE
MAE
Holding Period
```

---

## 21.1 MFE / MAE

```text
MFE
=
Maximum Favorable Excursion

MAE
=
Maximum Adverse Excursion
```

이를 통해 다음을 분석한다.

```text
진입이 나빴는가?
청산이 나빴는가?
수익을 충분히 보존했는가?
```

단, MFE/MAE는 사후 분석용이다.

절대로:

```text
MFE / MAE
    ↓
실시간 미래 예측
```

으로 사용해서는 안 된다.

---

# 22. Overfitting Validation

전략 파라미터를 다음과 같이 과도하게 조정하지 않는다.

```text
SL = 1.87%
TP = 4.32%
RSI = 37
CCI = -118
ATR = 2.73
```

이러한 정밀한 값은 과최적화 가능성이 높다.

권장:

```text
SL = 2%
TP = 5%
RSI = 40
CCI = -100
```

일반화 가능한 단순한 파라미터를 우선한다.

---

# 23. Parameter Sensitivity Test

단일 파라미터만 테스트하지 않는다.

예:

```text
SL:
    1%
    2%
    3%
    5%

TP:
    3%
    5%
    7%
    10%
```

결과가 다음과 같다면:

```text
1.99% → +10%
2.00% → +20%
2.01% → -15%
```

과최적화 가능성이 높다.

좋은 전략은:

```text
Parameter 주변 영역에서도
비슷한 성능을 보여야 한다.
```

---

# 24. Walk-Forward Validation

## 24.1 기본 구조

```text
Train
├──────────────┤
               Test
               ├──────┤

Train
      ├──────────────┤
                     Test
                     ├──────┤
```

예:

```text
2022
    Train

2023
    Out-of-Sample

2023
    Train

2024
    Out-of-Sample
```

---

## 24.2 Walk-Forward 조건

전략은 다음을 만족해야 한다.

```text
Train 성능
    ↓
Out-of-Sample 성능
```

단순히:

```text
Train: +30%
Test: -20%
```

이면 실패다.

---

# 25. Regime Stability Test

전략이 특정 시장 환경에만 의존하는지 확인한다.

구분:

```text
Bull Market
Bear Market
Sideways Market
High Volatility
Low Volatility
```

각 구간별로 다음을 비교한다.

```text
Return
Win Rate
Expectancy
MDD
Trade Count
```

---

# 26. Cost Sensitivity Test

다음 3가지 환경을 테스트한다.

```text
Optimistic
    ↓
Base
    ↓
Conservative
```

예:

```text
Scenario A:
Low Slippage

Scenario B:
Normal Slippage

Scenario C:
High Slippage
```

전략이 모든 비용 조건에서 수익을 내야 하는 것은 아니다.

하지만 다음은 중요하다.

```text
Base Cost에서 수익
    +
Conservative Cost에서 손실 제한
```

---

# 27. Monte Carlo Validation

거래 순서를 무작위로 재배열하여 전략의 결과 안정성을 검증한다.

원본:

```text
Trade 1
Trade 2
Trade 3
...
Trade N
```

무작위 재배열:

```text
Trade 17
Trade 3
Trade 42
...
```

수천 번 반복한다.

확인:

```text
Median Return
5th Percentile Return
95th Percentile Return
Worst MDD
```

---

## 27.1 핵심 질문

```text
특정 거래 몇 개가 전체 수익을 만들고 있는가?
```

예:

```text
전체 수익: +10%

상위 3개 거래 제외:
-8%
```

이 경우 전략의 안정성이 낮다.

---

# 28. Strategy Change Validation Protocol

전략 변경 시 다음 절차를 강제한다.

```text
1. 변경 이유 기록
        ↓
2. 가설 작성
        ↓
3. 변경 전 Baseline 고정
        ↓
4. 변경 구현
        ↓
5. Unit Test
        ↓
6. Integration Test
        ↓
7. Backtest
        ↓
8. Out-of-Sample
        ↓
9. Walk-Forward
        ↓
10. 승인 또는 폐기
```

---

# 29. Baseline Lock

모든 실험은 Baseline과 비교해야 한다.

```text
BASELINE
    ↓
변경 없음
```

실험 결과:

```text
Variant
    vs
Baseline
```

비교 항목:

```text
Net Return
Profit
Sharpe
MDD
Win Rate
Expectancy
Trade Count
```

---

# 30. 변경 승인 기준

전략 변경은 다음 조건을 만족해야 한다.

## 필수

```text
Unit Test 통과
Integration Test 통과
Look-ahead Test 통과
Accounting Test 통과
```

## 권장

```text
Out-of-Sample 개선
Walk-Forward 개선
Cost Sensitivity 안정성
```

---

# 31. 전략 변경 거부 기준

다음 중 하나라도 해당하면 변경을 폐기한다.

```text
Train만 개선
Out-of-Sample 악화
```

또는:

```text
특정 종목 하나에만 의존
```

또는:

```text
특정 기간 하나에만 의존
```

또는:

```text
파라미터가 지나치게 민감
```

또는:

```text
백테스트 회계 불일치
```

또는:

```text
Look-ahead Bias 존재
```

---

# 32. 최종 품질 게이트

실거래 또는 Paper Trading 전 다음을 모두 통과해야 한다.

```text
[ ] Unit Test PASS
[ ] Integration Test PASS
[ ] Accounting Test PASS
[ ] Cost Model Test PASS
[ ] No Look-ahead Bias
[ ] No Data Leakage
[ ] Deterministic Execution
[ ] Out-of-Sample Test PASS
[ ] Walk-Forward Test PASS
[ ] Cost Sensitivity PASS
[ ] Regime Stability PASS
[ ] Monte Carlo Risk PASS
```

---

# 33. 테스트 결과 기록

모든 실험은 다음 형식으로 기록한다.

```text
Experiment ID:
Date:

Baseline:
Variant:

Hypothesis:

Changed Components:

Parameters:

Dataset:
Train Period:
Test Period:

Results:
- Return:
- Profit:
- Sharpe:
- MDD:
- Win Rate:
- Expectancy:

Validation:
- Unit Test:
- Integration Test:
- Look-ahead Test:
- Accounting Test:
- Walk-Forward:

Conclusion:

Decision:
[ ] ACCEPT
[ ] REJECT
[ ] NEED MORE DATA
```

---

# 34. 가장 중요한 개발 원칙

이 시스템에서 전략 개선은 다음 방식으로만 수행한다.

```text
관찰
    ↓
가설
    ↓
최소 변경
    ↓
검증
    ↓
비교
    ↓
채택 또는 폐기
```

다음 방식은 금지한다.

```text
수익률이 낮음
    ↓
조건 추가
    ↓
또 조건 추가
    ↓
또 필터 추가
    ↓
과거 수익률 상승
    ↓
전략 완성이라고 판단
```

---

# 35. 최종 아키텍처에서의 테스트 위치

```text
┌─────────────────────────────────────────┐
│        TESTING & VALIDATION              │
│                                         │
│  Unit Tests                              │
│  Integration Tests                       │
│  Accounting Validation                   │
│  Look-ahead Validation                   │
│  Data Leakage Validation                 │
│  Backtest Validation                     │
│  Walk-Forward Validation                 │
│  Monte Carlo Validation                  │
└──────────────────┬──────────────────────┘
                   │
                   ▼
┌─────────────────────────────────────────┐
│        STRATEGY SYSTEM                   │
│                                         │
│ Data Pipeline                            │
│ Feature Engine                           │
│ Signal Engine                            │
│ Strategy Definition                      │
│ Strategy Engine                          │
│ Risk Manager                             │
│ Portfolio Manager                        │
│ Execution Simulator                      │
│ Backtest Engine                          │
│ Performance Analyzer                     │
└─────────────────────────────────────────┘
```

---

# 36. 최종 원칙

이 프로젝트의 최우선 목표는 다음이 아니다.

```text
백테스트 수익률 최대화
```

최우선 목표는 다음이다.

```text
신뢰할 수 있는 결과 생성
```

따라서:

```text
+35% 수익
```

보다 중요한 것은:

```text
회계가 맞는가?
미래 데이터를 사용하지 않았는가?
실제 비용을 반영했는가?
Out-of-Sample에서도 유지되는가?
Walk-Forward에서도 유지되는가?
```

이다.

전략의 수익률이 낮더라도 검증을 통과한 결과는 가치가 있다.

반대로 검증되지 않은 높은 수익률은 전략 성과로 인정하지 않는다.

---

# END OF 12_TESTING_AND_VALIDATION.md
