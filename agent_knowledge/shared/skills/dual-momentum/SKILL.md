---
name: dual-momentum
description: >-
  Guides Dual Momentum-style dynamic allocation: relative momentum between risky
  assets and absolute momentum vs a cash/T-bill benchmark, typical lookbacks,
  monthly decision cadence, and crash-filter caveats. Includes crypto application
  notes (KRW cash substitute, 24h market, no T-bill equivalent). Use when the
  user mentions Dual Momentum, Antonacci momentum, absolute and relative momentum,
  12-month momentum rotation, or Korean terms 듀얼 모멘텀, 이중 모멘텀,
  절대 모멘텀 상대 모멘텀, 현금 스위치.
---

# Dual Momentum (듀얼 모멘텀)

## 스킬 분류

- **대분류**: 배분·로테이션 (`allocation-rotation`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user combines **relative momentum** (pick the stronger risky asset) with **absolute momentum** (if the winner beats T-bills / cash proxy, invest; else defensive).

## Logic (generic state machine)

1. **Relative**: rank two (or more) risky candidates by past return over **lookback L** (often ~12 months; variants skip recent month to reduce reversal noise).
2. **Absolute**: if the selected asset's return over the same (or aligned) window **≤** the T-bill / short Treasury proxy return → move to **defensive** (cash, T-bills, ultra-short bonds—per user rule).
3. **Re-evaluate** on a fixed calendar (commonly **month-end**); apply **transaction cost** and **trade delay** in backtests.

Always write **L**, **skip month rule**, **defensive instrument**, and **rebalance day** explicitly—results are sensitive.

## Pitfalls

- **Parameter sensitivity** around 10–12 month lookbacks; test **OOS** and **subperiods**.
- **Stale defensive** periods in strong recoveries can lag; **whipsaw** at trend turns.
- **Asset choice** (US vs international, credit vs pure bill) changes absolute filter outcomes.
- **Tax** on monthly flips in taxable accounts.

## How to respond

1. Draw the **decision tree** in plain language.
2. Separate **data series** (total return vs price return) for indices.
3. If backtest code: enforce **no lookahead** (signal at close T, trade at T+1 open or next month open per spec).

## Contrast

- **All Weather** (`all-weather`): mostly **static** sleeves.
- **VAA** (`vaa`): often **multi-asset tactical** with **crash indicators**—related family but not identical to classic dual momentum.

## 크립토 적용 시 주의사항

전통 주식/ETF 기준으로 설계된 듀얼 모멘텀을 암호화폐에 적용할 때:

| 구분 | 전통 자산 | 크립토 적용 시 |
|------|-----------|---------------|
| **T-bill 대체** | 단기국채 수익률 | 원화 예금금리 또는 USDT 스테이킹 수익률 |
| **방어 자산** | 단기채권/현금 | KRW 현금 (업비트/빗썸 대기자금) |
| **리밸런싱 시점** | 월말 | 월말 or 주말 (24시간 시장이므로 타이밍 영향 적음) |
| **수익률 계산** | 배당 포함 총수익 | 가격 수익률만 (배당 없음) |
| **월간 변동성** | 3~8% | 30~80% (lookback 기간 단축 검토 필요) |

**크립토 특수 위험**:
- 월간 변동성이 극단적으로 커서 12개월 lookback이 과거 사이클에 과적합될 수 있음
- 절대 모멘텀 기준(T-bill 초과)이 크립토에서는 항상 통과하거나 항상 실패하는 편향 발생 가능
- 교환 수수료(0.05~0.25%)가 잦은 전환 시 누적 비용으로 작용

**권장**: 전통 자산 포트폴리오의 크립토 비중 결정에만 적용하고,
크립토 내부 종목 선택은 `trend-following` 또는 `technical-trend` 스킬 활용.
