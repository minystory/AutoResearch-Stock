# H-019 사전 등록 명세: KRX `PIT_MCap Top-100` 수급(`Flow5`) + `CoreRegime v2` 장세 분기 `CCI(9)` + `single_100` · 2단 ATR

- **가설 ID**: `H-019` (`h019_krx_top100_cci9_flow_regime_single100`)
- **작성일**: 2026-12-18 (KST)
- **상태**: 사전 등록 완료 (IS 1-Run 검증 대기, OOS `2024+` 미열람, `Step0` 기반 통합 단일 가설)
- **기반 모듈**: [h017_core.py](../../src/research/h017_core.py), [h019_cci_signals.py](../../src/research/h019_cci_signals.py), [core_regime.py](../../src/regime/core_regime.py)

---

## 1. 경제적 가설 및 통합 배경 (`Step0` 결과 반영)

- `Step0` 읽기전용 진단(`0 trial`) 결과:
  - 단순 `CCI(9)` (`H-019` 원안) 및 수급 단독(`H-020a/b`)은 신호의 약 `85~86%`가 `NORMAL_RANGE` 박스권에서 발생해 `t+20` 중앙값이 음수(`-0.71% ~ -1.50%`)로 `Step0 NOGO`였다.
  - 반면 **`Flow5 > 0` 수급 바닥 지지 + `CoreRegime v2` 장세 분기(`H-020a + H-021`)** 결합형은 `eff=113`, `t+5 +0.478%`, `t+20 +1.516%`, `t+40 +2.243% (중앙 +2.285%)`, `>=2.5×ATR` `27.5% / 32.1%`를 기록했다.
- 이를 `entry_mode="single_100"`(100% 일괄 진입, `H-018` 물타기 손절 교훈 반영) 및 `FlowScore_5[D]` `entry_scores` 랭킹(종목코드 편향 제거)과 결합해 단일 공식 가설(`n_trials = 40`)로 검증한다.

---

## 2. 동결 파라미터 (사전 고정, 튜닝 금지)

| 항목 | 동결 값 | 비고 |
|---|---|---|
| 검증 구간 (IS) | `2016-04-01 ~ 2023-12-31` | OOS `2024-01-01+` 봉인 |
| 초기 자본 / 최대 슬롯 비중 | `50,000,000원` / `w_max = 0.25` | 최대 4종목 (`S_min = 1,000,000원`) |
| 진입 모드 · 랭킹 | `entry_mode = "single_100"` / `FlowScore_5[D]` 내림차순 | `FlowScore_5 = sum_5d(net_sum) / ADTV20[D]` |
| 거래 비용 (개별주) | `commission=0.00015`, `slippage=0.002`, `sell_tax=0.0025` | 왕복 `0.68%`, `cost_2x = 1.36%` |
| 레짐 · 유동성 게이트 | `CoreRegime v2` (`102110` `allow_new_entry`), `PIT Top-100`, `ADTV20 >= 20억` | 예열 `>= 65`봉 |
| 공통 추세 · 눌림 | `MA20[D] > MA20[D-5]`, `Close[D] > MA60[D]`, `0.5 <= PullbackDepth20[D] <= 2.0` | `ATR14[D] > 0` |
| `CCI(9)` 트리거 & 수급 | Lambert `CCI9` (`MD==0 -> NaN`): `CCI9[D-1] < -100 & CCI9[D] >= -100`, `sum_5d(net_sum) > 0` | `D`일 종가 확정치 |
| 장세 분기 규칙 | `NORMAL_TREND`: `-130 <= min_5d(CCI9) < -100` / `NORMAL_RANGE`: `min_5d(CCI9) <= -150 & CLV >= 0.65` | 추가 레짐 파라미터 0개 |
| 2단 ATR 청산 (`H-017` 동결) | `tail_cap=10%`, `k_sl=2.00`, `k_arm=1.00`, `k_tp1=2.50`, `k_trail=2.00`, `max_hold=40`, `hard=80`, `-5% Kill-Switch` | `G4` 지터: `k_sl=2.50`, `k_tp1=2.00`, `k_trail=2.50`, `k_arm=1.50` |

---

## 3. 통과 기준 (`Stage 1` & `Stage 2`)

- **G0**: `prefix_invariance_ok`, `state_integrity_ok`, `cost_double_count_ok`, `reentry_gap_ok` 전건 `True`
- **G1~G7**: `G1` 20일 추세 스프레드 `> 0`, `G2` `IS Sharpe >= 0.5` & `|MDD| <= 20%`, `G3` `cost_2x > 0`, `G4` 지터 4종 전건 `> 0`, `G5` 플라시보 5회 상회, **`G6` `alpha_t >= 2.0`**, `G7` Block WFO `>= 0.5`
- **Stage 2**: `DSR >= 0.95` (`n_trials = 40`) & `Block WFO >= 5/8`
