# Regime Allocator v2 검증 리포트 (활성 폴드 게이트·슬롯 사이징)

> 판정: **게이트 FAIL — paper only, 실거래 금지.**
> 측정 실패 3건(활성 샤프·양수 활성 폴드·활성 폴드 거래 미달), 미검증 2건(장기·신규 OOS).
> v1: `docs/research/allocator-validation-20261115.md`, 레드팀: `docs/audit/2026-11-16-REDTEAM-ALLOCATOR-VALIDATION.md`

## 1. 실행 구성

- 유니버스: KOSPI 200 프록시 200종목(현재 시총 상위) — 생존편향 있음.
- 기간: IS 2021-01-01~2023-12-31, OOS 2024-01-01~2026-10-31,
  WFO anchored IS 365일/OOS 90일/step 90일(19폴드, 폴드 간 7일 갭).
- 비용: 연도별 매도세(2021~2022 0.23%, 2023 0.20%, 2024 0.18%, 2025 0.15%, 2026 0.20%),
  수수료 0.015%/side, 슬리피지 0.2%/side.
- 레짐: TIGER 200(102110), MA200 ±2%, 확인 2일, 최소 체류 5일, 대기 중 TRANSITION.
- 사이징(v2): **leg당 2슬롯** — `slot_notional = leg_weight × equity[-1] / 2`,
  allocator 전용 일자 시작 현금 가드(당일 기집행분 차감).
- 게이트(v2): 적격 폴드(OOS ≥45거래일) ≥8, 활성 폴드(목표 익스포저>0 ≥5일) ≥4,
  활성 폴드 평균 샤프 ≥0.5, 양수 활성 폴드 ≥5/8, 활성 폴드별 거래 ≥`max(2, ceil(활성일/6))`,
  최대 |MDD| ≤25%. 장기·신규 OOS는 `not_tested`로 분리.

## 2. v1 대비

| 항목 | v1 (781632a) | v2 (현재) |
|---|---|---|
| OOS 순수익% | -7.87 | **-6.02** |
| OOS Sharpe | -0.75 | **-0.16** |
| OOS MDD% | -12.2 | -13.7 |
| OOS 거래 | 24 | 36 |
| OOS 보유일 비중% | 18.6 | **38.5** |
| IS 순수익% | -0.20 | **+6.26** |
| IS Sharpe | 0.01 | 0.31 |
| WFO 평균 OOS(전체) | -0.49 | -0.27 |
| WFO 평균 OOS(활성) | — | **-0.35** |
| 양수 폴드 | 6/19 | 5/19 |

- 슬롯 사이징으로 참여도(보유일 비중 18.6%→38.5%)와 OOS/IS 수익이 개선됐지만,
  WFO 활성 평균 샤프는 여전히 음수입니다.

## 3. WFO 폴드 (19)

| fold | OOS일 | 활성일 | 거래/요구 | OOS Sharpe | OOS MDD% |
|---|---|---|---|---|---|
| 1 | 60 | 0 | 0/2 | 0.00 | 0.0 |
| 2 | 61 | 0 | 0/2 | 0.00 | 0.0 |
| 3 | 59 | 0 | 0/2 | 0.00 | 0.0 |
| 4 | 64 | 11 | 2/2 | 0.11 | -1.4 |
| 5 | 63 | 63 | 10/11 | 2.08 | -5.7 |
| 6 | 62 | 62 | 6/11 | -3.49 | -1.9 |
| 7 | 58 | 51 | 6/9 | -2.63 | -2.9 |
| 8 | 62 | 62 | 11/11 | -0.87 | -5.3 |
| 9 | 59 | 59 | 5/10 | -0.22 | -2.0 |
| 10 | 62 | 61 | 4/11 | -0.78 | -2.3 |
| 11 | 59 | 21 | 8/4 | -1.43 | -8.7 |
| 12 | 57 | 1 | 0/2 | 0.00 | 0.0 |
| 13 | 62 | 41 | 5/7 | 1.43 | -4.6 |
| 14 | 61 | 61 | 3/11 | 1.86 | -5.9 |
| 15 | 60 | 60 | 7/10 | -0.45 | -4.4 |
| 16 | 57 | 57 | 5/10 | -1.25 | -10.2 |
| 17 | 60 | 60 | 2/10 | 1.44 | -5.7 |
| 18 | 63 | 63 | 4/11 | -0.71 | -5.6 |
| 19 | 29 | 16 | 2/3 | -1.22 | -4.2 |

- 활성 폴드 14개 중 11개가 거래 요구치를 밑돌았습니다. **이 기준은 사후 튜닝하지 않습니다.**
  참고: 2슬롯·평균 보유 14.7일이면 60활성일의 이론 상한은 약 8거래로, 요구치 10과
  겹칩니다. 다음 개정은 결과 확인 전에 "실현 용량 기반 임계값"으로 별도 등록해야 합니다.

## 4. 게이트 판정

```json
{
 "step": "D5",
 "executor_mode": "paper_only",
 "gate_passed": false,
 "gate_failures": [
  "active_oos_sharpe<0.5",
  "positive_active_folds<5/8",
  "active_fold_trades_short",
  "long_history_missing",
  "new_oos_missing"
 ],
 "measured_failures": [
  "active_oos_sharpe<0.5",
  "positive_active_folds<5/8",
  "active_fold_trades_short"
 ],
 "not_tested": ["long_history_missing", "new_oos_missing"],
 "active_oos_sharpe": -0.3507,
 "all_oos_sharpe": -0.2728,
 "config_fingerprint": "2814d3737371fab637ac87927ad20c449e7786e84689f26c42ce73be2e9f7103"
}
```

세부: 적격 18, 활성 14, 양수 활성 5(요구 9), 거래 미달 11, 최대 |MDD| 10.15%.

**판정: paper only.** 실거래 전환은 신규 OOS·장기 검증과 별도 승인이 필요합니다.

## 5. 레드팀 항목 처리

| ID | 상태 | 내용 |
|---|---|---|
| RT-01 | 부분 해결 | 활성 폴드·비례 거래 기준 도입. 단, 6활성일당 1거래는 실현 용량 상한과 겹쳐 여전히 과도(11/14 미달). 사후 튜닝 금지 원칙에 따라 v2 판정에는 그대로 적용 |
| RT-02 | 해결 | 슬롯 사이징으로 보유일 비중 18.6%→38.5%, 거래 24→36 |
| RT-03 | 미해결(범위 밖) | `exposure_pct`는 여전히 보유일 비중. 리포트 라벨만 "보유일 비중"으로 표기 |
| RT-04 | 미해결(범위 밖) | fidelity 분모 이슈. v2 리포트는 fidelity를 재인용하지 않음 |
| RT-05 | 해결 | `measured_failures`/`not_tested` 분리 기록 |
| RT-06 | 부분 | 노출 스케일 비교 필요성은 인정, v2 표에는 원수익률만 |

## 6. 한계

- 생존편향(현재 상위 200종목), 신규 OOS·2015~2020 부재.
- 강세장 OOS(지수 +164.7%)에서 allocator OOS -6.0%: 노출 조정 벤치마크(약 +19~+31%)와
  비교하면 여전히 음(-)이지만 원수익률 격차는 과장되어 있습니다.
- 90일 WFO 창의 샤프는 노이즈가 큽니다. 활성 평균(-0.35)과 전체 평균(-0.27)을 함께 봅니다.
- 고정 슬롯은 변동성 파리티가 아닙니다. 고가 종목은 슬롯 노션보다 비싸면 건너뜁니다.
- 최종 청산 비용은 `equity[-1]`에 반영되지 않는 기존 관례가 남아 있습니다(수익률 소폭 낙관).

## 7. 재현

```bash
PYTHONPATH=. python scripts/compare_kmomentum_s003.py \
  --data <kospi_ohlcv> --tickers <kospi200_proxy.json> \
  --market-file <etf/102110.pkl> --strategies allocator \
  --out docs/research/allocator-validation-20261116.md \
  --json-out docs/research/allocator-validation-20261116.json

PYTHONPATH=. python scripts/apply_allocator_gate.py \
  --json-path docs/research/allocator-validation-20261116.json
```
