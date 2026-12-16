# H-016+ 아키텍처 설계 (초안): 자본금 무관 `40/30/30` ATR 분할 매수 + 2단 ATR 하이브리드 분할 매도

- **작성일**: 2026-12-16 (KST)
- **상태**: 확정(Approved) — 구조 확정 완료 (`Step0` IS 실측 후 §7 수치 동결 예정)
- **기반 표준**: [hybrid-atr-exit-standard.md](../../research/hybrid-atr-exit-standard.md), [step0-g0-standard.md](../../research/step0-g0-standard.md)
- **대상 모듈**: [flow_tier_signals.py](../../../src/research/flow_tier_signals.py), [step0_h016_flow_tiers.py](../../../scripts/step0_h016_flow_tiers.py)

---

## 1. 의도 · 목표 · 비목표

- **의도**: 자본금 규모(`100만 원` 소액 ~ `1억 원+` 중소 자본)와 무관하게 동일 수식으로 작동하면서, 사용자 투자 방식인 **`40 / 30 / 30` ATR 하락 분할 매수(평단 인하)** 와 **공용 2단 ATR 하이브리드 분할 매도(비용 바닥선 잠금 + 50% 부분 익절 + 트레일링)** 를 결합한다.
- **목표**:
  1. 고정 슬롯 수 상한을 없애고 비중(`w_max`)·최소 실효액(`S_min`)·예약 현금만으로 자본 규모에 적응한다.
  2. 모든 주문(1·2·3차 매수, 비상 손절, 50% 익절, 트레일링·시간손절)을 **`t` 종가 판정 → `t+1` 시초가 시장가(`open[t+1]`)** 로 통일한다.
  3. 다수 매수·매도 체결 환경에서도 `G0`(무룩어헤드, 현금 무결성, FIFO 비용 2회, 재진입 락아웃)와 `TradeRecord` 1건 1행 집계를 유지한다.
- **비목표**: `2024+` OOS 열람, 원장(`experiment_ledger.jsonl` 37행) 수정, Step0 IS 실측 전 임계 수치 사후 최적화.

---

## 2. 유니버스 및 진입 신호 (`D`일 종가 판정)

진입 신호 생성 로직은 [flow_tier_signals.py](../../../src/research/flow_tier_signals.py)를 따르며 `D`일 이하 확정 데이터만 참조한다.

### 2-1. PIT 정제 및 Tier 1~2 바스켓
- `sanitize_share_records_causal`: `PIT_MCap > 600조 원` 또는 직전 유효 스냅샷 대비 `20배` 이상 급변하는 DART 주식수 단위 이상치를 제거하고, 실제 액면분할은 보존한다.
- 정제 후 `PIT_MCap` 상위 `1~50위`를 `Tier 1`, `51~100위`를 `Tier 2`로 구성한다(`Tier 3~4` 및 ETF 오염·비보통주 제외).

### 2-2. 공통 가격·유동성 필터 (`price_pullback_rebound_mask`)
1. `WARMUP_BARS >= 65`
2. 거래가능(`compute_tradable`): `open > 0`, OHLC 유한, `volume > 0`
3. 유동성: `ADTV20 >= 20억 원`
4. 중기 추세: `close[D] > MA60[D]`
5. 단기 눌림: `close[D-1] < close[D-4]`
6. 반등 재개: `close[D] > close[D-1]` **AND** `close[D] > MA5[D]`

### 2-3. 트랙별 추가 조건 및 후보 정렬
| 구분 | Track E (ETF) | Track S (개별주) |
|---|---|---|
| 대상 | `069500`, `229200` | 최신 스냅샷 기준 `Tier 1~2` |
| 수급 조건 | `Tier 1~2` 바스켓 `flow_total_20 > 0` **AND** `flow_breadth_20 >= 0.50` | 종목 20일 누적 `net_sum > 0` **AND** 양(+) 수급 일수 비율 `>= 0.50` |
| 재무 조건 | 해당 없음 | DART QMJ `CFS` 우선 최신 공시: 신선도 `<= 150일`, 영업이익 `> 0`, 부채비율 `0~200%` |
| 후보 정렬 | 종목별 독립 판단 | `(tier 오름차순, -flow_sum_20 내림차순, code 오름차순)` |

---

## 3. 자본 배분 · 현금 예약 · 시장가 체결 규율

### 3-1. 무슬롯 비율 배분식 (자본금 독립)
- `D`일 종가 시점 신규 진입 후보를 우선순위 순으로 순회하며, 이미 보유 중(`HOLD`)이거나 추가 매수 예약 대기 중인 종목은 건너뛴다.
- 종목별 목표 총 투자금:
  $$\text{target\_krw} = \min\Big(\text{가용 현금},\ \max(S_{\min},\ \text{총자본} \times w_{\max})\Big)$$
  - `Track E`: `w_max = 0.50`
  - `Track S`: `w_max` 사전 동결(예: `0.25`)
  - `S_min`: 소액 계좌(`100만 원` 등)에서 억지 분할로 `qty == 0`이 발생하는 것을 막는 최소 유효 주문 기준(예: `100만 원`).
- **고정 슬롯 수 상한 미사용**: 가용 현금(예약 현금 제외)이 남아 있는 한 우선순위 순으로 다음 후보에 배분한다.

### 3-2. 예약 현금 관리 (`reserved_cash`)
- 1차(`40%`) 진입이 승인되면, 2차(`30%`) + 3차(`30%`)에 해당하는 예정 금액 `reserved_krw = target_krw * 0.60`을 즉시 `reserved_cash`로 분리해 다른 종목이 쓰지 못하게 잠근다(1차 체결 후 소수점·단주 잔액은 즉시 `available_cash`로 복귀하며, 2·3차 체결 시에도 실제 체결액과의 차액은 즉시 해제한다).
- `available_cash = total_cash - reserved_cash`로 유지해 `G0 state_integrity_ok`(`cash >= 0`)를 항상 만족시킨다.
- **예약 해지 조건** (아래 중 하나 발생 시 즉시 `available_cash`로 복귀):
  1. 3차(`30%`) 매수 체결 완료
  2. 3차 완료 전 **수익 구간 돌파**(`close[t] >= arm_px`, 즉 `Phase 1` 이상 진입)
  3. **추가 매수 유효 창(`max_scale_in_days`)** 만료
  4. **비상 손절(`emergency_stop`)** 또는 **정체 시간손절(`max_hold`)** 발동

### 3-3. 전 거래 시장가 체결 & 유동성 캡
- **체결 시점**: 모든 매수·매도 주문은 `t`일 종가 판정 후 **`t+1`일 시초가 시장가(`open[t+1]`)** 로 1회 체결한다(지정가 대기 없음).
- **체결 가드 (`kr_guard.py` 정합)**: `t+1` 바가 거래불가(`open <= 0`, 비유한 OHLC, `volume <= 0`)이거나 상한가(매수)/하한가(매도) 잠금이면 해당 주문을 보류하고 다음 거래가능 바까지 이월한다.
- **1회 유동성 상한**: 각 트랑슈 주문액은 `PARTICIPATION_CAP × ADTV20[t]`(`0.5%` 고정, `ADTV 20억` 하한 종목 기준 1회 `1,000만 원`) 이내로 제한하며, 상한 초과 시 해당 한도 수량까지만 체결한다(다일 슬라이싱 미사용).
- **비용**: ETF 왕복 `0.43%`, 개별주 평균 왕복 `0.68%` (`cost_2x` 스트레스 병행; 단, 내부 기준선 산출에는 고정 상수 `BASE_ROUNDTRIP_COST` 사용).

---

## 4. `40 / 30 / 30` ATR 하락 분할 매수 상태 머신

### 4-1. 트랑슈 설계 및 소액 폴백
- 목표 비중 분할: **1차 `40%` → 2차 `30%` → 3차 `30%`**
- **소액 정수 폴백**:
  - `target_krw`로 1주 이상 매수 가능하나 `40%` 금액으로 `qty_1 == 0`인 경우: `Tranche 1`에서 `target_krw` 한도 내 가능 수량(예: 1주)을 1회 일괄 매수하고 `2·3차` 예약 없이 즉시 `scale_in_complete = True`로 표기한다(매도 측 `qty // 2 == 0` 폴백과 대칭).
  - `target_krw`로도 `0주`인 초고가주는 진입을 스킵한다.
  - `2차` 또는 `3차` 시점에 예약금으로 계산한 수량이 `0주`이면 해당 트랑슈는 생략하며, 더 이상 진행 가능한 추가 트랑슈가 없으면 해당 트랑슈 예약금을 해제하고 `scale_in_complete = True`로 전환한다.

### 4-2. 진입 기준값 및 ATR 하락 트리거
- **1차 (`40%`) 체결 (`D+1` 시가)**:
  - `p1 = raw_entry_1 = open[D+1]` (체결 단가)
  - `atr_entry = ATR14[D]` (신호일 기준 고정, `<= 0` 또는 비유한 시 진입 스킵)
  - `filled_tranches = 1`, `scale_in_complete = False` (소액 폴백 일괄 진입 시 `True`), `avg_raw_entry = p1`, `entry_day = D+1`
- **2차 (`30%`) 트리거 (`t >= D+1` 종가)**:
  - `not scale_in_complete`이고 `filled_tranches == 1`이며 추가 매수 유효 창 이내일 때,
  - **`close[t] <= p1 - k_buy1 × atr_entry`** 이면 `t+1` 시가 시장가 매수 예약.
- **3차 (`30%`) 트리거 (`t >= D+1` 종가)**:
  - `not scale_in_complete`이고 `filled_tranches < 3`이며 추가 매수 유효 창 이내일 때,
  - **`close[t] <= p1 - k_buy2 × atr_entry`** (불변식: `0 < k_buy1 < k_buy2`)이면 `t+1` 시가 시장가 매수 예약(체결 시 `scale_in_complete = True`).
- **동시 도달 처리**:
  - `filled_tranches == 1` 상태에서 하루 종가가 곧바로 `p1 - k_buy2 × atr_entry` 이하로 내려오되 `emergency_stop` 초과이면, 하루씩 끊지 않고 **2+3차(`60%`) 합산 수량**을 `t+1` 시가에 일괄 매수 예약한다.

### 4-3. 추가 매수 기한 및 갭하락 취소 가드
- **추가 매수 유효 창 (`max_scale_in_days`)**: `entry_day(D+1)` 포함 `max_scale_in_days` 영업일 이내(예: `max_hold // 2`)까지만 `2·3차` 트리거를 허용한다. 기한 초과 시 미체결 권리 소멸, `reserved_cash` 즉시 해제 및 `scale_in_complete = True` 전환(정체 시간손절 직전 뒤늦은 추가 매수 및 ATR 손절 영구 미작동 방지).
- **체결 시 가중평균 원가 갱신**:
  - `avg_raw_entry = (기존 원시 매수총액 + 신규 원시 체결액) / 총 보유수량`
  - 추가 매수 체결 직후 `avg_raw_entry`를 기준으로 `arm_px`, `tp1_px`, `floor_px`를 즉시 재산출한다.
- **시초가 갭하락 · 장중 이탈 · 지수 폭락 가드**:
  - **시초가 갭하락**: `t`일 종가로 `2·3차` 매수를 예약했더라도 `t+1`일 시초가가 이미 비상 손절선 이하(`open[t+1] <= emergency_stop`)에서 형성되면 추가 매수를 취소하고 보유분만 전량 청산으로 전환한다.
  - **개별 종목 장중 하락(실운용 vs 일봉 백테스트 구분)**: 실운용에서는 장중 `stop_px` / `emergency_stop` 이탈 시점 즉시 시장가 전량 매도한다. 단, 본 프로젝트의 일봉 OHLCV 백테스트 캐시에는 분봉 데이터가 없으므로, 장중 `high`/`low` 선후 룩어헤드를 피하기 위해 백테스트에서는 **`t`일 종가 판정 → `t+1`일 시초가 시장가 전량 매도**(및 `open[t+1] <= emergency_stop` 시 갭하락 즉시 전량 매도)로 인과적 근사한다.
  - **지수 폭락 일괄 청산 (Portfolio Market Kill-Switch)**: 기준 지수(`102110` 또는 `069500`)가 사전 고정 급락 임계치(예: 일간 하락률 `-market_crash_pct` 또는 `-k_mkt × ATR14_index`) 이하로 폭락 시, **모든 종목의 미체결 추가 매수 예약을 즉시 해지하고 보유 주식 전량을 시장가 일괄 매도**한다(일봉 백테스트는 `t` 종가 기준 지수 폭락 판정 → `t+1` 시초가 전량 매도; 지수 급락 임계치는 특정 과거 폭락일 과적합 방지를 위해 `H-016` prereg에서 고정 상수로 잠근다).

---

## 5. 손절 및 2단 ATR 하이브리드 분할 매도 ([hybrid-atr-exit-standard.md](../../research/hybrid-atr-exit-standard.md) 확장)

### 5-1. 기준선 정의 (현재 평단 `avg_raw_entry` 및 고정 `atr_entry` 기반)
- `emergency_stop` (1~2차 중 꼬리 비상 손절선, `p1` 기준 고정): `p1 × (1 - tail_cap_pct)`
  - **기하 불변식 (필수)**: 진입일 `D` 기준 `p1 - k_buy2 × atr_entry > emergency_stop` 성립 필수(변동성이 너무 커 3차 매수선이 비상 손절선 아래에 놓이는 종목·파라미터 조합은 `D`일 진입 금지 또는 `tail_cap_pct` 여유 확보).
- `atr_stop` (3차 완료 후 ATR 손절선): `max(avg_raw_entry - k_sl × atr_entry, avg_raw_entry × (1 - tail_cap_pct))`
- `arm_px` (Phase 1 활성화선): `avg_raw_entry + max(2 × BASE_ROUNDTRIP_COST × avg_raw_entry, k_arm × atr_entry)`
- `tp1_px` (Phase 2 부분익절선): `avg_raw_entry + max(3 × BASE_ROUNDTRIP_COST × avg_raw_entry, k_tp1 × atr_entry)` (불변식: `arm_px < tp1_px`)
- `floor_px` (비용 보존 바닥선): `ceil(avg_raw_entry × (1 + BASE_ROUNDTRIP_COST + safety_margin))`

### 5-2. 일별 종가 상태 판정 (`t = D+1`부터)
1. **고점 갱신**: `h_max_close = max(h_max_close, close[t])`
2. **수익 래치 전이** (`Phase 0 → Phase 2` 1봉 직행 허용):
   - `close[t] >= arm_px`: `armed = True` → **미체결 추가 매수 예약 즉시 해지**
   - `close[t] >= tp1_px`: `armed = True; tp1_taken = True` → **미체결 추가 매수 예약 즉시 해지**
3. **유효 스탑 `stop_px` 산출 (단조 상향, 절대 하락 금지)**:
   - `candidate = emergency_stop`
   - **`scale_in_complete == True` (3차 완결, 소액 폴백, 기한 만료 포함) 시**: `candidate = max(candidate, atr_stop)`
   - `armed` 시: `candidate = max(candidate, floor_px)`
   - `tp1_taken` 시 (롤링 `ATR14[t]`): `candidate = max(candidate, h_max_close - k_trail × ATR14[t])`
   - `stop_px = max(stop_px, candidate)`

### 5-3. 청산 우선순위 (`t` 종가 판정 → `t+1` 시초가 시장가 체결)
1. **전량 손절 / 지수 폭락 / 트레일링 청산 (최우선)**:
   - 지수 폭락 Kill-Switch 발동, 또는 개별 종목 `close[t] <= stop_px`(혹은 `open[t+1] <= emergency_stop`)이면 미체결 매수 예약을 즉시 해지하고 보유 잔량 전량 시장가 매도 (`not scale_in_complete`일 때는 `stop_px == emergency_stop` 또는 이미 `armed`/`tp1_taken`인 `floor_px`/트레일링선만 작동).
2. **정체 시간손절 (`Phase 0·1` 한정)**:
   - `not tp1_taken` 상태에서 보유일수(`entry_day(D+1) = 1일째`) `>= max_hold`이면 미체결 매수 예약을 해지하고 `t+1` 시가 전량 매도 (`Phase 2` 도달 시 면제, 필요 시 `hard_max_hold` 병행).
3. **50% 부분 익절 (Phase 2 첫 도달 시 1회)**:
   - 전량 청산 조건이 미발동이고 `tp1_taken and not tp1_executed`이면 `qty_1 = qty // 2` 계산.
   - `qty_1 >= 1`이면 `t+1` 시가 `qty_1`주 매도(유동성 상한 내); `qty_1 == 0`이면 부분 매도 없이 `tp1_executed = True` 처리 후 `100%` 트레일링 폴백.
   - *(전량 청산 우선 규율로, 부분 매도와 추가 매수가 같은 날 겹칠 수 없도록 `arm_px` 이상 도달 시 추가 매수를 먼저 해지한다.)*

---

## 6. `G0` 무결성 · 회계 집계 · 파라미터 규율

1. **`G0 state_integrity_ok`**: `available_cash >= 0`, `reserved_cash >= 0`, `invested <= equity`, `total_cash = available_cash + reserved_cash` 불변식 일별 검증.
2. **`G0 cost_double_count_ok` & FIFO 정산**:
   - 최대 3회 매수(40/30/30)와 최대 2회 매도(50% 익절/잔여 청산)를 **FIFO 하위 로트**로 매칭해 모든 완결 로트가 `(entry_cost_n=1, exit_cost_n=1)`을 만족하게 검증한다.
   - 추가 불변식: `sum(buy_qty) == sum(sell_qty) == sum(fifo_lot_qty)` 및 총 매수/매도 금액·수수료 일치.
3. **`TradeRecord` 1포지션 1행**: 분할 횟수와 무관하게 **원 포지션(1차 진입 ~ 완전 `FLAT` 청산) 1건당 1행**(가중평균 매수가/매도가, 합산 손익, 최종 완전 청산일)으로 집계해 `G2` 거래수·승률·보유일 왜곡을 차단한다.
4. **재진입 락아웃 (`reentry_gap_ok`)**: 부분 매수·부분 익절 시점이 아닌 **완전 `FLAT` 체결 봉** 기준으로 손절/시간손절 후 `N`봉, 이익/트레일링 후 `1`봉 분리 검증한다.
5. **파라미터 과적합 통제 (`G4`)**:
   - 사전 고정 상수: `40/30/30` 비중, `w_max`, `S_min`, `PARTICIPATION_CAP = 0.005`, `tail_cap_pct`, `market_crash_threshold`, `safety_margin`, `max_scale_in_days`, `max_hold`, `lockout_bars`.
   - `G4` 지터 파라미터(4종 이내): `k_buy1/k_buy2`(하락 매수 간격), `k_sl`(완료 후 ATR 손절 배수), `k_tp1`(부분익절 배수), `k_trail`(롤링 트레일링 배수).

---

## 7. 확정 결과 및 Step0 이후 prereg 동결 항목

1. **`PARTICIPATION_CAP` (확정)**: **`0.5%` (`0.005`)** — `ADTV20 = 20억 원` 하한 기준 1회 `1,000만 원`.
2. **하락·폭락 청산 규율 (확정)**:
   - 개별 종목 장중 하락은 실운용 즉시 시장가 전량 매도, 일봉 백테스트는 `t` 종가 판정 → `t+1` 시가(`open[t+1] <= emergency_stop` 시 즉시 전량 매도·추가매수 취소)로 인과적 구현.
   - 지수 자체 폭락(Kill-Switch) 시 모든 예약 해지 및 보유 주식 전량 시장가 매도.
3. **다음 절차 — Step0 IS 실측 후 수치 동결 (확정)**:
   - 보류 중인 **Step0([step0_h016_flow_tiers.py](../../../scripts/step0_h016_flow_tiers.py)) IS 실측**을 먼저 실행해 Track E/S 진입 빈도·`ATR` 분포를 확인한다.
   - 그 결과를 바탕으로 `H-016` 사전 등록(`prereg`)에서 고정 상수(`w_max`, `S_min`, `tail_cap_pct`, `market_crash_threshold`, `max_scale_in_days`, `max_hold`, `lockout_bars`)와 `G4` 지터 배수 4종(`k_buy1/k_buy2`, `k_sl`, `k_tp1`, `k_trail`)의 수치를 최종 동결한다.
