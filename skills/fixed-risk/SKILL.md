---
name: fixed-risk
description: >-
  Guides fixed-risk position sizing: constant R per trade in currency or percent
  of equity, deriving size from stop distance or ATR, portfolio heat caps, and
  exchange constraints; contrasts with fixed notional and pure vol targeting.
  Use when the user mentions fixed risk, constant R, risk per trade, 1% rule,
  sizing from stop distance, or Korean terms 고정 리스크, 고정 리스크 전략,
  트레이드당 리스크, 손실 한도 고정, R 고정.
---

# Fixed-risk strategy (고정 리스크)

## 스킬 분류

- **대분류**: 리스크·체결 (`risk-execution`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user asks to risk the **same amount** (or same **fraction of equity**) on **each** trade regardless of conviction level—unless they explicitly layer **tiered** risk; then note the hybrid.

## Definition

**Fixed risk**: if the stop is hit, loss ≈ **R** (e.g. \$100, or 0.5%–2% of equity—user-defined). Position size **scales inversely** with stop distance:

\[
\text{units} \approx \frac{R}{\text{loss per 1 unit if stop hits}}
\]

Loss per unit = \(|entry - stop| \times \text{contract multiplier}\) for linear instruments; adjust for **inverse**, **options delta**, or **non-linear** payoffs.

## Inputs to clarify

1. **R** in **quote currency** vs **% of equity** (recompute size as equity drifts).
2. **Stop definition**: hard price, ATR multiple, structure—must be known **before** sizing.
3. **Fees and slippage**: optional buffer so realized loss ≤ planned R.
4. **Rounding**: exchange **lot step** and **min notional** can force deviation from ideal R—report **actual** risk after rounding.

## Portfolio level

- **Concurrent trades**: sum of risks = **portfolio heat**; cap total open risk vs drawdown tolerance.
- **Correlation**: multiple positions in the same factor move together; effective risk > sum of isolated R’s unless diversified.

## Contrasts (short)

- **Fixed notional**: same coin count each trade; **risk per trade varies** with stop width and volatility.
- **Volatility targeting**: scales exposure to hit a **vol** goal; not the same as fixed R unless stops are always proportional to vol.

## Bot / implementation checklist

- Recompute size on **each** entry signal from **current** price, stop, equity snapshot.
- Enforce **max position**, **max leverage**, **liquidation** buffer for perps.
- Log **planned R** vs **achievable R** after min-notional rounding.

## How to respond

1. Write the **sizing formula** in the user’s instrument units.  
2. Show **numeric example** (entry, stop, R → units).  
3. Mention **rounding**, **fees**, and **portfolio cap** when sizing could breach constraints.
