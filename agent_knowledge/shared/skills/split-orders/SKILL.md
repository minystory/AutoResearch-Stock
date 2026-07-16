---
name: split-orders
description: >-
  Guides split buying and split selling: time-sliced (TWAP-style), price-ladder,
  and hybrid execution; compares goals to pyramiding; covers fees, min size,
  drift, and bot idempotency. Use when the user mentions scaling in/out, laddering,
  tranches, DCA-style entries, staged exits, TWAP/VWAP-style slices, or Korean
  terms 분할매수, 분할매도, 나눠서 매수, 나눠서 매도, 분할 체결.
---

# Split buying / split selling (분할매수 · 분할매도)

## 스킬 분류

- **대분류**: 리스크·체결 (`risk-execution`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user asks about **분할매수**, **분할매도**, **staged orders**, **ladders**, **TWAP-like** slices, **scaling in/out** as an **execution plan** (not necessarily “add only on winners”—that overlaps **pyramiding**; see below).

## What “split” means here

1. **Time-based**: fixed schedule (e.g. equal notional every N minutes) or event-spaced slices until a target fill is reached. Reduces single-point timing risk; may pay more spread/fees and can **chase** in fast trends.
2. **Price-based**: predefined levels (grid/ladder) relative to mid, VWAP anchor, or structure. Fills faster when price visits levels; may **never** complete if price does not return.
3. **Hybrid**: time cap + price levels, or “fill remainder on deadline.”

Clarify **target**: full position build, partial hedge, or exit-only scale-out.

## Split buy vs pyramiding (disambiguation)

- **Split buy (generic)**: plan to buy in tranches **by time or by price**, often **before** or **without** requiring each tranche to be “in profit.”
- **Pyramiding**: adds **after** favorable movement per a trend rule.  
If the user mixes terms, restate which rule governs **each** tranche.

## Split sell (scale-out)

- **Take-profit ladders**: sell fractions at fixed R-multiples or prices.
- **Time-based exit**: reduce exposure on a calendar (e.g. pre-event derisk).
- **Risk**: selling into weakness if levels are hit on panic; define **floor** size or **stop** for the residual.

## Costs and constraints

- **Fees** and **minimum order** size scale with slice count; small tranches may be uneconomic or rejected.
- **Slippage** per slice; sum of adverse selection can exceed one block trade in volatile gaps.
- **Exchange**: max open orders, rate limits, partial fills, post-only vs marketable mix.

## Bot / implementation checklist

- **Idempotency**: retries must not duplicate a slice; persist “slice index” or cumulative filled qty.
- **Clock**: use explicit **timezone** and session rules for scheduled slices.
- **Reconciliation**: on restart, compare local plan vs exchange open/filled orders before emitting new children.
- **Completion**: define **done** when (a) target qty filled, (b) deadline reached with optional market **remainder** policy, or (c) abort on risk breach.

## How to respond

1. Ask or state **time vs price** driver and **horizon / levels**.  
2. Give **per-slice sizing** (equal notional, equal qty, or decreasing) and **abort conditions**.  
3. Mention **fees, mins, and worst-case** if only some slices fill.
