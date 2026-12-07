# Stage 1 / Stage 2 Promotion Gates & DSR Hurdles

Canonical reference for `src/research/validation_v2.py` and `docs/research/oos-policy-20261205.md` v2.0 (reaffirmed frozen on 2026-12-07; `H-011+` additionally requires an ETF `ADTV20` liquidity & participation floor).

## 1. Stage 1 IS Screening Gates (7 Gates, `end <= 2023-12-31`, NO `--allow-oos`)

All 7 gates must pass on In-Sample (`2016-04-01 ~ 2023-12-31`, ~7.56y) before any Stage 2 evaluation or OOS access. Failing **any single gate** immediately closes the hypothesis (`status = closed`) without viewing `2024-01-01+`.

| Gate | Name | Pass Condition | Implementation Reference |
|---|---|---|---|
| **G1** | Signal / IC Fast-Fail | Equity: `IC >= 0.02` & `HAC t-stat >= 2.0`. ETF trend: `active_mean_excess - inactive_mean_excess > 0`. | `ic_passed` / `trend_signal_metrics.passed` |
| **G2** | Risk-Adjusted Return | `Sharpe >= 0.50` AND `|MDD| <= 25.0%` (ETF cross-asset prereg tightens MDD to `<= 20.0%`). | `evaluate_strategy_v2_gate` (`min_sharpe=0.5`, `max_mdd_pct=25.0`) |
| **G3** | 2x Cost Stress | `cost_2x_net_return_pct > 0.0` (2x commission, 2x sell tax, 2x slippage). | `stress_report.cost_2x_positive` |
| **G4** | Parameter Jitter (4-Way) | All 4 neighbor configs achieve `net_return_pct > 0.0` (and `Sharpe > 0.0` in H-007+). | `stress_report.jitter_stable` |
| **G5** | 5-Seed Placebo | Strategy `Sharpe` beats placebo (`seeds = (7, 17, 29, 43, 59)`; H-007+ requires `Sharpe > max(placebo_5_seeds)`). | `stress_report.beats_placebo` |
| **G6** | Benchmark Residual Alpha | vs `102110`: `alpha_annualized > 0` AND `alpha_t_stat >= 2.0` (long sample `>= 5.0y`). | `compute_residual_attribution`, `MIN_ALPHA_T_STAT = 2.0` |
| **G7** | Block WFO Stability | Non-overlapping `126d` blocks with `5d` purge: `positive_ratio >= 0.50`. | `evaluate_block_wfo(block_days=126, purge_days=5)` |

## 2. Stage 2 Full-Sample & Holdout Promotion Gates (Frozen Code, 1-Shot `--allow-oos`)

Only executed after Stage 1 passes 7/7 AND human operator approves freezing code/config (`0 lines modified`):

| Criterion | Threshold | Notes |
|---|---|---|
| **Stage 1 Re-verification** | `stage1_passed == True` | Must remain green on full sample (`2016 ~ 2026`, ~10.5y). |
| **Deflated Sharpe Ratio** | `DSR >= 0.95` | Computed via `deflated_sharpe_ratio(daily_returns, n_trials)` with global ledger `n_trials`. |
| **Block WFO (Stage 2)** | `positive_ratio >= 5/8 (0.625)` and `blocks >= 8` | Non-overlapping `126d + 5d` purge blocks. |
| **Completeness** | `not_tested == []` | No missing long history or skipped modalities. |
| **Holdout Sanity (2024–2026)** | `net_return_pct > 0%` AND `Sharpe >= 0.50` | Auxiliary guard against IS-only overfitting. |
| **Execution Mode** | `ExecutorMode.PAPER_ONLY` | Hard-coded invariant in `validation_v2.py`; live trading is never auto-enabled. |

## 3. Exact Minimum Annualized Sharpe for `DSR >= 0.95`

Computed directly from `src.research.validation_v2.deflated_sharpe_ratio` (Bailey & Lopez de Prado 2014, Gaussian returns `skew=0, kurt=3`, `sigma_trials = 1 / sqrt(N - 1)`):

| Global `n_trials` | IS (`N = 1,905`, ~7.56y) Min Ann Sharpe | Full (`N = 2,650`, ~10.5y) Min Ann Sharpe |
|---:|---:|---:|
| **27** (next after H-006) | `1.3378` | `1.1340` (~`1.15` w/ mild neg skew) |
| **30** | `1.3538` | `1.1475` |
| **35** | `1.3767` | `1.1669` |
| **40** | `1.3961` | `1.1833` |

> **Skewness & Kurtosis Penalty**: `variance_sr = (1 - skew * sr + (kurt - 1)/4 * sr^2) / (N - 1)`. Negative skewness (`skew < 0`) and fat tails (`kurt > 3`) inflate `standard_error`, pushing the required Sharpe above the Gaussian floor (typically `+0.02` to `+0.08`). Always verify on actual strategy returns.

## 4. Ledger & Trial Budget Discipline

- `count_ledger_trials(Path("docs/research/experiment_ledger.jsonl"))` counts **every valid JSON line** globally — including reruns.
- Never run official validation scripts against real data until unit tests, data integrity checks (Step 0), and causal audits pass 100%, so `n_trials` is never wasted on buggy runs.
- `append_experiment_ledger` guarantees a `config_fingerprint` SHA-256 hash; never hand-edit or delete rows from `experiment_ledger.jsonl`.
