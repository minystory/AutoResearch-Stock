# 실거래 투입 준비 수정 계획 (레드팀 감사 후속)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 레드팀 감사(`docs/audit/2026-11-06-REDTEAM-LIVE-TRADING-AUDIT.md`, RT-01~RT-12)의 FAIL 항목을 해소하고 실거래 투입 가능 상태로 만든다.

**Architecture:** 결정(ADR-032) → S-003 스크립트 경로 강화 → `src/` 주문 경로 완성 → 배포·관측 정리의 4단계로 진행한다. S-003 임계값은 손대지 않고, 주문 경로는 `src/broker/kis` 단일 구현으로 수렴한다.

**Tech Stack:** Python 3.11+, pykrx, KIS OpenAPI, pytest, ruff, mypy strict

**Spec:** `docs/audit/2026-11-06-REDTEAM-LIVE-TRADING-AUDIT.md` (RT-01~RT-12)

## Global Constraints

- S-003 전략 임계값(v1.0)은 0줄 변경. 수정은 수집·실행·관측 계층만 허용한다.
- 모든 변경은 사용자 명시적 승인 후 커밋한다. 작업 단위로 분리 커밋한다 (Conventional Commits).
- 비밀정보(자격증명·호스트·비밀번호)를 코드·로그·문서·보고서에 하드코딩하거나 노출하지 않는다.
- 타입 억제(`type: ignore`, `as any`) 금지. 빈 `except` 블록 금지.
- 엔진 테스트: `PYTHONPATH=trading_engine/src python -m pytest trading_engine/tests -q --no-cov -p no:cacheprovider -o addopts=""`
- 루트 테스트: `python -m pytest tests/ -x -q`
- 린트: `python -m ruff check <files>`, 타입: `python -m mypy <file> --ignore-missing-imports`

## Review Focus

1. 휴장일 15:45 실행 → 게이트 미통과로 종료 코드 2, 로그 파일 미생성, cron 정상. (Task 3 테스트)
2. KIS 토큰 만료 경계 → `ensure_token`이 만료 시 1회만 재발급하고 유효하면 재사용. (Task 6 테스트)
3. 부분체결 후 프로세스 재시작 → sqlite 영속 멱등키가 중복 주문을 차단. (Task 11 테스트)
4. 같은 날 스케줄러 2회 실행 → 포지션 중복 생성 없음, `signals.json` 당일 덮어쓰기 1건 유지. (Task 2 테스트)
5. 임시공휴일 미등록일 → `TEMP_HOLIDAYS`에 없으면 평일 규칙을 따르되 `[WARN]` 로그. 조용히 통과하지 않는다. (Task 4 테스트)

---

## File Structure

- 신규: `docs/decisions/ADR-032.md` (Task 1, 실거래 본체 결정)
- 신규: `trading_engine/scripts/trading_calendar.py` (Task 4, 단일 캘린더)
- 신규: `trading_engine/scripts/notify.py` (Task 14, 텔레그램 알림)
- 신규: `trading_engine/tests/test_paper_trade.py` (Task 2·5)
- 신규: `trading_engine/tests/test_trading_calendar.py` (Task 4)
- 수정: `trading_engine/scripts/paper_trade.py` (Task 2·5)
- 수정: `trading_engine/scripts/scheduler.py` (Task 3)
- 수정: `trading_engine/scripts/position_tracker.py` (Task 4·12)
- 수정: `trading_engine/scripts/aftermarket_snapshot.py` (Task 4)
- 수정: `trading_engine/tests/test_scheduler.py` (Task 3)
- 수정: `src/broker/kis/client.py` (Task 6·7·8·10)
- 수정: `src/broker/kis/broker.py` (Task 7·8·9)
- 수정: `src/portfolio/manager.py` (Task 9·11)
- 수정: `src/executor/scheduler.py` (Task 10·11)
- 수정: `src/executor/idempotency.py` (Task 11)
- 수정: `src/main.py` (Task 14)
- 수정: `trading_engine/docker-compose.paper.yml`, `Dockerfile.paper`, `requirements.txt` (Task 13)
- 수정: `tests/test_broker_kis.py`, `tests/test_broker_factory.py`, `tests/test_executor_scheduler.py`, `tests/test_portfolio_manager.py` (Task 6~11)

---

### Task 1: ADR-032 실거래 본체 결정 (RT-01)

**Files:**
- Create: `docs/decisions/ADR-032.md`
- Test: 없음 (문서 리뷰로 갈음)

**Interfaces:**
- Consumes: 감사 보고서 RT-01·RT-07·RT-12
- Produces: Task 6~13의 전제 (채택 스택, 폐기 대상, 비용율·손절·사이즈 결정값)

- [ ] **Step 1: ADR-032 초안 작성.** 결정 항목: (a) 실거래 본체 = `src/` 스택 채택, S-003 스크립트는 신호·관측 전용으로 격리 (b) 폐기 대상과 격리 방법 (c) 비용율 적용값 (d) 손절·사이즈 규칙 채택 여부. 각 항목에 근거 1줄씩.
- [ ] **Step 2: 사용자 리뷰 요청.** 코드 변경 없이 승인 대기. 승인 전 Task 2 이후를 시작하지 않는다.

---

### Task 2: 수집 부분 실패 원자화 (RT-05)

**Files:**
- Modify: `trading_engine/scripts/paper_trade.py:52-86`
- Test: `trading_engine/tests/test_paper_trade.py` (신규)

**Interfaces:**
- Consumes: 없음
- Produces: `DataGapError` (Task 3이 종료 코드로 변환), 5종목 고정 벤치마크

- [ ] **Step 1: 실패 테스트 작성.** `compute_signals`에 4종목분만 담은 dict를 넘기면 `DataGapError`가 발생한다.
```python
def test_compute_signals_raises_on_partial_data():
    with pytest.raises(DataGapError):
        compute_signals(four_symbol_data())
```
- [ ] **Step 2: 테스트 실행.** Run: `python -m pytest trading_engine/tests/test_paper_trade.py -q` Expected: FAIL (`DataGapError` 미정의).
- [ ] **Step 3: `paper_trade.py`에 `DataGapError` 추가 및 검사 구현.** `fetch_data` 실패 종목 기록은 유지하고, `compute_signals` 진입 시 `set(data) != set(SYMBOLS)`이면 발생시킨다. `compute_benchmark_20d`는 변경 없이 5종목 고정이 보장된다. `main()`에서 잡아 `signals.json`을 덮지 않고 `[DATA_GAP]` 로그 후 종료 코드 1로 끝낸다. 같은 날 2회 실행 테스트: 정상 1회 후 실패 1회 → 포지션 수 불변.
- [ ] **Step 4: 테스트 통과 확인.** Run: 엔진 테스트 전체. Expected: PASS.
- [ ] **Step 5: Commit.** `git add trading_engine/scripts/paper_trade.py trading_engine/tests/test_paper_trade.py` + `fix(paper): ...`.

---

### Task 3: 스케줄러 종료 코드 전파 (RT-11)

**Files:**
- Modify: `trading_engine/scripts/scheduler.py:148-197`
- Test: `trading_engine/tests/test_scheduler.py`

**Interfaces:**
- Consumes: Task 2의 `DataGapError` → 종료 코드 1
- Produces: 종료 코드 규약 `0 = 실행 성공, 1 = 실패, 2 = 정상 스킵(게이트 미통과·휴장·stale bar)`

- [ ] **Step 1: 실패 테스트 작성.** `should_run`이 거짓이면 `main()`이 2를 반환하고 로그 파일을 만들지 않는다. 스크립트 실패 시 1을 반환한다.
- [ ] **Step 2: 테스트 실행.** Expected: FAIL (현재 `main()`은 `None` 반환).
- [ ] **Step 3: `main() -> int`로 변경하고 `if __name__ == "__main__": raise SystemExit(main())` 적용.** `[ABORT]` 경로는 2, 예외·재시도 소진은 1. 기존 `test_main_*`의 `main()` 호출부는 반환값 무시이므로 그대로 둔다.
- [ ] **Step 4: 테스트 통과 확인.** Run: `python -m pytest trading_engine/tests/test_scheduler.py -q` + ruff. Expected: PASS.
- [ ] **Step 5: Commit.** `fix(paper): ...`.

---

### Task 4: 캘린더 단일 모듈화 (RT-09)

**Files:**
- Create: `trading_engine/scripts/trading_calendar.py`
- Modify: `position_tracker.py:27-42`, `scheduler.py:58,83`, `aftermarket_snapshot.py:64-66,139-143`
- Test: `trading_engine/tests/test_trading_calendar.py` (신규)

**Interfaces:**
- Consumes: 없음
- Produces: `is_trading_day(day: date) -> bool`, `next_trading_day_str(date_str: str) -> str`, `TEMP_HOLIDAYS: set[date]`

- [ ] **Step 1: 실패 테스트 작성.** 2026-09-28은 `is_trading_day`가 참, `next_trading_day_str("2026-09-25")`는 `"2026-09-28"`을 건너뛰고 `"2026-09-29"`를 반환한다. 미등록 임시공휴일 申请 시나리오는 `TEMP_HOLIDAYS`에 날짜 추가로 해결됨을 테스트한다.
- [ ] **Step 2: 테스트 실행.** Expected: FAIL (모듈 없음).
- [ ] **Step 3: `trading_calendar.py` 구현.** `holidays.KR` + `TEMP_HOLIDAYS = {date(2026, 9, 28)}` (기존 `EXCLUDED_HOLIDAYS` 이관). 3개 파일의 기존 로직을 이 모듈 호출로 교체하고, 기존 함수명(`next_trading_day`, `is_trading_day`)은 시그니처 유지한 채 위임한다.
- [ ] **Step 4: 테스트 통과 확인.** Run: 엔진 테스트 전체 + ruff. Expected: PASS.
- [ ] **Step 5: Commit.** `refactor(paper): ...`.

---

### Task 5: 기업행사 제외 목록 (RT-06)

**Files:**
- Modify: `trading_engine/scripts/paper_trade.py:81-99`
- Test: `trading_engine/tests/test_paper_trade.py`

**Interfaces:**
- Consumes: 없음
- Produces: `CORPORATE_ACTION_EXCLUSIONS: set[str]` (종목코드 집합)

- [ ] **Step 1: 실패 테스트 작성.** 제외 집합에 든 종목의 신호는 `ENTRY`가 아니라 `HOLD`이며 로그에 `[EXCLUDED corp-action]`이 남는다.
- [ ] **Step 2: 테스트 실행.** Expected: FAIL.
- [ ] **Step 3: `CORPORATE_ACTION_EXCLUSIONS` 상수 + `compute_signals` 분기 구현.** 제외 종목은 진입 조건과 무관하게 `HOLD`로 기록한다 (신호 dict 스키마 변경 없음).
- [ ] **Step 4: 테스트 통과 확인.** Expected: PASS.
- [ ] **Step 5: Commit.** `feat(paper): ...`.

---

### Task 6: 계좌 타입별 TR 코드 분기 (RT-02)

**Files:**
- Modify: `src/broker/kis/client.py:16-43,93-116`
- Test: `tests/test_broker_kis.py`

**Interfaces:**
- Consumes: Task 1의 KIS 문서 대조 승인 (실전 TR 코드 확정)
- Produces: `_TR_IDS` 맵 (Task 8이 취소 코드로 사용)

- [ ] **Step 1: 실패 테스트 작성.** `account_type="real"` 클라이언트의 주문 요청 `tr_id`가 `TTTC0802U`이며, 잔액 조회가 `TTTC8434R`이다 (모의는 기존 `VTTC*` 유지).
- [ ] **Step 2: 테스트 실행.** Expected: FAIL.
- [ ] **Step 3: `_TR_IDS = {"paper": {...}, "real": {...}}` 구현.** `__init__`에서 타입 검증 (`paper`·`real` 외 거부). KIS 문서와 1차 대조는 구현 단계에서 수행하고 불일치 시 중단 보고한다.
- [ ] **Step 4: 테스트 통과 확인.** Run: `python -m pytest tests/test_broker_kis.py -q`. Expected: PASS.
- [ ] **Step 5: Commit.** `fix(broker): ...`.

---

### Task 7: `rt_cd` 검사 + 주문 기록 (RT-03)

**Files:**
- Modify: `src/broker/kis/client.py:121-125`, `src/broker/kis/broker.py:44-54,102-126`
- Test: `tests/test_broker_kis.py`

**Interfaces:**
- Consumes: Task 6의 `_TR_IDS`
- Produces: `self._orders` 기록 규약 (Task 8·11이 사용)

- [ ] **Step 1: 실패 테스트 작성.** `rt_cd != "0"` 응답에 `place_buy_order`가 `REJECTED`를 반환한다. 성공 주문 후 `get_order_status(odno)`가 `PENDING`을 반환한다.
- [ ] **Step 2: 테스트 실행.** Expected: FAIL.
- [ ] **Step 3: `_raise_on_error`에 `rt_cd` 검사 추가, `place_*`에서 `Order(status=PENDING)`를 `self._orders`에 append.** `output.odno` 누락 시 `KISApiError`.
- [ ] **Step 4: 테스트 통과 확인.** Expected: PASS.
- [ ] **Step 5: Commit.** `fix(broker): ...`.

---

### Task 8: 취소 주문 구현 (RT-03)

**Files:**
- Modify: `src/broker/kis/client.py` (cancel 메서드), `src/broker/kis/broker.py:128-131`
- Test: `tests/test_broker_kis.py`

**Interfaces:**
- Consumes: Task 6의 취소 `tr_id`, Task 7의 `_orders` 규약
- Produces: `cancel_order` 정상 동작

- [ ] **Step 1: 실패 테스트 작성.** `PENDING` 주문 취소 시 `True`를 반환하고 상태가 `CANCELLED`로 바뀐다. 존재하지 않는 주문은 `False`.
- [ ] **Step 2: 테스트 실행.** Expected: FAIL (현재 항상 `False`).
- [ ] **Step 3: 정정 API(`order-rvsecncl`) 호출 구현.** 원주문번호·수량 파라미터는 KIS 문서 대조 후 확정한다.
- [ ] **Step 4: 테스트 통과 확인.** Expected: PASS.
- [ ] **Step 5: Commit.** `feat(broker): ...`.

---

### Task 9: 잔액·포지션 조회 오류 전파 (RT-04)

**Files:**
- Modify: `src/broker/kis/broker.py:82-100`, `src/portfolio/manager.py:43-65,99-133`
- Test: `tests/test_portfolio_manager.py` (또는 `test_broker_kis.py`)

**Interfaces:**
- Consumes: Task 7의 `KISApiError`
- Produces: "조회 실패 = 진입 금지" 규약 (Task 11이 사용)

- [ ] **Step 1: 실패 테스트 작성.** `get_balance`가 예외를 던지면 `enter()`가 `None`을 반환하고, `get_positions` 실패 시 `can_enter`이 `(False, "positions unavailable")`을 반환한다.
- [ ] **Step 2: 테스트 실행.** Expected: FAIL (현재 빈 값 반환).
- [ ] **Step 3: `try/except` 기본값 반환 제거, `manager`에서 `KISApiError`를 잡아 진입 차단.** `calculate_size`의 `max(qty, 1)` 하한은 잔액 정상 조회 시에만 도달하므로 유지한다.
- [ ] **Step 4: 테스트 통과 확인.** Run: 루트 테스트 전체. Expected: PASS.
- [ ] **Step 5: Commit.** `fix(broker): ...`.

---

### Task 10: 주문 가격·구분자 검증 (RT-08)

**Files:**
- Modify: `src/broker/kis/client.py:93-116`, `src/executor/scheduler.py:162-194`
- Test: `tests/test_broker_kis.py`, `tests/test_executor_scheduler.py`

**Interfaces:**
- Consumes: Task 6의 문서 대조 결과 (`ORD_DVSN` 00/01 의미 확정)
- Produces: "가격 없음 = 예외" 규약

- [ ] **Step 1: 실패 테스트 작성.** `price=None` 주문에 `ValueError`가 발생한다. `sig.price <= 0` 신호는 `execute_queued`에서 건너뛰고 로그를 남긴다.
- [ ] **Step 2: 테스트 실행.** Expected: FAIL (현재 `0` 전송).
- [ ] **Step 3: `price is None`이면 `ValueError`, `ORD_DVSN` 매핑 상수화.** 시장가 미지원 방침은 ADR-032 결정을 따른다.
- [ ] **Step 4: 테스트 통과 확인.** Expected: PASS.
- [ ] **Step 5: Commit.** `fix(broker): ...`.

---

### Task 11: 차단기·멱등·상한 통합 (RT-07)

**Files:**
- Modify: `src/portfolio/manager.py:27-42,99-133`, `src/executor/idempotency.py:46-97`, `src/executor/scheduler.py:67-84,160-204`
- Test: `tests/test_portfolio_manager.py`, `tests/test_idempotency.py`, `tests/test_executor_scheduler.py`

**Interfaces:**
- Consumes: Task 9의 차단 규약, Task 1의 스택 채택 결정
- Produces: 주문 직전 검사 체인

- [ ] **Step 1: 실패 테스트 작성.** (a) 재시작 후(새 `IdempotencyGuard(db_path)` 로드) 동일 키 주문이 차단된다 (b) CB 발동 시 매수는 건너뛰고 매도는 진행된다 (c) `enter`가 가드 미통과 시 브로커를 호출하지 않는다.
- [ ] **Step 2: 테스트 실행.** Expected: FAIL.
- [ ] **Step 3: 구현.** `IdempotencyGuard(db_path: Path | None = None)`에 sqlite 영속 추가 (`None`이면 메모리). `PortfolioManager.__init__`에 `guard` 옵션, `enter`·`exit`에서 중복 검사→브로커 호출→성공 시 기록. `ExecutionScheduler`에 `breaker` 옵션, `execute_queued`에서 발동 시 매수만 스킵.
- [ ] **Step 4: 테스트 통과 확인.** Run: 루트 테스트 전체 + ruff + mypy. Expected: PASS.
- [ ] **Step 5: Commit.** `feat(executor): ...`.

---

### Task 12: 비용율·전략 상수 확정 반영 (RT-12)

**Files:**
- Modify: `trading_engine/scripts/position_tracker.py:21-25`
- Test: `trading_engine/tests/test_position_tracker.py`

**Interfaces:**
- Consumes: Task 1 ADR-032의 비용율·손절·사이즈 결정값
- Produces: 없음 (말단)

- [ ] **Step 1: 실패 테스트 작성.** ADR 결정값(예: KRX 단가 수수료율)으로 `close_position` 손익이 계산된다.
- [ ] **Step 2: 테스트 실행.** Expected: FAIL.
- [ ] **Step 3: 상수 반영.** 손절 도입 시 `close_position` 조건 추가는 별도 Task로 분리하지 않고 본 Task에 포함하되, S-003 진입 임계값은 건드리지 않는다.
- [ ] **Step 4: 테스트 통과 확인.** Expected: PASS.
- [ ] **Step 5: Commit.** `fix(paper): ...`.

---

### Task 13: 배포 위생 (RT-10)

**Files:**
- Modify: `trading_engine/docker-compose.paper.yml:7-9`, `Dockerfile.paper`, `requirements.txt`
- Test: `docker build` 성공 (자동화 테스트 없음, 수동 검증 기록)

**Interfaces:**
- Consumes: 없음
- Produces: 재현 가능한 이미지

- [ ] **Step 1: `KRX_ID`·`KRX_PW` env 선언 삭제.** pykrx 경로는 네이버 수집이라 불필요함을 DEVLOG 근거로 명시한다.
- [ ] **Step 2: 의존성 고정.** `requirements.txt`를 `==`로 고정하고 `pyproject.toml` 의존성에 `pykrx`·`holidays`를 추가한다.
- [ ] **Step 3: 이미지 digest 고정 + `data/processed/` COPY 범위 축소.** 필요한 파일만 명시한다.
- [ ] **Step 4: 빌드 검증.** Run: `docker build -f trading_engine/Dockerfile.paper .` Expected: 성공.
- [ ] **Step 5: Commit.** `build(paper): ...`.

---

### Task 14: 준비 상태·알림 (RT-11)

**Files:**
- Create: `trading_engine/scripts/notify.py`
- Modify: `trading_engine/scripts/scheduler.py`, `src/main.py:124-141`
- Test: `trading_engine/tests/test_notify.py` (신규, `urlopen` 목)

**Interfaces:**
- Consumes: Task 3의 종료 코드 규약
- Produces: 없음 (말단)

- [ ] **Step 1: 실패 테스트 작성.** 토큰 미설정 시 `notify()`가 호출 없이 `False` 반환. `[ABORT]`·종료 1·`EXPIRED` 발생 시 호출된다.
- [ ] **Step 2: 테스트 실행.** Expected: FAIL.
- [ ] **Step 3: `notify.py` 구현 (urllib, 텔레그램, 토큰 없으면 no-op).** 스케줄러에서 `[ABORT]`·실패·`EXPIRED` 시 호출. `/ready`에 `trading` 섹션 추가 (페이퍼 모드 여부, 오늘이 거래일인지, KIS base 설정 여부).
- [ ] **Step 4: 테스트 통과 확인.** Expected: PASS.
- [ ] **Step 5: Commit.** `feat(ops): ...`.

---

## Self-Review

1. **Spec coverage:** RT-01→T1, RT-02→T6, RT-03→T7+T8, RT-04→T9, RT-05→T2, RT-06→T5, RT-07→T11, RT-08→T10, RT-09→T4, RT-10→T13, RT-11→T3+T14, RT-12→T1+T12. 전 항목에 Task가 있다.
2. **Step scan:** 각 Task의 Step 1·3이 이름·시그니처·값을 고정하고, Step 2·4가 명령과 기대 출력을 고정한다. 본문 코드 블록은 테스트 단언과 시그니처에만 사용했다.
3. **Type consistency:** `main() -> int`, `is_trading_day(day: date)`, `next_trading_day_str(date_str: str)`, `_TR_IDS` 맵, `IdempotencyGuard(db_path)`가 전 Task에서 동일하게 사용된다.
4. **Review Focus:** 5개 입력 분류마다 소유 Task의 테스트를 지정했다.
5. **Proportion:** Task 6·8·10의 KIS 전문 상수는 문서 대조를 구현 단계에 포함시켜 계획에 하드코딩하지 않았다.

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-11-09-live-trading-remediation.md`. Please review the plan. Which execution approach would you prefer?

- **Subagent-driven** - 각 Task를 새 subagent가 구현하고 새 리뷰어가 검증한 뒤 다음 Task로 진행하고, 마지막에 전체 브랜치 리뷰. 가장 철저하며 Task당 컨텍스트 비용이 든다.
- **Native** - 이 세션에서 직접 전 Task를 구현하고 마지막에 리뷰어 1회 검증. 가장 저렴하고 빠르며 끝까지 독립 리뷰가 없다.

For this plan I recommend **Subagent-driven**, because Task가 14개로 인터페이스(`DataGapError`, 종료 코드, `_TR_IDS`, `_orders` 규약)가 뒤 Task에 묶여 있고 실거래 자금이 걸린 실수 비용이 크기 때문이다. Does the plan capture what you want, and which approach should we use?
