# MarketData Postgres 단일화 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 전 프로젝트가 공유하는 단일 Postgres 시장데이터 DB(`marketdata`)와 일일 업데이터를 구축하고, AutoResearchStock을 첫 번째 소비자로 연결한다.

**Architecture:** 신규 `MarketData` 디렉터리에 독립 compose 스택(Postgres 17 + updater) + Alembic 스키마 + pykrx 업데이터 + 읽기 계약(뷰·쿼리 헬퍼·온보딩 문서). 쓰기는 업데이터 1곳만, 나머지 프로젝트는 읽기 전용 역할로 접속. 조정주가는 원주가 + `corp_actions` 테이블로 분리하고 수정주가는 파생으로 계산한다.

**Tech Stack:** Python>=3.13, PostgreSQL 17 (Docker Compose), SQLAlchemy 2.0, Alembic, pykrx, pytest/pytest-cov, ruff(line-length 100), mypy strict.

**Spec:** 사용자 결정 (Postgres 단일화) + 본 계획이 구현하는 결정 + `AGENT_GUIDELINES.md` §3 (Feature flag·마이그레이션·3단계 통합)

## Global Constraints

- Python requires-python >=3.13 유지.
- ruff line-length 100, target py313, mypy strict 통과.
- pytest 단일 파일 실행은 반드시 `--no-cov -p no:cacheprovider -o addopts=""` (전체 스위트 실행 시 제외).
- DB 스키마 변경 = Alembic 마이그레이션 필수 (신규 리포지토리에도 동일 적용).
- 시크릿(DB 패스워드·pykrx 자격증명)은 `.env`로만 주입, 코드·로그·커밋에 노출 금지 (P0-3, P0-A).
- 코드 주석 한국어 (P0-7). 기존 테스트 삭제·skip 금지. 버그수정·리팩터 동시 금지.
- 호스트 포트는 기존 스택(AutoResearchStock `DB_HOST_PORT=5432` 등)과 충돌 금지 — 구현자가 `docker ps`와 각 프로젝트 compose로 확인 후 `.env.example`에 기록한다.

## Review Focus

- 시크릿 유출: 접속 문자열·패스워드가 로그·에러 메시지에 찍히면 안 된다. Task 1 테스트가 마스킹을 핀.
- 쓰기/읽기 역할 분리: 소비자 키로 쓰기가 가능하면 단일화 의미가 깨진다. Task 1 테스트가 권한 분리를 핀.
- 조정주가 분기: 원주가와 수정주가를 혼용 조회하면 백테스트가 조용히 틀린다. Task 2·4 테스트가 조정 정책을 핀.
- 백필 중복 적재: 재실행 시 중복 행·이중 집계가 없어야 한다. Task 3 테스트가 멱등성을 핀.
- 단일 장애점: DB 다운 시 전 프로젝트 수집이 멈춘다. Task 5 문서에 장애·복구 절차가 없으면 인수 불가이므로 문서 자체가 산출물이다.

---

### Task 1: MarketData 리포 scaffold + 스키마 + 역할 분리

**Files:**
- Create: `D:\Agent Project\MarketData\docker-compose.yml`
- Create: `D:\Agent Project\MarketData\alembic.ini` + `alembic/versions/0001_init.py`
- Create: `D:\Agent Project\MarketData\src\marketdata\models.py`
- Create: `D:\Agent Project\MarketData\.env.example`
- Create: `D:\Agent Project\MarketData\docs\decisions\ADR-001.md`
- Test: `D:\Agent Project\MarketData\tests\test_roles_and_schema.py`

**Interfaces:**
- Consumes: 없음 (신규 루트)
- Produces: `marketdata` DB + 테이블 `bars_1d(market, code, date, open, high, low, close, volume, source)` PK `(market, code, date)` + `corp_actions(code, ex_date, kind, ratio)` + `universe_history(code, market, listed_date, delisted_date)` + `ingest_runs(run_id, started_at, finished_at, market, symbols_ok, symbols_fail, missing)` + 역할 `market_writer` (읽기·쓰기) / `market_reader` (읽기 전용). DSN 형식: `postgresql+psycopg://...` (asyncpg 아님 — 업데이터 동기 배치용).

- [ ] **Step 1: Write the failing test**

```python
def test_reader_cannot_write(pg_reader_conn):
    with pytest.raises(Exception):
        pg_reader_conn.execute("INSERT INTO bars_1d VALUES ('KOSPI','000000','2020-01-01',1,1,1,1,1,'t')")

def test_schema_has_adjustment_table(pg_admin_conn):
    assert table_exists(pg_admin_conn, "corp_actions")
    assert table_exists(pg_admin_conn, "universe_history")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_roles_and_schema.py -q --no-cov -p no:cacheprovider -o addopts=""` (in `D:\Agent Project\MarketData`)
Expected: FAIL (DB·테이블·역할 없음)

- [ ] **Step 3: Implement compose + Alembic 0001 + .env.example + ADR-001**

Postgres 17, 호스트 포트 기존 스택과 비충돌 값. `bars_1d`는 원주가만 저장 (수정주가는 저장하지 않음 — Task 2 파생 규칙). ADR-001: Postgres 단일화 결정, 호스트 선정 근거(NAS 상시 가동 vs 로컬 개발 폴백), 역할 분리, 원주가+이벤트 테이블 방침을 기록.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_roles_and_schema.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add docker-compose.yml alembic.ini alembic/versions/0001_init.py src/marketdata/models.py .env.example docs/decisions/ADR-001.md tests/test_roles_and_schema.py
git commit -m "feat: scaffold marketdata postgres with roles and core schema"
```

---

### Task 2: Updater (pykrx 수집 + 멱등 적재 + 명세)

**Files:**
- Create: `D:\Agent Project\MarketData\src\marketdata\ingest.py`
- Test: `D:\Agent Project\MarketData\tests\test_ingest.py`

**Interfaces:**
- Consumes: Task 1 스키마·역할 (`market_writer` DSN)
- Produces: `ingest_market(market, start, end, universe_fn, delay_s=1.0) -> dict{ok: int, fail: list[str], run_id: str}`, `python -m marketdata.ingest --market KOSPI --from YYYY-MM-DD --to YYYY-MM-DD` CLI. 정지 봉(`open=high=low=0`)은 적재 제외. `ingest_runs`에 매 실행 1행 기록 (커버리지·결측 목록 포함).

- [ ] **Step 1: Write the failing test**

```python
def test_ingest_skips_suspended_bars(monkeypatched_pykrx):
    out = ingest_market("KOSPI", "2024-01-01", "2024-01-10", universe_fn=lambda m: ["005930"])
    assert out["ok"] >= 0 and "005930" not in out["fail"]

def test_ingest_is_idempotent(monkeypatched_pykrx):
    ingest_market("KOSPI", "2024-01-01", "2024-01-10", universe_fn=lambda m: ["005930"])
    n1 = count_bars("KOSPI", "005930")
    ingest_market("KOSPI", "2024-01-01", "2024-01-10", universe_fn=lambda m: ["005930"])
    assert count_bars("KOSPI", "005930") == n1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_ingest.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL with "function not defined"

- [ ] **Step 3: Implement `ingest_market` in `src/marketdata/ingest.py`**

pykrx `get_market_ohlcv` 범위 조회, 실패 시 연도 분할 폴백. 종목당 재시도 3회·호출 간격 `delay_s` 기본 1.0초. upsert는 `(market, code, date)` 충돌 시 갱신. KIS 로그인 경고 print는 stdout 필터로 제거. `market_writer` 자격증명만 사용.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_ingest.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/marketdata/ingest.py tests/test_ingest.py
git commit -m "feat: add idempotent pykrx market ingest"
```

---

### Task 3: KOSPI 백필 + 커버리지 검증 (pkl 캐시 재사용)

**Files:**
- Create: `D:\Agent Project\MarketData\scripts\backfill_from_pkl.py`
- Test: `D:\Agent Project\MarketData\tests\test_backfill.py`

**Interfaces:**
- Consumes: Task 2 upsert 경로, `D:\Agent Project\AutoResearchStock\data\ohlcv_cache\*.pkl` (+ `tickers.json`)
- Produces: 백필된 `bars_1d` + `ingest_runs` 1행 (run_id=`backfill-pkl-YYYYMMDD`, 결측 목록 포함). pkl 없음·컬럼 부족 시 `ValueError`로 실패 (조용한 스킵 금지).

- [ ] **Step 1: Write the failing test**

```python
def test_backfill_rejects_bad_pkl(tmp_path):
    (tmp_path / "000000.pkl").write_bytes(b"not-a-frame")
    with pytest.raises(ValueError):
        backfill_from_pkl(str(tmp_path), ["000000"], market="KOSPI")

def test_backfill_is_idempotent(tmp_path, sample_pkl):
    backfill_from_pkl(str(tmp_path), ["AAA"], market="KOSPI")
    n1 = count_bars("KOSPI", "AAA")
    backfill_from_pkl(str(tmp_path), ["AAA"], market="KOSPI")
    assert count_bars("KOSPI", "AAA") == n1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_backfill.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL with "function not defined"

- [ ] **Step 3: Implement `scripts/backfill_from_pkl.py`**

pkl(DataFrame, 날짜 인덱스, open/high/low/close/volume) → `bars_1d` upsert, `source='pkl-backfill'`. 정지 봉(0가) 제외 규칙 Task 2와 동일. `universe_history`는 pkl 보유 종목의 최초·최종일로 잠정 기록하고, KRX 공식 상장폐지 반영은 후속 작업으로 리포트에 명시 (Task 5 문서에 기재).

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_backfill.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add scripts/backfill_from_pkl.py tests/test_backfill.py
git commit -m "feat: backfill marketdata from pkl cache"
```

---

### Task 4: 읽기 계약 + AutoResearchStock 연동 (feature flag)

**Files:**
- Create: `D:\Agent Project\MarketData\src\marketdata\read.py`
- Create: `D:\Agent Project\MarketData\docs\ONBOARDING.md`
- Modify: `D:\Agent Project\AutoResearchStock\src\core\settings.py` (flag + DSN 추가, 기본값 false/보수값)
- Modify: `D:\Agent Project\AutoResearchStock\src\collector\price.py` (flag true 시 MarketData 조회 경로 1~3개 통합 포인트, fail-closed)
- Modify: `D:\Agent Project\AutoResearchStock\.env.example` (변수명 + 주석 추가)
- Test: `D:\Agent Project\MarketData\tests\test_read.py` + `D:\Agent Project\AutoResearchStock\tests\test_marketdata_source.py`

**Interfaces:**
- Consumes: Task 1~3 테이블·데이터
- Produces: `read_daily(market, codes, start, end) -> dict[str, pd.DataFrame]` (컬럼 open/high/low/close/volume, 날짜 인덱스), `universe_at(market, day) -> list[str]` (상장폐지 포함 point-in-time). 소비자 설정: `MARKETDATA_ENABLED: bool = False`, `MARKETDATA_DSN: str = ""`.

- [ ] **Step 1: Write the failing test**

```python
def test_read_daily_shape_and_universe(sample_db):
    out = read_daily("KOSPI", ["AAA"], "2024-01-01", "2024-01-31")
    assert list(out["AAA"].columns) == ["open", "high", "low", "close", "volume"]
    assert "AAA" in universe_at("KOSPI", date(2024, 1, 15))

def test_consumer_flag_off_keeps_legacy(monkeypatch):
    monkeypatch.setenv("MARKETDATA_ENABLED", "false")
    assert get_price_source() == "pykrx"
```

- [ ] **Step 2: Run test to verify it fails**

Run (각 리포에서): `pytest tests/test_read.py -q --no-cov -p no:cacheprovider -o addopts=""` / `pytest tests/test_marketdata_source.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL with "function not defined"

- [ ] **Step 3: Implement `read.py` + 소비자 feature flag 배선**

`read_daily`·`universe_at`는 `market_reader` 역할로만 접속. 소비자 측은 flag false에서 기존 동작 100% 유지 (회귀 금지). ONBOARDING.md에 타 프로젝트 접속 절차(DSN·역할·스키마·조정주가 정책·예제)를 기록 — SwingScout·RebalanceLab·Orchestra-FI-ETF가 이 문서만으로 붙을 수 있어야 한다.

- [ ] **Step 4: Run test to verify it passes**

Run: 위 두 명령, Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/marketdata/read.py docs/ONBOARDING.md tests/test_read.py
git commit -m "feat: add reader contract and onboarding guide"
```

```bash
git add src/core/settings.py src/collector/price.py .env.example tests/test_marketdata_source.py
git commit -m "feat: add marketdata source behind feature flag"
```

---

### Task 5: 운영 문서 (호스트·백업·장애·타 프로젝트 이전 계획)

**Files:**
- Create: `D:\Agent Project\MarketData\docs\RUNBOOK.md`
- Create: `D:\Agent Project\MarketData\docs\plans\NEXT-PROJECTS.md` (후속 이전 계획, 구현 아님)
- Test: 없음 (문서). 대신 `scripts/check_env.py` 수준의 필수 변수 검증이 있으면 통과, 없으면 `.env.example` 정합성 수동 점검으로 대체하고 ledger에 기록.

**Interfaces:**
- Consumes: Task 1~4 산출물
- Produces: RUNBOOK (일일 업데이터 스케줄·호스트·자격증명 교체 절차·DB 백업/복구·장애 시 수동 수집 폴백·모니터링 지표), NEXT-PROJECTS (SwingScout SQLite → MarketData, RebalanceLab `market.bars` → MarketData, Orchestra-FI-ETF DuckDB → MarketData 이전 순서·판정 기준·회귀 테스트 목록).

- [ ] **Step 1: Write the doc skeleton with acceptance checklist**

RUNBOOK에 점검 항목을 체크리스트로 먼저 작성 (호스트 주소·포트·백업 주기·복구 RTO·장애 연락망이 빈칸이면 미완성).

- [ ] **Step 2: Verify checklist against Task 1-4 outputs**

구현 산출물과 대조해 빈칸을 채움. 채울 수 없는 항목은 `TODO(책임자·기한)`으로 명시하고 넘어가지 않음.

- [ ] **Step 3: Commit**

```bash
git add docs/RUNBOOK.md docs/plans/NEXT-PROJECTS.md
git commit -m "docs: add marketdata runbook and migration plan"
```
