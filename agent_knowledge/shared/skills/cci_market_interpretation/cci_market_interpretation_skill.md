# CCI Market Interpretation Skill

## 1. Skill Metadata

-   **Skill Name:** `cci_market_interpretation`
-   **Version:** `1.0.0`
-   **Purpose:** 시장 국면에 따라 CCI(Commodity Channel Index)를 다르게
    해석하여 모멘텀, 추세 지속, 과열·침체, 반전 가능성을 평가한다.
-   **Primary Use:** 암호화폐 및 주식 시장의 자동매매·오토리서치 시스템
-   **Primary Timeframe:** 전략에서 정의한 기본 타임프레임
-   **Recommended CCI Configuration:**
    -   `CCI 9`: Entry Timing
    -   `CCI 20`: Short-term Momentum
    -   `CCI 40`: Background Trend Momentum

------------------------------------------------------------------------

## 2. Core Principle

> **CCI는 시장 국면을 결정하지 않는다. 시장 국면에 따라 CCI 신호의
> 의미를 해석한다.**

CCI의 수학적 계산과 기본 원리는 주식, 암호화폐, 선물 등 대부분의
시장에서 동일하다.

그러나 다음 요소는 시장별로 다를 수 있다.

-   변동성
-   유동성
-   거래 시간
-   24/7 거래 여부
-   급격한 가격 변동 빈도
-   평균회귀 특성
-   추세 지속성

따라서 CCI의 고정 임계값을 기계적으로 매수·매도 신호로 사용해서는 안
된다.

### 잘못된 해석

``` text
CCI < -100 → BUY
CCI > +100 → SELL
```

### 권장 해석

``` text
현재 시장 국면
        ↓
CCI 상태
        ↓
모멘텀 해석
        ↓
추가 확인 조건
        ↓
매매 후보 또는 리스크 조정
```

------------------------------------------------------------------------

## 3. Role in the Trading Architecture

CCI는 다음과 같은 계층에서 사용한다.

``` text
┌──────────────────────────────┐
│      Market Regime Matrix    │
│                              │
│  TREND_UP / TREND_DOWN       │
│  RANGE / TRANSITION          │
└──────────────┬───────────────┘
               │
               ▼
┌──────────────────────────────┐
│        CCI Skill             │
│                              │
│  CCI 9  : Entry Timing       │
│  CCI 20 : Momentum           │
│  CCI 40 : Background Trend   │
└──────────────┬───────────────┘
               │
               ▼
┌──────────────────────────────┐
│      Signal Interpretation   │
│                              │
│  Trend → Breakout Following  │
│  Range → Mean Reversion      │
│  Transition → Conservative   │
└──────────────┬───────────────┘
               │
               ▼
┌──────────────────────────────┐
│       Risk Score Engine      │
│                              │
│  ML Filter                  │
│  HMM Transition Probability │
│  Volume / Price Structure   │
└──────────────┬───────────────┘
               │
               ▼
         FINAL DECISION
```

### Important

CCI는 최종 매매 결정기가 아니다.

CCI는 다음 정보를 제공한다.

-   현재 가격의 평균 대비 이탈 정도
-   단기 모멘텀 방향
-   모멘텀 강화 또는 약화
-   극단적 이탈 상태
-   가격과 모멘텀 간 다이버전스

최종 매매 결정은 다른 모듈과 결합해야 한다.

------------------------------------------------------------------------

## 4. Inputs

### 4.1 Required Inputs

``` yaml
cci:
  - cci_9
  - cci_20
  - cci_40

price:
  - close
  - high
  - low
  - typical_price

market_regime:
  - regime
  - trend_direction
  - trend_strength

confirmation:
  - adx
  - volume_ratio
  - price_structure
```

### 4.2 Optional Inputs

``` yaml
multi_timeframe:
  - cci_higher_tf
  - trend_higher_tf

divergence:
  - bullish_divergence
  - bearish_divergence

risk:
  - volatility
  - atr
  - hmm_transition_probability
  - ml_signal_probability
```

------------------------------------------------------------------------

## 5. CCI Interpretation Model

CCI는 단일 값보다 다음 요소를 함께 평가한다.

``` text
CCI Interpretation =
    Current CCI Level
  + CCI Direction
  + CCI Velocity
  + CCI Duration
  + Price Structure
  + Market Regime
  + Volume Confirmation
  + Divergence
```

### 5.1 CCI Level

  CCI Range       General Meaning
  --------------- -------------------------------------------------------
  `> +200`        Extreme upside deviation / overheating
  `+100 ~ +200`   Strong upside momentum
  `0 ~ +100`      Positive momentum
  `-100 ~ 0`      Negative momentum
  `-200 ~ -100`   Strong downside momentum
  `< -200`        Extreme downside deviation / capitulation possibility

이 값은 **고정 매매 신호가 아니다.**

------------------------------------------------------------------------

## 6. Regime-Dependent Interpretation

# 6.1 TREND_UP

상승 추세에서는 CCI의 고점이 과매수라기보다 강한 추세의 증거일 수 있다.

### Interpretation

``` text
CCI > +100
→ Strong upside momentum
→ Trend continuation probability increases
```

``` text
CCI > +200
→ Extreme upside momentum
→ Overheating risk increases
→ New entry chasing should be restricted
→ Existing position is NOT automatically a sell
```

``` text
CCI crosses below +100
→ Upside momentum weakening
→ New entry may be paused
→ Partial profit-taking may be considered
```

### Trend-Following Rule

``` text
IF regime == TREND_UP
AND cci_9 > +100
AND cci_20 > 0
AND price_structure == HIGHER_HIGH_HIGHER_LOW
THEN
    momentum_state = STRONG_BULLISH
```

### Important Warning

``` text
CCI > +200
≠ Immediate Sell
```

강한 상승 추세에서는 CCI가 장기간 +200 이상에 머물 수 있다.

따라서:

``` text
CCI > +200
→ Overheating Risk Increase
→ New Entry Score Penalty
→ Position Risk Monitoring
```

으로 해석한다.

------------------------------------------------------------------------

# 6.2 TREND_DOWN

하락 추세에서는 CCI의 저점이 과매도라기보다 강한 하락 모멘텀의 증거일 수
있다.

### Interpretation

``` text
CCI < -100
→ Strong downside momentum
→ Downtrend continuation probability increases
```

``` text
CCI < -200
→ Extreme downside momentum
→ Capitulation or rebound possibility increases
→ Do NOT automatically buy
```

``` text
CCI crosses above -100
→ Downside momentum weakening
→ Short-side risk increases
→ Potential rebound monitoring
```

### Important Warning

``` text
CCI < -200
≠ Immediate Buy
```

강한 하락 추세에서는 CCI가 장기간 -200 이하에 머물 수 있다.

------------------------------------------------------------------------

# 6.3 RANGE

횡보장에서는 CCI의 평균회귀 특성이 상대적으로 중요해진다.

### Upper Range

``` text
CCI > +100
AND price_near_resistance == true
→ Mean-reversion short/exit candidate
```

### Lower Range

``` text
CCI < -100
AND price_near_support == true
→ Mean-reversion long candidate
```

단, CCI 과매도만으로 매수해서는 안 된다.

### Recommended Long Confirmation

``` text
regime == RANGE
AND cci_9 < -100
AND price_near_support == true
AND cci_9_turning_up == true
AND downside_momentum_decreasing == true
```

### Recommended Short/Exit Confirmation

``` text
regime == RANGE
AND cci_9 > +100
AND price_near_resistance == true
AND cci_9_turning_down == true
AND upside_momentum_decreasing == true
```

------------------------------------------------------------------------

# 6.4 TRANSITION

시장 국면이 전환되는 구간에서는 CCI 신호의 신뢰도를 낮춘다.

예:

``` text
TREND_UP → RANGE
TREND_UP → TREND_DOWN
RANGE → TREND_UP
RANGE → TREND_DOWN
```

### Transition Rules

``` text
IF regime == TRANSITION
THEN
    reduce CCI signal confidence
    reduce position sizing
    require additional confirmation
```

### Recommended Confirmation

-   상위 타임프레임 방향
-   ADX
-   거래량
-   가격 구조
-   HMM 전환 확률
-   ML 신호 확률

------------------------------------------------------------------------

## 7. Multi-Period CCI Architecture

CCI 기간별 역할을 분리한다.

``` text
CCI 9
  ↓
Entry Timing
```

``` text
CCI 20
  ↓
Short-Term Momentum
```

``` text
CCI 40
  ↓
Background Momentum / Trend Context
```

### Example

``` text
CCI 9  > +100
CCI 20 > 0
CCI 40 > 0
```

→ 단기·중기 모멘텀이 일치하는 상승 상태

``` text
CCI 9  < -100
CCI 20 < 0
CCI 40 < 0
```

→ 단기·중기 모멘텀이 일치하는 하락 상태

### Divergence Example

``` text
CCI 9  상승
CCI 20 상승
CCI 40 하락
```

→ 단기 반등이 발생했지만 배경 모멘텀은 아직 약함

이 경우:

``` text
signal = SHORT_TERM_REBOUND
confidence = REDUCED
```

로 해석한다.

------------------------------------------------------------------------

## 8. CCI Zero-Line Interpretation

CCI 0선은 모멘텀 방향 전환을 평가하는 보조 기준이다.

### Bullish

``` text
CCI crosses above 0
→ Momentum moves above its reference mean
→ Bullish momentum strengthening candidate
```

### Bearish

``` text
CCI crosses below 0
→ Momentum moves below its reference mean
→ Bearish momentum strengthening candidate
```

### Critical Rule

``` text
CCI 0-line cross
≠
Market Trend Reversal
```

CCI 0선 돌파만으로 시장 추세 전환을 확정하지 않는다.

### Required Confirmation

``` text
CCI 0-line cross
+
Price Structure
+
Volume
+
Higher Timeframe Trend
```

이 조합이 필요하다.

------------------------------------------------------------------------

## 9. Divergence Interpretation

다이버전스는 모멘텀 약화를 평가하는 경고 신호다.

### 9.1 Bearish Divergence

``` text
Price:
Higher High

CCI:
Lower High
```

의미:

``` text
가격은 상승하지만 상승 모멘텀은 약화
→ Trend Continuation Risk Increases
```

### 9.2 Bullish Divergence

``` text
Price:
Lower Low

CCI:
Higher Low
```

의미:

``` text
가격은 하락하지만 하락 모멘텀은 약화
→ Downside Momentum Weakening
```

### Divergence Rule

다이버전스는 즉시 반전 신호가 아니다.

``` text
Divergence
→ Warning
→ Risk Adjustment
→ Confirmation Required
```

------------------------------------------------------------------------

## 10. CCI Momentum State

에이전트는 CCI를 단순한 숫자보다 상태(state)로 변환하는 것이 좋다.

### Suggested States

``` yaml
STRONG_BULLISH:
  conditions:
    - cci > 100
    - cci_slope > 0

BULLISH:
  conditions:
    - cci > 0
    - cci_slope >= 0

NEUTRAL:
  conditions:
    - -100 <= cci <= 100
    - no strong directional momentum

BEARISH:
  conditions:
    - cci < 0
    - cci_slope <= 0

STRONG_BEARISH:
  conditions:
    - cci < -100
    - cci_slope < 0

EXTREME_BULLISH:
  conditions:
    - cci > 200

EXTREME_BEARISH:
  conditions:
    - cci < -200
```

상태는 시장 국면과 함께 해석한다.

------------------------------------------------------------------------

## 11. Signal Interpretation Matrix

  -----------------------------------------------------------------------
  Market Regime     CCI State         Primary           Action Bias
                                      Interpretation    
  ----------------- ----------------- ----------------- -----------------
  `TREND_UP`        `> +100`          Strong trend      Trend-following
                                      momentum          

  `TREND_UP`        `> +200`          Extreme momentum  Avoid chasing
                                      / overheating     

  `TREND_UP`        Bearish           Momentum          Risk reduction
                    divergence        weakening         

  `TREND_DOWN`      `< -100`          Strong downside   Avoid premature
                                      momentum          long

  `TREND_DOWN`      `< -200`          Extreme downside  Rebound watch
                                      momentum          only

  `TREND_DOWN`      Bullish           Downside          Reversal
                    divergence        weakening         candidate

  `RANGE`           `< -100`          Lower-range       Mean-reversion
                                      deviation         candidate

  `RANGE`           `> +100`          Upper-range       Mean-reversion
                                      deviation         candidate

  `TRANSITION`      Any               Reduced signal    Conservative
                                      reliability       
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 12. Signal Confidence

CCI 신호의 신뢰도는 다음 요소로 평가한다.

``` text
CCI Confidence =
    Regime Alignment
  + Multi-Timeframe Alignment
  + Price Structure Confirmation
  + Volume Confirmation
  + Divergence Status
  - Transition Risk
```

### High Confidence Example

``` text
regime = TREND_UP
cci_9 > +100
cci_20 > 0
cci_40 > 0
price_structure = BULLISH
volume_ratio > normal
bearish_divergence = false
```

→ `HIGH_CONFIDENCE_BULLISH_MOMENTUM`

### Low Confidence Example

``` text
regime = TRANSITION
cci_9 > +100
cci_20 < 0
cci_40 < 0
volume_ratio = weak
```

→ `LOW_CONFIDENCE_SHORT_TERM_SPIKE`

------------------------------------------------------------------------

## 13. Risk Score Integration

CCI는 Risk Score에 직접 연결할 수 있다.

### Trend-Up Example

``` text
CCI > +100
→ Momentum Score: Positive

CCI > +200
→ Overheating Risk: Negative

Bearish Divergence
→ Reversal Risk: Negative
```

### Trend-Down Example

``` text
CCI < -100
→ Downside Momentum Risk: Negative for Long

CCI < -200
→ Capitulation/Rebound Risk: Positive for Rebound Watch
```

### Example

``` yaml
risk_adjustment:
  trend_up:
    cci_above_100: +0.10
    cci_above_200: -0.05
    bearish_divergence: -0.15

  trend_down:
    cci_below_minus_100: -0.10
    cci_below_minus_200: +0.05
    bullish_divergence: +0.15

  transition:
    confidence_multiplier: 0.50
```

실제 가중치는 백테스트를 통해 최적화해야 한다.

------------------------------------------------------------------------

## 14. Agent Decision Protocol

에이전트는 다음 순서로 판단한다.

### Step 1: Market Regime 확인

``` text
현재 국면은 무엇인가?

TREND_UP
TREND_DOWN
RANGE
TRANSITION
```

### Step 2: CCI 상태 확인

``` text
CCI Level
CCI Direction
CCI Slope
CCI Duration
```

### Step 3: 가격 구조 확인

``` text
Higher High / Higher Low
Lower High / Lower Low
Support
Resistance
Breakout
Breakdown
```

### Step 4: 확인 지표 평가

``` text
ADX
Volume Ratio
Higher Timeframe Trend
ML Probability
HMM Transition Probability
```

### Step 5: Divergence 평가

``` text
Bullish Divergence?
Bearish Divergence?
No Divergence?
```

### Step 6: Action Classification

가능한 결과:

``` text
STRONG_BUY_CANDIDATE
BUY_CANDIDATE
WATCH_FOR_LONG
HOLD
NO_ACTION
WATCH_FOR_SHORT
SELL_CANDIDATE
STRONG_SELL_CANDIDATE
REDUCE_RISK
```

------------------------------------------------------------------------

## 15. Output Schema

에이전트가 CCI 분석을 반환할 때 권장하는 형식:

``` json
{
  "indicator": "CCI",
  "primary_period": 9,
  "market_regime": "RANGE",
  "cci_state": "EXTREME_BEARISH",
  "cci_value": -145.2,
  "cci_direction": "RISING",
  "momentum_state": "DOWNSIDE_MOMENTUM_WEAKENING",
  "divergence": "BULLISH",
  "price_structure": "NEAR_SUPPORT",
  "volume_confirmation": "NORMAL",
  "higher_timeframe_alignment": "NEUTRAL",
  "signal_type": "MEAN_REVERSION_CANDIDATE",
  "action": "WATCH_FOR_LONG",
  "confidence": 0.72,
  "risk_flags": [
    "CCI_EXTREME",
    "REVERSAL_NOT_CONFIRMED"
  ],
  "reasoning": [
    "Market regime is RANGE",
    "CCI is below -100",
    "CCI is turning upward",
    "Price is near support",
    "Bullish divergence detected",
    "Reversal confirmation is still required"
  ]
}
```

------------------------------------------------------------------------

## 16. Anti-Patterns

다음 규칙은 사용하지 않는다.

### ❌ Fixed Buy Rule

``` text
CCI < -100 → BUY
```

### ❌ Fixed Sell Rule

``` text
CCI > +100 → SELL
```

### ❌ Extreme Reversal Assumption

``` text
CCI < -200 → Immediate BUY
CCI > +200 → Immediate SELL
```

### ❌ Zero-Line Overinterpretation

``` text
CCI crosses above 0 → Trend Reversal Confirmed
```

### ❌ Divergence as Immediate Reversal

``` text
Bearish Divergence → Immediate SELL
Bullish Divergence → Immediate BUY
```

------------------------------------------------------------------------

## 17. Practical Interpretation Summary

### 상승 추세

``` text
CCI 강세
→ 추세 지속 가능성

CCI 극단값
→ 추격 진입 주의

다이버전스
→ 추세 약화 경고
```

### 하락 추세

``` text
CCI 약세
→ 하락 지속 가능성

CCI 극단값
→ 반등 가능성 감시

다이버전스
→ 하락 약화 경고
```

### 횡보장

``` text
CCI 과매도
+ 지지선
+ 반전 확인
→ 매수 후보

CCI 과매수
+ 저항선
+ 하락 확인
→ 매도/익절 후보
```

### 전환 구간

``` text
CCI 신호 신뢰도 감소
→ 포지션 축소
→ 추가 확인
→ 보수적 의사결정
```

------------------------------------------------------------------------

## 18. Final Principle

> **CCI는 "현재 가격이 평균에서 얼마나 멀리 벗어났는가"를 측정하는
> 도구다.**
>
> **그 이탈이 추세 지속인지, 과열인지, 평균회귀 기회인지는 시장 국면이
> 결정한다.**

따라서 자동매매 에이전트의 올바른 판단 구조는 다음과 같다.

``` text
Market Regime
      ↓
CCI Momentum
      ↓
Price Structure
      ↓
Volume / Higher Timeframe
      ↓
Divergence
      ↓
ML / HMM Risk Filter
      ↓
Final Trading Decision
```

**CCI는 신호 생성기라기보다, 시장 국면 안에서 모멘텀을 해석하는 핵심
보조 모듈로 사용한다.**
