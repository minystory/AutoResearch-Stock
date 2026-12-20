# H-021 OOS 확장 데이터 수집·무결성 감사 (2024~2026)

- 작성일: 2026-12-20 (KST)
- 대상 가설: `H-021` (`h021_krx_top150_value_flow_rsi2_cci9_a2_single100`, Stage 1 PASS 동결)
- 목적: `H-021` Stage 2(전 구간 `2016-04-01 ~ 2026-12-02`, 홀드아웃 `2024-01-01 ~ 2026-12-02`) 공식 1-Run 전
  OOS 확장 데이터 수집·병합·IS 보존·PIT 무결성 감사 기록 (OOS 수익률 미열람)
- 적용 규칙: `docs/research/data-collection-rule-20261220.md`, `docs/decisions/ADR-038.md`

## 1. 수집 범위·호출 규칙 준수

| 항목 | 결과 |
|---|---|
| OpenDART 상태(2.0 req/s + 0.15s 지터, `concurrency=1`, 전역 limiter, `DailyCallLedger`) | 오늘 원장 누적 **`13,712 / 18,000`**, `429` 0건, `status=020` 0건 |
| OpenDART 재시도 | 일시 `ReadTimeout` 1건·`ConnectError` 3건(지수 백오프 재시도, 모두 정상 완료) |
| KIS 상태(`KisCallGate`: 0.35s 간격+지터, 일 20,000회, 쿨다운, 토큰 캐시) | 오늘 누적 **`3,432 / 20,000`**, throttle/block 0건, `stopped_reason=null` |
| 시크릿 | API 키·DB 자격증명 로그/산출물/manifest 미기록 |
| 사전 승인 | 운영자 트랙 1(`H-021` Stage 2) 및 외부 API 수집 승인 |

- 수집 원본·중간 캐시는 `data/` 하위(gitignore 대상), 프로젝트 코드·문서 외 비밀값/키 파일 커밋 없음.
- OOS 수익률·자산곡선은 본 감사 단계에서 계산·열람하지 않았다(아래 IS 재현성 감사만 예외적으로 기존 Stage 1 결과와 비교).

## 2. QMJ(PIT 확장 재무) 수집·병합

- 수집 대상 시드: `982`종목, 공시 이벤트 `39,155`건(`2015~2026`, DB `dart.filing_event` `as_of=2026-12-02`).
- 원본 구성(캐시 보존 후 raw 재구성):
  - `fnlttMultiAcnt` 배치 캐시 `69,936`건
  - 단건 폴백(`fnlttSinglAcntAll`, `_MAX_QMJ_FALLBACK_CALLS=3000` 상한 준수) 레코드 `245`건
  - DB 연간 백업 `24,047`건
  - raw QMJ export: **`84,871`건 / `2,778`종목**, SHA-256 `53f7d6d4ed91fc821a74fa929253735b9304200f11aadc0757a094bc71a5014f`
- **커버리지 진단(`0.940033`, 99.95% 이벤트 커버리지 아님)**:
  - OpenDART API가 일부 금융업종의 2023년 이전 재무를 제공하지 않음(예: `105560` KB금융 `2012~2022` `status 013`, `2023+` `status 000`) → 전체 시드 이벤트 기준 `0.9400`으로 H-005 `0.95` 게이트 미달.
  - `2024+` 구간 누락은 `106 / 10,106`건(약 `98.9%` 커버리지)으로, OOS 평가 구간 데이터는 충분히 확보됨.
  - 결측 금융업종 종목은 H-021 인과 로더에서 QMJ 최신 공시 부재/신선도 초과로 **자동 제외**되며(IS Stage 1과 동일한 방식), 임의 보간·대체 없음.
- IS 보존 병합: 기존 Stage 1 QMJ 레코드 `56,602`건 보존 + `available_date > 2023-12-31` 확장분 `26,237`건 병합 = **`82,839`건 / `2,778`종목**
  - IS 레코드 보존 단언 `is_records_preserved=true`
  - `dart_pit_qmj_h021_full.json` SHA-256 `b074f5131bfd442509cac6f837d9655d5f765ba8f8c628de9bf6afd266ae271a`
  - `dart_pit_qmj_h021_full.manifest.json` 기록

## 3. PIT 시가총액(KIS 원주가 × DART 보통주 총수) 수집·병합

- 원본 수집: `KIS FHKST03010100`(`FID_ORG_ADJ_PRC="1"`) + OpenDART `stockTotqySttus` 2-pass (`rebalance_dates=43`, `seed_codes=982`, `share_records=25,784`, `code_count=1,004`, 커버리지 `0.984639`)
  - raw MCap SHA-256 `fe65cf43d763c8828e964913541e4526586acc30eb04bb520b55e4f705595592`
- IS 보존 병합 규칙:
  - IS 기존 종목의 IS 날짜(`<= 2023-11-16`) 원주가는 기존 IS export 값만 사용(신규 종목 IS 날짜 가격은 제외).
  - 기존 IS 종목의 IS 기간(`available_date <= 2023-12-31`) 신규 주식총수 레코드 `17,806`건은 Stage 1 스냅샷 보존을 위해 제외.
  - 신규 종목 레코드·2024+ 확장 레코드만 OOS 스냅샷에 반영.
  - **IS 스냅샷 31회 유니버스·시총 동일 단언: `is_snapshot_universe_equal=true`, `is_snapshot_mcap_equal=true`** (스냅샷 크기 전건 `150`).
- 병합 결과:
  - 스냅샷 `43`회(IS `31` + OOS `12`), 마지막 스냅샷 `2026-11-16`
  - OOS 스냅샷: `2024-04-01, 2024-05-16, 2024-08-16, 2024-11-18, 2025-04-01, 2025-05-16, 2025-08-18, 2025-11-17, 2026-04-01, 2026-05-18, 2026-08-18, 2026-11-16`
  - 병합 원주가 코드 `1,009`종(IS `871` + 신규 `147` 등), 병합 주식총수 레코드 `25,515`건
  - 로더 기준 스냅샷 커버리지 `0.985064`(`min eligible=92`, `max=147`, 후보 코드 `331`)
  - `pit_mcap_h021_full.json` SHA-256 `dbfd0e941d779b6c742d02bf4d2ad37dad070642740b089d6889cd4e108b8187`
  - `pit_mcap_h021_full.manifest.json` 기록

## 4. 수급(`flow_cache_oos`, KIS) 커버리지 보충

- 감사 전: PIT Top-150 코드 `350`개 중 `45`개 누락(상장폐지 6개 포함), 평균 커버리지 `0.9857`, 예상 호출 `323`회.
- KIS `KisCallGate` 경유 보충: 저장 `54`파일, 기존 캐시 스킵 `23`파일, 빈 응답 `0`, `3,985`행, `stopped_reason=null`.
- 감사 후 평균 커버리지 **`0.9961`** (`>= 0.98` 기준 충족)
- `flow_cache_h021_full_manifest.json` SHA-256 `d271cec4a615c279ccffa4481a303ee587207ee4228eab778eb7d1bd060b6892`

## 5. IS 구간 재현성 감사 (`H-021` Stage 1 동결 결과 대비)

병합된 전체 데이터 로더(`scripts/run_h021_stage2.py::load_h021_stage2_universe`)로 `2016-04-01 ~ 2023-12-31`
구간을 재실행한 결과(IS 수익률만 비교, OOS 미평가):

| 지표 | Stage 1 기대 | 병합 데이터 IS 실측 | 일치 |
|---|---:|---:|---|
| Net Return (%) | 168.14 | 168.14 | ✅ |
| CAGR (%) | 13.59 | 13.59 | ✅ |
| Sharpe | 1.13 | 1.13 | ✅ |
| MDD (%) | -11.93 | -11.93 | ✅ |
| Total Trades | 93 | 93 | ✅ |
| Hit Ratio (%) | 54.8 | 54.8 | ✅ |
| Total Fees (KRW) | 12,626,315 | 12,626,315 | ✅ |
| Avg Hold Days | 28.5 | 28.5 | ✅ |
| IS 원시 신호 수 | 106 | 106 | ✅ |

- `is_exact_match=true`, G0 실행 전건(`state_integrity_ok`, `cost_double_count_ok`, `reentry_gap_ok`) `true`.
- 데이터 행 절단: 종료일(`2026-12-02`) 초과 행 `1,147`건 트림, 로드된 개별주 파일 `1,009`개(누락·손상 `0`).
- 공통 캘린더: 전 구간 `2,617`일, 홀드아웃 `711`일, 벤치 예열 `308`봉.

## 6. 동결 코드·원장 불변 확인

- `src/research/h021_signals.py` SHA-256 `0e4c766f675e58d536cc77821e1c99700df21c07c3da67b6cb68b5b6f000ef45` (Stage 1 동결과 동일)
- `scripts/run_h021.py` SHA-256 `27b93bc459a05f5693f9c163cf3bd8577ef82da3af543ce28fab9d4b2a401b2d` (Stage 1 동결과 동일)
- `docs/research/experiment_ledger.jsonl`: Stage 1 `42`행 기록 보존, Stage 2 공식 1-Run 전까지 추가 row 없음.
- 데이터 수집 코드는 `ADR-038` 규칙에 따라 `DailyCallLedger`·`KisCallGate`를 경유했고, `--allow-oos` 공식 Stage 2 평가는 데이터 수집·감사 완료 후 1회만 수행한다.
