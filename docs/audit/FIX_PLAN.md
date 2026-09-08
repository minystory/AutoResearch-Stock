# 수정 계획서 — 프로젝트 진단 보고서 후속

**작성일**: 2026-09-03 · **근거**: `docs/audit/PROJECT_HEALTH_REPORT.md`
**범위**: 진단 보고서 P0·P1 + 구조 과제 R1/R3/R4/R5 (+ CORS). P3는 범위 외.
**최상위 제약**:
- S-003 전략 조건 동결 — 전략 엔진 수치 로직 변경 금지 (어노테이션·예외·로그 수준의 수정만 허용).
- 커밋은 지시 있을 때만. NAS 재배포 불필요 (대상 파일 중 운영 컨테이너 실행분 없음).
- 각 Phase는 독립 검증 게이트 통과 후 다음 진행. 실패 시 해당 파일만 `git checkout` 롤백.

---

## Phase 0 — 베이스라인 확정 (S, 10분)

1. `git status --short` 스냅샷 저장 (현재 미커밋 표면과 수정분 분리 목적).
2. 전체 스위트 베이스라인 기록:
   - `pytest tests` → 3 fail / 244 pass (기지의 실패 3건과 일치 확인)
   - `pytest trading_engine/tests` → 143 pass
   - `ruff check` 전체 → 1325건, `mypy` → 53건 (숫자 일치 확인)
3. Gate: 베이스라인 숫자가 보고서와 일치. 불일치 시 원인 파악 후 진행.

## Phase 1 — P0 테스트 실패 3건 (S, 30분)

### 1a. 계좌 하드코딩 드리프트
- 파일: `tests/test_broker_factory.py:15`, `scripts/verify_kis.py:30`
- 수정:
  - 테스트: `assert broker._account == "50189648-01"` 삭제 → `assert broker.is_paper is True`만 유지 (private 멤버·특정 계좌 의존 제거).
  - `verify_kis.py:30`: 기본값 `"50189648-01"` → `.env` 현행 계좌로 갱신 또는 기본값 제거(미설정 시 에러).
- Gate: `pytest tests/test_broker_factory.py` 전 pass.

### 1b. pykrx-mock 셀프 삭제 (2건, 동일 원인)
- 파일: `tests/test_collector_universe.py:54-57`, `:177-180`
- 원인 확정: `patch.dict(sys.modules, {"pykrx": None})` 직후 del 루프의 `if "pykrx" in mod`가 센티널 `"pykrx"` 키 자체를 삭제 → 실제 import 성공 → raise 안 됨 + 실제 KRX 로그인 부작용.
- 수정 (2곳 동일):
```python
for mod in [m for m in sys.modules if m.startswith("pykrx.")]:
    del sys.modules[mod]
```
(`startswith("pykrx.")` — 정확히 `"pykrx"` 센티널은 보존)
- Gate: `pytest tests/test_collector_universe.py` 전 pass + 출력에 KRX 로그인 없음 (격리 확인).

## Phase 2 — F821 크래시 확정 1건 (XS, 10분)

- 파일: `trading_engine/scripts/s_001_1.py:50,68`
- 원인 확정: `simulate(df, dd_min, dd_max)`에서 `"pullback": dd` — `dd` 미정의. 소비처 없음(읽는 코드 0건)이므로 의도=호출 시 depth band 기록.
- 수정 (2곳): `"pullback": dd` → `"pullback": (dd_min, dd_max)`.
- Gate: `ruff check --select F821` 해당 파일 clean + `py_compile` 통과. (실험 스크립트라 실행 테스트 불필요.)

## Phase 3 — mypy 실질 7건 (M, 1시간)

순서대로 (연쇄 해소 우선):
1. `trading_engine/.../backtest/engine.py:100-101` — `get_bar: callable` → `Callable` (typing import). ※ 시그니처 어노테이션만, 런타임 무변경. 덩달아 `[misc]` 3건 해소 예상.
2. `risk_models.PortfolioSnapshot` export 2건 — `from ... import {name} as {name}` 재수출 또는 `__all__` 추가 (S-003 무관, import 문법만).
3. `portfolio_manager.py:123` — `Decimal | Literal[0]` 반환을 `Decimal`로 정규화 (0 리터럴 → `Decimal("0")`).
4. `src/research/agent.py:107` — `"object" has no attribute "complete"` 원인 분기 수정.
5. `signal/entry_signal.py`, `exit_signal.py` — `bool` 반환 함수 4곳 `Any` 반환 제거 (명시적 `bool(...)` 캐스팅).
6. `src/research/tools/execute_python.py:70` — 불필요 `type: ignore` 삭제.
7. `src/executor/idempotency.py` — 무타입 def 어노테이션 추가.
- Gate: `mypy` 53건 → `dict` 타입인자 벌크(~30건)만 잔류. `dict` 벌크는 별도 Phase로 분리하지 않고 파일 건드릴 때 함께 수정 금지 (P0-5: 수정+리팩토링 분리 — 이번 Phase는 위 7건만).

## Phase 4 — 구조 과제 (각 독립, M 합계 2시간, 병렬 가능)

### 4a. R1 이중 트리 경계 문서 (코드 변경 0)
- `docs/`에 1페이지: `src/`(FastAPI 서비스+레거시 엔진) vs `trading_engine/src/`(현행 퀀트 엔진) 경계 + "신규 코드는 trading_engine 쪽" 규칙. README의 `libs/`·`services/` 허위 기술도 함께 정정.
- Gate: 문서 존재. 코드 무변경.

### 4b. R3 실험 스크립트 아카이브
- `git mv trading_engine/scripts/s_*.py trading_engine/scripts/archive/` (12개) + ruff exclude에 `archive/` 추가.
- Gate: `pytest trading_engine/tests` 143 pass 유지 (실험 스크립트는 테스트 참조 없음 — 사전 grep 확인 포함).

### 4c. R4 커버리지 설정 분리
- 루트 `addopts`의 `--cov=src`가 엔진 테스트 실행을 오염 (TOTAL 0% 소음). `trading_engine` 실행용 `--cov=trading_engine/src` 분리 (tox/프로파일 또는 문서화된 실행 명령 2종).
- Gate: 양쪽 실행 모두 커버리지 소음 없이 종료 코드 정상.

### 4d. R5 ruff 설정 통일 + 신규 지적 트리아지
- `trading_engine/pyproject`의 lint 섹션 부재 → 루트 설정을 단일 원장으로 (상속 또는 명시 통일).
- 주의: 통일 시 엔진 코드에 PL/SIM 등 신규 지적 발생 예상 → `ruff check --fix` 안전분 적용 후 잔량은 목록화하여 별도 판단 (이번 Phase에서 무리한 전수 수정 금지).
- Gate: 양쪽 설정 일치 + 신규 지적 목록 산출.

### 4e. main.py CORS 환경화 (운영 게이트)
- `allow_origins=["*"]` → env 기반 목록 (기본 localhost). **선행 확인**: `test_main.py::test_config_endpoint` 기대값과 충돌 여부 — 충돌 시 테스트도 함께 갱신.
- Gate: `pytest tests/test_main.py` pass + production TODO 해소.

## Phase 5 — 범위 외 (P3, 지시 시에만)

- print 정책 분리, 매직넘버 상수화, 템플릿 잔재 정리, `dict` 타입인자 벌크. 별도 작업으로 분리 (P0-5 준수).

---

## 검증 매트릭스 (Phase 종료 시점별)

| Phase | ruff | mypy | pytest root | pytest engine |
|-------|------|------|-------------|---------------|
| 0 | 1325 기록 | 53 기록 | 3F/244P 기록 | 143P 기록 |
| 1 | — | — | **0F** 목표 | 143P 유지 |
| 2 | F821 0건 | — | 유지 | 유지 |
| 3 | 유지 | ~20 잔류 | 유지 | 유지 |
| 4 | 신규 목록만 | 유지 | 유지 | 143P 유지 |

## 롤백

- 전 Phase 로컬 변경만, NAS·운영 영향 없음. 실패 시 `git checkout -- <file>` 파일 단위 복구.
- S-003 전략 파일(`strategy/baseline.py`, `paper_trade.py` 신호 조건부)은 전 Phase에서 열람만, 수정 금지.

## 예상 공수

P0 30분 · F821 10분 · mypy 1시간 · 구조 2시간 = **약 3.5시간** (P3 제외).

---

## 실행 결과 (2026-09-03, 승인 후 전 Phase 완료)

| Phase | 결과 |
|-------|------|
| 0 | 베이스라인 기록: root 3F/244P/1S, engine 143P, ruff 1325, mypy 53 |
| 1 | P0 3건 수정 → root 해당 파일 9 pass. `verify_kis` 기본 계좌 하드코딩 제거 |
| 2 | F821 2곳 `(dd_min, dd_max)` 수정 → ruff F821 clean, py_compile 통과 |
| 3 | mypy 7건 전부 해소 → **53→37**. 덤으로 F401×2·F841 1건 정리 |
| 4a | `docs/audit/SOURCE_TREE_BOUNDARY.md` 작성 + README 허위 기술 지적 |
| 4b | `s_*.py` 12개 `scripts/archive/` 이동 (참조 0건 확인) |
| 4c | AGENTS.md 엔진 테스트 명령 추가 (`-o addopts=""`), 커버리지 소음 제거 검증 |
| 4d | ruff 설정 통일 → 신규 지적 목록 산출 (전수 수정은 범위 외로 보류) |
| 4e | CORS 환경화 + production 와일드카드 fail-fast. **중간에 모듈 레벨 `settings` 미정의로 8건 파손 → 즉시 복구** (`_settings = get_settings()` + field count 29→30) |

최종: **root 247P/0F/1S · engine 143P · mypy 37 · ruff 2106**(통일 후 신규 가시화분 포함, 트리아지 목록으로 보류).
NAS 재배포 없음 (운영 실행 파일 변경 없음). 커밋은 미실행 — 지시 대기.
