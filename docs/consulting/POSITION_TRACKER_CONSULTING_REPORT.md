# Position Tracking System Design — External Consulting Report

**Date**: 2026-08-24
**Subject**: Paper Trading Position Tracking Layer (S-003 Strategy)
**Status**: Design approved after two independent review rounds
**Prepared for**: External consulting review

---

## 1. Background

A quantitative trading system operates a **paper trading (simulation) phase** for a validated mean-reversion strategy ("S-003"). Until now, the system only generated daily entry signals — it did not track what happened after a signal:

- Was the paper fill price close to the expected price?
- How long was the position actually held?
- What was the realized profit/loss after costs?
- Did exits occur on the intended day?

On 2026-08-24 the first real entry signals occurred (2 symbols). This made the missing tracking layer the critical blocker: without it, the core validation question — **does live paper trading match backtest results?** — cannot be answered.

This report presents the design for that tracking layer. It is the result of two independent expert review rounds; all findings were resolved and the final design is approved.

---

## 2. Scope & Constraints

| Constraint | Rule |
|-----------|------|
| Strategy logic | **Frozen.** Entry/exit threshold conditions (market regime filter, return thresholds) must not change. Zero lines modified. |
| Change scope | Observation/infrastructure layer only (fill recording, mark-to-market, exit, P&L) |
| Deadline | Implementation complete before the first paper fill date (next trading day after signal) |

---

## 3. Core Design Decision 1 — Expected vs Actual Price Separation

A naive design records the signal-day price as "the entry price". This is wrong: the signal is generated at close of day T, but the paper fill happens at the **open of day T+1** — a price that does not exist yet.

The design separates three distinct prices:

| Field | Meaning | When recorded |
|-------|---------|---------------|
| `expected_entry_price` | Signal-day **close** (reference estimate) | Day T (signal date) |
| `market_open_price` | Actual market **open** of the execution day (fetched from data feed) | Day T+1 |
| `actual_entry_price` | Paper fill = open × (1 + slippage rate) | Day T+1 |

Keeping these three separate enables the exact diagnostic the validation phase needs: **backtest (uses close) vs paper (uses next-day open + slippage) — where and how much do they diverge?**

---

## 4. Core Design Decision 2 — Cost Model with No Double Counting

Cost model (from the strategy's validated cost assumptions):

| Cost | Rate | Applied |
|------|------|---------|
| Fee | 0.015% | Buy and sell |
| Tax | 0.18% | Sell only |
| Slippage | 0.05% | Buy (up) and sell (down) |

The initial design made a subtle but systematic error, caught in review: the P&L formula embedded slippage into the fill prices **and** added it again as a separate cost line — double-subtracting buy-side slippage (~₩1,350 per position in the first real trade, ~19% of total costs).

**Corrected design — each component independently verifiable:**

```
gross_pnl  = (actual_exit_price - actual_entry_price) × qty
             (actual prices already include both buy and sell slippage)

total_cost = buy_fee + sell_fee + tax
             (slippage excluded — already reflected in gross)

net_pnl    = gross_pnl - total_cost

# Slippage tracked separately as informational fields:
buy_slippage_cost  = (actual_entry_price - market_open_price) × qty
sell_slippage_cost = (market_close_price - actual_exit_price) × qty
```

Result: Gross P&L, Fees, Tax, Slippage, Net P&L are each independently auditable — a requirement for backtest-vs-paper comparison.

---

## 5. Core Design Decision 3 — Trading-Day Counting (KRX Calendar)

The strategy holds positions for **20 trading days** — not 20 calendar days. The existing signal generator used calendar arithmetic:

- Entry 2026-08-25 (Tue) + 20 calendar days = 2026-09-14 (Mon) — **wrong**
- Correct: the 20th **KRX trading day** after entry = **2026-09-22** (Tue) — 8 calendar days later

The design:
- Defines exit as **D20**, where D0 = entry trading day, counting only KRX trading days (weekdays minus Korean market holidays: public holidays, substitute holidays)
- Uses the data feed's next-trading-day function iteratively (max 20 calls) rather than a hardcoded holiday table
- **Recalculates** the stored exit date on every run rather than trusting a stale value — protects against mid-holding temporary holiday declarations

Review also verified: the September 2026 Chuseok holiday falls after the first position's D20, so the initial trade is unaffected.

---

## 6. Core Design Decision 4 — Idempotency (Duplicate-Execution Safety)

The system runs on a cron scheduler; duplicate executions (retries, manual runs) are realistic. Two distinct failure modes must be prevented:

| Scenario | Guard |
|----------|-------|
| Same signal processed twice on the same day (cron double-run) | Composite key **`(symbol, signal_date)`** — already processed → skip |
| Legitimate new signal for a symbol with an open position | `is_open()` — block re-entry while PENDING/OPEN |

The two guards are different and both required: the first prevents duplicate records, the second prevents overlapping positions.

---

## 7. Core Design Decision 5 — Fill Failure Handling

What if the execution-day open price is unavailable? (data feed outage, platform restart, stock trading suspension). The design defines explicit rules instead of silently leaving the position pending forever:

- **1 trading day late**: fill at the next available open price, log warning
- **≥2 trading days late**: mark position EXPIRED, flag for manual review
- **Trading suspension** (open = 0/N/A): immediately EXPIRED

---

## 8. State & Persistence Design

### Files (atomic writes)

| File | Content | Notes |
|------|---------|-------|
| `signals.json` | Daily signal log | Existing file, renamed |
| `positions.json` | Open/pending/expired positions | New |
| `trades.json` | Closed trades with P&L | New |

All writes are **atomic**: write to a temp file, then `os.replace()` (rename) — a crash mid-write can never leave a half-written state file. On startup, a reconciliation scan detects positions marked CLOSED without a matching trade record (crash between the two writes) and re-processes them.

### Position lifecycle

```
PENDING (signal day, expected price recorded)
   → OPEN (execution day, filled at actual open + slippage)
   → CLOSED (D20, exited at close − slippage, P&L computed)
   → EXPIRED (fill failure path, §7)
```

### Mark-to-market

Open positions are valued daily at the closing price; unrealized P&L is recorded but does not affect realized results.

---

## 9. Operational Mode Transition

The scheduler currently runs in observation mode (`--check-only`). Review found a contradiction in the initial plan: observation mode forbids fills/exits, yet the scheduler was supposed to keep using it permanently — meaning positions would never be filled or closed automatically.

**Final procedure**:
1. Deploy with scheduler in observation mode (signal generation + mark-to-market only)
2. Manually execute **one** fill run to verify the first real entry against actual market data
3. After verification, switch the scheduler to execution mode — from then on, cron handles fills, exits, and P&L automatically

---

## 10. Test Criteria

A dedicated test suite (17 cases) covers the design, separate from the existing 113-strategy tests:

| Area | Tests |
|------|-------|
| Core accounting | Entry creation, expected/actual price separation, slippage calc, fee calc, net P&L (no double count), tax calc |
| Calendar | 20-trading-day count, holiday handling |
| Lifecycle | Mark-to-market, exit, multi-symbol concurrency, restart recovery, delayed fill, expired positions |
| Safety | Duplicate entry prevention (same-day), re-entry prevention (open position), execution-mode behavior |

**Acceptance**: all 17 pass + existing 113 tests remain green + diff shows zero changes to strategy threshold conditions.

---

## 11. Residual Risks

| Risk | Mitigation |
|------|-----------|
| Data feed outage on first fill day | Delayed-fill / EXPIRED rules (§7) |
| Scheduler double-run | Composite-key idempotency (§6) |
| Accidental strategy modification | Metadata-only change list + diff verification |
| Closing-price publication delay | Run buffer 15 minutes after market close |

---

## 12. Conclusion

The design was reviewed in two independent rounds by a senior architecture reviewer:

- **Round 1**: 10 findings (3 high — including the P&L double-count and the calendar-day exit bug; 5 medium; 2 low) — all resolved
- **Round 2**: 3 additional findings (2 medium, 1 low) — all resolved
- **Final verdict: APPROVED**

The tracking layer adds no strategy changes, records every price component independently, computes P&L without double counting, counts holding periods on the correct trading calendar, and is safe against duplicate execution and data failures. It is ready for implementation ahead of the first paper fill.