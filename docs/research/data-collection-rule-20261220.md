# 데이터 수집 및 외부 API 호출 규칙 (프로젝트 표준)

- 시행일: 2026-12-20 (KST)
- 근거 ADR: `docs/decisions/ADR-038.md`
- 적용 범위: AutoResearchStock의 모든 외부 데이터 수집(OpenDART, KIS, KRX/Naver/PyKRX 보조 수집 포함). 신규 가설 Step 0 데이터 준비, 기존 가설 OOS 확장 수집, 운영 데이터 백필을 포함한다.

> 이 문서는 데이터 수집 호출 규칙의 **단일 정본(Single Source of Truth)**이다. 규칙이 충돌하면 이 문서와 `ADR-038`을 따른다.

---

## 1. 사전 승인과 범위 (DC-1)

1. 외부 API를 사용하는 수집 작업(Step 0, OOS 확장, 백필, 재수집)은 **운영자 명시 승인 후에만** 실행한다.
2. 수집 전에 **예상 호출 수(상한 포함)**와 사용할 API 키 이름(값 아님)을 작업 계획에 기록한다.
3. Stage 1 통과 전 OOS 구간(`2024-01-01+`)의 수익률·자산곡선·성과 지표는 **열람·평가하지 않는다**. 데이터 수집 단계에서는 커버리지·날짜 범위·PIT 무결성·행 수 등 메타데이터 감사만 허용한다.
4. 공식 Stage 1/2 평가는 동결 코드·사전 등록·`n_trials` 원장 규칙(`oos-policy-20261205.md`)을 따른다.
5. **OHLCV 공유 데이터 사용 기록**: OHLCV 데이터를 사용하기 전에 `D:\Agent Project\OHLCV\docs\agent-usage\README.md`를 읽고, 사용 후 `D:\Agent Project\OHLCV\docs\agent-usage/`에 사용기록(`YYYYMMDDTHHMMSSZ-AutoResearchStock-<slug>.md`, `TEMPLATE.md` 기반)을 작성해 `OHLCV` 저장소에 트레일러와 함께 `--only` 커밋한다. *(코드 수정·컨테이너 재기동 원장은 `D:\Agent Project\OHLCV\docs\agent-ledger\README.md` 참조)*

## 2. OpenDART 호출 규칙 (DC-2 ~ DC-4)

### DC-2 일일 안전 상한 `18,000`회
- OpenDART 공식 일일 한도(`20,000`회) 대비 안전 마진을 둔 **일일 안전 상한 `18,000`회**를 모든 OpenDART 수집에 적용한다.
- 강제 수단:
  - `scripts/collect_dart_pit.py`: DB `dart.api_call_log` 원자 카운터(`DEFAULT_MAX_REQUESTS_PER_DAY = 18,000`).
  - `scripts/collect_h004_step0.py`, `scripts/collect_h005_step0.py`: `src/collector/dart_quota.py::DailyCallLedger` + `--dart-daily-cap`(기본 `18000`), `--dart-call-ledger`(기본 `data/exports/dart_call_ledger.json`), `--dart-prior-calls`(같은 날 선행 호출 시드).
- 실제 OpenDART HTTP 시도마다 카운트한다(재시도 포함). `18,000` 도달 시 **즉시 중단**하고 체크포인트를 보존한 뒤 다음 영업일에 재개한다.
- 같은 날 DB 카운터 스크립트(`collect_dart_pit.py`)와 로컬 원장 스크립트를 함께 실행할 때는 선행 누적 호출 수를 `--dart-prior-calls`로 반영해 합계가 `18,000`을 넘지 않게 한다.

### DC-3 속도 제한·재시도·중단
- 모든 OpenDART 호출은 전역 속도 제한을 경유한다.
  - `collect_dart_pit.py`: 기본 `1.0 req/s` + `0.0~0.3s` 지터, `concurrency=4` (전역 토큰버킷 공유).
  - `collect_h004_step0.py`, `collect_h005_step0.py`: `concurrency=1`, 호출 간 최소 `0.5s`(최대 `2.0 req/s`) + 지터(`h005`: `0.0~0.15s`).
- **HTTP `429`(분당 요청 초과)**: 재시도 금지, `DartRateLimitError`로 즉시 중단. (약 30분 쿨다운 필요; 무리한 재시도 금지)
- **HTTP `5xx`/timeout/네트워크 오류**: 제한된 지수 백오프 재시도만 허용(`collect_dart_pit.py` 최대 4회, `h004` 최대 4회, `h005` 최대 6회; 백오프 상한 `30s`).
- **DART `status=020`(일일 쿼터 초과)**: 재시도 금지, `DartQuotaApiError`로 즉시 중단.
- **`status=013`(자료 없음)**: 오류가 아닌 빈 응답으로 처리(재시도 금지).

### DC-4 호출 크기·엔드포인트
- `fnlttMultiAcnt.json` 배치는 공식 최대 `100`개사 이하로 분할한다(`MAX_MULTI_ACNT_CORPS = 100`).
- `stockTotqySttus.json`, `fnlttSinglAcntAll.json`은 기업·연도·보고서 단위로 호출하고 폴백 호출 수 상한(`_MAX_QMJ_FALLBACK_CALLS=3000` 등)을 지킨다.
- 사업연도는 OpenDART 제공 범위(`2015`년 이후)만 조회한다.

## 3. KIS 호출 규칙 (DC-5)

1. 모든 KIS API 호출은 `src/collector/kis_gate.py::KisCallGate`를 **필수 경유**한다:
   - 최소 호출 간격 `0.35s` + `0.0~0.15s` 지터
   - **일일 상한 `20,000`회** (`data/kis_call_state.json` 날짜별 자동 리셋·영속)
   - 초당 제한/토큰 제한 시 스로틀 쿨다운 `5s`(토큰 `EGW00133`은 `65s`), 인증 차단 시 쿨다운 `300s`
2. 재시도(최대 횟수 제한) 시에도 **매 시도마다 `KisCallGate.acquire()`**를 경유한다.
3. 일일 상한 도달(`KisDailyCapError`) 또는 차단(`KisBlockedError`) 시 **즉시 중단**하고 체크포인트를 보존한 뒤 다음 영업일에 재개한다.
4. KIS 토큰은 임시 캐시(TTL 23시간, 만료 5분 전 갱신)를 사용하고 토큰 발급 1분 1회 제한(`EGW00133`)을 준수한다.
5. KIS 원주가 조회는 `FID_ORG_ADJ_PRC="1"`(무수정 원주가)만 사용한다(PIT 시총 원칙).

## 4. 보안·시크릿 (DC-6)

- `DART_API_KEY`, `KIS_APP_KEY`, `KIS_APP_SECRET`, `KIS_ACCOUNT_NUMBER`, DB URL 비밀번호, 각종 토큰은 **환경변수(`.env`)에서만 읽고** 값 자체를 채팅·터미널·로그·원장·manifest·리포트·에러 메시지·URL에 기록하지 않는다(`P0-A`·`P0-3`).
- 로그에는 엔드포인트, 호출 횟수, 상태 코드, 소요 시간만 기록한다.
- `.env`는 git 추적 대상이 아니며 `git status`·`scripts/check_env.py` 검증을 거친다.

## 5. 체크포인트·멱등성·원자 저장 (DC-7)

1. 장시간 수집은 재개 가능한 체크포인트/배치 캐시를 가져야 하며, 중단 시 부분 결과를 **원자적으로** 저장한다(임시 파일 → replace).
2. 기존 IS 동결 export(`*_h005_is.json` 등)를 덮어쓰지 않는다. OOS 확장은 IS 레코드를 보존하고 확장분만 `available_date > IS_END` 등으로 병합하며, 병합 후 IS 스냅샷 유니버스·시총이 **완전히 동일함을 코드로 단언**한다.
3. 수집 결과는 JSON + SHA-256 manifest를 함께 남기고, 커버리지 중단 기준(`QMJ/PIT-MCap >= 0.95`, `flow >= 0.98` 등 사전 등록 기준)을 자동 검증한다.
4. 수집 완료 후 예상 호출 수·실제 호출 수·원장 경로·커버리지·SHA-256을 감사 문서에 기록한다.

## 6. PIT·인과 무결성 (DC-8)

- 모든 적재·병합은 `available_date <= as_of/end` 인과 절단을 적용한다.
- 미래 봉(`> end`)은 조용히 사용하지 말고 명시적으로 트림·카운트한다.
- PIT 데이터는 공시 접수일(`rcept_no`의 `rcept_dt`) 기준으로만 사용한다.
- OOS 데이터 수집 중에는 OOS 수익률을 계산·열람하지 않는다.

## 7. 실행 체크리스트 (신규 수집 스크립트 작성자 필수)

- [ ] 운영자 승인 범위·기간·엔드포인트 명확화 (DC-1)
- [ ] 예상 호출 수와 당일 잔여 한도 계산(OpenDART `18,000`, KIS `20,000`) (DC-1, DC-2, DC-5)
- [ ] OpenDART: `AsyncRateLimiter` 또는 최소 `0.5s` 간격, `429`/`020` 즉시 중단, `DailyCallLedger`/DB 쿼터 연결 (DC-2~DC-4)
- [ ] KIS: `KisCallGate` 경유, 토큰 캐시 사용 (DC-5)
- [ ] 키 값 로그·출력·manifest 미노출 확인 (DC-6)
- [ ] 체크포인트·원자 저장·IS 보존 단언·SHA-256 manifest (DC-7)
- [ ] 커버리지·PIT·종료일 절단 감사 및 `pytest`/`ruff`/`mypy` 통과 (DC-8, DC-9)
- [ ] 감사 결과를 `DEVLOG.md`·관련 `docs/research/` 문서에 기록 (DC-9)

## 8. 강제 코드 위치

| 규칙 | 강제 코드 |
|---|---|
| OpenDART 일일 `18,000` + 실제 시도 카운트 | `src/collector/dart_quota.py` (`DailyCallLedger`, `opendart_guard`), `src/dart/store.py::consume_quota` |
| OpenDART `429` 즉시 중단·`020` 무재시도 | `scripts/collect_dart_pit.py`, `scripts/collect_h004_step0.py`, `scripts/collect_h005_step0.py` (`DartRateLimitError`/`DartQuotaApiError`) |
| OpenDART 속도 제한 | `src/dart/rate_limit.py::AsyncRateLimiter`, `scripts/collect_h004_step0.py::_DEFAULT_DART_PACE_S=0.5` |
| KIS 간격·일일 `20,000`·쿨다운 | `src/collector/kis_gate.py::KisCallGate`, `scripts/backfill_pit_flow.py`, `scripts/collect_h004_step0.py`, `scripts/collect_h005_step0.py` |
| OOS/IS 원장·게이트 | `docs/research/oos-policy-20261205.md`, `src/research/validation_v2.py` |
| 테스트 | `tests/test_dart_quota.py`, `tests/test_kis_gate.py`, `tests/test_collect_h005_step0.py`, `tests/test_collect_h004_step0.py`, `tests/test_dart_rate_limit.py` |
