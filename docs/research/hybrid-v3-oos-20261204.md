# Hybrid Strategy v3 Evaluation (OOS Allowed)

- Window: 2016-01-01..2026-12-02 (10.62y)
- OOS cutoff: 2024-01-01
- Executor mode: paper_only
- Capital: 50,000,000 KRW
- Satellite max weight: 0.30
- Satellite factor: low_vol_60
- Universe method: ADTV20 liquidity proxy (market-cap PIT unavailable)
- Global trials (n_trials): 18

## 3-Way Arm Comparison

| arm | Net% | CAGR% | Sharpe | MDD% | Trades | Price>Slot Skips | Cost2x Net% | WFO Pos | DSR | Stage1 | Stage2 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| static_core | 140.20 | 8.36 | 0.970 | -15.73 | 13 | 0 | 139.03 | 0.750 | 0.9016 | PASS | FAIL |
| defended_core | 80.69 | 5.57 | 1.080 | -7.45 | 113 | 0 | 67.37 | 0.800 | 0.9492 | PASS | FAIL |
| hybrid_unified | 87.01 | 5.91 | 0.880 | -15.22 | 348 | 348 | 73.16 | 0.600 | 0.8375 | PASS | FAIL |

## Incremental Contributions

| layer | Sharpe Delta | MDD% Delta |
|---|---|---|
| Defense (defended - static) | +0.1100 | +8.28 |
| Satellite (hybrid - defended) | -0.2000 | -7.77 |

## Gate Failures & Not Tested

- static_core: measured_failures=[-], not_tested=[flow_persistence_20:skipped_no_data]
- defended_core: measured_failures=[-], not_tested=[flow_persistence_20:skipped_no_data]
- hybrid_unified: measured_failures=[-], not_tested=[flow_persistence_20:skipped_no_data]
