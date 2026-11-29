# Strategy Discovery v2 (IS)

- Window: 2021-01-01..2023-12-31
- OOS cutoff: 2024-01-01 (not evaluated)
- Execution: paper_only
- Limit-up mode: open
- Weight scheme: equal

## Rank IC (HAC t-stat)

| factor | fast-fail | H1 | H5 | H10 | H20 |
|---|---|---|---|---|---|
| mom_6_1 | FAIL | -0.009(t=-1.3) | -0.016(t=-1.2) | -0.023(t=-1.3) | -0.029(t=-1.2) |
| low_vol_60 | PASS | 0.049(t=6.8) | 0.048(t=3.5) | 0.051(t=2.6) | 0.054(t=1.9) |
| rev_20 | PASS | 0.017(t=2.3) | 0.025(t=2.0) | 0.041(t=2.6) | 0.056(t=2.6) |
| dist_52w_high | FAIL | 0.008(t=0.9) | 0.003(t=0.2) | -0.002(t=-0.1) | 0.005(t=0.2) |
| idio_vol_60 | PASS | 0.050(t=6.8) | 0.049(t=3.7) | 0.053(t=2.8) | 0.053(t=2.0) |
| comp_defensive_mom | PASS | 0.022(t=2.7) | 0.018(t=1.1) | 0.015(t=0.7) | 0.019(t=0.6) |
| comp_lowvol_rev | PASS | 0.047(t=7.3) | 0.050(t=4.4) | 0.065(t=4.3) | 0.080(t=4.0) |
| comp_quality_defensive | PASS | 0.043(t=5.9) | 0.040(t=2.8) | 0.040(t=2.0) | 0.039(t=1.4) |

## Candidates

| candidate | status | pure Sharpe | pure MDD% | defended Sharpe | trades |
|---|---|---|---|---|---|
| mom_6_1 | failed_fast_fail_gate | - | - | - | - |
| low_vol_60 | evaluated | 0.03 | -22.51 | 0.44 | 48 |
| rev_20 | evaluated | 0.00 | -45.89 | 0.07 | 300 |
| dist_52w_high | failed_fast_fail_gate | - | - | - | - |
| idio_vol_60 | evaluated | -0.05 | -24.64 | 0.37 | 47 |
| comp_defensive_mom | evaluated | -0.51 | -27.36 | 0.11 | 71 |
| comp_lowvol_rev | evaluated | 0.05 | -25.60 | -0.22 | 194 |
| comp_quality_defensive | evaluated | -0.46 | -26.00 | -0.05 | 53 |

## Stress gates

| candidate | passed | placebo | cost2x | jitter | alpha |
|---|---|---|---|---|---|
| mom_6_1 | FAIL | - | - | - | - |
| low_vol_60 | FAIL | False | True | True | False |
| rev_20 | FAIL | False | False | False | False |
| dist_52w_high | FAIL | - | - | - | - |
| idio_vol_60 | FAIL | False | True | True | False |
| comp_defensive_mom | FAIL | False | False | False | False |
| comp_lowvol_rev | FAIL | False | False | False | False |
| comp_quality_defensive | FAIL | False | False | False | False |

## Two-stage gate

| candidate | Stage1 | Stage2 | DSR | WFO pos ratio | measured failures | not tested |
|---|---|---|---|---|---|---|
| mom_6_1 | skipped | skipped | - | - | - | - |
| low_vol_60 | FAIL | FAIL | 0.7754 | 0.400 | placebo_fail, sharpe<0.5, block_wfo<0.5, short_sample_residual_alpha_fail | long_history_missing, fresh_holdout_missing |
| rev_20 | FAIL | FAIL | 0.3433 | 0.600 | placebo_fail, cost_2x_fail, jitter_fail, sharpe<0.5, mdd>25%, short_sample_residual_alpha_fail | long_history_missing, fresh_holdout_missing |
| dist_52w_high | skipped | skipped | - | - | - | - |
| idio_vol_60 | FAIL | FAIL | 0.4100 | 0.600 | placebo_fail, sharpe<0.5, short_sample_residual_alpha_fail | long_history_missing, fresh_holdout_missing |
| comp_defensive_mom | FAIL | FAIL | 0.1955 | 0.400 | placebo_fail, cost_2x_fail, jitter_fail, sharpe<0.5, block_wfo<0.5, short_sample_residual_alpha_fail | long_history_missing, fresh_holdout_missing |
| comp_lowvol_rev | FAIL | FAIL | 0.0599 | 0.200 | placebo_fail, cost_2x_fail, jitter_fail, sharpe<0.5, block_wfo<0.5, short_sample_residual_alpha_fail | long_history_missing, fresh_holdout_missing |
| comp_quality_defensive | FAIL | FAIL | 0.0822 | 0.200 | placebo_fail, cost_2x_fail, jitter_fail, sharpe<0.5, block_wfo<0.5, short_sample_residual_alpha_fail | long_history_missing, fresh_holdout_missing |

## 해석 (실행 후 기록, 재실행·재튜닝 없음)

- **승격 후보 0건.** Stage 1을 통과한 후보가 없어 Stage 2는 평가되지 않았다.
  OOS(2024-01-01 이후)는 열지 않았다. 실행 모드는 `paper_only`다.
- **IC는 8개 중 6개 통과.** `low_vol_60`(H1 +0.049, HAC t=6.77),
  `rev_20`(H20 +0.056, t=2.64), `idio_vol_60`(H1 +0.049, t=6.82),
  `comp_defensive_mom`, `comp_lowvol_rev`, `comp_quality_defensive`가
  Fast-Fail을 통과했다. `mom_6_1`(H20 -0.029, t=-1.19)과
  `dist_52w_high`(H1 +0.008, t=0.94)는 탈락했다.
- **가장 근접한 후보는 `low_vol_60`(레짐 방어).** 순수 -1.05% →
  방어 +9.59%, Sharpe 0.44, MDD -10.28%, 54거래, 블록 WFO 양수 2/5
  (0.40), DSR 0.775, 잔여 알파 연 3.43%(t=0.87). Sharpe는 플라시보
  중앙값(0.30)을 넘었지만 순수익(11.86%)을 넘지 못해 `placebo_fail`,
  Sharpe<0.5, WFO<0.5, 단기표본 잔여알파 기준 미달로 Stage 1 탈락.
- **`idio_vol_60`(레짐 방어)** +7.96%, Sharpe 0.37, MDD -8.84%,
  WFO 3/5(0.60), DSR 0.410, 알파 t=0.80. 플라시보 중앙값
  (Sharpe 0.57, 순수익 33.83%)을 넘지 못했다.
- **`rev_20`는 회전비용에 잠식됐다.** 순수 -9.36%, 300거래,
  MDD -45.89%, 비용 2배 -8.87%, 지터 전건 음수. 방어 적용 시
  -1.05%, Sharpe 0.07로 개선됐지만 여전히 미달.
- **합성팩터는 순수 기준 전부 음수.** 방어 적용 시
  `comp_defensive_mom`만 +1.81%(Sharpe 0.11)로 플러스였다.
  `comp_lowvol_rev` -8.07%, `comp_quality_defensive` -2.08%.
- **플라시보 매칭 한계(관측).** `entry_prob`가 전 후보에서 상한 0.5에
  도달했고 `low_vol_60` 플라시보 중앙 보유일은 104일이었다. 전략의
  실제 슬롯 회전과 완전히 일치하지 않을 수 있다. 이는 결과를 본 뒤
  수정·재실행하지 않는다(사후 튜닝 금지). 차기 버전에서 플라시보
  진입확률 정의를 사전 등록으로 교정한 뒤 새 OOS 자격을 심사한다.
- **결론:** v2 프로세스는 IC·스트레스·DSR·WFO·원장을 모두 작동시켰고,
  IS 기준선에서 승격 후보는 없다. 다음 단계는 (1) 플라시보 매칭 정의
  사전 등록, (2) 2015~2020 장기 이력 또는 2026-12 이후 순수 홀드아웃
  확보, (3) 저회전·저비용 가설의 새 사전 등록이다.
