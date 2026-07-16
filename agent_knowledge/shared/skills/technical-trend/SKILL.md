---
name: technical-trend
description: >-
  Guides trend-direction trading using technical analysis: trend state from
  structure (HH/HL), moving averages, MACD/ADX-style filters, breakouts, and
  trendlines; emphasizes explicit rules, timeframe alignment, and backtest
  realism. Use when the user mentions technical trend strategies, chart trend,
  indicator trends, or Korean terms 트렌드 전략, 기술적 전략, 기술적 분석 추세,
  차트 추세, 지표 추세.
---

# Trend · technical strategies (트렌드 · 기술적)

## 스킬 분류

- **대분류**: 전략 스타일 (`strategy-style`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user combines **directional bias** with **OHLCV-derived** tools (indicators, levels, candle structure)—not pure fundamental factor models unless they ask to mix them.

## Trend definition (pick one primary, optionally stack)

1. **Structure**: higher highs / higher lows (uptrend); lower highs / lower lows (downtrend). Good for **swing** context; subjective on fractal choice—fix **pivot length** or **zigzag** rule.
2. **Moving averages**: price vs MA, MA slope, or fast/slow order (e.g. 50/200). Clear **state machine** (bull/bear/neutral) reduces ambiguity.
3. **Momentum / trend strength**: MACD histogram sign, ADX above threshold with +DI/−DI—use as **filter** or **trigger** consistently.
4. **Breakout confirmation**: close beyond N-bar range or level; reduces noise vs wicks-only breaks.

Avoid mixing **three** independent trend definitions without priority rules—they often conflict.

## Timeframe discipline

- Define **signal TF** vs **execution TF** (e.g. bias on 4h, entries on 15m).  
- **No lookahead**: higher-TF bar “close” must be known at the simulated decision time.

## Entries and exits (technical)

- **Entry**: pullback to MA/band in trend direction, **flag** continuation, or **breakout** retest—state **invalidation** (close back inside range, opposite structure break).
- **Exit**: opposite signal, trailing swing low/high, ATR stop (see ATR skill if loaded), or **time stop** if trend stalls.

## Pitfalls to mention when relevant

- **Parameter mining**: many MA lengths work in-sample; prefer **simple** rules + **OOS** validation.
- **Repainting / revision**: some packaged indicators change historical values—unsafe for backtests.
- **Costs and gaps**: trend systems buy strength; **slippage** on gaps hurts realized R.
- **Subjectivity** of hand-drawn trendlines—prefer **rule-based** equivalents for code.

## How to respond

1. Restate **trend rule** as a boolean or state per bar.  
2. Separate **filter** (may trade?) from **trigger** (enter now).  
3. If coding: pin **bar close vs intrabar**, **warm-up**, and **order types** (stop-limit vs market on break).

## Relation to other strategy types

- **Pure breakout trend** (e.g. Donchian) overlaps **trend-following** skill—here the focus is **indicator/structure** kits.  
- **Mean reversion** fades the same indicators—do not blend without a **regime** switch the user defines.
