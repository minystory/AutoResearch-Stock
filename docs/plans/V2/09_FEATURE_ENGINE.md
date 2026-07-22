# 09_FEATURE_ENGINE.md

# Feature Engine 개발 가이드

## 1. 문서 목적

Feature Engine은 원시 OHLCV 데이터를 전략이 사용할 수 있는 **정규화된 시장 상태 정보(Feature)** 로 변환한다.

Feature Engine은 다음을 수행한다.

```text
OHLCV
  ↓
Feature Engine
  ↓
Feature Set
  ↓
Strategy Engine
```

Feature Engine은 **매매 결정을 내리지 않는다.**

```text
Feature Engine
    │
    ├── 가격 구조
    ├── 추세
    ├── 변동성
    ├── 모멘텀
    ├── 거래량
    └── 시장 상태
            │
            ▼
      Strategy Engine
```

---

# 2. 핵심 설계 원칙

## 2.1 Feature Engine은 순수 계산 계층이다

Feature Engine의 책임:

```text
입력 데이터
    ↓
계산
    ↓
Feature 반환
```

Feature Engine이 해서는 안 되는 것:

```text
❌ 매수 결정
❌ 매도 결정
❌ 포지션 크기 결정
❌ 손절 결정
❌ 익절 결정
❌ 종목 선택
❌ 점수 기반 매매 결정
❌ 미래 데이터 참조
```

예:

```python
# 허용
features = feature_engine.compute(df)

# 금지
if features["rsi"] < 30:
    return BUY
```

매매 결정은 반드시 Strategy Engine의 책임이다.

---

# 3. 절대적인 데이터 누수 방지 규칙

## 3.1 Feature[t]는 t 시점까지의 데이터만 사용한다

허용:

```text
Feature[t]
    = f(
        Open[0:t],
        High[0:t],
        Low[0:t],
        Close[0:t],
        Volume[0:t]
      )
```

금지:

```text
Feature[t]
    = f(
        Close[t+1],
        High[t+1],
        Future Return
      )
```

---

## 3.2 미래 데이터 참조 금지

다음 코드는 금지한다.

```python
df["future_return"] = df["close"].shift(-5)
```

이러한 값은 Feature가 아니다.

이는 오직 다음 용도로만 사용한다.

```text
Backtest Label
Training Target
Performance Analysis
```

---

## 3.3 현재 봉 완성 전 데이터 사용 금지

일봉 전략에서:

```text
Day T
    Open
    High
    Low
    Close
    Volume
```

Day T의 Close를 사용하는 Feature는:

```text
Day T 봉이 완성된 후에만 계산 가능
```

따라서 전략 실행 시점은 명확히 정의한다.

```text
T일 봉 마감
      ↓
Feature 계산
      ↓
Signal 생성
      ↓
T+1일 실행
```

기본 규칙:

```text
Feature[t]
→ Signal[t]
→ Execution[t+1]
```

---

# 4. Feature 계산 시점

## 4.1 표준 실행 흐름

```text
┌──────────────────────────────┐
│        T DAY                  │
│                              │
│  OHLCV Candle Completed       │
└──────────────┬───────────────┘
               │
               ▼
┌──────────────────────────────┐
│      Feature Engine           │
│                              │
│  Feature[t] 계산              │
└──────────────┬───────────────┘
               │
               ▼
┌──────────────────────────────┐
│      Strategy Engine          │
│                              │
│  Signal[t] 생성               │
└──────────────┬───────────────┘
               │
               ▼
┌──────────────────────────────┐
│      Execution Simulator      │
│                              │
│  T+1 실행                     │
└──────────────────────────────┘
```

---

# 5. Feature 분류

Feature는 다음 6개 그룹으로 관리한다.

```text
1. Price Structure
2. Trend
3. Momentum
4. Volatility
5. Volume
6. Market Context
```

초기 버전에서는 모든 Feature를 구현하지 않는다.

---

# 6. V1 Feature Set

## 6.1 Price Structure

### 6.1.1 Return

```text
return_1d = Close[t] / Close[t-1] - 1
return_3d = Close[t] / Close[t-3] - 1
return_5d = Close[t] / Close[t-5] - 1
return_20d = Close[t] / Close[t-20] - 1
```

용도:

```text
단기 가격 방향
중기 추세
가격 변화율
```

---

### 6.1.2 Candle Body

```text
body = Close - Open
body_pct = Close / Open - 1
```

---

### 6.1.3 Candle Range

```text
range = High - Low
range_pct = (High - Low) / Close
```

---

### 6.1.4 Close Position

현재 종가가 당일 범위의 어디에 위치하는지 계산한다.

```text
close_position =
    (Close - Low) / (High - Low)
```

범위:

```text
0.0 = 저가 근처
0.5 = 중간
1.0 = 고가 근처
```

주의:

```text
High == Low
```

인 경우 0으로 나누지 않는다.

```python
if high == low:
    close_position = 0.5
```

---

# 7. Trend Features

## 7.1 Moving Average

기본 이동평균:

```text
MA5
MA10
MA20
MA60
MA120
```

초기 전략에서 사용하는 MA는 최소화한다.

```text
MA20
MA60
```

---

## 7.2 MA Distance

```text
close_ma20 =
    Close / MA20 - 1

close_ma60 =
    Close / MA60 - 1
```

해석:

```text
0보다 큼
→ 이동평균 위

0보다 작음
→ 이동평균 아래
```

---

## 7.3 MA Slope

단순한 기울기를 사용한다.

```text
ma20_slope =
    MA20[t] / MA20[t-n] - 1
```

기본값:

```text
n = 5
```

즉:

```text
ma20_slope_5d =
    MA20[t] / MA20[t-5] - 1
```

주의:

```text
MA Slope 자체로 매수/매도 결정을 하지 않는다.
```

Feature는 상태 정보만 제공한다.

---

# 8. Momentum Features

## 8.1 RSI

기본:

```text
RSI(14)
```

초기에는 RSI 기간을 여러 개 생성하지 않는다.

금지:

```text
RSI(5)
RSI(7)
RSI(9)
RSI(14)
RSI(21)
```

를 동시에 전략 Feature로 사용하면서 결과가 좋은 것만 선택하는 방식.

이는 과최적화 위험이 높다.

V1:

```text
RSI(14)
```

---

## 8.2 CCI

CCI는 V1에서 보조 Feature로만 제공한다.

```text
CCI(20)
```

Feature Engine은 다음만 계산한다.

```text
cci
```

다음과 같은 해석은 Strategy Engine의 책임이다.

```text
CCI < -100
→ 과매도인가?
```

---

# 9. Volatility Features

## 9.1 ATR

```text
ATR(14)
```

---

## 9.2 ATR Percentage

절대값이 아니라 가격 대비 비율로 저장한다.

```text
atr_pct =
    ATR(14) / Close
```

예:

```text
ATR = 2,000
Close = 100,000

atr_pct = 2%
```

---

## 9.3 Rolling Volatility

기본:

```text
volatility_20d =
    std(return_1d, 20)
```

연율화하지 않는다.

초기 Feature는 전략 판단에 필요한 원시값을 제공한다.

---

# 10. Volume Features

## 10.1 Volume Ratio

```text
volume_ratio =
    Volume[t] / SMA(Volume, 20)
```

해석:

```text
1.0
→ 평균 거래량

> 1.0
→ 평균보다 많은 거래량

< 1.0
→ 평균보다 적은 거래량
```

---

## 10.2 Volume Change

```text
volume_change_1d =
    Volume[t] / Volume[t-1] - 1
```

---

# 11. Feature Naming Convention

모든 Feature는 다음 규칙을 사용한다.

```text
snake_case
```

예:

```text
return_1d
return_5d
close_ma20
ma20_slope_5d
rsi_14
cci_20
atr_14
atr_pct
volume_ratio_20
```

금지:

```text
RSI14
rsi14
RSI_14
CloseMA20
```

---

# 12. Feature Schema

Feature는 명확한 스키마를 가져야 한다.

예:

```python
@dataclass
class FeatureSet:
    timestamp: datetime
    symbol: str

    # Price
    return_1d: float | None
    return_3d: float | None
    return_5d: float | None
    return_20d: float | None

    body_pct: float | None
    range_pct: float | None
    close_position: float | None

    # Trend
    ma20: float | None
    ma60: float | None
    close_ma20: float | None
    close_ma60: float | None
    ma20_slope_5d: float | None

    # Momentum
    rsi_14: float | None
    cci_20: float | None

    # Volatility
    atr_14: float | None
    atr_pct: float | None
    volatility_20d: float | None

    # Volume
    volume_ratio_20: float | None
    volume_change_1d: float | None
```

---

# 13. Warmup 처리

Feature는 충분한 데이터가 있어야 계산 가능하다.

예:

```text
MA20
→ 최소 20개 봉

MA60
→ 최소 60개 봉

MA20 Slope 5D
→ 최소 25개 봉
```

따라서 전체 Feature Engine의 Warmup은:

```text
max(Feature warmup period)
```

으로 계산한다.

V1:

```text
WARMUP_BARS = 120
```

이후 120개 미만의 데이터에서는 전략 신호를 생성하지 않는다.

---

# 14. NaN 처리 규칙

## 14.1 Feature Engine에서 임의의 0 대체 금지

금지:

```python
rsi = df["rsi"].fillna(0)
```

이것은 실제 RSI 0과 계산 불가능한 값을 구분할 수 없게 만든다.

---

## 14.2 기본 처리

```text
계산 불가능
    ↓
NaN / None
    ↓
Strategy Engine
    ↓
Signal 생성 불가
```

즉:

```text
Feature가 불완전하면
→ 거래하지 않는다.
```

---

# 15. Feature 계산 API

## 15.1 Batch API

백테스트용:

```python
features = feature_engine.compute(
    ohlcv=df
)
```

반환:

```text
DataFrame
```

---

## 15.2 Single Timestamp API

실시간용:

```python
feature = feature_engine.compute_latest(
    ohlcv=df
)
```

반환:

```text
FeatureSet
```

---

# 16. Batch와 Live 계산 일관성

가장 중요한 원칙:

```text
Backtest Feature Calculation
=
Live Feature Calculation
```

다음과 같은 별도 로직을 금지한다.

```text
Backtest
    → pandas 계산

Live
    → 다른 수식
```

이 경우:

```text
Backtest 성과
≠
실제 운용 성과
```

가 될 수 있다.

---

# 17. Feature Engine 내부 구조

권장 구조:

```text
feature_engine/
│
├── __init__.py
├── engine.py
├── schema.py
│
├── price_features.py
├── trend_features.py
├── momentum_features.py
├── volatility_features.py
├── volume_features.py
│
└── validators.py
```

---

# 18. Feature Engine 책임 분리

```text
engine.py
    │
    ├── price_features.py
    ├── trend_features.py
    ├── momentum_features.py
    ├── volatility_features.py
    └── volume_features.py
```

각 모듈은 자신의 Feature만 계산한다.

예:

```python
# trend_features.py

def calculate_trend_features(df):
    return {
        "ma20": ...,
        "ma60": ...,
        "close_ma20": ...,
        "close_ma60": ...,
        "ma20_slope_5d": ...,
    }
```

---

# 19. Feature Validation

Feature Engine은 계산 후 검증해야 한다.

## 19.1 범위 검증

예:

```text
RSI
→ 0 ~ 100

Close Position
→ 0 ~ 1

Volume Ratio
→ 0 이상

ATR
→ 0 이상
```

범위를 벗어나면:

```text
WARNING 또는 ERROR
```

---

## 19.2 가격 일관성

```text
Low <= Open
Low <= Close
Low <= High

High >= Open
High >= Close
```

위반 시:

```text
Invalid OHLCV
```

로 처리한다.

---

# 20. Feature Versioning

Feature 계산 방식이 변경되면 버전을 변경한다.

예:

```text
feature_version = "v1"
```

변경:

```text
RSI 기간 변경
MA 계산 방식 변경
ATR 계산 방식 변경
```

이면:

```text
v1 → v2
```

로 변경한다.

백테스트 결과에는 반드시 저장한다.

```text
strategy_version
feature_version
data_version
cost_model_version
```

---

# 21. Feature와 Label 분리

Feature:

```text
현재 또는 과거 데이터로 계산
```

Label:

```text
미래 결과
```

예:

```python
feature:
    rsi_14

label:
    future_return_5d
```

이 둘을 같은 Feature DataFrame에 무분별하게 섞지 않는다.

권장:

```text
features/
    feature_data

labels/
    training_labels
```

---

# 22. Feature Selection 원칙

새로운 Feature를 추가할 때 다음 순서를 따른다.

```text
1. 경제적/시장적 의미가 있는가?
        ↓
2. 미래 데이터 누수가 없는가?
        ↓
3. 기존 Feature와 중복되지 않는가?
        ↓
4. Out-of-sample에서도 유효한가?
        ↓
5. 실제 전략 성과가 개선되는가?
```

다음은 Feature 추가 근거가 아니다.

```text
❌ 백테스트 수익이 좋아졌다
❌ Sharpe가 가장 높았다
❌ AI가 유용하다고 판단했다
❌ 여러 지표를 조합하면 좋아 보인다
```

---

# 23. Feature 추가 실험 규칙

새 Feature는 반드시 단독 실험한다.

나쁜 방식:

```text
Feature A
+ Feature B
+ Feature C
+ Feature D
```

를 한 번에 추가.

좋은 방식:

```text
Baseline
    ↓
+ Feature A
    ↓
+ Feature B
    ↓
+ Feature C
```

각 Feature의 기여도를 확인한다.

---

# 24. Feature Engine 테스트

최소 테스트:

```text
1. 계산 결과 존재 여부
2. 값의 범위
3. NaN 처리
4. Warmup 처리
5. 미래 데이터 누수
6. Batch/Live 일관성
```

---

## 24.1 미래 데이터 누수 테스트

다음과 같은 테스트를 구현한다.

```text
동일한 데이터의 과거 구간 A
동일한 데이터의 전체 구간 B
```

비교:

```text
Feature_A[t]
==
Feature_B[t]
```

이어야 한다.

즉:

```text
미래 데이터가 추가되어도
과거 시점의 Feature 값이 변경되면 안 된다.
```

예외:

```text
중심 이동 평균
미래 데이터를 사용하는 지표
```

는 금지한다.

---

# 25. Feature Stability Test

동일한 Feature를 다음 조건에서 계산한다.

```text
Dataset A
→ 2023-01-01 ~ 2023-12-31

Dataset B
→ 2023-01-01 ~ 2024-12-31
```

2023년의 Feature 값이 동일해야 한다.

```text
Feature_A(2023-06-01)
==
Feature_B(2023-06-01)
```

다르면:

```text
미래 데이터 참조
또는 계산 로직 문제
```

를 의심한다.

---

# 26. AI 에이전트 구현 규칙

AI 에이전트는 Feature Engine을 수정할 때 다음 절차를 반드시 따른다.

```text
1. 기존 Feature 목록 확인
2. 새 Feature의 목적 정의
3. 입력 데이터 범위 확인
4. 미래 데이터 사용 여부 확인
5. 계산 함수 작성
6. 단위 테스트 작성
7. Batch/Live 일관성 테스트
8. 기존 테스트 실행
9. 변경사항 보고
```

---

# 27. AI 에이전트가 해서는 안 되는 것

```text
❌ 임의의 Feature 추가
❌ Feature 이름 변경
❌ 기존 Feature 삭제
❌ Feature와 Signal 로직 결합
❌ 미래 수익률을 Feature로 사용
❌ 백테스트 성과만 보고 Feature 채택
❌ 여러 Feature를 한 번에 추가
❌ 전략 로직을 Feature Engine에 구현
```

---

# 28. Feature Engine 완료 기준

Feature Engine은 다음 조건을 만족해야 완료로 판단한다.

```text
[ ] V1 Feature Set 구현
[ ] Feature Schema 구현
[ ] Warmup 처리
[ ] NaN 처리
[ ] 범위 검증
[ ] 미래 데이터 누수 테스트
[ ] Feature Stability Test
[ ] Batch/Live 일관성 테스트
[ ] 모든 기존 테스트 통과
[ ] Feature Version 저장
```

---

# 29. V1 Feature 목록

최종 V1:

```text
PRICE
├── return_1d
├── return_3d
├── return_5d
├── return_20d
├── body_pct
├── range_pct
└── close_position

TREND
├── ma20
├── ma60
├── close_ma20
├── close_ma60
└── ma20_slope_5d

MOMENTUM
├── rsi_14
└── cci_20

VOLATILITY
├── atr_14
├── atr_pct
└── volatility_20d

VOLUME
├── volume_ratio_20
└── volume_change_1d
```

---

# 30. 최종 원칙

Feature Engine은 똑똑할 필요가 없다.

좋은 Feature Engine은:

```text
단순하고
재현 가능하며
누수가 없고
검증 가능하며
백테스트와 실시간이 동일하다.
```

가장 중요한 것은 Feature의 개수가 아니다.

```text
Feature Quality
    >
Feature Quantity
```

최종 구조:

```text
Raw OHLCV
    ↓
Feature Engine
    ↓
Validated Feature Set
    ↓
Strategy Engine
    ↓
Signal
```

Feature Engine은 여기까지만 책임진다.

```text
"시장이 어떤 상태인가?"
```

다음 질문:

```text
"이 상태에서 거래할 것인가?"
```

는 반드시 Strategy Engine이 담당한다.
