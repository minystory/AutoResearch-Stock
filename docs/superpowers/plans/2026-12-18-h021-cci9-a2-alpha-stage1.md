# H-021 CCI9 A2 Alpha Strategy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement and run the preregistered H-021 CCI9 A2 × CoreRegime v2 × ATR Stage 1 IS verification once.

**Architecture:** New `src/research/h021_signals.py` builds the PIT Top-150 value/flow/RS universe and CCI9 A2 signal masks causally from sealed IS caches. New `scripts/run_h021.py` reuses `h017_core.run_portfolio` for 2-stage ATR execution and writes Stage 1 report + one ledger row. Unit tests cover CCI A2 crossing, value/flow/RS filters, prefix invariance, and threshold boundaries.

**Tech Stack:** Python 3.13+, pandas, numpy, pytest, ruff, mypy.

**Spec:** `docs/research/h021-krx-top150-value-flow-rsi2-cci9-a2-prereg-20261218.md`

## Global Constraints

- `n_trials = 42` (one ledger row append), OOS `2024+` sealed via `--allow-oos` fail-closed.
- Frozen values: `CCI9[D-1] <= -100`, `CCI9[D] > -100`, `CCI9[D] > -50`; `bp_pct >= 0.60`; `flow20_pct <= 0.80`; `rsi2_ratio >= 0.50`; `MA20 > MA20[-5]`; `Close > MA60`; `CoreRegime v2 allow_new_entry` & `max_gross_exposure >= 0.60`; `w_max=0.34`, `single_100`; 2-stage ATR H-017 defaults.
- Cost: `commission=0.00015`, `slippage=0.002`, `sell_tax=0.0025`, `cost_2x` doubles all.

## Review Focus

- Boundary `CCI <= -100` vs `CCI < -100` and `> -50` confirmation.
- Flow window 20d uses million-KRW `net_sum × 1e6` divided by turnover sum; missing flow excluded.
- Value snapshot uses latest filing `available_date <= D` within 150 days, no stale forward fill across ineligible snapshots.
- Prefix invariance of cross-sectional ranks and A2 masks.
- OOS fail-closed on every loader.

---

### Task 1: Signal module

**Files:**
- Create: `src/research/h021_signals.py`
- Test: `tests/test_h021.py`

**Interfaces:**
- Produces: `H021_DEFAULT_CONFIG`, `H021_SELL_TAX`, `compute_h021_stock_indicators`, `compute_flow20_ratio`, `cci9_a2_cross_mask`, `build_h021_signal_mask`, `check_h021_prefix_invariance`, `load_h021_universe_data`.

- [ ] Implement pure indicator/filter helpers and exact C1 mask.
- [ ] Build PIT Top-150 universe and load sealed caches with OOS fail-closed.
- [ ] Add unit tests for A2 crossing, filters, prefix invariance, and boundary behavior.
- [ ] Run `pytest tests/test_h021.py -v --no-cov`, `ruff`, `mypy`.

### Task 2: Official Stage 1 runner

**Files:**
- Create: `scripts/run_h021.py`
- Test: `tests/test_h021.py` (runner smoke/import test optional)

**Interfaces:**
- Consumes: `load_h021_universe_data`, `H021_DEFAULT_CONFIG`, `H017Config`, `run_portfolio`, `_gates` from `run_h017`.

- [ ] Implement G0 (prefix + state + cost + full-code reentry), G1-G7, cost2x, jitter, placebo, WFO, attribution, DSR, ledger append.
- [ ] Write JSON/MD reports to `docs/research/h021-is-20261218.{json,md}`.
- [ ] Verify predicted C1 result matches 0-trial exactly.

### Task 3: Official one-shot Stage 1 run and closeout

**Files:**
- Modify: `docs/research/experiment_ledger.jsonl` (runner append 1 row)
- Modify: `docs/research/hypothesis-registry.md`
- Modify: `docs/research/h021-krx-top150-value-flow-rs-cci9-a2-prereg-20261218.md` §10

- [ ] Commit frozen code + prereg + tests.
- [ ] Run `python scripts/run_h021.py` once.
- [ ] Record result in registry/prereg, analyze gates, report.
