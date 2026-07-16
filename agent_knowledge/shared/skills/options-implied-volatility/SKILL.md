---
name: options-implied-volatility
description: >-
  Guides use of implied volatility (IV) from options markets as a regime
  filter: VIX for equities, Deribit IV for crypto, IV percentile, term
  structure (contango/backwardation), and vol-of-vol; distinguishes realized
  vs implied and event premium. Use when the user mentions IV, implied vol,
  VIX, Deribit IV, options sentiment, vol regime, or Korean terms 내재변동성,
  옵션 변동성, VIX, 변동성 체제.
---

# 옵션 내재변동성 분석 (Options Implied Volatility)

## 스킬 분류

- **대분류**: 시장 구조·맥락 (`market-structure`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user wants to use **Implied Volatility (IV)** or **VIX-style indices** to identify market fear, predict volatility expansion/contraction, or set dynamic stop-loss distances.

## 핵심 개념

- **실현 변동성 (RV)**: 과거 가격 데이터를 바탕으로 계산된 실제 변동성.
- **내재 변동성 (IV)**: 옵션 가격에 녹아있는 시장 참여자들의 **미래 변동성 예측치**. 보통 공포가 클수록 IV가 상승합니다.

## 주요 지표 및 지침

### 1. IV Percentile (IVP)
현재 IV가 지난 1년 중 어느 위치에 있는지 백분위로 계산합니다.
- **IVP < 20%**: 변동성 수축 국면. 폭풍 전야일 수 있으며, 추세 돌파 전략에 유리.
- **IVP > 80%**: 변동성 과열 국면. 공포가 극에 달했거나 이벤트 직전. 평균 회귀 전략에 유리.

### 2. IV Term Structure (기간 구조)
단기 IV와 장기 IV의 관계를 봅니다.
- **Contango (단기 < 장기)**: 일반적인 상태. 시장이 평온함.
- **Backwardation (단기 > 장기)**: 현재 시점에 예기치 못한 충격 발생. 리스크 오프 신호.

### 3. 크립토 VIX (DVOL)
Deribit 등에서 제공하는 비트코인 변동성 지수(DVOL)를 활용합니다.
- DVOL 급등 = 시장의 급격한 가격 하방 리스크 헤징 수요 증가.

## 전략적 활용법

- **리스크 오프 필터**: IV가 특정 임계값을 넘거나 급격히 상승(IV Spike)할 때 신규 매수 중단.
- **동적 사이징**: IV가 높을수록 포지션 크기를 줄여 총 리스크(Value at Risk) 유지.
- **스탑로스 조정**: 고변동성 국면에서는 ATR 배수를 높여 불필요한 스탑 헌팅 방지.

## 관련 스킬

- `atr`: 실현 변동성 기반 스탑 설정
- `market-regime-assessment`: 변동성 국면 판단
- `funding-rate-strategy`: 심리 지표 결합
