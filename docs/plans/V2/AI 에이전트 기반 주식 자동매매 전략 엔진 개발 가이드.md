# AI 에이전트 기반 주식 자동매매 전략 엔진 개발 가이드

**문서 버전:** v1.0
**목적:** AI 코딩 에이전트가 처음부터 재현 가능하고 검증 가능한 주식 자동매매 전략 엔진을 구축하도록 하는 개발 규칙

---

## 1. 최우선 개발 원칙

### 1.1 기존 전략을 재사용하지 않는다

이번 프로젝트는 기존 전략의 개선 프로젝트가 아니다.

다음 항목은 새 시스템에 직접 재사용하지 않는다.

* 기존 진입 조건
* 기존 Regime Entry 로직
* 기존 CCI/RSI 조합
* 기존 Stop-Loss 로직
* 기존 Take-Profit 로직
* 기존 Trend Exhaust 로직
* 기존 MFE 보호 로직
* 기존 포트폴리오 로직
* 기존 백테스트 엔진 구현
* 기존 전략 코드의 클래스, 함수, 상태 머신

기존 연구 결과는 **가설과 실패 사례를 이해하기 위한 연구 자료**로만 사용한다.

> 기존 코드에서 일부 로직을 가져와 수정하는 방식은 금지한다.

새로운 시스템은 **빈 설계에서 시작한다.**

---

## 2. 프로젝트의 핵심 목표

목표는 복잡한 전략을 만드는 것이 아니다.

목표는 다음과 같다.

> **단순한 전략을 정확하게 검증하고, 실제로 수익성이 확인된 경우에만 복잡도를 증가시킨다.**

따라서 개발 순서는 다음을 따른다.

```text
정확한 데이터
    ↓
정확한 백테스트 엔진
    ↓
최소 Baseline 전략
    ↓
단일 가설 실험
    ↓
Walk-Forward 검증
    ↓
Paper Trading
    ↓
Live Trading
```

---

## 3. AI 에이전트 개발 규칙

### Rule 1. 한 번에 하나의 가설만 변경한다

금지:

```text
진입 조건 변경
+ SL 변경
+ TP 변경
+ 포트폴리오 변경
```

허용:

```text
Baseline
    ↓
가설 A만 변경
    ↓
검증
    ↓
Baseline 복귀
    ↓
가설 B만 변경
```

각 실험은 다음 질문에 답할 수 있어야 한다.

> "이번 변경 하나가 성과에 어떤 영향을 주었는가?"

---

### Rule 2. 성능이 개선되지 않으면 폐기한다

다음과 같은 이유로 실패한 전략을 유지하지 않는다.

* "다른 조건과 결합하면 좋아질 수 있다."
* "조금만 조정하면 된다."
* "시장 상황에 따라 다르다."
* "이론적으로는 의미가 있다."

검증 결과가 나쁘면:

```text
실험 → 실패 → 기록 → 폐기
```

---

### Rule 3. 복잡도를 성과보다 먼저 증가시키지 않는다

복잡도 증가 순서:

```text
단순 규칙
    ↓
단일 지표
    ↓
복수 지표
    ↓
시장 상태
    ↓
통계 모델
    ↓
머신러닝
```

앞 단계가 검증되지 않은 상태에서 뒤 단계로 이동하지 않는다.

---

## 4. 시스템 아키텍처

새 프로젝트는 다음과 같이 구성한다.

```text
┌─────────────────────────────┐
│          DATA               │
│  Market Data / OHLCV        │
└──────────────┬──────────────┘
               ↓
┌─────────────────────────────┐
│      FEATURE CALCULATOR      │
│  Indicators / Features       │
└──────────────┬──────────────┘
               ↓
┌─────────────────────────────┐
│          STRATEGY            │
│  Entry / Exit Signal         │
└──────────────┬──────────────┘
               ↓
┌─────────────────────────────┐
│       PORTFOLIO MANAGER      │
│  Position / Capital / Risk   │
└──────────────┬──────────────┘
               ↓
┌─────────────────────────────┐
│       EXECUTION MODEL        │
│  Fill / Fee / Slippage       │
└──────────────┬──────────────┘
               ↓
┌─────────────────────────────┐
│       BACKTEST ENGINE        │
│  Event-driven Simulation     │
└──────────────┬──────────────┘
               ↓
┌─────────────────────────────┐
│        EVALUATION            │
│  Return / Risk / Statistics  │
└─────────────────────────────┘
```

각 계층은 독립적으로 테스트할 수 있어야 한다.

---

## 5. 권장 디렉터리 구조

```text
project/
│
├── src/
│   ├── data/
│   │   ├── loader.py
│   │   ├── validator.py
│   │   └── schema.py
│   │
│   ├── features/
│   │   ├── indicators.py
│   │   └── feature_set.py
│   │
│   ├── strategy/
│   │   ├── base.py
│   │   └── baseline.py
│   │
│   ├── portfolio/
│   │   ├── portfolio.py
│   │   └── position.py
│   │
│   ├── execution/
│   │   ├── broker.py
│   │   └── cost_model.py
│   │
│   ├── backtest/
│   │   ├── engine.py
│   │   └── events.py
│   │
│   └── evaluation/
│       ├── metrics.py
│       ├── trade_analysis.py
│       └── report.py
│
├── tests/
│
├── experiments/
│   ├── baseline/
│   └── results/
│
├── data/
│
├── docs/
│
└── main.py
```

---

# 6. 데이터 계층

## 책임

데이터 계층은 다음만 담당한다.

* OHLCV 로딩
* 데이터 정렬
* 결측치 처리
* 중복 제거
* 데이터 품질 검증
* 시간축 관리

전략 판단을 포함하지 않는다.

---

## 데이터 원칙

### 미래 데이터 접근 금지

현재 시점 `t`의 의사결정은 다음 데이터만 사용할 수 있다.

```text
t-∞ ───────── t-1 ───── t
                      ↑
                의사결정 시점
```

다음 데이터는 사용할 수 없다.

```text
t+1
t+2
미래의 High
미래의 Low
미래의 Close
```

---

# 7. Feature 계층

Feature는 전략과 분리한다.

```python
features = feature_calculator.calculate(data)
```

전략은 Feature를 이용한다.

```python
signal = strategy.evaluate(features)
```

Feature 계산 함수 안에서 매수·매도 결정을 하지 않는다.

---

## Feature 원칙

처음부터 모든 지표를 계산하지 않는다.

Baseline에 필요한 Feature만 계산한다.

예:

```text
price
volume
return
moving_average
volatility
```

추가 Feature는 가설이 있을 때만 추가한다.

---

# 8. Strategy 계층

전략은 다음 두 가지 역할만 담당한다.

```text
입력:
    시장 상태 + Feature

출력:
    Signal
```

예:

```python
Signal(
    action="BUY",
    confidence=0.0,
    reason="..."
)
```

전략은 다음을 직접 담당하지 않는다.

* 주문 체결
* 수수료 계산
* 현금 잔액 관리
* 포지션 수량 계산
* 포트폴리오 전체 위험 관리

---

# 9. Baseline 전략

새 프로젝트의 첫 전략은 반드시 단순해야 한다.

Baseline의 목적은 수익 극대화가 아니다.

목적은 다음이다.

> 백테스트 엔진과 전략 실험 체계가 정상 작동하는지 검증하는 기준선 확보

Baseline은 다음 요소로 제한한다.

```text
단순한 진입 조건
+
단순한 청산 조건
+
고정된 포지션 크기
+
명시적인 비용 모델
```

처음부터 다음을 사용하지 않는다.

* Regime Classifier
* 머신러닝
* AI 예측
* 복잡한 점수 시스템
* 다단계 상태 머신
* 동적 파라미터 최적화
* 여러 지표의 임의 조합

---

# 10. Portfolio Manager

Portfolio Manager는 전략과 분리한다.

책임:

```text
현금
보유 포지션
포지션 크기
총 자산
노출도
```

기본 원칙:

```text
Equity
=
Cash
+
Market Value of Positions
```

모든 거래 이벤트마다 상태가 갱신되어야 한다.

```text
BUY
    ↓
Cash 감소
Position 증가

SELL
    ↓
Cash 증가
Position 감소
```

손익 계산은 반드시 실제 현금흐름과 일치해야 한다.

---

# 11. Execution Model

백테스트에서 체결을 명시적으로 모델링한다.

최소 요소:

```text
Order Price
+ Slippage
+ Commission
+ Tax
= Actual Fill Result
```

비용 모델은 하드코딩하지 않는다.

```python
CostModel(
    commission_rate=...,
    tax_rate=...,
    slippage_rate=...
)
```

실제 시장 비용과 백테스트 비용을 구분한다.

---

# 12. Backtest Engine

백테스트 엔진은 이벤트 기반으로 구성한다.

기본 순서:

```text
1. 현재 시점 데이터 로드
2. Feature 계산
3. 전략 신호 계산
4. 포트폴리오 상태 확인
5. 주문 생성
6. 체결 비용 적용
7. 포트폴리오 갱신
8. Equity 기록
9. 다음 시점으로 이동
```

중요:

```text
Signal 생성
    ↓
다음 가능한 체결 시점
    ↓
Order Fill
```

전략이 미래의 가격을 보고 체결하는 구조는 금지한다.

---

# 13. Evaluation

단순 수익률만 사용하지 않는다.

최소 평가 지표:

```text
Total Return
CAGR
Sharpe Ratio
Maximum Drawdown
Win Rate
Profit Factor
Expectancy
Number of Trades
Average Win
Average Loss
```

---

## 거래 기대값

```text
Expectancy
=
(Win Rate × Average Win)
-
(Loss Rate × Average Loss)
```

전략이 수익을 내는 이유를 설명할 수 있어야 한다.

---

# 14. 실험 프로토콜

모든 실험은 다음 형식을 사용한다.

```text
Experiment ID:
Hypothesis:
Baseline:
Single Change:
Data Period:
Universe:
Transaction Cost:
Result:
Conclusion:
```

예:

```text
Experiment ID: EXP-001

Hypothesis:
Feature X가 진입 품질을 개선한다.

Baseline:
Baseline v1

Single Change:
Feature X 조건 추가

Result:
Return: -1.2% → +0.4%
Sharpe: -0.1 → 0.3

Conclusion:
추가 검증 필요
```

---

# 15. 검증 순서

## 단계 1 — In-Sample

전략 아이디어를 개발한다.

```text
Train / Research Period
```

---

## 단계 2 — Out-of-Sample

개발에 사용하지 않은 기간에서 테스트한다.

```text
Research Period
        ↓
       분리
        ↓
Validation Period
```

---

## 단계 3 — Walk-Forward

시간 순서대로 반복 검증한다.

```text
Train ─── Test
    Train ─── Test
        Train ─── Test
```

---

## 단계 4 — Paper Trading

실제 시장 데이터로 주문을 생성하되 실제 자금은 사용하지 않는다.

---

## 단계 5 — Live Trading

Paper Trading 결과가 통과한 경우에만 진행한다.

---

# 16. AI 에이전트의 연구 역할

AI 에이전트는 임의로 전략을 복잡하게 만들지 않는다.

AI 에이전트의 역할:

```text
가설 제안
    ↓
실험 설계
    ↓
코드 작성
    ↓
백테스트
    ↓
결과 분석
    ↓
가설 채택 또는 폐기
```

---

## AI 에이전트 금지 행동

다음은 금지한다.

### 여러 변경사항을 동시에 적용

```text
진입 변경
+ 청산 변경
+ 리스크 변경
```

### 실패한 전략을 억지로 유지

### 백테스트 결과에 맞춰 조건을 계속 수정

### 결과를 보기 전에 파라미터를 결정하지 않음

### 미래 데이터를 사용하는 조건 추가

### 실험 결과가 나쁘다는 이유로 평가 지표 변경

---

# 17. 복잡도 증가 조건

다음 조건을 만족해야 다음 단계로 이동한다.

```text
Baseline
    ↓
통계적으로 유의미한 결과
    ↓
Out-of-Sample 검증
    ↓
Walk-Forward 검증
    ↓
복잡도 증가
```

전략이 수익을 내지 못하면:

```text
복잡도 증가 금지
```

---

# 18. 개발 우선순위

### Phase 1 — Engine

```text
Data Loader
Backtest Engine
Portfolio
Execution
Cost Model
Evaluation
```

### Phase 2 — Baseline

```text
최소 전략 1개
```

### Phase 3 — Validation

```text
In-Sample
Out-of-Sample
Walk-Forward
```

### Phase 4 — Research

```text
가설 1개
실험 1개
결과 기록
```

### Phase 5 — Paper Trading

```text
실시간 데이터
가상 주문
실제 체결과 비교
```

---

# 19. 최종 개발 원칙

이 프로젝트의 핵심은 다음 한 문장이다.

> **좋은 전략을 처음부터 설계하려 하지 말고, 틀리지 않는 실험 시스템을 먼저 만든다.**

전략은 다음 과정으로만 발전한다.

```text
단순한 가설
    ↓
정확한 실험
    ↓
객관적 결과
    ↓
검증된 개선
    ↓
단 하나의 복잡도 추가
```

그리고 모든 변경은 다음 질문을 통과해야 한다.

> "이 변경 하나만으로 성과가 개선되었다고 증명할 수 있는가?"

대답할 수 없다면 해당 변경은 채택하지 않는다.
