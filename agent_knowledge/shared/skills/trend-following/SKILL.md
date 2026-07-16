---
name: trend-following
description: >-
  Guides systemic/mechanical Trend Following (CTA-style): channel breakouts
  (Donchian), time-series momentum, moving-average crossover systems,
  volatility-normalized entries, and portfolio diversification across markets.
  Contrasts with technical-trend (indicator/structure analysis) and mean-reversion.
  Use when the user mentions Trend Following, CTA, Donchian channel, breakout
  system, time-series momentum, Turtle rules, or Korean terms 추세추종,
  추세 추종, 추세 매매, 모멘텀 전략, 방향성 추종, CTA 전략.
---

# Trend Following 전략 (추세추종)

## 스킬 분류

- **대분류**: 전략 스타일 (`strategy-style`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user asks about **Trend Following**, **Trend Following 전략**, **추세추종**, **trend following**, **momentum rules**, **breakout systems**, or **riding the trend** (not **mean reversion** unless they compare both).

## Core idea

Profit from **persistent directional moves** by using **lagging** signals that confirm strength. Accept many small losses in chop for occasional large winners; edge often comes from **fat right tails** and diversification, not high win rate.

## Common signal families

1. **Moving-average / filter cross**: price vs MA, fast vs slow MA, MACD-style trend state. Simple; lags turns.
2. **Channel / Donchian / range breakout**: enter on N-period high/low break; classic CTA style. Strong in sustained trends; frequent false breaks in ranges.
3. **Time-series momentum**: rank or sign of return over lookback across assets; cross-sectional momentum is a portfolio variant.
4. **Regime filter**: e.g. ADX, volatility percentile, or dominance macro filter—**optional** gate to reduce trades in chop.

Always specify **timeframe**, **lookback N**, and **rebalance / re-eval** cadence.

## Risk and execution

- **Whipsaw**: costs and slippage dominate if signals flip often; widen filters or add **volatility-normalized** thresholds.
- **Giveback**: trends end sharply; use **stops** (ATR, structure), **trailing** exits, or **time stops** if no progress.
- **Correlation**: many trend systems load the same macro risk; diversify **markets** and **speeds** (fast vs slow trend).

## Sizing

- Risk per trade as fraction of equity or fixed **R**; scale with **volatility targeting** if comparing symbols.
- **Max leverage / margin** and **gap risk** matter for futures and perps.

## Backtest honesty

- Avoid **lookahead** (using same-bar close for entry without realistic fill model).
- Include **commissions, spread, slippage, funding** for held periods.
- Report **max drawdown** and **tail loss** months, not only CAGR.

## How to respond

1. Classify their setup into a **signal family** and restate parameters.  
2. Name **failure mode** (range markets, event reversals) and mitigations.  
3. If they ask for code, tie logic to **bar timing** and **order types** (stop vs stop-limit).

## Contrast (one line)

**Mean reversion** fades extremes to a slow anchor; **trend following** assumes extremes can extend. Mixing both on the same bar without rules causes conflicting signals—split regimes or portfolios if hybrid.
