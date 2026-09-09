---
name: funding-rate-strategy
description: >-
  Guides use of perpetual futures funding rates as a market sentiment and
  contrarian signal: funding mechanics, cumulative funding as crowding proxy,
  extreme positive/negative funding as fade signals, basis vs funding
  distinction, and cross-exchange divergence. Use when the user mentions
  funding rate, perp funding, basis, cash-and-carry, or Korean terms
  펀딩비, 펀딩 레이트, 무기한 선물, 베이시스, 캐리 트레이드.
---

# 펀딩비 전략 (Funding Rate Strategy)

## 스킬 분류

- **대분류**: 시장 구조·맥락 (`market-structure`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user wants to use **perpetual futures funding rates** to gauge market sentiment, identify **crowded trades**, or generate **contrarian entry/exit** signals for spot or futures bots.

## 핵심 개념

펀딩비는 무기한 선물 가격을 현물 가격에 맞추기 위해 롱과 숏 포지션 사이에서 교환되는 비용입니다.
- **양수(+) 펀딩비**: 롱 포지션이 많음 (롱이 숏에게 지불) → 시장 낙관 / 과열
- **음수(-) 펀딩비**: 숏 포지션이 많음 (숏이 롱에게 지불) → 시장 비관 / 공포

## 전략적 활용법 (현물 봇 기준)

### 1. 매수 필터 (Overcrowding 방지)
펀딩비가 극단적으로 높을 때(예: 바이낸스 기준 0.05%~0.1%/8h 이상)는 시장이 과열되어 "롱 포지션이 너무 무거운" 상태입니다. 이때는 신규 매수를 억제하여 단기 조정 리스크를 피합니다.

### 2. 역추세 매수 신호 (Panic Bottom 포착)
가격이 하락하면서 펀딩비가 음수로 깊게 전환될 때(예: -0.05% 이하)는 숏 포지션의 항복이나 패닉 셀링이 정점에 달했을 가능성이 높습니다. 이는 강력한 평균 회귀(Mean Reversion) 매수 타점이 될 수 있습니다.

### 3. 청산 벽 예측
높은 펀딩비가 유지되다가 가격이 꺾이기 시작하면, 레버리지 롱 포지션의 연쇄 청산(Long Squeeze)이 발생할 확률이 높습니다. 이를 선행 지표로 활용하여 익절 타이트닝을 수행합니다.

## 데이터 소스 및 주의사항

- **주요 소스**: Binance, Bybit, OKX 등 글로벌 선물 거래소 API.
- **업비트/빗썸 적용**: 국내 거래소는 현물만 있지만, 글로벌 펀딩비는 국내 가격에도 즉각적인 영향을 미칩니다.
- **지연 시간**: 펀딩비는 보통 8시간마다 정산되지만, **실시간 펀딩비(Predicted Funding)**를 확인하는 것이 더 빠릅니다.

## 프로젝트 연계 예시

```python
# settings.py
funding_filter_enabled: bool = Field(default=False, alias="FUNDING_FILTER_ENABLED")
max_funding_threshold: float = Field(default=0.0005, alias="MAX_FUNDING_THRESHOLD") # 0.05%

# main.py 또는 strategy/engine.py
if settings.funding_filter_enabled:
    ext_funding = market_data.get_external_funding("BTC")
    if ext_funding > settings.max_funding_threshold:
        logger.warning(f"High funding detected ({ext_funding}), suppressing buy.")
        continue
```

## 관련 스킬

- `market-regime-assessment`: 시장 심리 판단
- `on-chain-metrics`: 거래소 유입/유출과 결합 분석
- `mean-reversion`: 음수 펀딩비 기반 역추세 매매
