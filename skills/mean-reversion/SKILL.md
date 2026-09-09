---
name: mean-reversion
description: >-
  Guides counter-trend and mean-reversion trading: fading extremes, range and
  z-score ideas, pairs/spread reversion, failure modes in trends, and costs of
  high turnover; contrasts with trend following. Use when the user mentions mean
  reversion, counter-trend, fade, range trading, Bollinger/RSI-style fades,
  statistical arbitrage spreads, or Korean terms 역추세, 역추세 전략, 평균회귀,
  밴드 매매, 과매수 과매도 회귀.
---

# Counter-trend / mean reversion (역추세)

## 스킬 분류

- **대분류**: 전략 스타일 (`strategy-style`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user asks about **역추세**, **mean reversion**, **fading** moves, **range** systems, **z-score** entries toward a slow mean, or **pairs/spread** convergence—not **trend following** unless they compare both.

## Core idea

Assume price (or a spread) **reverts** to a slow anchor: moving average, VWAP session anchor, fair value from a model, or another asset in a pair. Edge often comes from **short holding** and **high frequency** of small wins; **tail risk** appears when the anchor itself **drifts** (trend regime).

## Common signal families

1. **Band / oscillator fades**: touch outer Bollinger band, RSI extremes, stochastic—**define exit** (midline, opposite band, time stop) to avoid open-ended risk.
2. **VWAP / session mean reversion**: intraday deviation from VWAP; sensitive to **opening trend days** and event risk.
3. **Z-score vs slow mean**: enter when \((x - \mu)/\sigma\) exceeds threshold; requires **stable** \(\mu,\sigma\) estimation and **recalibration** cadence.
4. **Pairs / spreads**: trade ratio or cointegrated residual; watch for **relationship breaks** (fundamental divergence).

Specify **instrument**, **timeframe**, **entry threshold**, **exit rule**, and **invalidation** (trend or structure break).

## Failure modes

- **Trend persistence**: “cheap” gets cheaper; need **stop** or **regime filter** (ADX, breakout abort, volatility shift).
- **Structural breaks**: listings, halts, regime changes invalidate historical mean.
- **Costs**: many small trades; **spread, fees, slippage** dominate if edge is thin.

## Risk and sizing

- Often **tighter stops** or **smaller** initial size than trend systems; **add only with a plan** (grid rules) to avoid unbounded martingale behavior unless explicitly modeled.
- For spreads: **margin** on both legs, **leg-out** risk if one side fails.

## Backtest honesty

- Beware **intrabar** assumptions on touch-and-revert without realistic **fill priority**.
- Include **full round-trip costs**; report **skew** (many small wins vs rare large losses).

## How to respond

1. Restate **anchor** and **deviation measure** (band, z, spread).  
2. State **exit** and **invalidation** explicitly—mean-reversion answers are incomplete without them.  
3. Contrast with **trend** regime: when the same indicator would argue **do not fade**.

## One-line contrast

**Trend following** buys strength / sells weakness; **mean reversion** buys weakness / sells strength **relative to a stable mean**. If the mean is not stable, the strategy is mis-specified.
