---
name: factor-quant
description: >-
  Guides factor-based quantitative strategies: common factor families (value,
  momentum, quality, low-vol, size), ranking and z-score combination, long-short
  vs long-only, neutralization, portfolio construction, and research hygiene
  (point-in-time data, survivorship, costs). Includes crypto-specific factor
  extensions (funding, on-chain activity, NVT). Use when the user mentions
  factor investing, multi-factor models, style tilts, alpha factors, smart beta,
  crypto factors, or Korean terms 팩터 전략, 퀀트 전략, 멀티팩터, 팩터 투자, 스마트베타.
---

# Factor (quant) strategies (팩터 · 퀀트)

## 스킬 분류

- **대분류**: 배분·로테이션 (`allocation-rotation`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user discusses **systematic** signals built from **cross-sectional** or **time-series** characteristics (value, momentum, quality, etc.), **ranking portfolios**, **long–short** books, or **factor exposure** management—not single-name discretionary narratives unless they ask to formalize one.

## What a "factor" means here

A **factor** is a **small set of interpretable** variables that explain average returns or are used to **tilt** a portfolio (e.g. cheap vs expensive, strong vs weak past returns). Implementation is usually **rules-based** and **rebalanced** on a calendar.

## Common factor families — 주식 (전통 자산)

- **Value**: high earnings yield, low price-to-book, composite value.
- **Momentum**: 6–12m return skipping recent month, risk-adjusted trend variants.
- **Quality**: profitability, stability of earnings, low leverage, high margins.
- **Low volatility / low beta**: defensive tilt; watch **interest-rate** and **crowding** sensitivity.
- **Size**: small-cap premium (weaker post-publication); handle **liquidity**.
- **Carry** (rates, FX, commodities): roll yield, funding spreads—**not** equity-style but same workflow.

Combine factors with **explicit weights** (linear score) or **hierarchical** rules (e.g. quality screen then value rank).

## 크립토 팩터 (선택적 확장)

암호화폐 시장에서 활용 가능한 팩터 (주식 팩터와 별개로 연구됨):

| 팩터 | 정의 | 해석 |
|------|------|------|
| **모멘텀** | 1~3개월 가격 수익률 (주식보다 단기) | 크립토는 추세 지속성이 강함 |
| **네트워크 가치** | NVT Ratio = 시총 / 일일 전송량 | 낮을수록 저평가 (주식 PER 유사) |
| **온체인 활동** | 활성 주소 수 성장률 | 사용자 성장 = 가치 성장 프록시 |
| **펀딩비** | 선물 펀딩비 평균 | 양수 극단 = 롱 과집중 → 역추세 신호 |
| **거래소 유출입** | 순유출량 (거래소 → 개인지갑) | 순유출 = 장기 보유 의도 |
| **스테이블 비율** | 스테이블코인 시총 / 크립토 시총 | 높을수록 잠재 매수력 |
| **고래 집중도** | 상위 100지갑 보유 비율 | 집중도 증가 = 분배 위험 |

**주의**: 크립토 팩터는 대부분 **발표 후 성과 감소**가 빠르고, 사이클에 따라 효과가 역전됨.

## Portfolio construction (typical workflow)

1. **Universe**: liquid enough for turnover; define **inclusion** rules.
2. **Signal**: winsorize outliers, **z-score** per cross-section (often per industry/date).
3. **Neutralization**: regress or rank within **industry**, **size** buckets, or **beta** neutrals for long–short.
4. **Weights**: equal top/bottom deciles, **dollar-neutral** L/S, or **optimization** with risk model + constraints (max weight, turnover cap).
5. **Rebalance**: weekly/monthly; model **delay** between signal date and trade date.

## Research hygiene (must mention when relevant)

- **Point-in-time (PIT)** fundamentals: no **lookahead** from restated filings.
- **Survivorship** and **delisting** returns in backtests.
- **Microstructure**: open/close vs VWAP assumptions; **short availability** and **borrow cost** for L/S.
- **Multiple testing**: many tried factors inflate apparent significance—**out-of-sample** and **simple** hypotheses help.

## Risks and caveats

- **Crowding** and **valuation** of the factor itself (cheap can get cheaper).
- **Regime shifts**: momentum crashes, value drawdowns.
- **Capacity**: turnover vs AUM; **impact** dominates at scale.

## How to respond

1. Ask or state **universe**, **frequency**, **horizon**, and **long-only vs L/S**.
2. Specify **signal definition** and **neutralization** in reproducible steps.
3. Call out **data PIT**, **costs**, and **risk constraints** before claiming edge.
4. 크립토 팩터라면 **사이클 단계**와 **데이터 제공자**를 함께 명시.
