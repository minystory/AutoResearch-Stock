---
name: atr
description: >-
  Guides Average True Range (ATR) usage for volatility-based trading: True
  Range definition, typical smoothing (Wilder/RMA vs SMA/EMA), stops, position
  sizing, channels/bands, breakout filters, and regime caveats. Use when the
  user mentions ATR, Average True Range, true range, volatility stops, ATR
  multiples, chandelier-style exits, or Korean phrases 기반 변동성 전략, ATR
  전략, 변동성 스탑.
---

# ATR — volatility-based strategy (`/ATR`)

## 스킬 분류

- **대분류**: 리스크·체결 (`risk-execution`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user asks about **ATR**, **true range**, **volatility-based** entries/exits/stops/sizing, or **`/ATR`** as a skill hint.

## Definitions

### True Range (TR) for period `t`

\[
TR_t = \max\left(
  H_t - L_t,\quad
  |H_t - C_{t-1}|,\quad
  |L_t - C_{t-1}|
\right)
\]

- `H_t`, `L_t`, `C_t`: high, low, close of bar `t`.
- First bar or missing prior close: often use `H - L` only or document the convention.

### ATR

ATR is a **smoothed average** of `TR` over `n` bars. Common choices:

- **Wilder / RMA** (classic “ATR14” in many platforms): \(\text{ATR}_t = \frac{(n-1)\cdot \text{ATR}_{t-1} + TR_t}{n}\) with a seed (e.g. SMA of first `n` TR values).
- **EMA** of TR: faster reaction; not identical to Wilder ATR for the same `n`.

Always state which smoother and `n` when giving formulas or comparing to charts/indicators.

## Strategy patterns (volatility-normalized)

1. **Stop distance**: stop at `entry ± k * ATR` (long/short). `k` often 1.5–3; justify from backtest/timeframe, not magic defaults.
2. **Trailing stop**: trail at `highest_close_since_entry - k * ATR` (long) or symmetric for shorts; update each bar.
3. **Position sizing**: risk per trade \(R\) → units \(\approx R / (k \cdot \text{ATR} \cdot \text{tick value})\) when stop is `k * ATR` away; align with min lot, fees, and max risk caps.
4. **Volatility filter**: only trade when `ATR` or `ATR/price` is above/below a threshold (trend vs chop regimes); combine with direction logic separately.
5. **Channels / breakout width**: entry/exit bands at `± k * ATR` from a moving average (Keltner-style); breakout distance scales with current vol.
6. **Normalization**: compare signals across symbols using `ATR/C` or `ATR` in **log price** space when discussing cross-sectional vol.

## Implementation notes for code

- Warm-up: first `n` bars need seeding; document edge cases for live streams.
- Gaps: TR already uses prior close; large gaps inflate TR—usually intended.
- Timeframe: ATR on 1m vs 1d are different processes; do not mix without explicit resampling rules.

## Caveats to mention when relevant

- ATR is **scale-dependent** (absolute price units); use `ATR/price` or log returns for comparability.
- It is **backward-looking**; vol can expand/contract abruptly after events.
- **Correlation**: multiple ATR-sized legs on correlated assets can stack risk; aggregate at portfolio level.
- Wilder vs EMA vs SMA changes signals; reproducibility requires specifying the exact formula.

## Response style

1. Clarify **timeframe**, **smoothing type**, **`n`**, and **`k`** (if multiples of ATR).
2. Give the formula or pseudo-steps tied to their setup (spot, perp, ticks).
3. If sizing: tie ATR stop distance to **risk budget** and constraints (min order, liquidation).
