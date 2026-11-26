# Regime Allocator v4 검증 리포트 (공유 DB·주식 전용 유니버스)

> 판정: **게이트 FAIL — paper only, 실거래 금지.**
> 측정 실패 3건(활성 샤프·양수 활성 폴드·활성 폴드 거래 미달), 미검증 2건(장기·신규 OOS).
> 근거 JSON: `docs/research/allocator-validation-20261126.json` (+`gate` 키),
> 유니버스: `docs/research/allocator-universe-20261126.json` (KOSPI 주식 200개, ETF 제외)

## 1. 실행 구성

- 유니버스: 네이버 KOSPI 시총 상위 주식 200개(2026-11-26, `stockEndType==stock`만 채택).
  FDR KRX 상장목록이 응답 파싱 실패로 막혀 대체 경로를 사용했다.
  pykrx도 인코딩 파손(`KeyError` 수준)으로 티커 목록을 돌려주지 못했다.
  원시 200위에는 ETF 40개가 섞여 있어 상위 페이지까지 확장 수집 후 주식만 200개를 채웠다.
  구성 시점이 v3(FDR 시총 기준 2026-11-17)과 9일 달라 v3/v4 수치 비교는 참고용이다.
- 원천: 공유 PostgreSQL OHLCV 캐시에서 pkl 내보내기(`scripts/export_shared_cache.py`).
  스키마는 기존 파이프라인과 동일(종목코드.pkl, 자정 기준 DatetimeIndex + open/high/low/close/volume).
  DB 시각(KST 자정 = 전날 15:00 UTC)을 KST 자정 naive로 정규화해 기존 pykrx 캐시와 같은 날짜 기준을 유지했다.
  종목 200/200 내보내기 성공, 결측 0. 총 1443거래일(2021-01-04~2026-11-25 자정 기준).
- 기간: IS 2021-01-01~2023-12-31, OOS 2024-01-01~**2026-11-16**,
  WFO anchored IS 365일/OOS 90일/step 90일/purge 5일(19폴드).
- 비용: 연도별 매도세(2021~2022 0.23%, 2023 0.20%, 2024 0.18%, 2025 0.15%, 2026 0.20%),
  수수료 0.015%/side, 슬리피지 0.2%/side.
- 레짐: TIGER 200(102110), MA200 ±2%, 확인 2일, 최소 체류 5일, 대기 중 TRANSITION.
- 사이징: **leg당 2슬롯** (`slot_notional = leg_weight × equity[-1] / 2`),
  allocator 전용 일자 시작 현금 가드(당일 기집행분 차감).
- 게이트(v3와 동일): 적격 폴드(OOS ≥45거래일) ≥8, 활성 폴드(목표 익스포저>0 ≥5일) ≥4,
  활성 폴드 평균 샤프 ≥0.5, 양수 활성 폴드 ≥5/8, 활성 폴드별 거래 ≥`max(2, ceil(활성일/7.3))`,
  최대 |MDD| ≤25%. 장기·신규 OOS는 `not_tested`로 분리.

## 2. v3 대비

| 항목 | v3 (2026-11-17) | v4 (현재) |
|---|---|---|
| OOS 순수익% | -13.16 | **-10.82** |
| OOS Sharpe | -0.47 | **-0.37** |
| OOS MDD% | -13.2 | -13.3 |
| OOS 거래 | 37 | 38 |
| OOS 보유일 비중% | 37.6 | 39.5 |
| OOS 자본 노출% | — | 8.4 |
| IS 순수익% | +6.26 | +6.97 |
| IS Sharpe | 0.31 | 0.34 |
| WFO 19폴드 평균 | -0.38 | **-0.42** |
| WFO 활성 평균 | -0.46 | **-0.53** |
| 양수 활성 폴드 | 4/14 (요구 9) | 4/15 (요구 10) |
| 거래 미달 활성 폴드 | 10 | 11 |
| 동일매수 보유 벤치 OOS% | 164.7 지수 표기 | 91.8 (동일 유니버스 시작 구성원 188개) |

- v3→v4 변경점: (a) 원천을 pykrx 캐시에서 공유 DB 내보내기로 교체,
  (b) 유니버스 재구성(FDR 11-17 → 네이버 11-26, 둘 다 시총 기준 주식만).
  (a)(b)가 함께 작용하므로 수치 차이를 단일 원인으로 단정하지 않는다.
- 방향은 동일하다. OOS 손실 폭이 2.3%p 축소됐으나 게이트 판정은 그대로 FAIL이다.

## 3. WFO 폴드 (19)

| fold | OOS일 | 활성일 | 거래/요구 | OOS Sharpe | OOS MDD% |
|---|---|---|---|---|---|
| 1 | 60 | 0 | — | 0.00 | 0.0 |
| 2 | 61 | 0 | — | 0.00 | 0.0 |
| 3 | 59 | 0 | — | 0.00 | 0.0 |
| 4 | 64 | 11 | 2/2 | 0.11 | -1.4 |
| 5 | 63 | 63 | 10/9 | 2.16 | -5.7 |
| 6 | 62 | 62 | 6/9 | -3.49 | -1.9 |
| 7 | 58 | 51 | 5/7 | -2.34 | -2.5 |
| 8 | 62 | 62 | 11/9 | -0.90 | -5.3 |
| 9 | 59 | 59 | 6/9 | -0.99 | -2.9 |
| 10 | 62 | 61 | 5/9 | -0.88 | -2.0 |
| 11 | 59 | 21 | 9/3 | -1.37 | -7.4 |
| 12 | 57 | 1 | — | 0.00 | 0.0 |
| 13 | 62 | 41 | 5/6 | -0.42 | -6.9 |
| 14 | 61 | 61 | 3/9 | 1.86 | -5.9 |
| 15 | 60 | 60 | 7/9 | -0.53 | -4.4 |
| 16 | 57 | 57 | 5/8 | -1.25 | -10.2 |
| 17 | 60 | 60 | 3/9 | 1.51 | -5.7 |
| 18 | 63 | 63 | 4/9 | -0.71 | -5.6 |
| 19 | 45 | 16 | 1/3 | -0.67 | -3.8 |

- 적격 19(폴드 19가 45일로 경계 통과, v3 40일과 달리 포함),
  활성 15(폴드 1·2·3 활성 0일, 폴드 12 활성 1일로 제외).
- 양수 활성 폴드 4개(4, 5, 14, 17), 요구 10(`ceil(5×15/8)`) 미달.
- 거래 요구 통과 4개(4, 5, 8, 11), 미달 11개.
  **사전 등록 기준이므로 사후 조정하지 않는다.**
- 최대 |폴드 MDD| 10.15%(폴드 16).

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
  "active_oos_sharpe": -0.5273,
  "all_oos_sharpe": -0.4163,
  "config_fingerprint": "722084f0cc4c4744886f9e1aaefaf45aaaf64ce6c405bf0fda36d2263ed05afa"
}
```

세부: 적격 19, 활성 15, 양수 활성 4(요구 10), 거래 미달 11, 최대 |폴드 MDD| 10.15%.

**판정: paper only.** v3와 동일한 실패 구조다.

## 5. 폐기된 오염 실행 (기록용)

- 파일: `docs/research/allocator-validation-20261126-contam.json` (OOS +50.96%, Sharpe 0.95).
- 원인: DB 거래대금 상위 200 추출 시 ETF 약 40개 혼입(레버리지·인버스 포함)
  + 레짐 기준 ETF(102110) 자기참조. 비교 불가능한 유니버스라 무효로 폐기했다.
- 교정 후 재검증이 이 리포트의 수치다. 오염 수치를 성과로 인용하지 않는다.

## 6. 한계

- 생존편향(현재 시총 상위 200종목), 포인트-인-타임 업종분류 미확보.
- 2015~2020 주식 수익 검증 부재(`long_history_ok=False` 유지).
  ETF 장기 프록시는 v3 리포트 참조(수익 혼합 금지).
- 신규 OOS는 별도 확보 없이 기존 OOS 종료일(2026-11-16)을 유지했으므로
  `new_oos_ok=False` 유지.
- v3/v4 비교는 유니버스 구성 시점·원천이 달라 참고용이다.
- 고정 슬롯은 변동성 파리티가 아니다. 고가 종목은 슬롯 노션보다 비싸면 건너뛴다.
- 최종 청산 비용은 `equity[-1]`에 반영되지 않는 기존 관례가 남아 있다(수익률 소폭 낙관).

## 7. 재현

```bash
PYTHONPATH=. python scripts/export_shared_cache.py \
  --out-dir data/shared_cache/kospi_ohlcv \
  --tickers docs/research/allocator-universe-20261126.json \
  --start 2021-01-01 --end 2026-11-26

PYTHONPATH=. python scripts/compare_kmomentum_s003.py \
  --data data/shared_cache/kospi_ohlcv \
  --tickers docs/research/allocator-universe-20261126.json \
  --market-file <shared-cache-etf/102110.pkl> --strategies allocator \
  --oos-end 2026-11-16 \
  --out <temp>/allocator-v4r-auto.md \
  --json-out docs/research/allocator-validation-20261126.json

PYTHONPATH=. python scripts/apply_allocator_gate.py \
  --json-path docs/research/allocator-validation-20261126.json
```

- `--out`는 자동 생성 표를 임시 경로에 쓰고, 이 리포트는 그 표를 바탕으로 수작업 큐레이션한 문서다.
  재현 시 이 파일을 덮어쓰지 않는다.
- DB 비밀번호는 환경 변수(`OHLCV_DB_PASSWORD`)로만 전달한다. 리포트·로그에 비밀정보를 기록하지 않는다.
