# 프로젝트 진단 보고서 — 오류 및 리팩토링 조사

**작성일**: 2026-09-03 · **대상**: AutoResearchStock 전체 (root `src/` + `trading_engine/`)
**방법**: ruff 전수(1325건) · mypy 전수(53건) · pytest 양쪽 트리(391건) · 안티패턴 grep · 구조 대조
**총평**: 라이브러리 코드는 양호. 실패 테스트 3건 + 실험 스크립트 잔재 + 이중 구조가 핵심 과제.

---

## 0. 한눈 요약

| 영역 | 결과 | 판정 |
|------|------|:---:|
| 루트 테스트 (`tests/`) | 244 pass / **3 fail** / 1 skip | 🔴 수정 필요 |
| 엔진 테스트 (`trading_engine/tests/`) | 143 pass | ✅ |
| ruff (전체 1325건/86파일) | 실질 결함 ~10건, 나머지는 노이즈·기계 수정 가능 | 🟡 선별 수정 |
| mypy (53건/22파일) | 실질 결함 ~7건, 나머지는 `dict` 타입인자 벌크 | 🟡 선별 수정 |
| bare `except` | 0건 (P0-2 준수) | ✅ |
| 하드코딩 시크릿 | 0건 (전부 env 경유) | ✅ |
| 인코딩 | 전 파일 UTF-8 정상 | ✅ |
| 파일 규모 | 최대 632줄, 1000줄+ 파일 없음 | ✅ |

---

## 1. 실제 오류 — 테스트 실패 3건 (P0)

### 1-1. `tests/test_broker_factory.py::test_factory_does_not_call_api` — 계정 하드코딩 드리프트
```python
assert broker._account == "50189648-01"   # 기대(구 계좌)
# 실제: '50203478'  (.env의 KIS_ACCOUNT_NUMBER)
```
- 원인: 테스트가 **private 멤버 + 특정 계좌번호**를 하드코딩. `.env` 계좌가 바뀌니 깨짐.
- 수정: 계좌번호 assertion 삭제 → `assert broker.is_paper is True`만 유지, 또는 기대값을 `os.getenv("KIS_ACCOUNT_NUMBER")`에서 읽기.
- 관련: `scripts/verify_kis.py:30`의 기본값 `"50189648-01"`도 구 계좌 — 함께 갱신 필요.

### 1-2, 1-3. `tests/test_collector_universe.py` pykrx-missing 테스트 2건 — 환경 가정 깨짐
- `test_ensure_pykrx_raises_when_missing`, `test_missing_pykrx_raises_error`: "pykrx 미설치 시 예외"를 기대하지만 **이 환경엔 pykrx가 설치**되어 있어 `DID NOT RAISE`.
- 부수 증상: 실패 출력에 **실제 KRX 로그인 발생** (`KRX 로그인... ID: minystory`) — 단위 테스트가 외부 서비스에 손댐.
- 수정: `sys.modules` mock 격리 방식 점검. `importorskip`/skip 조건으로 바꾸거나, 로그인 부작용 없는 구조로. 최소한 테스트 격리부터.

---

## 2. 실제 오류 — 정적 분석 실질 결함 (P1)

### ruff (실질 — 노이즈 제외)
| # | 위치 | 내용 | 심각도 |
|---|------|------|--------|
| 1 | `trading_engine/scripts/s_001_1.py:50` | **F821 `dd` 미정의 이름** — 해당 분기 실행 시 NameError 크래시 확정 | 🔴 |
| 2 | `trading_engine/src/.../features/engine.py:145,180` | E741 모호 변수명 `l` (low) 2건 | 🟡 미관 |
| 3 | `trading_engine/src/.../risk/risk_manager.py:218` | F841 `estimated_value` 미사용 | 🟡 |
| 4 | `src/backtest/engine.py:92` | PLR0912/PLR0915 과다 분기·문장 (run 루프 비대) | 🟡 |
| 5 | `src/main.py:91` | CORS `allow_origins=["*"]` + TODO — **production 배포 전 필수 수정** | 🔴 (운영) |
| 6 | 루트 `pyproject.toml` | 제거된 ruff 규칙 `ANN101/ANN102` 참조 — 매 실행마다 config 경고 | 🟡 위생 |

### mypy (실질 — `dict` 타입인자 벌크 ~30건 제외)
| # | 위치 | 내용 |
|---|------|------|
| 1 | `trading_engine/.../portfolio/portfolio_manager.py:123` | return `Decimal\|Literal[0]` vs `Decimal` — 실제 타입 불일치 |
| 2 | `trading_engine/.../backtest/engine.py:100-101` | `get_bar: callable` — 소문자 `callable`은 유효한 타입이 아님 → `Callable`로 수정 (3건의 `[misc]` 연쇄 원인) |
| 3 | `risk_models.PortfolioSnapshot` attribute 2건 | `__all__` 없는 이중 re-export — `as` 재수출 또는 `__all__` 추가 |
| 4 | `src/research/agent.py:107` | `"object" has no attribute "complete"` |
| 5 | `signal/entry_signal.py`, `exit_signal.py` | `bool` 선언 함수에서 `Any` 반환 4건 |
| 6 | `src/research/tools/execute_python.py:70` | 불필요 `type: ignore` (warn_unused_ignores와 충돌) |
| 7 | `src/executor/idempotency.py:100,138` 외 | 무타입 def + `Any` 반환 |

### ruff 노이즈 (낮은 우선순위 — 기계 수정 가능 409건)
- F541 f-string 플레이스홀더 없음 201건 · F401 미사용 import 83건 · E501 68건 · PLR2004 매직값 118건 · E701/E702 한줄 복문 · UP006 구 `Dict` 34건 → `ruff check --fix` 1회 + 수동 리뷰로 해소 가능. 단 **실험 스크립트는 제외 권장**(아래 R3).

---

## 3. 리팩토링 후보 (우선순위순)

### R1. 이중 소스 트리 정리 또는 경계 문서화 — 최우선 구조 과제
- `src/`(FastAPI 서비스: backtest/broker/collector/core/database/executor/indicators/portfolio/regime/research/rule_engine)와 `trading_engine/src/trading_engine/`(퀀트 엔진: backtest/data/evaluation/execution/features/risk/signal/strategy/strategy_def)가 **8개 모듈명 중복**(backtest/broker/collector/executor/indicators/portfolio/regime/research).
- 서로 다른 API의 동명 모듈이 공존 (예: `backtest.engine`이 양쪽에 존재, 시그니처 상이) → PYTHONPATH에 따라 다른 모듈이 로드되는 **import 혼동 위험**. 실제로 이번 세션도 테스트 실행 시 PYTHONPATH 수동 설정이 필요했음.
- 선택지: (a) 한쪽을 정식으로 archive/ (b) 의도된 분리라면 `docs/`에 경계 문서 + 패키지명 변경(`trading_engine` vs `src` 충돌이므로 루트 `src`를 `app`/`server`로改名이 근본). (b)가 저비용.
- 같은 맥락: README가 주장하는 `libs/`, `services/` 디렉토리는 **실제로 존재하지 않음** — 문서-현실 불일치 수정 필요.

### R2. print 468건 → 용도별 분리 (라이브러리는 이미 준수)
- 라이브러리 코드(`src/`, `trading_engine/src/`)는 **print 0건** — structlog/logging 관례 준수 ✅.
- 468건은 실험·분석 일회성 스크립트(`s_*.py` 12개, `run_*`, `diagnose_*`, `analyze_*`) + cron 로그용 의도적 print(paper_trade/scheduler 21건)에 집중.
- 조치: `per-file-ignores`로 실험 스크립트를 ruff T201 검사에서 제외 + `structlog` 전환은 운영 진입 모듈만.

### R3. 실험 스크립트 아카이브 (`trading_engine/scripts/` 31개 중 12개가 `s_*` 레거시)
- EXP/S-시리즈 실험이 끝난 one-shot 스크립트 12개 + `run_*`/`diagnose_*`/`analyze_*`가 운영 스크립트(paper_trade/scheduler/position_tracker)와 동거 → 운영 디렉토리 오염, ruff 노이즈의 주범(F821 크래시 포함).
- 조치: `trading_engine/scripts/archive/` 이동 + ruff exclude. F821(`dd`)는 이동 전 삭제 여부만 판단.

### R4. 커버리지 게이트 오작동
- 루트 `addopts`: `--cov=src --cov-fail-under=50`. `trading_engine/tests/` 실행 시 측정 대상이 루트 `src/`라 **TOTAL 0% + FAIL 소음**이 매번 출력 (이번 세션에서도 반복 확인).
- 조치: 엔진 테스트용 `--cov=trading_engine/src` 분리 또는 `pyproject`에 `[[tool.coverage]]` 소스별 설정. 현 상태에선 게이트가 신호가 아니라 소음.

### R5. ruff/mypy 설정 이중화
- 루트 `pyproject`는 strict 쪽 select 19종, `trading_engine/pyproject`는 `[tool.ruff.lint]` 자체가 없어 **기본 4종만** 적용 → 엔진 코드는 PL/SIM/UP 등 미검사 상태. 이번 세션 산출물 lint도 기본 룰만 통과.
- 조치: 루트 설정을 단일 진실원장으로, `trading_engine/pyproject`의 lint 섹션 제거(상속) 또는 명시적 통일.

### R6. 테스트-환경 결합 제거 (1-1·1-2와 연결)
- 계좌번호 하드코딩, pykrx 설치 가정, `.env` 의존 테스트 → CI에서 재현 불가한 실패 양산.
- 조치: 시크릿·계좌는 fixture/env-mock으로 격리, 외부 호출 테스트는 명시적 `@pytest.mark.integration` 분리.

### R7. 매직넘버 118건 (PLR2004)
- 임계값(rsi 30, 수수료율 등) 산재. 전략 파라미터는 이미 상수화되어 있으나 리스크 한도·테스트 값에 잔재.
- 조치:020 low — 신규 코드부터 상수화, 기존은 변경 시 정리.

### R8. 템플릿 잔재 정리 (저비용)
- `orchestra_fi_stock.egg-info/` (구 프로젝트명 잔재, untracked), `skills/` vs `agent_knowledge/shared/skills/` 중복 스킬(karpathy-auto-researcher 2벌), `output/`·`v2_research_library/` 미커밋 소규모 산출물.
- 조치: egg-info 삭제, 스킬 단일화, 산출물은 커밋/삭제 결정.

---

## 4. 보안·운영 메모

- ✅ 시크릿 하드코딩 없음 — appkey/secret 전부 env 경유 (`verify_kis.py`, `client.py` 확인).
- ⚠️ `verify_kis.py:30` 기본 계좌번호가 구 계좌(`50189648-01`) — 토큰 발급 대상이 엉뚱한 계좌가 될 수 있음. 갱신 또는 기본값 제거.
- ⚠️ `src/main.py:91` CORS 와일드카드 — production 전환 시 P0 (TODO로 명시되어 있음).
- ✅ `.env` gitignore 정상. ✅ 전 파일 UTF-8 (깨짐은 콘솔(cp949) 표시 문제).
- ⚠️ 미커밋 표면이 큼 (수정 9 + 신규 ~45파일): position tracker 구현분 + 신규 서비스 레이어(broker/collector/research 등 통째) — 커밋 단위 분리 권장 (tracker / 서비스 레이어 / 설정 변경).

---

## 5. 이번 세션에서 이미 수정한 것 (참고)

- `engine.py` P0-2(bare except) 수정 + skip 경로 통합 테스트 + ruff clean.
- `paper_trade.py` dead code 제거(`expected_open`, `check_only`, 미사용 import) + E402 noqa 명시.
- `position_tracker.py`·`test_position_tracker.py`·`test_backtest.py` lint 정리.
- ruff 재확인: 세션 산출 5파일 **All checks passed**, 관련 테스트 33 pass.

---

## 6. 권장 액션 체크리스트

```
[ ] P0: 테스트 3건 수정 (계좌 assertion 제거/갱신 + pykrx-mock 격리 2건)
[ ] P0: main.py CORS 와일드카드 제거 (production 전)
[ ] P1: s_001_1.py F821 `dd` 수정 또는 archive 이동 시 함께 처리
[ ] P1: mypy 실질 7건 (표 §mypy 1~7) 수정
[ ] P2: R1 이중 트리 경계 문서 (또는改名) + README libs/services 정정
[ ] P2: R3 실험 스크립트 archive/ + ruff exclude
[ ] P2: R4 커버리지 소스 분리 · R5 ruff 설정 통일
[ ] P3: R2/R6/R7/R8 (print 정책, 테스트 격리, 매직넘버, 잔재 정리)
[ ] ruff --fix 일괄 적용 (실험 스크립트 제외 후, 409건 중 안전분)
```

보고 종료. 수정 지시 대기.
