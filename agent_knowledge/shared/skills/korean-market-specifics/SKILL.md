---
name: korean-market-specifics
description: >-
  Guides trading on Korean crypto exchanges (Upbit, Bithumb): KRW premium
  (kimchi premium), Korean regulatory events, trading hours specifics,
  exchange API quirks, KRW cash as safe haven vs stablecoins, and tax
  implications for KRW crypto trading. Use when the user mentions Upbit,
  Bithumb, KRW market, kimchi premium, or Korean terms 업비트, 빗썸, 김치프리미엄,
  원화마켓, 한국 거래소.
---

# 한국 시장 특수성 (Korean Market Specifics)

## 스킬 분류

- **대분류**: 시장 구조·맥락 (`market-structure`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user is specifically targeting **Upbit or Bithumb** markets and needs to account for localized factors like the Kimchi Premium, specific trading hours, or exchange-specific API limitations.

## 핵심 개념

한국 암호화폐 시장은 글로벌 시장과 격리된 **"폐쇄적 유동성"** 특성을 가집니다. 이는 기회(프리미엄 차익)와 위험(국내 거래소 단독 투매)을 동시에 제공합니다.

## 주요 고려 사항

### 1. 김치 프리미엄 (Kimchi Premium)
해외(Binance 등) 가격 대비 국내 가격의 이격입니다.
- **프리미엄 상승**: 국내 매수세 과열 → 단기 고점 징후.
- **프리미엄 하락/역프**: 국내 패닉 셀링 → 단기 저점 징후.
- **대응**: 프리미엄이 10% 이상으로 벌어지면 신규 매수 극도로 주의.

### 2. 거래소 API 특성 (Upbit/Bithumb)
- **주문 속도 제한**: 업비트는 초당 주문 수(Order Rate Limit)가 엄격함. 대량 분할 주문 시 큐 관리 필요.
- **정산 시각**: 한국 시간(KST) 오전 09:00에 일봉이 갱신됨. 이때 거래량이 폭발하며 변동성이 큼.

### 3. 현금 버퍼 (KRW)
해외 거래소는 현금 자산을 USDT 등 스테이블코인으로 보유하지만, 국내는 **실제 원화(KRW)**로 보유합니다. 이는 스테이블코인의 디페깅 리스크가 없다는 장점이 있습니다.

### 4. 상장 폐지 및 유의 종목 (K-Coins)
국내 거래소에만 상장된 종목(김치코인)은 유동성이 낮고 거래소 공지 한 번에 -90%가 발생할 수 있습니다.
- **리스크 관리**: 유니버스에서 글로벌 상장 종목(BTC, ETH, SOL 등) 비중을 높게 설정할 것.

## 관련 스킬

- `dominance`: 비트코인 도미넌스와의 관계
- `sentiment-analysis`: 국내 커뮤니티 심리 결합
- `risk-execution`: 한국 시장 변동성에 맞는 스탑 설정
