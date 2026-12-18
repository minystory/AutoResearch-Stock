# H-020 사전 등록 명세: KRX `PIT_MCap Top-100` 외인·기관 동반 양매수 + 저변동 압축 `Donchian 20일` 돌파 + `CoreRegime v2` + `single_100` · 2단 ATR

- **가설 ID**: `H-020` (`h020_krx_top100_dual_flow_squeeze_don20_single100`)
- **작성일**: 2026-12-18 (KST)
- **상태**: 사전 등록 완료 (IS 1-Run 검증 대기, OOS `2024+` 미열람)
- **기반 모듈**: [h017_core.py](../../src/research/h017_core.py), [core_regime.py](../../src/regime/core_regime.py)

---

## 1. 경제적 가설 및 `Step0` 근거

- `H-002`/`H-016`/`H-019`는 외국인+기관 합산(`net_sum`)만 사용해 한쪽 주체의 일방 매수나 패시브 쏠림을 구분하지 못했다.
- `Step0` 읽기전용 진단(`0 trial`) 결과, **`foreign_net > 0` AND `inst_net > 0` 동시 순매수(`>= 3/5`영업일)** 로 수급 주체 합의를 요구하고 **변동성 압축(`HV20 < HV60`) 후 `Donchian 20일 돌파`** 를 포착할 때(`QMJ OFF`), `eff=194`, `t+10 +0.851%`, `t+20 +2.071%`, `t+40 +2.669%`, `>=2.5×ATR 26.3%/31.1%`를 기록했다.
- `H-019`에서 검증된 **`entry_mode="single_100"`** 및 **`FlowScore_5` 횡단면 랭킹** + **동결 2단 ATR 청산**을 결합해 `Stage 1 IS 1-Run (n_trials = 41)`을 수행한다.

---

## 2. 동결 파라미터 (사전 고정, 튜닝 금지)

| 항목 | 동결 값 | 비고 |
|---|---|---|
| 검증 구간 (IS) | `2016-04-01 ~ 2023-12-31` | OOS `2024-01-01+` 봉인 |
| 초기 자본 / 최대 슬롯 비중 | `50,000,000원` / `w_max = 0.25` | 최대 4종목 (`S_min = 1,000,000원`) |
| 진입 모드 · 랭킹 | `entry_mode = "single_100"` / `FlowScore_5[D]` 내림차순 | `FlowScore_5 = sum_5d(net_sum) / ADTV20[D]` |
| 거래 비용 (개별주) | `commission=0.00015`, `slippage=0.002`, `sell_tax=0.0025` | 왕복 `0.68%`, `cost_2x = 1.36%` |
| 레짐 · 유동성 게이트 | `CoreRegime v2` (`102110` `allow_new_entry`), `PIT Top-100`, `ADTV20 >= 20억` | 예열 `>= 65`봉, `QMJ OFF` |
| 동반 양매수 합의 | 최근 5일 중 `(foreign_net > 0) & (inst_net > 0)` 일수 `>= 3`일 AND `sum_5d(net_sum) > 0` | `D`일 종가 확정치 |
| 변동성 압축 · 돌파 | `Close[D] > MA60[D]`, `HV20[D] < HV60[D]`, `Close[D] > Max(Close[D-20..D-1])` | `ATR14[D] > 0` |
| 2단 ATR 청산 (`H-017` 동결) | `tail_cap=10%`, `k_sl=2.00`, `k_arm=1.00`, `k_tp1=2.50`, `k_trail=2.00`, `max_hold=40`, `hard=80`, `-5% Kill-Switch` | `G4` 지터: `k_sl=2.50`, `k_tp1=2.00`, `k_trail=2.50`, `k_arm=1.50` |

---

## 3. 통과 기준 (`Stage 1` & `Stage 2`)

- **G0**: `prefix_invariance_ok`, `state_integrity_ok`, `cost_double_count_ok`, `reentry_gap_ok` 전건 `True`
- **G1~G7**: `G1` 20일 추세 스프레드 `> 0`, `G2` `IS Sharpe >= 0.5` & `|MDD| <= 20%`, `G3` `cost_2x > 0`, `G4` 지터 4종 전건 `> 0`, `G5` 플라시보 5회 상회, **`G6` `alpha_t >= 2.0`**, `G7` Block WFO `>= 0.5`
- **Stage 2**: `DSR >= 0.95` (`n_trials = 41`) & `Block WFO >= 5/8`
