---
name: dominance
description: >-
  Explains crypto market dominance (e.g. Bitcoin share of total market cap),
  how it differs across data vendors, common regime narratives (BTC vs alts),
  and how to use it as a context filter rather than a standalone signal. Use
  when the user mentions dominance, BTC dominance, BTC.D, alt season, market
  cap share, capital rotation, or Korean terms 도미넌스, 비트 도미넌스.
---

# Dominance (crypto market share)

## 스킬 분류

- **대분류**: 시장 구조·맥락 (`market-structure`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user discusses **dominance**, **BTC.D**, **Bitcoin dominance**, **altcoin season**, **capital rotation**, or **도미넌스**.

## Definition (typical)

**Bitcoin dominance** (example):

\[
\text{BTC.D} = \frac{\text{BTC market cap}}{\text{Total crypto market cap}} \times 100\%
\]

- “Total” and “which assets count” **vary by provider** (top N coins only vs broad universe, inclusion of stablecoins, wrapped tokens, double-counting rules).
- **Altcoin dominance** or “ETH dominance” are analogous with a different numerator or universe.

Always tie numbers to a **named source and date** when comparing levels.

## Interpretation (narrative vs mechanics)

- **Rising BTC dominance** often read as flight-to-liquidity / risk-off within crypto or BTC outperforming alts on a relative basis—not automatically “BTC up in USD.”
- **Falling dominance** often read as alt risk-on or new issuance diluting the denominator; can coincide with BTC **up** or **down** in absolute terms.
- **Stablecoin market cap** growth/shrinkage changes the denominator and interpretation; dominance is not a pure “risk appetite” thermometer.

## Using dominance in strategy work

1. Treat as a **regime or context** variable (filters, position sizing tilt), not a sole entry trigger unless the user’s system defines one with tested rules.
2. Prefer **changes and velocity** (trend of dominance) over single static thresholds; widely cited “alt season” levels are **folk thresholds**, not universal constants.
3. For **multi-asset bots**, do not assume `BTC.D` from a chart matches your internal “total mcap” definition—align formulas with your data feed.

## Implementation / data notes

- **TradingView `BTC.D`** and **CoinGecko/CoinMarketCap dominance** can disagree; document which series you backtest on.
- If building from APIs: fetch BTC mcap and total mcap from the **same snapshot** and same **coin list** policy to avoid lookahead and inconsistent denominators.
- **Lookahead**: dominance published after the close of the window it summarizes; align bars with your signal timing.

## Response checklist

1. Ask or state **which dominance** (BTC vs ETH vs “alt”) and **data source**.
2. Distinguish **relative** (dominance) from **absolute** (USD price paths).
3. Note **limitations** (universe definition, stablecoins, methodology) when giving trading advice or code.
