---
name: sideways-filter
description: >-
  Guides detection and suppression of sideways/choppy market regimes to reduce
  false trend signals: SMA gap ratio, ADX threshold, Bollinger bandwidth
  contraction, Hurst exponent, and regime-switching logic between trend and
  range modes. Use when the user mentions sideways filter, chop filter,
  range detection, ADX filter, non-trending market, or Korean terms
  횡보장 필터, 횡보 감지, 추세 없음 필터, 박스권 감지, 횡보장 억제.
---

# 횡보장 감지 필터 (Sideways / Chop Filter)

## 스킬 분류

- **대분류**: 전략 스타일 (`strategy-style`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user wants to **suppress false signals** from a trend-following strategy in range-bound markets, or wants to **classify** market state as trending vs choppy before applying a directional rule.

## 핵심 개념

SMA 교차, 모멘텀 진입 등 **추세 추종 전략은 횡보장에서 반복적으로 손절**됩니다.
횡보장 필터는 이를 감지해 **진입 자체를 억제**함으로써 수수료·손절 비용을 절감합니다.

## 주요 필터 방법론

### 1. SMA 간격 비율 필터 (권장)

```python
# src/bot/strategy/engine.py 에 추가 예시
def is_sideways_sma_gap(snapshot, threshold=0.02) -> bool:
    """SMA20-SMA60 간격이 close 대비 threshold 미만이면 횡보로 판단"""
    gap_ratio = abs(snapshot.sma20 - snapshot.sma60) / snapshot.close
    return gap_ratio < threshold  # True = 횡보 → BUY 억제

# .env 파라미터
# SIDEWAYS_FILTER_ENABLED=true
# SIDEWAYS_SMA_GAP_PCT=0.02   # 2% 미만이면 횡보
```

**장점**: 단순, 기존 SMA 데이터 재활용, 추가 지표 불필요
**단점**: 추세 초기 신호도 일부 억제 가능

### 2. ADX 필터

```python
# ADX < 25: 추세 없음, ADX > 25: 추세 있음
def is_sideways_adx(adx14: float, threshold=25.0) -> bool:
    return adx14 < threshold
```

**장점**: 방향 무관 추세 강도 측정, 학문적으로 검증됨
**단점**: ATR 계산보다 복잡 (DM+, DM- 필요), 지연 있음

### 3. 볼린저 밴드 폭 수축 (Bollinger Bandwidth)

```python
# BB Width = (상단밴드 - 하단밴드) / 중간밴드
# 낮은 BW = 변동성 수축 = 횡보 또는 돌파 직전
bb_width_pct = (bb_upper - bb_lower) / bb_mid
is_sideways = bb_width_pct < bb_width_percentile_20  # 하위 20% = 횡보
```

**장점**: 변동성 수축 감지 우수
**단점**: 수축 후 추세 돌파(squeeze)와 구분 어려움

### 4. Hurst 지수

- `H > 0.5`: 추세 지속성 (Trending)
- `H ≈ 0.5`: 랜덤워크
- `H < 0.5`: 평균회귀 (Choppy)

**장점**: 통계적으로 엄밀
**단점**: 계산 복잡, 안정적인 추정에 많은 데이터 필요 (실전 적용 어려움)

## 필터 조합 권장

```
단순: SMA 간격 비율 (권장 — ADR-004 예정)
중간: SMA 간격 비율 + ADX
고급: SMA 간격 비율 + ADX + BB Width
```

여러 필터를 AND로 결합하면 **False Positive 감소** 효과가 있으나
**True Signal도 일부 억제**됨 → 백테스트로 임계값 검증 필수.

## 구현 패턴 (Feature Flag)

```python
# settings.py
sideways_filter_enabled: bool = Field(default=False, alias="SIDEWAYS_FILTER_ENABLED")
sideways_sma_gap_pct: float = Field(default=0.02, alias="SIDEWAYS_SMA_GAP_PCT")
sideways_adx_threshold: float = Field(default=25.0, alias="SIDEWAYS_ADX_THRESHOLD")

# strategy/engine.py 내 BUY 신호 처리
if settings.sideways_filter_enabled:
    if is_sideways_sma_gap(snapshot, settings.sideways_sma_gap_pct):
        return Signal.HOLD  # 횡보 감지 → BUY 억제
```

## 백테스트 검증 방법

- 2022년 5월~2023년 1월 (BTC 횡보·하락 구간): 필터 ON vs OFF 비교
- 2020년 3월~2021년 11월 (강세 추세 구간): 필터로 인한 진입 기회 감소 확인
- 지표: 거래 횟수 감소율, 총 수수료 절감, Sharpe 변화

## 주의사항

- **횡보 → 돌파 전환** 시 필터가 초기 진입을 막을 수 있음 (기회비용)
- 임계값은 자산별로 다름: BTC(저변동) vs 알트코인(고변동) 구분 필요
- 횡보장 필터는 **진입 억제**만; 보유 중 포지션 청산은 기존 Hard Stop/Trailing Stop 유지

## 관련 스킬 / ADR

- `trend-following`, `technical-trend`: 필터 대상 전략
- `market-regime-assessment`: 국면 평가 (더 넓은 프레임)
- ADR-004 (예정): 프로젝트에서 횡보장 필터 도입 결정
