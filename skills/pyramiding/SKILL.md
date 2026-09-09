---
name: pyramiding
description: >-
  Guides pyramiding (adding to a winning trade): intent vs averaging down,
  exposure and breakeven effects, stop/trail discipline, sizing patterns per
  add, and implementation constraints for bots and exchanges. Use when the user
  mentions pyramiding, scaling into winners, add-on entries, leg-in builds, or
  Korean terms 피라미딩, 익 포지션 추가, 분할 진입 (trend-side adds).
---

# Pyramiding (피라미딩)

## 스킬 분류

- **대분류**: 리스크·체결 (`risk-execution`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user asks about **pyramiding**, **adding to a winner**, **scale-in on strength**, **leg-in builds**, or **피라미딩** (and **not** “물타기” unless they explicitly mix concepts—then disambiguate).

## Definition

**Pyramiding**: increase position size **after** price has moved **in the trade’s favor**, using a predefined rule (new high, structure break, time step, volatility band, etc.). Goal is to compound exposure **with** trend while managing total risk.

Contrast with **averaging down / martingale-style adds on losers**—different risk profile; do not treat as the same skill unless the user defines a hybrid system.

## Risk and mechanics

1. **Total exposure** rises with each add; max notional, margin, and liquidation distance must be checked **after** the full planned pyramid.
2. **Breakeven** for the blended position moves; model the **worst-case** stop for the **entire** position, not per slice in isolation.
3. **Slippage and fees** multiply with more fills; net edge per add can shrink.
4. **Correlation**: pyramiding several correlated legs stacks the same macro shock.

## Sizing patterns (conceptual)

- **Equal risk per add**: each new slice risks the same **R**; position weight grows only if stop is trailed tighter (advanced).
- **Decreasing size per add** (classic): later adds are smaller; caps tail risk if reversal hits after full build.
- **Increasing size per add** (aggressive): rare; requires very strict risk caps and strong justification.

State units: **contracts**, **quote notional**, or **fraction of equity**.

## Stops and exits

- When adding, **raise (long) or lower (short) the protective stop** to lock progress or cap combined loss to the system’s max **R**.
- Define whether **one stop** applies to the whole position or **per-leg** exits; per-leg without a portfolio stop can leak risk.

## Bot / code checklist

- Enforce **max position**, **max adds**, and **cooldown** between adds.
- Use **idempotent** order logic: retries must not double-add the same tranche.
- Align adds with **bar close vs intrabar** rules to avoid lookahead in backtests.

## How to respond

1. Confirm **direction** (with-trend adds) and distinguish from **averaging down** if ambiguous.  
2. Ask or state **add triggers**, **max tranches**, **sizing rule**, and **combined stop**.  
3. Call out **margin, fees, and worst-case loss** for the full pyramid.
