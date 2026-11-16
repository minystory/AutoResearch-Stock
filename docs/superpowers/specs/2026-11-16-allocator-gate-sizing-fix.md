# Allocator 게이트·사이징 정정 스펙 (2026-11-16)

**상태**: 승인 대기
**선행 문서**: `docs/audit/2026-11-16-REDTEAM-ALLOCATOR-VALIDATION.md` (RT-01, RT-02, RT-05)
**대상 리비전**: `main` = `e2d352f`

## 1. 목적

레드팀 리뷰에서 확정된 두 결함을 고치고, 그 결과로 allocator를 다시 판정한다.

1. **RT-01/RT-05**: 폴드당 거래 ≥20 게이트는 90일 창에서 달성 불가이며, 미검증 플래그와
   측정 실패가 같은 FAIL로 표기된다.
2. **RT-02**: 엔진 기본 리스크 사이징(1% 리스크 ÷ 약 4% 손절 ≈ 25% 노션)이 leg 상한(0.30~0.70)과
   맞지 않아 실효 포지션이 평균 0.43개였다. 목표 익스포저가 실제 포지션 수로 표현되지 않는다.

## 2. 비목표

- 실거래 전환, 주문 경로, KIS/Kiwoom 연동.
- 새 전략·새 유니버스·새 데이터 수집. 2026-11-01 이후 OOS와 2015~2020 장기 검증은 여전히 범위 밖.
- 레거시 `cci`/K-Momentum 경로의 사이징 변경.
- AVWAP 재활성화(ADR-033 유지).

## 3. 게이트 계약 변경

### 3.1 활성 폴드·적격 폴드 정의

- **적격 폴드**: OOS 거래일이 45일 이상인 폴드. 마지막 폴드는 데이터 종료로 잘릴 수 있으므로
  (현재 29거래일) 게이트 지표에서 제외한다. 적격 폴드가 8개 미만이면 실패한다.
- **활성 폴드**: 적격 폴드 중 목표 익스포저 > 0인 거래일이 **5일 이상**인 폴드.
  - 활성일·OOS일은 그 폴드의 **유니버스 거래일**(`fold_uni_oos`의 날짜) 기준으로 센다.
    시장 지수에만 있는 날(종목 데이터 없음)은 거래 기회가 아니므로 제외한다.
  - 활성일 계산은 엔진과 동일한 **시장 지수 워밍업 스캔**(`scan_regimes`)을 사용한다.
    창 시작부터 새로 스캔하면 콜드 스타트 RANGE(0.40)가 활성으로 잡혀 왜곡된다.
  - 1~4일은 사실상 횡보/전이 구간으로 거래 기회가 없다. 폴드 12(활성 1/57일)를 제외한다.
- 활성 폴드 수 `< 4`이면 실패한다(검증 표본 부족).
- 0노출(BEARISH) 폴드는 거래량·양수 비율·평균 샤프에서 제외한다. 위험 회피는 설계 의도다.

### 3.2 거래량 조건(비례)

폴드별 요구 거래 수:

```
required(active_days) = max(2, ceil(active_days / 6))
```

- 근거: 슬롯 2개 × 평균 보유 12거래일 → 6활성일당 1거래.
- 60활성일 → 10거래(기존 10/60일 강도 유지), 11일 → 2거래, 16일 → 3거래.
- **모든 활성 폴드**가 자기 요구치를 만족해야 한다(최소값 방식 유지, 기준만 비례화).
- 0거래 활성 폴드는 실패한다(요구치 ≥ 2).

### 3.3 측정 실패와 미검증 분리

- `GateReport`에 `measured_failures`와 `not_tested`를 추가하고 기존 `failures`는 합집합으로 유지한다.
- 측정 실패:
  - 적격 폴드 < 8
  - 활성 폴드 < 4
  - **활성 폴드 평균 샤프** < 0.5 (0노출 폴드는 평균에서 제외)
  - **양수 활성 폴드 / 활성 폴드** < 5/8 (분모는 활성 폴드)
  - 활성 폴드 거래 미달(§3.2)
  - 최대 폴드 MDD > 25%(절댓값, 활성·비활성 모두 포함)
- 미검증: `long_history_ok=False`, `new_oos_ok=False`.
- `passed`는 기존과 동일하게 전체 조건 기준(미검증이면 통과 불가).
- 매니페스트에 전체 폴드 평균 샤프와 활성 폴드 평균 샤프를 **둘 다** 기록해 해석 차이를 남긴다.
- 매니페스트에 `thresholds`, `measured_failures`, `not_tested`를 기록한다.

### 3.4 게이트 입력·비율 계약

`build_gate_input`은 다음 시퀀스를 받는다:

```
fold_sharpes, fold_trades, fold_mdd_pcts, fold_active_days, fold_oos_days
```

집계 결과 `GateInput`:

| 필드 | 정의 |
|---|---|
| `active_oos_sharpe` | 적격·활성 폴드 샤프의 평균 |
| `all_oos_sharpe` | 적격 폴드 전체(비활성 포함) 샤프의 평균 |
| `eligible_folds` | OOS 거래일 ≥ 45인 폴드 수 |
| `active_folds` | 적격 폴드 중 활성일 ≥ 5인 폴드 수 |
| `positive_active_folds` | 활성 폴드 중 샤프 > 0인 폴드 수 |
| `trades_shortfall_folds` | 활성 폴드 중 거래 < `max(2, ceil(active_days/6))`인 폴드 수 |
| `max_mdd` | **모든** 폴드의 최대 |MDD| / 100 (절단 폴드 포함) |
| `long_history_ok`, `new_oos_ok` | 호출자 플래그 |

판정식:

```
eligible_folds < 8                  → measured failure
active_folds < 4                    → measured failure
active_oos_sharpe < 0.5             → measured failure
positive_active_folds < ceil(5/8 × active_folds) → measured failure
trades_shortfall_folds > 0          → measured failure
max_mdd > 0.25                      → measured failure
not long_history_ok / not new_oos_ok → not_tested
```

검증:
- 모든 시퀀스 길이가 같아야 하며 비어 있으면 안 된다.
- 활성일 수·OOS일 수는 0 이상 정수, `fold_trades`는 비음수 정수, MDD는 유한 퍼센트(`|mdd| ≤ 100`)다.
- `active_days <= oos_days`를 검증한다.
- 비유한·비정수 값은 fail-closed.

## 4. 슬롯 기반 사이징

### 4.1 설정

- `AllocatorConfig.slots_per_leg: int = 2` (1 이상). `__post_init__`에서 1 미만이면 `ValueError`.
- 슬롯 수는 leg당 고정이며 국면별 leg 수에 따라 총 슬롯이 달라진다.
  - BULLISH_STRONG: 2 leg × 2 = 4슬롯, leg 0.40/0.30 → 슬롯당 20%/15%.
  - BULLISH_WEAK·RANGE: 1 leg × 2 = 2슬롯, 0.40 → 슬롯당 20%.
  - TRANSITION: 1 leg × 2 = 2슬롯, 0.30 → 슬롯당 15%.
- 엔진 `max_positions`(기본 5)는 총 슬롯(최대 4)보다 크거나 같아야 한다. 더 작으면 초과분이
  조용히 잘리므로 실행 전에 검증하거나 리포트에 명시한다.

### 4.2 주문 수량

allocator 경로에서만:

```
slot_notional = alloc_target.legs[km_strategy] * equity[-1] / slots_per_leg
qty = int(slot_notional // buy_price)
```

- `qty <= 0`이면 건너뛴다.
- 기존 후보 포함 노출 검사와 leg 상한을 그대로 적용한다(이중 안전장치).
- **현금 가드**: `buy_price * qty > cash_at_open - intraday_buy_value`이면 건너뛴다(allocator 경로만).
  - `cash_at_open`은 **일자 루프 시작 시점(청산 처리 이전)의 `_cash` 스냅샷**이다.
  - `intraday_buy_value`는 같은 날 이미 집행한 allocator 매수 금액의 누적이다. 스냅샷만 쓰면
    두 번째 매수가 이미 쓴 현금을 무시한다.
  - `_cash`를 직접 쓰면 같은 날 종가 매도 대금으로 그날 시가 매수를 충당하는 시간순 모순
    (미래 정보 사용)이 생긴다. 청산은 종가, 진입은 시가이므로 가용 현금은 일자 시작 기준이다.
  - 레거시 경로는 불변.
- ATR 손절 거리는 청산 규칙으로 유지하고 사이징에는 쓰지 않는다. 리스크 파리티는 이번 범위 밖이다.

### 4.3 불변식

- `allocator is None`이면 모든 신규 분기가 비활성이다(레거시 결과 불변).
- `scaled_entry=True` + allocator는 계속 `ValueError`.
- 목표 익스포저를 넘는 주문은 후보 포함 검사에서 거절된다(C1 회귀 테스트 유지).

## 5. 러너·리포트

- `scripts/compare_kmomentum_s003.py`:
  - 폴드별 `active_days`(목표 익스포저 > 0인 OOS 거래일 수, 워밍업 스캔 기준)와
    `oos_days`(폴드 OOS 거래일 수)를 계산해 fold row에 기록한다.
  - 게이트 입력에 `fold_active_days`, `fold_oos_days`를 전달한다.
  - JSON config와 게이트 config에 `slots_per_leg`를 기록한다(지문이 사이징 변경을 구분).
- 리포트:
  - v1(수정 전, `781632a`) vs v2(수정 후) OOS·WFO·게이트 비교표.
  - 전체 폴드 평균 샤프와 활성 폴드 평균 샤프를 병기.
  - RT-01~RT-06 처리 상태(해결/부분/잔여).
  - 게이트 실패를 `measured_failures`와 `not_tested`로 분리 표기.

## 6. 테스트

- 게이트:
  - 활성 0일 폴드는 거래량·양수 비율·평균 샤프에서 제외된다.
  - 활성 11일 폴드 요구치는 2, 60일은 10이다(`max(2, ceil(active/6))`).
  - OOS 45일 미만(절단) 폴드는 지표에서 제외되고, 적격 폴드 8개 미만이면 실패한다.
  - 활성 폴드 < 4는 실패한다.
  - 양수 비율은 활성 폴드 분모로 계산된다.
  - `measured_failures`와 `not_tested`가 분리되고 `failures`는 합집합이다.
  - 비정수·음수·비유한·길이 불일치·`active_days > oos_days`는 `ValueError`.
- 엔진:
  - 0.40 목표·2슬롯에서 포지션 2건이 약 0.20씩 들어간다(목표 노출 도달).
  - 같은 날 두 건째 매수가 일자 시작 현금 누적 차감으로 거절된다(현금 가드).
  - 슬롯 노션이 주가보다 작은 고가 종목은 건너뛴다(qty=0).
  - 레거시 경로 결과 불변(기존 테스트).
  - C1 회귀(레짐 상향 시 노출 초과 거절) 유지.
- 회귀: 전체 테스트, ruff 신규 0, mypy 신규 0.

## 7. 재실행·수용 기준

- 동일 조건: 200종목, 2021-01-01~2026-10-31, 365/90/90, 비용 연도표, TIGER 200.
- 산출물: `docs/research/allocator-validation-20261116.md`(+JSON), 갱신된 게이트 매니페스트.
- 수용 기준:
  - 테스트·린트·타입 통과.
  - v2 결과와 게이트 판정이 재현 가능하게 기록된다(판정이 PASS든 FAIL이든).
  - 리포트가 v1과의 차이를 수치로 보여주고 RT 항목 상태를 명시한다.
  - 실거래 전환은 여전히 별도 승인이다.

## 8. 원 스펙 개정

이 스펙은 `docs/superpowers/specs/2026-11-15-ensemble-allocator-design.md` §3.5의 게이트를
다음과 같이 개정한다(결과 확인 전 고정, 사후 튜닝 금지).

| 항목 | 원 스펙 | 개정 |
|---|---|---|
| 폴드 수 | ≥ 8 | 적격 폴드(OOS ≥45거래일) ≥ 8 |
| WFO Sharpe | ≥ 0.5(전체 폴드 평균) | ≥ 0.5(활성 폴드 평균), 전체 평균은 기록 |
| 양수 폴드 | ≥ 5/8(전체) | ≥ 5/8(활성 폴드 분모) |
| 폴드당 거래 | ≥ 20(모든 폴드) | `max(2, ceil(활성일/6))`(활성 폴드별) |
| MDD | ≤ 25% | ≤ 25%(모든 폴드 최대 |MDD|) |
| 장기·신규 OOS | 조건 | `not_tested`로 분리 기록(통과 불가) |

## 9. 위험과 한계

- 고정 비중 슬롯은 변동성 파리티가 아니다. 종목별 리스크 차이가 남는다(문서화).
- 비례 임계값도 설계 선택이다(6활성일당 1거래). 결과를 보고 조정하지 않는다(사후 튜닝 금지).
- 절단 폴드·비활성 폴드를 제외하면 표본이 줄어든다. 제외 규칙은 결과 확인 전에 고정한다.
- 신규 OOS·장기 검증 부재는 그대로다. v2가 PASS여도 `not_tested`로 실거래 불가.
- 90일 창의 샤프는 여전히 불안정하다. WFO 평균·양수 폴드를 함께 본다.
