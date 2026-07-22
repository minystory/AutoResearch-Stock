# 스윙매매 국면 감지 및 전환 조기경보 아키텍처

## 1. 핵심 설계

```text
Metrics Engine
    ↓
현재 국면 판정
    ↓
HMM / ML Early Warning
    ↓
전환 위험 산출
    ↓
Transition Penalty
    ↓
Risk Score
    ↓
Rule Engine
    ↓
최종 매매 결정
```

> **Metrics = 현재를 설명**
>
> **HMM / ML = 변화를 경고**
>
> **Risk Engine = 위험을 수치화**
>
> **Rule Engine = 행동을 결정**

ML 모델이 최종 매매 결정을 직접 통제하지 않도록 한다.

---

## 2. 전체 아키텍처

```text
┌──────────────────────────────┐
│      Market Metrics Engine   │
│                              │
│ Trend Direction              │
│ Trend Strength               │
│ Momentum                     │
│ Volatility                   │
│ Market Participation         │
│ Relative Strength            │
│ Market Structure             │
└──────────────┬───────────────┘
               │
               ▼
┌──────────────────────────────┐
│ Current Regime               │
│                              │
│ BULLISH_TREND                │
│ BEARISH_TREND                │
│ RANGE                        │
│ TRANSITION                   │
└──────────────┬───────────────┘
               │
               ├──────────────────────┐
               │                      │
               ▼                      ▼
┌────────────────────┐   ┌─────────────────────────┐
│ Strategy Selection │   │ HMM Transition Monitor  │
│                    │   │                         │
│ Pullback           │   │ P(Bull → Bear)          │
│ Breakout           │   │ P(Bull → Range)         │
│ Retest             │   │ Probability Trend       │
└─────────┬──────────┘   └────────────┬────────────┘
          │                           │
          │                           ▼
          │                 ┌────────────────────┐
          │                 │ Transition Penalty│
          │                 └─────────┬──────────┘
          │                           │
          └──────────────┬────────────┘
                         ▼
                ┌────────────────────┐
                │   Risk Engine       │
                │                    │
                │ Base Risk          │
                │ Transition Risk    │
                │ Volatility Risk    │
                │ Liquidity Risk     │
                └─────────┬──────────┘
                          ▼
                ┌────────────────────┐
                │   Rule Engine      │
                │                    │
                │ ENTER              │
                │ REDUCE             │
                │ HOLD               │
                │ EXIT               │
                │ BLOCK              │
                └────────────────────┘
```

---

# 3. 역할 분리

## 3.1 Metrics Engine — 현재 국면 판정

입력:

- Trend Direction
- Trend Strength
- Momentum
- Volatility
- Market Participation
- Relative Strength
- Market Structure

출력:

```text
Current Regime:
BULLISH_TREND
```

Metrics Engine은 **현재 상태의 판정**만 담당한다.

### 권장 국면

```text
BULLISH_TREND
BULLISH_WEAK
TRANSITION_UP
RANGE_LOW_VOL
RANGE_HIGH_VOL
TRANSITION_DOWN
BEARISH_WEAK
BEARISH_TREND
```

초기 구현에서는 다음 4개로 단순화할 수 있다.

```text
BULLISH_TREND
RANGE
BEARISH_TREND
TRANSITION
```

---

## 3.2 HMM / ML — 전환 조기경보

HMM은 현재 국면 자체를 결정하지 않는다.

예:

```text
현재 국면:
BULLISH_TREND

P(BULLISH → BEARISH within next 10 bars)
= 35%
```

해석:

```text
현재는 여전히 상승 추세다.
그러나 향후 10개 캔들 내 약세 국면으로 전환될 위험이 35%다.
```

역할:

```text
Metrics Engine
= State Detection

HMM / ML
= Transition Risk Detection
```

---

## 3.3 Risk Engine — 전환 위험을 위험 점수로 변환

HMM 확률을 Risk Score에 그대로 더하지 않는다.

잘못된 방식:

```text
Risk Score = Base Risk Score + HMM Transition Probability
```

대신:

```text
Transition Probability
        ↓
Transition Risk Function
        ↓
Transition Penalty
        ↓
Risk Score
```

구조를 사용한다.

---

## 3.4 Rule Engine — 최종 결정

```text
Current Regime
+
Strategy Signal
+
Risk Score
+
Risk Constraints
        ↓
Final Decision
```

최종 행동:

```text
ENTER
REDUCE
HOLD
EXIT
BLOCK
```

ML 모델은 직접 주문을 결정하지 않는다.

---

# 4. 국면별 전략 연결

## BULLISH_TREND

```text
허용:
- Pullback
- Breakout
- Breakout Retest
```

## RANGE

```text
허용:
- Support Buy
- Resistance Sell
- Breakout Waiting
```

추세 추종 전략은 제한한다.

## BEARISH_TREND

```text
- 신규 롱 제한
- 현금 비중 확대
- 숏 전략 검토
- 기존 포지션 리스크 축소
```

---

# 5. HMM 전환 확률

단일 전환 확률보다 전이 행렬 전체를 활용하는 것이 좋다.

```text
                Next Regime
Current       Bullish  Range  Bearish
---------------------------------------
Bullish         65%     20%     15%
Range           25%     50%     25%
Bearish         10%     25%     65%
```

현재가 `BULLISH_TREND`라면:

```text
P(Stay Bullish)       = 65%
P(Bullish → Range)    = 20%
P(Bullish → Bearish)  = 15%
```

이 정보를 Transition Risk 계산에 사용한다.

---

# 6. 예측 기간 명확화

나쁜 표현:

```text
약세 전환 확률 = 35%
```

좋은 표현:

```text
P(BULLISH → BEARISH within next 10 bars)
= 35%
```

예측 기간:

```text
1 / 3 / 5 / 10 / 20 bars
```

스윙매매에서는 평균 보유 기간과 맞추는 것이 좋다.

```text
평균 보유 기간 = 5~10 bars
HMM 예측 기간 = 10 bars
```

---

# 7. 전환 확률의 변화도 사용

현재 확률만 보는 것은 부족하다.

```text
5일 전: 12%
4일 전: 15%
3일 전: 19%
2일 전: 27%
1일 전: 35%
현재: 42%
```

```text
현재 전환 확률 = 42%
전환 위험 추세 = 급격한 증가
```

반대로:

```text
5일 전: 48%
4일 전: 44%
3일 전: 41%
2일 전: 38%
1일 전: 35%
현재: 32%
```

```text
현재 전환 확률 = 32%
전환 위험 추세 = 감소
```

HMM 출력에는 최소한 다음을 포함한다.

```text
transition_probability
probability_change
probability_trend
prediction_horizon
transition_direction
model_confidence
```

---

# 8. Transition Penalty

```text
Transition Penalty
=
f(
    transition_probability,
    probability_change,
    probability_trend,
    model_confidence,
    regime_duration
)
```

예:

```text
P(전환) = 15% → Penalty = 0.00
P(전환) = 35% → Penalty = 0.08
P(전환) = 50% → Penalty = 0.18
P(전환) = 70% → Penalty = 0.35
```

실제 값은 백테스트로 검증한다.

---

# 9. 전환 위험별 대응

## 정상

```text
Transition Probability < 25%
```

```text
BULLISH_TREND
```

→ 정상적인 매매 허용.

## 주의

```text
25% ≤ Transition Probability < 50%
```

```text
BULLISH_TREND
+
TRANSITION_WARNING
```

대응:

- Risk Score 증가
- 포지션 크기 감소
- 신규 진입 기준 강화
- 레버리지 감소

## 위험

```text
Transition Probability ≥ 50%
```

즉시 `BEARISH_TREND`로 바꾸지 않는다.

```text
BULLISH_TREND
+
HIGH_TRANSITION_RISK
```

대응:

- 신규 롱 진입 제한
- 포지션 규모 축소
- 익절 기준 강화
- 트레일링 스톱 강화
- 리스크 예산 축소

실제 국면 전환은 Metrics Engine이 확인해야 한다.

---

# 10. Risk Score

권장 구조:

```text
Final Risk Score
=
Base Risk
+
Transition Penalty
+
Volatility Stress Penalty
+
Liquidity Risk Penalty
+
Event Risk Penalty
```

예:

```text
Base Risk              = 0.20
Transition Penalty     = 0.12
Volatility Stress      = 0.08
Liquidity Risk         = 0.03
Event Risk             = 0.00
--------------------------------
Final Risk Score       = 0.43
```

예시 정책:

```text
0.00 ~ 0.30 → 정상
0.30 ~ 0.50 → 포지션 축소
0.50 ~ 0.70 → 신규 진입 제한
0.70 이상   → 위험 회피 / 거래 차단
```

실제 임계치는 Walk-Forward 검증으로 결정한다.

---

# 11. Current Regime과 Transition Risk 분리

```text
현재:
BULLISH_TREND

HMM:
P(BULLISH → BEARISH) = 35%
```

최종 상태:

```text
BULLISH_TREND
+
TRANSITION_WARNING
```

이지:

```text
BEARISH_TREND
```

가 아니다.

즉:

```text
현재 상태
```

와:

```text
미래 전환 위험
```

을 분리한다.

---

# 12. 예시 시나리오

## A. 정상 상승

```text
Current Regime:
BULLISH_TREND

Transition Probability:
15%

Probability Trend:
Stable / Decreasing

Risk Score:
0.18
```

→ 정상적인 Pullback / Breakout 매매 허용.

---

## B. 상승 추세지만 위험 증가

```text
Current Regime:
BULLISH_TREND

Transition Probability:
35%

5일 전:
12%

현재:
35%

Probability Trend:
Strongly Increasing

Risk Score:
0.42
```

→ 신규 진입 기준 강화 및 포지션 규모 감소.

국면은 여전히:

```text
BULLISH_TREND
```

이다.

---

## C. 강한 전환 경고

```text
Current Regime:
BULLISH_TREND

Transition Probability:
62%

Momentum:
급격히 악화

Market Participation:
감소

Volatility:
급증

Risk Score:
0.72
```

→ 신규 롱 차단, 기존 포지션 축소.

상태:

```text
BULLISH_TREND
+
HIGH_TRANSITION_RISK
```

---

# 13. HMM / ML의 주요 위험

## State Label Drift

HMM의 State 번호는 고정된 의미를 보장하지 않는다.

```text
State Number
≠
고정된 시장 국면
```

State를 직접 전략에 연결하지 말고, 특징을 분석하여 시장 의미를 부여한다.

---

## 미래 정보 누출

전체 데이터를 한 번에 사용하여 학습하면 안 된다.

잘못된 방식:

```text
2020 ~ 2026 전체 데이터
        ↓
HMM 학습
        ↓
2020년 국면 분류
```

반드시:

```text
Walk-Forward Training
Rolling Training
Expanding Window Training
```

중 하나를 사용한다.

---

## 확률 Calibration

HMM의 `35%`가 실제로 35%의 전환 빈도를 의미하는지 검증한다.

예:

```text
전환 확률 30~40% 구간
→ 실제 전환 비율은 얼마였는가?
```

필요하면 Probability Calibration을 적용한다.

---

# 14. 모델 교체 가능성

```text
TransitionRiskProvider
        │
        ├── HMM
        ├── Markov Switching Model
        ├── XGBoost
        ├── LightGBM
        ├── Transformer
        └── Ensemble
```

공통 출력:

```text
TransitionRiskSignal
{
    current_regime: str,
    transition_direction: str,
    transition_probability: float,
    probability_change: float,
    probability_trend: str,
    prediction_horizon: int,
    model_confidence: float,
    model_version: str
}
```

이렇게 하면 HMM을 다른 모델로 교체해도 Risk Engine과 Rule Engine은 유지할 수 있다.

---

# 15. 권장 데이터 구조

```text
CurrentRegime
{
    regime: "BULLISH_TREND",
    confidence: 0.84,

    metrics:
    {
        trend_direction: 0.82,
        trend_strength: 0.76,
        momentum: 0.71,
        volatility: 0.58,
        participation: 0.69,
        relative_strength: 0.84
    },

    timestamp: "..."
}
```

```text
TransitionRiskSignal
{
    current_regime: "BULLISH_TREND",
    transition_direction: "BEARISH",

    transition_probability: 0.35,
    probability_change: 0.08,
    probability_trend: "INCREASING",

    prediction_horizon: 10,
    model_confidence: 0.78,
    model_version: "hmm_v1"
}
```

```text
RiskAssessment
{
    base_risk: 0.20,
    transition_penalty: 0.08,
    volatility_penalty: 0.05,
    liquidity_penalty: 0.02,

    final_risk_score: 0.35,
    risk_level: "CAUTION"
}
```

---

# 16. 최종 권장 구조

```text
Metrics Engine
    ↓
Current Regime
    ├──→ Strategy Engine
    │       ↓
    │   Signal / Setup
    │
    └──→ Transition Risk Model
            ↓
        HMM / ML
            ↓
        Transition Probability
            ↓
        Transition Penalty
                    ↓
Current Regime ──────┤
Strategy Signal ─────┤
                    ▼
              Risk Engine
                    ↓
              Final Risk Score
                    ↓
              Rule Engine
                    ↓
          ENTER / REDUCE / HOLD
              / EXIT / BLOCK
```

---

# 17. 최종 원칙

```text
1. Metrics Engine
   → 현재 국면을 결정한다.

2. HMM / ML
   → 현재 국면의 전환 위험을 예측한다.

3. Transition Probability
   → Risk Score에 직접 더하지 않는다.

4. Transition Penalty
   → 확률, 확률 변화, 추세, 신뢰도를 기반으로 계산한다.

5. Risk Engine
   → 현재 위험을 통합한다.

6. Rule Engine
   → 최종 매매 행동을 결정한다.

7. ML은 최종 주문을 직접 결정하지 않는다.
```

## 최종 요약

```text
현재 상태
    +
전환 위험
    ↓
위험 조정
    ↓
규칙 기반 최종 의사결정
```

이 구조를 유지한다.

> **현재 국면은 Metrics Engine이 결정한다.**
>
> **국면 전환 가능성은 HMM / ML이 경고한다.**
>
> **전환 위험은 Risk Score에 페널티로 반영한다.**
>
> **최종 매매 행동은 Rule Engine이 결정한다.**
