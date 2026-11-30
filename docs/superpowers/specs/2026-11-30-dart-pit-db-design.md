# DART PIT 재무 데이터 PostgreSQL 저장·수집 — Phase 1 설계

- **작성일**: 2026-11-30 (KST)
- **상태**: 사용자 승인 완료 (2026-11-30). 구현 계획: `docs/superpowers/plans/2026-11-30-dart-pit-db.md`
- **목적**: OpenDART 재무제표를 공시 접수일(`rcept_dt`) 기준 PIT 데이터로 PostgreSQL에 한 번 수집·보관하고, 기존 `--pit-file` 계약으로 export해 백테스트에 공급한다. 이후 두 번째 프로젝트가 필요해질 때 재수집 없이 공유 DB로 승격할 수 있는 경계를 만든다.
- **범위**: PIT 팩터용 재무 데이터만. 공시 본문·검색·요약 제외.
- **불변 조건**:
  - S-003(`trading_engine/`) FROZEN — 0줄 변경
  - `ExecutorMode.PAPER_ONLY` 유지, OOS(`2024-01-01` 이후) 미평가
  - `DART_API_KEY`·DB 자격증명 로그·산출물 노출 금지
  - 기존 2026-11 IS 기준선 덮어쓰기 금지, 사후 파라미터 튜닝 금지

---

## 1. 배경과 결정

### 1.1 배경
- AutoResearchStock은 DART PIT 재무가 없어 `pit_quality`를 `not_tested`로 처리했다.
- 기존 `src/collector/dart_pit.py`는 파서·주입식 수집 함수·JSON export만 있고, 실제 OpenDART HTTP 수집 CLI가 없다.
- 기존 `src/collector/fundamental.py`와 `fundamental` 테이블은 PIT에 부적합하다.
  - `corp_code` 대신 종목코드를 사용
  - `rcept_dt` 없이 사업연도 말일을 날짜로 사용
  - 정정공시를 덮어쓰기/재사용으로 처리
  - `pykrx` 의존
- OHLCV는 이미 `ohlcv` DB + `ohlcv-cache` MCP로 3개 프로젝트가 공유 중이다. DART는 아직 소비자 1개이므로 공유 플랫폼을 선제 구축하지 않는다.

### 1.2 결정 요약

| ID | 결정 | 이유 |
|----|------|------|
| D-1 | DART PIT를 PostgreSQL `dart` 스키마에 저장 | 정정·as-of 조회·커버리지 추적에 DB가 적합 |
| D-2 | 앱 테이블과 FK·모델 결합 금지, 자체 마이그레이션 | 향후 `pg_dump --schema=dart`로 이관 가능 |
| D-3 | 공시 문서 1건 = `dart.filing` 1행, 재무 값 = `dart.pit_metric` 1행. 유일 키는 `(rcept_no, fs_div)` | CFS/OFS가 같은 접수번호를 공유해도 충돌 없음 |
| D-4 | `available_date = rcept_dt`, `rcept_dt = rcept_no[:8]` | 룩어헤드 방지. `rcept_no` 14자리 앞 8자리가 접수일 |
| D-5 | 정정공시는 UPDATE가 아니라 append + `supersedes_filing_id` | 과거 as-of 재현 |
| D-6 | Phase 1은 연간 보고서(`reprt_code=11011`)만 수집 | 호출량 1/4, 1~2일 내 완료 |
| D-7 | `--pit-file` JSON export 유지, **전체 이력**을 export | 기존 로더가 `as_of`별 최신 레코드를 고르므로 최신-only는 룩어헤드 |
| D-8 | MCP·멀티테넌시·권한은 Phase 2로 보류 | 소비자 1개, YAGNI |
| D-9 | collector는 유일한 writer, 조회는 read-only 함수/뷰 | 데이터 오염 방지 |
| D-10 | Phase 1은 **현재 버전(restated)만** 수집한다. as-filed 원본 복원은 범위 밖 | `fnlttSinglAcntAll`은 `rcept_no`로 과거 버전을 조회하는 API가 아님 |
| D-11 | `collection_state`는 `stock_code` 기준, `corp_code` nullable | `corp_code` 미매핑 종목도 결측으로 기록 |
| D-12 | 수집 유니버스는 2016~2023 가격 캐시에 존재하는 종목의 합집합 | 현재 상장 목록만 쓰면 상폐 종목이 빠져 생존편향 |
| D-13 | Phase 1에 **정정 Census**(`list.json`)를 포함한다 | 정정 비율·정정 시점을 측정하고, as-filed 필요성을 데이터로 판단 |

---

## 2. 아키텍처

```text
OpenDART API
  ├─ corpCode.xml          → dart.corp_code
  ├─ list.json             → dart.filing_event (정정 Census)
  └─ fnlttSinglAcntAll.json → dart.filing + dart.pit_metric
                                    │
                          dart.collection_state (진행·재개)
                          dart.census_state     (Census 진행)
                          dart.api_call_log     (일일 쿼터)
                                    │
                    ┌───────────────┴────────────────┐
                    ▼                                ▼
        scripts/export_dart_pit.py          src/dart/query.py
        (as_of JSON + manifest)             (as_of 조회 API)
                    │
                    ▼
        기존 run_hybrid_v3.py --pit-file
```

- **쓰기**: `scripts/collect_dart_pit.py`만 `dart.*`에 쓴다.
- **읽기**: `src/dart/query.py`의 함수와 `dart.v_pit_latest` 뷰만 공개한다.
- **백테스트**: DB에서 `as_of` 고정 JSON을 export해 기존 러너에 공급한다.
- **Phase 2**: 동일 스키마를 공유 DB로 dump/restore하고 read-only MCP를 추가한다. 코드 분기 없음.

---

## 3. 데이터 모델 (`dart` 스키마)

### 3.1 테이블

```sql
CREATE SCHEMA IF NOT EXISTS dart;

CREATE TABLE dart.schema_meta (
    key         text PRIMARY KEY,
    value       text NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);
-- schema_version = '1'

CREATE TABLE dart.corp_code (
    corp_code      char(8) PRIMARY KEY,
    stock_code     char(6) UNIQUE,
    corp_name      text NOT NULL,
    modified_date  date,
    fetched_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE dart.filing (
    filing_id            bigserial PRIMARY KEY,
    rcept_no             char(14) NOT NULL,
    corp_code            char(8) NOT NULL REFERENCES dart.corp_code(corp_code),
    stock_code           char(6),
    rcept_dt             date NOT NULL,
    bsns_year            smallint NOT NULL,
    reprt_code           char(5) NOT NULL,
    fs_div               char(3) NOT NULL CHECK (fs_div IN ('CFS', 'OFS')),
    report_nm            text,
    is_correction        boolean NOT NULL DEFAULT false,
    supersedes_filing_id bigint REFERENCES dart.filing(filing_id),
    raw_sha256           char(64) NOT NULL,
    source_url           text NOT NULL,
    collected_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (rcept_no, fs_div)
);

CREATE INDEX ix_filing_pit
    ON dart.filing (stock_code, rcept_dt DESC, rcept_no DESC);
CREATE INDEX ix_filing_corp_year
    ON dart.filing (corp_code, bsns_year, reprt_code, fs_div);

CREATE TABLE dart.pit_metric (
    filing_id         bigint PRIMARY KEY
                      REFERENCES dart.filing(filing_id) ON DELETE CASCADE,
    operating_income  bigint,
    liabilities       bigint,
    equity            bigint,
    debt_ratio        double precision,
    currency          char(3) NOT NULL DEFAULT 'KRW'
);

CREATE TABLE dart.filing_event (
    event_id             bigserial PRIMARY KEY,
    rcept_no             char(14) NOT NULL UNIQUE,
    corp_code            char(8) NOT NULL,
    stock_code           char(6),
    rcept_dt             date NOT NULL,
    bsns_year            smallint,
    reprt_code           char(5),
    report_nm            text,
    is_correction        boolean NOT NULL DEFAULT false,
    supersedes_rcept_no  char(14),
    raw_sha256           char(64) NOT NULL,
    source_url           text NOT NULL,
    collected_at         timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX ix_filing_event_pit
    ON dart.filing_event (stock_code, rcept_dt DESC, rcept_no DESC);

CREATE TABLE dart.census_state (
    corp_code       char(8) PRIMARY KEY,
    status          text NOT NULL CHECK (status IN ('success', 'no_data', 'error')),
    pages_fetched   integer NOT NULL DEFAULT 0,
    last_error      text,
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE dart.collection_state (
    stock_code      char(6) NOT NULL,
    corp_code       char(8),
    bsns_year       smallint NOT NULL,
    reprt_code      char(5) NOT NULL,
    fs_div          char(3) NOT NULL,
    status          text NOT NULL CHECK (
        status IN ('success', 'no_data', 'no_corp_code', 'error')
    ),
    last_rcept_no   char(14),
    attempts        integer NOT NULL DEFAULT 0,
    last_error      text,
    updated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (stock_code, bsns_year, reprt_code, fs_div)
);

CREATE TABLE dart.api_call_log (
    call_date      date PRIMARY KEY,
    request_count  integer NOT NULL DEFAULT 0
);
```

### 3.2 조회 뷰

```sql
CREATE VIEW dart.v_pit_latest AS
SELECT DISTINCT ON (f.stock_code)
    f.stock_code,
    f.rcept_no,
    f.rcept_dt,
    f.bsns_year,
    f.reprt_code,
    f.fs_div,
    m.operating_income,
    m.liabilities,
    m.equity,
    m.debt_ratio
FROM dart.filing f
JOIN dart.pit_metric m ON m.filing_id = f.filing_id
WHERE f.stock_code IS NOT NULL
ORDER BY
    f.stock_code,
    f.bsns_year DESC,
    f.rcept_dt DESC,
    CASE f.fs_div WHEN 'CFS' THEN 0 ELSE 1 END,
    f.rcept_no DESC;
```

- `v_pit_latest`는 편의용 최신 뷰다. 백테스트·에이전트는 **반드시 `as_of`를 지정**한다.
- as-of 조회는 `src/dart/query.py`에서 `rcept_dt <= :as_of` 조건으로 수행한다.
- SQLite 테스트 호환을 위해 저장소 구현은 `DISTINCT ON` 대신 `ROW_NUMBER() OVER (PARTITION BY ...)`를 사용한다.

### 3.3 필드 규칙
- `rcept_no`: 14자리. `rcept_dt = date(rcept_no[0:8])`.
- `fs_div`: `CFS`(연결) 우선, 없으면 `OFS`(별도). 동일 보고서의 CFS/OFS는 정정이 아니라 **병렬 대안**이다.
- `is_correction`: 동일 `(corp_code, bsns_year, reprt_code, fs_div)`에 **수집기가 이전에 관측한** filing이 있을 때만 `true`. 첫 관측 행이 이미 정정본이어도 `false`다. 이 플래그는 "API상 정정공시"가 아니라 "우리가 이전 버전을 보유 중"이라는 뜻이다.
- `supersedes_filing_id`: 직전에 관측한 filing의 surrogate id.
- `filing_id`: surrogate PK. `rcept_no`는 문서 식별자이지만 CFS/OFS가 같은 번호를 공유할 수 있어 `(rcept_no, fs_div)`를 유일 키로 둔다.
- `raw_sha256`: 응답 JSON canonical bytes의 SHA-256. 원문은 저장하지 않는다.
- `source_url`: `crtfc_key`를 제외한 요청 URL.

---

## 4. 수집 규칙

### 4.1 API
- 기업코드: `GET https://opendart.fss.or.kr/api/corpCode.xml?crtfc_key=...` (ZIP/XML)
- 재무제표: `GET https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json`
  - `corp_code`, `bsns_year`, `reprt_code`, `fs_div`
- 응답 `status`:
  - `000`: 성공
  - `013`: 데이터 없음 → `collection_state.status='no_data'`
  - `020`: 요청 제한 초과 → 즉시 중단, 당일 재시도 금지
  - 그 외: 오류 기록 후 제한 재시도

### 4.2 PIT 규칙
1. `available_date`는 **접수일**만 사용한다. 사업연도 말일·결산일 사용 금지.
2. 정정공시는 새 `rcept_no`로 append한다. 기존 행을 UPDATE하지 않는다.
3. as-of 조회는 `rcept_dt <= as_of` + `bsns_year DESC` + `rcept_dt DESC` + `rcept_no DESC` + CFS 우선. **최신 사업연도 우선**: 새 사업연도가 공개된 뒤 늦게 접수된 과거 사업연도 정정이 최신 사업연도를 덮어쓰지 않는다. (2026-11-30 최종 리뷰 정정 — 종전 `rcept_dt` 단독 순위는 늦은 과거 사업연도 정정이 최신본으로 선택되는 결함이 있었다.)
4. 자본잠식(`equity <= 0`)은 `CAPITAL_IMPAIRED_DEBT_RATIO` 유한값으로 저장한다.
5. 음수·비유한 부채비율은 fail-closed로 배제한다.
6. `rcept_no`가 없거나 14자리가 아니면 **기록하지 않고 오류**로 남긴다. `list.json`으로 날짜를 추정하지 않는다.
7. 공시 미확보 종목은 기존 `filter_pit_fundamentals` 계약대로 필터를 통과시킨다.

> **Phase 1 한계 (restated-only)**: `fnlttSinglAcntAll`은 `rcept_no`로 과거 버전을 지정 조회하는 API가 아니다. 2016~2023을 2026년에 수집하면 각 보고서의 **현재(정정 반영) 버전**과 그 접수일을 받는다. 따라서 "원공시 시점의 as-filed 값"은 복원하지 않는다. 값이 공개된 시점(`rcept_dt`)보다 앞서 사용되지는 않으므로 룩어헤드는 없지만, 원공시~정정 사이 구간은 관측이 비어 있을 수 있다. as-filed 원본 복원은 `list.json` + `document.xml`/`fnlttXbrl` 기반의 별도 Phase로 미룬다. 이 한계는 export manifest에 `"revision_mode": "restated_only"`로 명시한다.

### 4.3 정정 판정 순서
```text
1. payload에서 rcept_no, rcept_dt 추출·검증
2. 동일 (rcept_no, fs_div) 존재?
   - 예: metric만 idempotent upsert, 종료
   - 아니오: 계속
3. 정정 판정 기준 조회
   - filing_event에 동일 (corp_code, bsns_year, reprt_code) 체인이 있으면 그 직전 event 사용
   - 없으면 동일 (corp_code, bsns_year, reprt_code, fs_div)에서 관측된 최신 filing 사용
   - 없음: is_correction=false, supersedes_filing_id=null
   - 있음: is_correction=true, supersedes_filing_id=직전 filing_id (없으면 null)
4. filing + metric을 한 트랜잭션으로 insert
5. collection_state upsert(stock_code, success, last_rcept_no)
```


### 4.4 쿼터·재개
- 일일 한도: 기본 **18,000회** (`DART_MAX_REQUESTS_PER_DAY`, OpenDART 020 안내의 “일반적으로 20,000건 이상”에서 안전 마진). 공식 문구는 키별 설정에 따라 달라질 수 있음을 명시한다.
- 요청 전 `dart.api_call_log`를 원자적으로 증가시키고, 한도 초과 시 HTTP 호출 없이 종료 코드 `3`.
- `collection_state` 기준으로 `success`는 건너뛴다. `--refresh` 시 재수집.
- `no_data`는 기본 건너뛴다. 새 정정공시 가능성이 있으므로 `--refresh-no-data`로 재확인 가능.
- **전역 속도 제한**: `AsyncRateLimiter` 기본 **1 req/s** + 0~0.3s 지터. 모든 worker가 하나의 limiter를 공유한다. `--requests-per-second`, `--jitter-max`로 조정.
- **HTTP 429(분당 요청 초과)**: 재시도하지 않는다. `Retry-After`가 있으면 그 초, 없으면 **1,800초** 쿨다운 후 중단하고 종료 코드 `3`. 쿨다운 종료 시각은 `dart.schema_meta.api_cooldown_until`에 저장해 다음 실행이 즉시 재시도하지 않게 한다.
- 동시성 기본 4. 전역 limiter가 실질 속도를 제한하므로 동시성은 지연이 아니라 파이프라인 깊이만 결정한다.
- 예상 호출: financial 24,728회 + census 3,091회(페이지네이션 포함 3,000~6,000회) ≈ **28,000~31,000회** → 2일. CFS 실패 시 OFS 폴백이 발생하면 최대 2배까지 증가할 수 있다.

### 4.5 유니버스와 `corp_code` 결측
- 수집 대상은 `--codes-file` 또는 `--codes-from-cache`로 받은 **2016-01-01~2023-12-31 가격 캐시에 존재하는 종목의 합집합**이다. 현재 상장 목록만 사용하지 않는다(상폐 종목 누락 방지).
- `corpCode.xml` 매핑에 없는 종목은 `collection_state(status='no_corp_code', corp_code=NULL)`로 기록하고 수집 커버리지 분모에 포함한다.
- 이 경우 `dart.filing`을 만들지 않는다. `filter_pit_fundamentals`는 공시 미확보로 통과시킨다.

### 4.6 CFS/OFS 폴백
1. `fs_div=CFS` 요청
2. `status=013` 또는 유효 행 없음 → `fs_div=OFS` 요청
3. 둘 다 없음 → `no_data`
4. 선택된 `fs_div`를 filing에 기록

### 4.7 정정 Census (`list.json`)
- 목적: 원공시·정정공시 **목록**만 확보해 정정 비율과 시점을 측정하고, `is_correction`/`supersedes` 체인을 정확히 채운다. 공시 본문은 가져오지 않는다.
- 호출: 기업당 1회 + 페이지네이션
  - `GET https://opendart.fss.or.kr/api/list.json`
  - `corp_code`, `bgn_de=20150101`, `end_de=20231231`, `pblntf_ty=A`(정기공시), `page_no`, `page_count=100`
- 저장: `dart.filing_event`에 `rcept_no` 기준 idempotent upsert
  - `rcept_no`, `rcept_dt`, `report_nm`, `corp_code`, `stock_code`, `bsns_year`, `reprt_code`
- 정정 판정:
  - 동일 `(corp_code, bsns_year, reprt_code)`에서 `rcept_dt`·`rcept_no` 순으로 직전 event가 있으면 `is_correction=true`
  - `report_nm`에 "정정"이 포함되면 보조 신호로 사용
  - `supersedes_rcept_no` = 직전 event의 `rcept_no`
- `filing_event`는 존재하지만 `dart.filing`/`dart.pit_metric`이 없는 상태를 허용한다(아직 재무를 수집하지 않은 정정 등).
- `census_state`로 기업별 완료·재개를 관리한다. `list.json`이 빈 결과면 `no_data`.
- 비용: 약 **3,091회 + 페이지네이션** → 금융 수집과 합쳐도 2~3일 쿼터.
- 산출: 정정 비율, 기업-연도별 정정 횟수, 정정 접수일 분포. 이 수치가 낮으면 as-filed 원문 복원을 생략한다.

---

## 5. CLI

### 5.1 수집

```bash
python scripts/collect_dart_pit.py \
  --codes-from-cache data/shared_cache/krx_stocks_v3 \
  --start-year 2015 --end-year 2023 \
  --report-codes 11011 \
  --stage all \
  --db-url "$DART_DB_URL" \
  --max-requests-per-day 18000 \
  --concurrency 4
```

- `--stage census`를 먼저 실행해 `filing_event`를 채운 뒤 `--stage financial`을 실행해도 된다.
- `--stage all`은 census → financial 순서로 실행한다.

| 인자 | 기본값 | 설명 |
|------|--------|------|
| `--codes-file` | `--codes-from-cache`와 택1 | 6자리 종목코드 JSON 배열 |
| `--codes-from-cache` | `--codes-file`과 택1 | pkl 캐시 디렉터리의 파일명(종목코드)을 사용 |
| `--stage` | `all` | `census`(list.json), `financial`(fnltt), `all` |
| `--start-year` / `--end-year` | 2015 / 2023 | 사업연도 범위. Census 조회는 `end-year+1`까지 포함. **OpenDART 재무정보는 2015년 이후만 제공**하므로 2014년 이전은 조회되지 않는다. 2016-01~2016-03은 FY2015 보고서 공시 전이라 공백이 불가피하다 |
| `--report-codes` | `11011` | 콤마 구분. 분기 확장 시 `11011,11012,11013,11014` |
| `--db-url` | `DART_DB_URL` → `DB_URL` | 대상 DB |
| `--max-requests-per-day` | 18000 | 일일 쿼터 |
| `--requests-per-second` | 1.0 | 전역 요청 속도 상한 |
| `--jitter-max` | 0.3 | 호출 간 무작위 지터 최대 초 |
| `--rate-limit-cooldown` | 1800 | HTTP 429 이후 재개 대기 초 |
| `--concurrency` | 4 | 동시 요청 수 |
| `--limit` | 없음 | smoke용 최대 종목 수 (census·financial 공통) |
| `--refresh` | false | `success`도 재수집 |
| `--refresh-no-data` | false | `no_data` 재확인 |
| `--plan` | false | HTTP 없이 예상 호출 수만 출력 |
| `--dry-run` | false | HTTP 호출하되 DB 쓰기 없음 |

수집 CLI는 export를 수행하지 않는다. as-of가 암묵적으로 정해지는 사고를 막기 위해 export는 별도 명령으로 분리한다.

종료 코드:
- `0`: 정상 완료
- `2`: 일부 오류(요약에 기록)
- `3`: 일일 쿼터 도달 또는 HTTP 429 쿨다운, 재개 가능 시각 이후 실행
- `4`: 설정 오류(키·DB·입력)

### 5.2 Export

```bash
python scripts/export_dart_pit.py \
  --as-of 2023-12-31 \
  --codes-file data/shared_cache/krx_stocks_v3_codes.json \
  --out data/shared_cache/pit/dart_pit_2023-12-31.json \
  --manifest data/shared_cache/pit/dart_pit_2023-12-31.manifest.json
```

- `--as-of` **필수**. 기본값 없음.
- **export 입도는 전체 이력**이다. `rcept_dt <= as_of`인 모든 filing을 내보낸다. 최신 1건만 내보내면 `filter_pit_fundamentals`/`panel_pit_quality`가 2016년 봉에 2023년 재무를 적용하는 룩어헤드가 발생한다.
- 동일 `(code, available_date)`에 CFS/OFS 또는 같은 날 복수 filing이 있으면 **CFS 우선, 그다음 `rcept_no` 내림차순**으로 1건만 남긴다. 기존 로더가 날짜만 비교하므로 날짜 중복을 export 단계에서 제거한다.
- **최신 사업연도 우선**: 종목별 공시일 오름차순으로 훑으며, 이미 내보낸 최신 `(bsns_year, reprt_code)`보다 과거인 행은 제외한다(연간 보고서 Phase 1에서는 `bsns_year`가 실질 기준). 새 사업연도가 공개된 뒤 도착한 과거 사업연도 정정이 최신값으로 선택되는 것을 막는다.
- 정렬: `(code, available_date, bsns_year 내림차순, CFS 우선, rcept_no 내림차순)`. 같은 공시일에 여러 사업연도가 섞이면 최신 사업연도를 먼저 남긴다.
- JSON은 기존 `load_pit_records`가 읽는 **리스트** 형식이다.
- 각 레코드에 `code`, `available_date`, `operating_income`, `debt_ratio`를 포함하고, 추가로 `rcept_no`, `bsns_year`, `reprt_code`, `fs_div`, `is_correction`을 포함한다. 기존 로더는 추가 필드를 무시한다.
- manifest:
```json
{
  "schema_version": "1",
  "revision_mode": "restated_only",
  "as_of": "2023-12-31",
  "generated_at": "2026-11-30T18:00:00+09:00",
  "record_count": 12345,
  "code_count": 3000,
  "sha256": "....",
  "source": "dart"
}
```

### 5.3 읽기 API

```python
async def load_pit_fundamentals(
    codes: Sequence[str],
    as_of: date,
    *,
    db_url: str | None = None,
) -> list[PitFundamentalRecord]:
    ...
```

- `as_of` 필수.
- 반환은 기존 `PitFundamentalRecord`와 동일한 4필드.
- 내부 SQL은 윈도우 함수 기반으로 SQLite 테스트 호환.

---

## 6. 이관·승격 경로

### 6.1 Phase 1 (현재)
- 로컬 Postgres의 `dart` 스키마에 수집.
- JSON export로 기존 백테스트에 공급.
- MCP 없음.

### 6.2 Phase 2 트리거
- 두 번째 프로젝트가 같은 DART PIT를 실제로 필요로 함
- 또는 프로젝트 간 PIT 불일치/중복 수집 문제가 발생

### 6.3 승격 절차 (재수집 0)
1. `pg_dump -Fc --schema=dart <local> > dart.dump`
2. 공유 DB에 `pg_restore`
3. `DART_DB_URL`을 공유 DB로 변경
4. read-only 뷰 + `dart-cache` MCP 추가
5. 프로젝트별 read-only 토큰·쿼터 추가
6. 로컬 DB는 폴백으로 유지

- 스키마가 동일하므로 collector 코드 변경 없음.
- JSON만 보관한 경우 `scripts/import_dart_pit.py`로 `rcept_no` 기준 idempotent import.

### 6.4 as-filed 원문 복원 결정 게이트
- Phase 1 Census 결과로 **정정 비율·정정 시점 분포**를 먼저 본다.
- 아래 조건을 모두 만족할 때만 as-filed 원문 복원을 Phase 1.5로 승인한다.
  1. `pit_quality`가 Stage 1 게이트를 통과하거나, 통과에 근접해 추가 검증 가치가 있음
  2. 정정이 발생한 기업-연도가 유니버스에서 무시할 수 없는 비중을 차지함
  3. restated-only 대비 결측 편향이 팩터 결과를 materially 바꿀 가능성이 확인됨
- Phase 1.5는 **정정된 기업-연도만** `document.xml`/`fnlttXbrl`로 원문을 가져온다. 정정이 없는 기업-연도는 현재 값이 곧 as-filed이므로 추가 수집하지 않는다.
- 원문 파싱·정규화·대사 테스트 비용이 발생하므로, `pit_quality`가 유망하지 않으면 수행하지 않는다.

---

## 7. 오류·관측·보안

- 로깅: `logging.getLogger("autoresearchstock.dart")`. 요청 URL에서 `crtfc_key` 제거.
- CLI 요약(JSON): `requested`, `success`, `no_data`, `errors`, `records`, `quota_used`, `elapsed`.
- `DART_API_KEY`는 환경변수에서만 읽고, 없으면 종료 코드 `4`.
- `source_url`·로그·manifest에 키를 남기지 않는다.
- DB URL도 로그에 남기지 않는다.
- HTTP 재시도: 429/5xx/타임아웃에 지수 백오프 3회. `020`은 재시도하지 않는다.

---

## 8. 테스트 전략 (TDD)

### 8.1 오프라인 단위 테스트
- 파서: 정상, `status=013`, CFS→OFS 폴백, 자본잠식, 음수 부채비율, 콤마/괄호/△, `rcept_no` 누락·길이 오류
- 정정: 최초 filing, 정정 append, `supersedes_filing_id` 체인, 동일 `(rcept_no, fs_div)` idempotent
- Census: `list.json` 페이지네이션, `filing_event` idempotent upsert, `report_nm` "정정" 보조 판정, `supersedes_rcept_no` 체인, 빈 결과 `no_data`
- Census→financial 연계: event 체인이 있으면 `is_correction`/`supersedes`가 event 기준으로 설정됨
- CFS/OFS: 같은 `rcept_no`의 두 변형이 충돌 없이 저장되고 CFS가 우선 선택됨
- as-of: `rcept_dt > as_of` 제외, 정정 전후 값 분리, **전체 이력 export가 2016년 봉에 2023년 값을 적용하지 않음**
- export 중복: 동일 `(code, available_date)` 1건으로 축약, CFS 우선, 정렬 결정성
- `corp_code` 결측: `no_corp_code` 기록, filing 미생성, 커버리지 분모 포함
- 쿼터: 18,000 도달 시 HTTP 미호출·종료 코드 3
- 저장소: SQLite(`schema=None`)에서 insert/upsert/조회, `collection_state` 재개
- export: JSON이 `load_pit_records`로 파싱됨, manifest 해시·`revision_mode` 안정성
- 보안: 로그·JSON·manifest에 `DART_API_KEY` 미포함

### 8.2 통합 테스트
- `DART_TEST_DB_URL`이 있을 때만 Postgres `dart` 스키마 마이그레이션·뷰·윈도우 쿼리 검증 (`@pytest.mark.integration`, 의도적 skip)
- 실제 API smoke는 키 보유 후 수동 1회, `--limit 5`

### 8.3 회귀
- 기존 `tests/` 전체 통과, `trading_engine/tests` 230 passed 유지
- 기존 `--pit-file` 소비 코드 변경 0
- S-003·금지 파일 diff 0

---

## 9. 구현 범위 (후속 `writing-plans` 대상)

| 파일 | 내용 |
|------|------|
| `src/dart/__init__.py` | 패키지 |
| `src/dart/schema.py` | `MetaData(schema="dart")` 테이블 정의, 테스트용 schema-less 복제 |
| `src/dart/store.py` | upsert, 정정 판정, collection_state, 쿼터, as-of 조회 |
| `src/dart/query.py` | `load_pit_fundamentals(codes, as_of)` 읽기 API |
| `src/dart/collector.py` | OpenDART HTTP, 파싱 어댑터, financial 오케스트레이션 |
| `src/dart/census.py` | `list.json` 정정 Census, `filing_event` upsert |
| `src/dart/export.py` | JSON·manifest export |
| `scripts/collect_dart_pit.py` | 수집 CLI |
| `scripts/export_dart_pit.py` | as-of 전체 이력 export CLI |
| `scripts/import_dart_pit.py` | (선택) JSON → DB idempotent import, Phase 2 이관용 |
| `alembic/versions/0002_dart_pit_tables.py` | `dart` 스키마·테이블·뷰 |
| `tests/test_dart_*.py` | 단위·통합 테스트 |
| `docs/` | DEVLOG, 필요 시 운영 문서 |

재사용:
- `src/collector/dart_pit.py`의 `parse_fnltt_rows`, `parse_corp_code_xml`, `CAPITAL_IMPAIRED_DEBT_RATIO`
- `src/collector/investor_flow.py`의 `PitFundamentalRecord`
- `scripts/run_edge_discovery.py`의 `load_pit_records`

변경하지 않음:
- `src/database/models.py`의 `Fundamental`
- `src/collector/fundamental.py`
- `src/collector/price.py`, `ohlcv` DB
- 기존 러너·팩터 코드

---

## 10. 범위 밖 (Non-goals)
- 공시 본문 원문의 영구 저장·FTS·검색·요약
- as-filed 원문 복원 (Phase 1.5, Census 결과 후 별도 승인)
- MCP 서버, 멀티테넌시, 프로젝트별 권한·쿼터
- KIS 수급, 뉴스, 시가총액 PIT
- 분기 보고서 수집 (Phase 1)
- 기존 2026-11 IS 기준선 재실행·덮어쓰기
- `Fundamental` 테이블 삭제·마이그레이션
- 파라미터 튜닝

---

## 11. 리스크와 검증

| 리스크 | 대응 |
|--------|------|
| `rcept_no[:8]`가 접수일이 아닐 가능성 | 실제 응답 샘플 3건으로 검증, 아니면 `list.json` fallback을 별도 승인 후 추가 |
| DART가 정정 최신본을 반환하는지 불확실 | 정정 사례 샘플로 `rcept_no`·`rcept_dt` 확인 |
| Phase 1 restated-only로 원공시~정정 사이 관측 공백 | manifest `revision_mode`에 명시, as-filed 복원은 별도 Phase 승인 |
| `rcept_no`가 CFS/OFS에서 동일 | `(rcept_no, fs_div)` 복합 유일 키로 저장, 뷰에서 CFS 우선 |
| `corp_code` 미매핑 상폐 종목 | `no_corp_code`로 기록, 커버리지 분모 포함 |
| CFS/OFS 혼합 | `fs_div` 저장 + CFS 우선 정렬 |
| 일일 쿼터 | 18,000 상한, `collection_state` 재개 |
| DB 장애 | JSON export를 백업으로 유지 |
| 스키마 결합 | `dart` 스키마 격리, `schema_version` 기록 |
| 정정 누락 | `--refresh`/`--refresh-no-data`로 재확인 |
| Census 페이지네이션 누락 | `total_page` 검증, `census_state.pages_fetched` 기록 |

### 승인 기준
- [ ] 사용자 설계 승인
- [ ] `writing-plans`에서 구현 계획 작성
- [ ] 오프라인 테스트 통과
- [ ] 실제 API smoke 1회 (`--limit 5`) 후 전체 수집 승인
- [ ] `--stage census` 완료, 기업-연도별 정정 비율·시점 리포트 생성
- [ ] 정정 비율을 근거로 as-filed 원문 복원 필요/불필요 판단 기록
- [ ] export JSON이 **전체 이력**으로 생성되고 `run_hybrid_v3.py --pit-file`에서 로드됨
- [ ] 동일 `(code, available_date)` 중복이 없고 CFS가 우선 선택됨
- [ ] `pit_quality:skipped_no_data`가 사라지는지 확인
- [ ] IS 재실행은 별도 승인 후 1회, 기존 기준선 보존
