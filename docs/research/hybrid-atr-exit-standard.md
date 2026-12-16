# 2단 ATR 적응형 A+B 하이브리드 청산 표준 (Hybrid ATR Exit Standard)

> 작성일: 2026-12-16 (KST)
> 성격: 신규 가설(`H-016+`) 스윙/타이밍형 전략을 위한 공용 청산 아키텍처 표준 (`closed` 가설 소급 적용 금지).

---

## 1. 목적 및 적용 전제

- **목적**: 진입 후 KRX 왕복 비용(`cost_2x` 포함)과 일간 노이즈를 확실히 상회한 포지션에 대해, ① **비용 보존 바닥선 잠금(A)** 으로 손실 전환을 차단하고, ② 상위 목표 도달 시 **50% 부분 익절(B)** 로 수익을 확정하며, ③ 잔여 물량은 **단조 상향 ATR 트레일링(A)** 으로 추세를 끝까지 추종한다.
- **적용 전제 (`krx-alpha-hypothesis` · `step0-g0-standard`)**:
  - 본 청산 규칙은 진입 자체의 기대폭이 최소 `2.5~3.0×ATR` 이상 뻗을 수 있는 중기 추세·수급·돌파 스윙 전략에 한해 사용한다.
  - `Step0`의 `fixed_horizon_returns`(`t+10`/`t+20`) 방향성이 비용 미만인 진입식 위에 본 청산만 얹어 성과를 만드는 것은 `exit_overfit_flag` 위험이므로 금지한다.

---

## 2. 상태 머신 및 인과적 체결 규칙 (`D` 종가 판정 → `D+1` 시가 체결)

### 2-1. 진입 시 확정 상수 (체결일 `D+1` 시가 체결 직후 고정)
- `raw_entry`: 원시 시가 체결 단가 (`int(round(open[D+1]))`) — 모든 목표·손절·바닥 기준선은 `cost_2x` 시 트리거가 흔들리지 않도록 비용 미포함 원시 단가와 고정 기준 비용 상수(`BASE_ROUNDTRIP_COST`)로 산출한다(실제 회계·손익에는 `buy_price`/`sell_price` 적용).
- `atr_entry`: 신호일 `D` 종가 기준 `ATR14[D]` (유효하지 않거나 `<= 0`이면 진입 스킵)
- `initial_stop` (가격 손절 + 꼬리 비상 상한): `max(raw_entry - k_sl * atr_entry, raw_entry * (1 - tail_cap_pct))`
  - `tail_cap_pct`는 평상시 ATR 손절과 겹쳐 `G4` 지터를 무력화하지 않는 비상 꼬리 상한으로 설정한다(예: ETF `0.08~0.10`).
- `arm_px` (Phase 1 활성화선): `raw_entry + max(2 * BASE_ROUNDTRIP_COST * raw_entry, k_arm * atr_entry)`
- `tp1_px` (Phase 2 부분익절선): `raw_entry + max(3 * BASE_ROUNDTRIP_COST * raw_entry, k_tp1 * atr_entry)` (불변식: `arm_px < tp1_px` 필수)
- `floor_px` (비용 보존 바닥선): `ceil(raw_entry * (1 + BASE_ROUNDTRIP_COST + safety_margin))`
  - **불변 규율**: `BASE_ROUNDTRIP_COST`와 `safety_margin`은 사전 등록 시 고정 상수로 잠그며, `G3 cost_2x` 스트레스 실행 중에도 임계선을 변경하지 않는다.
- 단조 상태 래치: `armed = False`, `tp1_taken = False`, `tp1_executed = False`, `h_max_close = close[D+1]`, `stop_px = initial_stop`

### 2-2. 일별 종가 판정 (체결일 `t = D+1` 종가부터 매 거래일)
1. **종가 기준 고점 갱신 (`H_max = close`)**:
   - `close[t]`가 유한·`> 0`이면 `h_max_close = max(h_max_close, close[t])`
2. **단방향 상태 래치 갱신** (`Phase 0 → Phase 2` 1봉 직행 허용):
   - `if close[t] >= arm_px: armed = True`
   - `if close[t] >= tp1_px: armed = True; tp1_taken = True`
3. **유효 스탑선 `stop_px` 계산 (단조 상향, 절대 하락 금지)**:
   - `candidate = initial_stop`
   - `if armed: candidate = max(candidate, floor_px)`
   - `if tp1_taken and isfinite(ATR14[t]) and ATR14[t] > 0: candidate = max(candidate, h_max_close - k_trail * ATR14[t])`
   - `stop_px = max(stop_px, candidate)`
   - *원칙*: `initial_stop`·`arm_px`·`tp1_px`는 진입일 `ATR14[D]` 고정, `Phase 2` 트레일링 폭만 보유 중 롤링 `ATR14[t]`를 사용한다.
4. **청산 우선순위 (전량 청산 > 50% 부분 익절)**:
   - **전량 청산 우선**:
     1) **가격 손절 / 트레일링 청산**: `close[t] <= stop_px`이면 `t+1` 시가 보유 잔량 전량 매도 예약(`tp1` 예약이 있었더라도 전량 청산이 대체).
     2) **정체 시간손절 (Phase 0·Phase 1 한정)**: **`not tp1_taken`** 인 상태에서 보유일수(체결일 `D+1 = 1일째`) `>= max_hold`이면 `t+1` 시가 전량 매도 예약 (`Phase 1` 횡보 좀비 포지션 방지; `Phase 2` 진입 시 면제하되 필요 시 별도 `hard_max_hold` 절대 상한 병행).
     3) **보조 지표 무효화 손절 미사용**: `MA` 이탈 등 추가 지표 손절은 두지 않고 가격 손절과 정체 시간손절만 유지한다.
   - **50% 부분 익절 (`B`)**: 전량 청산 조건이 미발동하고 `tp1_taken and not tp1_executed`이면 `qty_1 = qty // 2` 계산.
     - `qty_1 >= 1`이면 `t+1` 시가 `qty_1`주 매도 예약.
     - `qty_1 == 0`(1주 등 분할 불가 소액 슬롯)이면 부분 매도 없이 `tp1_executed = True`로 표기하고 `100%` 트레일링 모드로 폴백.

### 2-3. 익일 시가 체결 가드 (`kr_guard.py` 정합)
- `t+1` 바가 거래불가(`open <= 0`, 비유한 OHLC, `volume <= 0`)이거나 하한가 잠금(`_locked_limit_down`)이면 체결을 보류(`halt`)하고 다음 거래가능 바까지 이월한다.
- 이월 중 종가 기준 전량 청산 조건이 새로 발동하면 부분 매도 예약을 전량 청산으로 승격한다.

---

## 3. G0 · 게이트 · 파라미터 규율

1. **G0 `cost_double_count_ok` 정합**:
   - 50% 분할 매도가 실행되면 `cost_counts` 계측 배열에서는 원 진입 1건을 **2개의 완결 하위 로트(`qty_1`주, `qty - qty_1`주)** 로 분리해 각 로트가 `(entry_cost_n=1, exit_cost_n=1)`을 만족하게 한다.
   - 전역 `total_buy_calls` 대조 시 원 진입 수 대비 분할 로트 보정 불변식을 명시해 비용 이중/누락 계산을 방지한다.
2. **G2 `total_trades >= 30` 및 `summary` 승률·보유일 왜곡 방지**:
   - `TradeRecord`는 분할 로트가 아니라 **원 진입(parent position) 1건당 1행**(가중평균 매도가·합산 `profit_krw`·최종 완전 청산일 기준)으로 집계해 `total_trades`, `hit_ratio_pct`, `profit_factor`, `avg_hold_days`가 `2배`로 부풀려지는 것을 차단한다.
3. **재진입 락아웃 (`reentry_gap_ok`) 분리 검증**:
   - 기산 시점은 50% 부분 익절 시점이 아니라 **잔여 물량까지 모두 매도되어 `FLAT`이 된 완전 청산 체결 봉**이다.
   - 손절(`STOP_LOSS` / `TIME_STOP`) 후 `N`봉 락아웃(예: 5봉)과 트레일링/이익 청산 후 `1`봉(당일 재진입 금지)을 차등 적용할 경우, `reentry_gap_ok`는 손절 청산 봉 집합에 대해 `min_gap_bars=N`으로, 전체 청산 봉 집합에 대해 `min_gap_bars=1`로 분리 검증한다.
4. **파라미터 과적합 및 지터 불변식 통제 (`exit_overfit_flag` / `G4`)**:
   - `safety_margin`, `tail_cap_pct` 등 보조 상수는 사전 등록에서 고정하고 `G4` 지터 파라미터를 4종 이내로 제한하며, 모든 지터 조합에서 `arm_px < tp1_px`가 성립해야 한다.
