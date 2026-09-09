---
name: vaa
description: >-
  Guides Vigilant Asset Allocation (VAA) style tactical rotation: aggressive vs
  defensive universes, crash or breadth-style canaries, monthly rebalance
  cadence, and implementation caveats without binding to a single vendor's
  exact parameter set. Includes crypto application notes. Use when the user
  mentions VAA, Vigilant Asset Allocation, canary assets, tactical ETF rotation,
  or Korean terms VAA, 비질런트, 자산배분 전환, 방어 모드.
---

# VAA — Vigilant Asset Allocation (개념 스킬)

## 스킬 분류

- **대분류**: 배분·로테이션 (`allocation-rotation`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user asks about **VAA**, **Vigilant Asset Allocation**, **canary-based** rotation between **risk-on** and **risk-off** sleeves, or **monthly tactical** multi-asset models in that family.

## Core pattern (abstract)

1. **Canary / crash filter**: short-horizon momentum or return signs on a **small set** of sentinel assets; if "bad," switch the portfolio to a **defensive** basket.
2. **Otherwise**: hold an **aggressive** basket chosen by **momentum rank** among a broader risky set (exact ETFs and ranks are **strategy-specific**—confirm source).
3. **Cadence**: typically **monthly** signals; align **trade date** (end of month, next open, etc.) for reproducible backtests.

Do **not** present one copyrighted parameter recipe as universal unless the user supplied that recipe.

## Implementation checklist

- List **aggressive tickers**, **defensive tickers**, **canary tickers**, **lookbacks**, and **tie-break** rules.
- Use **total return** indices where the published method does; document **currency**.
- Model **spread**, **commissions**, and **ETF premiums** for crisis months.

## Pitfalls

- **Publication decay** and **crowding** in popular tactical recipes.
- **Canary false positives** in sharp V-reversals vs **false negatives** in grind-downs.
- **Asset substitution** (changing ETF for "similar" exposure) breaks historical comparability.

## How to respond

1. Ask for **the exact rule set** they follow (blog, book, spreadsheet).
2. Map it to **state machine** (filter → rank → hold).
3. Compare to **Dual Momentum** (`dual-momentum`) if they conflate—dual is often **two risky** + cash filter; VAA is often **multi-asset + canaries**.

## 크립토 적용 시 주의사항

VAA를 암호화폐 자산에 적용하거나 크립토를 포트폴리오에 편입할 때:

### 크립토를 공격형 유니버스에 추가하는 경우

| 항목 | 주의사항 |
|------|----------|
| **카나리아 선택** | BTC가 공격형이면서 동시에 카나리아가 되면 순환 참조. BTC 도미넌스나 USDT 도미넌스를 카나리아로 분리 고려 |
| **모멘텀 계산** | 크립토 월간 변동성(30~80%)이 주식(3~8%)보다 압도적으로 커서 모멘텀 점수 왜곡 발생 |
| **방어형 자산** | 달러 기준: USDT/USDC, 원화 기준: KRW 현금 (T-bill 대체재 없음) |
| **리밸런싱 비용** | 업비트 0.05%, 빗썸 0.25%이며 잦은 전환 시 누적 손실 |

### 크립토 전용 VAA 변형

BTC를 카나리아로, 알트코인을 공격형으로 사용하는 변형:
- **카나리아**: `BTC.close < BTC.SMA20` → 전체 방어 모드 (ADR-003 참조)
- **공격형**: 모멘텀 상위 N개 알트코인
- **방어형**: KRW 현금 보유

이 패턴은 이미 프로젝트의 `DYNAMIC_CASH_BUFFER_ENABLED` 설정과 유사하므로,
해당 파라미터 조정으로 VAA 효과를 일부 구현 가능.
