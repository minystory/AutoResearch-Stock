---
name: risk-reward
description: >-
  Clarifies risk-reward (profit-loss ratio, R-multiples) definitions used in
  trading, converts R:R to break-even win rate and expectancy formulas, and
  warns about ambiguous notation (distance vs payoff vs R). Use when the user
  mentions risk reward, R:R, reward-to-risk, payoff ratio, expectancy per trade,
  or Korean terms 손익비, 리스크 리워드, 익절 손절 비율, 손익분기 승률.
---

# Risk–reward (손익비)

## 스킬 분류

- **대분류**: 리스크·체결 (`risk-execution`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user asks about **손익비**, **risk/reward**, **R:R**, **how much TP vs SL**, **break-even win rate**, or **expectancy** from a ratio.

## Fix the definition first

**“손익비”** is used in two common ways—state which one you mean:

1. **Distance ratio (chart space)**  
   Potential profit distance / potential loss distance from entry (e.g. TP is 3× farther than SL → often spoken as “1:3 risk–reward” meaning **risk 1 to make 3**).  
   Clarify whether the user writes **risk:reward** or **reward:risk**; flip the fraction if needed.

2. **R-multiple / payoff per unit risk**  
   Average win / average loss in **R** (fixed risk per trade), or dollars won per dollar risked.  
   Align with the user’s **R** definition (per trade, per unit, after fees).

If inputs mix ticks, ATR multiples, and percent moves, convert to a **common unit** before comparing ratios.

## Break-even win rate (binary model)

If a trade wins gross amount \(W\) or loses gross amount \(L\) (positive numbers), and win probability is \(p\):

\[
\text{Expectancy per trade} = pW - (1-p)L
\]

Break-even \(p^*\) when \(pW = (1-p)L\):

\[
p^* = \frac{L}{W + L}
\]

**Example:** risk \$1 to make \$3 → \(L=1, W=3\) → \(p^* = 1/4 = 25\%\) (need >25% wins to be positive before costs).

Add **fees, spread, slippage, funding** by adjusting effective \(W\) and \(L\); break-even **rises** when net reward shrinks or net loss grows.

## Relationship to edge

- High 손익비 **lowers** required win rate but often **reduces** fill probability or increases adverse selection if TP is too far.
- Low 손익비 needs a **higher** win rate or high frequency of small edges.
- Do not equate “good 손익비” with profitability without **\(p\)** and **costs**.

## How to answer

1. Restate the user’s ratio in **risk:reward** (or their preferred convention) unambiguously.  
2. Give **break-even \(p^*\)** if \(W,L\) are known or implied.  
3. Mention **fees/slippage** when the question is about live trading or code.  
4. If they optimize TP/SL only: remind that **distribution of outcomes** (tail risk, partial fills) matters, not ratio alone.
