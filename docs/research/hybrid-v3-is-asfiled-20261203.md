# Hybrid Strategy v3 Evaluation (IS)

- Window: 2016-01-01..2023-12-31 (7.80y)
- OOS cutoff: 2024-01-01
- Executor mode: paper_only
- Capital: 50,000,000 KRW
- Satellite max weight: 0.30
- Satellite factor: low_vol_60
- Universe method: ADTV20 liquidity proxy (market-cap PIT unavailable)
- Global trials (n_trials): 15

## 3-Way Arm Comparison

| arm | Net% | CAGR% | Sharpe | MDD% | Trades | Price>Slot Skips | Cost2x Net% | WFO Pos | DSR | Stage1 | Stage2 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| static_core | 54.79 | 5.63 | 0.810 | -15.18 | 8 | 0 | 54.12 | 0.667 | 0.6887 | PASS | FAIL |
| defended_core | 34.81 | 3.81 | 0.890 | -7.45 | 88 | 0 | 26.48 | 0.733 | 0.7605 | PASS | FAIL |
| hybrid_unified | 24.35 | 2.77 | 0.530 | -15.22 | 256 | 216 | 16.92 | 0.533 | 0.3887 | PASS | FAIL |

## Incremental Contributions

| layer | Sharpe Delta | MDD% Delta |
|---|---|---|
| Defense (defended - static) | +0.0800 | +7.73 |
| Satellite (hybrid - defended) | -0.3600 | -7.77 |

## Gate Failures & Not Tested

- static_core: measured_failures=[-], not_tested=[fresh_holdout_missing, flow_persistence_20:skipped_no_data]
- defended_core: measured_failures=[-], not_tested=[fresh_holdout_missing, flow_persistence_20:skipped_no_data]
- hybrid_unified: measured_failures=[-], not_tested=[fresh_holdout_missing, flow_persistence_20:skipped_no_data]
