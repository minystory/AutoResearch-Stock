# Regime Allocator v3 검증 리포트 (용량 게이트·슬롯 사이징·연장 OOS)

> 판정: **게이트 FAIL — paper only, 실거래 금지.**
> 측정 실패 3건(활성 샤프·양수 활성 폴드·활성 폴드 거래 미달), 미검증 2건(장기·신규 OOS).
> 근거 JSON: `docs/research/allocator-validation-20261117.json` (+`gate` 키),
> ETF 장기: `docs/research/allocator-long-history-20261117.json`

## 1. 실행 구성

- 유니버스: KOSPI 시총 상위 200종목. **v2 프록시 파일이 Temp 정리로 소실되어 FDR 시총 기준
  (2026-11-17)으로 재구성** — v2와 구성 시점이 달라 v2/v3 수치 비교는 참고용이다.
- 기간: IS 2021-01-01~2023-12-31, OOS 2024-01-01~**2026-11-16**(11거래일 연장),
  WFO anchored IS 365일/OOS 90일/step 90일/purge 5일(19폴드, 폴드 간 7일 갭).
- 비용: 연도별 매도세(2021~2022 0.23%, 2023 0.20%, 2024 0.18%, 2025 0.15%, 2026 0.20%),
  수수료 0.015%/side, 슬리피지 0.2%/side.
- 레짐: TIGER 200(102110), MA200 ±2%, 확인 2일, 최소 체류 5일, 대기 중 TRANSITION.
- 사이징: **leg당 2슬롯** (`slot_notional = leg_weight × equity[-1] / 2`),
  allocator 전용 일자 시작 현금 가드(당일 기집행분 차감).
- 게이트(v3): 적격 폴드(OOS ≥45거래일) ≥8, 활성 폴드(목표 익스포저>0 ≥5일) ≥4,
  활성 폴드 평균 샤프 ≥0.5, 양수 활성 폴드 ≥5/8, 활성 폴드별 거래 ≥`max(2, ceil(활성일/7.3))`,
  최대 |MDD| ≤25%. 장기·신규 OOS는 `not_tested`로 분리.

## 2. v2 대비

| 항목 | v2 (`781632a`·`d5f1a3a`) | v3 (현재) |
|---|---|---|
| OOS 순수익% | -6.02 | **-13.16** |
| OOS Sharpe | -0.16 | **-0.47** |
| OOS MDD% | -13.7 | -13.2 |
| OOS 거래 | 36 | 37 |
| OOS 보유일 비중% | 38.5 | 37.6 |
| IS 순수익% | +6.26 | +6.26 |
| IS Sharpe | 0.31 | 0.31 |
| WFO 19폴드 평균 | -0.32 | **-0.38** |
| WFO 활성 14 평균 | -0.35 | **-0.46** |
| 양수 활성 폴드 | 5/14 (요구 9) | 4/14 (요구 9) |
| 거래 미달 활성 폴드 | 11 | 10 |
| 평균 동시 포지션(OOS) | 0.51 | — (미집계, 슬롯 2 유지) |

- v2→v3 변경점: (a) OOS 11거래일 연장, (b) 유니버스 재구성(시점 상이),
  (c) 거래 기준 6활성일당 1 → **7.3일당 1**(사전 등록). (a)(b)가 수치 차이에 함께 작용하므로
  "용량 기준 변경의 효과"로 단정하지 않는다.

## 3. WFO 폴드 (19)

| fold | OOS일 | 활성일 | 거래/요구 | OOS Sharpe | OOS MDD% |
|---|---|---|---|---|---|
| 1 | 60 | 0 | 0/2 | 0.00 | 0.0 |
| 2 | 61 | 0 | 0/2 | 0.00 | 0.0 |
| 3 | 59 | 0 | 0/2 | 0.00 | 0.0 |
| 4 | 64 | 11 | 2/2 | 0.11 | -1.4 |
| 5 | 63 | 63 | 10/9 | 2.08 | -5.7 |
| 6 | 62 | 62 | 6/9 | -3.49 | -1.9 |
| 7 | 58 | 51 | 6/7 | -2.63 | -2.9 |
| 8 | 62 | 62 | 11/9 | -0.87 | -5.3 |
| 9 | 59 | 59 | 5/9 | -0.22 | -2.0 |
| 10 | 62 | 61 | 4/9 | -0.55 | -1.9 |
| 11 | 59 | 21 | 9/3 | -1.46 | -8.9 |
| 12 | 57 | 1 | 0/2 | 0.00 | 0.0 |
| 13 | 62 | 41 | 5/6 | -0.39 | -6.9 |
| 14 | 61 | 61 | 3/9 | 1.86 | -5.9 |
| 15 | 60 | 60 | 7/9 | -0.45 | -4.4 |
| 16 | 57 | 57 | 5/8 | -1.25 | -10.2 |
| 17 | 60 | 60 | 3/9 | 1.54 | -5.7 |
| 18 | 63 | 63 | 4/9 | -0.71 | -5.6 |
| 19 | 40 | 16 | 1/3 | -0.71 | -3.8 |

- 폴드 19는 연장분(11거래일)으로 OOS 29→40일, 거래 2→1, 샤프 -1.22→-0.71. 여전히 45일
  미만이라 적격에서 제외한다.
- 10/14 활성 폴드가 거래 요구치를 밑돈다(통과: 4, 5, 8, 11).
  **사전 등록 기준이므로 사후 조정하지 않는다.**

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
 "active_oos_sharpe": -0.4593,
 "all_oos_sharpe": -0.3572,
 "config_fingerprint": "32350c8e8136a6d2d9196dc287c4a22acbc335bca8f167e7d2c8b6e58f673ceb"
}
```

세부: 적격 18, 활성 14, 양수 활성 4(요구 9), 거래 미달 10, 최대 |폴드 MDD| 10.15%.

**판정: paper only.** 신규 OOS는 11거래일 연장됐으나 판정력이 낮고(`new_oos_ok` 유지),
게이트 기준 자체가 바뀐 실행이라 동일 규칙 무수정 검증으로 보지 않는다.

## 5. ETF 장기 프록시 (2015~2020, 수익 혼합 금지)

| 국면 | 거래일 수 |
|---|---|
| RANGE | 465 |
| TRANSITION | 89 |
| BEARISH | 290 |
| BULLISH_STRONG | 468 |
| BULLISH_WEAK | 163 |

- 최대 MDD -37.86%. 주식 수익과 혼합하지 않는다. 2015~2020 주식 캐시가 없어 장기 수익
  검증은 여전히 미수행(`long_history_ok=False` 유지).

## 6. 레드팀 항목 처리

| ID | 상태 | 내용 |
|---|---|---|
| RT-01 | 부분 해결 | 비례 기준을 7.3일당 1로 사전 등록. 10/14 미달 — 사후 조정 금지 |
| RT-02 | 부분 해결 | 슬롯 사이징 유지(보유일 비중 37.6%). 평균 동시 포지션 미집계 |
| RT-03 | 미해결(범위 밖) | `exposure_pct`는 보유일 비중 그대로 표기 |
| RT-04 | 미해결(범위 밖) | fidelity 분모 이슈. v3 리포트는 fidelity를 재인용하지 않음 |
| RT-05 | 해결 | `measured_failures`/`not_tested` 분리 기록 |
| RT-06 | 부분 | 노출 스케일 비교 필요성 인정, 원수익률만 표기 |

## 7. 한계

- 생존편향(현재 시총 상위 200종목), 포인트-인-타임 업종분류 미확보.
- 신규 OOS 11거래일은 판정력이 낮다. 2015~2020 주식 수익 검증 부재.
- 유니버스 재구성으로 v2/v3 비교는 참고용이다.
- 강세장 OOS(지수 +164.7%까지)에서 allocator OOS -13.2%. 노출 조정 벤치마크는 범위 밖.
- 90일 WFO 창의 샤프는 노이즈가 크다. 활성 평균(-0.46)과 전체 평균(-0.38)을 함께 본다.
- 고정 슬롯은 변동성 파리티가 아니다. 고가 종목은 슬롯 노션보다 비싸면 건너뛴다.
- 최종 청산 비용은 `equity[-1]`에 반영되지 않는 기존 관례가 남아 있다(수익률 소폭 낙관).

## 8. 재현

```bash
PYTHONPATH=. python scripts/extend_cache.py \
  --cache-dir <kospi_ohlcv> --etf-file <etf/102110.pkl> \
  --out <temp>/allocator-cache-extend.json

PYTHONPATH=. python scripts/compare_kmomentum_s003.py \
  --data <kospi_ohlcv> --tickers <kospi200_proxy.json> \
  --market-file <etf/102110.pkl> --strategies allocator \
  --oos-end 2026-11-16 \
  --out <temp>/allocator-v3-auto.md \
  --json-out docs/research/allocator-validation-20261117.json

PYTHONPATH=. python scripts/apply_allocator_gate.py \
  --json-path docs/research/allocator-validation-20261117.json
```

- `--out`는 자동 생성 표를 임시 경로에 쓰고, 이 리포트는 그 표를 바탕으로 수작업 큐레이션한 문서다.
  재현 시 이 파일을 덮어쓰지 않는다.
