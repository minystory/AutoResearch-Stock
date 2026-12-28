---
name: krx-alpha-hypothesis
description: Design, screen, and preregister new KRX quantitative alpha hypotheses for AutoResearchStock. Use when proposing a new trading strategy, evaluating an external quant paper or blog idea for KRX feasibility, checking DSR multiple-testing hurdles against experiment_ledger.jsonl, or drafting a hypothesis preregistration spec (H-007+) before writing backtest code.
---

# KRX Alpha Hypothesis Gatekeeper

Screen and preregister candidate strategies for AutoResearchStock before spending code or `n_trials` budget. Every hypothesis must clear four sequential gates: **DSR Hurdle -> KRX Structural Feasibility -> Anti-Duplication -> Preregistration Contract**.

## Step 1: Runtime DSR Hurdle Check (Mandatory First Step)

Never estimate `n_trials` from memory. Count live rows in `docs/research/experiment_ledger.jsonl` and compute the exact minimum annualized Sharpe required for `DSR >= 0.95` using `.venv\Scripts\python.exe` and `src.research.validation_v2.deflated_sharpe_ratio`:

```powershell
.venv\Scripts\python.exe -c "
import math
from pathlib import Path
from statistics import NormalDist
from src.research.validation_v2 import count_ledger_trials, deflated_sharpe_ratio

n_existing = count_ledger_trials(Path('docs/research/experiment_ledger.jsonl'))
n_next = n_existing + 1
nd = NormalDist()
for n_days, label in [(1905, 'IS_7.56y'), (2650, 'Full_10.5y')]:
    z = [nd.inv_cdf((i + 0.5) / n_days) for i in range(n_days)]
    m = sum(z) / n_days
    s = math.sqrt(sum((v - m) ** 2 for v in z) / (n_days - 1))
    z_norm = [(v - m) / s for v in z]
    lo, hi = 0.0, 3.0
    for _ in range(50):
        mid = (lo + hi) / 2.0
        dsr = deflated_sharpe_ratio([v + mid / math.sqrt(252.0) for v in z_norm], n_next)
        lo, hi = (mid, hi) if dsr < 0.95 else (lo, mid)
    print(f'{label} (N={n_days}) n_trials={n_next} -> min Ann Sharpe={hi:.4f}')
"
```

- Baseline anchor: at `n_trials = 27` over `2,650` days (~10.5y full sample), Gaussian `DSR >= 0.95` requires **Ann Sharpe >= ~1.13–1.15** (higher if negatively skewed or leptokurtic). Over `1,905` IS days (~7.56y), it requires **>= ~1.34**.
- If a proposed mechanism cannot plausibly deliver `Sharpe >= 1.15` net of KRX costs, **reject at ideation** without consuming a trial.
- See [references/stage-gates-and-dsr.md](references/stage-gates-and-dsr.md) for the full DSR table and Stage 1 / Stage 2 gate thresholds.

## Step 2: KRX Friction & Structural Feasibility Gates

Reject or redesign any external idea that violates KRX market microstructure:

1. **Sell Tax Asymmetry (`src/backtest/kr_guard.py`)**:
   - Individual KRX stocks incur year-dependent sell tax (`0.30%` in 2016–2019, `0.25%` in 2020, `0.23%` in 2021–2022, `0.20%` in 2023/2026, `0.18%` in 2024, `0.15%` in 2025).
   - KRX-listed ETFs incur **`0.0%` sell tax** (`get_sell_tax_rate(year, is_etf=True) == 0.0`). Prefer ETF cross-asset allocation or low-turnover (2–4x/yr) / beta-neutral equity structures.
2. **Conservative Slippage & `cost_2x` Stress**:
   - Standard cost model: `commission = 0.015%/side`, `slippage = 0.20%/side` (`0.43%` round-trip on ETFs; `0.58%–0.73%` round-trip on stocks).
   - Under `cost_2x` stress (`0.80%` round-trip slippage alone + `2x` fees/tax), daily 200%-turnover switching or weekly high-churn stock rotation is **structurally disqualified**. Enforce `no_trade_band` (e.g., `0.05–0.08`) and low rebalance cadence (`>= 20` trading days or quarterly).
3. **Short-Selling Constraints**:
   - Direct single-stock shorting in KRX faces recurring regulatory bans, uptick rules, and borrow scarcity. Never assume frictionless single-stock shorts.
   - If market-beta neutrality is required, use KRX-listed KOSPI200 Inverse ETF (`114800`, `0.0%` sell tax) or long-only structural pair switching (common vs preferred / holding vs subsidiary).
4. **Currency-Hedged `(H)` ETF Caveat**:
   - Local cache ETFs `143850` (TIGER US S&P500 Futures (H)) and `132030` (KODEX Gold Futures (H)) are **KRW-hedged** — they provide **NO USD/KRW crisis buffer**.
   - Any hypothesis relying on USD appreciation during KRW risk-off must explicitly include `138230` (KOSEF USD Futures).
5. **ETF `ADTV20` Liquidity & Participation Floor (`H-011+` Mandatory)**:
   - KRX `D+1` 09:00 open auction (`08:30–09:05` LP quoting exemption) exposes thin ETFs (e.g., `138230`, `152380`, early `130730`/`143850`) to severe open impact (`85%–122%` of p10/median ADTV on `15M–150M KRW` orders).
   - Every `H-011+` hypothesis must enforce an explicit minimum `ADTV20` liquidity floor (e.g., `>= 20억–50억 KRW`) and open-auction participation cap on ETF universes as well as equities.

## Step 3: Anti-Duplication Against Prior 30 Trials

Before drafting a spec, cross-check against `H-001`~`H-010` and Strategy Discovery v2 (trials 1–30). Full failure breakdown is in [references/krx-empirical-lessons.md](references/krx-empirical-lessons.md).

**Hard Bans (Auto-Reject)**:
- **`ADTV20`-only stock universes**: `H-002` post-mortem proved top-100 `ADTV20` stocks suffer severe adverse selection into short-term theme spikes (`-0.609%` mean 20d return vs `102110` `+75.39%`). Equity universes must use **unadjusted PIT MCap** or pre-fixed corporate-event/pair sets.
- **Unhedged naive single-factor long-only equity reruns**: `low_vol_60`, `rev_20`, `idio_vol_60`, `comp_defensive_mom`, `comp_lowvol_rev`, `comp_quality_defensive`, `H-002` (flow swing), `H-004` (PEAD+flow), `H-005` (PIT MCap QMJ+negflow), and `H-006` (flow+lowvol+voltarget) all failed Stage 1 against `102110`.
- **Retroactive tuning of a closed hypothesis**: Never tweak parameters of a `closed` ID after seeing IS/OOS results; a new ID requires an independent economic mechanism.
- **`CAND-BUYBACK-INSIDER` (Discarded in KRX)**: Discarded on 2026-12-07 per user decision (`3번 폐기`) as structurally non-viable in the Korean market. Do not propose buyback/insider event drift or forward-paper OOS reset workarounds.

**Allowed Directions (require new orthogonal mechanism + ETF/equity liquidity guard)**:
- Cross-asset ETF allocation strictly constrained to high-liquidity ETFs passing the `H-011+` `ADTV20` floor (avoiding closed `H-001`/`H-003`/`H-007`/`H-010` variants).
- Non-daily/microstructure/new orthogonal KRX datasets that clear `oos-policy-20261205.md` v2.0 (`SLIPPAGE_RATE = 0.002`, `DSR >= 0.95`) without loosening frozen rules.

## Step 4: Preregistration Output Contract

A hypothesis is NOT ready for implementation until all four artifacts/rules are satisfied:

1. **Preregistration Spec**: Draft `docs/research/hNNN-<slug>-prereg-YYYYMMDD.md` following every section of `docs/research/hypothesis-prereg-template.md` (falsifiable one-sentence claim, economic mechanism, frozen universe/features/costs, 3-stage protocol, abort rules, fingerprint placeholder). Note: any `CCI` indicator (`CCI9`, `cci_fast`, `cci_slow`) is strictly **entry-only** and MUST NOT be used in exit logic (loss/profit/trailing/trend-break exits must be non-CCI price/ATR/volume/channel rules).
2. **Registry Entry**: Add the new row with status `registered` to `docs/research/hypothesis-registry.md` (IS window `2016~2023`, OOS sealed).
3. **Stage 1 Seven-Gate Seal**: All 7 Stage 1 IS gates (`G1` Signal/IC, `G2` Sharpe & MDD, `G3` `cost_2x > 0`, `G4` 4-way Parameter Jitter, `G5` 5-Seed Placebo, `G6` Residual Alpha `t >= 2.0`, `G7` Block WFO `>= 0.50`) must pass on IS (`end <= 2023-12-31`, NO `--allow-oos`) before requesting human approval for Stage 2.
4. **OOS Policy Compliance**: Explicitly commit to `docs/research/oos-policy-20261205.md` v2.0 — zero post-hoc edits after viewing `2024-01-01+` holdout, and exact 1-row append to `docs/research/experiment_ledger.jsonl` on official evaluation.

## References

- [references/krx-empirical-lessons.md](references/krx-empirical-lessons.md) — Empirical post-mortem of Trials 1–26 (`H-001`~`H-006`) and KRX structural traps.
- [references/stage-gates-and-dsr.md](references/stage-gates-and-dsr.md) — Exact Stage 1 / Stage 2 gate criteria, `validation_v2.py` formulas, and DSR Sharpe hurdle table.
