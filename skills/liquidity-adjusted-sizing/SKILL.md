---
name: liquidity-adjusted-sizing
description: >-
  Guides position sizing adjusted for market liquidity: volume-constrained
  sizing (max fraction of daily volume), bid-ask spread impact, market
  impact model, and combining with volatility-based sizing. Use when the
  user mentions liquidity sizing, volume constraint, market impact, thin
  market, or Korean terms 유동성 조정 사이징, 거래대금 기반 포지션, 슬리피지 방어.
---

# 유동성 조정 사이징 (Liquidity-Adjusted Sizing)

## 스킬 분류

- **대분류**: 리스크·체결 (`risk-execution`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user is trading **altcoins or thin markets** where their order size is significant relative to daily volume, or when they want to minimize **slippage and market impact**.

## 핵심 개념

ATR 기반 사이징은 변동성은 고려하지만 **"내가 이 물량을 시장가로 던졌을 때 가격이 얼마나 밀릴 것인가"**는 고려하지 않습니다. 유동성 조정 사이징은 거래대금을 기준으로 포지션 상한선을 설정합니다.

## 주요 규칙 (Heuristics)

### 1. 일일 거래대금 제한 (Participation Cap)
내 주문 크기가 해당 종목 일일 평균 거래대금(ADTV)의 일정 비율을 넘지 않게 합니다.
- **권장 상한**: ADTV의 0.1% ~ 1% 이내 (전략의 시급성에 따라 다름).
- **공식**: `Max_Notional = ADTV_20 * 0.01`

### 2. 호가 스프레드 패널티
호가창의 스프레드(매수-매도 호가 차이)가 넓은 종목은 진입 단계에서 이미 손실을 보고 시작하므로, 이를 사이징에 반영합니다.
- **로직**: 스프레드가 평소보다 넓으면 비중을 비례해서 축소.

### 3. 시장 충격 모델 (Market Impact)
주문량이 많을수록 가격이 지수적으로 밀리는 것을 모델링하여 최적의 분할 주문 주기와 크기를 결정합니다.

## 프로젝트 연계

현재 리스크 엔진에 유동성 상한을 추가하는 예시:

```python
# src/bot/risk/engine.py
def liquidity_constrained_weight(target_weight, snapshot, cfg):
    # 20일 평균 거래대금 (KRW)
    adtv = snapshot.vol_ma20 * snapshot.close 
    # 내 자본 대비 ADTV 0.5% 상한액 계산
    max_notional = adtv * 0.005
    max_weight_by_liquidity = max_notional / cfg.paper_equity_krw
    
    # ATR 기반 비중과 유동성 기반 상한 중 작은 값 선택
    return min(target_weight, max_weight_by_liquidity)
```

## 관련 스킬

- `atr`: 변동성 기반 사이징과 병합
- `split-orders`: 유동성 문제 해결을 위한 분할 실행
- `fixed-risk`: 기본 리스크 관리 원칙
