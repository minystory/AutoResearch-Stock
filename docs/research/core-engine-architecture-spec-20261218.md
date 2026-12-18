# AutoResearchStock 레짐 · 매수 · 매도 엔진 상세 명세서

- **작성일**: 2026-12-18 (KST)
- **기준 코드**:
  - 레짐 엔진: [core_regime.py](../../src/regime/core_regime.py) (`CoreRegimeEngine` v2)
  - 매수·매도 분할 코어: [h017_core.py](../../src/research/h017_core.py) (`40/30/30` + 2단 ATR)
  - 인과 신호 빌더 (예시): [h018_signals.py](../../src/research/h018_signals.py), [flow_tier_signals.py](../../src/research/flow_tier_signals.py)
  - 백테스트·실전 엔진 연동부: [engine.py](../../src/backtest/engine.py), [market_state.py](../../trading_engine/src/trading_engine/strategy/market_state.py), [engine.py](../../trading_engine/src/trading_engine/backtest/engine.py)
- **거버넌스 상태**: `experiment_ledger.jsonl` `39`행, OOS(`2024-01-01+`) 미열람 유지

---

## 1. 전체 엔진 아키텍처 및 `D → D+1` 인과 실행 타임라인

모든 의사결정은 **`D`일 종가 확정 데이터(`<= D`)로만 판정**하고, 실제 주문 체결은 **`D+1`일 시초가 시장가(`open[D+1]`)** 에서 실행하여 미래참조(Lookahead Bias)를 원천 차단합니다.

### 1-1. 일별 실행 파이프라인

```mermaid
flowchart TD
    A["D+1 장 시작 (Open Phase)"] --> O1["1. 전량 청산 & 시초가 갭 비상손절"]
    O1 --> O2["2. TP1 50% 부분 익절 (Phase 2)"]
    O2 --> O3["3. 2·3차 분할 추가 매수 (30% / 60%)"]
    O3 --> O4["4. 1차 신규 진입 (40%) & 현금 예약"]
    O4 --> C0["D+1 장 마감 (Close Phase)"]
    C0 --> C1{"평가 구간 최종 봉인가?"}
    C1 -- 예 --> C1A["잔여 포지션 종가 강제 청산 (EARLY_FAIL)"]
    C1 -- 아니오 --> C2{"기준 지수 일간 수익률 <= -5%?"}
    C2 -- 예 --> C2A["Portfolio Kill-Switch: 예약 해지 & 전량 청산 예약"]
    C2 -- 아니오 --> C3["보유 포지션 판정: 래치/스탑선 -> 손절/트레일링 -> 시간손절 -> TP1 -> 2·3차 매수 예약"]
    C3 --> C4["CoreRegimeEngine v2 판정 + 미보유 종목 1차 신규 진입 예약"]
    C4 --> MTM["D+1 종가 시가평가 (MTM) 및 다음 거래일로 이월"]
```

### 1-2. 모듈별 책임 경계

| 계층 | 핵심 파일 | 역할 및 독립성 |
|---|---|---|
| **공용 레짐 엔진** | [core_regime.py](../../src/regime/core_regime.py) | 전략 독립적 시장 국면(`EngineRegime`)·노출 상한(`max_gross_exposure`)·진입 가부(`allow_new_entry`) 산출 |
| **분할 매수·매도 코어** | [h017_core.py](../../src/research/h017_core.py) | `40/30/30` 분할 매수, 예약 현금(`reserved_cash`), 2단 ATR 청산, Kill-Switch, FIFO 로트 정산 |
| **연구용 백테스트 엔진** | [engine.py](../../src/backtest/engine.py) | `run_backtest(..., core_regime_market=...)` opt-in 레짐 게이트(신규 진입 차단, 노출 스케일링, `CRISIS` 시가 청산) |
| **실전/이벤트 엔진** | [market_state.py](../../trading_engine/src/trading_engine/strategy/market_state.py), [engine.py](../../trading_engine/src/trading_engine/backtest/engine.py) | `src.*` 직접 의존 없이 `RegimeGate` `Protocol` 덕타이핑으로 `BacktestEngine.run(..., get_regime=...)` 연동 |
| **포트폴리오 백테스트** | [cross_sectional.py](../../src/backtest/cross_sectional.py), [hybrid_portfolio.py](../../src/backtest/hybrid_portfolio.py) | `build_regime_exposure_map(...)` 출력(`dict[date, float]`)을 `regime_exposure` 인자로 직접 수용 |

---

## 2. 레짐 엔진 상세 명세 (`CoreRegimeEngine` v2)

기준 지수(`102110` TIGER 200 일봉)만을 입력으로 사용하는 **1+2축(추세 + 변동성·충격)** 을 기본 프로파일로 채택하며, 3축 내부 시장 폭(`breadth_60`)은 선택적 확장(`None` 전달 시 자동 강등)입니다.

### 2-1. 사전 동결 상수 (`CoreRegimeConfig`, `v2`)

| 축 | 파라미터 | 기본값 (`v2`) | 설명 |
|---|---|---:|---|
| 공통 | `_TRADING_DAYS_PER_YEAR` | `252.0` | 연율화 기준 거래일수 (예열 `200`봉 미만·비유한 값 시 `UNKNOWN` fail-closed) |
| **1축 (추세)** | `ma_window` / `mom_window` | `200` / `120` | 장기 이동평균선 및 120영업일 수익률 모멘텀 |
| 1축 | `trend_band` | `0.02` (`±2%`) | `MA200` 상·하단 히스테리시스 버퍼 |
| 1축 | `trend_confirm_days` / `trend_min_stay` | `2` / `5` | 상태 전이 연속 확인일수 및 최소 체류 영업일 |
| 1축 (선택) | `enable_fast_reclaim` | `False` | `MA60 + 1%` 조기 회복 기능 (기본 비활성화; 활성화 시 `reclaim_ma_window=60`, `reclaim_band=0.01`, `reclaim_confirm_days=3`) |
| **2축 (변동성·충격)** | `hv_short` / `hv_long` / `vol_ema_span` | `20` / `60` / `5` | 단·장기 연환산 실현변동성 및 `vol_scalar` 평활 EMA |
| 2축 | `target_vol` / `min_vol_scalar` | `0.15` / `0.25` | 목표 연변동성 `15%`, 최소 축소 배율 `25%` |
| 2축 | `stress_hv_enter` / `stress_min_hv20` | `1.30` / `0.18` | `HV20/HV60 >= 1.30` **AND** `HV20 >= 18%` 동시 충족 시 `STRESS` 진입 (`v2` 핵심 개선) |
| 2축 | `stress_hv_exit` / `stress_min_stay` | `1.10` / `5` | `STRESS` 해제 비율 및 최소 체류 `5`영업일 |
| 2축 | `crisis_daily_drop` | `0.05` (`-5%`) | 기준 지수 일간 수익률 `<= -5%` 시 즉시 `CRISIS` 발동 |
| **3축 (장세 성격)** | `er_window` / `trend_er_min` | `60` / `0.30` | 60일 Kaufman Efficiency Ratio (`NORMAL_TREND` vs `NORMAL_RANGE` 구분) |
| 3축 (선택) | `trend_breadth_min` / `stress_breadth_enter` / `stress_breadth_exit` | `0.50` / `0.30` / `0.40` | `breadth_60` 제공 시에만 적용 (`None`이면 무시) |

### 2-2. 핵심 지표 산출식 (`compute_market_features`)

- $MA_{200,t} = \frac{1}{200}\sum_{i=0}^{199} C_{t-i}$, $\quad MOM_{120,t} = \frac{C_t}{C_{t-120}} - 1$
- $r_t = \frac{C_t}{C_{t-1}} - 1$, $\quad HV_{20,t} = \text{std}(r_{t-19..t})\sqrt{252}$, $\quad HV_{60,t} = \text{std}(r_{t-59..t})\sqrt{252}$
- $\text{hv\_ratio}_t = \frac{HV_{20,t}}{HV_{60,t}}$, $\quad \text{vol\_scalar}_t = \text{clip}\!\left(\frac{0.15}{\text{EMA}_5(HV_{20})_t},\ 0.25,\ 1.0\right)$
- $\text{Kaufman ER}_{60,t} = \frac{|C_t - C_{t-60}|}{\sum_{i=0}^{59}|C_{t-i} - C_{t-i-1}|}$

### 2-3. 상태 판정 우선순위 및 정책 테이블 (`step_core_regime`)

판정 우선순위는 **`UNKNOWN` → `CRISIS` → `BEAR` → `STRESS` → `NORMAL_TREND` → `NORMAL_RANGE`** 순서로 평가합니다.

| 우선순위 | 상태 (`EngineRegime`) | 발동 조건 | `max_gross_exposure` | `allow_new_entry` | `allow_scale_in` | `forced_reduce_pct` |
|---:|---|---|---:|:---:|:---:|---:|
| 0 | **`UNKNOWN`** | 예열 부족(`200`봉 미만) 또는 핵심 지표 `NaN`/`Inf`/`close <= 0` | `0.0` | `False` | `False` | `0.0` |
| 1 | **`CRISIS`** | `daily_ret <= -0.05` | `0.0` | `False` | `False` | **`1.0`** (전량 청산) |
| 2 | **`BEAR`** | `not trend_is_bull` (`C < MA200 * 0.98` 2일 확인·5일 체류 후 유지) | `0.0` | `False` | `False` | `0.0` |
| 3 | **`STRESS`** | `stress_active == True` (`hv_ratio >= 1.30 & hv20 >= 0.18` 진입, `<= 1.10` & 5일 경과 시 해제) | `0.50 * vol_scalar` | `False` | `False` | `0.0` |
| 4 | **`NORMAL_TREND`** | `trend_is_bull` & not stress & `kaufman_er >= 0.30` (및 `breadth_60 >= 0.50` if present) | `1.00 * vol_scalar` | `True` | `True` | `0.0` |
| 5 | **`NORMAL_RANGE`** | `trend_is_bull` & not stress & 그 외 | `0.80 * vol_scalar` | `True` | `True` | `0.0` |

### 2-4. 백테스트 · 실전 엔진 연동 규약

1. **`src/backtest/engine.py` (`run_backtest`)**:
   - `core_regime_market` 제공 시 `prev_date`(`D`일) 스냅샷만 조회하여 `D+1`에 집행.
   - `forced_reduce_pct >= 1.0`이면 당일 시가(`open`, 결측 시 `close`)로 `ExitReason.PORTFOLIO_STOP` 강제 청산.
   - `not allow_new_entry` 또는 `max_gross_exposure <= 0`이면 신규 진입 차단; 허용 시 주문 수량과 포트폴리오 총노출을 `max_gross_exposure`로 스케일링·제한.
2. **`trading_engine` (`BacktestEngine.run`)**:
   - `RegimeGate` `Protocol`(`allow_new_entry`, `max_gross_exposure`, `forced_reduce_pct`)을 통해 `src.*` 직접 import 없이 덕타이핑 연동.
   - `forced_reduce_pct >= 1.0` 시 보유 전 종목 `SELL` 주문 예약, `not allow_new_entry` 시 `BUY` 차단, 허용 시 `base_qty * max_gross_exposure` 정수 내림 적용.

---

## 3. 매수 엔진 상세 명세 (`40/30/30` ATR 분할 매수 코어)

[h017_core.py](../../src/research/h017_core.py)에 구현된 자본금 독립 비율 배분 + 예약 현금(`reserved_cash`) + 3단 ATR 하락 분할 매수 엔진입니다.

### 3-1. 진입 게이트 및 사전 필터 (`D`일 종가)

| 단계 | 규칙 | 동결 값 / 동작 |
|---|---|---|
| 1. 레짐 게이트 | `CoreRegimeEngine v2` (`H-018+`) | `allow_new_entry == True`인 날만 신규 진입 신호 활성화 |
| 2. 거래가능·유동성 | `compute_tradable` & `ADTV20` | `open > 0`, OHLC 유한, `volume > 0`, `ADTV20 >= 20억 원`, 예열 `>= 65`봉 |
| 3. 재진입 락아웃 | 청산 직후 쿨다운 | 직전 청산이 **손절(`STOP_LOSS`/`PORTFOLIO_STOP`)** 이면 `5`영업일(`diff <= 5`) 차단, **익절/시간손절**이면 `1`영업일(`diff < 1`, 동일일 재진입) 차단 |
| 4. ATR 유효성 | `ATR14[D]` | `NaN`/`Inf`/`<= 0`이면 `geometry_skipped`로 진입 제외 |
| 5. 기하 불변식 (`D+1` 시가) | 3차 매수선 vs 비상 손절선 | `k_buy2 * atr_entry >= tail_cap_pct * p1`이면 3차 매수선이 비상 손절선 아래이므로 진입 스킵(`geometry_skipped`) |
| 6. 시초가 체결 가드 | 상한가·거래정지 | `open <= 0`, 비유한 OHLC, `volume <= 0`, 시초가 상한가(`is_open_limit_up`) 시 매수 보류/스킵 |

### 3-2. 무슬롯 자본 배분 및 예약 현금 (`reserved_cash`)

- **종목별 목표 총 투자금 (`target_krw`)**:
  $$\text{target\_krw} = \min\!\Big(\text{available\_cash},\ \max(S_{\min},\ \text{ref\_equity} \times w_{\max})\Big)$$
  - `CAPITAL = 50,000,000원`, `S_min = 1,000,000원`
  - `w_max`: ETF 2종목(`H-017`) `0.50`, 개별주 4슬롯(`H-018`) `0.25`
- **참여율 상한 (유동성 캡)**: 1회 체결 금액은 `PARTICIPATION_CAP * ADTV20` (`0.5% × ADTV20`, 하한 20억 종목 기준 1회 `1,000만 원`) 이하로 제한.
- **트랑슈 분할 (`40% / 30% / 30%`) 및 소액 폴백**:
  - 1차 배정액: `alloc_1 = target_krw * 0.40` → `qty_1 = floor(min(alloc_1, cap_krw, available_cash) / quote_buy)`
  - **소액 폴백**: `qty_1 == 0`이지만 `target_krw` 전체로 `1주 이상` 매수 가능하면, 1차에서 `qty_all`을 1회 일괄 매수하고 `res_2 = res_3 = 0`, `scale_in_complete = True`로 전환.
  - 정상 분할 시 1차 체결 직후 `res_2 = min(target_krw * 0.30, available_cash)`, `res_3 = min(target_krw * 0.30, available_cash - res_2)`를 `available_cash`에서 차감해 `reserved_cash`로 격리 (`total_cash = available_cash + reserved_cash`, `cash >= 0` 항상 보장).

### 3-3. 2·3차 ATR 하락 분할 매수 상태 머신

1차 체결 단가 $p_1 = \text{round}(\text{open}[D+1])$ 와 진입 시 고정된 $\text{atr\_entry} = \text{ATR}_{14}[D]$ 를 기준으로 보유일 `t` 종가마다 판정합니다(`k_buy1 = 0.75`, `k_buy2 = 1.50`).

- **추가 매수 차단 조건**: `armed == True` (Phase 1 도달) 또는 `scale_in_complete == True`이면 추가 매수 불가.
- **유효 창 만료 (`max_scale_in_days = 20`영업일)**: `held_days >= 20` 도달 시 잔여 예약 현금을 즉시 `available_cash`로 복귀시키고 `scale_in_complete = True` 전환.
- **트리거 판정 (`t` 종가 → `t+1` 시가 체결)**:
  - `close[t] <= p1 - 1.50 * atr_entry` (`filled_tranches < 3`) → **3차 예약** (만약 `filled_tranches == 1`에서 직행 도달 시 `res_2 + res_3` **60% 합산 일괄 매수**).
  - `close[t] <= p1 - 0.75 * atr_entry` (`filled_tranches == 1`) → **2차(`30%`) 예약**.
- **체결 시 평단 및 기준선 즉시 갱신**:
  - $\text{avg\_raw\_entry} = \frac{\sum (\text{open\_px}_k \times \text{qty}_k)}{\sum \text{qty}_k}$
  - `_recompute_thresholds`를 즉시 재호출해 `atr_stop`, `arm_px`, `tp1_px`, `floor_px`를 새 평단 기준으로 재계산.
  - 3차 체결 완료 또는 잔여 `res_3 <= 0` 시 `scale_in_complete = True` 전환 및 잔여 예약금 해제.

---

## 4. 매도 엔진 상세 명세 (2단 ATR 하이브리드 청산 · Kill-Switch · FIFO)

### 4-1. 거래 비용 모델 (`H017Cost`)

| 구분 | 매수 체결가 (`buy_price`) | 매도 체결가 (`sell_price`) | 왕복 비용률 (`roundtrip_cost`) | `cost_2x` 스트레스 |
|---|---|---|---|---|
| **KRX ETF** (`sell_tax = 0.0`) | `int(px * (1 + 0.00015 + 0.002))` | `int(px * (1 - 0.00015 - 0.002))` | **`0.43%`** | `0.86%` |
| **KRX 개별주** (`sell_tax = 0.0025`) | `int(px * (1 + 0.00015 + 0.002))` | `int(px * (1 - 0.00015 - 0.002 - 0.0025))` | **`0.68%`** | `1.36%` |

### 4-2. 5대 청산 기준선 수식 (`_recompute_thresholds`)

현재 가중평균 원가 $\bar{p} = \text{avg\_raw\_entry}$, 진입 시 고정 $\text{atr\_entry}$, 왕복 비용률 $c = \text{roundtrip\_cost}$ 기준:

| 기준선 | 수식 | 동결 상수 | 역할 |
|---|---|---|---|
| `emergency_stop` | $p_1 \times (1 - \text{tail\_cap\_pct})$ | `tail_cap_pct = 0.10` | 1~2차 분할 중에도 항상 작동하는 꼬리 비상 손절선 (`p1` 고정) |
| `atr_stop` | $\max(\bar{p} - k_{\text{sl}} \cdot \text{atr\_entry},\ \bar{p}(1 - \text{tail\_cap\_pct}))$ | `k_sl = 2.00` | 3차 완료(또는 유효창 만료) 후 활성화되는 ATR 손절선 |
| `arm_px` | $\bar{p} + \max(2c\bar{p},\ k_{\text{arm}} \cdot \text{atr\_entry})$ | `k_arm = 1.00` | **Phase 1 (수익 보호)** 진입 기준선 |
| `tp1_px` | $\bar{p} + \max(3c\bar{p},\ k_{\text{tp1}} \cdot \text{atr\_entry})$ | `k_tp1 = 2.50` | **Phase 2 (50% 부분 익절 + 트레일링)** 진입 기준선 |
| `floor_px` | $\lceil \bar{p} \times (1 + c + \text{safety\_margin}) \rceil$ | `safety_margin = 0.0010` | Phase 1 도달 시 잠기는 비용 보존 바닥선 |

### 4-3. 3단계 Phase 래치 및 단조 상향 스탑선 (`_update_latches_and_stop`)

```mermaid
stateDiagram-v2
    [*] --> Phase0: "1차(40%) 체결 (stop = emergency_stop)"
    Phase0 --> Phase0_Full: "3차 완료 또는 20일 만료 (stop >= atr_stop)"
    Phase0 --> Phase1: "close >= arm_px (예약 해지, stop >= floor_px)"
    Phase0_Full --> Phase1: "close >= arm_px (stop >= floor_px)"
    Phase1 --> Phase2: "close >= tp1_px (익일 시가 50% 익절, ATR 트레일링 개시)"
    Phase0 --> Exited: "close <= stop_px (STOP_LOSS) / 40일 (TIME_STOP)"
    Phase0_Full --> Exited: "close <= stop_px (STOP_LOSS) / 40일 (TIME_STOP)"
    Phase1 --> Exited: "close <= stop_px (TAKE_PROFIT) / 40일 (TIME_STOP)"
    Phase2 --> Exited: "close <= stop_px (TREND_EXHAUST) / 80일 (TIME_STOP)"
```

- **단조 상향 불변식**: 스탑선 `stop_px`는 절대 내려가지 않으며, 매일 종가 기준으로 아래 후보 중 최댓값으로만 갱신됩니다.
  $$\text{candidate}_t = \max\Big(\text{emergency\_stop},\ [\text{scale\_in\_complete}]\text{atr\_stop},\ [\text{armed}]\text{floor\_px},\ [\text{tp1\_taken}](H_{\max,\text{close}} - k_{\text{trail}} \cdot \text{ATR}_{14,t})\Big)$$
  $$\text{stop\_px}_t = \max(\text{stop\_px}_{t-1},\ \text{candidate}_t) \qquad (k_{\text{trail}} = 2.00)$$
- **Phase 1/2 도달 즉시**: 잔여 분할 매수 예약 현금을 즉시 해제(`_release_reserve`)하고 `scale_in_complete = True`로 잠급니다.

### 4-4. 시가 · 종가 실행 우선순위 및 특수 가드

1. **시가 (`t+1` Open Phase) 4단계 우선순위**:
   1. **전량 청산 & 시초가 갭 비상손절**: `pending_exit_reason` 존재 또는 `open[t+1] <= emergency_stop`(`gap_emergency_exits`) 시, 예약된 `TP1`/추가 매수를 모두 취소하고 전량 시장가 청산. (하한가 `-29.9%`·거래정지 시 다음 거래가능 바까지 이월)
   2. **TP1 50% 부분 익절**: `pending_tp1 == True` 시 `qty // 2`주(단, `0.5% × ADTV20` 캡 적용; `qty == 1`이면 `qty_half == 0` 폴백으로 생략하고 `tp1_executed = True`)를 시가 매도.
   3. **2·3차 분할 추가 매수**: 예약 예산 해제 → `available_cash` 및 `0.5% × ADTV20` 한도 내 매수 체결 → 평단·임계선 재산출.
   4. **신규 1차 진입**: 코드 오름차순으로 1차(`40%`) 체결 및 `2·3차` 예약 현금 격리.
2. **종가 (`t` Close Phase) 6단계 판정 우선순위**:
   1. **평가 구간 최종 봉**: 잔여 포지션 종가 강제 청산(`ExitReason.EARLY_FAIL`).
   2. **Portfolio Kill-Switch**: 기준 지수 일간 수익률 `<= -5%`(`market_crash_pct = 0.05`) 시 모든 신규/추가 매수 예약을 해지하고 보유 전 종목에 `ExitReason.PORTFOLIO_STOP` 예약(익일 시가 전량 청산).
   3. **스탑선 이탈**: `close[t] <= stop_px` 시 예약 해지 및 청산 사유 분류 (`tp1_taken` → `TREND_EXHAUST`, `armed` → `TAKE_PROFIT`, 그 외 → `STOP_LOSS`).
   4. **시간 손절 (`TIME_STOP`)**: `tp1_taken == False`이고 `held_days >= 40` (`max_hold`), 또는 `tp1_taken == True`이고 `held_days >= 80` (`hard_max_hold`) 도달 시 전량 청산 예약.
   5. **TP1 예약**: `tp1_taken == True`이고 `not tp1_executed`이면 `pending_tp1 = True`.
   6. **분할 매수 / 신규 1차 진입 예약**: 보유 종목의 2·3차 트리거(또는 20일 만료) 판정 후, 미보유 종목의 1차 진입 신호 및 락아웃 판정.

### 4-5. FIFO 회계 및 `G0` 4대 무결성 불변식

- **FIFO 로트 정산**: 1·2·3차 매수마다 `_OpenLot`을 생성하고, `TP1` 부분 매도 및 최종 청산 시 선입선출(FIFO)로 수량을 차감하여 로트별 비용 호출 횟수가 정확히 **`2회`(매수 1 + 매도 1)** 임을 기록(`FifoLotRecord`).
- **`TradeRecord` 1포지션 1행 집계**: 포지션 전량 청산 시 가중평균 매수단가(`total_buy_cost_krw / total_bought_qty`)와 가중평균 매도단가(`total_sell_proceeds_krw / total_bought_qty`), 총 손익(`total_sell_proceeds_krw - total_buy_cost_krw`)을 단일 `TradeRecord`로 기록.
- **`G0` 4대 자동 검증**: `prefix_invariance_ok`(미래 교란 시 과거 신호 불변), `state_integrity_ok`(`available_cash >= 0`, `reserved_cash >= 0`, `equity` 무결성), `cost_double_count_ok`(로트당 비용 정확히 2회), `reentry_gap_ok`(손절 5일 / 익절 1일 락아웃 준수).

---

## 5. 현 시점 실증 상태 및 설계상 주의점

| 구성 요소 | 검증 상태 | 핵심 실측 수치 (`IS 2016-04 ~ 2023-12`, OOS 미열람) | 판정 및 시사점 |
|---|---|---|---|
| **레짐 엔진 (`CoreRegimeEngine` v2)** | **검증 완료 · 엔진 연동 완료** | `102110`: `Accuracy 77.1%`, `False Alarm 17.1%`, `Recall 71.5%`, `SR Spread +1.31`, `BH MDD -37.9% → -13.6%` / 미국 `QQQ` `SR 0.86 → 1.10`, `BTC-USD`(365일+체급 치환) `SR 1.19 → 1.43` | **유효 (확정)**. 하락장 방어 및 `MDD` 반감 구조가 KRX·미국·코인 전반에서 일관 작동 |
| **`H-017`** (`069500/229200` Donchian 20일 + `40/30/30` + 2단 ATR) | `closed` (`Stage 1 FAIL`, `n_trials=38`) | `Net -23.24%`, `Sharpe -0.59`, `MDD -29.76%`, `alpha_t = -2.28`, `77`건 (2차 `36`/3차 `30`/손절 `25`) | 지수 ETF 2종은 `102110` 고상관 + 돌파 직후 하락 물타기 손절 누적으로 부적합 |
| **`H-018`** (`PIT Top-100` Donchian 60일 + `CoreRegime v2` + `40/30/30` + 2단 ATR) | `closed` (`Stage 1 FAIL`, `n_trials=39`) | `Net -16.44%`, `Sharpe -0.16`, `MDD -27.51%`, `alpha_t = -1.04`, `711`건 (`Fees 15.10M`, 2차 `289`/3차 `221`/손절 `214`+갭 `27`) | `CoreRegime v2`로 `2022`년을 방어해도 **가격 돌파 직후 하락 물타기(`40/30/30`) + 개별주 회전 비용(`0.68%`)** 조합은 음(-)의 기대값 |

> [!IMPORTANT]
> **향후 전략 설계 시 핵심 교훈**:
> 1. **`CoreRegimeEngine v2`는 공용 방어 레이어로 유지**하되,
> 2. **돌파형(모멘텀) 진입에 하락 물타기(`40/30/30`)를 붙이면** 거짓 돌파 시 손실 포지션만 `2.5배`(`40% → 100%`) 키워 확정 손절(`stop_loss_exits`)을 증폭시킵니다. 돌파 전략에는 **1회 진입 또는 수익 방향 피라미딩**이, `40/30/30` 하락 분할에는 **명확한 가치·이벤트·수급 바닥 지지 근거가 있는 진입 축**이 분리 설계되어야 합니다.
