---
name: grid-trading
description: >-
  Guides grid trading automation: price lattice design, inventory drift in trends,
  fee and min-size economics, spot vs perp basis and funding, and bot safety
  (bounds, kill switch, reconciliation). Use when the user mentions grid bot,
  grid strategy, range bot, ladder market making, or Korean terms 그리드 트레이딩,
  그리드 매매, 그리드 봇, 횡보 매매.
---

# Grid trading (그리드 트레이딩)

## 스킬 분류

- **대분류**: 전략 스타일 (`strategy-style`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user places **layered buy/sell limit orders** between **lower** and **upper** price bounds to harvest **oscillations**—typically in **range-bound** or mean-reverting markets.

## Design choices

1. **Geometry**: equal **arithmetic** spacing in price vs **geometric** / log spacing; affects fill density at lows vs highs.
2. **Bounds**: hard **min/max** of the grid; behavior when price **exits** (pause, extend, close inventory—must be defined).
3. **Sizing**: flat qty per level vs **pyramid**; cap **max inventory** and **quote notional**.
4. **Asymmetry**: biased grid (more buys below mid) if intentionally accumulating or distributing.

## Failure modes

- **Strong trend**: one-sided fills → **inventory stack** and **unbounded** exposure unless capped.
- **Gaps** through many levels: instant large position; need **max steps per event** or **post-only** + cancel rules.
- **Fees**: many small round-trips; **edge per grid cell** must exceed **round-trip cost**.
- **Perps**: **funding** and **liquidation** distance change PnL vs spot grid mental model.

## Bot / implementation checklist

- **Idempotent** order placement; recover from **partial fills** and **restarts** by reconciling exchange state.
- **Kill switch** on drawdown, API errors, or stale price feed.
- **Min notional / lot step** per level; skip levels that violate exchange rules.
- Log **inventory**, **avg entry**, and **distance to liquidation** (if perp).

## How to respond

1. Require **range**, **number of grids**, **qty rule**, and **exit-on-breakout** policy.  
2. Give **fee breakeven** intuition (levels × turnover).  
3. Contrast with **mean reversion** (`mean-reversion`) as **idea**—grid is an **execution** pattern that can implement range harvesting but carries **inventory tail risk**.
