# 실거래 투입 준비 레드팀 감사 보고서

- 작성일: 2026-11-06
- 기준 개정: `fcf5c22`
- 감사 방식: 읽기 전용 정적 검토 (`project-audit`)
- 독립 검증: `not_performed`
- 판정: **FAIL**

## 1. 판정

현재 상태로는 실거래에 투입할 수 없습니다. 이 판정은 독립적인 검토 결과이며, 정확성의 보장이 아닙니다.

핵심 이유는 다음과 같습니다.

1. S-003에는 실거래 주문 경로가 없습니다.
2. 주문을 보낼 수 있는 쪽은 S-003과 연결되어 있지 않으며, 주문 TR 코드가 모의투자용으로 고정되어 있어 실전 계좌로 바꿔도 실주문이 나가지 않습니다.
3. 그쪽의 주문 상태 확인과 취소도 미완성입니다.
4. 단일 종목 데이터 장애가 그날 신호 전체를 중단시키는 경로가 이미 10-29에 발생했습니다.
5. 리스크·차단·멱등 장치가 실거래 경로에 실제로 연결되지 않았습니다.

## 2. 범위

### 검토한 영역

- `trading_engine/scripts/paper_trade.py`
- `trading_engine/scripts/position_tracker.py`
- `trading_engine/scripts/scheduler.py`
- `trading_engine/scripts/aftermarket_snapshot.py`
- `trading_engine/Dockerfile.paper`
- `trading_engine/docker-compose.paper.yml`
- `trading_engine/crontab`
- `trading_engine/pyproject.toml`
- `trading_engine/requirements.txt`
- `src/broker/kis/factory.py`
- `src/broker/kis/client.py`
- `src/broker/kis/broker.py`
- `src/broker/paper/broker.py`
- `src/executor/scheduler.py`
- `src/executor/circuit_breaker.py`
- `src/executor/idempotency.py`
- `src/portfolio/manager.py`
- `src/main.py`
- `src/core/settings.py`
- `tests/test_position_tracker.py`
- `tests/test_scheduler.py`
- `tests/test_broker_factory.py`
- `tests/test_broker_kis.py`
- `tests/test_executor_scheduler.py`
- `.gitignore`

### 제외한 영역

- `src/rule_engine/`
- `src/collector/`
- `src/backtest/`
- `trading_engine/src/trading_engine/` 백테스트 내부
- NAS 실동작 재조회
- 실제 주문 실행

## 3. 확인된 발견 사항

### RT-01 — S-003 실거래 주문 경로 부재

- 심각도: Critical
- 상태: CONFIRMED
- 위치: `trading_engine/scripts/paper_trade.py`, `trading_engine/crontab`, `trading_engine/Dockerfile.paper`
- 트리거: 실거래 배포를 시도하면 발생합니다.
- 영향: S-003은 15:45 신호를 만들고 `PENDING → OPEN → CLOSED` 모의 상태를 기록하지만, KIS 브로커를 호출하는 코드가 없습니다. 주문을 보낼 수 있는 `KISBroker`는 `src/broker/kis/`에 있으나 S-003 경로에서 사용하지 않습니다. 따라서 실거래는 "활성화"가 아니라 "신규 구축" 작업입니다.
- 증거: `trading_engine/crontab`은 `paper_trade.py --execute`만 실행합니다. `src/broker/kis/factory.py`는 실전 모드에서도 기본 차단합니다.
- 권고: 먼저 실거래 본체를 어느 쪽으로 채택할지 결정하시고, 사용하지 않는 쪽은 삭제하거나 어댑터로 격리하시기 바랍니다.

### RT-02 — 실전 주문 TR 코드 하드코딩

- 심각도: Critical
- 상태: CONFIRMED
- 위치: `src/broker/kis/client.py:87,97`
- 트리거: `KIS_ACCOUNT_TYPE=real`로 전환하고 주문을 보내면 발생합니다.
- 영향: 잔액 조회와 주문의 `tr_id`가 모의투자 코드(`VTTC8434R`, `VTTC0802U/0801U`)로 고정되어 있고 실전 코드(`TTTC…`) 분기가 없습니다. 계좌 타입을 실전으로 바꿔도 주문 전문은 모의투자 TR로 나가므로 실주문이 접수되지 않거나 의도와 다른 경로로 처리됩니다. `factory.py`의 "URL과 계좌번호만 다릅니다"라는 설명도 틀렸습니다.
- 증거: `client.py`에서 `VTTC` 3건, `TTTC` 0건을 확인했습니다.
- 권고: 계좌 타입별 `tr_id` 분기를 추가하고, 실전 전환 전에 모의투자 계좌에서 전문이 정상 접수되는지 확인하시기 바랍니다.

### RT-03 — `KISBroker` 주문 생애주기 미완성

- 심각도: Critical
- 상태: CONFIRMED
- 위치: `src/broker/kis/broker.py:102-140`, `src/broker/kis/client.py:93-116`
- 트리거: 실주문이 부분체결·거부·정정되는 경우에 발생합니다.
- 영향: 주문 요청이 HTTP 성공을 받으면 무조건 `PENDING`으로 반환합니다. `self._orders`에 기록하지 않으므로 `get_order_status`는 누적 주문을 찾지 못하고 항상 `REJECTED`를 돌려줍니다. `cancel_order`는 스텁으로 `False`만 반환합니다. 부분체결, 거부, 취소 상태를 확인할 수 없어 실제 보유 수량과 내부 상태가 어긋날 수 있습니다.
- 증거: `KISClient.place_order`는 KIS의 `rt_cd`를 검사하지 않으며, `_parse_order_result`는 `output.odno`를 그대로 신뢰합니다.
- 권고: 주문 조회 폴링, `rt_cd` 검사, `odno` 대칭 이상 시 중단 래치, 취소 구현이 필요합니다.

### RT-04 — 잔액·포지션 조회 오류가 빈 값으로 은폐됩니다

- 심각도: High
- 상태: CONFIRMED
- 위치: `src/broker/kis/broker.py:82-100`
- 트리거: 잔액 또는 포지션 조회가 API 오류로 실패할 때 발생합니다.
- 영향: 예외가 발생하면 `get_balance`는 `Balance(0,0,0)`, `get_positions`는 빈 목록을 반환합니다. 아래쪽은 이를 정상 값으로 취급합니다. 잔액이 0이면 `calculate_size`의 `max(qty, 1)` 때문에 1주 주문이 나가고, 포지션이 비었다고 보이면 같은 종목을 중복 매수하며, 청산 판단은 포지션이 없는 것으로 보고 누락됩니다.
- 권고: 빈 값을 정상으로 돌리지 말고 명시적 예외 또는 상태로 전파하시고, 포지션 조회 실패 시 신규 주문을 금지하시기 바랍니다.

### RT-05 — 단일 종목 수집 실패가 하루 신호 전체를 중단시킵니다

- 심각도: High
- 상태: CONFIRMED
- 위치: `trading_engine/scripts/paper_trade.py:52-86`, `trading_engine/scripts/scheduler.py:148-181`
- 트리거: 한 종목만 데이터 조회가 실패하면 발생합니다. 2026-10-29에 실제로 발생했습니다.
- 영향: `fetch_data`는 종목별로 예외를 잡아 건너뛰는데, `compute_signals`은 `data[sym]`을 무조건 참조하므로 `KeyError`로 종료합니다. 벤치마크는 남은 종목의 평균으로 바뀌어 임계값 기준이 조용히 달라집니다. 재시도가 게이트 안에서 성공하지 못하면 신호가 파일로 기록되지 않으며, 알림이 없어 하루를 놓치는 사실을 알아차리기 어렵습니다.
- 권고: 종목별 독립 처리를 분리하거나 전체를 원자 실패로 처리하시고, 벤치마크 구성 종목을 고정하시기 바랍니다. 두 선택지는 상충하므로 하나로 정하시기 바랍니다.

### RT-06 — adjusted 신호 가격과 실제 시가 체결이 일치하지 않을 수 있습니다

- 심각도: High
- 상태: UNVERIFIED
- 위치: `trading_engine/scripts/paper_trade.py:81-99`, `trading_engine/scripts/paper_trade.py:203-208`
- 트리거: 분할·배당 등 기업행사가 발생한 종목에서 발생합니다.
- 영향: 신호는 pykrx 조정 종가로 계산되지만 실거래 체결은 실제 시가로 이루어집니다. 페이퍼 체결은 같은 조정 시계열의 시가를 쓰므로 내부적으로는 정합하지만, 실거래 집행 가격과의 관계는 검증된 적이 없습니다. 발생 사례나 재현 근거가 없으므로 상태는 UNVERIFIED로 표기하고 심각도는 High로 유지합니다.
- 권고: 실거래 전 기업행사 종목 제외 기준을 정하시거나, 미조정 시계열과의 일치 테스트를 추가하시기 바랍니다.

### RT-07 — 리스크·차단·멱등 장치가 실거래 경로에 연결되지 않았습니다

- 심각도: High
- 상태: CONFIRMED
- 위치: `src/executor/circuit_breaker.py`, `src/executor/idempotency.py`, `src/portfolio/manager.py:99-122`
- 트리거: `src/` 경로로 실거래를 연결하면 발생합니다.
- 영향: 일일 손실 제한, 잔액 동기화 실패, 누적 손실 제한, 최대 종목·섹터·사이즈 제한, 중복 주문 방지가 존재합니다. 그러나 `PortfolioManager.enter`는 브로커를 직접 호출하므로 이 검사를 거치지 않습니다. `IdempotencyGuard`는 인메모리라 재시작 시 초기화되어 중복 주문을 막지 못합니다. 차단기 동작 중 "호출자가 주문 취소 책임"이라는 주석만 있고 실제 호출자가 없습니다.
- 권고: 주문 발송 직전에 차단기·멱등·상한 검사가 한 줄로 실행되도록 통합하시고, 멱등 키를 DB에 영속화하시기 바랍니다. 그 전에 어느 스택(S-003 또는 `src/`)을 실거래 본체로 살릴지 먼저 결정하는 것이 선행되어야 합니다.

### RT-08 — 주문 가격·구분자 구성이 실거래에 부적합합니다

- 심각도: High
- 상태: CONFIRMED
- 위치: `src/broker/kis/client.py:101-107`, `src/broker/kis/broker.py:106`, `src/executor/scheduler.py:162-194`
- 트리거: 가격 없이 주문 의도를 전달할 때 발생합니다.
- 영향: 클라이언트는 항상 지정가 구분자를 보내며, 가격이 없으면 `0`을 보냅니다. 이는 거부되거나 의도와 다른 가격으로 접수될 수 있습니다. 실행 스케줄러는 전날 종가를 주문 가격으로 쓰는데, 시가 재검증 절차가 없습니다.
- 권고: 주문 구분자 명세를 KIS 가이드와 대조해 수정하시고, 가격 없음을 예외로 처리하여 `0` 전송 경로를 제거하시기 바랍니다.

### RT-09 — 거래일 캘린더가 3곳에 분산 관리됩니다

- 심각도: Medium
- 상태: CONFIRMED
- 위치: `trading_engine/scripts/scheduler.py`, `trading_engine/scripts/aftermarket_snapshot.py:64`, `trading_engine/scripts/position_tracker.py:29`
- 트리거: 임시공휴일·대체공휴일이 발표된 경우에 발생합니다.
- 영향: 휴일 라이브러리 오기재(2026-09-28 사례)를 세 곳에서 각자 수동으로 보정하고 있습니다. 임시공휴일을 놓치면 휴장일에 주문하거나 신호가 `[ABORT]`됩니다. 정의 기간이 끝난 이후 동작도 명시되어 있지 않습니다.
- 권고: 캘린더 모듈 하나로 통합하시고, 미확인 날짜는 안전하게 중단하도록 하시기 바랍니다.

### RT-10 — 비밀정보·배포 위생

- 심각도: Medium
- 상태: CONFIRMED
- 위치: `trading_engine/docker-compose.paper.yml:8-9`, `trading_engine/Dockerfile.paper`, `trading_engine/requirements.txt`
- 영향: 저장소 compose 파일은 `KRX_ID`·`KRX_PW`를 환경 변수 참조(`KRX_ID=${KRX_ID}`)로 선언하고 있어 값 자체는 포함하지 않습니다(`.env`는 gitignore). 평문 하드코딩은 NAS 배포본에서 발생한 별개 사건입니다. 다만 저장소 기준으로 `.env`와 함께 배포하면 같은 변수가 다시 주입되므로, pykrx 경로에서 쓰지 않는 `KRX_*` 선언은 삭제하는 것이 안전합니다. 의존성은 `requirements.txt`에만 하한(`pykrx>=1.2.8` 등)이 있고 상한이 없으며, `pyproject.toml` 의존성에는 `pykrx`·`holidays`가 빠져 패키징이 불일치합니다. 이미지 digest를 고정하지 않았고, `data/processed/`를 이미지로 통째로 복사합니다.
- 권고: compose 단일 출처화, 의존성 잠금, 이미지 digest 고정, 데이터 COPY 범위 축소가 필요합니다.

### RT-11 — 관측·알림 부재

- 심각도: Medium
- 상태: CONFIRMED
- 위치: `trading_engine/scripts/scheduler.py:160-161`, `trading_engine/scripts/aftermarket_snapshot.py:636-647`, `src/main.py:124-141`
- 영향: `[ABORT]`와 비정상 종료 코드는 로그 파일에만 기록되고 알림이 없습니다. `scheduler.py`의 `main()`은 모든 경로에서 `None`을 반환하므로 프로세스 종료 코드는 항상 0입니다. cron이나 외부 감시에서는 실패를 감지할 수 없습니다. 관측은 어떤 오류에서도 코드 0으로 끝납니다. `/ready`는 DB만 검사하므로 거래 준비 상태를 보여주지 않습니다. 실패 신호를 알아챌 방법이 없습니다.
- 권고: `[ABORT]`·종료 코드 1·`EXPIRED` 시 최소 외부 알림을 추가하시기 바랍니다.

### RT-12 — 전략·비용 구조의 실거래 적합성

- 심각도: Medium
- 상태: CONFIRMED
- 위치: `trading_engine/scripts/paper_trade.py:44-49`, `trading_engine/scripts/paper_trade.py:74-96`, `trading_engine/scripts/position_tracker.py:21-25`
- 영향: 고정 10주, 손절 없음(D20 시간 청산만), 수수료율 단일 상수가 실제 거래소 차등 요율과 다릅니다. 벤치마크는 5종목 자체 평균이라 유니버스 밖 시장으로 일반화되지 않습니다. `INITIAL_CAPITAL`은 선언만 되고 사용되지 않습니다.
- 권고: 동결 전략의 실거래 수용 여부를 비용·손절·사이즈 기준에서 다시 결정하시기 바랍니다.

## 4. 검증

- 이 감사에서는 코드를 실행하지 않았습니다. 읽기 전용 정적 검토로 진행했습니다.
- 독립 검증: `not_performed`
- 참고로 지난 세션에서 리포트된 검증 결과입니다. 이 감사에서는 재실행하지 않았습니다.

| 항목 | 결과 |
|---|---|
| 엔진 테스트 | 182 passed |
| 루트 테스트 | 251 passed, 1 skipped |
| ruff | clean |
| NAS 운영 | 2026-10-26~2026-11-04 정상 실행 확인 기록 |

## 5. 커버리지 빈틈

- `src/rule_engine/`
- `src/collector/`
- `src/backtest/`
- `trading_engine/src/trading_engine/` 백테스트 내부
- 리스크 매니저 산식 세부
- 실제 KIS 모의투자 주문 API 응답 스키마 대조
- NAS 미러와 이미지 동일성 재검증
- 주문 체결까지의 End-to-End 시뮬레이션

## 6. 다음 조치

우선순위 순으로 정리했습니다.

1. 실거래 본체 아키텍처를 결정하시기 바랍니다. S-003과 `src/` 중 어느 쪽을 채택할지 정하고, 다른 쪽은 삭제하거나 어댑터로 격리하시기 바랍니다.
2. 주문 생애주기를 구현하시기 바랍니다. 계좌 타입별 `tr_id` 분기, 주문 조회 폴링, 부분체결·거부·취소 처리, `rt_cd` 검사, `odno` 추적이 필요합니다.
3. `fetch_data`의 부분 실패를 원자 실패로 처리하시고, 벤치마크 구성 종목을 고정하시기 바랍니다.
4. 리스크·차단·멱등을 주문 직전 검사로 통합하시고, 멱등 키를 DB에 영속화하시기 바랍니다.
5. 주문 구분자·가격·수량을 검증하고, 잔액·주문 한도를 검사하시기 바랍니다.
6. KIS 모의투자 계좌로 소액 End-to-End 주문을 수행한 뒤 내부 상태와 대조하시기 바랍니다.
7. 알림·킬 스위치·런북을 추가하시고, 의존성을 잠그며 이미지 digest를 고정하고 compose를 단일 출처로 정리하시기 바랍니다.
8. 캘린더를 단일 모듈로 통합하시고, 기업행사 처리와 비용율 정합을 확인하시기 바랍니다.

## 7. 잔여 위험

- 이 보고서는 정적 검토 결과입니다. 실행 검증, 실계좌 조회, 장애 주입을 수행하지 않았습니다.
- 검증하지 않은 영역에서 추가 결함이 있을 수 있습니다.
- 실거래 전환 시 위 발견 사항의 해결 순서와 소액 검증 범위를 먼저 합의하시기 바랍니다.
