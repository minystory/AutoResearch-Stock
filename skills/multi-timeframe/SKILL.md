---
name: multi-timeframe
description: >-
  Guides multi-timeframe analysis (MTF): higher-timeframe bias filtering,
  entry on lower timeframe alignment, timeframe hierarchy rules, and
  implementation pitfalls (lookahead, bar alignment, no-signal gaps).
  Use when the user mentions multi-timeframe, HTF bias, 4H daily alignment,
  timeframe confluence, or Korean terms 멀티 타임프레임, 상위 타임프레임 필터,
  타임프레임 정렬.
---

# 멀티 타임프레임 분석 (Multi-Timeframe Analysis)

## 스킬 분류

- **대분류**: 전략 스타일 (`strategy-style`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user wants to **confirm a trend on a higher timeframe (HTF)** before executing on a **lower timeframe (LTF)**, or when they want to implement **timeframe confluence** rules to reduce noise.

## 핵심 개념

단일 타임프레임(예: 1시간봉)의 신호는 더 큰 추세(예: 일봉)에 역행할 때 실패할 확률이 높습니다. 멀티 타임프레임 분석은 **"큰 흐름이 우호적일 때만 작은 흐름의 진입 신호를 수락"**하는 계층적 필터링 기법입니다.

## 권장 계층 구조 (Hierarchy)

| 역할 | 타임프레임 (예시) | 용도 |
|------|-------------------|------|
| **HTF (Bias)** | 일봉 (Daily) | 전체적인 추세 방향(롱/숏/관망) 결정 |
| **Intermediate** | 4시간봉 (4H) | 중간 추세 확인 및 지지/저항 레벨 설정 |
| **LTF (Entry)** | 1시간봉 (1H) | 구체적인 진입 타점(Trigger) 포착 |

## 구현 시 주의사항 (Lookahead Bias 방지)

가장 흔한 오류는 **"아직 마감되지 않은 상위 타임프레임의 봉"** 데이터를 사용하여 백테스트 성과를 부풀리는 것입니다.

1. **마감 데이터만 사용**: 일봉 지표는 오늘의 종가가 확정된 후(다음 날 09:00 KST)에만 4시간봉 전략의 필터로 사용할 수 있습니다.
2. **정렬(Alignment)**: 하위 타임프레임의 6개 봉(4H 기준)이 상위 타임프레임 1개 봉(Daily)과 시간적으로 어떻게 매칭되는지 정확히 모델링해야 합니다.

## 프로젝트 연계

### MarketSnapshot 확장

4시간봉 데이터를 일봉 시스템에 통합하는 예시:

```python
# src/bot/data/market.py
@dataclass
class MarketSnapshot:
    symbol: str
    close: float
    # 일봉 지표 (기존)
    sma20_d: float
    # 4시간봉 지표 (확장)
    sma20_4h: float
    rsi14_4h: float
```

### 전략 로직 (Confluence)

```python
# src/bot/strategy/engine.py
def generate_daily_signal(snapshot):
    # HTF Bias: 일봉이 SMA20 위에 있을 것
    htf_bullish = snapshot.close > snapshot.sma20_d
    
    # LTF Trigger: 4시간봉 RSI가 과매도 구간 탈출
    ltf_trigger = snapshot.rsi14_4h > 30 and prev_snapshot.rsi14_4h <= 30
    
    if htf_bullish and ltf_trigger:
        return Signal.BUY
    return Signal.HOLD
```

## 관련 스킬

- `technical-trend`: 지표 기반 추세 확인
- `trend-following`: 추세 추종 원칙
- `market-regime-assessment`: 시장 국면 판단
