# 전체 필터링 기반 우상향 우량 개별주 트레이딩 — 수익 극대화 병목 해소 보고서

> **작성 기준일**: `2026-12-23 KST` | **저장일**: `2026-12-24 KST` | **분석 근거**: [fr-b60-bottleneck-diagnosis-20261223.md](file:///D:/Agent%20Project/AutoResearchStock/docs/research/fr-b60-bottleneck-diagnosis-20261223.md), [fr-b60-tp1-ablation-report-20261222.md](file:///D:/Agent%20Project/AutoResearchStock/docs/research/fr-b60-tp1-ablation-report-20261222.md), [h021-is-20261218.md](file:///D:/Agent%20Project/AutoResearchStock/docs/research/h021-is-20261218.md), [h021-stage2-20261220.md](file:///D:/Agent%20Project/AutoResearchStock/docs/research/h021-stage2-20261220.md) 및 `trading_engine/` 정본 소스 직접 감사  
> **거버넌스**: `OOS(2024+)` 신규 미열람(`H-021` 기공개 결과만 인용), `experiment_ledger.jsonl` **`n_trials=53`** 불변, 실전 파이프라인(`src/executor/`, `src/broker/`, `src/rule_engine/`) **0줄 변경·동결 유지**.

---

## 1. 핵심 결론 (Executive Summary)

**"전체 필터링 기반 우상향 우량 개별주"** 관점에서 현재 정본 엔진(`FR+B60`)은 **이름과 실제 동작이 정면으로 어긋나 있습니다.**

1. **우량성 필터 부재 → 역선택 유입**: `FR+B60`은 `ADTV20 >= 10억` 전 보통주(`981~1,266개`)를 그대로 받아 `use_fundamental_guard=False`, `require_above_ma60=False`로 운용하며, 랭킹에서 **거래량 급증(`volume_ratio_20`)**까지 우대합니다. 우상향 우량주 필터링이 아니라 **고변동 테마·잡주 눌림목 스캔**에 가깝습니다.
2. **자본 가동률 붕괴 → 수익 상한 봉인**: `target_atr_risk` (`0.01 / stop_dist`, 평균 `stop_dist 13.7~14.7%`)가 **92~97% 바인딩**된 뒤 `regime.scale`(`0.74~0.79`)이 **이중 곱셈**되고, `Entry` 7중 AND 통과율이 **`2.43% / 2.62%`**에 그쳐 평균 노출률이 **`IS-Train 5.72% / IS-Val 4.15%`**에 갇혀 있습니다. 개별 종목이 아무리 잘 골라도 계좌 수익률이 구조적으로 나오지 않습니다.
3. **초단기 조기 익절 → 비용이 수익을 잠식**: 평균 보유 **`6.8~7.0일`**로 `CCI9 > 100`에서 **전량 100% 조기 청산**(`+3.96% / +3.68%`)하는 반면 손절(`atr_stop`)은 갭 포함 **`-15.14% / -15.54%`**로 터집니다. 거래비용(`1x`)이 `IS-Train` 순수익의 **2배+(`7.54%p`)**, `IS-Val` 순수익의 **~10배(`3.31%p`)**를 먹어치웁니다.
4. **결정적 실증 대조 (`FR+B60` vs `H-021`)**: 같은 KRX 개별주·`CCI9`·`CoreRegime v2`·동일 비용(`0.68%`)인데도 우량·저과열·중기보유·2단 청산 구조를 갖춘 `H-021`은 IS에서 **`+168.14% / SR 1.13 / MDD -11.93% / 2x +135.79%`**로 `FR+B60`(`+3.64% / SR 0.25`) 대비 **약 46배 격차**를 보였습니다.
5. **반면 `H-021`이 남긴 Stage 2 한계까지 동시에 풀어야 합니다**: `H-021`도 홀드아웃(`2024~2026`)에서 **`26거래 / SR 0.41 / MDD -14.24%`** 및 전 구간 **`DSR(46)=0.8368 < 0.95`**로 탈락했습니다. 즉 수익 극대화 해법은 **①우상향 우량 필터 정립 + ②이중 축소 제거 + ③저회전·비대칭 보유(평균 20~40일) + ④충분한 거래 표본·분산 확보(`연 25~50건+`) + ⑤`H-021` 복제/튜닝이 아닌 직교 메커니즘(`H-029+`, `ADR-039`)**의 5박자 동시 해결입니다.

---

## 2. 전 구간 파이프라인 비교: `FR+B60` vs `H-021` vs 목표 구조

```mermaid
flowchart LR
    U["1. 유니버스<br/>FR+B60: ADTV 10억 전종목<br/>병목: 테마주·저질주 혼입"] --> F["2. 우량·추세 필터<br/>FR+B60: MA60·재무 OFF<br/>병목: 우상향 우량 검증 없음"]
    F --> R["3. 랭킹<br/>FR+B60: CCI스프레드+거래량급증<br/>병목: 4팩터 품질랭커 미사용"]
    R --> E["4. 진입 타이밍<br/>FR+B60: 7중 AND (2.43% 통과)<br/>병목: 거래량·캔들 과잉 차단"]
    E --> S["5. 사이징·레짐<br/>FR+B60: ATR위험 x 스케일 이중축소<br/>병목: 노출 5.72% / 4.15%"]
    S --> X["6. 청산·보유<br/>FR+B60: 6.8일 100% 조기익절<br/>병목: 비용 7.54%p · 갭손절 -15%"]
```

| 파이프라인 단계 | `FR+B60` (`E0_Base`, 정본) | `H-021` (Stage 1 `7/7 PASS` · Stage 2 FAIL) | 수익 극대화 목표 구조 (원칙) |
|:--|:--|:--|:--|
| **1. 유니버스** | 보통주 `ADTV20 >= 10억` (`981~1,266개`) | 무수정 **`PIT_MCap Top-150`** (`92~147개`) + `ADTV20 >= 20억` | **`PIT_MCap` 기반 우량 유동 모수** (테마주 역선택 차단) |
| **2. 우량·우상향 필터** | `ma20_slope_5d >= +0.5%`만 적용 (`MA60`/재무/과열 **전부 OFF**) | **DART PIT `B/P`** + `flow20_pct <= 0.80`(과열 배제) + `RSI2 ratio >= 0.50` | **명시적 우량성(PIT 재무/건전성) + 중기 우상향 + 과열 배제** |
| **3. 횡단면 랭킹** | `cci_spread` → `cci_momentum` → **`volume_ratio_20`** | 가치/수급/모멘텀 정합 선별 | **추세 지속성·수급·상대강도(`RS_60`, `ER_60`, `Flow`)** 랭킹 |
| **4. 진입 타이밍 (`CCI9`)** | `multi_cci_sync` **7중 AND** (`통과율 2.43% / 2.62%`) | **`CCI9 A2` 단순 돌파** (`<=-100 → >-100`, `>-50` 확인) | **`CCI9` 핵심 타이밍 유지 + 직교·저중복 필터만 결합** |
| **5. 레짐 & 사이징** | `RANGE 0.8×vol_scalar` × `(0.01/stop_dist)` **이중 축소 → 노출 `5.72% / 4.15%`** | `CoreRegime v2` **노출하한 `>= 0.60`** + `single_100` | **단일 스케일링(중복 축소 금지)** + 변동성 기반 슬롯 배분 |
| **6. 보유기간 & 청산** | **`6.8~7.0일`**, `CCI9 > 100` **100% 조기익절** (`+3.96%`), `atr_stop -15.14%` | **`28.5일`**, **`TP1 50%` + `2단 ATR 트레일링`** (`PF 3.52`) | **보유 20~40일급 추세 추적 + 이익 비대칭 확대** |
| **IS 성과 (`2016~2023`)** | **`TR +3.64% / SR +0.25`**, `VL +0.34% / SR +0.05` | **`+168.14% / CAGR +13.59% / SR 1.13 / MDD -11.93%`** | **`cost_2x > 0`, `IS SR >= 1.44` (단일시행 DSR 목표)** |
| **비용 복원력 (`2x`)** | `TR -4.14%`, `VL -3.61%` (FAIL) | **`+135.79% / SR 0.98`** (PASS) | **저회전으로 비용 대비 1회 기대값 배수 `>= 5x`** |
| **OOS / 약점** | *(미열람)* | **Full `DSR 0.8368`**, **HO `26거래 / SR 0.41`** (Stage 2 FAIL) | **연간 유효 표본 확대 + 특정 장세 편중 완화** |

> [!WARNING]
> **중요 거버넌스 가드**: `H-021`은 Stage 2 FAIL(`closed`)로 확정되었으므로 **파라미터 조정·재명명·OOS 재시도가 절대 금지**됩니다. 위 비교는 **구조적 병목의 정량 원인**을 추출하는 벤치마크 용도이며, 신규 전략(`H-029+`)은 반드시 `H-001`~`H-028`과 직교하는 독립 메커니즘으로 설계해야 합니다.

---

## 3. 6대 구조적 병목 심층 진단

### 병목 #1: "우상향 우량 개별주" 필터 부재 (유니버스 역선택)
- **코드 근거**: [cci_tuned_fr_b60_defensive.json](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/configs/strategies/cci_tuned_fr_b60_defensive.json) 기준 `require_above_ma60=false`, `use_fundamental_guard=false`, `use_overheat_guard=false`, `min_adtv20=10억`.
- **구조 문제**: `H-002` 사후 분석에서 이미 `ADTV20` 전용 유니버스는 단기 테마 급등주에 대한 **심각한 역선택(`-0.609%` / 20d)**을 일으킨다고 실증되었습니다.
- **영향**: `FR+B60`은 `IS-Train` 실현손익에서 `Top3` 제외 시 **`-679K` 적자**, `IS-Val`에서는 `Top1`(`024740`) 제외 시 **`-743K` 적자**로, 우량 대형·중형 추세주의 꾸준한 복리가 아니라 소수 급등/반등 종목 운에 의존합니다.

### 병목 #2: 과잉 AND 진입 깔때기(`2.43%`) & 랭킹의 방향 모순
- **실측 증거**: [fr-b60-bottleneck-diagnosis-20261223.md](file:///D:/Agent%20Project/AutoResearchStock/docs/research/fr-b60-bottleneck-diagnosis-20261223.md) §2
  - `IS-Train`: `L1 981.3 → L2 90.5 → Rank Top10 9.9 → BUY 0.14` (`Entry` 검사 `6,493`건 중 **`158건(2.43%)`** 통과).
  - `IS-Val`: `L1 1,265.6 → L2 110.9 → Rank Top10 10.0 → BUY 0.11` (`Entry` 검사 `3,163`건 중 **`83건(2.62%)`** 통과).
- **최다 탈락 2대 조건 (`IS-Train` 중복 카운트)**:
  1. `volume_ratio_lt_min` (**`4,229`건**, 65%): 눌림목 바닥에서는 원래 거래량이 **말라야** 정상인데, `>= 1.0`(20일 평균 이상 거래량)을 강제해 건전한 눌림목까지 대량 탈락시킴.
  2. `rebound_or_confirm_fail` (**`4,168`건**, 64%): `recent_min <= -100`과 `prev <= -50 < cur <= 0`을 동시 강제하는 좁은 창(window) 때문에 이미 반등 탄력이 붙은 우량주를 놓침.
- **랭킹 모순**: `CandidateRanker`의 기본 룰(`cci_spread`, `cci_momentum`, `volume_ratio_20`)은 **추세의 질(우상향 직선성·중기 상대강도·수급 지속성)**이 아니라 **단기 반등 스파이크와 거래량 폭발**을 우선 정렬합니다. *(흥미롭게도 4-팩터 품질 랭커가 이미 구현돼 있으나 `FR+B60`에서 미사용 상태 — §4 참조)*

### 병목 #3: 극단적 현금 유휴 & 이중 축소(Double Scaling)
- **실측 증거**: [run_cci_tuned_study.py:654-662](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/scripts/run_cci_tuned_study.py#L654-L662)
  - `stop_dist = max(2.5 × atr_pct, 0.02)` → 실측 평균 **`13.72%` (Train) / `14.66%` (Val)**.
  - `target_budget = equity × (0.01 / stop_dist)` → **이미 종목당 `8.38~9.11%`로 축소** (`target_atr_risk` 바인딩 **`145/150`·`74/80`건**, 즉 **92.5~96.7%**).
  - 여기에 `× scale` (`regime.max_gross_exposure`: `NORMAL_RANGE 0.80 × vol_scalar`)을 **한 번 더 곱해** 실제 진입 비중이 **`7.35% / 6.26%`**로 붕괴합니다.
- **결과**:
  - `IS-Train`: 전체 평균 노출 **`5.72%`**, 오픈 레짐일조차 **`9.61%`** (평균 보유 `0.87슬롯`, `slot_full` 단 `11일/1,167일`).
  - `IS-Val`: 전체 평균 노출 **`4.15%`**, 오픈 레짐일조차 **`8.25%`** (평균 보유 `0.75슬롯`, `slot_full` 단 `13일/739일`).
  - 벤치마크(`102110`)가 **`+78.84%`** 오르는 `IS-Train`에서 전략이 `+3.64%`에 그친 **가장 직접적인 물리적 병목**입니다.
- **추가 레짐 병목**: `STRESS/BEAR/CRISIS` 차단일이 `IS-Train 516/1,167일(44.2%)`, `IS-Val 422/739일(57.1%)`이며, `NORMAL_TREND`는 `IS-Train 79일`, `IS-Val 21일`에 불과합니다([core_regime.py](file:///D:/Agent%20Project/AutoResearchStock/src/regime/core_regime.py): `kaufman_er >= 0.30` AND `breadth_60 >= 0.50`이 과도하게 엄격).

### 병목 #4: 초단기 조기 익절(`6.8일`) & 거래비용 잠식
- **실측 증거**:
  - `FR+B60`: `cci_overbought` 122건이 평균 **`6.0일` / `+3.96%`**에서 **전량 100% 익절** → 우상향 우량주의 추세 수익(`+15~40%`)을 원천 차단.
  - 비용(`1x`, 초기자본 `50M`): `IS-Train` **`3.77M (7.54%p)`** = 슬리피지 `4.18%p` + 거래세 `3.04%p` + 수수료 `0.31%p` (순수익 `+3.64%`의 **2배+**). `IS-Val` **`1.65M (3.31%p)`** (순수익 `+0.34%`의 **~10배**).
  - **손익비 수학**: 개별주 왕복 비용 `0.63~0.73%` (`cost_2x = 1.26~1.46%`)를 넉넉히 넘기려면 평균 이익 거래가 `+3~4%`가 아니라 **`+10~15%+`**여야 하며, 이를 위해 보유기간이 **`20~40거래일`** 수준으로 늘어나야 합니다.

### 병목 #5: `D→D+1` 갭 초과 손실과 단순 캡의 역설
- **실측 증거**: `IS-Train atr_stop` 15건의 명목 손절 `-12.06%` vs 실제 체결 **`-15.14%`** (평균 초과 **`-3.08pp`**, P10 **`-8.97pp`**, 최악 **`-21.01pp`** → `-36.16%`).
- **실패 교훈**: [fr-b60-tp1-ablation-report-20261222.md](file:///D:/Agent%20Project/AutoResearchStock/docs/research/fr-b60-tp1-ablation-report-20261222.md)에서 단순 가격 캡(`E4_Cap10`, `E5_Cap08`)은 최악 손실을 `-19.71%`로 줄였으나 정상 눌림목까지 강제 손절시켜 전체 수익률을 **`-4.61% / -4.83%`**로 크게 악화시켰습니다.
- **올바른 해법 방향**: 청산 캡으로 자를 것이 아니라 **①진입 전 과변동·급등 종목 사전 배제(`use_overheat_guard`: `max_atr_pct`, `max_rvol_med20`) + ②진입 시점 ATR·변동성 역비례 슬롯 한도 + ③익일 시가 갭 과열 차단(`max_open_gap_pct`)**으로 꼬리 손실의 *원인*을 진입 전 단계에서 차단해야 합니다.

### 병목 #6: 통계적 다중검정 허들(`DSR`) & 표본 부족
- **실시간 DSR 허들 (`experiment_ledger.jsonl`, `n_existing=53 → n_next=54`)**:
  - `IS 7.56년 (1,905일)` 기준 `DSR >= 0.95` → **연환산 Sharpe `>= 1.4384`**
  - `Full 10.5년 (2,650일)` 기준 `DSR >= 0.95` → **연환산 Sharpe `>= 1.2192`**
- **`H-021` 교훈**: 우상향·가치 개별주도 거래 수가 연간 `10~12건`에 그치면(HO `26거래/2.9년`), 1~2건의 하락/실패가 Sharpe와 Block WFO를 쉽게 무너뜨립니다(`HO SR 0.41`, `Full WFO 12/20 = 0.600 < 0.625`).
- **목표 표본 밀도**: 분산 효과와 WFO 안정성을 동시에 확보하려면 **`5~10슬롯` 기준 연 `25~60건`(IS 7.5년 `180~450건`), 0거래 연도 없음**이 필요합니다.

---

## 4. 미사용 내장 자산 감사 (`trading_engine/`에 이미 준비된 기능)

코드 전수 감사 결과, **"우상향 우량 개별주 필터링"**의 핵심 부품들이 이미 스키마·랭커·데이터에 **구현 및 수집 완료**되어 있으나 `FR+B60`에서 **꺼져(`False` / `None`)** 있습니다!

| 자산 위치 | 구현 심볼 / 데이터 | `FR+B60` 현재 상태 | 활용 가치 (우상향 우량 개별주 관점) |
|:--|:--|:--|:--|
| [schemas.py:42-50](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/strategy_def/schemas.py#L42-L50) | `use_fundamental_guard` (`operating_income_ttm > 0`, `credit_ratio <= 5%`) | **`False`** | 부실/적자·신용과열 종목 진입 원천 차단 |
| [schemas.py:42-44](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/strategy_def/schemas.py#L42-L44) | `use_overheat_guard` (`max_atr_pct=0.07`, `max_rvol_med20=3.5`) | **`False`** | **갭 초과 손실(`atr_stop -36%`)의 원천인 고변동·급등주 사전 배제** |
| [schemas.py:37-41](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/strategy_def/schemas.py#L37-L41) | `require_above_ma60`, `pullback_atr_min/max` | **`False` / `None`** | 진짜 중기 우상향(`Close > MA60`) + 적정 눌림 깊이 제한 |
| [candidate_ranker.py:92-133](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/strategy/candidate_ranker.py#L92-L133) | **`score_quality_cross_sectional`** (`RS_60`, `Flow5`, `buy_pressure`, `ER_60` 4-팩터 `RankPct`) | **`factor_weights=None` (미사용!)** | **`volume_ratio_20` 대신 '우상향 직선성(`ER_60`)·상대강도(`RS_60`)·수급(`Flow5`)'으로 정렬** |
| [schemas.py:113-116](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/strategy_def/schemas.py#L113-L116) | `tp1_require_net_profit`, `tp1_cost_buffer_pct` | **`False`** | `E2_TP1_Guard`에서 양 구간 개선 검증 완료된 손실 TP1 오작동 차단 |
| [schemas.py:129](file:///D:/Agent%20Project/AutoResearchStock/trading_engine/src/trading_engine/strategy_def/schemas.py#L129) | `max_open_gap_pct` | **`None`** | 익일 시가 갭 과열 추격 매수 차단 |
| `data/exports/` | `pit_mcap_h021_full.json`, `dart_pit_qmj_h021_full.json`, `flow_cache_oos/` | **기수집 완료 (외부 API 0건)** | **무수정 `PIT_MCap` + DART PIT 재무·품질 + 수급 데이터 즉시 사용 가능** |

> [!TIP]
> **추가 데이터 수집(`ADR-038`) 없이**도, 기존 로컬 캐시와 `trading_engine/` 내장 부품만으로 우상향 우량 개별주 필터링 구조의 `0-trial` 진단이 가능합니다.

---

## 5. 수익 극대화를 위한 4대 병목 해소 설계 청사진

### 개편 1 — 3계층 우상향 우량 유니버스·랭킹 정렬 (병목 #1, #2, #5 해소)
1. **Layer 1 (우량·유동 모수)**: `ADTV20 >= 10억` 전 종목 → **무수정 `PIT_MCap` 상위권 + `ADTV20 >= 20억` + DART PIT 적자/부실 배제** (`operating_income_ttm > 0` 등).
2. **Layer 2 (우상향 + 건전성 + 과열 배제)**: `Close > MA60` + `MA20` 상승 유지 + **`use_overheat_guard` 활성화**(`ATR%`·`rvol_med20` 상한으로 `-36%` 갭 폭탄주 사전 제거).
3. **Layer 3 (추세·품질 4-팩터 랭킹)**: 기존 `volume_ratio_20` 기반 정렬을 폐기하고, 이미 구현된 **`score_quality_cross_sectional` (`RS_60`, `Flow5`, `buy_pressure`, `ER_60`)**을 통해 **"꾸준히·직선적으로·수급 동반하며 우상향 중인 우량주"**를 최우선 선발.

### 개편 2 — 진입 깔때기 재설계: 과잉 AND 제거 (병목 #2, #6 해소)
- 눌림목 진입과 수학적으로 충돌하는 **`volume_ratio_min >= 1.0`**(65% 탈락 주범)을 진단 대상으로 분리하여, **거래량 수축/중립 허용 + `CCI9` 반등(`ADR-039` 필수)**으로 전환.
- 좁은 7중 AND를 완화해 **유효 진입 표본을 연 `10~20건` → `25~60건`으로 확대**, `0거래 연도` 제거 및 Block WFO 안정성 확보.

### 개편 3 — 단일 스케일링 & 자본 가동률 정상화 (병목 #3 해소)
- `target_budget` (`risk_per_trade_pct / stop_dist`)에 `regime.max_gross_exposure`를 **중복 곱셈하는 이중 축소 제거**:
  - 옵션 1: **`equal_slot` (예: 5~8슬롯) × 단일 `regime.scale`**
  - 옵션 2: **`atr_risk_budget` 단일 적용** (`risk_per_trade_pct` 현실화 + `regime`은 신규 진입 허용 여부·포트폴리오 총노출 상한으로만 역할 분리 — *종목별 예산과 총노출 상한을 혼동하지 않음!*)
- **목표 가동률**: 오픈 레짐일 평균 노출률을 현행 **`8.25~9.61%`**에서 **`45~75%`** 수준으로 정상화(단, `MDD <= 20~25%` 이내 제어 확인).

### 개편 4 — 저회전·비대칭 보유 청산 구조 (병목 #4, #5 해소)
- **`CCI9 > 100` 전량 100% 조기 익절 폐기**: `6.8일` 초고회전(비용 `7.54%p`) 대신, **패치 A(`tp1_require_net_profit=True`) 적용 부분 익절 + 추세 잔량 장기 트레일링**으로 평균 보유기간을 **`20~40거래일`**로 확대.
- **`D→D+1` 갭 방어**: 실패한 단순 가격 캡(`E4/E5`)을 재시도하지 않고, **진입 전 과열·고ATR 차단(`use_overheat_guard`) + `max_open_gap_pct` + 변동성 기반 슬롯 상한**으로 사전 방어.

---

## 6. 단계별 실행 로드맵 (`0-trial` 우선, 실전 동결 유지)

```mermaid
flowchart TD
    P0["Phase 0 (0-trial, IS 전용)<br/>FR+B60 병목 4대 개편 변인 분리 진단<br/>(①이중축소 해제 ②거래량/AND 완화<br/>③4-팩터 품질랭커+MA60+과열가드 ④패치A 보유확대)"] --> G0{"고정호라이즌 t+20/40 초과수익 &<br/>IS-Train/Val cost_2x > 0?"}
    G0 -- "NO" --> STOP["n_trials 소진 중단<br/>(개별주 CCI9 일봉 한계 확정,<br/>자산군/체결인프라 전환 검토)"]
    G0 -- "YES" --> P1["Phase 1 (H-029 Step0, 0-trial)<br/>ADR-039 직교성 검증<br/>(H-001~H-028/특히 H-021과 비중복 입증)<br/>연 표본>=25건·0거래연도 없음"]
    P1 --> G1{"Step0 GO &<br/>예상 SR >= 1.22~1.44?"}
    G1 -- "NO" --> STOP
    G1 -- "YES" --> P2["Phase 2: H-029 사전 등록 → Stage 1 (1-Run)<br/>(n_trials=54, IS 7/7 Gate)"]
    P2 --> P3["Phase 3: 승인 후 Stage 2 (OOS 1회)<br/>통과 시에만 실전 파이프라인 동기화"]
```

### Phase 0 Proposed Diagnostic (승인 시 작성 — `trading_engine/src/`·실전 경계·원장 **0줄 변경**)

- 계획 스크립트: `trading_engine/scripts/diagnose_quality_uptrend_unlock.py`
- 목적: `FR+B60`에서 **각 병목을 하나씩 독립적으로 풀었을 때** 기대수익·노출률·비용 대비 수익·갭 손실·표본 수가 얼마나 개선되는지 `0-trial`(IS 전용, `OOS 2024+` 하드 차단)로 정량 측정.
- 사전 고정 변인 분리 셀: `U0_Base`, `U1_NoDoubleScale`, `U2_RelaxVol`, `U3_QualityRank`, (`U3b_PIT_MCap` 선택 병행), `U4_LongHold_TP1A`, `U5_Combined_NoDouble`.
- 출력 지표: `IS-Train / IS-Val` 각각의 `Ret%`, `MDD%`, `Sharpe`, `cost_1x / cost_2x`, `평균 노출%`, `총 거래수 / 0거래 연도`, `평균 보유일`, `비용%p`, `Top3 제외 손익`, `atr_stop` 최악 손실, 그리고 **`t+10/20/40` 고정호라이즌 `102110` 대비 초과수익(평균/중앙)**.
