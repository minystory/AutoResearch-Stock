# 0-Trial 정본 `FR+B60` 병목 정량 진단 보고서

- **작성일**: `2026-12-23 KST` | **0-Trial** | `OOS(2024+)` 봉인 | 보호 파일·실전 경계 **0줄 변경**
- **정본 재현 검증**: `IS-Train +3.64%` (기대 `+3.64%`), `IS-Val +0.34%` (기대 `+0.34%`), `invariants_ok=True`

## 1. 레짐 일수 및 실질 노출률·이중 축소(`target_budget × regime.scale`)

| 구간 | 거래일 | `NORMAL_TREND` | `NORMAL_RANGE` | `STRESS/BEAR/CRISIS` | 평균 노출(전체/오픈) | 중앙/P90(오픈) | 평균 보유슬롯 | `slot_full`일 |
|:--|---:|---:|---:|---:|:--|:--|:--:|---:|
| `IS-Train` | `1167` | `79` | `572` | `516` | `5.72% / 9.61%` | `6.94% / 22.46%` | `0.87` | `11` |
| `IS-Val` | `739` | `21` | `296` | `422` | `4.15% / 8.25%` | `6.40% / 20.20%` | `0.75` | `13` |

| 구간 | 평균 `stop_dist%` | `scale` 적용 전 예산% | `scale` 평균 | `scale` 적용 후 예산% | `vol_scalar`(오픈) 평균/중앙 | 바인딩 제약 (`sizing_binding_counts`) |
|:--|---:|---:|---:|---:|:--|:--|
| `IS-Train` | `13.72%` | `9.11%` | `0.79` | `7.35%` | `0.95 / 1.00` | `{'target_atr_risk': 145, 'adtv_part_cap': 4, 'max_position_20pct': 1}` |
| `IS-Val` | `14.66%` | `8.38%` | `0.74` | `6.26%` | `0.91 / 1.00` | `{'target_atr_risk': 74, 'adtv_part_cap': 6}` |

## 2. 진입 깔때기(Funnel) 통과율

| 구간 | 일평균 `L1` | `L2` (락아웃 전/후) | `Rank Top10` | 일평균 `BUY` 신호 | `Entry` 검사/통과(통과율) | `BUY` 거부 |
|:--|---:|:--|---:|---:|:--|:--|
| `IS-Train` | `981.3` | `90.5 / 90.5` | `9.9` | `0.14` | `6493 / 158 (2.43%)` | `{'halted_or_invalid_open': 1}` |
| `IS-Val` | `1265.6` | `110.9 / 110.9` | `10.0` | `0.11` | `3163 / 83 (2.62%)` | `{}` |

### 진입 탈락 사유(중복 카운트 — 오픈 레짐일 `Rank Top10` 기준)

- **IS-Train `L2` 탈락**: `{'cci_oversold_3d_fail': 754880, 'ma20_slope_fail': 605448, 'stop_lockout': 10}`
- **IS-Train `Entry` 탈락**: `{'cur_fast_gt_entry_max': 1744, 'rebound_or_confirm_fail': 4168, 'volume_ratio_lt_min': 4229, 'close_position_lt_min': 2398, 'prev_fast_gt_confirm': 324, 'cci_slow_lt_min': 80}`
- **IS-Val `L2` 탈락**: `{'ma20_slope_fail': 520807, 'cci_oversold_3d_fail': 605738, 'stop_lockout': 10}`
- **IS-Val `Entry` 탈락**: `{'prev_fast_gt_confirm': 225, 'cur_fast_gt_entry_max': 1060, 'rebound_or_confirm_fail': 1884, 'volume_ratio_lt_min': 1928, 'close_position_lt_min': 1107, 'cci_slow_lt_min': 37}`

## 3. 청산 사유 및 `D→D+1` 갭 초과 손실 분포

| 구간 | 청산 사유 | 건수 | 실현손익(KRW) | 평균% | 최악% | 명목손절% | 초과분 평균/P10/최악(`pp`) |
|:--|:--|---:|---:|---:|---:|---:|:--|
| `IS-Train` | `atr_stop` | `15` | `-7,109,162` | `-15.14%` | `-36.16%` | `-12.06%` | `-3.08 / -8.97 / -21.01` |
| `IS-Train` | `cci_overbought` | `122` | `+12,473,269` | `+3.96%` | `-14.23%` | `-13.90%` | `+17.86 / +6.60 / +1.84` |
| `IS-Train` | `cci_trend_break` | `7` | `-2,426,521` | `-10.84%` | `-16.95%` | `-11.85%` | `+1.00 / +0.09 / -0.13` |
| `IS-Train` | `time_stop` | `3` | `-743,098` | `-13.15%` | `-15.68%` | `-19.52%` | `+6.36 / +1.35 / +0.44` |
| `IS-Val` | `atr_stop` | `8` | `-3,579,214` | `-15.54%` | `-23.13%` | `-13.80%` | `-1.74 / -3.72 / -6.18` |
| `IS-Val` | `cci_overbought` | `63` | `+6,011,016` | `+3.68%` | `-12.86%` | `-14.59%` | `+18.27 / +7.02 / +3.60` |
| `IS-Val` | `cci_trend_break` | `5` | `-1,699,754` | `-13.28%` | `-26.44%` | `-15.58%` | `+2.30 / -0.27 / -0.58` |
| `IS-Val` | `time_stop` | `3` | `-481,359` | `-7.27%` | `-8.51%` | `-22.24%` | `+14.97 / +6.96 / +5.31` |

## 4. 거래비용 분해 (초기자본 `50M` 대비)

| 구간 | 배수 | 순수익% | 체결(매수/매도) | 수수료(KRW / %p) | 거래세(KRW / %p) | 슬리피지(KRW / %p) | 합계(KRW / %p) |
|:--|:--|---:|:--|:--|:--|:--|:--|
| `IS-Train 1x` | `1x` | `+3.64%` | `149/147` | `156,743 (0.31%p)` | `1,521,834 (3.04%p)` | `2,089,911 (4.18%p)` | `3,768,488 (7.54%p)` |
| `IS-Train 2x` | `2x` | `-4.14%` | `149/147` | `302,297 (0.60%p)` | `2,931,715 (5.86%p)` | `4,030,606 (8.06%p)` | `7,264,617 (14.53%p)` |
| `IS-Val 1x` | `1x` | `+0.34%` | `80/79` | `76,437 (0.15%p)` | `557,320 (1.11%p)` | `1,019,161 (2.04%p)` | `1,652,919 (3.31%p)` |
| `IS-Val 2x` | `2x` | `-3.61%` | `80/79` | `149,900 (0.30%p)` | `1,090,718 (2.18%p)` | `1,998,661 (4.00%p)` | `3,239,279 (6.48%p)` |

## 5. 수익 편중도 (실현손익 기준)

| 구간 | 총 실현손익(KRW) | Top1 (`종목`) | Top3(KRW) | Top5(KRW) | Top1 제외 | Top3 제외 | Top5 제외 |
|:--|---:|:--|---:|---:|---:|---:|---:|
| `IS-Train` | `+2,194,488` | `+1,245,708` (`014160`) | `+2,873,938` | `+4,354,747` | `+948,780` | `-679,450` | `-2,160,259` |
| `IS-Val` | `+250,690` | `+994,095` (`024740`) | `+1,846,159` | `+2,580,689` | `-743,406` | `-1,595,469` | `-2,329,999` |

## 6. 부록 — `CostModel` 호출처 감사

- 집계: `{'explicit_slippage(expr)': 23, 'default_call': 8, 'research_factory_0.002': 3, 'explicit_slippage(0.004)': 1}` (총 `35`곳)

| 파일 | 라인 | 호출 | 모드 |
|:--|---:|:--|:--|
| `trading_engine/src/trading_engine/execution/cost_model.py` | `93` | `CostModel` | `explicit_slippage(expr)` |
| `trading_engine/src/trading_engine/execution/execution_simulator.py` | `38` | `CostModel` | `default_call` |
| `trading_engine/scripts/diagnose_fr_b60_bottlenecks.py` | `119` | `CostModel` | `default_call` |
| `trading_engine/scripts/diagnose_fr_b60_bottlenecks.py` | `199` | `build_research_cost_model` | `research_factory_0.002` |
| `trading_engine/scripts/run_cci_tuned_study.py` | `414` | `build_research_cost_model` | `research_factory_0.002` |
| `trading_engine/scripts/run_fr_b60_tp1_ablation.py` | `106` | `build_research_cost_model` | `research_factory_0.002` |
| `src/backtest/cross_sectional.py` | `46` | `CostModel` | `explicit_slippage(expr)` |
| `src/backtest/cross_sectional.py` | `139` | `CostModel` | `default_call` |
| `src/backtest/engine.py` | `167` | `CostModel` | `explicit_slippage(expr)` |
| `src/backtest/engine.py` | `275` | `CostModel` | `default_call` |
| `src/backtest/engine.py` | `624` | `CostModel` | `explicit_slippage(expr)` |
| `src/backtest/engine.py` | `1078` | `CostModel` | `explicit_slippage(expr)` |
| `src/backtest/hybrid_portfolio.py` | `234` | `CostModel` | `explicit_slippage(expr)` |
| `src/portfolio/cross_asset_voltarget.py` | `92` | `CostModel` | `explicit_slippage(expr)` |
| `src/portfolio/cross_asset_voltarget.py` | `401` | `CostModel` | `explicit_slippage(expr)` |
| `src/portfolio/h006_voltarget_engine.py` | `467` | `CostModel` | `explicit_slippage(expr)` |
| `src/portfolio/h007_canary_riskparity.py` | `400` | `CostModel` | `explicit_slippage(expr)` |
| `src/portfolio/h008_pair_beta_neutral.py` | `426` | `CostModel` | `explicit_slippage(expr)` |
| `src/portfolio/h009_residual_mom.py` | `611` | `CostModel` | `explicit_slippage(expr)` |
| `src/portfolio/h010_erc_shrinkage.py` | `447` | `CostModel` | `explicit_slippage(expr)` |
| `src/research/edge_stress.py` | `63` | `CostModel` | `explicit_slippage(expr)` |
| `src/research/edge_stress.py` | `333` | `CostModel` | `default_call` |
| `src/research/edge_stress.py` | `485` | `CostModel` | `explicit_slippage(expr)` |
| `src/research/h002_validation.py` | `253` | `CostModel` | `explicit_slippage(expr)` |
| `src/research/h003_validation.py` | `140` | `CostModel` | `explicit_slippage(expr)` |
| `src/research/h004_validation.py` | `290` | `CostModel` | `explicit_slippage(expr)` |
| `src/research/h005_validation.py` | `291` | `CostModel` | `explicit_slippage(expr)` |
| `src/research/h006_validation.py` | `315` | `CostModel` | `explicit_slippage(expr)` |
| `src/research/h007_validation.py` | `149` | `CostModel` | `explicit_slippage(expr)` |
| `src/research/h010_validation.py` | `155` | `CostModel` | `explicit_slippage(expr)` |
| `src/research/hybrid_validation.py` | `136` | `CostModel` | `explicit_slippage(expr)` |
| `scripts/run_backtest.py` | `90` | `CostModel` | `default_call` |
| `scripts/run_h011.py` | `638` | `CostModel` | `default_call` |
| `scripts/run_h011.py` | `642` | `CostModel` | `explicit_slippage(0.004)` |
| `scripts/run_real_backtest.py` | `119` | `CostModel` | `default_call` |
