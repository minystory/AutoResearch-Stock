---
name: kelly-criterion
description: >-
  Applies the Kelly criterion (Kelly formula) for optimal bet/position sizing
  under log-utility growth: discrete payoff odds, continuous return approximations,
  fractional Kelly, and practical trading caveats (estimation error, drawdown,
  correlation). Use when the user mentions Kelly, Kelly criterion, optimal f,
  log growth sizing, bankroll fraction, or Korean terms 켈리 공식, 켈리 기준.
---

# Kelly criterion (켈리 공식)

## 스킬 분류

- **대분류**: 리스크·체결 (`risk-execution`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user asks for optimal stake size, position fraction, “how much to bet,” geometric growth maximization, or references **Kelly** / **켈리 공식**.

## Core formulas

### 1. Binary outcome (baccarat-style odds)

Given win probability `p`, loss probability `q = 1 - p`, and **net** odds `b` (win pays `b` units per 1 unit risked; a 1:1 even-money win is often modeled as `b = 1`):

\[
f^* = \frac{bp - q}{b} = p - \frac{q}{b}
\]

- `f*` is the **fraction of bankroll** to risk (full Kelly).
- If `f* ≤ 0`, Kelly says **do not take** the bet (edge non-positive under the model).

### 2. Many trades / continuous approximation (Gaussian returns)

If per-period excess return has mean `μ` and variance `σ²` (iid-ish, small steps):

\[
f^* \approx \frac{\mu}{\sigma^2}
\]

Same interpretation: fraction of capital allocated to the risky asset in a simple one-asset model. This is a **local** approximation; real returns are not Gaussian.

### 3. Multiple simultaneous bets (correlated)

Full treatment needs a covariance matrix and optimization (often “Kelly portfolio” / quadratic program). If outcomes are **correlated**, do **not** size each leg with the scalar formula in isolation and sum—**double-counts** covariance. State this limitation and prefer joint optimization or conservative scaling.

## Fractional Kelly

- **Half-Kelly** (`f = 0.5 f*`) and similar are common to reduce variance and model error sensitivity.
- Explain trade-off: lower growth, smoother equity curve, less ruin risk from mis-estimated `p`, `b`, `μ`, or `σ`.

## Practical caveats (always mention when relevant)

1. **Parameter error**: `f*` is hypersensitive to `p` and `μ`; small errors can flip sign or explode size.
2. **Non-iid / regime change**: past frequencies or moments need not hold forward.
3. **Leverage and constraints**: exchanges, margin, liquidity, and max position caps change feasible `f`.
4. **Fat tails**: Gaussian Kelly understates tail risk; real-world sizing is usually **below** naive `μ/σ²`.
5. **Ruin / discrete bankroll**: Kelly maximizes **long-run** log growth; short-run drawdowns can still be large at full Kelly.

## How to respond

1. Restate the user’s payoff structure (odds, win rate, or return moments) and **units** (`b` definition, horizon).
2. Show the applicable formula, then **numeric** `f*` if inputs allow.
3. Recommend **fractional Kelly** and sensitivity (“if `p` is 2% lower, `f*` becomes …”) when inputs are estimates.
4. For portfolios or correlated legs, flag **joint** sizing; avoid per-leg naive Kelly unless independence is justified.

## Optional reference

For longer derivations or history, add [reference.md](reference.md) later; keep answers in-chat concise unless the user asks for depth.
