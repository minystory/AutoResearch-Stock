---
name: momentum-crash-protection
description: >-
  Guides protection against momentum crashes and sharp trend reversals:
  time-series momentum drawdown stops, volatility scaling for position
  sizing, cross-asset correlation spike detection, and reversal pattern
  filters (e.g., gap-up/down exhaustion, volume climax). Use when the
  user mentions momentum crash, trend reversal protection, crash defense, or
  Korean terms 모멘텀 크래시, 급반전 방어, 추세 반전 위험, 낙폭 방어.
---

# 모멘텀 크래시 방어 (Momentum Crash Protection)

## 스킬 분류

- **대분류**: 리스크·체결 (`risk-execution`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user wants to protect a **trend-following or momentum portfolio** from sudden, sharp reversals that wipe out accumulated gains (often called "Momentum Crashes").

## 핵심 개념

모멘텀 전략은 추세가 지속될 때 큰 수익을 주지만, 추세가 정점에 도달한 후 반전될 때 가장 큰 타격을 입습니다. 특히 약세장 직후의 급격한 반등이나, 강세장 끝물에서의 투매 구간에서 발생합니다.

## 방어 메커니즘

### 1. 변동성 스케일링 (Volatility Scaling)
시장의 변동성이 급증하면 자동으로 포지션 크기를 줄입니다.
- **로직**: `Target_Risk / Market_Volatility`
- **효과**: 불확실성이 큰 구간에서 노출도를 낮춰 절대적인 손실 금액을 방어합니다.

### 2. 추세 이격 필터 (Extension Filter)
가격이 장기 이동평균선(예: SMA200)이나 최근 저점 대비 과도하게 상승했을 때 신규 진입을 금지합니다.
- **지표**: 볼린저 밴드 상단 이탈, RSI 80 이상, 이동평균 이격도(Envelopes).

### 3. 상관관계 스파이크 감지
평소에 따로 움직이던 자산들이 갑자기 동시에 하락하기 시작하면 시장 전체의 유동성 위기 신호일 수 있습니다.
- **대응**: 전체 포지션의 현금화 또는 Failsafe 모드 진입.

### 4. 거래량 클라이맥스 (Volume Climax)
추세가 지속되다가 역대급 거래량이 터지며 긴 꼬리를 남기는 캔들이 발생하면 "추세 소멸"의 신호로 간주합니다.

## 프로젝트 구현 제안

```python
# settings.py
momentum_crash_filter_enabled: bool = Field(default=True, alias="MC_FILTER_ENABLED")
max_dist_from_sma60: float = Field(default=0.4, alias="MAX_DIST_FROM_SMA60") # 40% 이격 시 매수 금지

# strategy/engine.py
if settings.momentum_crash_filter_enabled:
    dist = (snapshot.close - snapshot.sma60) / snapshot.sma60
    if dist > settings.max_dist_from_sma60:
        return Signal.HOLD # 너무 과열됨
```

## 관련 스킬

- `trend-following`: 추세 전략의 한계 이해
- `atr`: 변동성 기반 손절 설정
- `market-regime-assessment`: 과열 국면 감지
