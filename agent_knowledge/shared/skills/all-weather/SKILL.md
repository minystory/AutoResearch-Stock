---
name: all-weather
description: >-
  Guides All Weather-style static multi-asset allocation: typical sleeve roles
  (growth, deflation, inflation, recession hedges), periodic rebalancing,
  leverage and duration risks, and variants across data vendors. Includes
  crypto application notes for multi-asset portfolios. Use when the user
  mentions All Weather portfolio, risk parity lite, permanent portfolio cousins,
  or Korean terms 올웨더, 올웨더 포트폴리오, 정적 자산배분, 올시즌.
---

# All Weather portfolio (올웨더)

## 스킬 분류

- **대분류**: 배분·로테이션 (`allocation-rotation`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user asks about **올웨더**, **All Weather**, **broad static mix** of stocks + bonds + real assets + commodities for **regime diversification** (not monthly tactical rotation like VAA—see `vaa` skill).

## Core idea (conceptual)

Hold **multiple economic environments** in one portfolio: growth (equities), falling growth / disinflation (long bonds), inflation (commodities / TIPS / gold per variant), stress diversification through **low correlation** sleeves—not market timing.

**Exact weights** differ by author and fund; do not invent a single "canonical" percent. Ask which **implementation** they mean (classic Dalio interview mix, retail ETF clone, fund fact sheet).

## Implementation checklist

1. **Universe**: which ETFs/funds per sleeve; tax location (qualified vs taxable).
2. **Rebalance**: calendar (e.g. quarterly) vs **band**-based; tax and transaction costs.
3. **Leverage**: some retail versions use modest leverage on bonds—**margin** and **rate** risk explode if misunderstood.
4. **Duration**: long bonds dominate volatility in many clones; **convexity** helps in crashes but hurts in sharp rate rises.

## Risks and caveats

- **Simultaneous** stock–bond drawdowns occur (e.g. inflation shock); "weather" is **probabilistic**, not guaranteed each year.
- **Commodity roll** and **gold** tracking error vs spot.
- **Home bias** and **currency** hedging choices change results.

## 크립토 적용 시 주의사항

전통 자산 위주의 올웨더 포트폴리오에 암호화폐(비트코인)를 편입하거나, 크립토 네이티브 올웨더를 구성할 때 고려사항:

| 구분 | 주의사항 |
|------|----------|
| **비트코인 편입 비중** | 전통적인 금(Gold) 비중의 일부(예: 전체 포트의 1~5%)를 할당하여 "디지털 금" 역할 및 인플레이션 헤지(수익률 부스터) 효과 기대. |
| **상관관계 변화** | 크립토는 초기에는 비상관 자산이었으나, 점차 나스닥 등 위험자산과 동조화(Coupling)되는 경향이 있음 (`stock-crypto-correlation` 스킬 참조). |
| **리밸런싱 밴드** | 크립토의 극심한 변동성으로 인해 정기 리밸런싱보다는 **밴드 기반(Tolerance Band) 리밸런싱**(비중이 ±20% 벗어날 때)이 유리할 수 있음. |
| **안전 자산 (Deflation)**| 크립토 생태계 내부만으로 구성할 경우, 장기채(TLT)의 역할을 대체할 자산이 없음. 스테이블코인(USDC/USDT) 예치 수익률(DeFi 또는 거래소)을 활용해야 하나 디페깅 리스크 존재. |

## How to respond

1. Restate **sleeves** and **rebalance rule** the user wants.
2. Compare **vol contribution** per sleeve if they ask "why did it draw down."
3. If coding a backtest: fix **dividend**, **roll**, and **rebalance lag** assumptions.
4. If incorporating crypto: specify the role (growth vs inflation hedge) and cap the maximum allocation due to high volatility.
