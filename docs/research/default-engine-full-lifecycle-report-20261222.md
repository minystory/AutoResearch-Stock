# AutoResearchStock 기본 엔진 전략 전주기 상세 보고서

> **기준 정본**: V2 백테스트·전략 엔진(`trading_engine/`), 동결 기준선 프리셋 [cci_tuned_fr_b60_defensive.json](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/configs/strategies/cci_tuned_fr_b60_defensive.json) (0-diff 보존) 및 opt-in 2분할 프리셋 [cci_tuned_fr_b60_tp1_trail.json](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/configs/strategies/cci_tuned_fr_b60_tp1_trail.json) (`tp1_sell_ratio=0.5`, `trail_atr_mult=2.0`, fingerprint `0a21bb292cd0`, ADR-040)  
> **갱신일**: `2026-12-22 KST` (Stage 7 TP1 50% + 잔량 트레일링 스탑 구현, `IS-Val` 검증 및 `src/` 실전 스케줄러 영속 연동 반영)

---

## 1. 전주기 파이프라인 개요 (9-Stage Event-Driven Loop)

[engine.py](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/backtest/engine.py)의 `BacktestEngine.run()`은 매일 장 마감(`D`일 종가 확정) 시점에 판단하고 다음 거래일 장 시작(`D+1`일 시가)에 체결하는 **엄격 인과(`<= D`) 이벤트 루프**로 동작합니다.

```mermaid
flowchart TD
    A["1. D일 시가: 전일 예약 주문 체결<br/>ExecutionSimulator (D Open + 슬리피지/수수료/세금)<br/>부분 체결 시 메타 유지·매수수수료 비례 안분·roundtrip_net_pnl 누적"] --> B["1b. 장기 거래정지/상폐 강제정리 (선택)"]
    B --> C["2. D일 종가 기준 일일 MTM 평가<br/>PortfolioManager.mark_to_market()"]
    C --> D{"3. CoreRegimeGate 위기 체크<br/>forced_reduce_pct >= 1.0?"}
    D -- "CRISIS (전일비 <= -5%)" --> E["보유 전량 crisis_liquidation 예약<br/>당일 신규 진입 스킵"]
    D -- "정상/BEAR/STRESS" --> F["4. 보유 포지션 Exit 우선 평가<br/>CciTunedExitPolicy (유니버스 이탈 무관)<br/>기본: 전량 100% / opt-in: TP1 50% + 잔량 트레일링"]
    F --> G["5. 동적 유니버스 & 랭킹<br/>CciTunedUniverseSelector (L1+L2) → CandidateRanker"]
    G --> H["6. 매수 신호 & 레짐 게이트<br/>CciTunedCandidate → CciTunedEntryPolicy"]
    H --> I["7. 포지션 사이징 & 리스크 검증<br/>ATR Risk Budget → RiskManager (9-stage)"]
    I --> J["D+1일 시가 체결 대기열 등록<br/>(매도 전량 또는 TP1 정수 floor / 매수 최대 2종목·총 5슬롯)"]
```

---

## 2. 단계별 상세 규칙 및 수식

### [Stage 1] 데이터 정합성 및 피처 계산 (`FeatureEngine`)

- **소스**: [engine.py](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/features/engine.py) (`WARMUP_BARS = 120`)
- **인과성 원칙**: `t` 시점 피처는 `0..t` 봉만 참조. `NaN`을 `0`으로 대체하지 않고 결측 시 해당 종목 매매를 차단(fail-closed).

| 구분 | 피처명 | 계산 수식 (`D`일 확정 기준) | 용도 |
|---|---|---|---|
| 추세 | `ma20`, `ma60` | 20일·60일 단순이동평균(`SMA(close)`) | 추세·레짐 기준 |
| 추세 | `ma20_slope_5d` | `ma20[t] / ma20[t-5] - 1` | Stage 2 단기 추세 기울기 |
| 모멘텀 | `cci_9`, `cci_40` | 표준 Lambert CCI: `(TP - SMA(TP, N)) / (0.015 × MAD(TP, N))`, `TP=(H+L+C)/3` | 눌림목 진입(`CCI9`)·중기 추세(`CCI40`) |
| 변동성 | `atr_14`, `atr_pct` | `SMA(TrueRange, 14)`, `atr_14 / close` | ATR 사이징·손절폭·트레일링 스탑 |
| 유동성 | `adtv_20`, `volume_ratio_20` | `SMA(close × volume, 20)`, `volume / SMA(volume, 20)` | 유동성 필터·체결한도·거래량 확인 |
| 캔들 | `close_position`, `body_pct` | `(close - low) / (high - low)` (`H==L`이면 `0.5`), `(close - open) / open` | 윗꼬리·음봉 페이크 돌파 차단 |

---

### [Stage 2] 시장 레짐 엔진 (`CoreRegimeEngine`)

- **소스**: [core_regime.py](file:///D:/Agent%20Project/AutoResearchStock/src/regime/core_regime.py), [run_cci_tuned_study.py](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/scripts/run_cci_tuned_study.py)
- **기준 지수**: `102110` (TIGER 200 ETF) + **3축 내부 시장 폭(`breadth_60`)**: 당일 확정 전체 보통주(`close > 0`, `MA60` 존재) 중 `close > MA60` 비율(`_compute_causal_breadth60_ew_all`).
- **프리셋 설정 (`FR+B60`)**: `CoreRegimeConfig(enable_fast_reclaim=True)`

#### 3축 상태 판정 규칙
1. **1축 — 구조적 추세 (`trend_is_bull`)**:
   - 상승 전환(`above`): `close > MA200 × 1.02` AND `120일 모멘텀 > 0` (**2일 연속 확인** + 최소 체류 **5일**).
   - 하락 전환(`below`): `close < MA200 × 0.98` (2일 확인 + 최소 체류 5일).
   - **조기 회복(`enable_fast_reclaim=True`)**: 약세 상태 중이라도 `close > MA60 × 1.01` AND `60일 모멘텀 > 0` AND `hv_ratio <= 1.10` 조건이 **3일 연속** 충족(최소 체류 5일 경과 후)되면 `reclaimed` 상태로 조기 복귀(`trend_is_bull = True`).
2. **2축 — 변동성 & 충격 (`stress_active`, `vol_scalar`)**:
   - `hv20_ann`, `hv60_ann`: 일간 수익률 20일/60일 연환산 표준편차 (`× √252`), `hv_ratio = hv20_ann / hv60_ann`.
   - `vol_scalar = clip(0.15 / EMA5(hv20_ann), 0.25, 1.0)`.
   - `STRESS` 진입: `(hv_ratio >= 1.30 AND hv20_ann >= 0.18)` **OR** `(breadth_60 < 0.30)`.
   - `STRESS` 해제: 최소 체류 5일 후 `hv_ratio <= 1.10` AND `(breadth_60 is None OR breadth_60 >= 0.40)`.
   - `CRISIS`: 당일 지수 수익률 `daily_ret <= -5.0%`.
3. **3축 — 국면 분류 및 정책 매핑**:

| 엔진 국면 (`EngineRegime`) | 판정 조건 (우선순위 순) | `MarketState` 매핑 | `max_gross_exposure` | 신규 진입 (`allow_new_entry`) | 보유 포지션 처리 |
|---|---|---|---:|---|---|
| `CRISIS` | `daily_ret <= -5%` | `TREND_DOWN` | `0.0` | **차단** | **`forced_reduce_pct=1.0` → 전량 강제청산** |
| `BEAR` | `not trend_is_bull` | `TREND_DOWN` | `0.0` | **차단** | **강제청산 안 함** (개별 Exit 규칙으로 자연 청산) |
| `STRESS` | `stress_active == True` | `HIGH_VOLATILITY` | `0.50 × vol_scalar` | **차단** | **강제청산 안 함** |
| `NORMAL_TREND` | `kaufman_er >= 0.30` & (`breadth_60 >= 0.50`) | `TREND_UP` | `1.00 × vol_scalar` | **허용** | 정상 운용 |
| `NORMAL_RANGE` | 그 외 | `RANGE` | `0.80 × vol_scalar` | **허용** | 정상 운용 |
| `UNKNOWN` | 지표 결측/예열 부족/비정상 종가 | `UNKNOWN` | `0.0` | **차단** | fail-closed |

---

### [Stage 3] 동적 유니버스 선정 및 횡단면 랭킹

- **소스**: [universe_selector.py](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/strategy/universe_selector.py), [candidate_ranker.py](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/strategy/candidate_ranker.py)

1. **Layer 1 — 실행 가능성 (Hygiene)**:
   - KRX 6자리 숫자 코드 중 보통주(`endswith("0")`, 알려진 ETF 코드 제외)
   - 상장/유효 봉수 `idx + 1 >= 120` 및 당일 `open, high, low, close, volume > 0`
   - 주가 `close >= 1,500원`, 20일 평균 거래대금 `adtv_20 >= 10억원` (`1,000,000,000`)
   - *(프리셋 기준 `use_overheat_guard=False`, `use_fundamental_guard=False`)*
2. **Layer 2 — 구조 & 눌림 관찰군 (`Stage 2`)**:
   - **단기 추세**: `ma20_slope_5d >= +0.5%` (`0.005`) — 완만히 상승 중인 종목만 선별 (`require_above_ma60=False`)
   - **직전 과매도 이력**: `min(cci_9[idx-3 : idx]) <= -100.0` (`oversold_lookback_bars=3`, 당일 `idx` 제외 직전 3봉 이내 과매도)
   - **락아웃 제외**: 직전 손절/추세붕괴 청산 후 **`stop_lockout_bars = 5`거래일** 미경과 종목 제외
3. **횡단면 랭킹 (`CandidateRanker`)**:
   - `rules` 방식(상위 `max_candidates = 10`개):
     1. `cci_spread (= cci_40[t] - cci_9[t-1])` **내림차순**
     2. `cci_momentum (= cci_9[t] - cci_9[t-1])` **내림차순**
     3. `volume_ratio_20` **내림차순**
     4. `symbol` **오름차순** (결정론적 타이브레이커)

---

### [Stage 4] 매수 진입 시그널 (`CciTunedCandidate` & `CciTunedEntryPolicy`)

- **소스**: [cci_tuned.py](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/strategy/cci_tuned.py)
- 상위 10개 후보 중 이미 보유 중이거나 당일 매도 예약된 종목은 제외하고, 아래 **모든 조건을 AND로 충족** 시 `BUY` 생성 (`timing_mode = "multi_cci_sync"`):

| # | 조건 | `FR+B60` 기준값 | 설계 의도 |
|---:|---|---|---|
| 1 | 직전 3봉(`D-3..D-1`) 내 `CCI9` 최소값 | `<= -100.0` | 최근 과매도 눌림 확인 |
| 2 | 전일 `CCI9[D-1]` 상한 (`require_fresh_confirm_cross`) | `<= -50.0` | 이미 반등 끝난 종목 추격 방지 |
| 3 | 당일 `CCI9[D]` 반등 방향 | `CCI9[D-1] < CCI9[D]` & `CCI9[D] > -50.0` | 과매도 탈출 상향 돌파 확인 |
| 4 | 당일 `CCI9[D]` 과열 상한 (`cci_entry_max`) | `<= 0.0` | 반등이 0선 이상 과열된 매수 차단 |
| 5 | 중기 `CCI40[D]` (`cci_slow_min`) | `>= -20.0` | 중기 추세 훼손 없는 눌림만 허용 |
| 6 | 거래량 확인 (`volume_ratio_20`) | `>= 1.0` | 20일 평균 이상 거래량 동반 |
| 7 | 캔들 마감 위치 (`close_position`) | `>= 0.45` | 저가 대비 상단 55% 내 종가 마감(윗꼬리/약세봉 배제) |
| 8 | 레짐 게이트 (`CciTunedEntryPolicy`) | `MarketState ∉ {TREND_DOWN, HIGH_VOLATILITY}` | `BEAR`/`STRESS`/`CRISIS` 시 진입 거부 |

---

### [Stage 5] 포지션 사이징 & 9-Stage 리스크 검증

- **소스**: [run_cci_tuned_study.py](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/scripts/run_cci_tuned_study.py), [risk_manager.py](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/risk/risk_manager.py)
- **슬롯 & 일일 한도**: 최대 동시 보유 **`5`슬롯**, 하루 신규 진입 최대 **`2`종목** (`max_daily_new_positions=2`).
- **ATR 리스크 예산 사이징 (`atr_risk_budget`)**:
  - `stop_dist = max(2.5 × atr_pct, 0.02)` (단, 결측 시 `0.02`)
  - `target_budget = equity × (0.01 / stop_dist)` — **1회 손절 시 계좌 자산의 `1.0%`만 손실**되도록 변동성 역비례 배분
  - `max_pos_budget = equity × 0.20` (종목당 최대 비중 `20%`)
  - `part_cap = adtv_20 × 0.005` (20일 평균 거래대금의 `0.5%` 시장충격 상한)
  - `max_cash_budget = max(0, eff_cash - equity × 0.05)` (최소 현금 `5%` 유보)
  - `budget = min(target_budget, max_pos_budget, part_cap, max_cash_budget) × clamp(regime.max_gross_exposure, 0, 1)`
  - `qty = floor(budget / (est_px × 1.003))` *(수수료·슬리피지 여유 0.3% 반영)*
- **예약 현금 & RiskManager 9단계**:
  - 동일 거래일 내 복수 매수 주문 시 선행 주문의 예상 매수금(`qty × est_px × 1.003`)을 `reserved_cash`로 차감하여 현금 초과 주문 방지.
  - `RiskManager.evaluate()`에서 `max_position_pct=20%`, `max_order_pct=20%`, `max_total_invested_pct=95%`, `min_cash_pct=5%`, `max_positions=5` 최종 검증 후 `APPROVE`/`REDUCE`/`REJECT`.

---

### [Stage 6] 주문 체결 & KRX 거래비용 모델 (`ExecutionSimulator`)

- **소스**: [execution_simulator.py](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/execution/execution_simulator.py), [cost_model.py](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/execution/cost_model.py)
- **체결 시점**: `D`일 종가 신호 → **`D+1`일 시가(`bar.open`)** 단일 시장가 체결 (`open <= 0`이면 거래정지/결측으로 거부).
- **진입 방어 가드**:
  - **시가 상한가 차단**: `prev_close` 대비 `open / prev_close - 1 >= 29.9%`이면 매수 거부.
  - **시가 갭 상한**: 프리셋 기본값 `max_open_gap_pct = None` (미사용).
- **KRX 실효 거래비용**:
  - **슬리피지**: 매수 `open × (1 + 0.20%)`, 매도 `open × (1 - 0.20%)` (`slippage_rate = 0.002`)
  - **위탁수수료**: 매수·매도 각 **`0.015%`** (`fee_rate = 0.00015`)
  - **매도 증권거래세 (`KRX_SELL_TAX_BY_YEAR`)**: `0.30%`(2016~2019), `0.25%`(2020), `0.23%`(2021~2022), `0.20%`(2023), `0.18%`(2024), `0.15%`(2025), `0.20%`(2026)
  - **왕복 총비용**: 약 **`0.63% ~ 0.73%`** (연도별 세율 반영)

---

### [Stage 7] 보유 중 MTM 및 청산 (기본 전량 / opt-in TP1 50% + 트레일링 2분할)

- **소스**: [cci_tuned.py](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/strategy/cci_tuned.py), [backtest/engine.py](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/backtest/engine.py), [schemas.py](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/strategy_def/schemas.py), [loader.py](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/strategy_def/loader.py)
- **설계서**: [2026-12-22-trailing-stop-tp1-split-design.md](file:///D:/Agent%20Project/AutoResearchStock/docs/superpowers/specs/2026-12-22-trailing-stop-tp1-split-design.md)
- 보유 종목은 유니버스에서 탈락해도 매일 평가합니다. `tp1_sell_ratio`와 `trail_atr_mult`는 **기본 `None`**(동결 기준선 0-diff 보존)이며, [cci_tuned_fr_b60_tp1_trail.json](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/configs/strategies/cci_tuned_fr_b60_tp1_trail.json)에서 **opt-in 활성화**(`0.5 / 2.0`)합니다.

| 우선순위 | 청산 사유 | 동결 기준선 (`None / None`) | opt-in 2분할 (`tp1=0.5, k_trail=2.0`) |
|---:|---|---|---|
| **1** | `atr_stop` | `pnl <= -max(2.5 × entry_atr_pct, 2.0%)` (전량) | 동일 (전량) |
| **2** | `cci_trend_break` | `bars_since_entry >= 3` AND `CCI40 < -100.0` (전량) | 동일 (전량) |
| **3a** | `tp1_partial` / `cci_overbought` | `bars_since_entry >= 1` AND `CCI9 > 100.0` → **전량 익절** | 미발동 상태(`not tp1_taken`)에서 `CCI9 > 100.0` → **50% 부분 익절**, `tp1_taken=True` 래치 |
| **3b** | `trailing_stop` | *(없음)* | `tp1_taken` 이후 `trail_level = max(trail_level, peak_close - 2.0 × atr_ref × entry_price)` 단조 상향, `close <= trail_level` → **잔량 전량 청산** |
| **4** | `time_stop` | `bars_since_entry >= 20` (전량) | 동일 (TP1 이후 잔량에도 적용) |

#### 구현 핵심 규약 (`F-01 ~ F-09`, `R-01 ~ R-05` 반영)
- **래치 상태 및 GC**: `_PositionTrailState(entry_key, peak_close, tp1_taken, trail_level: float | None = None)`. 상태 키는 `entry_timestamp`(미공급 시 `entry_price` 폴백)이며, 청산 *결정* 시점이 아닌 **식별자 교체 시점**에 GC하여 거부된 주문 후 TP1 이중 발동을 차단.
- **가드**: `current_price > 0` 및 양수 `atr_ref`(`entry_atr_pct` 우선, 없으면 `atr_pct`) 필수. `trail_atr_mult` 단독 설정 및 `tp1_sell_ratio=1.0` 동시 설정은 로더에서 fail-closed 거부.
- **부분 체결 및 회계 정합성**: 주문 수량은 `floor(pre_qty × sell_ratio)` 정수(`floor == 0`/무효 비율은 전량 fail-safe). 부분 체결 시 `_open_trade_meta`를 유지하고 매수 수수료를 수량 비례 안분하며, `on_trade_closed`는 최종 leg에서만 호출.
- **라운드트립 락아웃**: `Trade.roundtrip_net_pnl` 누적 후 `_should_lockout_on_close()`가 `roundtrip_net_pnl` 우선 규칙으로 판정(기존 `atr_stop`/`hard_stop`/`trend_break` 사유 기반 락아웃은 유지).
- **알려진 한계 (v1)**: `D+1` TP1 주문 거부 시 래치 유지(트레일링 무장 상태로 전량 보유), 위기 봉(`forced_reduce_pct >= 1.0`) 종가는 peak 미반영, 본절(`entry_price`) 하한 미적용, 백테스트 정책 메모리는 프로세스 재시작 시 초기화(스케줄러는 SQLite 영속화로 해소).

---

## 3. 실전 스케줄러(`src/`)와의 정합성 비교

금일(`2026-12-22`) TP1 + 트레일링 + SQLite 영속화 연동(`S-01 ~ S-05`)을 `src/` 실전/페이퍼 스케줄러에 반영했습니다. 다만 **매수 진입/레짐(`entry.py`)**은 여전히 구형 `src/rule_engine/` 기반 불일치가 남아 있습니다.

| 항목 | V2 정본 (`trading_engine/`) | 실전 스케줄러 (`src/`) — `2026-12-22` 기준 |
|---|---|---|
| **매수 진입** | 3축 레짐 + 유니버스(2,800+종목) + 랭킹(상위10) + `CCI9/CCI40` 싱크 | *(불일치 유지)* 고정 8조건(`src/rule_engine/entry.py`) |
| **손절 (`STOP_LOSS`)** | 진입 고정 `2.5 × entry_atr_pct` (하한 `2%`, 상한 없음) | `-3.0%` 고정 OR `entry - 2.0×ATR14` OR `CCI9 < -150` |
| **TP1 + 트레일링** | `CciTunedExitPolicy` (opt-in `tp1=0.5, k_trail=2.0`) | **연동 완료(opt-in)**: [exit.py](file:///D:/Agent%20Project/AutoResearchStock/src/rule_engine/exit.py) `evaluate_exit_with_trail()` (`TP1_PARTIAL`·`TRAILING_STOP`, TP1 활성 시 Priority 2 `_check_take_profit` 대체) |
| **상태 영속화** | 백테스트 인메모리 `_PositionTrailState` | **연동 완료**: [order_store.py](file:///D:/Agent%20Project/AutoResearchStock/src/executor/order_store.py) `position_meta` SQLite 마이그레이션(4개 컬럼) + `update_position_trail_state()` 전용 `UPDATE` |
| **부분 매도·섹터** | `BacktestEngine` 정수 `floor` + 메타 유지 | **연동 완료**: [manager.py](file:///D:/Agent%20Project/AutoResearchStock/src/portfolio/manager.py) `exit(sell_ratio)` (유한 `(0,1)` 가드, `floor==0` 전량 fail-safe, 부분 매도 시 `self._sectors[code]` 유지) |
| **미체결 재호가** | 시장가 시가 체결 가정 | `enable_stop_reprice=True` 시 지정가 취소·단계적 할인 재주문([stop_retry.py](file:///D:/Agent%20Project/AutoResearchStock/src/executor/stop_retry.py)) |

---

## 4. 현재까지 검증된 IS 성과 (`OOS 2024+` 봉인)

### 4-1. `FR+B60-FixedATR` 총괄 성과 (초기자본 `50M`)

출처: [loss_3part_is_comparison.json](file:///C:/Users/jismm/.gemini/antigravity-cli/brain/b65ed3f6-3966-4bab-b5fb-25a76e806495/scratch/loss_3part_is_comparison.json)

| 구간 | 전략 | Ret% | MDD% | SR | 거래수 | 승률% | PF | 기대값(Exp%) | 평균보유 | 평균손실 | 최악손실 | `-10%` 이하 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **IS-Train (2016~2020)** | `Bench-102110` | 78.84 | 37.86 | 0.81 | — | — | — | — | — | — | — | — |
| **IS-Train (2016~2020)** | **`FR+B60-FixedATR`** | **3.64** | **8.40** | **0.25** | 147 | **59.2** | **1.29** | **+0.96** | **6.8일** | -8.20% | -36.16% | 20건 |
| **IS-Val (2021~2023)** | `Bench-102110` | -4.29 | 34.16 | -0.00 | — | — | — | — | — | — | — | — |
| **IS-Val (2021~2023)** | **`FR+B60-FixedATR`** | **0.34** | **4.91** | **0.05** | 79 | **59.5** | **1.07** | **+0.24** | **7.0일** | -8.79% | -26.44% | 11건 |

### 4-2. `FR+B60-FixedATR` 청산 사유별 분해

| 청산 사유 | IS-Train (147건) | IS-Val (79건) | 구조적 해석 |
|---|---|---|---|
| `cci_overbought` (`CCI9 > 100`) | `122건` (83.0%) / 승률 `71.3%` / 평균 `+3.96%` / `6.0일` | `63건` (79.7%) / 승률 `74.6%` / 평균 `+3.68%` / `6.0일` | 전략 수익과 고승률의 핵심 원천 (약손실 반등 탈출 포함) |
| `atr_stop` (`2.5×entry_ATR`) | `15건` (10.2%) / 승률 `0%` / 평균 **`-15.14%`** / `7.1일` | `8건` (10.1%) / 승률 `0%` / 평균 **`-15.54%`** / `5.6일` | 손절 상한 부재 + `D→D+1` 갭으로 건당 `-15%+` 큰 손실 |
| `cci_trend_break` (`CCI40 < -100`) | `7건` (4.8%) / 승률 `0%` / 평균 `-10.84%` / `13.3일` | `5건` (6.3%) / 승률 `0%` / 평균 `-13.28%` / `13.2일` | 추세 붕괴 후행 탈출 |
| `time_stop` (`20일`) | `3건` (2.0%) / 승률 `0%` / 평균 `-13.15%` / `21.0일` | `3건` (3.8%) / 승률 `0%` / 평균 `-7.27%` / `21.0일` | 횡보/하락 장기 교착 청산 |

### 4-3. `IS-Val (2021~2023)` TP1 50% + `Trail 2.0×ATR` 비교 결과 (`2026-12-22`)

출처: [tmp_tp1_base.json](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/reports/tmp_tp1_base.json), [tmp_tp1_trail.json](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/reports/tmp_tp1_trail.json)  
(`IS-Train` 선정 winner 동일: `['Abl4-Inv-hook', 'Abl4-Inv-sync9']`, 전 실행 `invariants_ok=True`, `OOS 2024+` 미로드, `experiment_ledger.jsonl` 무변경)

| 전략 (`IS-Val`) | 기준선 (`Ret% / MDD% / SR`) | B안 `tp1=0.5, k=2.0` (`Ret% / MDD% / SR`) | `tp1_cohort_net_pnl_sum` |
|:--|:--|:--|:--|
| `Bench-102110` | `-4.29% / 34.16% / -0.00` | — | — |
| `Abl4-Inv-hook-bal10b` | `-29.95% / 32.05% / -1.42` | **`+1.14% / 9.60% / +0.09`** | `+5,783,493.44` |
| `Abl4-Inv-sync9-bal10b` | `-29.91% / 32.01% / -1.42` | **`+0.06% / 9.61% / +0.03`** | `+5,600,634.43` |
| `Abl4-Inv-hook-inst20b` | `-20.14% / 22.76% / -0.96` | **`-3.72% / 8.92% / -0.20`** | `+3,331,222.51` |
| `Abl4-Inv-hook-ret5b` | `-28.50% / 30.26% / -1.30` | **`-4.72% / 9.27% / -0.24`** | — |
| `Abl4-Inv-hook-bal-2x` (비용 2배) | `-45.34% / 46.73% / -2.41` | **`-8.92% / 12.44% / -0.48`** | `+1,942,955.67` |
| `Abl4-Inv-hook-bal-10M` | `-29.60% / 31.55% / -1.42` | **`-1.57% / 9.88% / -0.06`** | — |

- **청산 사유 그룹별 `net_pnl_sum` (`Abl4-Inv-hook-bal10b`)**:
  - **기준선**: `atr_stop` 42건(`-18.42M`), `cci_overbought` 388건(`+4.82M`), `cci_trend_break` 4건(`-0.99M`), `time_stop` 1건(`-0.25M`)
  - **B안**: `atr_stop` 41건(`-13.18M`), `cci_trend_break` 2건(`-0.27M`), `time_stop` 21건(`+4.00M`), `tp1_partial` 119건(`+1.53M`), `trailing_stop` 63건(`+7.99M`)
- *(주의: 승률·PF·보유일 등 leg 단위 통계는 2분할 구조상 기준선과 직접 비교 불가하므로 판정에서 제외하고, 자본곡선 지표 및 `tp1_cohort_net_pnl_sum`·그룹별 `net_pnl_sum`으로 판정했습니다.)*

---

## 5. 핵심 진단 요약 및 현재 상태

### 완료된 항목 (`2026-12-22`)
1. **Stage 7 TP1 50% + 트레일링 2.0×ATR 정식 구현** (`trading_engine/` 9개 파일 + `test_trailing_tp1_split.py` 21건, 전체 엔진 테스트 **288 passed**).
2. **`IS-Val` 1회 검증 통과**: 기존 `cci_overbought` 100% 조기 익절의 과잉 회전 병목이 해소되어 `bal10b` 기준 **+31.09%p, MDD -22.45%p** 개선(비용 2배에서도 **+36.42%p**).
3. **opt-in 프리셋 반영 & `DEVLOG.md` 기록**: [cci_tuned_fr_b60_tp1_trail.json](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/configs/strategies/cci_tuned_fr_b60_tp1_trail.json) 신규 추가(동결 프리셋 0-diff 보존).
4. **실전/페이퍼 스케줄러 영속 연동 (`S-01~S-05`)**: `exit.py`, `order_store.py`, `manager.py`, `scheduler.py` 연동 및 `tests/test_scheduler_trailing_tp1.py` 포함 **22 passed**, `mypy` **4 source files clean**.

### 잔여 과제
1. **꼬리 손실(`max_stop_loss_pct`) 변인 분리**: `atr_stop` 평균 `-15%+` 꼬리 손실에 대한 상한 효과 독립 검증.
2. **실전 스케줄러 진입/레짐 패리티**: `src/rule_engine/entry.py`와 V2 `CciTunedCandidate` / `CoreRegimeEngine` 정렬.
3. **운영 거버넌스**: 임시 리포트(`tmp_tp1_base.json`, `tmp_tp1_trail.json`) 정리 및 커밋 여부 결정, `OOS(2024+)`는 별도 승인 전까지 계속 봉인.
