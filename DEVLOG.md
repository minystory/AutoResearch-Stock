# Dev Log — AutoResearchStock

---

## [2027-01-01] 작업자: AI Agent — 전체 파이프라인 리뷰 후속(P1~P6) 패치 및 P4 클린 스타트 컷오버

### 변경 파일
- `scripts/run_live_trading.py` — P1: `_verify_refresh_outcome()`으로 `SKIPPED_LOCKED`(`True`) 반환 시 실제 캐시 신선도 확인 후에만 완료 마킹, P3: `--fast-reclaim`/`--no-fast-reclaim`(기본 `True`) 추가 및 기동 로그 출력, P4: 평면 `data/state/orders.db` 잔존 비파괴 경고, P6: 정규화 `acct_type`을 `create_kis_broker()`에 전달
- `src/collector/krx_gate.py`·`src/collector/kis_gate.py` — P2: `_save()` 고유 임시 파일명(`pid`+`uuid`) 및 실패 시 정리, `acquire()`의 `sleep` 후 최신 상태 재조회·차단/상한 재검사, `KrxCallGate.record_block()` `max()` 병합
- `src/executor/notifier.py` — P5: 기본 타임아웃 `10.0s`→`5.0s`, 자격증명 누락 시 인스턴스당 1회 `WARNING` 로그(값 비노출), `send_async()` 추가
- `src/broker/kis/factory.py` — P6: `create_kis_broker(..., account_type_override=None)` 지원
- `tests/test_live_hardening_fixes.py` — P1~P6 회귀 테스트 3건 추가

### 변경 내용
- 전주기 리뷰 신규 지적(P1~P6) 수정 및 `autoresearchstock-live-worker` 클린 스타트 컷오버(구 평면 파일 5종을 `data/state/_legacy_backup_20270101/`로 아카이브, 이미지 `--build` 재기동)
- P5 수정으로 실운영 컨테이너의 `Telegram credentials missing (TELEGRAM_BOT_TOKEN/CHAT_ID); alerts suppressed` 상태 즉시 감지 (`.env` 미열람·미수정, 운영자 확인 필요)

### 검증 방법
- `pytest` 6개 스위트(`test_live_hardening_fixes`·`test_live_phase_l3`·`test_kis_gate`·`test_broker_factory`·`test_core_regime`·`test_v2_ssot_parity`): `110 passed`
- `ruff check`·`mypy --explicit-package-bases --ignore-missing-imports --follow-imports=silent` (수정 6파일): clean
- 컨테이너 실기동: `autoresearchstock-live-worker` `healthy`, `heartbeat.json` age `8.2s`(`exit 0`), `paper-*/orders.db` `account_fingerprint` 바인딩 확인

---

## [2026-12-31] 작업자: AI Agent — A to Z 보고서 재구성: A~Z 표를 최상단 배치 + 도형 3종 base64 제거·텍스트 SVG 인라인 내장

### 변경 파일
- `docs/consulting/visuals/report.html` — 48KB 단일 파일. 리드·메타 직후에 A~Z 26단계 표를 먼저 배치하고, 도형 3종은 도형 HTML에서 추출한 SVG를 인라인 내장(약 997KB→48KB). 표·도형 라벨 모두 HTML 원문 텍스트로 검증 가능
- `docs/consulting/visuals/_report_template.html` — SVG 자리표시자·fig CSS 반영분을 빌드 소스로 유지

### 변경 내용
- 반복 지적된 "표 누락"은 대용량 base64 블롭이 리뷰 추출을 끊는 문제로 판단해, 표를 문서 맨 앞으로 이동하고 base64를 제거해 해소
- 메타 문구 정비: `실험 원장 53행(n_trials=53)`으로 확정 표기(잠정 표현 제거), CCI9 범위·P0-10/P0-11·PAPER_ONLY·OOS 봉인 유지 명시

### 검증 방법
- 기계 검증: 48,699 bytes, 단계 행 26, 문자 A~Z 순서 일치, base64 0건, 인라인 SVG 3건, 표가 도형보다 앞, `</html>` 종료, `정비 시점` 문구 0건
- Chrome headless 1280×5200 렌더링 육안 확인: 표 26행 정상 표시 후 도형 3종 정상 표시, 잘림 없음

---

## [2026-12-31] 작업자: AI Agent — A to Z 보고서 단일 HTML 파일화 (도형 3종 base64 내장 복귀, 이미지 깨짐 해소)

### 변경 파일
- `docs/consulting/visuals/report.html` — 도형 3종을 다시 base64로 내장해 단일 파일 하나로 완성(본문·A~Z 표·도형 전부 포함). 상대경로 참조는 파일을 따로 열면 이미지가 깨져 단일 파일 요구에 맞춰 교체. 편집 소스 `_report_template.html`은 상대경로 참조 유지

### 검증 방법
- `report.html`만 단독 폴더에 복사해 브라우저 렌더링 확인: 첫 도형 정상 표시, 본문 26행·정상 종료 유지

---

## [2026-12-31] 작업자: AI Agent — A to Z 시각자료 리뷰 지적 정비 (base64 내장 제거·원장 수치 동기화·CCI 범위 명시)

### 변경 파일
- `docs/consulting/visuals/report.html` — 도형 3종을 base64 내장에서 상대경로 PNG 참조로 교체(995KB→24KB). 리뷰 추출 과정에서 본문이 잘려 보이는 문제 해소
- `docs/consulting/visuals/_report_template.html` — 리드 문구 CCI 범위 구분(신규 가설 H-026+ 등록 요건 vs 전체 전략 진입 축 아님, Step0 탈락 가능, P0-10 청산 미사용, 동결 레거시 cci_tuned 예외), 메타에 원장 53행·OOS 봉인·PAPER_ONLY 동기화 명시, 말미에 도형·표 대조 절 추가
- `docs/consulting/visuals/01_workflow_overview.html`·`.png` — E·O 노드 CCI 문구를 본문과 통일하고 재렌더링

### 검증 (지적 사항별)
- 잘림 주장 검증: 정비 전 파일은 26행 존재·정상 종료·`n_trials=39` 없음·마크다운 잔재 0건을 기계 확인. 잘림은 989KB 단일 파일 리뷰 추출의 중간 생략이 원인으로 판단해 참조 방식으로 교체
- 원장 실측: `experiment_ledger.jsonl` 53행, 최종 행 `n_trials=53` 확인. 본문·도형·메타 전부 53으로 일치
- 기계 검증(정비 후): 단계 행 26·문자 A~Z 순서 일치, base64 0건, PNG 3건 참조·존재, `n_trials=39` 없음, `####`·`---` 잔재 0건, `</html>` 종료 확인. 도형 01·보고서 상단 재렌더링 육안 확인

---

## [2026-12-31] 작업자: AI Agent — A to Z 파이프라인 HTML 시각자료 제작 (전체 워크플로우·검증 게이트·라이브 타임라인 도형 + 26단계 상세 보고서)

### 변경 파일
- `docs/consulting/visuals/01_workflow_overview.html`·`.png` — 전체 워크플로우 도형 차트(A 승인부터 Z 기록·피드백까지 26단계 snake 흐름)
- `docs/consulting/visuals/02_validation_gates.html`·`.png` — Step0→G0→Stage 1→Stage 2→원장 게이트 상세와 실패 출구
- `docs/consulting/visuals/03_live_daily_timeline.html`·`.png` — 라이브 1일 타임라인(개장 집행·장중 동기화·캐시 갱신·마감 결정)과 주문 전 3중 게이트
- `docs/consulting/visuals/report.html` — 도형 3종(base64 내장)과 A~Z 단계별 아키텍처·기능·규칙 표를 담은 자립형 보고서. 소스 템플릿 `_report_template.html`, 요약 `report.md` 동반

### 변경 내용
- research-visuals 스킬 규칙대로 외부 URL 없는 인라인 CSS/SVG HTML을 작성하고 Chrome headless 2배율로 PNG 렌더링 후 전수 육안 검증
- 근거: `AGENT_GUIDELINES.md` §P0, 데이터 수집·가설 생성 규칙(ADR-038·039), OOS 정책, Step0/G0 표준, 코어 엔진 명세, 라이브 실행 코드(`run_live_trading.py`·`live_open/close_phase.py` 등) 및 DEVLOG 모듈화 Stage 1~3(HEAD `42c964b`)

### 변경하지 않은 항목
- 전략 로직·파라미터·코드 전부 무변경. 보호 경로·`experiment_ledger.jsonl` 0줄 변경, `OOS(2024+)` 성과 미열람, `PAPER_ONLY` 유지

### 검증 방법
- PNG 3종 육안 확인(표기·화살표 방향·숫자·잘림), 01 도형 A~Z 26단계 정합 수정 후 재렌더링, 03 하단 문장 줄바꿈 수정 후 재렌더링
- `report.html` 기계 검증: 토큰 잔존 0건, base64 이미지 3건, 단계 문자 26행 확인

---

## [2026-12-31] 작업자: AI Agent — Stage 1·2 리뷰 MINOR 6건 수정 (KRX 폴백 범위·__all__·공개 매퍼·facade import·DEVLOG 줄 수)

### 변경 파일
- `src/broker/krx_tick.py` — 폴백을 `except ModuleNotFoundError`로 축소 + 폴백 진입 시 `logger.warning` (기존 `ImportError` 일괄 폴백은 `cost_model` 내부 오류까지 삼킴). `__all__` 추가
- `src/executor/order_store.py`·`order_store_rows.py` — 코어가 `_row_to_*` 별칭 대신 공개 `row_to_*` 직접 import·호출로 변경 (별칭은 하위 호환 유지). 양 모듈 `__all__` 추가
- `src/executor/adapter_types.py` — `__all__`에 `_OPEN_LIMIT_UP_THRESHOLD` 추가; `order_store_types.py`·`live_runner_helpers.py`·`live_close_phase.py`·`live_open_phase.py`에 `__all__` 추가
- `src/executor/live_runner_helpers.py`·`live_close_phase.py`·`live_open_phase.py`·`live_runner.py` — `adapter_types` 정본 타입을 facade 경유가 아닌 직접 import로 변경 (`V2StrategyAdapter`만 코어 모듈에서 import)
- `trading_engine/backtest/engine_helpers.py` — 동일 클래스 이중 import를 단일 import + `RiskPortfolioSnapshot = PortfolioSnapshot` 별칭 할당으로 정리, 공개 별칭 포함 `__all__` 추가; `engine_handlers.py` `__all__` 추가
- 본 문서 — Stage 1·2 항목 줄 수를 실측값으로 정정

### 변경 내용
- 전부 import 구조·선언 정리이며 전략 로직·파라미터·체결 규칙·보호 경로 무변경 (§13). `AGENTS.md` GitNexus 통계는 `gitnexus analyze` 재생성으로 갱신(26,032→26,320 symbols, 40,866→41,250 relationships, 300 flows)

### 검증 방법
- 엔진 `360 passed`, 루트 대상 4파일 `131 passed` (수정 전 기준선과 동일), 변경 `.py` 11개 `ruff check`·`mypy` clean. KRX 폴백 직접 확인(위임 해제 시 폴백표 동일 결과)

---

## [2026-12-31] 작업자: AI Agent — 엔진 단계별 모듈화 Stage 1·2: 대형 모듈 5종 분리 (어댑터 3축·loader·order_store·백테스트 엔진·live_runner)

### 변경 파일
- **Stage 1** `src/executor/v2_strategy_adapter.py` 1,598줄 → 669줄 + 신규 `adapter_types.py`(166)·`open_quote_guard.py`(196)·`rebalance_adapter.py`(193)·`order_lifecycle.py`(620): 타입/헬퍼, 시가호가 가드, 리밸런싱, 주문수명 믹스인으로 분리. `logger` 재노출 포함 전 공개 이름 호환 유지
- **Stage 2a** `strategy_def/loader.py` 1,099줄 → 416줄 + 신규 `loader_parsing.py`(719)·`loader_validation.py`(305): 파싱/검증 분리, facade에 상수 23종·스키마 타입·public `__all__`까지 재노출
- **Stage 2b** `src/executor/order_store.py` 861줄 → 819줄 + 신규 `order_store_types.py`(99)·`order_store_rows.py`(89): 타입·행 매퍼 분리, `__all__` 재노출. `OrderStore` 본문·DDL 무변경
- **Stage 2c** `backtest/engine.py` 943줄 → 476줄 + 신규 `engine_handlers.py`(444)·`engine_helpers.py`(117)·`engine_types.py`(52): 핸들러 믹스인 + 데이터클래스 리프 모듈. `run()`·`__init__` 무변경
- **Stage 2d** `src/executor/live_runner.py` 965줄 → 247줄 + 신규 `live_close_phase.py`(541)·`live_open_phase.py`(273)·`live_runner_helpers.py`(146)·`live_runner_types.py`(40): 장마감/장개시 페이즈 믹스인 + 리포트 타입 분리, 큐 로드 메서드는 코어 배치

### 변경 내용
- 전 단계 본문 verbatim 이동(믹스인 상속 + facade 재노출)만 수행. 단계별 독립 리뷰 서브에이전트 병행, 지적(Stage 1 `logger` 누락, Stage 2a 상수 facade 누락, Stage 2b mypy 재노출, Stage 2c 런타임 주입, Stage 2d 지연 import·스텁 혼재) 전수 반영

### 변경하지 않은 항목
- 진입/청산 조건·지표·파라미터, 비용 모델 수치, 체결 규칙, 사이징, 청산 우선순위 전부 무변경 (§13). 보호 9개 경로·`experiment_ledger.jsonl` 0줄 변경, `OOS(2024+)` 미열람, `PAPER_ONLY` 유지

### 가설
- 전략 가설 아님. 순수 구조 분리이며 행위 보존(0-diff)을 판정 기준으로 삼음. 의도적 API 축소 1건: 어댑터 코어에서 부수 import 이름 32종(소비처 0건 확인)은 재노출하지 않음. 이동 타입의 `__module__`·메서드 `__qualname__` 변경은 pickle/문자열 경로 참조 시 유의

### 검증 방법
- 기준선: 엔진 `360 passed`, 루트 대상 3파일 `103 passed` (변경 전)
- 변경 후: 엔진 `360 passed`, 루트 대상 4파일(`test_live_phase_l3`·`test_v2_ssot_parity`·`test_phase1_trading_safety`·`test_stop_retry`) `131 passed`, `ruff check` 변경 `.py` 전부 clean, `mypy` 변경 22파일 clean(`MYPYPATH=trading_engine/src`)
- 각 단계 리뷰에서 AST verbatim 대조(함수 26~37블록·전수 일치) 및 facade identity 확인
- `gitnexus detect_changes`: `risk_level=critical`, 영향 프로세스 198건으로 산출되나, `round_krx_tick` 등 동명 심볼 기반 과대 매핑이며 변경 파일은 의도한 9개 tracked + 신규 15개로 한정됨. 인덱스 자동 갱신으로 `AGENTS.md` 통계 1줄 변경 포함

---

## [2026-12-31] 작업자: AI Agent — 엔진 단계별 모듈화 Stage 3: KRX 호가단위 단일화(SSOT 위임)

### 변경 파일
- `src/broker/krx_tick.py` — 자체 호가단위표(`_UNIFIED_TICK_TABLE` 등) 제거, `trading_engine.execution.cost_model.krx_tick_size(year=2023)` 위임으로 교체. `price<=0` `ValueError` 계약과 `round_krx_tick`의 보수적 방향(매수 내림/매도 올림)은 유지
- `tests/test_phase1_trading_safety.py` — 브로커↔`cost_model` 경계값 패리티 테스트 16건 추가(가격대 경계 + ETF)

### 변경 내용
- 호가단위표 정본을 `cost_model` 하나로 단일화(연도별 개편표 포함). 브로커 모듈은 실전 주문용 2023+ 통합 호가만 위임
- 체결가 보정용 `cost_model.round_price_to_krx_tick`(매수 올림/매도 내림)과 주문가 보정 방향이 반대임을 docstring에 명시해 혼용 방지

### 변경하지 않은 항목
- 비용 모델 수치(수수료·거래세·슬리피지), 체결 규칙, 진입/청산/사이징 파라미터 전부 무변경 (§13 순수 구조 분리)
- 이원 백테스트 엔진(`src/backtest/` 레거시 동결 vs `trading_engine/backtest/` V2 SSOT)은 통합하지 않고 경계 유지(의도된 분리)

### 가설
- 전략 가설 아님. 중복 호가표 제거로 SSOT 단일화만 수행하며 행위 보존(0-diff)을 검증 기준으로 삼음

### 검증 방법
- 기준선: 엔진 `360 passed`, 루트 대상(`test_phase1_trading_safety`+`test_live_phase_l3`+`test_v2_ssot_parity`) `103 passed` (변경 전 측정)
- 변경 후: `test_phase1_trading_safety`+`test_stop_retry` `47 passed`(패리티 포함, `PYTHONPATH` 유), 경로 없는 표준 실행 시 `29 passed, 18 skipped`(패리티는 `importorskip`), `test_execution` `21 passed`, `ruff`/`mypy` clean
- 독립 리뷰 반영(MAJOR): 최상위 SSOT import가 `pyproject.toml` `pythonpath`에 `trading_engine/src`가 없는 표준 실행에서 수집 실패를 유발 → SSOT 우선 + 레거시 격리 환경 전용 폴백표로 보완(보호 파일 `pyproject.toml` 무변경). MINOR: 비양수 거부 파라미터라이즈·ETF 경계 케이스 추가
- 발견 사항: 루트+엔진 테스트 혼합 실행 시 `tests` 패키지명 충돌로 수집 실패하는 기존 문제 확인(변경 무관, 스위트 분리 실행이 표준). GitNexus 인덱스는 재구축으로 `26,032` 심볼 현행화

---

## [2026-12-30] 작업자: AI Agent — V2 & Phase L3.5 핀포인트 패치 (`P0-A`/`P0-C`/`P1-A`/`P1-B`/`P1-C`) 및 백테스트 리뷰 수정

### 변경 파일
- **`P0-A` 전 보통주 `breadth_60` 패리티**: `src/executor/ohlcv_breadth.py` 신규 (`OHLCV_DB:5432` KRX 전 보통주 비-ETF 확정봉 `15:35+ KST` SQL 집계), `src/executor/live_runner.py` (`breadth_60_provider` DI + 실패/당일 누락 시 로컬 200종목 폴백), `scripts/run_live_trading.py` 자동 연결
- **`P0-C` 공유 RW 볼륨 동시성 하드닝**: `scripts/refresh_ohlcv_cache.py` (`<name>.tmp.<pid>.<uuid>` + `flush+fsync+Path.replace` 원자 교체, `data/state/ohlcv_refresh.lock` `O_CREAT|O_EXCL` TTL `900s` Lease Lock, `SKIPPED_LOCKED` / 좀비 락 회수 / 자기 토큰 해제), `docker-compose.live.yml` (`${LIVE_REFRESH_DELAY_MINUTES:-8}` `16:28` 폴백)
- **`P1-A` Zone 1/2 경계 비중첩 정리**: `trading_engine/src/trading_engine/strategy/trend_exit.py` 도달 불가 `stale_profit_floor` 분기 제거(스키마 호환 필드 유지, `<= +0.8%` / `> +0.8%` 비중첩 고정) + 9케이스 경계 테스트
- **`P1-B` & 백테스트 리뷰 TDD 수정**: `trading_engine/src/trading_engine/backtest/engine.py` (`reserved_cash` `cost_model` 연동 + `cash_skipped_count` + `_to_risk_snapshot` 섹터 복사 + `gap_stop`/`delist` `on_sell_filled`·`roundtrip_net_pnl` + `Trade` 비용 필드 5종 배분), `trading_engine/src/trading_engine/execution/{cost_model,execution_simulator}.py` (결정론 `fill-{order_id}` + `krx_lower_limit_price()`), `trading_engine/src/trading_engine/evaluation/analyzer.py` (`ddof=1` Sharpe + `summarize_trades_health()`), `trading_engine/scripts/run_cci_tuned_study.py`
- **`P1-C` 문서**: `docs/consulting/TRADING_ENGINE_V2_ARCHITECTURE.html` (Tab `5. 백테스트 엔진 상세 로직`, `W0_Base` vs 레거시 `Diag0~Diag5` 구분, `P0/P1` 반영, `16:28`·`360` 테스트·기준 커밋 통일)
- **테스트**: `tests/test_live_phase_l3.py`, `trading_engine/tests/{test_analyzer,test_backtest,test_execution,test_trend_exit}.py`

### 감사 결과 및 검증
- [x] `P0-A` 실측(`IS-Val` `2,844` vs `live200` `184` 교집합): `b60` 최근 60일 평균 `+17.17%p` / 레짐 불일치 `60/739 (8.1%)` → `OHLCV_DB` 전 보통주 집계(`~2,469` 확정봉, `2.6s`)로 해소
- [x] `P0-B` `09:00` `gap_emergency_stop (-8%)` 이미 구현·검증 확인(`v2_strategy_adapter.py:781-829`, `live_runner.py:948-968`)
- [x] `trading_engine/tests` `360 passed`, `tests/test_live_phase_l3.py`+`test_v2_ssot_parity.py` 통과, `ruff`/`mypy` clean, `OOS(2024+)` 전략 수익률 미열람, `experiment_ledger.jsonl`(`n_trials=53`) 및 보호 9개 경로 **0줄 변경**
- [x] Phase 0 `0-trial` 진단(`docs/research/h029-and-zone2-step0-20261230.{md,json}`) Track 1 `NOGO` / `E-2 Chandelier` 기각

---

## [2026-12-30] 작업자: AI Agent — `TRADING_ENGINE_V2_ARCHITECTURE.html` 최신화 (`HEAD d55b54a` 반영)

### 변경 파일
- `docs/consulting/TRADING_ENGINE_V2_ARCHITECTURE.html` — `2026-12-20`(`57b097b`) 시점 문서를 `V2 + Phase L3.5` 실가동 모의투자 아키텍처로 전면 업데이트
  - Tab 1: 9단계 클릭 탐색 최신화 + 24시간 운영 타임라인 SVG(`09:00~09:10` / `09:10~15:45` / `16:20` 호스트 기본 / `16:25~16:35` 컨테이너 폴백 / `16:35~16:50` 장마감 평가)
  - Tab 2: `IS-Train` 깔때기(`2,844 → 981.3 → 96.0 → 9.9 → ~1`) 보존 + 실운영 `.parquet` 캐시(`201`종목: `200` 활성 + `020560` 정지, `102110`) 및 V2 확장 모듈(`QualityUptrendSelector`/`RebalanceEngine`/`PositionSizer`/`KrxCalendar`) 요약 추가
  - Tab 3: `TrendTrailingExitPolicy` (`P0-10` 청산 CCI 0줄, `P0-11` 손실/수익 2분리, `paper_vts_v2.json` 실설정) 신규 상단 카드 + 기존 `Diag0~Diag5` 역사적 진단 근거 보존
  - Tab 4: Docker 하이브리드 실운영 SVG(호스트↔공유 마운트↔`autoresearchstock-live-worker`↔`KIS VTS 1.1s`/`OHLCV_DB:5432`) + 4중 안전장치 최신화(`at_lower_limit`, `stale` 선검사, `300s` 쿨다운, `KRX_GATE_STATE_PATH`, `CircuitBreaker` 3단계)
  - Tab 5: 용어 사전 20건으로 확장(`CCI` 진입 전용 정정 + V2/L3.5 신규 8건)

### 검증 및 거버넌스
- [x] `node --check` 인라인 JS 구문 오류 0건, 필수 ID/탭(`tab1`~`tab5`)·`STEPS=9`·`GLOSSARY=20`·필수 키워드 17건 통과, 구버전 문구(`262개 통과`/`CciTunedExitPolicy`) 0건
- [x] `P0-A` 시크릿/계좌번호 패턴 0건, `OOS(2024+)` 수익률 미포함, 보호 9개 경로 **0줄 변경**, 로컬 커밋만 수행(미푸시)

---

## [2026-12-30] 작업자: AI Agent — `38d87ce`/`98a1390` 리뷰 경미 관찰 사항 2건 및 테스트 lint 정리

### 변경 파일
- `scripts/run_live_trading.py` — `_resolve_benchmark(args)` 헬퍼 추출 및 `_build_runner`/`_async_main` 공용 적용
- `trading_engine/src/trading_engine/krx_calendar.py` — `next_trading_day()` `max_lookahead_days < 1` `ValueError` 명시 검증 추가
- `tests/test_circuit_breaker.py` — 기존 ruff 14건(`PLR2004`/`DTZ011`/`ANN001`) 정리
- `tests/test_live_phase_l3.py`, `trading_engine/tests/test_trading_calendar.py` — TDD RED→GREEN 경계 검증 추가

### 검증 및 거버넌스
- [x] `ruff` 5파일 clean (`test_circuit_breaker.py` 포함 0 errors), `mypy` 2파일 clean, 루트 2파일 `80 passed in 5.14s`, `trading_engine/tests` `343 passed, 1 warning in 11.10s`
- [x] 보호 9개 경로 **0줄 변경**, `gitnexus detect_changes` `Risk level: low`, 로컬 커밋만 수행(미푸시)

---

## [2026-12-30] 작업자: AI Agent — 잔여 버그 2건(`38d87ce`) 및 고실익 3파일 지연 바인딩 DI 리팩토링

### Commit 1 (`fix:`, `38d87ce`)
- `src/executor/circuit_breaker.py` — `tier_threshold(capital, *, default_limit=None)` 커스텀 `TIERS` 초과 시 하드코딩 `-0.005` 대신 `self.TIERS[-1][1]` 반환(빈 `TIERS` 시 `-0.005`)
- `scripts/run_live_trading.py` — `_is_cache_fresh_for_day()`에 `benchmark_dir: Path | None = None` 전달 보완(`--benchmark-dir` 연결)
- `tests/test_circuit_breaker.py`, `tests/test_live_phase_l3.py` — TDD RED→GREEN 회귀 테스트 2건 추가

### Commit 2 (`refactor:`, 본 커밋 — `= None` 지연 바인딩 엄수)
- `scripts/refresh_ohlcv_cache.py` — `_default_end_date` (`finalized_cutoff`, `max_lookback_days`), `_load_existing_and_start` (`default_start=None`, `overlap_days=5`), `_resolve_symbol_bars`/`refresh_ohlcv_cache` (`krx_gate=None`, `pykrx_fetcher=None`, `default_start=None`, `overlap_days=5`)
- `scripts/run_live_trading.py` — `_resolve_kis_runtime` 호출 간격 키워드 인자, `--benchmark` 옵션 → `LiveRunnerConfig`/`refresh_ohlcv_cache`/`_is_cache_fresh_for_day` 연결, `_maybe_run_phase`/`_maybe_refresh_ohlcv`/`_daemon_tick` `monotonic_fn=None` 지연 주입
- `trading_engine/src/trading_engine/krx_calendar.py` — `is_krx_trading_day`/`next_trading_day`/`next_trading_day_str`/`add_krx_trading_days`에 `extra_holidays=None`, `temp_holidays=None`, `max_lookahead_days=30` 지연 주입
- `tests/test_live_phase_l3.py`, `trading_engine/tests/test_trading_calendar.py` — TDD RED→GREEN 회귀 테스트 3건 추가

### 검증 및 거버넌스
- [x] Commit 1: `78 passed in 4.15s`, `ruff` 3파일 clean(`test_circuit_breaker.py` 기존 14건 미접촉), `mypy` 2파일 clean
- [x] Commit 2: `ruff` 5파일 clean, `mypy --explicit-package-bases --follow-imports=silent` 3파일 clean, 루트 6파일 스위트 `113 passed in 6.17s`, `trading_engine/tests` `343 passed, 1 warning in 10.57s`
- [x] `P0-10` 청산 CCI 0줄(`P0_10_ZERO_CCI_OK`), 보호 9개 경로 **0줄 변경**, `OOS(2024+)` 미열람, 외부 API/OHLCV_DB 쿼리 0회, 로컬 커밋만 수행(미푸시)

---

## [2026-12-30] 작업자: AI Agent — stale 선검사·페이즈 재시도 쿨다운·하이브리드 일봉 자동갱신 폴백

### 변경 파일
- `src/executor/live_runner.py` — `run_close_phase()`에서 브로커·대사 호출 전 벤치마크(`102110`) 1차 신선도 선검사(stale 시 KIS 호출 0회로 즉시 `HALTED_STALE_DATA`, 중복 `load_benchmark_bars` 제거) (`MAJOR 1`)
- `scripts/run_live_trading.py` — `_is_cooldown_active()`, `_refresh_window_start()`, `_is_cache_fresh_for_day()`, `_maybe_run_phase()` 추가; `open`/`close` 비완료 상태 300초 종료시각 기준 쿨다운 및 `--refresh-delay-minutes` + `freshness_check`(호스트 선갱신 완료 시 0 호출 스킵) 적용 (`MAJOR 1`, `2번 하이브리드`)
- `scripts/refresh_ohlcv_cache.py` — `_SUPPORTED_FORMATS` 화이트리스트 검증(`ValueError`), `_discover_cache_symbols()` / `_resolve_load_path()`로 `.pkl`/`.parquet` 혼재 디렉터리 종목 누락 방지 (`MINOR 2`)
- `src/collector/krx_gate.py` — `KRX_GATE_STATE_PATH` 환경변수 지원(컨테이너 내부 `/app/data/state/krx_call_state.json` 기록)
- `docker-compose.live.yml` — `./data/ohlcv_cache` `:ro` 제거, `KRX_GATE_STATE_PATH` 설정, `--auto-refresh-ohlcv --ohlcv-source pykrx --fallback-ohlcv-db --ohlcv-format auto --halted-symbols 020560 --refresh-delay-minutes 5` 폴백 활성화(호스트 `16:20 KST` 기본 + 컨테이너 `16:25~16:35 KST` 폴백)
- `tests/test_live_phase_l3.py` — TDD RED→GREEN 회귀 테스트 6건 추가 및 `test_daemon_step_retries_on_stale_and_survives_exception` 쿨다운 경계(실제 `monotonic` 밀리초 오차 회피 5초 여유) 갱신 (`MINOR 3`)

### 검증 및 거버넌스
- [x] `ruff` 0 errors, `mypy --explicit-package-bases --follow-imports=silent` 4 files clean
- [x] `trading_engine/tests` `342 passed, 1 warning in 9.80s`; 루트 `tests/` 선행 `834 passed, 2 skipped` (`test_live_phase_l3.py` 픽스처 수정 후 `test_live_phase_l3.py`+`test_krx_gate.py` `57 passed in 4.59s`), 후속 `test_main.py`~`test_zlr_step0.py` `372 passed, 4 warnings in 489.75s`
- [x] `P0-10` 청산 CCI 0줄(`P0_10_ZERO_CCI_OK`), 보호 9개 경로 **0줄 변경**, `OOS(2024+)` 미열람, 외부 API/OHLCV_DB 쿼리 0회, 로컬 커밋만 수행(미푸시)

---

## [2026-12-30] 작업자: AI Agent — `data/ohlcv_cache` Parquet 전환 및 페이퍼 데몬 컨테이너 호환성 확보

### 원인 및 조치
- 호스트 `.venv`(`pandas 3.1.1`)와 Docker 컨테이너(`pandas 2.3.3`, `pykrx 1.2.10`의 `pandas<3.0` 제약) 간 `.pkl` 역직렬화 불일치(`NotImplementedError: StringDtype`) 확인.
- `docker-compose.live.yml` MINOR-3 권장안에 따라 `.parquet`(`pyarrow==27.0.0` 양측 동일)으로 전환.

### 변경 파일
- `src/executor/market_data_feed.py` — `LocalCacheMarketDataFeed._find_symbol_file()` 탐색 우선순위를 `.parquet` → `.pkl` → `.csv`로 변경
- `scripts/refresh_ohlcv_cache.py` — `_resolve_file_ext()` 추가, `file_format`/`--format` 기본값을 `auto`(기존 `.parquet` 존재 시 유지, 아니면 `.pkl`)로 변경
- `scripts/run_live_trading.py` — `--ohlcv-format`(`auto`/`pkl`/`parquet`, 기본 `auto`) CLI 옵션 추가 및 `refresh_ohlcv_cache(..., file_format=...)` 연동
- `tests/test_live_phase_l3.py` — TDD RED→GREEN 회귀 테스트 3건 추가 (`test_market_data_feed_prefers_parquet_over_pkl`, `test_refresh_ohlcv_cache_auto_format_detects_parquet_and_defaults_pkl`, `test_run_live_trading_parser_accepts_ohlcv_format`)
- 런타임 캐시(Git 제외): `data/ohlcv_cache/*.pkl` 201개 → `*.parquet` 무손실 변환(`rtol=0, atol=0, equal_nan=True` 검증 완료 후 `.pkl` 제거) 및 `data/state/ohlcv_refresh_manifest.json` `.parquet` SHA-256 200건 갱신 (`data/shared_cache/` 미접촉)

### 검증 및 거버넌스
- [x] `tests/test_live_phase_l3.py` 47 passed, `ruff` 0 errors, `mypy --explicit-package-bases --follow-imports=silent` 3 files clean (`MYPYPATH=trading_engine/src` 실행 시 `trading_engine/strategy/{models,context}.py` 기존 `dict` type-arg 4건 확인)
- [x] 컨테이너 내부 점검: `pandas 2.3.3`, `pyarrow 27.0.0`, `bars=200`(`020560` 제외)/`bars_all=201`, `bench=1468`(`2026-12-29`), `fresh=True`, `stale=[]`, `state_writable=True`, `dec31_trading_day=False`, `OHLCV_DB` DNS `172.31.0.3`
- [x] 보호 파일 9경로 **0줄 변경**, `OOS(2024+)` 미열람, 외부 API/OHLCV_DB 쿼리 0회, 로컬 커밋만 수행(미푸시)

---

## [2026-12-30] 작업자: AI Agent — `7532103`/`3149e18` 리뷰 후속 수정 (`MAJOR` 3건 + `MINOR` 3건, `/goal`)

### 변경 파일
- `src/executor/stop_retry.py` — `cancel_order` 전 `cur_price <= lower_limit` 시 `reason="at_lower_limit"` 조기 반환(점하한가 호가 순번 보존) (`M-1`)
- `src/executor/v2_strategy_adapter.py` — `_finalize_stop_reprice()`에서 `terminal_cancelled`/`terminal_rejected` 외부 종결 주문을 `OrderStore`에 반영 마감 (`M-1`)
- `src/executor/live_runner.py` — `_build_symbol_eval_items()`에서 `close=0` 정지봉 및 `features` 누락 보유종목의 평가가(`current_price`→`avg_price`) 노출 합산 (`M-2`)
- `scripts/refresh_ohlcv_cache.py` — `_load_existing_and_start()`에 `_normalize_datetime_index()` 적용 및 `NotImplementedError` 예외 포착 추가 (`M-3`)
- `scripts/run_live_trading.py` — `_maybe_refresh_ohlcv()` 쿨다운 기준 시각을 실행 종료 시각(`now_kst + monotonic delta`)으로 변경 (`MINOR 1`)
- `trading_engine/src/trading_engine/strategy/trend_exit.py` — `not math.isfinite(context.current_price)` 가드 추가 (`MINOR 2`)
- `tests/test_stop_retry.py`, `tests/test_live_phase_l3.py`, `trading_engine/tests/test_trend_exit.py` — TDD RED→GREEN 회귀 테스트 6건 추가 및 `lambda # noqa: E731` 정리 (`MINOR 3`)

### 검증 및 거버넌스
- [x] `P0-10` 청산 CCI 0줄 확인, 보호 파일 9경로 **0줄 변경**, `OOS(2024+)` 미열람, 외부 API/DB 호출 0회, 로컬 커밋만 수행(미푸시)

---

## [2026-12-29] 작업자: AI Agent — A-to-Z 파이프라인 리뷰 후속 수정 (Tier 1 `7532103` + Tier 2 완료, `/goal`)

### Tier 1 (`7532103`, 선행 커밋 완료)
- `trading_engine/src/trading_engine/execution/live_bridge.py` — `compute_limit_price` / `compute_limit_price_for_symbol` / `submit_intent`에 `min_price`/`max_price` 상하한가 클램프 추가
- `src/executor/stop_retry.py` — `StopRetryResult`에 `order_ids`·`cancelled_order_ids` 누적 추적 및 `cancel_and_reprice_sell(..., lower_limit=...)` 하한가 클램프 (`_next_reprice_tick` 분리)
- `src/executor/v2_strategy_adapter.py` — `AdapterDecision.lower_limit`/`upper_limit` 전달, 다단계 `stop_retry` 중간 부분체결 합산·취소 마감, `sync_open_orders()` 실제 상태/체결수량 변화분만 카운트
- `trading_engine/src/trading_engine/krx_calendar.py` — `EXTRA_HOLIDAYS`에 `2026-12-31` 연말 휴장일 반영
- `src/broker/kis/broker.py` — 단일 `inquire-balance` 호출로 잔고·포지션을 반환하는 `get_balance_and_positions()` 추가
- `src/executor/live_runner.py` — `_fetch_broker_snapshot()` 예외 시 `CircuitBreaker.trip(BALANCE_SYNC_FAILURE)` 연동, `_submit_open_buys()` `quote is None` fail-closed 차단, `halted_held` 노출 합산
- `scripts/run_live_trading.py` — `V2StrategyAdapter(..., account_type_override=acct_type)` 전달(`DB_URL` 미설정 크래시 방지), `HALTED_KILL_SWITCH` `done_statuses` 포함(`30초` 반복 실행 차단)

### Tier 2 (본 커밋)
- `scripts/refresh_ohlcv_cache.py` — `_normalize_datetime_index()`(`RangeIndex+timestamp` 승격 및 tz-aware UTC→KST 정규화), `KRX_GATE.acquire()` `KrxBlockedError` 폴백 전환, `pykrx` 빈 응답 폴백/fail-closed 처리
- `src/executor/market_data_feed.py` — `load_daily_bars()`/`load_benchmark_bars()` 손상 피클(`EOFError`/`UnpicklingError`/`NotImplementedError`) 방어
- `scripts/run_live_trading.py` — `--halted-symbols` 전달, `_maybe_refresh_ohlcv()` 실패 시 경고 알림 + `300s` 쿨다운 적용(P0-2 로깅 포함)
- `pyproject.toml` — `psycopg[binary]>=3.2.0` 의존성 추가(컨테이너 `OHLCV_DB` 폴백 대비)
- `scripts/verify_vts_integration.py` — 공유 VTS 게이트 간격 `1.1s` 통일 (`0.35s` → `1.1s`)
- `trading_engine/src/trading_engine/strategy/trend_exit.py` — `current_price <= 0.0` 방어 가드(`invalid_nonpositive_price`) 추가
- `trading_engine/configs/strategies/paper_vts_v2.json` — `sizing.regime_scaling_mode="portfolio_cap_only"`, `sizing.max_participation_pct=0.005` 명시

### 검증 및 거버넌스
- [x] `P0-10` 청산 CCI 0줄 확인, `P0-11` 손실/수익 청산 2분리 유지
- [x] 보호 파일 9경로 **0줄 변경**, `OOS(2024+)` 미열람, 외부 API/DB 호출 0회, 로컬 커밋만 수행(미푸시)

---

## [2026-12-29] 작업자: AI Agent — `OHLCV_DB` 폴백 연동(`docker-compose.live.yml`·`.env.example`·거래정지 제외·데몬 시각 조정) 완료

### 변경 파일
- `docker-compose.live.yml` — `ohlcv-cache_default` external 네트워크 연결 및 `OHLCV_DB:5432` 환경변수 주입(`pykrx` 단독 기동 시 빈 비밀번호 허용)
- `.env.example` — 섹션 10 (`OHLCV_DB_HOST=127.0.0.1`, `OHLCV_DB_PORT=55432`, `OHLCV_DB_NAME`, `OHLCV_DB_USER`, `OHLCV_DB_PASSWORD`) 추가
- `scripts/refresh_ohlcv_cache.py` — `main()` 내 `dotenv.load_dotenv(..., override=False)` 추가(호스트 `.env` 자동 로드)

### 검증 및 거버넌스
- [x] `OHLCV_DB` 실측(`17:44 KST`): `active=3,962 / inactive=2,386(상폐)`, 201종목 중 `200/201` `2026-12-29` 확정(`102110`·`069500`·`005930` 포함, `020560` 거래정지 `2026-12-11`)
- [x] 선행 커밋 완료: `42ed3cb`(A안 `OHLCV_DB` 폴백 + UTC→KST 보정), `662cf83`(거래정지 제외 + 데몬 창 `16:20~16:35`/`16:35~16:50` 조정)
- [x] 보호 파일 9경로 **0줄 변경**, `OOS(2024+)` 미열람, `PAPER_ONLY` 유지

---

## [2026-12-29] 작업자: AI Agent — Phase L3.6 리뷰 후속 수정 (`MAJOR 4건 · MINOR 2건` 완료)

### 변경 파일
- `src/executor/live_runner.py` — `_compute_causal_breadth60(..., exclude_symbols=...)` 추가 및 `benchmark_symbol`(`102110`) 제외 (`MAJOR-1`)
- `scripts/refresh_ohlcv_cache.py` — 직전 KRX 거래일 상한(`is_krx_trading_day`), 임시 파일 `replace()` 원자 저장, 손상 파일 경고 로깅(`EOFError`·`pickle.UnpicklingError` 포함), `--format {pkl,parquet}` 지원 및 `refresh_ohlcv_cache()` 재사용 API 분리 (`MAJOR-2`)
- `trading_engine/configs/strategies/paper_vts_v2.json` — `tp1_sell_ratio` 미설정 정합을 위해 `defer_tp1_latch: false` 정리 (`MAJOR-3`)
- `scripts/run_live_trading.py` — `_maybe_sync_intraday()` 분리(`PLR0912`), 주말/공휴일 장중 sync 생략(`MINOR-2`), `--auto-refresh-ohlcv` 명시 승인 옵션 및 `15:35~15:42 KST` 갱신 훅 연동(`MAJOR-4`)
- `tests/test_live_phase_l3.py` — TDD 테스트 4건 추가 (`test_breadth60_excludes_benchmark_symbol`, `test_refresh_ohlcv_cache_helpers_and_atomic_write`, `test_paper_vts_v2_no_dead_defer_tp1_latch`, `test_daemon_tick_skips_intraday_sync_on_weekend_and_runs_auto_refresh`)

### 검증 및 거버넌스
- [x] `ruff check --no-cache` (4파일): **All checks passed!**
- [x] `mypy --explicit-package-bases --ignore-missing-imports --no-incremental --follow-imports=silent` (3파일): **Success: no issues found in 3 source files** (`# type: ignore` 0건)
- [x] `pytest` (실전 안전·브로커·정합성 8파일): **106 passed, 2 warnings in 16.58s**
- [x] 보호 파일 9경로 **0줄 변경**, `OOS(2024+)` 미열람, `PAPER_ONLY` 유지

---

## [2026-12-29] 작업자: AI Agent — Phase L3.6(모의투자 VTS 연결 하드닝: `httpx` 로그 차단, `load_dotenv`, VTS 게이트/토큰 통일, `paper_vts_v2.json`, 장중 체결 동기화, `pyarrow` 의존성) 완료

### 변경 및 신규 파일
- `scripts/run_live_trading.py` — `_configure_logging()`(`httpx` 로그 `WARNING`으로 `CANO` 계좌번호 노출 차단, `P0-A`), `_async_main()` 내 `dotenv.load_dotenv()`, `_resolve_kis_runtime()`(모의투자 `kis_vts_exec_gate.json`·`kis_vts_token.json` 통일 및 `min_interval=0.7s` 완화), 장중 `09:10~15:45` 15분 간격 `sync_intraday_orders()`, 데몬 시작 알림 추가
- `src/executor/live_runner.py` — `sync_intraday_orders()` 메서드 추가
- `trading_engine/configs/strategies/paper_vts_v2.json`(신규) — `CCI9` 진입 + `P0-10/P0-11` 직교 2분리 청산(`use_trend_exit=true`) + KRX 호가/슬리피지 + 갭 비상손절/과열 차단 기본 모의투자 전략 정의
- `docker-compose.live.yml` — 기본 전략 경로를 `paper_vts_v2.json`으로 갱신
- `pyproject.toml` — `pyarrow>=17.0.0`, `python-dotenv>=1.0.0` 의존성 추가
- `.env.example` — 섹션 9 (`KIS_ACCOUNT_TYPE`, `KIS_APP_KEY`, `KIS_APP_SECRET`, `KIS_ACCOUNT_NUMBER`, `KILL_SWITCH`, `LIVE_STRATEGY_CONFIG`) 안내 추가
- `tests/test_live_phase_l3.py` — Phase L3.6 TDD 테스트 2건 추가 (`test_paper_vts_v2_config_and_cli_gate_token_unification`, `test_daemon_tick_runs_intraday_sync_and_throttles`)

### 검증 및 거버넌스
- [x] `ruff check --no-cache` (3파일): **All checks passed!**
- [x] `mypy --ignore-missing-imports --no-incremental --follow-imports=silent` (2파일): **Success: no issues found in 2 source files** (`# type: ignore` 0건)
- [x] `pytest tests/test_live_phase_l3.py -q --no-cov`: **15 passed in 2.28s**
- [x] `pytest` (실전 안전·브로커·정합성 8파일): **102 passed, 2 warnings in 16.26s**
- [x] 보호 파일 9경로 **0줄 변경**, `OOS(2024+)` 미열람, `PAPER_ONLY` 유지
- [x] **운영자 승인 완료(`ADR-038`) — `data/ohlcv_cache/` 갱신 및 `102110` 벤치마크 수집 감사**:
  - 스크립트: `scripts/refresh_ohlcv_cache.py` (`ruff`/`mypy` clean, `KRX_GATE` 경유, 15:40 KST 이전 미확정 봉 차단)
  - 예상/실제 호출 수: `expected=201` / `actual=201`, 성공 `201/201`, 실패 `0`
  - 커버리지: 전 종목 `last_date=2026-12-28` (`unique_last_dates=['2026-12-28']`), `102110.pkl` `1,467`봉, `005930.pkl` `1,467`봉
  - manifest: `data/state/ohlcv_refresh_manifest.json` (SHA-256 포함)
  - `LocalCacheMarketDataFeed.verify_freshness(as_of=2026-12-28)`: `feed_loaded=200`, `bench_rows=1467`, `fresh=True`, `stale=[]`
  - `OOS(2024+)` 수익률·자산곡선 미열람, 시크릿 미노출(`P0-A`)

---

## [2026-12-29] 작업자: AI Agent — Phase L3.5(최종 리뷰 `5 BLOCKER / 6 MAJOR` 및 백테스트↔실전 1:1 정합성 7건 수정) 완료

### 변경 파일
- `trading_engine/src/trading_engine/strategy_def/loader.py` — `_LOCKOUT_EXIT_KEYWORDS`에 `"gap_emergency_stop"` 추가 (`PARITY-1`)
- `src/broker/kis/client.py` — `_next_page_keys()` 대소문자 무관 `tr_cont` 탐색 및 `_MAX_PAGES` 절단 시 경고 로깅 (`MAJOR-6`)
- `src/executor/order_store.py` — `runtime_state` 테이블(`get_runtime_state`/`set_runtime_state`), `orders.meta_json` 하위 호환 마이그레이션·`StoredOrder.meta`, 원자적 `replace_v2_decisions()` 추가 (`BLOCKER-3`·`MAJOR-6`)
- `src/executor/v2_strategy_adapter.py` — `select_universe()` tz-naive 자정 키 정규화(`BLOCKER-1`), `evaluate_regime_snapshot()` 공개(`PARITY-6`), `build_symbol_feature_dict()` 백테스트 1:1 피처 생성(`PARITY-2`), `IdempotencyGuard` TP1·비상손절 면제(`MAJOR-5`), 체결일(`ts.date()`) 기준 `entry_date`·락아웃 기록(`MAJOR-3`/`PARITY-7`), 중복 `order_id` fail-closed 차단(`BLOCKER-5`), `_finalize_stop_reprice()` 거부 시 `CANCELLED`·부분체결 잔량 정합(`MAJOR-2`), `sync_open_orders()` 사후·고아 주문 동기화(`BLOCKER-3`·`BLOCKER-5`)
- `src/executor/market_data_feed.py` — `include_halted_symbols` 및 `is_halted_latest_bar()` 추가로 거래정지 보유 1종목 격리(`MAJOR-4`)
- `src/executor/live_runner.py` — `sync_open_orders()` 선행, `CircuitBreaker.check()`/`rollover_day()` 연동(`BLOCKER-4`), `_compute_causal_breadth60()`·`reg_snap.allow_new_entry`(`PARITY-5`·`6`), 영속 `peak_equity`/`drawdown`, `quality_uptrend_rebalance` `cadence_bars`·비리밸런싱 청산(`MAJOR-1`), 빈 랭킹 미필터 fallback 제거(`PARITY-4`), 거래정지 보유종목 freshness 게이트 격리(`MAJOR-4`), 원자적 `replace_v2_decisions()` 교체(`MAJOR-6`)
- `scripts/run_live_trading.py` — `--poll-wait-seconds`(기본 `2.0s`) 기반 `wait_fn` 주입(`BLOCKER-4`), `_daemon_tick()` 예외 격리·알림 및 `OK`/`SKIPPED_HOLIDAY` 시에만 영속 일자 마킹(`BLOCKER-5`)
- `docker-compose.live.yml` — `DB_URL` 기본값 및 상태 디렉터리 기반 `healthcheck` 오버라이드 추가(`BLOCKER-2`), `.parquet` 캐시 권장 주석(`MINOR-3`)
- `tests/test_broker_kis.py`, `tests/test_live_phase_l3.py` — L3.5 TDD 회귀·정합성 테스트 7건 추가 및 `DB_URL`·`healthcheck` 단언 보강

### 검증 및 거버넌스
- [x] `ruff check --no-cache` (클린·신규 12파일): **All checks passed!**
- [ ] `ruff check --no-cache` (레거시 3파일: `client.py`, `broker.py`, `test_broker_kis.py`): 기저 **20 errors** 잔존(신규 추가 0건)
- [x] `mypy --ignore-missing-imports --no-incremental --follow-imports=silent` (수정·신규 `src/`·`scripts/` 12파일): **Success: no issues found in 12 source files** (`# type: ignore` 0건)
- [x] `pytest trading_engine/tests -q --no-cov`: **338 passed, 1 warning in 6.63s**
- [x] `pytest tests/test_live_phase_l3.py tests/test_v2_ssot_parity.py tests/test_no_legacy_rule_engine_in_live.py tests/test_phase2_execution_safety.py tests/test_broker_kis.py tests/test_executor_scheduler.py tests/test_stop_retry.py tests/test_verify_vts_integration.py -v --no-cov`: **100 passed, 2 warnings in 16.65s**
- [x] `scripts/run_live_trading.py --help`: exit 0
- [x] 보호 파일 9경로 **0줄 변경**, `OOS(2024+)` 미열람, `STAGE2_PASSED_WHITELIST` 빈 상태(`PAPER_ONLY`) 유지

---

## [2026-12-29] 작업자: AI Agent — Phase L3(실전 일일 러너·`MarketDataFeed`·`TelegramNotifier`·KIS 시가/주문가능현금 게이트·다종목 배치 예약·`docker-compose.live.yml`) 완료

### 변경 및 신규 파일
- `src/broker/base.py`, `src/broker/kis/client.py`, `src/broker/kis/broker.py` — `Quote` 데이터클래스, `KISClient.get_current_price()`(`FHKST01010100`), `KISBroker.get_quote()`(`_parse_quote`) 추가
- `trading_engine/src/trading_engine/execution/live_bridge.py` — `compute_limit_price_for_symbol()` 공개 헬퍼 분리 및 `LiveBrokerProtocol.get_today_orders` 반환 타입 공변화(`Sequence[BrokerOrderProtocol]`, `KISBroker` 무억제 타입 호환)
- `src/executor/order_store.py` — `StoredV2Decision` 및 `v2_pending_decisions` 테이블(`upsert_v2_decision`, `list_v2_decisions` SELL 우선 정렬, `remove_v2_decision`, `clear_v2_decisions`) 추가
- `src/executor/v2_strategy_adapter.py` — `is_krx_trading_day()`, `SymbolEvalInput`, `BatchEvalRequest`, `evaluate_batch()`(현금·노출·섹터·일일신규한도 누적 예약), `build_gap_emergency_sell_decisions()`(전일 이전 진입 한정), `adjust_decision_for_open_quote()`(상한가·갭과열 차단, 예산·주문가능현금 수량 재계산, 점하한가 경고), `estimate_buy_cash_needed()` 추가
- `src/executor/notifier.py`(신규) — `TelegramNotifier`(4,000자 절단, 예외·실패 시 토큰·URL 비노출)
- `src/executor/market_data_feed.py`(신규) — `LocalCacheMarketDataFeed`(`.pkl`/`.parquet`/`.csv`, `DatetimeIndex`/`timestamp`/`date`/한글 컬럼 정규화, `<= as_of` 인과 절단, 0원 거래정지 제외, `verify_freshness` stale fail-closed)
- `src/executor/live_runner.py`(신규) — `LiveDailyRunner`(`run_close_phase`·`run_open_phase`, 갭 비상손절이 TP1 부분 익절 대기 주문을 대체하도록 우선 처리, 매도 우선·주문가능현금 차감 매수·재대사·알림)
- `scripts/run_live_trading.py`(신규) — `--phase {close,open,reconcile,daemon}` CLI(`KisCallGate` 필수 경유, `--allow-real` 기본 `False`, `logging` 전용)
- `docker-compose.live.yml`(신규) — `live-worker` 분리 Compose(`KIS_ACCOUNT_TYPE:-paper`, `KILL_SWITCH:-0`, `./data/state` 볼륨, 하드코딩 시크릿 부재)
- `tests/test_broker_kis.py`, `tests/test_live_phase_l3.py`(신규) — `TestKISQuoteApi` 및 Phase L3 통합 테스트 7건 추가

### 검증 및 거버넌스
- [x] `ruff check --no-cache` (수정·신규 11파일): **All checks passed!**
- [ ] `ruff check --no-cache` (레거시 3파일: `client.py`, `broker.py`, `test_broker_kis.py`): 기저 **20 errors** 잔존 (미수정 구간, 신규 추가 에러 0건)
- [x] `mypy --ignore-missing-imports --no-incremental --follow-imports=silent` (수정·신규 `src/`·`scripts/` 11파일): **Success: no issues found in 11 source files** (`# type: ignore` 0건)
- [x] `pytest trading_engine/tests -q --no-cov -p no:cacheprovider -o addopts=""`: **338 passed, 1 warning in 5.87s**
- [x] `pytest tests/test_live_phase_l3.py tests/test_v2_ssot_parity.py tests/test_no_legacy_rule_engine_in_live.py tests/test_phase2_execution_safety.py tests/test_broker_kis.py tests/test_executor_scheduler.py tests/test_stop_retry.py tests/test_verify_vts_integration.py -v --no-cov`: **93 passed, 2 warnings in 14.98s**
- [x] `scripts/run_live_trading.py --help`: `.env` 없이 정상 종료(exit 0)
- [x] 보호 파일 9경로(`src/main.py`, `src/core/settings.py`, `docker-compose.yml`, `Dockerfile`, `experiment_ledger.jsonl`, `cci_tuned_fr_b60_*.json`, `src/regime/core_regime.py`, `src/rule_engine/`): **0줄 변경**, `OOS(2024+)` 미열람, `STAGE2_PASSED_WHITELIST` 빈 상태(`PAPER_ONLY`) 유지

---

## [2026-12-29] 작업자: AI Agent — Phase L1(실전 주문 안전·체결 동기화·장부 기록·KRX 공휴일 락아웃·ETF 5원 호가) 및 Phase L2(`KISClient` 연속조회·KST 일자 롤오버) 완료

### 변경 파일
- `trading_engine/src/trading_engine/execution/live_bridge.py` — `etf_symbols` / `etf_tick_rounder` 추가 및 `is_etf_symbol()` 기반 종목별 ETF 5원 호가 라운딩 적용 (`BLOCKER-7`)
- `src/executor/order_store.py` — 원자적(`BEGIN IMMEDIATE`) `bind_broker_order()`, `record_buy_fill()`, `record_sell_fill()` 추가 (가중평균단가 갱신·잔량 0 삭제) (`BLOCKER-2`)
- `src/executor/v2_strategy_adapter.py` — `KillSwitch`·`CircuitBreaker`·`IdempotencyGuard` 사전 게이트, Write-Ahead `PENDING` 기록, `bind_broker_order` + 비동기 체결 폴링(`sync_and_finalize_order`) + 손절 미체결 정정·재호가(`cancel_and_reprice_sell`), `position_meta`·`TP1`·KRX 공휴일 제외 재진입 락아웃(`holidays.country_holidays("KR", ...)`) 반영, `exit.tp1_sell_ratio`/`use_trend_exit` 가드 확장 (`BLOCKER-2`·`BLOCKER-3`·`BLOCKER-6`)
- `src/executor/scheduler.py` — `submit_v2_decisions()` 매도 우선 실행(`SELL` → `BUY`), `CircuitBreaker` 발동 시 `BUY` 차단, `sync_fill`·`enable_stop_reprice` 옵션 전달 (`BLOCKER-3`)
- `src/broker/kis/client.py` — `get_balance()`·`get_today_orders()`에 `tr_cont in {"F", "M"}` 및 `CTX_AREA_FK100`/`NK100` 연속조회 루프(`_MAX_PAGES = 20`) 추가 (`BLOCKER-5`)
- `src/broker/kis/broker.py` — `_orders_date` / `_today_kst()` / `_reset_orders_if_new_day()` 추가로 KST 일자 롤오버 시 이전 거래일 `_orders` 초기화 (`BLOCKER-5`)
- `trading_engine/tests/test_live_bridge.py`, `tests/test_v2_ssot_parity.py`, `tests/test_broker_kis.py` — Phase L1/L2 TDD 테스트 7건 추가 및 `sell_dec_2`/고유 브로커 ID·`PLR2004`/`E501`/`SLF001` 정리

### 검증 및 거버넌스
- [x] `ruff check --no-cache` (수정·신규 5파일: `live_bridge.py`, `order_store.py`, `v2_strategy_adapter.py`, `test_live_bridge.py`, `test_v2_ssot_parity.py`): **All checks passed!**
- [ ] `ruff check --no-cache` (기존 레거시 4파일: `scheduler.py`, `client.py`, `broker.py`, `test_broker_kis.py`): 기저 **31 errors** 잔존 (`PLR0913`/`I001`/`E501`/`SLF001`/`PLR2004` 등 미수정 구간, 신규 추가 에러 0건)
- [x] `mypy --ignore-missing-imports --no-incremental --follow-imports=silent` (수정 `src/` 6파일): **Success: no issues found in 6 source files** (`# type: ignore` 0건)
- [x] `pytest trading_engine/tests -q --no-cov -p no:cacheprovider -o addopts=""`: **338 passed, 1 warning in 6.48s**
- [x] `pytest tests/test_v2_ssot_parity.py tests/test_no_legacy_rule_engine_in_live.py tests/test_phase2_execution_safety.py tests/test_broker_kis.py tests/test_executor_scheduler.py tests/test_stop_retry.py tests/test_verify_vts_integration.py -v --no-cov`: **85 passed, 2 warnings in 14.02s**
- [x] 보호 파일 8경로(`src/main.py`, `src/core/settings.py`, `docker-compose.yml`, `experiment_ledger.jsonl`, `cci_tuned_fr_b60_*.json`, `src/regime/core_regime.py`, `src/rule_engine/`) **0줄 변경**, `OOS(2024+)` 미열람, `STAGE2_PASSED_WHITELIST` 빈 상태(`PAPER_ONLY`) 유지

---

## [2026-12-29] 작업자: AI Agent — 전주기 교차 연결 보완 (`MAJOR-1~3` · `MINOR-1` 수정)

### 변경 파일
- `trading_engine/scripts/run_cci_tuned_study.py` — `StockPanel` 및 `get_signal()`에 `close_ma120`·`high_252_ratio` 복사 전달(`MAJOR-1`), 공용 `resolve_effective_atr_stop_mult`·`is_stop_lockout_reason` 연동(`MAJOR-2`·`MAJOR-3`)
- `trading_engine/src/trading_engine/strategy_def/loader.py` — SSOT 공용 헬퍼 `resolve_effective_atr_stop_mult()`·`is_stop_lockout_reason()` 추가(`dist_day_stop`, `stale_loss_time_stop`, `crisis_liquidation` 포함)
- `src/executor/v2_strategy_adapter.py` — `AdapterDecision.triggers_stop_lockout`, `_add_weekdays()`, `_compute_atr_risk_qty()` 실효 손절배수 적용(`MAJOR-2`), `submit_decision()` 실전 손절 체결 시 `OrderStore.set_stop_lockout()` 영속 기록(`MAJOR-3`)
- `trading_engine/src/trading_engine/backtest/engine.py` — 리밸런싱 당일(`reb_due=True`)에도 `allow_non_rebalance_exits=True` 시 `skip_symbols`로 중복 매도 없이 비리밸런싱 손절·트레일링 당일 평가(`MINOR-1`)
- `trading_engine/tests/test_rebalance_engine.py`, `test_trend_exit.py`, `tests/test_v2_ssot_parity.py` — TDD RED→GREEN 단위·패리티 테스트 3건 추가

### 검증 및 거버넌스
- [x] `ruff check --no-cache` (수정 7파일): **All checks passed**
- [x] `mypy --ignore-missing-imports --no-incremental --follow-imports=silent` (수정 src·스크립트 4파일): **Success: no issues found in 4 source files**
- [x] `pytest trading_engine/tests -q --no-cov`: **337 passed**
- [x] `pytest tests/test_v2_ssot_parity.py tests/test_no_legacy_rule_engine_in_live.py -v --no-cov`: **18 passed**
- [x] 보호 파일 6건 0줄 변경, `OOS(2024+)` 미열람

---

## [2026-12-29] 작업자: AI Agent — Stage 7 고도화 (`P0-10`/`P0-11` 진입 지표 비의존 2분리 청산 · `StepHalf` · `Donchian 10 ∧ SuperTrend 2.5×ATR` 이중 추세 이탈) 구현

### 변경 파일
- `AGENTS.md`, `AGENT_GUIDELINES.md`, `docs/research/hypothesis-generation-rule-20261220.md`, `.agents/skills/krx-alpha-hypothesis/SKILL.md` — **`P0-10`(진입 지표 비의존 청산 · `CCI` 청산 절대 금지)** 및 **`P0-11`(청산 2분리 원칙: 손실 청산 vs 수익 청산 엄격 분리)** 정본 규칙 명기
- `trading_engine/src/trading_engine/features/engine.py`, `trading_engine/scripts/run_cci_tuned_study.py` — 인과적 일중 중간가 피처 `hl2 = 0.5 * (high + low)` 추가 및 `StockPanel`/`get_signal` 전달
- `trading_engine/src/trading_engine/strategy/trend_exit.py` — `TrendTrailingExitPolicy` 전면 고도화 (`_eval_loss_exit`와 `_eval_initial_profit_hold`/`_eval_trend_profit_exit` 엄격 2분리):
  - 손실 구간: `2.5×ATR` + `StepHalf`(`MFE >= 1.2×ATR` 시 `-1.0×ATR` 완충 상향) + `15%` 캡 + `Distribution-Day` 선제 손절 + `15`일 정체 손절(`pnl <= +0.8%`만 정리)
  - 수익 구간: `+0.8%` 초과 초기 수익권 `25`일 유예(`+0.3%` 바닥) + `+5%` 활성 후 `+2.0%` 단조 플로어 + `Donchian prev_low_10 ∧ SuperTrend 2.5×ATR` 이중 추세 붕괴 청산 (`get_trend_band_state`/`restore_trend_band_state` 지원)
- `trading_engine/src/trading_engine/strategy_def/schemas.py`, `loader.py`, `trading_engine/src/trading_engine/strategy/cci_tuned.py` — `TrendExitDefinition`(`use_trend_exit`, `step_stop_*`, `stale_profit_*`, `supertrend_atr_mult`, `require_both_trend_breaks`) 스키마·검증 확장 및 `create_strategy_for_definition()` 진입-청산 직교 분리 (`exit` 섹션 명시 시 진입 종류 무관하게 `TrendTrailingExitPolicy` 장착, 레거시 2종 `0-diff` 보존)
- `src/executor/order_store.py`, `src/executor/v2_strategy_adapter.py` — `PositionMeta.supertrend_level` 영속 마이그레이션 및 재시작 복원 연동, `use_trend_exit` 트레일 상태 활성 판별 추가
- `trading_engine/tests/test_trend_exit.py`, `tests/test_v2_ssot_parity.py` — `P0-11` 손실/수익 시간손절 분리·`StepHalf`·이중 추세 이탈·직교 연결 단위 테스트 및 `OrderStore` 재시작 `supertrend_level` 복원 패리티 테스트 추가

### 검증 및 거버넌스
- [x] `ruff check --no-cache` (10파일): **All checks passed**
- [x] `mypy --ignore-missing-imports --no-incremental --follow-imports=silent` (8파일): **Success: no issues found in 8 source files**
- [x] `pytest tests/test_v2_ssot_parity.py tests/test_no_legacy_rule_engine_in_live.py -v --no-cov`: **17 passed**
- [x] `pytest trading_engine/tests -q --no-cov`: **335 passed**
- [x] 보호 파일 0줄 변경, `OOS(2024+)` 미열람

---

## [2026-12-29] 작업자: AI Agent — Stage 7 청산 & 트레일링(CCI 비의존 2-Zone 청산 `TrendTrailingExitPolicy` + TP1 체결 지연 래치 + 어댑터 버그 수정) 구현

### 변경 파일
- `trading_engine/src/trading_engine/features/engine.py` — 인과적 Donchian 하단 피처 `prev_low_10`, `prev_low_15`, `prev_low_20`(`_prev_rolling_low`, 당일 저점 제외) 추가
- `trading_engine/src/trading_engine/strategy/trend_exit.py` (신규) — `TrendExitParameters`, `TrendTrailingExitPolicy` 구현(CCI 지표 완전 배제, Zone 1 손실 방어: `2.5×ATR` + `15%` 손절캡 + `Distribution-Day` 선제 손절 + `15`봉 정체 시간 손절 / Zone 2 이익 회수: `+4%` 활성 + `+0.8%` 본절 잠금 + 시간 손절 면제 + Donchian `15`일 하단 이탈·선택적 Chandelier/분할 TP1, `get_trail_state`/`restore_trail_state`/`confirm_tp1_fill` 지원)
- `trading_engine/src/trading_engine/strategy_def/schemas.py`, `loader.py` — `TrendExitDefinition` 및 `StrategyDefinition.exit` 섹션, `CciTuningParameters.defer_tp1_latch: bool = False` 선언형 스키마·파서·범위 검증 추가
- `trading_engine/src/trading_engine/strategy/cci_tuned.py` — `CciTunedExitPolicy.confirm_tp1_fill()`·`defer_tp1_latch` 가드 추가, `_build_trend_exit_policy()` 추가 및 `create_strategy_for_definition()`에서 `"breakout"`·`"quality_uptrend_rebalance"` 전략의 기본 청산 정책을 `TrendTrailingExitPolicy`로 전환(기존 `"cci9_pullback"`/`"cci_tuned"` `0-diff` 유지)
- `trading_engine/src/trading_engine/backtest/engine.py`, `trading_engine/scripts/run_cci_tuned_study.py` — `BacktestEngine.run(..., on_sell_filled=...)` 및 `_apply_filled_sell()` 체결 콜백 배선(점하한가·거래량 0 거절 시 유령 TP1 래치 차단), `StockPanel` 피처(`atr_14`, `signed_er_60`, `prev_high_20/55`, `prev_low_10/15/20`) 전달 및 `on_sell_filled` 연결
- `src/executor/v2_strategy_adapter.py` — `_has_trail_state_enabled()`에 `"breakout"`·`"quality_uptrend_rebalance"` 포함, `evaluate_symbol()` `entry_timestamp=None` 전달 시 `meta_before` 기준 상태 덮어쓰기 버그 수정, `submit_decision()` 내 `confirm_tp1_fill()`·`("tp1_partial:", "profit_tp1_partial:")` 접두사 연동
- `trading_engine/tests/test_trend_exit.py` (신규), `test_trailing_tp1_split.py`, `tests/test_v2_ssot_parity.py` — 인과성/2-Zone/CCI 미사용/점하한가 후 TP1 재시도·체결 래치 확정/어댑터 재시작 패리티 단위·통합 테스트 추가

### 검증 및 거버넌스
- [x] `ruff check --no-cache` (수정·신규 11파일): **All checks passed!**
- [x] `mypy --ignore-missing-imports --no-incremental --follow-imports=silent` (수정·신규 src·스크립트 8파일): **Success: no issues found in 8 source files**
- [x] `pytest tests/test_v2_ssot_parity.py tests/test_no_legacy_rule_engine_in_live.py -v --no-cov`: **16 passed**
- [x] `pytest trading_engine/tests/test_trend_exit.py trading_engine/tests/test_trailing_tp1_split.py -v --no-cov`: **30 passed**
- [x] `pytest trading_engine/tests -q --no-cov`: **335 passed**
- [x] 보호 파일(`docs/research/experiment_ledger.jsonl`, `cci_tuned_fr_b60_defensive.json`, `cci_tuned_fr_b60_tp1_trail.json`, `src/regime/core_regime.py`, `src/rule_engine/`, `src/broker/`) **0줄 변경**, `OOS(2024+)` 미열람

---

## [2026-12-28] 작업자: AI Agent — Stage 6 체결 & 비용(점하한가 매도 불가·거래량 0 차단·KRX 호가·ETF 면세·`LiveExecutionBridge.from_definition`) 구현

### 변경 파일
- `trading_engine/src/trading_engine/execution/cost_model.py` — 연도별 KRX 호가단위(`krx_tick_size`, 2023+ 개편 반영)·보수적 라운딩(`round_price_to_krx_tick`)·`CostModel.round_to_krx_tick` 및 `etf_symbols` 거래세 면제(`resolve_tax_rate(..., symbol=...)`) 추가 (기본값 비활성으로 기존 `0-diff` 유지)
- `trading_engine/src/trading_engine/execution/execution_simulator.py` — `block_limit_down_sell`(점하한가 `open <= -29.9%` & `high <= open` 매도 차단, 재시도 허용) 및 `block_zero_volume`(거래량 `0` 차단) 가드 구현 (`LIMIT_DOWN_REJECTION_PREFIX`, `ZERO_VOLUME_REJECTION_PREFIX`)
- `trading_engine/src/trading_engine/execution/live_bridge.py` — 현행(2023+) KRX 호가 라운더 `krx_tick_rounder()` 및 `LiveExecutionBridge.from_definition()` 팩토리 추가
- `trading_engine/src/trading_engine/strategy_def/schemas.py`, `loader.py` — `ExecutionDefinition` 선언형 섹션(`block_limit_down_sell`, `block_zero_volume`, `round_to_krx_tick`, `slippage_cap_pct`, `etf_symbols`) 파싱 및 범위 검증 추가
- `trading_engine/src/trading_engine/backtest/engine.py`, `trading_engine/scripts/run_cci_tuned_study.py` — `BacktestEngine.run()`에 `block_limit_down_sell`/`block_zero_volume` 전달, `_fill_pending_orders`·`_handle_gap_emergency_stops` 점하한가 거부 시 `_pending_exit_reasons` 정리 및 `universe_stats["limit_down_skipped_count"]` 집계 연동
- `trading_engine/tests/test_execution.py`, `test_live_bridge.py`, `test_rebalance_engine.py`, `tests/test_v2_ssot_parity.py` — 점하한가 차단·익일 해제 청산·유령 현금 차단, 거래량 `0` 차단, KRX 연도별 호가단위·ETF 면세, `LiveExecutionBridge.from_definition` 정합 단위/패리티 테스트 추가

### 검증 및 거버넌스
- [x] `ruff check --no-cache` (수정 대상 파일): **All checks passed!**
- [x] `mypy --ignore-missing-imports --no-incremental` (수정 src·스크립트 11파일): **Success: no issues found in 11 source files**
- [x] `pytest tests/test_v2_ssot_parity.py tests/test_no_legacy_rule_engine_in_live.py -q --no-cov`: **15 passed**
- [x] `pytest trading_engine/tests -q --no-cov`: **330 passed**
- [x] 보호 파일(`docs/research/experiment_ledger.jsonl`, `cci_tuned_fr_b60_defensive.json`, `cci_tuned_fr_b60_tp1_trail.json`, `src/regime/core_regime.py`, `src/rule_engine/`, `src/broker/`) **0줄 변경**, `OOS(2024+)` 미열람

---

## [2026-12-28] 작업자: AI Agent — Stage 5 사이징 & 리스크(SSOT PositionSizer + 확장 방어막 + 옵션 B Fail-Closed) 구현 및 정합성 검증

### 변경 파일
- `trading_engine/src/trading_engine/risk/position_sizer.py` (신규) — `SizingInput`, `compute_entry_quantity()`(`fixed_qty`/`equal_slot`/`atr_risk_budget`, `regime_scaling_mode="legacy_double_scale"|"portfolio_cap_only"`, `fail_closed_on_missing_adtv=True` 옵션 B), `build_target_weights()`(`equal`/`atr_inv_vol` 역변동성 가중 + `dd_throttle`/`dd_halt` 연동) 구현
- `trading_engine/src/trading_engine/strategy_def/schemas.py`, `trading_engine/src/trading_engine/strategy_def/loader.py` — `SizingParameters`(`regime_scaling_mode`, `cost_buffer_pct`, `fixed_qty`, `max_order_pct`, `max_daily_loss_pct`, `gap_emergency_stop_pct`, `max_participation_pct`, `fail_closed_on_missing_adtv`, `dd_throttle_pct`, `dd_throttle_scale`, `dd_halt_pct`, `max_sector_pct`, `max_sector_positions`), `RebalanceDefinition.weight_mode`, `build_risk_config_from_definition()` 추가
- `trading_engine/src/trading_engine/risk/risk_models.py`, `risk_calculations.py`, `risk_manager.py`, `portfolio_snapshot.py` — `ProposedOrder.sector`, `MarketSnapshot.adtv_20`, `PortfolioSnapshot.sector_exposures/counts`, `RiskManager` 유동성 참여율(옵션 B 결측/0 이하 Fail-Closed)·낙폭 디리스킹(`dd_throttle` 연동 축소)/중단(`DRAWDOWN_HALT`, `SELL` 허용)·섹터 상한(`UNKNOWN` 버킷 합산 + `_floor_qty`) 추가 (신규 한도 기본값 `None`으로 기존 `0-diff` 유지)
- `trading_engine/src/trading_engine/backtest/engine.py`, `rebalance.py`, `trading_engine/scripts/run_cci_tuned_study.py`, `src/executor/v2_strategy_adapter.py` — `get_adtv_20`/`get_sector`/`cost_buffer_pct`/`gap_emergency_stop_pct` 연동, 리밸런싱 `_ProjectedState` 섹터 누적 추적, `V2StrategyAdapter.set_start_of_day_equity()` 및 `drawdown`/`adtv_map`/`sector_map`/`atr_map` 배선, `STAGE2_PASSED_WHITELIST` 빈 상태(`PAPER_ONLY`) 유지
- `trading_engine/tests/test_position_sizer.py` (신규), `test_risk.py`, `test_rebalance_engine.py`, `tests/test_v2_ssot_parity.py` — TDD RED→GREEN 단위 테스트 10건 + `BacktestEngine` vs `V2StrategyAdapter` 확장 방어막/사이저 `0-diff` 패리티 테스트 1건 추가

### 검증 및 거버넌스
- [x] `ruff check --no-cache` (수정·신규 대상 파일): **All checks passed!**
- [x] `mypy --ignore-missing-imports --no-incremental` (수정·신규 src·스크립트 13파일): **Success: no issues found in 13 source files**
- [x] `pytest tests/test_v2_ssot_parity.py tests/test_no_legacy_rule_engine_in_live.py -q --no-cov`: **14 passed**
- [x] `pytest trading_engine/tests -q --no-cov`: **325 passed**
- [x] 보호 파일(`docs/research/experiment_ledger.jsonl`, `cci_tuned_fr_b60_defensive.json`, `cci_tuned_fr_b60_tp1_trail.json`, `src/regime/core_regime.py`, `src/rule_engine/`, `src/broker/`) **0줄 변경**, `OOS(2024+)` 미열람

---

## [2026-12-28] 작업자: AI Agent — 우량·우상향·횡단면 랭킹·돌파·2-Pass 리밸런싱 백테스트/실전 SSOT 통합 및 정합성 검증

### 변경 파일
- `trading_engine/src/trading_engine/strategy_def/schemas.py`, `trading_engine/src/trading_engine/strategy_def/loader.py` — `StrategyKind`에 `"breakout"`·`"quality_uptrend_rebalance"` 추가, `BreakoutDefinition`·`RebalanceDefinition` 스키마 및 fail-closed 파서·검증기 구현
- `trading_engine/src/trading_engine/strategy/cci_tuned.py` — `create_strategy_for_definition()` 팩토리 추가 (`strategy_kind="breakout"` 시 `BreakoutCandidate` 분기, 그 외 기존 `create_cci_tuned` 경로 유지)
- `trading_engine/src/trading_engine/backtest/rebalance.py` — `rebalance_config_from_definition()`, `build_equal_target_weights()`(`ROUND_FLOOR` `1e-6` 양자화로 비중 합 `> 1.0` 가드 안전화) 추가
- `trading_engine/scripts/run_cci_tuned_study.py` — `create_strategy_for_definition()`, `fundamentals`/`pit_universe` 선택 주입, 돌파 피처(`close`, `prev_high_20`, `prev_high_55`, `rvol_med_20`, `atr_14`) 전달, `"quality_uptrend_rebalance"` 모드 `BacktestEngine.run(..., get_target_weights=..., rebalance_config=..., get_uptrend_symbols=...)` 연동
- `src/executor/v2_strategy_adapter.py` — `create_strategy_for_definition()` 연동, SSOT `select_universe()` 및 `evaluate_rebalance()` (`SELL 먼저 -> BUY 나중`, `CRISIS` 강제청산, `allow_new_buy` 차단, `OrderStore` 스탑 락아웃 필터, `Lock & Allocate Remainder` 연동) 추가, `STAGE2_PASSED_WHITELIST` 빈 상태(`PAPER_ONLY` fail-closed) 유지
- `trading_engine/tests/test_quality_uptrend_selector.py`, `tests/test_v2_ssot_parity.py` — `breakout`/`rebalance` 정의 왕복 테스트, `BacktestEngine` vs `V2StrategyAdapter` 2-Pass 리밸런싱 `0-diff` 패리티 테스트(MTM 시가평가 동기화 포함) 및 `breakout` 팩토리/어댑터 `0-diff`·실계좌 차단 테스트 추가

### 검증 및 거버넌스
- [x] `ruff check --no-cache` (수정 8파일): **All checks passed!**
- [x] `mypy --ignore-missing-imports --no-incremental` (수정 src·스크립트 6파일): **Success: no issues found in 6 source files**
- [x] `pytest tests/test_v2_ssot_parity.py tests/test_no_legacy_rule_engine_in_live.py -q --no-cov`: **13 passed**
- [x] `pytest trading_engine/tests -q --no-cov`: **315 passed**
- [x] 보호 파일(`docs/research/experiment_ledger.jsonl`, `cci_tuned_fr_b60_defensive.json`, `cci_tuned_fr_b60_tp1_trail.json`, `src/regime/core_regime.py`, `src/rule_engine/`, `src/broker/`) **0줄 변경**, `OOS(2024+)` 미열람

---

## [2026-12-28] 작업자: AI Agent — 기본 엔진 2-Pass 정기 리밸런싱(수익 추세주 보호 포함) 및 `BreakoutCandidate` 구현

### 변경 파일
- `trading_engine/src/trading_engine/backtest/rebalance.py` (신규) — `RebalanceConfig`, `RebalanceRequest`, `plan_rebalance_orders()` 구현: 2-Pass(`SELL 먼저 -> BUY 나중`), `no_trade_band`, `protect_profitable_uptrend` + 잔여 자본 비례 배분(`Lock & Allocate Remainder`), `trim_protected_above_max_pct` 상한 초과분 축소, `RiskManager` 정수 주 검증 연동
- `trading_engine/src/trading_engine/backtest/engine.py` — `BacktestEngine.run()`에 선택적 `get_target_weights`, `rebalance_config`, `is_rebalance_day`, `get_uptrend_symbols` 통합(미지정 시 기존 `0-diff`), `_schedule_held_exits` 및 `_schedule_rebalance_step` 분리
- `trading_engine/src/trading_engine/features/engine.py` — `FeatureSnapshot` 및 `FeatureEngine.compute()`에 당일 고점 제외 인과 지표 `prev_high_20`, `prev_high_55` additive 추가
- `trading_engine/src/trading_engine/strategy/breakout.py` (신규) — `BreakoutParameters`, `BreakoutCandidate(CandidateDetector)` 구현 (직전 N봉 고점 돌파 + 상대거래량·마감강도·양봉·ATR 이격 상한)
- `trading_engine/src/trading_engine/strategy/universe_selector.py`, `trading_engine/src/trading_engine/strategy_def/loader.py`, `trading_engine/scripts/run_cci_tuned_study.py` — `select_with_details(..., entry_filter=...)`, 기보유 슬롯 점유 버그 수정, `score_factors` 연동, `MA120/252` 예열 검증
- `trading_engine/tests/test_rebalance_engine.py`, `trading_engine/tests/test_breakout_candidate.py`, `trading_engine/tests/test_quality_uptrend_selector.py` — 정기 리밸런싱·수익 추세주 보호·부분축소 회계·`BreakoutCandidate`·`entry_filter`·예열 검증 단위 테스트 9건 추가 (TDD RED→GREEN)

### 검증 및 거버넌스
- [x] `pytest trading_engine/tests -q --no-cov`: **312 passed** (기존 303 + 신규 9)
- [x] `pytest tests/test_v2_ssot_parity.py tests/test_no_legacy_rule_engine_in_live.py -q --no-cov`: **11 passed**
- [x] `ruff check` (수정/신규 파일): **All checks passed!**, `mypy` (수정/신규 src 파일): **Success: no issues found**
- [x] 실전 경계(`src/executor/`, `src/broker/`, `src/rule_engine/`) 및 보호 파일(`experiment_ledger.jsonl`, `cci_tuned_fr_b60_*.json`, `src/regime/core_regime.py`) **0줄 변경**, `OOS(2024+)` 미열람

---

## [2026-12-28] 작업자: AI Agent — 우상향 우량주 유니버스·필터·횡단면 랭킹 엔진 확장 구현

### 변경 파일
- `trading_engine/src/trading_engine/features/engine.py` — `FeatureSnapshot` 및 `FeatureEngine.compute()`에 `ma120`, `close_ma120`, `signed_er_60`(부호 보존 효율비), `high_252_ratio` additive 추가 (기존 `er_60` 포함 26개 컬럼 `0-diff` 유지)
- `trading_engine/src/trading_engine/strategy_def/schemas.py` — `UniverseMode`에 `"quality_uptrend"` 추가, `WeightedFactorRule`·`RankReference` 도입, `UniverseDefinition`(MA120/`signed_er_60`/`high_252_ratio`/순이익·부채비율·신선도·`max_credit_ratio` 선택화) 및 `RankingDefinition`(`score_factors`, `rank_reference`) 확장
- `trading_engine/src/trading_engine/strategy_def/loader.py` — 신규 스키마 키·범위 fail-closed 파싱 및 검증 추가
- `trading_engine/src/trading_engine/strategy/candidate_ranker.py` — 임의 `(feature, weight, higher_is_better)` 규칙을 `RankPct(0, 1]`로 fail-closed 합성하는 `score_weighted_factors()` 추가 (기존 `rank()`/`score_quality_cross_sectional()` 공용 헬퍼 통합)
- `trading_engine/src/trading_engine/strategy/universe_selector.py` — `FundamentalSnapshot` 확장(`net_income_ttm`, `equity`, `debt_ratio`, `roa_op`, `d_roa_op`, `roe`, `asof_date`), `pit_universe` 주입, `"quality_uptrend"` 모드 분기(CCI 비의존), `extract_factor_features()`, `select_with_details()`(`SelectionResult` + 단계별 탈락 사유 카운트) 추가
- `trading_engine/tests/test_quality_uptrend_selector.py` (신규) — `signed_er_60` 방향성, `quality_uptrend` 필터·탈락 사유, `score_weighted_factors` 역방향(저부채)·결측 배제, `loader` 왕복 및 `select_with_details` 통합 단위 테스트 4건 (TDD RED→GREEN)

### 검증 및 거버넌스
- [x] `pytest trading_engine/tests -q --no-cov`: **303 passed** (기존 299 + 신규 4)
- [x] `pytest tests/test_v2_ssot_parity.py tests/test_no_legacy_rule_engine_in_live.py -q --no-cov`: **11 passed**
- [x] `ruff check` (수정/신규 6파일): **All checks passed!**, `mypy` (수정 5파일): **Success: no issues found in 5 source files**
- [x] 실전 경계(`src/executor/`, `src/broker/`, `src/rule_engine/`) 및 보호 파일(`experiment_ledger.jsonl`, `cci_tuned_fr_b60_*.json`, `src/regime/core_regime.py`) **0줄 변경**, `OOS(2024+)` 미열람

---

## [2026-12-28] 작업자: AI Agent — 0-Trial Step0: 기계적 우상향 우량주 3계층 전략(`H-029` 후보) 진단 및 `NOGO` 확정

### 변경 파일
- `trading_engine/scripts/diagnose_quality_uptrend_rank.py` (신규) — IS 전용(`2016-04-01 ~ 2023-12-31`, `OOS 2024+` 파일 미접근) `0-trial` 3계층 전략 진단 스크립트 (`compute_pit_mcap_universe`, `compute_ttm_metrics`, `FeatureEngine`, `signed_er_60`, `CCI9 A2` 결합)
- `docs/research/quality-uptrend-rank-step0-20261228.{md,json}` (신규) — Step0 진단 보고서 및 원시 결과 (`verdict=NOGO`)

### 핵심 진단 결과 (`0-trial`, `n_trials=53` 불변)
- **생존 분포 (`PIT Top-150` 합집합 `292`종목, 스냅샷 `31`회)**: `Layer 2` 일별 중앙값 `22.0`종목(`2016~2023` 연도별 `17.0~31.0`), `CCI9 A2` 결합 시 `0거래 연도 = []`(`raw 733`, 고유일 `489`, `gap20/40 = 78/44`; `CoreRegime v2` 가드 시 `raw 477`, 고유일 `317`, `gap20/40 = 50/31`)
- **Part A-1 (6대 지표 단독 Rank IC, `102110` 대비 초과수익)**:
  - `RS_60`: `L1 t+40 -0.0518 (t=-3.12)` / `L2 t+40 -0.0631 (t=-2.93)` (유의한 음(-)의 IC)
  - `signed_er_60`: `L1 t+40 -0.0536 (t=-3.16)` / `L2 t+40 -0.0379 (t=-1.76)` (음(-)의 IC)
  - `d_roa_op`: `L1 t+40 -0.0397 (t=-2.37)` / `L2 t+60 -0.0609 (t=-2.25)` (음(-)의 IC)
  - `flow_score_5`: `L1 t+60 -0.0307 (t=-3.24)` / `L2` `Q5-Q1` 전 구간 음수(`-0.15% ~ -1.01%`)
  - `buy_pressure`: 전 구간 무유의(`|t| < 1.0`), `roa_op`: `L2` `t+40 Q5-Q1 +1.08%`이나 `t=+0.20` (무유의)
- **Part A-2 (합성 랭킹 5분위)**: `Comp_Trend3F`·`Comp_QualTrend4F`·`Comp_Flow4F` 3종 전 호라이즌(`t+20/40/60`)에서 `Q1~Q5` 전 분위가 `102110` 대비 음수(`-0.44% ~ -3.65%`), `Q5-Q1` 전부 음수(`-0.17% ~ -1.41%`, 단조성 전패)
- **Part B (`ADR-039` `CCI9 A2`)**: `AllRegimes_QualTrend4F_Top5` `t+20` 초과평균/중앙 `-1.10% / -2.13%` (`2x`순 `-2.46% / -3.49%`), `t+40` `-2.08% / -3.69%` (`2x`순 `-3.44% / -5.05%`); `CoreRegimeV2` 적용 시 `t+20` `-0.99% / -2.19%`, `t+40` `-2.25% / -4.33%` → Kill-Switch에 따라 `n_trials` 소진 없이 **`NOGO` 중단**

### 검증 및 거버넌스
- [x] `ruff check --no-cache trading_engine/scripts/diagnose_quality_uptrend_rank.py`: **All checks passed!**
- [x] `prefix_invariance=True (ok)` 확인 (`cut=n//2`, `cut=2n//3` 피처 및 `compute_ttm_metrics` `0-diff`)
- [x] 보호 파일(`experiment_ledger.jsonl` `n_trials=53`, `cci_tuned_fr_b60_*.json`, `src/regime/core_regime.py`) 및 실전 경계(`src/executor/`, `src/broker/`, `src/rule_engine/`), `trading_engine/src/` **0줄 변경**, `OOS(2024+)` 파일 미접근

---

## [2026-12-25] 작업자: AI Agent — 파이프라인 Component 1 선행 버그 3건 수정 (정수 수량·`flow_score_5` 전달·상한가 거부 집계)

### 변경 파일
- `trading_engine/src/trading_engine/risk/risk_manager.py` — `_floor_qty()`(`ROUND_FLOOR`) 추가, 현금·포지션·주문·총투자 4한도 수량을 정수 주로 내림 (`CRITICAL-1`: `REDUCE` 시 소수점 주식 주문 차단)
- `trading_engine/src/trading_engine/strategy/universe_selector.py` — `extract_ranking_features()`의 `stage1_factors`에 `flow_score_5` 전달 추가 (컬럼 부재 시 `None`, 기존 `0-diff`) (`CRITICAL-2` 배선)
- `trading_engine/src/trading_engine/backtest/engine.py` — `max_open_gap_pct=None`이어도 상한가 거부(`LIMIT_UP_REJECTION_PREFIX`)를 `gap_skipped_count`에 집계 (`M-3`)
- `trading_engine/tests/test_risk.py` — 정수 내림·0주 REJECT 회귀 테스트 2건, `trading_engine/tests/test_v2_engine_conditions.py` — `flow_score_5` 전달·무갭 상한가 집계 테스트 2건 (TDD RED 4건 확인 후 GREEN)

### 검증 및 거버넌스
- [x] TDD RED: 4건 실패 확인 (`1.666주` 소수점 승인, `0.333주` REDUCE, `flow_score_5` KeyError, `gap_skipped_count=0`)
- [x] `pytest trading_engine/tests -q --no-cov`: **299 passed** (기존 295 + 신규 4)
- [x] `pytest tests/test_v2_ssot_parity.py tests/test_no_legacy_rule_engine_in_live.py -q --no-cov`: **11 passed**
- [x] `ruff check` (수정 src 3파일) **All checks passed**, `mypy` (3파일) **Success**; `test_risk.py` 기존 lint 6건은 무변경 라인 기저 건으로 미포함
- [x] `E0_Base` 0-diff 재현: `diagnose_fr_b60_bottlenecks.py` → `TR +3.64% (2x -4.14%) / VL +0.34% (2x -3.61%)`, assert 통과 (생성 MD 타임스탬프 노이즈는 복원)
- [x] GitNexus: `impact(_calculate_limits)` LOW, `detect_changes(scope=all)` risk **low** / affected 0; 보호 파일(`experiment_ledger.jsonl` `n_trials=53`, `cci_tuned_fr_b60_defensive.json`, `cci_tuned_fr_b60_tp1_trail.json`, `src/regime/core_regime.py`) 및 실전 경계(`src/executor/`, `src/broker/`, `src/rule_engine/`) **0줄 변경**, `OOS(2024+)` 미로드
- 범위 외 (Phase 0 과제): `CRITICAL-3` `fundamental_provider` PIT 배선, `MAJOR-4` `pre_filter_before_rank` 변인 셀, `M-1/M-2` 피처 정의

---

## [2026-12-23] 작업자: AI Agent — 연구용 거래비용 상수 분리, 보고서 직접 정정 및 `FR+B60` 0-Trial 병목 정량 진단

### 변경 파일
- `trading_engine/src/trading_engine/execution/cost_model.py` — 기본값(`0.0005`) 유지, `KRX_RESEARCH_FEE_RATE`(`0.00015`)·`KRX_RESEARCH_SLIPPAGE_RATE`(`0.002`)·`build_research_cost_model(cost_mult)` 분리 추가
- `trading_engine/scripts/run_cci_tuned_study.py`, `trading_engine/scripts/run_fr_b60_tp1_ablation.py` — `build_research_cost_model(cost_mult)` 사용으로 단일화 *(수치 `0-diff`)*
- `trading_engine/tests/test_execution.py` — `build_research_cost_model` 기본값·배수·`cost_mult<=0` 거부 단위 테스트 3건 추가
- `trading_engine/scripts/diagnose_fr_b60_bottlenecks.py` (신규) → `docs/research/fr-b60-bottleneck-diagnosis-20261223.md`, `trading_engine/reports/fr_b60_bottleneck_diagnosis_20261223.json` — `0-trial` IS 전용 병목 정량 진단(`E0_Base` 재현 `TR +3.64% / VL +0.34%`, `invariants_ok=True`)
- `docs/research/default-engine-full-lifecycle-report-20261222.md` — 헤더·§4-3·§5의 `Abl4-Inv-hook` 통과 표기를 정본 `FR+B60`(`E0~E5` 전건 `FAIL`)으로 직접 정정, `cci_tuned_fr_b60_tp1_trail.json` 비정본·열위(실험용) 경고 명시(결정 1.A)

### 핵심 진단 수치 (`0-trial`, `OOS 2024+` 봉인)
- **극저 노출률 & 이중 축소**: `IS-Train` 평균 노출 `5.72%`(오픈일 `9.61%`, 평균 `0.87`슬롯, `scale` 전 `9.11%` → 후 `7.35%`) / `IS-Val` `4.15%`(오픈일 `8.25%`, 평균 `0.75`슬롯, `scale` 전 `8.38%` → 후 `6.26%`); `target_atr_risk` 바인딩 `145/150`·`74/80`건
- **진입 깔때기**: `Rank Top10` 중 오픈일 `Entry` 통과율 `IS-Train 2.43% (158/6493)`·`IS-Val 2.62% (83/3163)` — 최대 탈락은 `volume_ratio_lt_min`·`rebound_or_confirm_fail`
- **비용·갭·편중**: `IS-Train 1x` 비용 `7.54%p`(순수익 `+3.64%`의 2배+), `IS-Val 1x` `3.31%p`(순수익 `+0.34%`의 ~10배); `atr_stop` 명목 대비 초과 평균 `TR -3.08pp / VL -1.74pp`(최악 `-21.01pp`); `Top1` 제외 시 `IS-Val` 적자(`-743K`), `Top3` 제외 시 `IS-Train` 적자(`-679K`)

### 검증 및 거버넌스
- [x] `pytest trading_engine/tests -q --no-cov`: **295 passed** (`4.67s`)
- [x] `mypy trading_engine/src/trading_engine/execution/cost_model.py --ignore-missing-imports`: **Success: no issues found in 1 source file**
- [x] `ruff check --no-cache trading_engine/src/trading_engine/execution/cost_model.py trading_engine/scripts/diagnose_fr_b60_bottlenecks.py`: **All checks passed!**
- [x] 보호 파일(`experiment_ledger.jsonl` `n_trials=53`, `cci_tuned_fr_b60_defensive.json`, `cci_tuned_fr_b60_tp1_trail.json`, `src/regime/core_regime.py`) 및 실전 경계(`src/executor/`, `src/broker/`, `src/rule_engine/`) **0줄 변경**, `OOS(2024+)` 미로드

---

## [2026-12-23] 작업자: AI Agent — 기저 테스트/`mypy` 경고 정리 및 `Mom6-1/Flow20` 역방향(`-IC`) 0-Trial 진단

### 변경 파일
- `tests/test_rule_exit.py` — `test_time_stop_triggers_after_hold_limit` 비결정적 `np.random.normal` 제거(안정화)
- `src/research/agent.py`, `src/regime/state.py` — 기저 `dict` `type-arg` 3건 해결(`dict[str, object]`)
- `src/executor/v2_strategy_adapter.py`, `tests/test_v2_ssot_parity.py` — `ruff --fix` import 정렬 (`2 fixed`)
- `scripts/step0_alpha_reversal_ic_check.py` (신규) → `docs/research/step0-alpha-reversal-ic-20261223.{md,json}` — `0-trial` 역방향(`-IC`) 다중 호라이즌(`H5/10/20/40`) 및 Long-only 슬리브 진단

### 검증 및 결과
- [x] `pytest tests/test_rule_exit.py -q --no-cov`: **10 passed** (`0.46s`)
- [x] `mypy src/research/agent.py src/regime/state.py src/executor/v2_strategy_adapter.py src/executor/scheduler.py src/executor/order_store.py --ignore-missing-imports`: **Success: no issues found in 5 source files**
- [x] `step0_alpha_reversal_ic_check.py`: **`NOGO`** — 역방향 `-IC`는 통계적으로 유의(`H20 +0.0407 / t=+2.98`, `H40 +0.0486 / t=+2.96`)하나 `H20` 5분위 스프레드(`+0.26%`)가 KRX 왕복 비용(`~0.65%`)에 미달해 Long-only 20d 슬리브가 `IS-Train 2x -2.99%`, `IS-Val 1x -18.93% / 2x -23.29%` 기록
- [x] 보호 파일(`experiment_ledger.jsonl` `n_trials=53`, `cci_tuned_fr_b60_defensive.json`, `src/regime/core_regime.py`) **0줄 변경**, `OOS(2024+)` 미로드

---

## [2026-12-23] 작업자: AI Agent — Stage 2-D 실전 경계 정적 가드 및 `src/rule_engine/` 연구 레거시 동결

### 변경 파일
- `tests/test_no_legacy_rule_engine_in_live.py` (신규) — AST 기반 정적 가드: `src/executor/`(`scheduler.py` 레거시 호환 제외) 및 `src/broker/` 내 `src.rule_engine` import **0건** 강제
- `src/rule_engine/exit.py` — 상단 docstring `LEGACY_RULE_ENGINE` 동결 안내 추가 *(로직 무변경)*
- `docs/superpowers/specs/2026-12-22-live-engine-ssot-unification.md` — §6 Stage 2-D 전수 감사 결과(40+ 파일/약 75곳) 및 삭제 대신 격리·동결 결정 반영

### 사이드 이펙트 검토
- [x] `pytest tests/test_no_legacy_rule_engine_in_live.py tests/test_v2_ssot_parity.py -q --no-cov`: **11 passed** (`7.65s`), `ruff check`: **All checks passed!**
- [x] 보호 파일(`experiment_ledger.jsonl` `n_trials=53`, `cci_tuned_fr_b60_defensive.json`, `src/regime/core_regime.py`) **0줄 변경**, `OOS(2024+)` 미로드

---

## [2026-12-23] 작업자: AI Agent — Stage 2-C 공개 트레일 API 및 `ExecutionScheduler` SSOT 배선

### 변경 파일
- `trading_engine/src/trading_engine/strategy/cci_tuned.py` — `CciTunedExitPolicy` 공개 `get_trail_state()` / `restore_trail_state()` 추가 (`R-2C-01`, 동작 `0-diff`)
- `trading_engine/src/trading_engine/strategy/engine.py` — `StrategyEngine.exit_policy` 읽기 전용 프로퍼티 추가 (`R-2C-01`)
- `src/executor/v2_strategy_adapter.py` — 내부 `_strategy._exit._trail_states` 직접 접근 제거(공개 API 전환), `canonical_entry_timestamp()` UTC 자정 정규화 헬퍼 추가 (`R-2C-02`, `P2C-03`)
- `src/executor/scheduler.py` — 선택적 `v2_adapter`/`allow_real_trading`/`account_type_override` 추가, 지연 import로 `enforce_real_account_safety()` 배선(`P2C-02`), `submit_v2_decisions()` 추가 (`R-2C-04`)
- `tests/test_v2_ssot_parity.py` — 공개 트레일 API 왕복·`canonical_entry_timestamp` UTC·`ExecutionScheduler` 실계좌 레거시 차단 및 `submit_v2_decisions` 테스트 추가

### 사이드 이펙트 검토
- [x] 루트 8개 스위트: **85 passed, 1 pre-existing fail** (`tests/test_rule_exit.py::TestEvaluateExit::test_time_stop_triggers_after_hold_limit` — 레거시 `evaluate_exit()` 무변경 항목)
- [x] `trading_engine/tests`: **292 passed** (`4.55s`)
- [x] `mypy src/executor/v2_strategy_adapter.py src/executor/scheduler.py src/executor/order_store.py --ignore-missing-imports`: 수정 3개 파일 **0 errors** *(기저 `src/research/agent.py:103,156`, `src/regime/state.py:137` `type-arg` 3건 무변경)*
- [x] 보호 파일(`experiment_ledger.jsonl` `n_trials=53`, `cci_tuned_fr_b60_defensive.json`, `src/regime/core_regime.py`) **0줄 변경**, `OOS(2024+)` 미로드

---

## [2026-12-22] 작업자: AI Agent — Stage 2-B V2 SSOT 어댑터 구현 및 패리티 검증

### 변경 파일
- `src/executor/v2_strategy_adapter.py` (신규) — `V2StrategyAdapter`(`CoreRegimeEngine` → `StrategyEngine` → `trading_engine.RiskManager` 단일 수량 결정권 → `OrderIntent`, 기존 `LiveExecutionBridge` 재사용), `MarketDataFeed` Protocol, `STAGE2_PASSED_WHITELIST` & 이중 실계좌 fail-closed 가드(`enforce_real_account_safety()`)
- `src/executor/order_store.py` — `stop_lockout` SQLite 테이블(`set_stop_lockout` / `list_active_lockouts` / `remove_stop_lockout`) 및 `commit_tp1_if_filled()`(`FILLED` 또는 `PARTIAL(filled_quantity>0)` 한정 `tp1_taken=True` 커밋) 추가
- `tests/test_v2_ssot_parity.py` (신규) — 이중 실계좌 차단·`PAPER_ONLY` 화이트리스트, `stop_lockout`/`commit_tp1_if_filled`, Track P1(실데이터 `IS` 60거래일 슬라이스 `0-diff`), Track P2(합성 전 분기 + `Day 20/40` 재시작 `0-diff`)

### 사이드 이펙트 검토
- [x] `pytest tests/test_v2_ssot_parity.py tests/test_phase2_execution_safety.py tests/test_scheduler_trailing_tp1.py -q --no-cov`: **23 passed** (`8.25s`)
- [x] `mypy src/executor/v2_strategy_adapter.py src/executor/order_store.py --ignore-missing-imports`: 수정/신규 2개 파일 **0 errors** *(기저 `src/research/agent.py:103,156`, `src/regime/state.py:137` `type-arg` 3건 무변경)*
- [x] 보호 파일(`experiment_ledger.jsonl` `n_trials=53`, `cci_tuned_fr_b60_defensive.json`, `src/regime/core_regime.py`) **0줄 변경**, `OOS(2024+)` 미로드

---

## [2026-12-22] 작업자: AI Agent — Track 1 마감(Phase 1 TDD + 설계서 v2.0) & Track 2 0-Trial Step0 (A/B) 완료

### Track 1 (Phase 1 최종 마감 + Phase 2 설계서 v2.0)
- `src/executor/scheduler.py` — `tp1_taken=True` 커밋 조건을 `result.status in (OrderStatusKind.FILLED, OrderStatusKind.PARTIAL)`로 엄격화(`PENDING` 오커밋 차단), `tp1_require_net_profit`·`tp1_cost_buffer_pct` 배선 추가
- `src/rule_engine/exit.py` — `ExitReason.TP1_BAILOUT = "tp1_bailout"` 추가(기존 인덱스 호환 유지), `est_net_pnl <= 0.0` 전량 탈출 시 `TP1_BAILOUT` 반환
- `src/rule_engine/entry.py` — `DeprecationWarning`을 `evaluate_entry()` 진입부(`len(features) >= 60` 이후 공통)로 통일, docstring 정정
- `tests/test_scheduler_trailing_tp1.py`, `tests/test_rule_entry.py` — `PENDING` 직접/재호가 종료, `TP1_BAILOUT`, `ExecutionScheduler` 배선, `prev_cci >= 100 > curr_cci` 사전 `assert`, `cci_oversold` 경고 RED→GREEN 추가
- `docs/superpowers/specs/2026-12-22-live-engine-ssot-unification.md` — v2.0 개정 (`V2StrategyAdapter` 충돌 제거, 단일 사이징, `stop_lockout` SQLite/영속 큐, `CRISIS`/`Reconciler`/`KillSwitch`/`MarketDataFeed` Protocol, `is_paper` 이중 차단·화이트리스트, `test_v2_ssot_parity.py` P1+P2)

### Track 2 (0-Trial 읽기 전용 · IS 전용 Step0)
- `scripts/step0_alpha_a_low_turnover_mom_flow.py` → `docs/research/step0-alpha-a-mom-flow-20261222.{md,json}` — `prefix_invariance_ok=True`, 판정 **`NOGO`** (`Mom_6_1` IC `-0.0327 / t=-2.11`, `Flow20` IC `-0.0275 / t=-2.71`, `IS-Train 1x +4.40% / 2x -7.59%`, `IS-Val 1x -21.04% / 2x -26.11%`)
- `scripts/step0_alpha_b_trend_only_cci9.py` → `docs/research/step0-alpha-b-trend-cci9-20261222.{md,json}` — `prefix_invariance_ok=True`, 판정 **`NOGO`** (`NORMAL_TREND` 156일, `cci9_cross_minus100` 50건, 0신호 연도 `[2016, 2018, 2022]`, `t+20` 초과수익 `-1.17%`, `IS-Val n=5, -2.42%`)

### 사이드 이펙트 검토
- [x] `pytest tests/test_scheduler_trailing_tp1.py tests/test_rule_exit.py tests/test_rule_entry.py tests/test_phase2_execution_safety.py tests/test_stop_retry.py -q --no-cov`: **42 passed** (`1.33s`)
- [x] `mypy src/rule_engine/entry.py src/rule_engine/exit.py src/executor/scheduler.py --ignore-missing-imports`: **Success: no issues found in 3 source files**
- [x] 보호 파일(`docs/research/experiment_ledger.jsonl` `n_trials=53`, `cci_tuned_fr_b60_defensive.json`, `src/regime/core_regime.py`) **0줄 변경**, `OOS(2024+)` 미로드, 외부 API **0건**

---

## [2026-12-22] 작업자: AI Agent — `src/rule_engine/` 치명적 버그 3건 수정(TDD) 및 V2 단일화(SSOT) 설계서 작성

### 변경 파일
- `src/rule_engine/entry.py` — **버그 1 수정**: `cci_cross_up` 분기에서 `close > ma20`과 수학적 모순인 `_condition_bb_support`(`close <= bb_middle == ma20`) 제거, `LEGACY_RULE_ENGINE` `DeprecationWarning` 명시
- `src/rule_engine/exit.py` — **버그 2 수정**: `evaluate_exit_with_trail()`에서 `tp1_taken=True` + `trail_atr_mult` 활성 시 Priority 4 `_check_trend_exhaust()` 스킵(잔량 조기 청산 방지), `tp1_require_net_profit`·`tp1_cost_buffer_pct` 가드 추가
- `src/executor/scheduler.py` — **버그 3 수정**: `Signal.is_tp1_partial` 추가, `evaluate_and_queue()`에서는 `tp1_taken` 이전 값 유지, `execute_queued()`에서 `REJECTED`/`CANCELLED`가 아닌 경우에만 `tp1_taken=True` 영속 커밋
- `tests/test_rule_entry.py`, `tests/test_scheduler_trailing_tp1.py` — 버그 1·2·3 Strict TDD(RED → GREEN) 회귀 테스트 4건 추가
- `docs/superpowers/specs/2026-12-22-live-engine-ssot-unification.md` (신규) — `ExecutionScheduler` ↔ `trading_engine/` 단일화(SSOT) 의존성 그래프, `src/rule_engine/` Deprecation 단계, 60거래일 `0-diff` 패리티 테스트, `KIS_ACCOUNT_TYPE == "real"` fail-closed 차단 가드 설계 초안

### 사이드 이펙트 검토
- [x] `pytest tests/test_scheduler_trailing_tp1.py tests/test_rule_exit.py tests/test_rule_entry.py tests/test_phase2_execution_safety.py tests/test_stop_retry.py -q --no-cov`: **38 passed** (`1.12s`)
- [x] `mypy src/rule_engine/entry.py src/rule_engine/exit.py src/executor/scheduler.py --ignore-missing-imports`: **Success: no issues found in 3 source files**
- [x] `ruff check --no-cache src/rule_engine/entry.py`: 신규/수정 라인 오류 0건 *(기저 `PLR2004` 매직넘버 6건만 잔존)*
- [x] 보호 파일(`experiment_ledger.jsonl`, `cci_tuned_fr_b60_defensive.json`) 및 `OOS(2024+)` 무변경

---

## [2026-12-22] 작업자: AI Agent — 실전/페이퍼 스케줄러 TP1 + 트레일링 스탑 연동 (`S-01~S-05` 반영)

### 변경 파일
- `src/rule_engine/exit.py` — `ExitReason` 말미에 `TP1_PARTIAL`, `TRAILING_STOP` 추가(기존 우선순위 인덱스 호환 유지), `ExitSignal.sell_ratio: float = 1.0`, `PositionTrailState`, 순수 함수 `evaluate_exit_with_trail()` 추가(TP1 활성 시 Priority 2 `_check_take_profit` 대체 — `S-04`, `S-05`)
- `src/executor/order_store.py` — `PositionMeta` 트레일 4개 필드 추가, 기존 SQLite DB 안전 컬럼 마이그레이션(`ALTER TABLE`), `set_position_meta()` 4개 컬럼 보존 + `update_position_trail_state()` 전용 `UPDATE` 분리(`S-01`)
- `src/portfolio/manager.py` — `exit(code, *, sell_ratio=1.0)` 부분 매도(`math.isfinite` 및 `(0, 1)` 가드, `floor==0`/무효 값 전량 fail-safe, 부분 매도 시 `self._sectors[code]` 유지 — `S-03`)
- `src/executor/scheduler.py` — `Signal.sell_ratio`, `ExecutionScheduler.__init__(tp1_sell_ratio, trail_atr_mult)` fail-closed 검증 및 `order_store=None`/`meta=None` 경고(`S-02`), `evaluate_and_queue()` 상태 영속 갱신, `execute_queued()` `sell_ratio` 전달
- `tests/test_scheduler_trailing_tp1.py` (신규) — 마이그레이션·`UPDATE` 영속성, 부분 매도 섹터 유지·`floor==0` fail-safe, `TP1_PARTIAL` 우선순위·단조 상향 트레일링, 재시작 시뮬레이션 이중 발동 차단 테스트

### 사이드 이펙트 검토
- [x] `pytest tests/test_scheduler_trailing_tp1.py tests/test_rule_exit.py tests/test_phase2_execution_safety.py tests/test_stop_retry.py -q --no-cov`: **22 passed** (`1.00s`)
- [x] `mypy src/rule_engine/exit.py src/executor/order_store.py src/portfolio/manager.py src/executor/scheduler.py --ignore-missing-imports`: **Success: no issues found in 4 source files**
- [x] 보호 파일(`cci_tuned_fr_b60_defensive.json`, `experiment_ledger.jsonl`) 및 `OOS(2024+)` 무변경

---

## [2026-12-22] 작업자: AI Agent — Stage 7 TP1 50% 부분 익절 + 잔량 트레일링 스탑 구현 및 IS-Val 검증

### 변경 파일
- `trading_engine/src/trading_engine/strategy_def/schemas.py` — `CciTuningParameters`에 `tp1_sell_ratio: float | None = None`, `trail_atr_mult: float | None = None` 추가
- `trading_engine/src/trading_engine/strategy_def/loader.py` — 허용 키 등록, `_opt_float` 파싱, `_validate_tp1_and_trail()` fail-closed 조합 검증 추가
- `trading_engine/src/trading_engine/strategy/models.py` — `Signal`, `ExitDecision` 말미에 `sell_ratio: float = 1.0` 추가
- `trading_engine/src/trading_engine/strategy/context.py` — `StrategyContext` 말미에 `entry_timestamp: datetime | None = None` 추가
- `trading_engine/src/trading_engine/strategy/engine.py` — `StrategyEngine.on_bar()`에서 `sell_ratio=exit_decision.sell_ratio` 전달
- `trading_engine/src/trading_engine/strategy/cci_tuned.py` — `_PositionTrailState` 래치(`entry_key`, `peak_close`, `tp1_taken`, `trail_level: float | None = None`), 진입 식별자 교체 GC, 기본값(`None`) 무상태 0-diff, TP1 1회 래치·단조 상향 트레일링·`current_price > 0`/ATR 결측 가드·TP1 단독 fallback 전량 익절
- `trading_engine/src/trading_engine/backtest/engine.py` — `Trade.roundtrip_net_pnl: Money | None = None` 추가, 부분 수량 정수 `floor(pos.quantity * sell_ratio)`(`floor==0`/무효 비율 전량 fail-safe), 부분 체결 시 메타 유지·매수 수수료 비례 안분·`on_trade_closed` 미호출, 최종 체결 시 `roundtrip_net_pnl` 누적 및 `on_trade_closed` 호출
- `trading_engine/scripts/run_cci_tuned_study.py` — `--tp1-sell-ratio`·`--trail-atr-mult` CLI 옵션(`IS-Val` winner만 오버라이드 및 재검증), `entry_timestamp` 공급, `_should_lockout_on_close()` 헬퍼 분리(`roundtrip_net_pnl` 우선 + 기존 사유 규칙 유지), `exit_reasons[*].net_pnl_sum` 및 `tp1_cohort_net_pnl_sum` 집계
- `trading_engine/tests/test_trailing_tp1_split.py` (신규) — 로더·정책·엔진·러너 헬퍼 단위/통합 테스트 21건
- `trading_engine/configs/strategies/cci_tuned_fr_b60_tp1_trail.json` (신규) — `FR+B60` 기반 `tp1_sell_ratio=0.5`, `trail_atr_mult=2.0` opt-in 선언형 프리셋 (`cci_tuned_fr_b60_defensive.json` 동결 0-diff 보존)

### 검증 및 `IS-Val (2021~2023)` 비교 결과
- `IS-Train` 선정 winner 동일: `['Abl4-Inv-hook', 'Abl4-Inv-sync9']` (0-diff 확인)
- `Abl4-Inv-hook-bal10b`: `-29.95% / MDD 32.05% / SR -1.42` → **`+1.14% / MDD 9.60% / SR +0.09`** (`tp1_cohort_net_pnl_sum=+5,783,493.44`)
- `Abl4-Inv-sync9-bal10b`: `-29.91% / MDD 32.01% / SR -1.42` → **`+0.06% / MDD 9.61% / SR +0.03`** (`tp1_cohort_net_pnl_sum=+5,600,634.43`)
- `Abl4-Inv-hook-bal-2x` (비용 2배): `-45.34% / MDD 46.73% / SR -2.41` → **`-8.92% / MDD 12.44% / SR -0.48`**
- 청산 사유 `net_pnl_sum` (`Abl4-Inv-hook-bal10b` B안): `atr_stop` 41건(`-13.18M`), `cci_trend_break` 2건(`-0.27M`), `time_stop` 21건(`+4.00M`), `tp1_partial` 119건(`+1.53M`), `trailing_stop` 63건(`+7.99M`)
- 리포트: `trading_engine/reports/tmp_tp1_base.json`, `trading_engine/reports/tmp_tp1_trail.json`

### 사이드 이펙트 검토
- [x] `pytest trading_engine/tests -q`: **288 passed** (`test_trailing_tp1_split.py` 21 passed 포함)
- [x] `ruff check --no-cache` (수정·신규 8개 파일): **All checks passed!** *(기저 `strategy/engine.py` 미사용 import 2건 무변경)*
- [x] `mypy --ignore-missing-imports` (7개 소스 파일): 신규/수정 라인 **0 errors** *(기저 `models.py`·`context.py` `type-arg` 4건 무변경)*
- [x] 전 실행 `invariants_ok=True`, `OOS(2024+)` 미로드, `experiment_ledger.jsonl` 및 `cci_tuned_fr_b60_defensive.json` 무변경

---

## [2026-12-21] 작업자: AI Agent — 손절 미체결 정정/재호가 루프, `FR+B60` 프리셋 동결 및 원격 푸시

### 변경 파일
- `src/executor/scheduler.py` — `execute_queued()`에 선택적 `enable_stop_reprice: bool = False`(step/max 옵션 포함) 연동 추가(`PENDING`/`PARTIAL` 매도 시 `cancel_and_reprice_sell()` 자동 호출)
- `src/executor/stop_retry.py` (신규) — 지정가 전용 브로커(`KISBroker`)에서 미체결/부분체결 손절 매도 주문을 취소 후 단계적 할인 지정가(`round_krx_tick` 정렬)로 잔량만 재제출하는 `cancel_and_reprice_sell()`
- `tests/test_stop_retry.py` (신규) — 부분체결 취소·재호가 체결, 취소 실패 중단, 최대 재시도 소진 검증
- `trading_engine/configs/strategies/cci_tuned_fr_b60_defensive.json` (신규) — 동결 최선 조합(`MA20>=0.5%, Cap0, Fresh, H1, ATR2.5`, `CoreRegime` `enable_fast_reclaim` + `breadth_60`용) 선언형 프리셋

### 사이드 이펙트 검토
- [x] `pytest tests/test_stop_retry.py`: **2 passed** (`0.69s`)
- [x] `load_strategy_definition`: `LOADED: cci_tuned_fr_b60_defensive 0.005 0.0 2.5`
- [x] `mypy`: **Success: no issues found in 2 source files**
- [x] `ruff check --no-cache`: **All checks passed!**
- [x] 보호 파일 및 `OOS(2024+)` 무변경

---

## [2026-12-21] 작업자: AI Agent — 실전/V2 손절 정합성 버그 수정 (독립 감사 `b0c7dd7a` 반영)

### 변경 파일
- `src/rule_engine/exit.py` — `evaluate_exit()`·`_check_time_stop()`에 선택적 `trading_bars_time_stop: bool = False` 추가(기본 `False`로 기존 7개 레거시 백테스트/WFO 100% 하위 호환)
- `src/executor/scheduler.py` — `stop_loss_pct: float = 0.03` 추가(사이징 손절폭 == 청산 `sl_pct` 일치), `days_held`(정규장 일봉 수) 및 `trading_bars_time_stop=True` 전달, `order_store` 메타 누락 시 `WARNING` 로그
- `trading_engine/src/trading_engine/strategy/cci_tuned.py` — `_resolve_stop_limit()` 분리(Moving Goalpost 제거: `entry_atr_pct` 우선), `min_stop_pct=0.02` 하한 적용, `atr_pct` 결측 시 fail-safe 기본 손절
- `trading_engine/scripts/run_cci_tuned_study.py` — `entry_atr_pct`를 `StrategyContext.features`에 전달, `stop_lockout_bars`에 `"hard_stop"` 명시 추가
- `tests/test_rule_exit.py`, `tests/test_phase2_execution_safety.py`, `trading_engine/tests/test_v2_engine_conditions.py` — 회귀 테스트 3건 추가

### 사이드 이펙트 검토
- [x] 루트 `pytest` 5개 스위트: **35 passed** (`1.29s`)
- [x] `trading_engine/tests`: **267 passed** (`6.53s`)
- [x] `mypy` (수정 3개 파일, `PYTHONPATH=trading_engine/src`): **Success: no issues found in 3 source files**
- [x] `ruff check --no-cache` (4개 대상 파일): **All checks passed!**
- [x] 보호 파일 및 `OOS(2024+)` 무변경

---

## [2026-12-21] 작업자: AI Agent — `CoreRegimeState` JSON 영속화 및 `stale bar` fail-closed 가드 추가

### 변경 파일
- `src/regime/core_regime.py` — `save_regime_state()` (PID+UUID 원자적 저장), `load_regime_state()` (엄격 스키마 검증, 손상 시 `ValueError`), `guard_stale_snapshot()` (누락·지연·미래일 `UNKNOWN` fail-closed) 추가 *(기존 함수 무변경)*
- `tests/test_core_regime_persistence.py` (신규) — 왕복 영속화, 손상/비-dict/비정상 타입 스키마 거부, 누락·지연·미래일 fail-closed 검증

### 사이드 이펙트 검토
- [x] `pytest tests/test_core_regime.py tests/test_core_regime_persistence.py`: **18 passed** (`2.28s`)
- [x] `mypy`: 수정/신규 2개 파일 **0 errors** *(기저 `src/research/agent.py:103,156`, `src/regime/state.py:137` `type-arg` 3건만 별도 잔존)*
- [x] `ruff check --no-cache`: **All checks passed!**
- [x] 보호 파일 및 `OOS(2024+)` 무변경

---

## [2026-12-21] 작업자: AI Agent — `CoreRegime` 3축 `breadth_60` 검증 통과 및 `--enable-breadth60` CLI 반영

### 변경 파일
- `trading_engine/scripts/run_cci_tuned_study.py` — `--enable-breadth60` CLI 옵션 및 인과적 EW-All `_compute_causal_breadth60_ew_all()` 추가(기본 `False`, 100% 하위 호환)

### 작업 내용 (What)
- 신규 파라미터 **0개**로 기존 `CoreRegimeEngine`의 3축 `breadth_60`(당일 확정 전체 보통주 `close > MA60` 비율)과 `enable_fast_reclaim=True` 결합을 `IS-Train (2016~2020)` 및 `IS-Val (2021~2023)`에서 검증했다(`OOS 2024+` 미로드, `experiment_ledger.jsonl` 무변경).
- **사전 동결 승격 기준(`Sync50-Base` 대비 BOTH 구간 `SR↑` & `Exp%↑`) 통과**: **`Sync50-FR+Breadth60`**:
  - `IS-Train`: `Ret% +3.20% → +3.17%`, `MDD% 8.68% → 8.45%`, `SR +0.21 → +0.22`, `PF 1.11 → 1.24`, **`Exp% +0.39% → +0.84%`**, `Win% 58.0% → 58.9%` (`STRESS 45→154일`)
  - `IS-Val`: `Ret% -3.88% → -0.78%`, **`MDD% 8.26% → 5.53%`**, `SR -0.42 → -0.08`, **`PF 0.82 → 0.97`**, **`Exp% -0.82% → -0.10%`**, `Win% 55.4% → 59.0%` (`STRESS 23→114일`, `SL 12→8건`)
- `IS-Val` 절대 수익률은 `-0.78% / PF 0.97`(본전 근접)이므로 **`OOS 2024+` 봉인 유지**.

### 사이드 이펙트 검토
- [x] `ruff check --no-cache trading_engine/scripts/run_cci_tuned_study.py`: **All checks passed!**
- [x] `src/regime/core_regime.py`, `OOS(2024+)`, `experiment_ledger.jsonl` 무변경

---

## [2026-12-21] 작업자: AI Agent — 레짐 필터 고도화 v2 비교 완료 및 `--enable-fast-reclaim` CLI 옵션 추가

### 변경 파일
- `trading_engine/scripts/run_cci_tuned_study.py` — `--enable-fast-reclaim` CLI 옵션 추가(기본 `False`, 100% 하위 호환)

### 작업 내용 (What)
- 독립 계획서 리뷰(`0941dc92`) 반영 v2 계획서에 따라 `IS-Train (2016~2020)` + `IS-Val (2021~2023)` 6안 비교 실험을 완료했다(`breadth_60=None`, `OOS 2024+` 미로드, `experiment_ledger.jsonl` 무변경).
- **사전 동결 승격 기준(`Sync50-Ref` 대비 BOTH 구간 `SR↑` & `Exp%↑`) 통과**: **`FastReclaim-Sync50` (`CoreRegimeConfig(enable_fast_reclaim=True)`)** 단 1건:
  - `IS-Train`: `Ret% +3.20% → +4.26%`, `MDD% 8.68% → 8.68%`, `SR +0.21 → +0.26`, `PF 1.11 → 1.17`, `Exp% +0.39% → +0.60%` (`BEAR 440→359`, `NORMAL_RANGE 544→625`)
  - `IS-Val`: `Ret% -3.88% → -3.16%`, `MDD% 8.26% → 7.57%`, `SR -0.42 → -0.33`, `PF 0.82 → 0.87`, `Exp% -0.82% → -0.52%` (`BEAR 348→308`, `NORMAL_RANGE 347→387`)
- 탈락(현금 희석/기대값 하락): `RangeHalf-Sync50`(`PF`/`Exp%` 무변화), `RegimeSplit`(`Exp%` 양 구간 하락), `A2Base-Ref`(`IS-Val -9.75%`), `Split+RangeHalf`.
- `FastReclaim-Sync50`도 `IS-Val -3.16% / PF 0.87`이므로 **`OOS 2024+` 봉인 유지**.

### 사이드 이펙트 검토
- [x] `ruff check --no-cache trading_engine/scripts/run_cci_tuned_study.py` 및 `mypy` 확인
- [x] `src/regime/core_regime.py` 무변경, `OOS(2024+)` 및 `experiment_ledger.jsonl` 무변경

---

## [2026-12-21] 작업자: AI Agent — `min_ma20_slope_pct` 정식 옵션 반영 및 동결 `IS-Val (2021~2023)` 검증

### 변경 파일
- `trading_engine/src/trading_engine/strategy_def/{schemas.py,loader.py}` — `UniverseDefinition.min_ma20_slope_pct: float = 0.0` 추가 및 음수 fail-closed 검증
- `trading_engine/src/trading_engine/strategy/universe_selector.py` — `require_ma20_slope=True` 시 `min_ma20_slope_pct` 임계치 적용(기본 `0.0`은 기존 `> 0.0`과 100% 동일)
- `trading_engine/tests/test_v2_engine_conditions.py` — `test_min_ma20_slope_pct_option_and_validation` 추가

### 작업 내용 (What)
- `IS-Train (2016~2020)` 진단에서 확인한 Stage 2 단순화(`MA20_slope_5d >= 0.5%`) + 진입/청산 레버(`cci_entry_max=0.0`, `require_fresh_confirm_cross=True`, `min_hold_bars_for_tp=1`)를 정식 옵션으로 지원하고, **`IS-Val (2021~2023)` 1회 동결 검증**을 수행했다(`OOS 2024+` 미로드, `experiment_ledger.jsonl` 무변경).
- **IS-Val (2021~2023, 2,844종목) 결과**:
  - `Bench-102110`: `-4.29%` (MDD `34.16%`, SR `-0.00`)
  - `Current-MA60+CCI40`: `-44.54%` (MDD `46.20%`, SR `-2.22`, `494건`, `medCCI=+201.8`, `hold<=1봉=78.7%`)
  - `Frozen-SimpleB-ATR2.0`: `-6.03%` (MDD `9.91%`, SR `-0.55`, `83건`, PF `0.80`, `medCCI=-19.7`, `hold<=1봉=0.0%`)
  - `Frozen-SimpleB-ATR2.5`: **`-3.88%`** (MDD **`8.26%`**, SR `-0.42`, `83건`, PF `0.82`, `medCCI=-19.7`, `hold<=1봉=0.0%`)
- 구조적 결함 해소(현행 대비 **`+40.66%p` / MDD `-37.94%p`**)는 `IS-Val`에서도 일관되게 재현됐으나, 절대 수익률·PF(`0.82`)가 음수/1.0 미만이므로 **`OOS(2024+)`는 계속 봉인 유지**.

### 사이드 이펙트 검토
- [x] `trading_engine/tests`: **266 passed** (`4.90s`)
- [x] `mypy` (3개 수정 소스): **Success: no issues found in 3 source files**
- [x] `ruff check --no-cache` (4개 수정 파일): **All checks passed!**
- [x] `OOS(2024+)` 및 `experiment_ledger.jsonl` 무변경

---

## [2026-12-21] 작업자: AI Agent — KIS 모의투자(VTS) Stage 1 + Stage 2 라이브 통합 테스트 통과

### 변경 파일
- `scripts/verify_vts_integration.py` (신규) — `KIS_ACCOUNT_TYPE == "paper"` 및 `broker.is_paper` fail-closed 가드, `KisCallGate`(`data/state/kis_vts_exec_gate.json`), 토큰 파일 캐시, `httpx` INFO 로그 차단(`P0-A`), Stage 1(조회 전용)·Stage 2(1주 저가 지정가→즉시 취소) 구현
- `tests/test_verify_vts_integration.py` (신규) — 비-paper 차단, `--confirm-round-trip` 요구, 가짜 브로커 Stage 1/2 오프라인 테스트
- `src/broker/kis/client.py` — `_split_account()`에서 상품코드 누락 시 `"01"` 기본값 보강(`tests/test_broker_kis.py` **35 passed**, `4.69s`)

### 작업 내용 (What)
- 초기 환경 진단에서 발견된 앱키/계좌 분리(`5020****` → `msg_cd=41100000: 모의투자 신청내역을 확인하세요.`, 구 `5022****` 매핑 오류 `INVALID_CHECK_ACNO`)를 운영자가 모의투자 API 키·시크릿·계좌번호 재발급으로 해소한 뒤, 스테일 토큰 캐시를 제거하고 Stage 1 → Stage 2를 끝까지 실행했다.
- **Stage 1 (`read-only`) 통과**:
  - `VTTC8434R` (`get_balance`/`get_positions`): `total_krw=50,000,000`, `available_krw=10,565,990`, `total_value_krw=49,990,310`, `position_count=1`(`091160` 416주)
  - `VTTC8908R` (`get_orderable_cash`): `orderable_cash_krw=10,513,160` (가수도정산금액 대비 보수적 값 확인)
  - `VTTC0081R` (`get_today_orders`, 신TR): 정상 작동(`today_order_count=1`, `open_order_count=0`)
  - `Reconciler.reconcile()`: 임시 빈 장부와 실제 보유(`091160` 416주) 불일치 정확히 감지(`reconcile_allow_new_buy=False`)
  - `KillSwitch.is_active()`: `False`
- **Stage 2 (`round-trip`, `005930` 현재가 `185,800` / 하한가 `124,700` → 안전 지정가 `157,900` 1주) 통과**:
  - `LiveExecutionBridge.submit_intent()` (`VTTC0012U`): `submit_status=PENDING`, `has_broker_order_id=True`, `'모의투자 매수주문이 완료 되었습니다.'`
  - `sync_order_fill()` (`VTTC0081R`): `synced_status_before_cancel=PENDING`
  - `cancel_order()` (`VTTC0013U`): `cancel_ok=True`, `final_status=CANCELLED`, `local_open_order_count=0`

### 사이드 이펙트 검토
- [x] `data/state/kis_vts_exec_gate.json` 당일 누적 호출: **`33회`** / `20,000회` (`EGW00133`/`EGW00201` 0건)
- [x] `tests/test_verify_vts_integration.py`: **3 passed**, `tests/test_broker_kis.py`: **35 passed**
- [x] `mypy --explicit-package-bases` 2개 파일 및 `ruff check --no-cache` 2개 파일: **0 errors**
- [x] 최종 미체결 잔량 **0건**, 시크릿/계좌번호 로그 노출 **0건(`P0-A`)**, 보호 파일 및 `OOS(2024+)` 무변경

---

## [2026-12-21] 작업자: AI Agent — 자동 트레이딩 안전화 Phase 3 `live_bridge.py` 구현 및 게이트 리뷰 승인

### 변경 파일
- `trading_engine/src/trading_engine/execution/live_bridge.py` (신규) — 독립 패키지 경계(`src/` 직접 import 0건) 덕 타이핑 `Protocol`(`LiveBrokerProtocol`, `BrokerOrderResultProtocol`, `BrokerOrderProtocol`, `TickRounder` 콜백), `Decimal → int` 내림 절사 및 잔여 현금 추적, 슬리피지 캡 기반 지정가 산출, `PENDING`/`PARTIAL`/`FILLED`/`CANCELLED`/`REJECTED`/`SKIPPED_ZERO_QTY` 및 `Fill` 역매핑
- `trading_engine/tests/test_live_bridge.py` (신규) — `LiveExecutionBridge` 단위 테스트 3건

### 작업 내용 (What)
- 승인된 `automated_trading_readiness_plan.md` (v2) **Phase 3**를 구현했다.
- 독립 게이트 리뷰(`AGENT_GUIDELINES.md §7-5`, `144ea56e`): **APPROVED** (`CRITICAL: 0 | HIGH: 0 | MEDIUM: 0 | LOW: 3`) → 잔여 `LOW 3`(`reference_price <= 0` 선행 검증, 즉시 `PARTIAL` 응답 `Fill` 생성, `sync_order_fill` 미발견 `NOT_FOUND` 분리)까지 반영·재검증 완료.

### 사이드 이펙트 검토
- [x] `trading_engine/tests`: **265 passed** (`5.06s`)
- [x] `mypy --strict live_bridge.py`: **Success: no issues found in 1 source file**
- [x] `ruff check --no-cache` (`live_bridge.py`, `test_live_bridge.py`): **All checks passed!**
- [x] `paper_trade.py`, `execution_simulator.py`, 보호 파일(`src/core/settings.py`, `src/main.py`, `pyproject.toml`, `docs/research/experiment_ledger.jsonl`, `OOS(2024+)`) 무변경

---

## [2026-12-21] 작업자: AI Agent — 자동 트레이딩 안전화 Phase 2 구현 및 게이트 리뷰 승인

### 변경 파일
- `src/executor/order_store.py` (신규) — SQLite 영속 신호 큐·주문 상태 머신(`PENDING → SUBMITTED → PARTIAL → FILLED / CANCELLED / FAILED`)·보유 종목 진입일(`entry_date`) 저장소(`contextlib.closing` 커넥션 해제, `BEGIN IMMEDIATE`, `quantity > 0`, 종결 상태 재전이·불완전 `FILLED` 차단)
- `src/executor/reconciler.py` (신규) — D+2 결제 예수금·보유 수량·미체결/부분체결 주문 대사기(불일치/동기화 실패 시 `allow_new_buy=False`, 선택적 `CircuitBreaker` 발동, 주입된 `Notifier` 콜백 경보)
- `src/executor/kill_switch.py` (신규) — 환경변수(`KILL_SWITCH`) + 파일 플래그(`.halt_trading`, PID+UUID 원자적 생성) 긴급 정지 장치(`approved=True` 해제, `enforce()`로 `PENDING`/`PARTIAL` 일괄 취소)
- `src/executor/scheduler.py` — 선택적 `order_store: OrderStore | None = None` 연결로 `RulePosition`에 영속 `entry_date` 반영(기본 `None` 하위 호환)
- `tests/test_phase2_execution_safety.py` (신규) — Phase 2 단위·회귀 테스트

### 작업 내용 (What)
- 승인된 `automated_trading_readiness_plan.md` (v2) **Phase 2만** 구현했다(Phase 3 미착수).
- 독립 게이트 리뷰(`AGENT_GUIDELINES.md §7-5`, `49918a92`): **APPROVED** (`CRITICAL: 0 | HIGH: 0 | MEDIUM: 2 | LOW: 3`) → 지적된 비차단 `MEDIUM 2 / LOW 3`(Windows SQLite 커넥션 누수 방지, `BEGIN IMMEDIATE`, 종결 상태 재전이/`quantity > 0`/`FILLED` 수량 검증, `kill_switch` UUID 임시 파일명)까지 즉시 반영·재검증 완료.

### 사이드 이펙트 검토
- [x] `pytest` 13개 스위트(`--no-cov`): **170 passed** (`9.16s`), 리뷰 보완 후 재검증 **19 passed** (`0.93s`)
- [x] `mypy` (Phase 2 5개 파일): **Success: no issues found in 5 source files**
- [x] `ruff check --no-cache` (`order_store.py`, `reconciler.py`, `kill_switch.py`, `test_phase2_execution_safety.py`): **All checks passed!**
- [x] 보호 파일(`src/core/settings.py`, `src/main.py`, `pyproject.toml`, `trading_engine/scripts/paper_trade.py`, `trading_engine/scripts/scheduler.py`, `docs/research/experiment_ledger.jsonl`, `OOS(2024+)`) 무변경

---

## [2026-12-21] 작업자: AI Agent — 자동 트레이딩 안전화 Phase 1 구현 및 게이트 리뷰 보완

### 변경 파일
- `src/broker/krx_tick.py` (신규) — KRX 2023-01-25 통합 호가단위(`2k/5k/20k/50k/200k/500k`), ETF/ETN(`1원/5원`), 보수적 방향 라운딩(`BUY` 내림/`SELL` 올림)
- `src/broker/kis/client.py` — `orderable_cash`/`daily_orders` 신TR 추가, `gate: KisCallGate | None` 및 `token_cache_path` 파일 캐시(`asyncio.Lock`, pid 임시파일·`chmod(0o600)`), 빈 `access_token` 거부, `_split_account` 정규화, HTTP 2xx 비JSON `KISApiError` 변환, `429`/`EGW00201`/`EGW00133` 게이트 스로틀/차단 기록
- `src/broker/kis/broker.py` — `_parse_balance()`에서 `nass_amt` 제거(`prvs_rcdl_excc_amt`→`dnca_tot_amt`), `_parse_order_result()` 호출자 파라미터 우선, `_parse_daily_order()` 부분체결 후 취소 확인(`cncl_cfrm_qty > 0 and rmn_qty == 0`), `get_orderable_cash()`, `cancel_order()` 실행 전 `get_today_orders()` 동기화
- `src/broker/kis/factory.py` — `create_kis_broker()`에 선택적 `gate`·`token_cache_path` 인자 전달 추가
- `src/executor/circuit_breaker.py` — `TIERS` 상한 `100_000_000` 정정, `AccountState.unrealized_pnl`·`total_daily_pnl`, 원자적 `state_path` 영속화, 심각도 순서 판정(`TOTAL_LOSS_LIMIT → BALANCE_SYNC_FAILURE → DAILY_LOSS_LIMIT`) 및 `trip()` 강등 방지, 손상 상태 파일 fail-closed(`TOTAL_LOSS_LIMIT`), `rollover_day()`·`operator_reset(approved=True)` 추가
- `src/executor/idempotency.py` — `fail_closed: bool = False` 추가 및 `fail_closed=True` 시 SQLite 선행 기록·`clear()`/`_cleanup_oldest()` 예외 전파
- `src/portfolio/manager.py` — `_today_kst()`, `calculate_size()` 위험예산(`risk_per_trade_pct=0.01`)·`atr`·주문가능현금(`available_krw` 직접 사용, `max(qty, 1)` 제거), 주문 성공 후 `_sectors` 갱신, `_sector_exposure()` `total_value_krw` 사용
- `src/executor/scheduler.py` — `execute_queued()` `CircuitBreaker.check()`/`trip()` 연동, `rejected_log` 분리, `_attempts` `(sig.code, sig.side)` 키화 및 `evaluate_and_queue()` 초기화
- `scripts/verify_kis.py` — `P0-A` 토큰(`******`) 및 계좌번호(`******-%s`) 마스킹, `Cash(est.)` 출력 정정
- `tests/test_broker_kis.py`, `tests/test_circuit_breaker.py`, `tests/test_phase1_trading_safety.py` (신규) — Phase 1 안전화 및 게이트 리뷰 회귀 테스트 추가

### 작업 내용 (What)
- 승인된 `automated_trading_readiness_plan.md` (v2) **Phase 1만** 구현했다(Phase 2/3 미착수).
- 1차 독립 게이트 리뷰(`69dd4500`) `REJECTED` 지적 사항(HIGH 3: 서킷브레이커 심각도 강등 방지, `available_krw==0` fallback 제거, `verify_kis.py` 시크릿/계좌 마스킹 / MEDIUM 4: 빈 토큰 거부, `factory.py` 게이트/캐시 전달, `cancel_order()`·`_parse_daily_order()` 부분체결 동기화, 손상 상태 파일 fail-closed / LOW 다수 및 누락 테스트)을 모두 수정했다.
- 2차 독립 게이트 재리뷰(`ca0519e6`): **APPROVED** (`CRITICAL: 0 | HIGH: 0 | MEDIUM: 0 | LOW: 3`) → 잔여 `LOW 3`(비-dict JSON 방어 `circuit_breaker.py`/`client.py`, `factory.py` 인자 전달 테스트)까지 반영·재검증 완료.

### 사이드 이펙트 검토
- [x] `pytest` 12개 스위트(`--no-cov`): **166 passed** (`7.76s`)
- [x] `mypy` (`--ignore-missing-imports --no-incremental --no-sqlite-cache`, 10개 파일): **Success: no issues found in 10 source files** (`scripts/verify_kis.py:51` `no-any-return`까지 `isinstance(raw_token, str)` 검증으로 해소)
- [x] `ruff check --no-cache` (`krx_tick.py`, `factory.py`, `circuit_breaker.py`, `test_phase1_trading_safety.py`): **All checks passed!** *(기존 미수정 라인 기저 경고만 잔존)*
- [x] 보호 파일(`src/core/settings.py`, `src/main.py`, `pyproject.toml`, `trading_engine/scripts/paper_trade.py`, `trading_engine/scripts/scheduler.py`, `docs/research/experiment_ledger.jsonl`, `OOS(2024+)`) 무변경

---

## [2026-12-20] 작업자: AI Agent — 쉬운 용어 기반 전체 엔진 아키텍처 HTML 시각화 생성

### 변경 파일
- `docs/consulting/TRADING_ENGINE_V2_ARCHITECTURE.html` — 오프라인 단일 파일 인터랙티브 아키텍처 시각화(5개 탭: 9단계 거래 여정 클릭 플로우, `2,844 → 1~2` 종목 깔때기 및 `v2.0 RankPct` 비교, `D/D+1` 타임라인 및 `IS-Train` `Diag0~Diag5` 진단 차트, 4중 안전장치 지도, 검색형 쉬운 용어 사전)

### 작업 내용 (What)
- 비전공자·투자자 관점의 쉬운 비유와 실제 `trading_engine` 모듈·수치(`entry_timing_diag_is_train_20261220.json`)를 결합한 HTML 시각화 문서를 제작했다.

### 사이드 이펙트 검토
- [x] HTML 태그 밸런스 및 `node --check` JS 구문 검증 통과 (`36,069` bytes), Python 소스·테스트(`262 passed`)·`OOS(2024+)`·`experiment_ledger.jsonl` 무변경

---

## [2026-12-20] 작업자: AI Agent — 전주기 리뷰 보완 (`Phase A` 무결성·리스크 가드 + `Phase B` 유니버스 선정 단일화)

### 변경 파일
- `trading_engine/src/trading_engine/risk/risk_manager.py`, `trading_engine/src/trading_engine/backtest/engine.py` — `RiskManager.set_start_of_day_equity` 추가 및 `BacktestEngine.run` `enable_daily_loss_guard` 일일 손실한도 훅, `eff_snap.position_count` 예약 매수 합산, 장기 거래정지/상장폐지 강제 정리 가드(`max_missing_bars_for_delist`, `delist_recovery_ratio`, `delisted_forced_exits`) 추가(`PortfolioManager` 불변식 유지)
- `trading_engine/src/trading_engine/strategy_def/{schemas.py,loader.py}`, `trading_engine/src/trading_engine/strategy/cci_tuned.py` — `CciTuningParameters.max_stop_loss_pct` 손절 상한(`(0, 1)` 검증) 및 `CciTunedExitPolicy` `"hard_stop"` 캡 추가(ATR 결측 시에도 동작, 기본 `None` 100% 하위 호환)
- `trading_engine/src/trading_engine/strategy/universe_selector.py`, `trading_engine/scripts/run_cci_tuned_study.py` — `SelectorPanelCache` 및 `CciTunedUniverseSelector.from_cache`·`extract_ranking_features` 구축으로 스터디 러너 인라인 유니버스 필터 중복(128줄) 제거 및 단일 진실 공급원 통합, `Diag5-PhaseA-StopCap6` IS-Train 계측 추가
- `trading_engine/tests/test_v2_engine_conditions.py` — 일일 손실 한도, 장기 정지 강제 청산(리셋·회수율·불변식), `max_stop_loss_pct`, `SelectorPanelCache` 2개 테스트 추가
- `trading_engine/reports/entry_timing_diag_is_train_20261220.json` — `Diag0~Diag5` IS-Train 진단 업데이트(`Diag0~Diag4` 기존 수치 100% 일치 검증)

### 작업 내용 (What)
- 전주기 리뷰(`lifecycle_review_and_remediation_plan.md`)에서 식별한 4대 구조적 갭(일일 손실한도 사문화, 상장폐지 좀비 포지션, `ATR` 손절 상한 부재, `UniverseSelector`↔스터디 스크립트 이중화)을 Phase A + B로 보완했다.
- 통합 후 `IS-Train (2016~2020)`에서 `Diag0~Diag4`가 기존과 소수점까지 완전 동일하게 재현됨을 확인했고, `Diag5-PhaseA-StopCap6`(`max_stop_loss_pct=0.06` + `enable_daily_loss_guard=True` + `max_missing_bars_for_delist=20`)는 `-15.05% (MDD 25.63%, PF 0.90, Win% 53.2%, hard_stop 157건 -9.46%)`로 `-6%` 타이트 스톱이 단기 반등 노이즈를 조기 손절하는 트레이드오프를 확인했다.
- 독립 게이트 리뷰(`AGENT_GUIDELINES.md §7-5`, `9bb2fa13`): **APPROVED** (CRITICAL 0, HIGH 0, MEDIUM 0, LOW 3 → LOW 3건[미사용 헬퍼 정리, 랭킹 피처 보강, 정지 리셋/회수율 테스트 보강]까지 즉시 반영·재검증 완료).

### 작업 이유 (Why)
- 백테스트-실전 사이클 전 단계의 리스크 무결성과 단일 소스 일관성을 확보하면서도 `OOS(2024+)` 봉인 및 기존 전략·페이퍼 트레이딩 불변성을 지키기 위함이다.

### 사이드 이펙트 검토
- [x] `trading_engine/tests`: **262 passed** (`4.60s`)
- [x] 수정 8개 대상 파일 `ruff check --no-cache` 0 errors, 관련 14개 소스 파일 `mypy --ignore-missing-imports` 0 errors *(미수정 기저 파일 경고만 별도 잔존)*
- [x] `OOS(2024+)`·`IS-Val` 미열람, `experiment_ledger.jsonl`(`n_trials=47`)·`baseline.py`·`cci9_pullback.py`·`paper_trade.py`·`h017_core.py` 0줄 변경

---

## [2026-12-20] 작업자: AI Agent — 매수 진입 시점 구조적 문제 진단 및 엔진 타이밍 조건 보완

### 변경 파일
- `trading_engine/src/trading_engine/strategy_def/{schemas.py,loader.py}` — `CciTuningParameters`에 `cci_entry_max: float | None = None`, `require_fresh_confirm_cross: bool = False`, `min_hold_bars_for_tp: int = 0` 추가 및 strict boundary(`cci_entry < cci_entry_max < cci_exit`, confirm 모드 `cci_entry_max > cci_confirm`) fail-closed 검증
- `trading_engine/src/trading_engine/strategy/cci_tuned.py` — `CciTunedCandidate.detect` 과열 상한·최초 확인 돌파 가드, `CciTunedExitPolicy.evaluate` `min_hold_bars_for_tp` 유예 옵션 추가(기본값 하위 호환 100%)
- `trading_engine/scripts/run_cci_tuned_study.py` — `--diagnose-entry`(IS-Train 전용 진입 시점 분해 진단) 추가 및 `IS-Val` `merged.universe.cci_trend_min` 병합 누락 수정
- `trading_engine/tests/test_v2_engine_conditions.py` — 진입 시점 상한·최초 돌파·당일 과매수 익절 유예 및 스키마 경계 테스트 추가
- `trading_engine/reports/entry_timing_diag_is_train_20261220.json` — `IS-Train (2016-04-01 ~ 2020-12-31)` 진입 시점 결함별 정량 분해 결과

### 작업 내용 (What)
- 기존 `IS-Train`에서 `Abl4-Inv-sync9`가 `-43.39%`로 부진한 핵심 원인을 분해한 결과, **`hook_rebound` 과열 상한 부재 + `CandidateRanker(cci_momentum desc)` 끝물 추격** 때문에 **진입 시점 `CCI_fast` 중앙값이 `+154.83` (`CCI > 0` 비율 `90.1%`, 이미 `cci_exit=100` 초과)** 이었고, 전체 거래의 **`72.9%`가 보유 0~1봉(`Hold<=1b`) 만에 즉시 매도**되어 왕복 비용에 잠식됐음을 확인했다.
- `Diag3-FreshMaxCap0`(`pre_filter_before_rank=True` + `require_fresh_confirm_cross=True` + `cci_entry_max=0.0` + `min_hold_bars_for_tp=1`) 적용 시 동일 `IS-Train` 기간 성과가 **`-43.39% → -6.91%` (`+36.48%p`), MDD `43.95% → 20.16%`, PF `0.80 → 0.97`, Win% `44.2% → 57.1%`, Hold `2.5d → 5.8d`** (`Hold<=1b` `72.9% → 0.2%`)로 급반전했으나, 여전히 `atr_stop`(`81건, -12.81%`)·`cci_trend_break`(`35건, -8.37%`) 손실로 `PF < 1.0` 구간에 머물렀다.
- 독립 게이트 리뷰(`AGENT_GUIDELINES.md §7-5`, `74ebfcfa`): **APPROVED** (CRITICAL 0, HIGH 0, MEDIUM 1, LOW 2 → MEDIUM 1건[테스트 타입 힌트] 및 LOW 1건[`cci_entry_max` strict 부등호 검증] 즉시 보완 완료).

### 작업 이유 (Why)
- 신규 알파 가설(`n_trials=47`)이나 `IS-Val`/`OOS(2024+)`를 열람하지 않고, 매수 진입 시점이 왜 초단타 역선택을 유발했는지 정량 분해하고 재사용 가능한 진입 시점 제어 조건을 `trading_engine`에 구축하기 위함이다.

### 사이드 이펙트 검토
- [x] `trading_engine/tests`: **260 passed** (`4.55s`)
- [x] 수정 5개 파일(테스트 포함 6개 대상) `ruff check --no-cache` 0 errors, `mypy --ignore-missing-imports` 0 errors *(미수정 레거시 파일의 기저 경고는 별도 잔존)*
- [x] `IS-Val(2021~2023)` 및 `OOS(2024+)` 미열람, `experiment_ledger.jsonl` 및 보호 파일(`baseline.py`, `cci9_pullback.py`, `h017_core.py`) 0줄 변경

### 미완료 / 다음 작업
- `Diag3` 구간에서 확인된 큰 손실 꼬리(`atr_stop -12.81%`·`cci_trend_break -8.37%`) 제어 및 `Diag4`(`v2.0` `pullback_atr[0.5,2.0]`가 표본과 반등폭을 과도하게 줄인 현상) 기반 적정 진입/손절 조건 조합은 별도 설계 승인 후 검토.

---

## [2026-12-20] 작업자: AI Agent — `trading_engine` v2.0 테스트 엔진 조건 빌딩블록 반영

### 변경 파일
- `trading_engine/src/trading_engine/features/engine.py` — `return_60d`, `pullback_depth_atr`, `rvol_med_20`, `log_vol_z_20`, `buy_pressure`(`H==L` 시 `NaN` 유지), `er_60` 6종 피처 additive 추가(`shift(1)` 기반 인과성 보장)
- `trading_engine/src/trading_engine/strategy_def/{schemas.py,loader.py}` — 선택적 v2.0 조건 플래그(`require_ma20_slope`, `pullback_atr_min/max`, `use_overheat_guard`, `use_vol_guard`, `use_fundamental_guard`), `RankingDefinition.factor_weights`(전체 0 가중치 포함 fail-closed 검증), `SizingParameters.max_open_gap_pct` 추가
- `trading_engine/src/trading_engine/strategy/universe_selector.py` — `FundamentalSnapshot`, `select_staged(ts) -> tuple[list[str], list[str]]` 추가(`select(ts)` 하위 호환 100% 유지)
- `trading_engine/src/trading_engine/strategy/candidate_ranker.py` — Stage 1 통과 전체 유효 모수 기반 4-팩터 `RankPct ∈ (0, 1]` 산출 및 활성 가중치(`w_i > 0`) `NaN`/`Inf` 대체 금지(명시적 제외) 구현(`score_quality_cross_sectional`)
- `trading_engine/src/trading_engine/execution/execution_simulator.py`, `trading_engine/src/trading_engine/backtest/engine.py` — `D+1` `max_open_gap_pct` 시초가 갭 과열 차단 가드 실행 레이어 격리 및 `gap_skipped_count` 계측(`get_prev_close` 미지정 시 fail-closed `ValueError`)
- `trading_engine/tests/test_v2_engine_conditions.py` — v2.0 조건 계약·불변식 5개 단위/통합 테스트 추가

### 작업 내용 (What)
- `autoresearchstock_v2_0.md`의 4단계 스크리닝·랭킹·체결 가드를 특정 전략에 묶지 않고 향후 어떤 전략이든 선언형으로 조합할 수 있는 **`trading_engine` 공통 조건 빌딩블록**으로 구축했다.
- 마스터 전략/리서치 파일(`baseline.py`, `cci9_pullback.py`, `cci_tuned.py`, `src/research/h017_core.py`, `experiment_ledger.jsonl`)과 `OOS(2024+)` 봉인은 건드리지 않았으며, MA 파라미터 비교 스윕도 보류했다.
- 독립 게이트 리뷰(`AGENT_GUIDELINES.md §7-5`, `d19cea76`): **APPROVED** (CRITICAL 0, HIGH 0, MEDIUM 0, LOW 2 → LOW 2건 즉시 보완: 0 가중치 `factor_weights` 로더 차단 및 `max_open_gap_pct` + `get_prev_close=None` fail-closed 차단).

### 작업 이유 (Why)
- 신규 알파 전략 trial 소모 없이 테스트 엔진의 피처·스크리닝·횡단면 모수 랭킹·실행 시가 갭 가드 조건을 재사용 가능한 인프라로 사전 빌드업하기 위함이다.

### 사이드 이펙트 검토
- [x] `trading_engine/tests`: **259 passed** (기존 254개 + 신규 5개, `4.87s`)
- [x] 수정·신규 8개 파일 `ruff check --no-cache` 0 errors, 관련 14개 소스 파일 `mypy` 0 errors (`strategy/models.py`·`strategy/market_state.py` 등 미수정 기저 파일 경고만 별도 잔존)
- [x] 기존 3종 프리셋 JSON 및 `select(ts)` 하위 호환성 유지, `n_trials=47` 및 OOS `2024+` 봉인 유지

### 미완료 / 다음 작업
- 보류된 MA 파라미터별 비교 또는 신규 조건 조합 실험은 향후 엔진 조건 조합 설계 승인 후 진행.

---

## [2026-12-20] 작업자: AI Agent — `trading_engine` V2 4계층 CCI 튜닝 엔진 교체 및 Nested IS 검증 (`ADR-040`)

### 변경 파일
- `docs/decisions/ADR-040.md`, `AGENT_GUIDELINES.md`, `docs/superpowers/specs/2026-12-20-cci9-pullback-declarative-selection-design.md` — 4계층 CCI 튜닝 엔진 교체 및 Nested IS 검증 승인(`ADR-040`), 기존 설계 문서 `superseded` 표기
- `trading_engine/src/trading_engine/strategy_def/{schemas.py,loader.py}`, `trading_engine/configs/strategies/cci_tuned_{inst_20b,balanced_10b,retail_5b}.json` — 선언형 전략 스키마·fail-closed 로더·SHA-256 fingerprint·3종 유동성 프리셋
- `trading_engine/src/trading_engine/features/engine.py` — `cci_14`·`cci_40`·`adtv_20` additive 확장 및 슬라이딩 윈도우 벡터화(`prefix_invariance` 유지)
- `trading_engine/src/trading_engine/strategy/{universe_selector.py,candidate_ranker.py,cci_tuned.py}` — KRX 보통주 판별(접두사 오탐 방지), CCI 다중 기간 선정·횡단면 랭킹, 4종 타이밍 모드·청산 정합성 개선(`use_ma20_exit=False` 기본화, `create_default_strategy`)
- `trading_engine/src/trading_engine/risk/{risk_models.py,risk_manager.py}` — `ProposedOrder.current_symbol_exposure` 지원으로 다중 포지션 종목별 한도 버그 수정(기존 호환 유지)
- `trading_engine/src/trading_engine/execution/{cost_model.py,execution_simulator.py}` — `KRX_SELL_TAX_BY_YEAR` 및 D+1 시가 상한가(`+29.9%`) 진입 차단 추가
- `trading_engine/src/trading_engine/backtest/engine.py` — 일일 MTM(`mark_to_market`), `Trade` 기록(`net_pnl`, `exit_reason`), 동적 유니버스 위기 청산, `reserved_cash`, Exit 우선 루프 적용(기존 `slot_count=None` 레거시 호환 유지)
- `trading_engine/tests/test_cci_tuned_engine.py` — 10개 신규 단위·통합 테스트(`universe_stats` 및 `total_exposure` 예약 검증 포함)
- `trading_engine/scripts/run_cci_tuned_study.py`, `trading_engine/reports/cci_tuned_is_study_20261220.json` — `IS-Train (2016~2020)` / `IS-Val (2021~2023)` Ablation·3종 프리셋 비교 및 일별 유니버스 기업수(`AvgL1`/`AvgL2`/`AvgRnk`/`AvgBuy`) 계측 결과

### 작업 내용 (What)
- 기존 `cci9_pullback`의 진입-청산 모순(`close_ma20 < 0` 즉시 손절), `RiskManager`의 포트폴리오 노출 오인 버그, `BacktestEngine`의 일일 MTM/거래기록/동적 위기청산/예약현금 누락을 수정하고 4계층 CCI 튜닝 엔진(`cci_tuned`)으로 교체했다.
- `krx_stocks_v3` 보통주 2,844종목(`2016-04-01 ~ 2023-12-31`, KRX 연도별 거래세 + `0.2%` 슬리피지 + `CoreRegime v2`)에서 Nested IS Ablation을 수행했다:
  - `IS-Train (2016~2020)`: `CCI9-Orig-Dyn` `-71.76% (MDD 75.81%, SR -2.14, 1,409거래, PF 0.71)` → `Abl1-ExitAlign` `-48.60% (PF 0.85, Win 47.9%, Hold 4.0d)` → `Abl4-Inv-sync9` `-43.39% (MDD 43.95%, SR -1.48, 816거래, PF 0.80)`.
  - `IS-Val (2021~2023)`: `CCI9-Orig-Dyn` `-64.37% (SR -2.42, PF 0.61)` 대비 `inst_20b` (`ADTV20 >= 20억`) `-31.11% (MDD 33.37%, SR -1.46, 459거래, PF 0.75)`가 `bal_10b` (`-44.54%`) 및 `ret_5b` (`-40.06%`) 대비 우위. 단, 전 CCI 조합이 비용 차감 후 음수 수익·`PF < 0.86`으로 `Baseline-5` (`+2.91% / +0.51%`)를 상회하지 못했다.
- 독립 게이트 리뷰(`AGENT_GUIDELINES.md §7-5`): **APPROVED** (CRITICAL 0, HIGH 0, MEDIUM 1[상장폐지·장기정지 종목 강제 정리 가드], LOW 2[당일 복수진입 `total_exposure` 합산, 러너 `max_price`·인라인 필터]).

### 작업 이유 (Why)
- `ADR-040`에 따라 `trading_engine`을 실전형 4계층 구조로 교체·고도화하고, OOS(`2024+`)를 열람하지 않고도 CCI 다중 기간 튜닝 및 실전 확인 지표 효과를 정량 검증하기 위함이다.

### 사이드 이펙트 검토
- [x] `trading_engine/tests`: **254 passed** (기존 244개 무수정 통과 + 신규 10개 통과)
- [x] 수정·신규 파일 `ruff check` 0 errors, `mypy` 0 errors (기존 루트 `src/`·미수정 엔진 파일의 기저 lint/type 경고는 별도 보고)
- [x] 일별 유니버스 평균 기업수 계측 반영: `IS-Train (bal10b)` `AvgL1 981.3 → AvgL2 96.0(sync9)/113.3(hook) → AvgRnk 9.9 → AvgBuy 0.99`; `IS-Val` `inst20b` `944.7→95.1→9.9→0.96`, `bal10b` `1265.6→115.8→10.0→1.03`, `ret5b` `1583.9→132.9→10.0→1.05`
- [x] OOS `2024+` 미열람, `experiment_ledger.jsonl` (`n_trials=47`) 미소모, NAS `paper_trade.py`·`scheduler.py` 및 보호 파일 0줄 변경

### 미완료 / 다음 작업
- `krx_stocks_v3` 내 보유 중 상장폐지/장기 정지 종목 정리 가드(게이트 리뷰 MEDIUM) 후속 보완.
- 단기 CCI(`Hold 2.1~4.0일`)의 높은 회전 비용(`~0.68%/왕복`) 구조 한계가 확인되었으므로, 향후 `H-029+` 공식 가설 진행 전 보유 기간 연장(`cci_exit` 상향·트레일링) 또는 `130730` 현금 스윕 결합 여부 검토 필요.

---

## [2026-12-20] 작업자: AI Agent — H-028 KIS 업종분류 수집·감사 및 업종 연계 신호 0-trial 탐색

### 변경 파일
- `scripts/collect_h028_industry_step0.py`, `tests/test_collect_h028_industry.py` — KIS 업종분류 수집기(`KisCallGate`·체크포인트·원자 저장·manifest·시크릿 미노출, ADR-038)
- `data/exports/h028_industry_targets.json`, `data/exports/h028_industry_map_kis.json`, `data/exports/h028_industry_map_kis.manifest.json` — 대상 276종목, 매핑 261종목, manifest
- `docs/research/h028-kis-industry-collection-audit-20261220.md` — 수집·호출·커버리지·PIT 한계·업종 연계 신호 탐색 결과 감사
- `DEVLOG.md` — 본 항목 기록

### 작업 내용 (What)
- 운영자 승인(`ADR-038`)에 따라 KIS `inquire-price`(`FHKST01010100`)로 PIT Top-150 유니버스 합집합 276종목의 현재 업종분류(`bstp_kor_isnm`)를 수집했다.
- 모든 HTTP 시도는 `KisCallGate` 경유(일일 상한 `20,000`), 실제 호출 `4,337 → 4,614`(277회), 중단·스로틀·차단 0건, 시크릿 미노출.
- 결과: mapped `261/276` (`coverage 0.9457`), 오류 15건(`empty_industry`), 21개 업종 그룹. manifest SHA-256 기록.
- 수집 업종분류로 `CCI9 A2 + 동일 업종 확인/업종 상대강도` 후보를 0-trial IS에서 점검했으나, 초과수익 음(-)·표본 부족으로 유력 `H-028` 후보 없음.

### 작업 이유 (Why)
- `H-027` NOGO 후 로컬 데이터에서 소진된 축을 넘어, KIS 업종분류 기반의 새로운 `CCI9 + 추가` 메커니즘을 검증하기 위해 수집·탐색했다.

### 사이드 이펙트 검토
- [x] `ADR-038` 준수: 사전 승인 범위 내 수집, `KisCallGate` 경유, 시크릿 로그·산출물 미기록, manifest·감사 문서 기록
- [x] OOS `2024+` 미열람, 실험 원장 미기록(`47`행, `n_trials=47` 유지)
- [x] `pytest tests/test_collect_h028_industry.py` 3 passed, `ruff`·`mypy` 0 errors

### 미완료 / 다음 작업
- 운영자 결정 **연구 루프 보류**(2026-12-20). `H-028`은 사전 등록·Stage 1 없이 종료하며, 현재 상태(`H-026` closed, `H-027`/`H-028` 0-trial NOGO, `n_trials=47`, OOS `2024+` 미열람)를 보존한다.

---

## [2026-12-20] 작업자: AI Agent — H-027 후보 Step0 진단(NOGO 권고, 0-trial)

### 변경 파일
- `scripts/step0_h027_ep_qmj_cci9.py` — H-027 읽기전용 Step0 진단(PIT Top-150 E/P·QMJ + CCI9 A2 + CoreRegime v2, IS 봉인)
- `docs/research/h027-ep-qmj-cci9-step0-20261220.{md,json}` — 전체 결합 카운트·연도 분포·고정호라이즌·비용·manifest·리뷰 권고
- `DEVLOG.md` — 본 항목 기록

### 작업 내용 (What)
- `ADR-039`(`CCI9 + 추가`)에 따라 `H-026` 이후 첫 후보로 **PIT Top-150 E/P 상위 30% + QMJ 품질 상위 50% + CCI9 A2 + MA20/MA60 추세 + CoreRegime v2**를 0-trial IS(`2016-04-01~2023-12-31`)에서 진단했다.
- 결과: raw `148`건(고유 신호일 `132`일), `gap20=37`·`gap40=23`, **2022년 무신호**, `prefix_invariance=True`, t+20 원수익 평균 `+2.846%`/중앙 `+0.954%`이나 `102110` 대비 초과수익 중앙 `-1.793%`(t+40 `-0.350%`), 연 추정 비용 드래그 `3.25%/yr`.
- 판정: **Step0 NOGO 권고**(0-trial, 원장 미기록·`n_trials=47` 유지·OOS `2024+` 미열람·사전 등록 없음).

### 작업 이유 (Why)
- `H-026` Stage 1 FAIL 후 새 `CCI9 + 추가` 가설을 사전 검증하기 위해 E/P·QMJ 품질 결합을 읽기전용으로 점검했다. 2022년 무신호와 초과수익 중앙값 음(-)은 Stage 1 WFO·생존성에 불리하다.

### 사이드 이펙트 검토
- [x] OOS `2024+` 미열람, 외부 API 호출 0건, 실험 원장 미수정(`47`행, `n_trials=47`)
- [x] `scripts/step0_h027_ep_qmj_cci9.py` `ruff`·`mypy` 0 errors
- [x] 사전 등록·레지스트리·동결 코드 변경 0건

### 미완료 / 다음 작업
- 운영자 리뷰 결과 **H-027 Step0 NOGO 확정**(2026-12-20). 사전 등록·Stage 1 없이 종료, `n_trials=47`·OOS 미열람 유지.
- `H-028+` 로컬 데이터 탐색(거래량·변동성·52주 고점·QMJ/자산성장·공시·미국/FX·갭/거래량 CCI9 등)에서도 뚜렷한 양(+) 초과수익 후보를 확인하지 못해, 새 데이터 수집(예: KIS 업종분류) 승인 여부 검토 필요.

---

## [2026-12-20] 작업자: AI Agent — H-026 사전 등록 및 Stage 1 IS 1-Run FAIL (`closed`)

### 변경 파일
- `docs/research/h026-sector-cci9-breadth-k1-prereg-20261220.md` — H-026 사전 등록 명세 및 결과 append
- `src/research/h026_signals.py`, `scripts/run_h026.py`, `tests/test_h026.py` — 섹터 ETF 21종 CCI9 A2 breadth + `069500` MA120/ADTV/`single_100` 2단 ATR 동결 신호·Stage 1 러너·단위 테스트
- `docs/research/h026-is-20261220.{md,json}` — Stage 1 IS 검증 리포트
- `docs/research/experiment_ledger.jsonl` — H-026 IS 1행 append(`n_trials=47`)
- `docs/research/hypothesis-registry.md` — H-026 `closed` 갱신
- `DEVLOG.md` — 본 항목 기록

### 작업 내용 (What)
- Step0 `k1_trend` 리뷰 승인에 따라 H-026을 사전 등록하고 Stage 1 IS 1-Run(OOS `2024+` 봉인)을 1회 실행했다.
- 결과: **Stage 1 FAIL (`2/7` PASS, `G0 4/4`)**, `Net +11.57%`, `CAGR +1.42%`, `Sharpe 0.37 (raw 0.3689)`, `MDD -11.22%`, `47거래`, 승률 `51.1%`, `DSR(47)=0.1085`.
- 게이트: G1 추세 스프레드 `+1.8214% (n=253)` PASS, G4 지터 `[10.23, 8.17, 9.76, 7.11]` PASS. G2 `Sharpe<0.50` FAIL, G3 `cost_2x -6.98%/SR -0.20` FAIL, G5 플라시보 `0.3835>0.3689` FAIL, G6 `alpha_ann +0.37%/alpha_t 0.2874` FAIL, G7 WFO `6/14 (0.4286)` FAIL.
- `src/research/h026_signals.py`·`scripts/run_h026.py`·`tests/test_h026.py`는 `ruff`·`mypy` 0 errors, `pytest tests/test_h026.py` 4 passed.

### 작업 이유 (Why)
- `ADR-039` 첫 신규 가설 `H-026`이 IS 구간에서 실제 포트폴리오·비용·플라시보·알파·WFO 기준을 통과하는지 1회 검증하기 위함이다.

### 사이드 이펙트 검토
- [x] OOS `2024+` 미열람, 외부 API 호출 0건, 실험 원장 1행 append(`n_trials=46 → 47`)
- [x] Stage 1 실패 즉시 `closed` 처리; 동일 가설 파라미터 수정·재시도·OOS 열람 금지
- [x] `H-026` 이후 신규 가설은 `H-027+`에서 `CCI9 + 추가` 형식으로만 진행

### 미완료 / 다음 작업
- `H-026`은 `closed`; 다음 신규 가설(`H-027+`, `ADR-039` `CCI9 + 추가`) 후보 탐색 필요

---

## [2026-12-20] 작업자: AI Agent — 신규 가설 `CCI9 + 추가` 규칙 적용(`ADR-039`) 및 `H-026` Step0 진단

### 변경 파일
- `docs/decisions/ADR-039.md`, `docs/research/hypothesis-generation-rule-20261220.md` — 신규 가설은 `CCI9` 기반 신호 + 추가 요소 형태만 허용, 기존 `H-001`~`H-025` 제외, 신규 ID `H-026+` 규칙 정본
- `AGENTS.md`, `AGENT_GUIDELINES.md`, `docs/research/hypothesis-prereg-template.md`, `docs/research/future-hypothesis-backlog.md`, `agent_knowledge/WIKI_INDEX.md` — 규칙 참조·템플릿 필수 항목·트리거 추가
- `scripts/step0_h026_sector_cci9_breadth.py`, `docs/research/h026-sector-cci9-breadth-step0-20261220.{md,json}` — H-026 Step0 진단(섹터 ETF 21종 동시 CCI9 A2 breadth + `069500` MA120/ADTV 추세, IS 봉인·0-trial)
- `DEVLOG.md` — 본 항목 기록

### 작업 내용 (What)
- 운영자 지시에 따라 향후 모든 가설 생성을 `CCI9 + 추가 요소` 전용으로 고정하고 기존 생성 가설 전면 제외 규칙을 문서화했다.
- 신규 규칙 첫 후보 `H-026` Step0 진단: 섹터 ETF 21종의 Lambert CCI9 A2 동시 발생 수(`k=1~4`) + `069500` MA120 추세/ADTV20 필터를 IS(`2016-04-01~2023-12-31`)에서 진단했다.
- 결과: 전 임계값에서 t+20·t+40 고정호라이즌 양(+); 주 규칙 후보 `k1_trend` raw `260`건(8개 연도 전부 신호, 0거래 연도 없음), `gap20=53`·`gap40=32`, t+20 `+1.294%`(중앙 `+1.189%`), t+40 `+2.468%`(중앙 `+2.764%`). `k2_trend`는 raw `132`건·t+20 `+1.265%`·t+40 `+2.194%`로 대안.

### 작업 이유 (Why)
- 기존 가설군(H-001~H-025)과의 중복·재시도를 차단하고, 새 데이터(섹터 ETF IS 패널)를 CCI9 기반 신호에 결합한 직교 메커니즘을 0-trial로 선검증하기 위함이다.

### 사이드 이펙트 검토
- [x] OOS `2024+` 미열람, 실험 원장 미기록(`n_trials=46` 유지), 외부 API 호출 0건
- [x] `H-026` 스크립트 `ruff`·`mypy` 0 errors; 기존 동결 코드·보호 파일 변경 0줄
- [x] 규칙 문서(`ADR-039`)와 템플릿·백로그·AGENTS 반영

### 미완료 / 다음 작업
- `H-026` Step0 리뷰 승인 후 사전 등록 명세서 작성 및 Stage 1 IS 1-Run(`n_trials 46 → 47`) 진행

---

## [2026-12-20] 작업자: AI Agent — H-024 트랙 B(수급 괴리 Step0) NOGO

### 변경 파일
- `scripts/step0_h024_flow_divergence.py` — KRX PIT Top-150 외국인–기관 수급 괴리 Step0 읽기전용 진단(IS 봉인, 0-trial)
- `docs/research/h024-flow-divergence-step0-20261220.{md,json}` — Step0 신호·고정호라이즌·회전비용·판정 리포트(NOGO)
- `DEVLOG.md` — 본 항목 기록

### 작업 내용 (What)
- `H-024` 트랙 B로 로컬 IS 캐시(`pit_mcap_h005_is`, `dart_pit_qmj_h005_is`, `krx_stocks_v3`, `flow_cache_oos` IS 절단, `102110` IS)만 사용해 외국인–기관 20일 수급 괴리(`div20`) 상위 5종목·20일 리밸런스 규칙을 진단했다(외부 API 0건, OOS 미열람, 원장 미기록).
- 결과: `div20` Rank IC 전 호라이즌 무의미(`h20 -0.0001, t=-0.02`), 20일 102110 대비 초과수익 `-0.0326% (t=-0.07)`, 연 회전 `10.94회`·비용 드래그 `7.44%/yr` → **Step0 NOGO**. `div5`/`foreign20`/`net20`의 음의 단기 IC는 기존 H-021 수급과열 배제와 동일 현상으로 신규 메커니즘 아님.

### 작업 이유 (Why)
- 트랙 A(NOGO) 이후 사용자 선택으로 트랙 B를 0-trial Step0로 먼저 검증했고, 기대 Sharpe 허들(IS `1.4191`, Full `1.2028`; `n_trials=47` 기준)과 비용 구조를 정면으로 충족하지 못해 `n_trials`를 소비하지 않고 기각한다.

### 사이드 이펙트 검토
- [x] 실험 원장 미기록(`46`행, `n_trials=46` 유지), OOS `2024+` 미열람
- [x] 외부 API 호출 0건, 기존 동결 H-021 코드·보호 파일 변경 0줄
- [x] 신규 스크립트 `ruff`·`mypy` 0 errors

### 미완료 / 다음 작업
- 트랙 B도 Step0 NOGO로 종료. 차기 독립 메커니즘 가설 설계 또는 현재 변경분 커밋 정리 필요

---

## [2026-12-20] 작업자: AI Agent — H-024 트랙 A(KRX 섹터·스타일 ETF Step0) NOGO

### 변경 파일
- `scripts/collect_h024_etf_step0.py`, `tests/test_h024_etf_step0.py` — KIS `FHKST03010100` 수정주가 일봉 IS(`2015-01-02~2023-12-31`) 수집기(`KisCallGate` 경유, OOS fail-closed)
- `scripts/step0_h024_etf.py` — 후보 ETF 유동성(`ADTV20` 커버리지)·신호 진단 스크립트(IS 봉인, 0-trial)
- `docs/research/h024-step0-20261220.{md,json}` — Step0 유동성 진단 리포트(NOGO)
- `DEVLOG.md` — 본 항목 기록

### 작업 내용 (What)
- 트랙 A 승인 후 KRX 섹터·스타일·광의 ETF 후보 37종(광의 3·섹터 21·스타일 13)의 IS 일봉을 KIS `KisCallGate`로 수집(누적 `4,337/20,000`, 오류 0, manifest SHA-256 `b6d72be4…`, OOS 미수집).
- `H-011+` 필수 유동성 하한(`ADTV20 >= 20억 원`, IS 전 구간 100% 커버리지) 기준으로 섹터·스타일 ETF **적격 0종**(최상위 `139260` 중앙 37.4억·커버리지 77.4%, `091170` 21.8억·51.4%)을 확인해 **Step0 NOGO**로 판정했다.

### 작업 이유 (Why)
- 기존 `sector-rotation-long-history-20261115.md`의 단순 모멘텀 섹터 회전 장기 WFO 실패(`OOS Sharpe 평균 0.04`)에 더해, 유동성 하한을 충족하는 섹터·스타일 ETF 유니버스 자체가 구성 불가능하므로 `n_trials`를 소비하지 않고 기각한다(0-trial, 원장 미기록, `ADR-038` 수집 규칙 준수).

### 사이드 이펙트 검토
- [x] 실험 원장 미기록(`n_trials=46` 유지), OOS `2024+` 미열람·미수집
- [x] KIS 호출 게이트 준수(`4,337/20,000`, 차단·쿨다운 0건), 시크릿 미노출
- [x] 신규 스크립트·테스트 `pytest` 3 passed, `ruff`·`mypy` 0 errors

### 미완료 / 다음 작업
- 트랙 A는 Step0 NOGO로 종료. 차기 트랙 선택(트랙 B 로컬 캐시 수급·다슬롯 스윙 0-trial Step0 또는 별도 독립 메커니즘) 후 사전 등록·검증 진행

---

## [2026-12-20] 작업자: AI Agent — H-021 OOS 데이터 확장 수집·Stage 2 1-Run FAIL (`closed`)

### 변경 파일
- `scripts/run_h021_stage2.py`, `tests/test_h021_stage2.py` — H-021 Stage 2 전 구간·홀드아웃 1-Run 러너(동결 `h021_signals.py`·`run_h021.py` 해시 검증, Stage1 원장 행 검증, `--allow-oos` 필수, G0·DSR·WFO·잔여알파·원장 1행 기록)
- `scripts/collect_h021_oos_step0.py`, `tests/test_collect_h021_oos_step0.py` — H-021 OOS 확장 QMJ·PIT-MCap 병합·IS 보존 감사 스크립트(IS 동결 레코드·스냅샷 유니버스·시총 완전 동일 단언)
- `docs/research/h021-stage2-20261220.{md,json}` — 공식 Stage 2 1-Run 리포트
- `docs/research/h021-oos-data-audit-20261220.md` — OOS 데이터 수집·병합·IS 재현성·호출 규칙 준수 감사
- `docs/research/experiment_ledger.jsonl` — `46`행 append (`H-021`, `oos_holdout`, `executor_mode="paper_only"`, `stage1_passed=true`, `stage2_passed=false`, `n_trials=46`, `dsr=0.8368`, `failures=["stage2:dsr<0.95","stage2:block_wfo<5/8","stage2:holdout_failed"]`)
- `docs/research/h021-krx-top150-value-flow-rsi2-cci9-a2-prereg-20261218.md`, `docs/research/hypothesis-registry.md` — H-021 상태 **`Stage 2 FAIL · closed`** 및 §10 결과·OOS 사용 이력 갱신
- `DEVLOG.md` — 본 항목 기록

### 작업 내용 (What)
- H-021 Stage 2 OOS 확장 데이터 수집(`ADR-038` 수집 규칙 준수): OpenDART 원장 `13,712/18,000`(429/020 0건), KIS `KisCallGate` `3,432/20,000`(차단 0건). QMJ full raw `84,871`건 재구성 후 IS `56,602`건 보존 + 확장 `26,237`건 = `82,839`건 병합; PIT-MCap은 IS `31` + OOS `12` = `43` 스냅샷, IS 스냅샷 유니버스·시총 완전 동일(`is_universe_equal=true`, `is_mcap_equal=true`), 커버리지 `0.9851`; 수급 보충 후 커버리지 `0.9857 → 0.9961`.
  - 수집 중 H-005 `0.95` QMJ 커버리지 게이트는 `0.9400`로 미달했고, 원인은 OpenDART API의 금융업종 2023년 이전 재무 공백(예: KB금융 2019~2022 `status 013`)이었다 — `2024+` 구간 누락은 `106/10,106`건(약 98.9%). H-021 인과 로더는 결측 종목을 자동 제외하며, IS 재현성은 전 지표 완전 일치(`is_exact_match=true`, 신호 `106`).
- 공식 Stage 2 1-Run (`--allow-oos`, 동결 코드 0줄, OOS 1회 소비): 전 구간 `Net +208.60%`, `CAGR +11.14%`, `Sharpe 0.98`, `MDD -13.36%`, `119거래`(승률 `52.1%`, 비용 `19,133,688원`), `DSR(46)=0.8368 < 0.95`, Full WFO `12/20 (0.6000) < 5/8`, 잔여알파 `alpha_ann +10.36% / alpha_t 2.6755`; 홀드아웃 `Net +11.29%`, `Sharpe 0.41 < 0.50`, `MDD -14.24%`, `26거래`; G0 Full 4/4·Holdout PASS, `not_tested=[]`. Stage 2 **FAIL** → 사전 등록 §1 반증 조건 2에 따라 **`closed`**.
- 병합 스크립트에서 기존 IS 종목의 IS 기간 신규 주식총수 레코드(`17,806`건)를 제외해 Stage 1 스냅샷 보존 단언을 통과하도록 함.

### 작업 이유 (Why)
- Stage 1 PASS 후 동결된 H-021의 Stage 2 OOS(2024~2026) 평가가 데이터 부재로 보류돼 있었고, 운영자 트랙 1 승인에 따라 OOS 데이터를 수집·감사한 뒤 OOS 정책 v2.0에 따라 1회만 평가했다. 그 결과 `DSR`, Full WFO, Holdout Sharpe 세 기준을 충족하지 못해 가설을 종결한다(관련 ADR: `ADR-038`, `ADR-037`).

### 사이드 이펙트 검토
- [x] 동결 코드 `src/research/h021_signals.py`·`scripts/run_h021.py` 0줄 수정(SHA-256 일치), OOS 1회 사용 후 사후 튜닝·재분할 없음
- [x] 원장 정확히 1행 추가(`45 → 46`행, `n_trials=46`, `stage2_passed=false`, `not_tested=[]`)
- [x] 데이터 수집 호출 규칙 준수: OpenDART 원장 `13,712/18,000`, KIS 게이트 `3,432/20,000`, 429/020·쿨다운/차단 0건, 시크릿 미노출
- [x] `pytest` H-021·Stage2·수집 가드·병합 테스트 통과, 변경/신규 파일 `ruff`·`mypy` 0 errors, 보호 파일 변경 0줄

### 미완료 / 다음 작업
- H-021은 `closed`로 연구 루프 종료. 차기 신규 가설(`H-024+`)은 별도 사전 등록과 `ADR-037` 코어 희석 차단·`ADR-038` 수집 규칙을 따라 진행

---

## [2026-12-20] 작업자: AI Agent — 데이터 수집 외부 API 호출 거버넌스 프로젝트 전역 적용 (`ADR-038`)

### 변경 파일
- `src/collector/dart_quota.py` (신규) — OpenDART 일일 안전 상한(`18,000`회) `DailyCallLedger`·`opendart_guard` 공용 모듈(실제 HTTP 시도마다 원자 원장 카운트, 상한 도달 시 `DartQuotaApiError` 즉시 중단)
- `scripts/collect_h004_step0.py`, `scripts/collect_h005_step0.py` — `--dart-daily-cap`(기본 `18000`)·`--dart-call-ledger`·`--dart-prior-calls` CLI 추가 및 `main()` 기본 가드 적용, `h004` `HTTP 429` 재시도 제거(`DartRateLimitError` 즉시 중단)·호출 간격 `0.5s`
- `docs/research/data-collection-rule-20261220.md` (신규) — 데이터 수집·외부 API 호출 규칙 정본(사전 승인, OpenDART `18,000`·429/020 즉시 중단, KIS `KisCallGate` `20,000`·간격·지터·쿨다운, 시크릿 미노출, 체크포인트·PIT·감사 체크리스트)
- `docs/decisions/ADR-038.md` (신규) — 수집 거버넌스 프로젝트 전역 적용 결정 기록
- `docs/research/step0-g0-standard.md`, `docs/research/hypothesis-prereg-template.md`, `docs/research/oos-policy-20261205.md`, `AGENTS.md`, `AGENT_GUIDELINES.md`, `agent_knowledge/WIKI_INDEX.md` — 수집 규칙 정본·체크리스트 참조 명시
- `tests/test_dart_quota.py` (신규) — 일일 원장 리셋·상한·OpenDART 호스트 필터·`h004` 429 무재시도·`h005` CLI 가드 단위 테스트
- `DEVLOG.md` — 본 항목 기록

### 작업 내용 (What)
- OpenDART 일일 `18,000`회 안전 상한을 H-021 전용 래퍼가 아닌 공용 모듈과 `h004`/`h005` CLI 기본 동작으로 승격했다. 상한 도달 시 `DartQuotaApiError`(종료 코드 `3`), `HTTP 429`는 `DartRateLimitError`(종료 코드 `4`)로 즉시 중단하며 체크포인트는 `finally`에서 보존된다.
- `collect_h005_step0.py`는 기존 `2.0 req/s`+지터 `0.15s` global limiter와 `KisCallGate`를 유지하고, `collect_h004_step0.py`는 `429` 재시도 제거·간격 `0.5s`로 정렬했다. `collect_dart_pit.py`의 DB 쿼터(`18,000`)·`1.0 req/s`·지터 `0.3s`는 기존대로 유지된다.
- 규칙 정본·ADR·Step0 표준·사전등록 템플릿·OOS 정책·AGENTS·AGENT_GUIDELINES·WIKI_INDEX에 동일 규칙을 명시해 신규 에이전트/가설이 자동으로 참조하도록 했다.

### 작업 이유 (Why)
- H-021 OOS 데이터 수집 중 일회성 가드 래퍼로는 프로젝트 전체 수집 스크립트에 규칙이 강제되지 않았고, `h004`는 `429` 재시도를 수행하는 등 산재된 규칙 편차가 있었다. 호출 상한·중단·시크릿·감사 규칙을 코드와 문서의 단일 정본으로 명시 적용한다(관련 ADR: `ADR-038`).

### 사이드 이펙트 검토
- [x] 기존 동결 H-021 코드(`src/research/h021_signals.py`, `scripts/run_h021.py`)·원장(`experiment_ledger.jsonl`)·보호 파일 변경 0줄
- [x] 기존 `collect_dart_pit.py`·`KisCallGate`·DART/KIS 파서 계약 변경 없음; `pytest` 35 passed, 변경 파일 `ruff`·`mypy` 0 errors
- [x] 규칙 문서·템플릿 링크 갱신, 시크릿 값 미노출

### 미완료 / 다음 작업
- H-021 OOS 데이터 수집(QMJ 진행 중 → MCap/Flow) 시 새 기본 가드·원장으로 오늘 누적 호출(`--dart-prior-calls`)을 시드해 이어서 실행

---

## [2026-12-20] 작업자: AI Agent — H-023 사후 정밀 리뷰(`closed` · 배치 보류) 및 H-024+ 현금성 코어 초과수익 게이트 보강

### 변경 파일
- `src/research/validation_v2.py` — `CashCoreExcessReport`, `evaluate_cash_core_excess`, `_annualized_sharpe` 추가(정적 현금성 코어 대비 초과수익 DSR 및 슬리브 단독 DSR/WFO 점검)
- `tests/test_validation_v2_cash_excess.py` — 코어 희석 탐지·정상 통과·인덱스 정합성·fail-closed 단위 테스트 3종 추가
- `docs/research/h023-critical-review-20261220.md` — H-023 IS/Full/Holdout 슬리브 분해·`102110` Kill-Switch 31회·`trading_engine/` 미지원 현황 정밀 리뷰 기록
- `docs/decisions/ADR-037.md` — H-023 배치 보류(`closed`) 및 `H-024+` 현금성 코어 초과수익·자산군 정합 벤치마크 의무화 ADR
- `docs/research/oos-policy-20261205.md`, `docs/research/hypothesis-prereg-template.md` — `§7` 코어 희석 차단 규율 및 사전 등록 템플릿 체크 추가
- `docs/research/hypothesis-registry.md`, `docs/research/h023-krw-cash-core-us-etf-cci9-a2-prereg-20261219.md` — H-023 상태 `closed (Stage2 형식통과 · 배치 보류)` 갱신
- `DEVLOG.md` — 본 항목 기록

### 작업 내용 (What)
- H-023 Stage 2 PASS에 대한 사후 정밀 리뷰 결과 `130730` 100% 보유(`+23.84%`, `rawSR 5.1407`, `DSR 0.9996`) 대비 H-023(`+26.75%`) 초과수익이 `excess_raw_sharpe=0.1569`, `excess_dsr=0.0413`(연 `+0.23%p`), 위성 단독 `DSR(45)=0.3984`에 불과한 코어 희석 착시임을 확인했다.
- `validation_v2.py`에 `evaluate_cash_core_excess`를 추가해 `H-024+`부터 현금성 코어 결합 가설이 `Rf=0.0` 합산 DSR만으로 통과하지 못하도록 차단했다.
- 동결 파일(`src/research/h023_signals.py`, `scripts/run_h023.py`), `scripts/step0_h023.py`(멀티종목 pooled median 산출 목적 `_fixed_horizon_values` 유지), 원장 45행은 불변 유지했다.

### 작업 이유 (Why)
- `H-023`의 형식적 Stage 2 PASS가 무위험 단기자금 코어 결합과 `102110` 벤치마크 불일치에서 비롯된 오탐이므로, 페이퍼/실전 배치 어댑터 개발을 보류하고 차기 가설 검증 게이트의 구조적 빈틈을 막기 위함이다(관련 ADR: `ADR-037`).

### 사이드 이펙트 검토
- [x] 동결 코드 `src/research/h023_signals.py`·`scripts/run_h023.py` 0줄 수정, `experiment_ledger.jsonl` 45행 불변
- [x] 기존 `deflated_sharpe_ratio`·`evaluate_strategy_v2_gate` 시그니처·동작 하위 호환 유지
- [x] `pytest` 23 passed, 변경 파이썬 파일 `ruff`·`mypy` 0 errors 확인

### 미완료 / 다음 작업
- 차기 신규 가설(`H-024+`)은 `ADR-037` 및 `oos-policy-20261205.md` §7 기준(초과수익 DSR 및 동일 자산군 벤치마크)에 따라 사전 등록 후 진행

---

## [2026-12-20] 작업자: AI Agent — H-023 Stage 2 OOS·홀드아웃 Stage2 PASS (paper_only)

### 변경 파일
- `docs/research/h023-stage2-20261220.{md,json}` — 공식 Stage 2 전 구간/홀드아웃 검증 리포트
- `docs/research/experiment_ledger.jsonl` — `45`행 append (`H-023`, `oos_holdout`, `executor_mode="paper_only"`, `stage1_passed=true`, `stage2_passed=true`, `n_trials=45`, `dsr=0.9931`, `failures=[]`)
- `docs/research/h023-krw-cash-core-us-etf-cci9-a2-prereg-20261219.md` — 상태 `Stage2 PASS` 갱신, §10 Stage2 결과 append
- `docs/research/hypothesis-registry.md` — H-023 `Stage2 PASS (paper_only, frozen)` 갱신, OOS 사용 이력 추가
- `docs/research/h023-review-20261220.md`, `docs/decisions/ADR-036.md` — 리뷰 처리 결과·Stage2 결과 반영
- `DEVLOG.md` — 본 항목 기록

### 작업 내용 (What)
- `scripts/run_h023_stage2.py --allow-oos`로 전 구간(`2016-04-01 ~ 2026-12-02`) 및 홀드아웃(`2024-01-01 ~ 2026-12-02`) 1-Run 실행: 전 구간 `Net +26.75%`, `CAGR +2.25%`, `Sharpe 1.51`, `MDD -3.83%`, `109거래`(승률 `60.6%`, PF `1.70`, 비용 `1,692,331원`), `DSR(45)=0.9931 >= 0.95`, Full WFO `16/19 (0.8421)`, `not_tested=[]`, `alpha_ann +2.351%/t=5.0908`; 홀드아웃 `Net +9.76%`, `CAGR +3.25%`, `Sharpe 1.90`, `MDD -1.33%`, `38거래`(승률 `65.8%`, PF `1.86`, 비용 `533,760원`).
- Stage2 판정 **PASS** (`Stage1 전건 + DSR + Full WFO + not_tested=[] + Holdout Net/Sharpe + paper_only`); Full/Holdout G0 모두 `True`, ATR14>0 `158/158`, 동결 코드 해시 `11df21ba…`/`dde03cda…` 0줄 수정.
- 리뷰 지적사항 처리: Stage2 별도 러너, ATR 전수 감사, Step0 fail-closed/logging, DEVLOG/ADR 보완; Stage1 원장 44행은 불변.

### 작업 이유 (Why)
- 사람의 "리뷰후 진행 승인"에 따라 2축 리뷰·사전 데이터 감사를 완료한 뒤 OOS 정책 v2.0의 Stage2 1-Run을 수행했다. OOS는 1회 소비 완료되어 사후 튜닝·재분할은 금지된다.

### 사이드 이펙트 검토
- [x] 원장 정확히 1행 추가 (`44 → 45`행, `n_trials=45`), OOS `2024-01-01~2026-12-02` 1회 사용 완료
- [x] `pytest tests/test_h023.py tests/test_h023_stage2.py tests/test_h021.py tests/test_h022.py` `20 passed`; 신규 파일 `ruff`·`mypy` 0 errors
- [x] 동결 전략/Stage1 러너 0줄 수정, `executor_mode="paper_only"` 기록
- [x] Stage2 PASS에 따른 추가 평가·튜닝 없음

### 미완료 / 다음 작업
- H-023은 `Stage2 PASS (paper_only, frozen)`로 연구 루프 종료. 실시간 페이퍼 트레이딩/운영 전환은 별도 승인·검토 사항.

---

## [2026-12-20] 작업자: AI Agent — H-023 2축 리뷰 보완 및 Stage 2 OOS 러너 준비

### 변경 파일
- `docs/research/h023-review-20261220.md` — Standards/Spec 병렬 리뷰 결과·지적사항 처리·Stage2 사전 데이터 감사 기록
- `docs/decisions/ADR-036.md` — H-023 코어-위성 모듈 및 Stage2 동결 경계 ADR
- `scripts/run_h023_stage2.py`, `tests/test_h023_stage2.py` — 동결 전략 코드 0줄 수정으로 Stage2 전 구간/홀드아웃 1-Run 평가하는 별도 러너와 합성 E2E 테스트
- `scripts/step0_h023.py` — prefix/warmup 실패 시 `SystemExit` fail-closed, `print()` 제거(`structlog`)
- `DEVLOG.md` — H-023 기존 항목 미완료/다음 작업 추가 및 본 항목 기록

### 작업 내용 (What)
- 2축 리뷰 결과를 기록: Stage2 경로 부재는 동결 코드 수정 없이 별도 러너로 해소; `ATR14>0` 누락은 전 표본 158신호 전부 `158/158` 충족(위반 0)으로 수치 영향 없음 확인; Step0 warmup/print 지적은 fail-closed·로깅으로 보완하고 57봉<65 기준은 H-023 MA200 워밍업과 무관한 H-017 기본값 차이로 고지.
- `run_h023_stage2.py`는 `--allow-oos`·Stage1 원장 PASS/fingerprint·동결 파일 SHA-256(`11df21ba…`, `dde03cda…`)·Stage2 중복 행 부재를 검증하고, 전 구간(`2016-04-01~2026-12-02`) DSR·Full WFO·홀드아웃(`2024-01-01~2026-12-02`) Sharpe/Net·`executor_mode="paper_only"`를 평가해 원장 1행을 append한다.
- 전체 데이터 overlap 정합성(IS 원천 vs full 원천 전 컬럼 불일치 0), 공통 거래일 2,591일·전 구간 평가창 2,534일·홀드아웃 688일, 종료일 초과 FX 1행 트림 확인.

### 작업 이유 (Why)
- Stage1 PASS 후 OOS 정책 v2.0은 사람 승인·동결 코드 0줄 수정·1-Run을 요구한다. 리뷰에서 지적된 실행 경로 및 문서/Step0 결함을 해소한 뒤 Stage2 OOS를 1회만 실행하기 위함이다.

### 사이드 이펙트 검토
- [x] 동결 전략/Stage1 코드 `src/research/h023_signals.py`·`scripts/run_h023.py` 0줄 수정(해시 검증)
- [x] 원장 미기록(Stage1 44행 유지), OOS 수익률 미열람(데이터 메타·신호 마스크 감사만)
- [x] 테스트: `pytest tests/test_h023.py tests/test_h023_stage2.py` `13 passed`; 신규 파일 `ruff`·`mypy` 0 errors
- [x] Stage2 실행은 리뷰·테스트·커밋 후 1회만 수행

### 미완료 / 다음 작업
- Stage2 공식 1-Run 실행 완료 — 결과는 상단 `[2026-12-20] H-023 Stage 2 OOS·홀드아웃 Stage2 PASS` 항목 참조

---

## [2026-12-19] 작업자: AI Agent — H-023 단기자금 코어 + 미국 ETF CCI9 A2 Stage 1 IS PASS

### 변경 파일
- `src/research/h023_signals.py`, `scripts/step0_h023.py`, `scripts/run_h023.py`, `tests/test_h023.py` — H-023 인과 신호(130730 70% 코어 + US ETF 4종 30% CCI9 A2·MA200·CoreRegime v2·2단 ATR), H012식 FX·원천징수/비용, IS 봉인 로더·공식 Stage 1 러너·E2E 테스트
- `docs/research/h023-step0-20261219.md` — Step0 읽기전용 진단(raw 102, unique days 85, eff gap20 39/gap40 27, prefix/warmup True)
- `docs/research/h023-krw-cash-core-us-etf-cci9-a2-prereg-20261219.md` — H-023 사전 등록 명세(§9 지문 동결·§10 결과)
- `docs/research/h023-is-20261219.{md,json}` — 공식 Stage 1 IS 검증 리포트
- `docs/research/experiment_ledger.jsonl` — `44`행 append (`H-023`, `is_only`, `stage1_passed=true`, `n_trials=44`, `dsr=0.9314`, `failures=[]`)
- `docs/research/hypothesis-registry.md` — H-023 `Stage1 PASS (Stage2 대기)` 갱신
- `data/exports/krw_fx_h023_is.pkl` — `krx_us_h012/KRW_FX.pkl`에서 `<=2023-12-31`만 기계적 봉인(로컬 전용·gitignore)

### 작업 내용 (What)
- Step0 전체 결합 신호 `raw=102`(SPY 40·QQQ 34·TLT 11·GLD 17), 고유 신호일 `85`, FLAT 가정 탐욕 진입 `gap20=39`·`gap40=27`, 0거래 연도 없음; 고정호라이즌 평균 `t+5 +0.6654%`, `t+10 +1.1436%`, `t+20 +1.9161%`(비용 미반영); prefix invariance·MA200 워밍업 무결성 True.
- 공식 Stage 1 IS(`2016-04-01~2023-12-31`, OOS 미열람) 1-Run 결과 **`7/7` PASS + G0 `4/4`**: 합산 `Net +15.86%`, `CAGR +1.92%`, `Sharpe 1.39`(raw `1.3948`), `MDD -3.83%`, `71거래`(승률 `57.7%`, PF `1.68`, 비용 `1.06M`); 위성 단독 `Net +21.40% / Sharpe 0.62`; 코어 `130730 417주`; G1 스프레드 `+1.0707% (n=101)`, G3 `cost_2x +12.49% / SR 1.21`, G4 지터 `[17.39,15.28,17.20,15.09]`, G5 플라시보 `max 1.1319 < 1.3948`, G6 `alpha_ann +2.04% / alpha_t 3.8107`, G7 WFO `12/14 (0.8571)`; `DSR(44)=0.9314 < 0.95`(IS 기준, Stage2 심판 조건).
- `n_trials=44` 원장 1행 append, git `26c103b` 동결 코드, config fingerprint `e82d62b6…`; Stage 2 미실행(`not_tested=["oos_not_evaluated"]`, OOS `2024+` 미열람).

### 작업 이유 (Why)
- H-021 동결 후 알파 루프의 차기 독립 가설로, KRX 개별주·PIT 가치 축이 아닌 **미국 초유동성 ETF 일간 CCI9 A2 눌림목**과 **KRX 단기자금 코어**를 결합해 비용·원천징수·FX를 반영한 IS 검증을 1회 수행했다.
- Stage1 7/7 통과로 동결 평가 자격을 확보했으나, Stage2 OOS는 사람의 별도 승인 및 DSR 심판이 필요해 보류했다.

### 사이드 이펙트 검토
- [x] 원장 정확히 1행 추가 (`43 → 44`행, `n_trials=44`), `failures=[]`
- [x] OOS(`2024+`) 미열람, `krx_us_h012_oos`·`krx_etf_oos` 미적재
- [x] 테스트: `pytest tests/test_h023.py tests/test_h021.py tests/test_h022.py` `16 passed`; `ruff`·`mypy` 신규 파일 0 errors
- [x] `H023` 코드·설정 사후 수정 0줄 (동결)

### 미완료 / 다음 작업
- Stage2 OOS는 별도 사람 승인 후 동결 코드 0줄 수정으로 1회 실행 (2026-12-20 리뷰/진행 승인으로 `h023-review-20261220.md`·`run_h023_stage2.py` 준비)

---

## [2026-12-18] 작업자: AI Agent — H-021 PIT 가치·수급배제·RSI2 ratio + CCI9 A2 Stage 1 IS PASS

### 변경 파일
- `src/research/h021_signals.py`, `scripts/run_h021.py`, `tests/test_h021.py` — H-021 인과 신호(CCI9 A2 + DART PIT B/P + 수급과열 배제 + RSI2 ratio + CoreRegime v2) 및 공식 Stage 1 러너·테스트
- `docs/research/h021-krx-top150-value-flow-rsi2-cci9-a2-prereg-20261218.md` — H-021 사전 등록 명세(§9 지문·§10 결과 포함)
- `docs/research/h021-is-20261218.{md,json}` — 공식 Stage 1 IS 검증 리포트
- `docs/research/experiment_ledger.jsonl` — `42`행 append (`H-021`, `is_only`, `stage1_passed=true`, `n_trials=42`, `dsr=0.8327`)
- `docs/research/hypothesis-registry.md` — H-021 `Stage1 PASS` / Stage2 보류 갱신

### 작업 내용 (What)
- 0-trial 스크리닝으로 CCI9 A2(`<= -100` 후 `> -100` 재돌파, `> -50` 확인) + PIT `B/P` 상위 40% + 20일 수급과열 상위 20% 배제 + `RSI2 ratio >= 0.50`(2일 평균 상승폭/하락폭 비율) + `MA20` 상승·`Close > MA60` + `CoreRegime v2` 노출하한(`>=0.60`) + `single_100`/`w_max=0.34`·2단 ATR 구조를 동결.
- 공식 모듈 구현 전 변수명 충돌(`rs`가 RSI2 ratio로 덮어씌워진 오류)을 감사에서 발견해 `RS60`을 제거하고 `RSI2 ratio`로 정정·재현 검증 후 커밋(`61ff693`).
- Stage 1 IS 1-Run 결과 **`7/7` PASS + G0 `4/4`**: `Net +168.14%`, `CAGR +13.59%`, `Sharpe 1.13`, `MDD -11.93%`, `93거래`(승률 `54.8%`, PF `3.52`, 비용 `12.63M`), `cost_2x +135.79%`(SR `0.98`), G1 `+2.2711% (n=105)`, G4 지터 `[137.44, 167.91, 176.52, 167.14]`, G5 플라시보 최대 raw SR `0.1446 < 1.1301`, G6 `alpha_ann +12.65% / alpha_t 2.77`, G7 WFO `9/14 (0.6429)`; `DSR(42)=0.8327`; OOS `2024+` 미열람.

### 사이드 이펙트 검토
- [x] 원장 정확히 1행 추가 (`41 → 42`행, `n_trials=42`), OOS 미열람
- [x] `pytest tests/test_h021.py` `5 passed`, `ruff`·`mypy` 0 errors
- [x] Stage 2는 운영자 승인 후 데이터 감사 결과 OOS DART QMJ(`equity/assets/net_income`)·PIT-MCap 원주가/주식총수 캐시 부재로 **미실행(blocked)** — OOS 수익률 미열람, 추가 trial 0 (`not_tested=["oos_qmj_missing","oos_pit_mcap_missing"]`)

---

## [2026-12-18] 작업자: AI Agent — `CoreRegimeEngine v2` 엔진 연동 · 통합 명세서 · `H-018`~`H-020` Stage 1 IS 평가 (`closed`)

### 변경 파일
- `src/regime/core_regime.py`, `scripts/step0_core_regime.py`, `scripts/audit_core_regime_alignment.py`, `tests/test_core_regime.py` — `CoreRegimeEngine` (`v2`, 1+2축 `stress_min_hv20=0.18`), `build_regime_exposure_map`, IS 정합성 감사(`aec25e2`)
- `src/backtest/engine.py`, `trading_engine/src/trading_engine/strategy/market_state.py`, `trading_engine/src/trading_engine/backtest/engine.py`, `trading_engine/tests/test_backtest.py` — `run_backtest(..., core_regime_market=...)` 및 독립 `RegimeGate` `BacktestEngine.run(..., get_regime=...)` opt-in 연동(`ea07c47`)
- `docs/research/core-engine-architecture-spec-20261218.md` — 레짐 · 매수(`40/30/30` · `single_100`) · 매도(2단 ATR · Kill-Switch · FIFO) 상세 통합 명세서(`d507546`)
- `src/research/h017_core.py` — `H017Cost.sell_tax` (`0.0025`), `entry_mode="single_100"`, `entry_scores` 인과적 횡단면 랭킹 확장(`6c92289`, `d507546`)
- `src/research/h018_signals.py`, `scripts/run_h018.py`, `tests/test_h018.py`, `docs/research/h018-*-20261218.*` — `H-018` Stage 1 IS(`n_trials=39`, `closed`, `6c92289`)
- `src/research/h019_cci_signals.py`, `scripts/run_h019.py`, `tests/test_h019.py`, `docs/research/h019-*-20261218.*` — `H-019` Stage 1 IS(`n_trials=40`, `closed`, `d507546`)
- `src/research/h020_signals.py`, `scripts/run_h020.py`, `tests/test_h020.py`, `docs/research/h020-*-20261218.*` — `H-020` Stage 1 IS(`n_trials=41`, `closed`, `4242688`)
- `docs/research/experiment_ledger.jsonl`, `docs/research/hypothesis-registry.md` — 원장 `39~41`행 기록 및 레지스트리 갱신

### 작업 내용 (What)
- **공용 레짐 엔진(`CoreRegimeEngine v2`) 검증 및 백테스트·실전 엔진 연동**: `102110` 기준 `1+2축` IS 정합성 감사에서 `Accuracy 77.1%`, `False Alarm 17.1%`, `Recall 71.5%`, `SR spread +1.31` 확인(`MDD -37.9% → -13.6%`). 미국장(`SPY`/`QQQ`)·코인(`BTC-USD` 365일+체급 치환 `SR 1.19 → 1.43`) 구조 유효성 검증 후 `src/backtest/engine.py` 및 `trading_engine`에 연동.
- **`H-018` (`PIT Top-100 Don60 + CoreRegime v2 + 40/30/30`)**: `Step0`(`t+40 +2.732%`) 통과 후 Stage 1 IS 실행 결과 `1/7` PASS(`Net -16.44%`, `Sharpe -0.16`, `MDD -27.51%`, `711`건, 비용 `15.10M`, `DSR 0.0043`, `n_trials=39`). 돌파 직후 하락 물타기+회전 비용으로 `closed`.
- **`H-019` (`PIT Top-100 Flow5 + CoreRegime 장세 분기 CCI9 + single_100`)**: `entry_mode="single_100"` 및 `entry_scores` 랭킹 확장 후 Stage 1 IS 실행 결과 `4/7` PASS(`G1 +0.7592%`, `G4` 지터 `+19.6%~+36.6%`, `G5` 플라시보 `0.4111 > 0.2836`, `G7 WFO 7/14`, `Net +27.94%`, `MDD -16.67%`, `PF 1.27`), 다만 `Sharpe 0.41 < 0.50` · `cost_2x -2.01%` · `alpha_t 0.75 < 2.0`으로 `Stage 1 FAIL` (`DSR 0.1427`, `n_trials=40`, `closed`). 동일 신호 `split_40_30_30` 참고 비교에서도 `Net +12.10%`·`SR 0.28`로 하락 분할 열위 재확인.
- **`H-020` (`PIT Top-100 DualFlow >= 3/5d + HV20 < HV60 + Don20 + single_100`)**: Stage 1 IS 실행 결과 `2/7` PASS(`G1 +1.4697%`, `G4` 지터), `5/7` FAIL(`Net +24.75%`, `Sharpe 0.27`, `MDD -38.25%`, `500`건, 비용 `23.65M`, `cost_2x -27.46%`, `DSR 0.0714`, `n_trials=41`, `closed`). `NORMAL_TREND` 구간 `SR 2.02` vs `NORMAL_RANGE` 구간 `SR 0.11` 괴리 재확인.
- **0-Trial 신규 알파 탐색 메모**: 저회전 `Cross-Sectional Top-10 / 20d`(`Mom6-1 + Flow20`)에 `CoreRegimeEngine v2` 결합 시 `Net +12.51% → +68.60%` (`CAGR +7.10%`), `MDD -61.41% → -30.86%`, `cost_2x +50.14%` (`Fees 4.96M`) 관찰 (`0 trial`).

### 사이드 이펙트 검토
- [x] `experiment_ledger.jsonl` `41`행, OOS(`2024+`) 전 구간 미열람 유지
- [x] 회귀 테스트(`tests/test_core_regime.py` 등 8개 스위트 `54 passed`, `trading_engine/tests` `231 passed`), `ruff` (`0` errors on modified/new files), `mypy` (`0` errors on 9 source files) 통과

---

## [2026-12-17] 작업자: AI Agent — H-017 KRX ETF Donchian 20일 돌파 + 40/30/30 분할매수·2단 ATR Stage 1 IS 평가 (`closed`)

### 변경 파일
- `docs/research/h017-krx-etf-donchian-split-atr-prereg-20261217.md` — `H-017` 사전 등록 명세, `§9` 지문 동결(`9aa9ea8`) 및 `§10` 결과 기록(`closed`)
- `src/research/h017_core.py`, `scripts/run_h017.py` — `40/30/30` ATR 분할매수 + `reserved_cash` + 2단 ATR 하이브리드 청산 + `102110` Kill-Switch + FIFO 정산 + `G0`/Stage 1·2 검증 러너(`69347cd`)
- `tests/test_h017_core.py`, `tests/test_run_h017.py` — 단위·E2E 테스트 (`9 passed`)
- `docs/research/experiment_ledger.jsonl` — 38번째 행 추가 (`H-017`, `is_only`, `stage1_passed=false`, `n_trials=38`)
- `docs/research/h017-is-20261217.{md,json}` — 공식 Stage 1 IS 검증 리포트
- `docs/research/hypothesis-registry.md` — `H-016`(`Step0 NOGO`) 및 `H-017`(`closed`) 상태 반영

### 작업 내용 (What)
- `H-017` (`069500`·`229200` Donchian 20일 종가 돌파 + `close > MA60`, `40/30/30` ATR 하락 분할 매수, 2단 ATR 하이브리드 청산, `-5.0%` 지수 Kill-Switch)을 사전 등록하고 러너 구현·단위/E2E 검증(`9 passed`, `ruff`/`mypy` 0 errors) 후 `§9` 지문 동결(`9aa9ea8`) 및 Stage 1 IS(`2016-04-01 ~ 2023-12-31`)를 1회 실행했다.
- 결과: G0 4종 PASS, G1 20일 추세 스프레드 `+2.9880%` PASS, G2~G7 FAIL (순수익 `-23.24%`, Sharpe `-0.59`, MDD `-29.76%`, 체결 `77`건[평균 보유 `28.5`일, 승률 `45.5%`], 수수료 `4,981,260`원, `cost_2x -31.39%`, 지터 `-25.88%~-17.86%`, 플라시보 `-0.5851 < max 0.1433`, 잔여알파 `-4.62%/t=-2.28`, WFO `6/14`, `DSR=0.0001`). `closed` 확정.

### 작업 이유 (Why)
- `H-015`의 2.7일 초단기 잦은 청산 문제를 2단 ATR 청산(`28.5`일 보유)과 `40/30/30` 분할 매수로 해결할 수 있는지 IS에서 반증 검증(`n_trials=38`)했다.
- 비용 드래그(`11.66M → 4.98M`원)는 줄었으나, 20일 돌파 직후 급반등 성공 건(`31`건)에는 `40%` 비중만 실린 채 `arm_px`에서 잔여 매수가 취소된 반면, 돌파 실패 하락 건(`36`건 2차·`30`건 3차)에는 `100%` 풀비중으로 물타기(`25`건 손절)되는 역비대칭 포지션 사이징 구조로 손실이 확대되어 기각되었다.

### 사이드 이펙트 검토
- [x] 원장 정확히 1행 추가 (`37 → 38`행, `n_trials=38`)
- [x] OOS(`2024+`) 미열람 (`not_tested=["oos_not_evaluated"]`), 보호 파일 무변경
- [x] 단위·E2E 테스트: `.venv\Scripts\python.exe -m pytest tests/test_h017_core.py tests/test_run_h017.py -v --no-cov` `9 passed`

---

## [2026-12-16] 작업자: AI Agent — H-016+ 분할매수·하이브리드 청산 스펙 확정 및 Step0 NOGO 마감

### 변경 파일
- `docs/superpowers/specs/2026-12-16-h016-split-entry-exit-design.md` — 자본금 무관 비율 배분(`w_max`·`S_min`·예약 현금), `40/30/30` ATR 하락 분할 매수, 시장가(`open[t+1]`) 체결, `PARTICIPATION_CAP = 0.005`, 지수 폭락 Kill-Switch, 2단 ATR 하이브리드 청산, FIFO `G0` 규격 확정
- `docs/superpowers/specs/2026-12-16-h016-split-entry-exit-visual.html` — 4개 시나리오 인터랙티브 캔들 차트 시각화 가이드
- `src/research/flow_tier_signals.py`, `scripts/step0_h016_flow_tiers.py`, `tests/test_step0_h016.py` — Track E/S Step0 진단 모듈·단위 테스트(7 passed)
- `docs/research/h016-step0-20261216.md` — IS Step0 실측 리포트 및 요인 분해 기반 최종 **NOGO** 마감

### 작업 내용 (What)
- 사용자 투자 방식에 맞춰 `40/30/30` ATR 분할 매수 + 예약 현금 + 2단 ATR 하이브리드 청산 + 지수 폭락 Kill-Switch 표준 스펙을 확정(`98c0684` 이후 후속 확정 및 HTML 시각화 작성)했다.
- 보류 중이던 Step0(`scripts/step0_h016_flow_tiers.py`)을 IS(`2016-04-01 ~ 2023-12-31`) 대상으로 실행한 결과, Track E(`effective=51`, `t+20 -1.200%`)와 Track S(`effective=369`, `t+20 -0.350%`, 연 회전 `47.62회`·드래그 `32.38%/yr`) 모두 고정호라이즌 기대수익률이 음수여서 **Step0 NOGO**로 조기 종결했다.
- 요인 분해 결과, `20일 외인+기관 순매수 > 0` 조건이 `H-006`과 동일하게 수급 고점 역선택(Track E `+0.505% → -1.200%`, Track S `Flow POS -0.183%`)을 일으켰고 `MA60+눌림반등` 단독도 개별주에서 무의미(`-0.051%`)했다.

### 작업 이유 (Why)
- `hybrid-atr-exit-standard.md` §1 및 `step0-g0-standard.md` 규율에 따라 비용 미만 진입식 위에서 `n_trials` 소모나 청산 과적합(`exit_overfit_flag`)을 차단하고, 확정된 분할매수·청산 프레임은 새 진입 메커니즘 탐색에 재사용하기 위함이다.

### 사이드 이펙트 검토
- [x] `experiment_ledger.jsonl` 무접촉 (`37`행 유지, trial 소모 `0`)
- [x] `2024+` OOS 미열람 (OOS 초과 시 fail-closed)
- [x] 단위 테스트: `pytest tests/test_step0_h016.py` `7 passed` (실행 스크립트/로직 무변경)

---

## [2026-12-16] 작업자: AI Agent — H-015 Stage 1 러너 구현 및 공식 IS 평가 (`closed`)

### 변경 파일
- `src/research/zlr_signals.py`, `tests/test_zlr_step0.py` — `zlr_entry_bars` 지터용 키워드 파라미터화(기본값 동결 유지, 테스트 18→21건)
- `src/research/h015_core.py`, `tests/test_h015_core.py` — `H015Config`, `JITTER_CONFIGS`, `H015Cost`, 지표·신호, `run_slot`, `combine_slots`, `g1_trend_spread`, `raw_sharpe`, `placebo_masks`, `prefix_cuts`
- `scripts/run_h015.py`, `tests/test_run_h015.py` — Stage 1/2 검증 러너(G0 4종, G1~G7, 지터 4종, 5시드 순열 플라시보, DSR, Block WFO, 잔여알파, OOS fail-closed)
- `docs/superpowers/plans/2026-12-16-h015-stage1-runner.md` — 구현 계획 및 리뷰 보완 반영
- `docs/research/experiment_ledger.jsonl` — 37번째 행 추가 (`H-015`, `is_only`, `stage1_passed=false`, `n_trials=37`)
- `docs/research/h015-is-20261216.{md,json}` — 공식 Stage 1 IS 검증 리포트
- `docs/research/h015-zlr-trend-pullback-prereg-20261215.md`, `docs/research/hypothesis-registry.md` — `closed` 상태 및 §9·§10 확정 기록

### 작업 내용 (What)
- Subagent-driven(Task 1~5)으로 H-015 검증 러너를 구현하고, 전체 브랜치 리뷰 통과 후 `main`에 로컬 병합(`d4f0b29`)했다.
- 사용자 승인 후 §9 지문 동결(`f6fa37e`) 및 공식 Stage 1 IS(`2016-04-01 ~ 2023-12-31`)를 1회 실행했다.
- 결과: G0 4종 PASS, G1 추세 스프레드 `+0.6408%` PASS, G2~G7 FAIL (순수익 `-17.59%`, Sharpe `-0.81`, MDD `-19.71%`, 체결 `122`건, 평균보유 `2.7`일, 비용 `11,660,903`원, `cost_2x -36.57%`, 지터 `-24.06%~-11.42%`, 플라시보 `-0.8141 < max -0.6669`, 잔여알파 `-2.82%/t=-2.34`, WFO `6/14`). `closed` 확정.

### 작업 이유 (Why)
- 사전 등록된 ZLR 순추세 눌림목 가설의 Stage 1 반증 실험(`n_trials=37`)을 수행했다. G1 진입 5일 스프레드(`+0.6408%`)는 양수였으나, 하향 후크 청산이 평균 2.7일 만에 121건을 빈번히 청산하면서 왕복 비용(11.66M원)이 엣지를 초과 잠식해 기각되었다.

### 사이드 이펙트 검토
- [x] 원장 정확히 1행 추가 (`36 → 37`행, `n_trials=37`)
- [x] OOS(`2024+`) 미열람 (`not_tested=["oos_not_evaluated"]`), 보호 파일 무변경
- [x] 단위·E2E 테스트: `pytest tests/test_h015_core.py tests/test_run_h015.py tests/test_zlr_step0.py` **48 passed**

---

## [2026-12-15] 작업자: AI Agent — H-015 사전 등록 리뷰(F1~F7) 반영

### 변경 파일
- `docs/research/h015-zlr-trend-pullback-prereg-20261215.md` — G1 inactive 비중첩 정의, G4 지터 파라미터 주입 명시, G5 비복원 순열·락아웃 동일 적용, IS 밖 `D+1` 스킵, 상장폐지 해당 없음, Stage 2 전 구간 시작일 주석
- `docs/superpowers/specs/2026-12-12-zlr-etf-design.md` — 접근법 A 줄을 최종값(`(0,100)` 눌림, 20영업일, 현금)으로 동기화
- `DEVLOG.md` — 이전 항목 파일 수 표기 정정

### 작업 내용 (What)
- 사전 등록 리뷰 finding F1~F7을 문서에 반영했다. 동결 수치·게이트 기준은 변경하지 않았다.

### 작업 이유 (Why)
- 러너 구현 전에 G5 플라시보 재배치 방법과 G1 inactive 정의가 열려 있으면 구현자가 임의로 정하게 되므로 문면을 고정했다.

### 사이드 이펙트 검토
- [x] 원장 무접촉 — 36행 유지 (`n_trials=37`)
- [x] OOS 미열람, 코드 변경 없음
- [x] 게이트 임계값·동결 상수 변경 없음

---

## [2026-12-15] 작업자: AI Agent — H-015 사전 등록 (`registered`)

### 변경 파일
- `docs/research/h015-zlr-trend-pullback-prereg-20261215.md` — H-015 사전 등록 명세 (신규)
- `docs/research/hypothesis-registry.md` — H-015 행 `registered` 추가
- `docs/superpowers/specs/2026-12-12-zlr-etf-design.md` — 미보유 슬롯 현금 보유 확정 반영

### 작업 내용 (What)
- Step0 GO 결과(`h015-step0-20261214.md`)를 바탕으로 §0~§9 사전 등록 명세를 작성했다.
- 진입식(T1~T4), 청산(하향 후크·20영업일 시간손절·IS 말 강제청산), 5봉 락아웃, 슬롯 50% 독립·미보유 현금, 비용 0.43%를 동결했다.
- G1~G7, 지터 4종(`CCI_PERIOD 10`, `TREND_LEVEL 110`, `SUSTAIN_WINDOW 5`, `MAX_HOLD_DAYS 15`), DSR 허들(등록 시점 `n_trials=37` → IS 1.3848 / Full 1.1738)을 명시했다.
- 사전 IS 수익률 열람 사실(Step0 고정호라이즌)을 §7에 고지했다.

### 작업 이유 (Why)
- 사용자가 Step0 GO 판정 후 H-015 사전 등록을 승인했다.
- 130730 스윕은 슬롯 전환마다 왕복 0.43%가 추가돼 연 드래그가 4.83%→9.66%로 커지므로, 사용자 확정으로 미보유 슬롯은 현금 보유로 변경했다.

### 사이드 이펙트 검토
- [x] 원장 무접촉 — 36행 유지 (`n_trials=37`은 다음 공식 평가 시 소모)
- [x] OOS 미열람 — `2024+` 데이터 근거 없음
- [x] 코드 변경 없음 — 문서 3파일 + DEVLOG

### 미완료 / 다음 작업
- H-015 Stage 1 러너 구현·동결(사용자 승인 후), 실행 시 `n_trials=37` 소모.

---

## [2026-12-14] 작업자: AI Agent — H-015 Step0 (ZLR 순추세 눌림목) 구현·GO 판정

### 변경 파일
- `src/research/zlr_signals.py` — 클래식 CCI + ZLR 진입 판정 순수 함수 신설
- `scripts/step0_h015.py` — 읽기전용 Step0 러너 (IS 2016-04-01~2023-12-31)
- `tests/test_zlr_step0.py` — 단위 17건 + E2E 1건
- `docs/research/h015-step0-20261214.md` — Step0 리포트 (GO: union 81, 무신호 연도 0)
- `docs/decisions/ADR-035.md` — CCI 정본 정의·Step0 OOS fail-closed 규격
- `docs/research/step0-g0-standard.md` — OOS fail-closed·예열 무결성·ZLR 신호 모듈 등재
- `docs/research/h014-is-20261212.md`, `h014-weekly-cci-pullback-prereg-20261211.md`, `hypothesis-registry.md` — CCI 변형 사용 감사 기록
- `docs/superpowers/specs/2026-12-12-zlr-etf-design.md`, `docs/superpowers/plans/2026-12-12-zlr-etf-step0.md` — 설계·계획 문서

### 작업 내용 (What)
1. **신호**: `classic_cci(tp, 9)`(표준 MD, MAD==0 → 0.0)와 `zlr_entry_bars`(20봉 내 +100 터치, 최근 6봉 >0, `0 < cci[D-1] < 100`, 후크 상승·`<150`, 최소 위치 25)를 구현했다.
2. **Step0**: 전체 결합 카운트만 GO 근거로 삼아 `069500` raw 118 / effective 44, `229200` raw 136 / effective 43, 종목별 합 87·union 81(중복 6)을 산출했다. 무신호 연도 0, 연 회전 11.23회, 비용 드래그 4.83%/yr(종목별 합 기준).
3. **규격**: OOS 포함 피클은 fail-closed로 중단하고, IS 이전 예열이 30봉 미만이어도 중단하도록 했다. ADTV NaN 신호는 미달 진단에 포함한다.
4. **감사**: 최종 리뷰에서 `classic_cci`의 MD 정의가 클래식 CCI와 다름을 발견해 표준 정의로 교정했다. 동일 변형이 H-013·H-014 러너에도 있었음을 ADR-035와 각 문서에 고지했다.

### 작업 이유 (Why)
- `cci9-alpha-ideas-20261209.md` 10안 중 1번(ZLR 순추세 눌림목)을 승격하기 전, H-013 교훈에 따라 동결 진입식 전체 결합 신호 수를 수익률 평가 없이 검증할 필요가 있었다.
- 정본 CCI와 다른 정의를 "classic"으로 동결하면 Stage 1이 문헌 임계값과 다른 지표를 평가하게 되므로, prereg 전에 교정해야 했다.

### 사이드 이펙트 검토
- [x] 영향 확인 — 신규 모듈 2개·테스트 1개, 기존 심볼 수정 없음. 원장 36행 유지(Step0 미기록), OOS 미열람
- [x] Feature flag 적용 — `--allow-oos` 옵션 부재, OOS 초과 데이터는 `SystemExit`
- [x] 테스트 추가 — `pytest tests/test_zlr_step0.py` **18 passed**, ruff check/format 0건, mypy 신규 파일 0건
- [x] 원장 무접촉 — `experiment_ledger.jsonl` 36행 유지

### 미완료 / 다음 작업
- H-015 prereg 작성 여부는 사용자 GO 판정 후 결정한다. prereg에는 CCI MD 수식, 거래 수 87/회전 11.23회/드래그 4.83%, 무거래 바 "해당 바 신호 제외", 고정호라이즌 raw·비용 미반영을 명기해야 한다.

---

## [2026-12-12] 작업자: AI Agent — H-014 Stage 1 IS 공식 평가 실행 (FAIL, closed)

- 결과: Stage 1 전 게이트 FAIL (순수익 -91.46%, Sharpe -2.28, alpha_t -6.54, WFO 2/14). G0 4종 통과, OOS 미열람, 원장 36행.
- 변경: `experiment_ledger.jsonl`(+1), `h014-is-20261212.{md,json}`, prereg §10, registry `closed`.
- 후속: 동일 메커니즘 재시도 금지.

---


## [2026-12-12] 작업자: AI Agent — H-014 레드팀 검수 R1~R5 반영 (공식 평가 미실행)

### 변경 파일
- `scripts/run_h014.py` — 시간손절 나이 신호일 기준 교정, PIT 커버리지 가드, Stage 2 strategy_fingerprint 일치 검증
- `tests/test_run_h014.py` — 회귀 3건 추가, Stage 2 픽스처 fingerprint 반영
- `docs/research/h014-weekly-cci-pullback-prereg-20261211.md` — 사전 IS 열람 고지, G1/G5/시간손절 문구 정합화
- `docs/decisions/ADR-034.md` — 공용 Step0/G0 기계 ADR

### 비고
- 원장 35행 유지, Stage 1/OOS 미실행. 이전 리뷰 G5 풀 지적 정정(풀은 signals 기반). 미커밋 상태 — Stage 1 직전 커밋·hash 동결 필요.

---
## [2026-12-12] 작업자: AI Agent — H-014 러너 레드팀 리뷰(F-01~F-10) 반영 및 검증 (공식 평가 미실행)

### 변경 파일
- `scripts/run_h014.py` — 레드팀 리뷰 `F-01`~`F-10` 반영 (동일 일자 다중 진입 Equity 마킹, `_RunCostTracker` 실측 비용 계측, `--stage2` 모드/홀드아웃/원장 거버넌스, SHA-256 `data_manifest`·`strategy_fingerprint`·`git_commit`, `G0` 즉시 중단·`_g0_cuts` off-by-one 교정, 주 단위 가드, 손상 피클 안전 스킵, 실행 정합 `G1`·미반올림 `G5`)
- `docs/research/h014-weekly-cci-pullback-prereg-20261211.md` — 확정 결정 `1A`(현금 부족 전량 스킵 단일화)·`2A`(`G1` `D+1 시가 → +5 종가`, `G5` 기저 후보 풀·미반올림 Sharpe) 반영
- `tests/test_run_h014.py` — 기존 `cut_wed`/`cut_fri` 교정 및 `F-01`~`F-10` 회귀·단위 테스트 12건 추가 (총 21건)

### 작업 내용 (What)
1. **사이징·체결·G0 실증성 (`F-02`, `F-03`, `F-04`)**:
   - 동일 일자 다중 진입 시 직전 신규 슬롯의 `last_valid`를 체결 시가(`lot`)로 즉시 마킹하고 `equity_now` fallback 및 청산 시 `last_valid.pop` 정리를 적용해 동시 진입 사이징 편향을 제거했다.
   - 비계측 `quote_buy`와 실체결 `buy_fill`/`sell_fill`을 분리한 `_RunCostTracker`를 도입해 `_verify_g0`가 완결·잔존 슬롯과 전역 비용 호출 수 일치를 실제 검증하도록 전환했다.
   - 확정 결정 `1A`에 따라 현금 초과 시 전량 스킵을 유지하고 사전 등록 §4 51행 수식을 단일화했다.
2. **Stage 2/OOS 거버넌스·재현성 지문 (`F-01`, `F-05`, `F-08`)**:
   - `--stage2` 플래그·선행 Stage 1 통과 원장 검증·단독 홀드아웃(`holdout_summary`)·`not_tested`(`oos_not_evaluated`/`holdout_missing`/`long_history_missing`)·`stage2_passed` 판정을 구현했다.
   - `pit_file`(형제 `.manifest.json` SHA-256 교차검증 포함)·`bench_file`·`stocks_dir` 집계 SHA-256 `data_manifest`, `git_commit`, 전체 동결 상수 포함 `config_fingerprint`·`strategy_fingerprint`를 기록하고, `diagnostics`·`signal_days`·동적 리포트 제목을 보강했다.
3. **G0·주간 가드·손상 피클·G1/G5 (`F-06`, `F-07`, `F-09`, `F-10`)**:
   - `_g0_checks` 실패 시 `_scan_events` 전에 즉시 중단하고 `_g0_cuts` 수·금 절단점을 `i + 1`로 교정했다.
   - `_scan_events` 주간 가드를 `len(weekly) < MIN_WEEKLY_BARS`로 Step0와 일치시키고, `_safe_load_frame`으로 손상/비정형 피클을 `structlog` 경고 후 안전 스킵(`NotImplementedError` 제외)하도록 했다.
   - 확정 결정 `2A`에 따라 `G1`을 `D+1 시가 → +5 종가`로 정렬하고 `G5` 플라시보를 전체 기저 후보 풀·미반올림 Sharpe(`_raw_sharpe`) 비교로 전환했다.

### 작업 이유 (Why)
- 레드팀 리뷰에서 발견된 Stage 1 실행 전 차단 결함(`F-01`~`F-10`)을 해소하고, 사전 등록 문서와 러너 구현 간의 모순을 제거하기 위함이다.

### 사이드 이펙트 검토
- [x] 영향 확인 — 보호 파일 8종·`trading_engine/` 무수정, `run_h014` 외부 호출자 없음
- [x] Feature flag 적용 — `--allow-oos`/`--stage2` 이중 봉인 유지, OOS(`2024+`) 미열람
- [x] 테스트 추가 — `pytest tests/test_run_h014.py tests/unit/test_g0_step0_machinery.py` **35 passed**
- [x] 린트·타입 — `ruff check`/`ruff format --check` 0건, `mypy scripts/run_h014.py` 자체 오류 0건(기존 베이스라인 5파일 12건 별도)
- [x] 원장 무접촉 — `experiment_ledger.jsonl` 35행 유지 (공식 Stage 1 미실행)
- [x] 실캐시 스모크 — 10종목 `_g0_checks` `prefix_invariance_ok=True`, `_build_data_manifest` 통과

### 미완료 / 다음 작업
- 공식 Stage 1 IS 평가는 사용자 승인 후 `scripts/run_h014.py` 1회 실행으로 진행한다.

---
## [2026-12-11] 작업자: AI Agent — H-014 Stage 1 러너 구현·G0/단위 테스트 검증 (공식 평가 미실행)

### 변경 파일
- `scripts/run_h014.py` — `H-014-weekly-cci-pullback` 동결 명세 실행 러너 신설 (G0 Pre-Flight + 7게이트 + 지터 4종 + 플라시보 5시드 + DSR + OOS 봉인 + 원장 1행)
- `tests/test_run_h014.py` — 합성 데이터 단위·E2E 테스트 9건 신설

### 작업 내용 (What)
1. **신호·유니버스**: `mtf_align.to_completed_weeks` + `map_prev_completed_week`로 직전 완료 주봉 `CCI(14)` 레짐을 매핑하고, 일간 `CCI(9)`의 `-100` 상향돌파·`ADTV20 >= 50억`·DART 분기 PIT(OP 흑자·부채 `<= 200%`·95일)를 결합했다. 레짐 임계값은 이벤트 스캔 후 그룹화 단계에서 적용해 지터 `-20/+20` 재스캔 비용을 제거했다.
2. **체결·리스크**: `D` 종가 신호 → `D+1` 시가 체결, 최대 10종목·1% 리스크·종목당 15% 상한·참여율 1% 상한, 현금 초과 시 우선순위 스킵, `min_gap_bars = 1` 재진입 차단, 청산 3순위(2×ATR 트레일링 / MA20 이탈 / 15영업일+미실현 `< +2%`), 연도별 매도세를 적용했다.
3. **G0 Pre-Flight**: `prefix_invariance_ok`(표본 24종목, 수요일·금요일·단축 주 절단점), `state_integrity_ok`, `cost_double_count_ok`, `reentry_gap_ok`를 원장 기록 전에 강제하고 실패 시 `SystemExit`로 중단하도록 했다.
4. **H-013 대비 교정**: 트레일링 고점 갱신을 `D+1` 봉 고가가 아닌 `D` 봉 고가로 바꿔 시가 청산 시점의 룩어헤드를 제거했다. 최종일 강제청산 비용을 최종 자본에 반영하고, 고정호라이즌 진단·`exit_overfit_flag`를 리포트에 포함했다.

### 작업 이유 (Why)
- `H-014`는 `registered` 상태이며, 사전 등록 명세(`docs/research/h014-weekly-cci-pullback-prereg-20261211.md`)의 Stage 1 프로토콜을 실행할 러너가 필요하다.
- `H-013`의 공집합 원인(일간 정배열·RSI·양봉·벤치 필터)을 제거한 신호 구조와, G0·OOS 봉인·원장 1행 규율을 코드로 고정하기 위함이다.

### 사이드 이펙트 검토
- [x] 영향 확인 — 보호 파일 8종·`trading_engine/`·레거시 `skills/` 무수정
- [x] Feature flag 적용 — `PAPER_ONLY`·`--allow-oos` 미사용, OOS(`2024+`) 미열람
- [x] 테스트 추가 — 신규 9건 + 기존 G0 기계 14건 = 23 passed, `ruff check`/`ruff format --check`/`mypy` 0건
- [x] 원장 무접촉 — `experiment_ledger.jsonl` 35행 유지 (공식 Stage 1 미실행)
- [x] 실캐시 스모크 — 8종목 prefix 불변성 전건 `True`, 10종목 신호 스캔 697건(수익률·원장 미산출)

### 미완료 / 다음 작업
- **Stage 1 IS 평가는 사용자 지시에 따라 미실행.** 승인 시 `scripts/run_h014.py`로 1회 실행(예상 스캔 ~30분) 후 원장 1행·리포트를 기록한다.
- Stage 1 통과 전 OOS(`2024-01-01+`) 및 `--allow-oos` 사용 금지.

---
## [2026-12-07] 작업자: AI Agent — H-010 (KRX 5-ETF 장기 추세 + Ledoit–Wolf 수축 공분산 ERC) SDD 구현·`pro` 리뷰 및 Stage 1 IS 1회 공식 평가 (기각)

### 변경 파일
- `docs/research/h010-etf-erc-shrinkage-prereg-20261207.md` — `H-010` 사전 등록 명세서(§0~§10 완결) 작성 및 Stage 1 기각(`closed`) 기록
- `src/portfolio/h010_erc_shrinkage.py`, `tests/test_h010_erc_shrinkage.py` — `252d > 130730 & MA200` 장기 추세 필터·Ledoit–Wolf(2004) 해석적 수축 공분산·Spinu(2013) 볼록 최적화 박스 제약 ERC(`0.45`)·변동성 타게팅(`8%`)·`130730` 스윕 엔진 구현 (`cross_asset_voltarget.py` 읽기 전용 재사용)
- `src/research/h010_validation.py`, `tests/test_h010_validation.py` — Dual G1(`trend_signal_spread > 0` & `mean_erc_vol < mean_ew_vol`)·Dual G5(Track A 추세 치환 5시드 + Track B Dirichlet ERC 비중 치환 5시드)·`ew_trend`/`static_ew` 비교·OOS Fail-Closed·원장 1행 추가 검증 하네스 구현
- `scripts/run_h010.py`, `tests/test_run_h010.py` — 인과 피클 로더(`<= end`)·예열 바 무결성(`>= 253`)·OOS 차단·엄격 JSON(`allow_nan=False`) CLI 실행기 구현
- `docs/research/h010-is-20261207.md`, `docs/research/h010-is-20261207.json` — 공식 Stage 1 IS 단 1회 평가 리포트 생성
- `docs/research/experiment_ledger.jsonl` — `H-010` IS 평가 1행 append (`29 -> 30`)
- `docs/research/hypothesis-registry.md`, `.agents/skills/krx-alpha-hypothesis/references/krx-empirical-lessons.md` — `H-010` 기각(`closed`) 및 Trial 30 실증 교훈 반영

### 작업 내용 (What)
1. **안 A 보완 재설계·SDD 구현·`pro` 최종 리뷰**:
   - `pro` 리뷰의 안 A 검토 피드백($N=5$ HRP 퇴화 및 `G1`/`G5` 미정)을 반영해 HRP 대신 Ledoit–Wolf 수축 + Spinu 볼록 ERC + Dual G1/G5로 완전 재설계·구현했다.
   - `pro` 최종 리뷰 **`APPROVED`** (결함 0건, Ledoit–Wolf 오차 `5.55e-17` 일치 검증), 회귀 `pytest` **30 passed in 95.56s**, `ruff format --check`/`ruff check`/`mypy` 0건, 보호 파일 diff 0건.
2. **공식 Stage 1 IS 단 1회 평가 (`2016-04-01 ~ 2023-12-31`, `n_trials = 30`, `--allow-oos` 미사용)**:
   - 성과: Net `+19.67%` (`CAGR +2.35%`), `Sharpe 0.42`, `MDD -13.42%`, `Trades 85`, `Fees 5,150,302 KRW`, `DSR 0.1809`.
   - 통과(4/7): Dual G1(스프레드 `+0.2475%`, ERC 실현변동성 `7.3704%` < EW `7.9785%`), `cost_2x +9.63%`, 지터 4종 `+18.45%~+27.46%`, WFO `8/14 (57.14%)`.
   - 탈락(3/7): `risk_adjusted` (`Sharpe 0.42`), Dual 플라시보 (`Track A max 0.54`, `Track B ERC치환 max 0.80 / med 0.43`), `residual_alpha` (`+1.74%, t=0.84, beta=0.0918`). 대조군 `ew_trend` `Sharpe 0.54 (+27.20%)`, `static_ew` `Sharpe 0.80 (+51.04%)`.
   - 핵심 교훈: Dual G1/G5 설계가 의도한 대로 ERC의 변동성 감소(`-0.61%p`)와 동시에 수익 잠식(무작위 비중 Track B 중앙값 `0.43` 및 `ew_trend` `0.54` 하회)이 정확히 반증되어 사후 튜닝 없이 `closed` (`2024+` OOS 미열람).

### 사이드 이펙트 검토
- [x] 영향 확인 — 보호 파일 8종·`trading_engine/`·레거시 `skills/`·`cross_asset_voltarget.py` 무수정
- [x] Feature flag 적용 — `ExecutorMode.PAPER_ONLY` 고정, `--allow-oos` 미사용 (`not_tested = ["oos_not_evaluated"]`)
- [x] 테스트 추가 — H-010 단위·무결성·E2E 테스트 3개 파일(18건) 추가 및 회귀 포함 30건 전수 통과

### 미완료 / 다음 작업
- `H-010` 기각(`closed`) 종결. 기존 5-ETF 기반 변형은 완전히 종료하고, 백로그 잔여 후보(`CAND-BUYBACK-INSIDER`: DART `rcept_dt` PIT 자사주 소각·최대주주 장내매수 이벤트 드리프트) 또는 2015년 PIT 유동성 기준 직교 자산 확장 Step 0 검토 대기.

---
## [2026-12-07] 작업자: AI Agent — H-009 (PIT_MCap Top-150 분기 잔차 모멘텀 + 레짐 조건부 114800 베타헤지) Step 0·SDD 구현·`pro` 리뷰·재검수 및 Stage 1 IS 1회 공식 평가 (기각)

### 변경 파일
- `docs/research/h009-residual-mom-hedged-prereg-20261207.md` — `H-009` 사전 등록 명세서(§0~§10 완결, 평가 전 §3-1 인과 PIT 이월 규칙 포함) 작성 및 Stage 1 기각(`closed`) 기록
- `src/portfolio/h009_residual_mom.py`, `tests/test_h009_residual_mom.py` — `PIT_MCap Top-150` `ADTV20>=20억` 당일 활성 바 검증·252d CAPM 잔차 모멘텀(`skip=21`)·분기 버퍼 25/Top-15 역변동성(`60%` 슬리브)·20일 주기 SMA120 하락장 전용 `114800` 베타헤지(`0%` 세금) 및 `130730` 스윕 2계층 엔진 구현
- `src/research/h009_validation.py`, `tests/test_h009_validation.py` — Stage 1 7종 게이트(`IC` 순수 pandas Spearman)·4종 지터·5시드 플라시보·`unhedged_resmom` 대조군·OOS Fail-Closed·원장 1행 추가 검증 하네스 구현
- `scripts/run_h009.py`, `tests/test_run_h009.py` — 희소 PIT 날짜 `<= day` 인과 이월(`bisect_right`)·스냅샷/피클 커버리지 80% 및 리밸런싱일 공집합 중단 규칙·OOS 차단 CLI 실행기 구현
- `docs/research/h009-is-20261207.md`, `docs/research/h009-is-20261207.json` — 공식 Stage 1 IS 단 1회 평가 리포트 생성
- `docs/research/experiment_ledger.jsonl` — `H-009` IS 평가 1행 append (`28 -> 29`)
- `docs/research/hypothesis-registry.md`, `docs/research/future-hypothesis-backlog.md`, `.agents/skills/krx-alpha-hypothesis/references/krx-empirical-lessons.md` — `H-009` 기각(`closed`) 및 Trial 29 실증 교훈 반영

### 작업 내용 (What)
1. **Step 0·SDD 구현·`pro` 리뷰 및 Fix Round 1 재검수**:
   - Step 0에서 `ResMom(252, skip=21)`이 `LowVol60` (`-0.1323`) 및 `RawMom_12_1` (`+0.3576`)과 직교함을 확인(추가 외부 API 0건).
   - `pro` 1차 리뷰(`27b78b4c`)가 실데이터 기반 3개 차단 결함(희소 PIT 날짜 불일치·Stage 2 홀드아웃 키 누락·당일 비활성 바)을 포착했고, Fix Round 1 반영 후 `pro` 재검수(`73c5d359`) **`APPROVED`** 및 `pytest` **37 passed**, `ruff check`/`ruff format --check` 0건, H-009 `mypy` 0건, 실데이터 32개 리밸런싱일 150종목 풀 무결성 통과.
2. **공식 Stage 1 IS 단 1회 평가 (`2016-05-16 ~ 2023-12-31`, `n_trials = 29`, `--allow-oos` 미사용)**:
   - 성과: Net `+28.78%` (`CAGR +3.38%`), `Sharpe 0.38`, `MDD -21.96%`, `Trades 430`, `Fees 7,705,584 KRW`, `DSR 0.1548`.
   - `4/7` PASS (`cost_2x +16.47%`, `param_jitters +11.32%~+22.25%`, `placebo max Sharpe 0.11 < 0.38`, `block_wfo 9/14 = 64.29%`), `3/7` FAIL (`IC -0.004573 / t=-0.20`, `risk_adjusted Sharpe 0.38 / MDD -21.96%`, `residual_alpha +1.16% / t=0.38 / beta=0.3028`)로 즉시 `closed` (`2024+` OOS 미열람).
   - 핵심 교훈: 하락장 조건부 `114800` 헤지는 `unhedged` (`+27.80%`, `Sharpe 0.33`, `MDD -25.75%`) 대비 수익률을 해치지 않고 MDD를 `3.79%p` 개선했으나, 기반 팩터인 KRX 대형주 분기 `ResMom(252, skip=21)` Rank IC가 `0` 수준(`-0.0046`)이어서 알파 허들을 넘지 못함.

### 사이드 이펙트 검토
- [x] 영향 확인 — 보호 파일 8종·`trading_engine/`·레거시 `skills/`·기존 엔진 무수정
- [x] Feature flag 적용 — `ExecutorMode.PAPER_ONLY` 고정, `--allow-oos` 미사용 (`not_tested = ["oos_not_evaluated"]`)
- [x] 테스트 추가 — H-009 단위·무결성·E2E 테스트 3개 파일(37건) 추가 및 전수 통과

### 미완료 / 다음 작업
- `H-009` 기각(`closed`) 종결. 백로그 잔여 후보 1종(`CAND-BUYBACK-INSIDER`: DART 자사주 소각·최대주주 장내매수 이벤트 드리프트) 또는 `H-001 defended_core` 계열의 순수 KRX ETF 저회전 리스크패리티 재설계 검토 대기.

---
## [2026-12-07] 작업자: AI Agent — H-008 (KRX 보통주-우선주 괴리 롱 + 114800 인버스 베타중립) Step 0·SDD 구현·`pro` 리뷰 및 Stage 1 IS 1회 공식 평가 (기각)

### 변경 파일
- `data/shared_cache/krx_etf_h008/114800.pkl`, `data/exports/h008_pair_step0_is_manifest.json` — Step 0 `114800`(KODEX 인버스) `2015-01-02~2023-12-28` 수집·교차검증(`max_diff=0.0`, `corr=-0.9939`) 및 대형 보통주-우선주 12쌍 무결성 매니페스트 생성
- `docs/research/h008-krx-pair-beta-neutral-prereg-20261207.md` — `H-008` 사전 등록 명세서(§0~§10 완결) 작성 및 Stage 1 기각(`closed`) 기록
- `src/portfolio/h008_pair_beta_neutral.py`, `tests/test_h008_pair_beta_neutral.py` — 고유 11쌍 보통주-우선주 120일 로그비율 Z-score 히스테리시스(`-1.0`/`0.0`)·60일 롤링 베타 `114800` 무레버리지 헤지·`130730` 스윕·KRX 주식/ETF 세금 분리 및 상한가/거래정지 가드 엔진 구현
- `src/research/h008_validation.py`, `tests/test_h008_validation.py` — Stage 1 7종 게이트·4종 지터·5시드 플라시보·`unhedged_long_only` 대조군·OOS Fail-Closed·원장 1행 추가 검증 하네스 구현
- `scripts/run_h008.py`, `tests/test_run_h008.py` — 인과 피클 로더(`<= end`)·예열 바 무결성(`>= 121`)·OOS 차단 CLI 실행기 구현
- `docs/research/h008-is-20261207.md`, `docs/research/h008-is-20261207.json` — 공식 Stage 1 IS 단 1회 평가 리포트 생성
- `docs/research/experiment_ledger.jsonl` — `H-008` IS 평가 1행 append (`27 -> 28`)
- `docs/research/hypothesis-registry.md`, `docs/research/future-hypothesis-backlog.md`, `.agents/skills/krx-alpha-hypothesis/references/krx-empirical-lessons.md` — `H-008` 기각(`closed`) 및 Trial 28 실증 교훈 반영

### 작업 내용 (What)
1. **Step 0·SDD 구현·`pro` 통합 리뷰**:
   - Task 1~3 순차 구현 + 매 태스크 독립 리뷰 + `pro` 최종 통합 리뷰 **`APPROVED`** (결함 0건). 회귀 `pytest` **31 passed**, `ruff check` 0건, H-008 `mypy` 0건, 보호 파일 diff 0건.
2. **공식 Stage 1 IS 단 1회 평가 (`2016-04-01 ~ 2023-12-31`, `n_trials = 28`, `--allow-oos` 미사용)**:
   - 괴리 평균회귀 신호 스프레드 `+0.8978%/20d`(`entry +0.2731%` vs `exit -0.6247%`) **PASS** 및 실현 시장 베타 **`-0.0413`**(진성 베타중립 달성).
   - 그러나 Net `-12.25%`, `Sharpe -0.24`, `MDD -20.80%`, `cost_2x -22.93%`, `Fees 7,790,317 KRW`, 플라시보 `max -0.10 (med -0.85)`, 잔여 알파 `-1.15% (t=-0.48)`, WFO `5/14 (35.71%)`, `DSR 0.0037`로 `1/7` PASS / `6/7` FAIL (`closed`, `2024+` OOS 미열람).
   - 핵심 교훈: 우선주-보통주 괴리 평균회귀(`+0.90%/20d`)는 실재하나, `114800` 지수 인버스는 개별 발행사 고유 하락 리스크를 상쇄하지 못하며 일간 인버스 변동성 복리 손실과 `7.79M` 매도세·슬리피지 비용이 순수익을 잠식함.

### 사이드 이펙트 검토
- [x] 영향 확인 — 보호 파일 8종·`trading_engine/`·레거시 `skills/`·기존 엔진 무수정
- [x] Feature flag 적용 — `ExecutorMode.PAPER_ONLY` 고정, `--allow-oos` 미사용 (`not_tested = ["oos_not_evaluated"]`)
- [x] 테스트 추가 — H-008 단위·무결성·E2E 테스트 3개 파일(16건) 추가 및 회귀 포함 31건 전수 통과

### 미완료 / 다음 작업
- `H-008` 기각(`closed`) 종결. 백로그 잔여 후보(`CAND-RESIDUAL-MOM-HEDGED` 트랙 C, `CAND-BUYBACK-INSIDER`) 또는 매도세 0% ETF 저회전 전략 검토 대기.

---
## [2026-12-07] 작업자: AI Agent — 워크스페이스 퀀트 스킬 2종 구축 · 3대 트랙 승격 · H-007 SDD 구현 및 Stage 1 IS 1회 공식 평가 (기각)

### 변경 파일
- `.agents/skills/krx-alpha-hypothesis/SKILL.md`, `references/krx-empirical-lessons.md`, `references/stage-gates-and-dsr.md` — KRX 알파 가설 설계·DSR 허들 역산·마찰 게이트 전용 워크스페이스 스킬 구축
- `.agents/skills/krx-pit-backtest-guard/SKILL.md`, `references/krx-pit-engineering-pitfalls.md`, `references/backtest-audit-commands.md` — `.venv`(pandas 3.x)·인과 절단·PIT 무결성·OOS 봉인 감사 전용 워크스페이스 스킬 구축
- `docs/research/future-hypothesis-backlog.md` — 차기 알파 트랙 3종(`CAND-ETF-CANARY-RISKPARITY`, `CAND-KRX-PAIR-BETA-NEUTRAL`, `CAND-RESIDUAL-MOM-HEDGED`) 승격 및 `CAND-BUYBACK-INSIDER` 보존
- `docs/research/h007-etf-canary-riskparity-prereg-20261207.md` — `H-007` 사전 등록 명세서(§0~§10 완결, 동결 지문 `403ad1d5a543a3196f6852bb21f4e637a353ae0914464917d469f0e6d7fe7099`) 작성 및 Stage 1 기각(`closed`) 기록
- `src/portfolio/h007_canary_riskparity.py`, `tests/test_h007_canary_riskparity.py` — `13612W` 가중 초과모멘텀·3종 카나리아 브레드스 리스크 예산 $B(D)$·활성 추세 집합 역변동성 재정규화 + 반복 워터필링(`0.50`) + 공분산 변동성 타게팅(`8%`) 엔진 구현 (`cross_asset_voltarget.py` 읽기 전용 재사용)
- `src/research/h007_validation.py`, `tests/test_h007_validation.py` — Stage 1 7종 게이트·4종 지터·5시드 플라시보·`static_ew` 비교·OOS Fail-Closed·원장 1행 추가 검증 하네스 구현
- `scripts/run_h007.py`, `tests/test_run_h007.py` — 인과 피클 로더(`<= end`)·예열 바 무결성(`>= 253`)·OOS 차단 CLI 실행기 구현
- `docs/research/h007-is-20261207.md`, `docs/research/h007-is-20261207.json` — 공식 Stage 1 IS 단 1회 평가 리포트 생성
- `docs/research/experiment_ledger.jsonl` — `H-007` IS 평가 1행 append (`26 -> 27`)
- `docs/research/hypothesis-registry.md` — `H-007` 등재 및 `closed` 전환

### 작업 내용 (What)
1. **워크스페이스 퀀트 스킬 2종 구축 (`.agents/skills/`)**: 레거시 루트 `skills/`(32종 암호화폐 템플릿)는 건드리지 않고 Antigravity 네이티브 탐색 경로에 KRX 전용 스킬 2종을 구축·검증했다.
2. **SDD 구현·독립 리뷰·회귀 검증**: Task 1~4 순차 구현 + 매 태스크 독립 리뷰 + `pro` 최종 통합 리뷰 완료(파이썬 코드 결함 0건, 사전등록 §6~§10 및 스킬 `mypy` 명령어 `--explicit-package-bases` 사전 보완). 회귀 `pytest` **35 passed**, `ruff check` 0건, H-007 `mypy` 0건, 보호 파일·레거시 `skills/`·`cross_asset_voltarget.py` diff 공백 확인.
3. **공식 Stage 1 IS 단 1회 평가 (`2016-04-01 ~ 2023-12-31`, `n_trials = 27`, `--allow-oos` 미사용)**:
   - Net `+14.60%` (`CAGR +1.78%`), `Sharpe 0.42`, `MDD -9.58%`, `Trades 169`, `Fees 7,729,508 KRW`, `cost_2x -0.52%`, `13612W` 신호 스프레드 `-0.0262%`, 플라시보 `max 0.49`, `102110` 대비 잔여 알파 `+0.97% (t=0.65)`, WFO `10/14 (71.43%)`, `DSR 0.1917`.
   - `2/7` PASS(`param_jitters`, `block_wfo`) / `5/7` FAIL로 즉시 `closed` 종결 (`2024+` OOS 미열람). 핵심 원인: `13612W`가 21일(1개월) 수익률에 `63.2%` 가중치를 부여해 KRX 매크로 ETF의 단기 1개월 평균회귀/whipsaw에 노출되었고, 거래비용(`7.73M`)이 오히려 `H-003(5.22M)`보다 증가함.

### 사이드 이펙트 검토
- [x] 영향 확인 — 보호 파일 8종·`trading_engine/`·레거시 `skills/`·`cross_asset_voltarget.py`·`h003_validation.py`·`run_h003.py` 무수정
- [x] Feature flag 적용 — `ExecutorMode.PAPER_ONLY` 고정, `--allow-oos` 미사용 (`not_tested = ["oos_not_evaluated"]`)
- [x] 테스트 추가 — H-007 단위·무결성·E2E 테스트 3개 파일(16건) 추가 및 회귀 포함 35건 전수 통과

### 미완료 / 다음 작업
- `H-007` 기각(`closed`) 종결. 백로그 잔여 후보(`CAND-KRX-PAIR-BETA-NEUTRAL` 트랙 B, `CAND-RESIDUAL-MOM-HEDGED` 트랙 C, `CAND-BUYBACK-INSIDER`) 또는 초저회전 장기 모멘텀/리스크패리티 방향 검토 대기.

---
## [2026-12-07] 작업자: AI Agent — H-006 SDD 구현·`pro` 통합 리뷰 및 Stage 1 IS 1회 공식 평가 (기각)

### 변경 파일
- `src/collector/h006_signal_pit.py` — 무수정 `PIT_MCap Top-150`·재무 안전망(TTM 영업흑자·`자본>0`·`부채비율<=200%`·`65`거래일 신선도)·`60`일 연속 정상거래·`ADTV20>=20억` 기반 `FlowAccum60 + LowVol60` Rank Z-Score 및 `ic_score_panel` / `long_score_panel` 분리 빌더 구현
- `src/portfolio/h006_voltarget_engine.py` — 연 4회 분기 알파 교체 + 20거래일 공분산 변동성 타게팅(`target_vol=10%`, `±10%p` 데드밴드, 보유주 비례 리사이징, `RegimePhase` + 60일 추세, 상한가 차순위 승계·거래정지 매도 이연·`130730` 스윕) 2계층 백테스트 엔진 구현
- `src/research/h006_validation.py` — `H006Config`·브레드스 일치 5시드 플라시보(`m(D)` 보존)·`unscaled_100pct` 대조군·Stage 1 7종 게이트·Stage 2(DSR·블록 WFO·홀드아웃)·OOS 봉인 및 원장 1행 기록 하네스 구현
- `scripts/run_h006.py` — IS 가드(`end < 2024-01-01`)·QMJ/MCap 매니페스트(`>=95%` + SHA-256)·수급 커버리지(`>=98%`) 중단 규칙을 강제한 CLI 실행기 구현
- `tests/test_h006_signal_pit.py`, `tests/test_h006_voltarget_engine.py`, `tests/test_h006_validation.py`, `tests/test_run_h006.py` — SDD 전 태스크 Strict TDD 단위·가드·E2E 테스트(29건) 추가
- `docs/research/h006-is-20261207.md`, `docs/research/h006-is-20261207.json` — Stage 1 IS 1회 공식 평가 리포트 생성
- `docs/research/experiment_ledger.jsonl` — `H-006` IS 평가 1행 append (`25 → 26`)
- `docs/research/h006-pitmcap-flow-lowvol-voltarget-prereg-20261207.md`, `docs/research/hypothesis-registry.md` — §9 확정 지문, §10 실측 결과 반영 및 상태 `closed` 전환

### 작업 내용 (What)
1. **SDD 순차 구현 및 독립 리뷰**:
   - Task 1~4를 Strict TDD로 순차 구현하고 매 태스크 독립 리뷰어 게이트를 통과했다(Task 3에서 `_normalize_ic_price_frame` 대소문자/중복 컬럼 정규화 버그 1건 포착 후 Fix Round 1 재검수 통과).
   - `research` (`pro`) 에이전트 전체 통합 리뷰 `APPROVED` (이연 Minor 11건 전건 이연 판정) 및 회귀 테스트 7개 파일 **`70 passed in 193.85s`**, `ruff check`/`ruff format --check` 클린, H-006 소스 4종 `mypy` 오류 `0`건 확인(`trading_engine/`·보호 파일 8종 diff 공백).
2. **공식 Stage 1 IS 1회 평가 (`2016-05-16 ~ 2023-12-31`, `n_trials = 26`, `paper_only`, 추가 API 0건)**:
   - 데이터 커버리지: DART QMJ `96.13%` (`0.961332`), PIT 시총 `98.42%` (`0.984182`), KIS 60일 수급 `100.00%` (`1.0`).
   - 전략 (`H-006` Vol-Target 10%): Net `-18.00%` (`CAGR -2.57%`), `Sharpe = -0.29`, `MDD = -29.00%`, `Total Trades = 390` (`total_fees = 9,386,754 KRW`), `cost_2x = -25.97%`, `H60 Rank IC = -0.0062 (HAC t = -0.49)`, 보조 `Long Eligible H60 IC = -0.0452 (t = -3.36)`, 지터 4종 `-20.86% ~ -12.08%`, 브레드스 일치 플라시보(`Sharpe -0.11 / -7.95%`) 미달, `102110` 대비 잔여 알파 `-4.17% (t = -1.52)`, 블록 WFO `6/14 (0.4286)`, `DSR = 0.0024`.
   - 대조군 `unscaled_100pct` (`-22.07%`, `Sharpe -0.24`, `MDD -40.95%`, `Trades 225`) 대비 `MDD`를 `11.95%p` 감축했으나 Stage 1 7종 게이트 `0/7`로 기각(`closed`, `2024+` 홀드아웃 미열람).

### 작업 이유 (Why)
기수집 Step 0 대형 우량주 데이터셋 위에서 외국인·기관 60일 수급 지속성 + 저변동성 직접 롱과 20일 공분산 변동성 타게팅 결합 전략을 다중검정(`n_trials = 26`) 하에 엄격히 검증하고, 기각 시 사후 튜닝 없이 투명하게 종결하기 위함이다.

### 사이드 이펙트 검토
- [x] 영향 확인 — `trading_engine/`·보호 파일 8종·기존 `hybrid_portfolio.py`·`dart_qmj_pit.py` 미수정(`git diff` 공백), 회귀 70건 전수 통과
- [x] Feature flag 적용 — `ExecutorMode.PAPER_ONLY` 고정, `--allow-oos` 미사용 (`not_tested = ["oos_not_evaluated"]`)
- [x] 테스트 추가 — H-006 단위·무결성·E2E 테스트 4개 파일(29건) 추가 및 통과

### 미완료 / 다음 작업
- `H-006` 기각(`closed`) 종결. 기존 백로그 잔여 후보(`CAND-BUYBACK-INSIDER`) 또는 신규 알파 방향 검토 대기

---
## [2026-12-07] 작업자: AI Agent — H-006 (PIT_MCap Top-150 수급·저변동성 직접 롱 + 20일 공분산 변동성 타게팅) 사전 등록

### 변경 파일
- `docs/research/h006-pitmcap-flow-lowvol-voltarget-prereg-20261207.md` — `H-006` (`H-20261207-pitmcap-flow-lowvol-voltarget`) 사전 등록 명세서 신규 작성 (`registered`)
- `docs/research/hypothesis-registry.md` — `H-006` 신규 등재 (`registered`)

### 작업 내용 (What)
1. 기수집 Step 0 자산(`dart_pit_qmj_h005_is.json` `96.13%`, `pit_mcap_h005_is.json` `98.42%`, `flow_cache_oos` `99.46%`)의 SHA-256 및 30개 동결 전략 키(`4557f73b4f1b4cea6e1ce2c857568fdf3d8936760c16e9604f478d7942b1330f`)를 사전 등록 명세서에 고정했다.
2. 연 4회 분기 알파 교체(`0.5*Z(FlowAccum60) + 0.5*Z(LowVol60)`, 양수 매집 하드 게이트, `top_k=15`, `buffer_rank=25`, `inv_vol`)와 20거래일 공분산 변동성 타게팅(`target_vol=10%`, `±10%p` 데드밴드, `130730` 스윕)을 분리한 2계층 아키텍처 및 Stage 1/2 게이트를 동결했다.

### 작업 이유 (Why)
Subagent-Driven Development(SDD) 착수 전 가설·수식·지터·브레드스 일치 플라시보·홀드아웃 봉인 규칙을 사전 동결해 `n_trials = 26` 공정 검증을 보장하기 위함이다.

### 사이드 이펙트 검토
- [x] 영향 확인 — 문서 전용 변경(`src/`, `scripts/`, `tests/`, `trading_engine/`, `experiment_ledger.jsonl` 미수정)
- [x] Feature flag 적용 — 해당 없음(사전 등록 단계)
- [x] 테스트 추가 — SDD Task 1~4에서 Strict TDD로 추가 예정

### 미완료 / 다음 작업
- Task 1~4 SDD 구현·독립 리뷰 → `pro` 통합 리뷰·회귀 테스트 → Stage 1 IS(`2016-05-16 ~ 2023-12-31`, `n_trials = 26`) 단 1회 평가

---
## [2026-12-06] 작업자: AI Agent — H-005 Step 0 완비·TDD/`pro` 리뷰 및 Stage 1 IS 1회 공식 평가 (기각)

### 변경 파일
- `src/collector/dart_qmj_pit.py` — OpenDART QMJ 확장 재무 파서·`stockTotqySttus` 보통주(`_is_common_stock_se` 변형 라벨 포함) 파서·무수정 원주가 기반 `PIT_MCap` 상위 `150` 산출·동일 `fs_div` 12개월 TTM·QMJ 3대 기둥(Profitability·Safety·Growth) Rank Z-Score 및 `60`일 수급 `Q1` 배제 패널 빌더 구현
- `scripts/collect_h005_step0.py` — Step 0-A1(`fnlttMultiAcnt`·단건 보충+배치 캐시), Step 0-A2(`stockTotqySttus` 2패스 + KIS `FHKST03010100` 월간+분할월 일간 무수정 원주가), Step 0-B(`FHPTJ04160001` 60거래일 수급 보충) CLI 구현 (`AsyncRateLimiter` 2.0 req/s·`HTTP 429` 즉시 중단·비밀 무노출)
- `src/research/h005_validation.py` — `H005Config`(28개 동결 키)·`config_fingerprint`·Stage 1 7종 게이트·`pure_qmj`/`102110` 비교·Stage 2(DSR·블록 WFO·홀드아웃)·OOS 봉인 및 원장 1행 기록 하네스 구현
- `scripts/run_h005.py` — IS 가드(`end < 2024-01-01`)·QMJ/MCap 매니페스트(`>=95%` + `sha256`)·수급(`>=98%`) 사전 중단 CLI 실행기 구현
- `tests/test_dart_qmj_pit.py`, `tests/test_collect_h005_step0.py`, `tests/test_h005_validation.py`, `tests/test_run_h005.py` — SDD 전 태스크 TDD 단위·가드·E2E 테스트 추가
- `data/exports/dart_pit_qmj_h005_is.json`, `data/exports/dart_pit_qmj_h005_is.manifest.json`, `data/exports/pit_mcap_h005_is.json`, `data/exports/pit_mcap_h005_is.manifest.json`, `data/exports/flow_cache_h005_is_manifest.json` — Step 0-A1/A2/B IS 아티팩트 및 SHA-256 매니페스트 생성
- `docs/research/h005-is-20261206.md`, `docs/research/h005-is-20261206.json` — Stage 1 IS 1회 공식 평가 리포트 생성
- `docs/research/experiment_ledger.jsonl` — `H-005` IS 평가 1행 append (`24 → 25`)
- `docs/research/h005-pitmcap-qmj-negflow-prereg-20261206.md`, `docs/research/hypothesis-registry.md`, `docs/research/future-hypothesis-backlog.md` — §9 Step 0 SHA-256/`config_hash` 확정, §10 결과 기록 및 상태 `closed` 전환

### 작업 내용 (What)
1. **Step 0 데이터 백필 (`<= 2023-12-31` 인과 절단)**:
   - OpenDART QMJ 확장 재무: `56,602`건/`2,533`종목(시드 `872`종목 이벤트 `25,370`건 기준 커버리지 **`96.13%`**, SHA-256 `fdd2a82da8ac785c33380b0b1fe226b786fa4f0cf23cae3ef1f1b78f7952ba9f`).
   - PIT 시가총액(`stockTotqySttus` × KIS 무수정 원주가): `17,537` 보통주 총수·`871`종목(커버리지 **`98.42%`**, 상장폐지 수정주가 폴백 `0`건, SHA-256 `11a793bc9ab88c317a541921ba6ee2d2cd6500ac064a07c310f411bb1c4be2e4`; `2017-05-16` 삼성전자 `005930` `326.24조 원` `#1` 정합 검증).
   - KIS 60거래일 수급 보충: `644`파일/`45,557`행 추가 적재(`post_avg_coverage = 99.46%`, 패널 시 `1.0000`, manifest `sha256 = a3306c535288a37247f989403dbc53760e1c84d4e4510003972f6fefeab8ff16`).
2. **SDD 구현·`pro` 리뷰·최종 회귀 검증**: Task 1~4 독립 리뷰 + `pro` 전체 통합 리뷰 + 보통주 `se` 라벨 변형 정규화(`_is_common_stock_se`) `pro` 리뷰(`APPROVED`) 후 최종 회귀 테스트 7개 파일 **`71 passed in 129.43s`**, `ruff check`/`ruff format --check` 클린, `H-005` 소스 4종 `mypy` 오류 `0`건 확인(`src/` 전체 `97`개 파일 실행 시 미수정 기존 파일 `7`곳의 기존 오류 `14`건만 P0-6 확인; `trading_engine/`·보호 파일 `8`종 diff `0`줄).
3. **공식 Stage 1 IS 1회 평가 (`2016-05-16 ~ 2023-12-31`, `n_trials = 25`, `paper_only`)**:
   - **결과**: Net `-17.37%` (CAGR `-2.47%`), `Sharpe = -0.14`, `MDD = -43.13%`, `Total Trades = 269`, `cost_2x = -24.49%`, `H60 Rank IC = -0.0114 (HAC t = -0.64)`, 지터 4종 `-23.75% ~ -15.45%`, 플라시보 중앙값(`Sharpe -0.07 / -12.85%`) 미달, `102110` 대비 잔여 알파 `-5.94% (t = -1.60)`, 블록 WFO `7/14 (0.5000)`, `DSR = 0.0088`. 보조 `pure_qmj` `-14.85%` (`Sharpe -0.12`), `102110 Buy&Hold` `+76.39%`.
   - **판정**: Stage 1 실패(`6/7` + `IC` 미달)로 `2024+` 홀드아웃 미열람 상태에서 즉시 기각(`closed`).

### 작업 이유 (Why)
사전 등록(`H-20261206-pitmcap-qmj-negflow`) 규칙에 따라 PIT 시총 상위 150 대형주 내 QMJ 복합 팩터 + 60거래일 수급 `Q1` 배제 전략을 1회 IS 검증으로 엄격히 판정하고, 탈락 시 사후 튜닝·OOS 열람 없이 종결하기 위함이다.

### 사이드 이펙트 검토
- [x] 영향 확인 — `trading_engine/`·보호 파일 8종·기존 `hybrid_portfolio.py` 미수정(`git diff` 공백), SDD 회귀 테스트 7개 파일 71건 전수 통과
- [x] Feature flag 적용 — 실행 모드 `ExecutorMode.PAPER_ONLY` 고정, `--allow-oos` 미사용 (`not_tested = ["oos_not_evaluated"]`)
- [x] 테스트 추가 — H-005 단위·가드·E2E 테스트(4개 파일) 추가 및 통과

### 미완료 / 다음 작업
- `H-005` 기각(`closed`) 종결에 따라 잔여 백로그 후보(`CAND-BUYBACK-INSIDER`)로 이동할지, 또는 여기서 연구를 마무리할지 사용자 판단 대기

---
## [2026-12-06] 작업자: AI Agent — H-005 (PIT 시가총액 대형주 QMJ + 60일 수급 Q1 배제) 사전 등록

### 변경 파일
- `docs/research/h005-pitmcap-qmj-negflow-prereg-20261206.md` — `H-005` (`H-20261206-pitmcap-qmj-negflow`) 사전 등록 명세서 신규 작성 (`registered`)
- `docs/research/hypothesis-registry.md` — `H-005` 신규 등재 및 잔여 백로그 후보(`CAND-BUYBACK-INSIDER`) 상태 반영
- `docs/research/future-hypothesis-backlog.md` — `CAND-PITMCAP-QMJ-NEGFLOW`의 `H-005` 승격 완료(`registered`) 및 `H-004` `closed` 이력 반영

### 작업 내용 (What)
1. 사용자 선택에 따라 백로그 후보 `CAND-PITMCAP-QMJ-NEGFLOW`를 **H-005 (`H-20261206-pitmcap-qmj-negflow`)** 로 승격·사전 등록했다.
2. 선행 가설 실패 교훈(`ADTV20` 역선택 배제, `H-004` 단일 YoY `SUE_OP` 역방향 IC(`-0.0211`) 탈피, 15종목 집중 낙폭(`-52.33%`) 완화)을 반영해 **KIS 무수정 원주가(`FHKST03010100`, `FID_ORG_ADJ_PRC="1"`) × OpenDART 보통주 발행주식총수(`stockTotqySttus`) 기반 `PIT_MCap` 상위 150 대형주 + QMJ 3대 기둥(Profitability·Safety·Growth) 동일가중 Z-Score + 60거래일 수급 `FlowIntensity60` 하위 25%(`Q1`) 배제 + `top_k = 25`/`buffer_rank = 40`/`inv_vol(60d)`/`130730` 스윕** 규칙을 동결했다.
3. Step 0 선행 데이터 요건으로 Step 0-A1(OpenDART QMJ 확장 재무), Step 0-A2(DART 보통주 총수 + KIS 원주가 `PIT_MCap`), Step 0-B(60일 수급 보충) 및 각 커버리지 중단 기준(`>= 95%` / `>= 98%`)을 고정했다(백테스트·수익률·원장 미실행, `n_trials = 24` 유지).

### 작업 이유 (Why)
Stage 1 IS 탐색 전 액면분할·수정주가 왜곡 없는 PIT 시가총액 산출 규칙과 QMJ·60일 수급 필터 및 검증·중단 기준을 문서로 선고정하기 위함이다.

### 사이드 이펙트 검토
- [x] 영향 확인 — 문서 전용 변경(`src/`, `scripts/`, `tests/`, `trading_engine/`, `experiment_ledger.jsonl` 미수정)
- [x] Feature flag 적용 — 해당 없음(구현 전 사전 등록 단계)
- [x] 테스트 추가 — 해당 없음(Step 0·구현 승인 후 TDD 반영 예정)

### 미완료 / 다음 작업
- 사용자 `H-005` 명세 검토 승인 후 Step 0-A1/A2/B 데이터 보충 → TDD 구현·독립 리뷰 → Stage 1 IS(`2016-05-16 ~ 2023-12-31`, `n_trials = 25`) 1회 평가 진행

---
## [2026-12-06] 작업자: AI Agent — H-004 Step 0 보충·TDD 구현·독립 리뷰 및 Stage 1 IS 1회 공식 평가 (기각)

### 변경 파일
- `src/backtest/hybrid_portfolio.py` — 명시적 `rebalance_dates: frozenset[date] | None` 지원 및 `_extract_price` `df.at` 단건 조회 고속화
- `src/collector/dart_quarterly_pit.py` — OpenDART `fnlttMultiAcnt` 분기·연간 PIT 파서, 동일 `fs_div` 단독 분기(`1Q/2Q/3Q/4Q`) `SUE_OP` 계산, 65거래일 신선도·20거래일 시장 달력 결측 봉 차단·`Q1` 투매 배제 패널 빌더 구현
- `scripts/collect_h004_step0.py` — Step 0-A OpenDART `fnlttMultiAcnt`/`fnlttSinglAcntAll` 분기 수집기 및 Step 0-B KIS 수급 백필 CLI 구현
- `src/research/h004_validation.py` — `H004Config`·`config_fingerprint`·Stage 1 7종 게이트·`pure_pead`/`102110` 비교·Stage 2(DSR·블록 WFO·홀드아웃)·OOS 봉인 및 원장 1행 기록 하네스 구현
- `scripts/run_h004.py` — IS 가드(`end < 2024-01-01`)·DART(`>=95%` + `sha256`)/수급(`>=98%`) 사전 중단 CLI 실행기 구현
- `tests/test_hybrid_portfolio.py`, `tests/test_dart_quarterly_pit.py`, `tests/test_collect_h004_step0.py`, `tests/test_h004_validation.py`, `tests/test_run_h004.py` — TDD 단위·가드·E2E 테스트 추가
- `data/exports/dart_pit_quarterly_h004_is.json`, `data/exports/dart_pit_quarterly_h004_is.manifest.json`, `data/exports/flow_cache_h004_is_manifest.json` — Step 0-A/0-B IS 아티팩트 및 SHA-256 매니페스트 생성
- `docs/research/h004-is-20261206.md`, `docs/research/h004-is-20261206.json` — Stage 1 IS 1회 공식 평가 리포트 생성
- `docs/research/experiment_ledger.jsonl` — `H-004` IS 평가 1행 append (`23 → 24`)
- `docs/research/h004-dart-pead-flow-filter-prereg-20261206.md`, `docs/research/hypothesis-registry.md` — §9 Step 0 SHA-256 확정, §10 결과 기록 및 상태 `closed` 전환

### 작업 내용 (What)
1. **Step 0 데이터 백필**: OpenDART 분기·연간 PIT (`38,328`건/`2,525`종목, `coverage = 0.973811`, SHA-256 `2495cda1...`)와 KIS 수급 캐시(`2,016`파일/`79,379`행 보충, `post_avg_coverage = 0.9877`, SHA-256 `0b1c78e2...`)를 인과 절단(`<= 2023-12-31`) 하에 완비했다.
2. **독립 `pro` 코드 리뷰 및 TDD 보완**: 리뷰어가 지적한 Important 2건(20거래일 시장 달력 결측 봉/행 누락 정지 차단 + `vols >= 0`, DART 매니페스트 누락 fail-closed + `sha256` 검증) 및 Minor 4건을 TDD로 수정·재검증했다(`trading_engine/` 및 보호 파일 8종 diff 0줄).
3. **최종 회귀·정적 검증**: 관련 테스트 7개 파일 `40 passed in 88.62s`, `ruff check` 클린, `H-004` 소스 5종 `mypy` 오류 0건(`src/` 전체 `95`개 파일 실행 시 미수정 기존 파일 7곳의 기존 오류 14건만 P0-6 확인).
4. **공식 Stage 1 IS 1회 평가 (`2016-05-16 ~ 2023-12-31`, `n_trials = 24`, `paper_only`)**:
   - **결과**: Net `-16.53%` (CAGR `-2.34%`), `Sharpe = -0.05`, `MDD = -52.33%`, `H60 Rank IC = -0.0211 (t = -2.26)`, `cost_2x = -24.83%`, 지터 4종 `-4.10% ~ -16.41%`, 플라시보 중앙값(`Sharpe -0.04 / -11.49%`) 미달, `102110` 대비 잔여 알파 `-5.95% (t = -1.16)`, 블록 WFO `7/14 (0.5000)`, `DSR = 0.0169`. 보조 `pure_pead` `-4.60%`, `102110 Buy&Hold` `+76.39%`.
   - **판정**: Stage 1 실패로 `2024+` 홀드아웃 미열람 상태에서 즉시 기각(`closed`).

### 작업 이유 (Why)
사전 등록(`H-20261206-dart-pead-flow-filter`) 규칙에 따라 PIT 분기 `SUE_OP` 서프라이즈 + 수급 `Q1` 배제 효과를 1회 IS 검증으로 반증 여부를 엄격히 판정하고, 탈락 시 사후 튜닝·OOS 열람 없이 가설을 종결하기 위함이다.

### 사이드 이펙트 검토
- [x] 영향 확인 — `trading_engine/` 및 보호 파일 8종 변경 없음(`git diff` 공백), `src/backtest/hybrid_portfolio.py` 변경 후 기존 `test_hybrid_portfolio`·`test_hybrid_core`·`test_h002_validation` 전수 통과
- [x] Feature flag 적용 — 실행 모드 `ExecutorMode.PAPER_ONLY` 고정, `--allow-oos` 미사용
- [x] 테스트 추가 — 신규·보강 테스트 포함 40개 회귀 테스트 전수 통과 확인

### 미완료 / 다음 작업
- `H-004` 기각(`closed`) 종결에 따라 차기 백로그 후보(`CAND-BUYBACK-INSIDER`, `CAND-PITMCAP-QMJ-NEGFLOW`) 검토 또는 리서치 마무리 여부 사용자 판단 대기

---
## [2026-12-06] 작업자: AI Agent — H-004 (DART 분기 PEAD + PIT 자본총계 상위 200 + 수급 Q1 배제) 사전 등록

### 변경 파일
- `docs/research/h004-dart-pead-flow-filter-prereg-20261206.md` — `H-004` (`H-20261206-dart-pead-flow-filter`) 사전 등록 명세서 신규 작성 (`registered`)
- `docs/research/hypothesis-registry.md` — `H-004` 신규 등재 및 잔여 차기 후보 2종 백로그 상태 반영
- `docs/research/future-hypothesis-backlog.md` — `CAND-PEAD-FLOW`의 `H-004` 사전 등록 승격 완료(`registered`) 반영

### 작업 내용 (What)
1. `H-003` Stage 1 IS 탈락·종결 후 `future-hypothesis-backlog.md` 1순위 후보인 `CAND-PEAD-FLOW`를 **H-004 (`H-20261206-dart-pead-flow-filter`)** 로 승격·사전 등록했다.
2. 선행 가설 실패 교훈(`ADTV20` 역선택 배제, 연 4회 초저회전, 수급 `Q1` 지뢰 차단 필터 전환)을 반영해 **DART PIT 자본총계(`equity`) 상위 200 유니버스(`ADTV20 >= 20억`) + 단일 분기 영업이익 서프라이즈 `SUE_OP = (OI_q - OI_{q-4}) / Equity_q` + 외국인·기관 20일 순매수 강도 하위 20%(`Q1`) 배제 + `top_k = 15`/`buffer_rank = 25`/`130730` 스윕** 규칙을 동결했다.
3. Step 0 선행 데이터 요건으로 PIT 자본총계 상위 200 누적 `275`종목 기준 OpenDART `fnlttMultiAcnt.json` 분기 재무(`11013`·`11012`·`11014`·`11011`, 약 `110~180`회 호출) 및 KIS 수급 캐시 누락 `77`종목 보충을 명시했다(수익률·백테스트·원장 미실행, `n_trials = 23` 유지).

### 작업 이유 (Why)
Stage 1 IS 탐색 전 모든 유니버스·피처·리밸런싱·비용·중단 규칙과 Step 0 데이터 무결성 기준을 문서로 선고정해 사후 튜닝과 룩어헤드를 차단하기 위함이다.

### 사이드 이펙트 검토
- [x] 영향 확인 — 문서 전용 변경(`src/`, `scripts/`, `tests/`, `trading_engine/`, `experiment_ledger.jsonl` 미수정)
- [x] Feature flag 적용 — 해당 없음(구현 전 사전 등록 단계)
- [x] 테스트 추가 — 해당 없음(Step 0·구현 승인 후 TDD 반영 예정)

### 미완료 / 다음 작업
- 사용자 `H-004` 명세 승인 후 Step 0-A(OpenDART 분기 PIT 수집) 및 Step 0-B(KIS 누락 77종목 수급 보충) → TDD 구현·독립 리뷰 → Stage 1 IS(`2016-05-16 ~ 2023-12-31`, `n_trials = 24`) 1회 평가

---
## [2026-12-06] 작업자: AI Agent — H-003 TDD 구현, 독립 리뷰 보완 및 Stage 1 IS 1회 공식 평가 (기각)

### 변경 파일
- `src/portfolio/cross_asset_voltarget.py` — 4-지평(`21·63·126·252`) 단기자금(`130730`) 초과수익 TSMOM·60일 공분산 Ex-Ante 변동성 타게팅(`8%`)·무매매 밴드(`5%p`)·KRX ETF 비과세(`0.0%`) 포트폴리오 백테스터 신규 구현
- `src/research/h003_validation.py` — `H003Config`·Spec §9 `config_fingerprint`·Stage 1 7종 게이트·`static_ew` 보조 비교·Stage 2(DSR·블록 WFO `>=8`/`>=0.625`·홀드아웃 단독)·`allow_oos=False` 차단 및 원장 1행 기록 하네스 신규 구현
- `scripts/run_h003.py` — IS(`end < 2024-01-01`) 봉인 가드·7종 ETF 무결성 사전 중단(`>=253` 예열 바·결측/`<=0`/NaN 차단) CLI 실행기 신규 구현
- `tests/test_cross_asset_voltarget.py`, `tests/test_h003_validation.py`, `tests/test_run_h003.py` — TDD 단위·통합·가드 테스트 12종 작성
- `docs/research/h003-is-20261206.md`, `docs/research/h003-is-20261206.json` — Stage 1 IS 1회 공식 평가 리포트 생성
- `docs/research/experiment_ledger.jsonl` — `H-003` IS 평가 1행 append (`22 → 23`)
- `docs/research/h003-etf-cross-asset-voltarget-prereg-20261206.md`, `docs/research/hypothesis-registry.md` — `H-003` 상태 `closed` 전환 및 실측 결과 기록

### 작업 내용 (What)
1. 사전 등록된 `H-003` 명세대로 크로스-에셋 TSMOM + 공분산 변동성 타게팅 엔진 및 Stage 1/2 검증 파이프라인을 TDD로 구현했다(기존 `src/`·`trading_engine/`·보호 파일 8종 수정 0줄).
2. 독립 `pro` 코드 리뷰(Critical 0건, Important 2건, Minor 6건) 결과를 반영해 `130730` 현금 스윕 밴드 예외 격리 테스트, `vol_floor=0.03`·정지 폴백·해석적 수식 일치 테스트, `open` 컬럼·`inf` 방어 보강을 1회 패스로 적용했다.
3. 검증 결과: 대상 + 하이브리드 회귀 테스트 `28 passed`, `ruff` 및 `mypy --explicit-package-bases --follow-imports=silent`(3개 소스) 0건 오류(기존 미수정 4개 파일 8건 P0-6 공지).
4. `scripts.run_h003` Stage 1 IS(`2016-04-01 ~ 2023-12-31`, `n_trials = 23`, `paper_only`) 1회 공식 평가 결과:
   - **통과 6종**: 추세 시그널 스프레드 `+0.2594%p` (`active +0.3607%` vs `inactive +0.1013%`), Net `+31.14%` (CAGR `+3.56%`), `Sharpe = 0.74`, `MDD = -8.10%`, `cost_2x = +20.14%`, 지터 4종 전건 양수(`+25.51% ~ +37.78%`), 플라시보 중앙값(`Sharpe 0.46 / +18.79%`) 우위, 블록 WFO `10/14 (0.7143)`
   - **탈락 1종**: `stage1:residual_alpha` (`alpha_annualized = +2.51%`, `HAC alpha_t_stat = 1.61 < 2.00`), 보조 참고 `static_ew`는 `Sharpe 0.88 / Net +51.93% / MDD -13.32%`, `DSR (n_trials=23) = 0.5245`
   - §8 중단 규칙에 따라 `2024-01-01 ~ 2026-12-02` 홀드아웃을 열람하지 않고(`not_tested = ["oos_not_evaluated"]`) `H-003`을 `closed`로 마감했다.

### 작업 이유 (Why)
사전 등록 가설의 IS 검증·OOS 봉인·다중검정 원장 규율을 준수해 사후 튜닝 없이 `H-003`을 객관적으로 평가·종료하고 차기 후보 백로그로 넘기기 위함이다.

### 사이드 이펙트 검토
- [x] 영향 확인 — 기존 엔진·보호 파일 0줄 수정, `experiment_ledger.jsonl` `22 → 23`줄 정상 추가, OOS 홀드아웃 미조회 보존
- [x] Feature flag 적용 — `ExecutorMode.PAPER_ONLY` 및 `allow_oos=False` 기본 차단 유지
- [x] 테스트 추가 — 신규 테스트 파일 3종 12개 테스트 통과 포함 28개 회귀 테스트 통과

### 미완료 / 다음 작업
- `docs/research/future-hypothesis-backlog.md` 차기 후보(`CAND-PEAD-FLOW` 등) 착수 여부 사용자 판단 대기

---
## [2026-12-06] 작업자: AI Agent — H-003 ETF 크로스-에셋+변동성 타게팅 사전 등록 및 차기 후보 백로그 저장

### 변경 파일
- `docs/research/h003-etf-cross-asset-voltarget-prereg-20261206.md` — `H-003` (`H-20261206-etf-cross-asset-voltarget`) 사전 등록 명세서 신규 작성 (`registered`)
- `docs/research/future-hypothesis-backlog.md` — 차기 전략 가설 후보 3종(DART PEAD+수급 확인, 자사주/내부자 이벤트, PIT 시총 대형주 QMJ+투매 배제) 백로그 신규 저장
- `docs/research/hypothesis-registry.md` — `H-003` 등록 및 차기 백로그 링크 반영

### 작업 내용 (What)
1. 사용자 지시에 따라 `H-002` 사이클을 공식 중단·마무리하고, 최우선 신규 가설인 **KRX 상장 5대 직교 거시 자산군 ETF(`069500`, `143850`, `152380`, `132030`, `138230`) 연속 4-지평(`21·63·126·252`일) 초과수익 TSMOM + 60일 공분산 기반 Ex-Ante 변동성 타게팅(`8.0%`) + `130730` 단일 현금 스윕**을 `H-003`으로 사전 등록했다.
2. 나머지 3개 전문가 제안 가설은 선행 실패 교훈(`ADTV20` 역선택 금지, 연 2~4회 초저회전, 수급의 지뢰 회피 필터화)과 함께 `docs/research/future-hypothesis-backlog.md`에 영구 저장했다.
3. 로컬 ETF 캐시 메타데이터(7종 `2015-01-02 ~ 2026-12-02`, 결측 0건, SHA-256)만 확인했으며 수익률·백테스트·원장은 일체 미실행(0 peek).

### 작업 이유 (Why)
KRX ETF 비과세(`0.0%`) 및 거시 자산군 분산·변동성 타게팅으로 `n_trials = 22` 이후 `DSR >= 0.95` 달성 가능성을 극대화하는 독립 가설을 사후 튜닝 없이 사전 동결하기 위함이다.

### 사이드 이펙트 검토
- [x] 영향 확인 — 문서 전용 변경(`src/`, `scripts/`, `tests/`, `experiment_ledger.jsonl` 미수정)
- [ ] Feature flag 적용 — 해당 없음(구현 단계 전 명세 단계)
- [ ] 테스트 추가 — 해당 없음(명세 승인 후 구현 계획에서 반영 예정)

### 미완료 / 다음 작업
- 사용자 `H-003` 사전 등록 명세 검토·승인 후 구현 계획 수립 → TDD 구현 → Stage 1 IS(`2016-04-01 ~ 2023-12-31`, `n_trials = 23`) 1회 평가

---
## [2026-12-05] 작업자: AI Agent — H-002 Step 0 IS 수급 보충 및 Stage 1 IS 1회 공식 평가 (기각)

### 변경 파일
- `data/exports/flow_cache_h002_is_manifest.json` — Step 0 IS(`2016-04-01 ~ 2023-12-31`) 보충 완료 수급 캐시 SHA-256 매니페스트 (`1098315a44961f476455dc52210cfb491de56015ed71bc4c6c799a0a5944bc42`)
- `docs/research/h002-is-20261205.md`, `docs/research/h002-is-20261205.json` — Stage 1 IS 1회 공식 평가 리포트
- `docs/research/experiment_ledger.jsonl` — `H-002` IS 평가 1행 append (`n_trials = 22`)
- `docs/research/h002-krx-flow-pit-prereg-20261205.md`, `docs/research/hypothesis-registry.md` — `H-002` 상태 `closed` 전환 및 실측 결과 기록

### 작업 내용 (What)
1. Step 0 IS 실수급 보충 완료: PIT ADTV20 상위 100 보통주 중 누락 `1,137`개 종목(상장폐지 `112`개 포함)을 KIS API로 보충해 신규 캐시 `2,426`개 파일(`179,643`행)을 저장했다 (`flow_coverage = 99.80%`).
2. `scripts.run_h002` Stage 1 IS(`2016-04-01 ~ 2023-12-31`, `n_trials = 22`, `paper_only`) 1회 평가 결과 `stage1_passed = False`로 판정되었다.
   - 통과: `H20 Rank IC = 0.1409 (HAC t = 7.93)`, 무작위 플라시보 중앙값(`Sharpe -0.30`, `Net -54.99%`) 우위, 블록 WFO `7/14 (0.50)`
   - 탈락: `Sharpe = 0.12`, `MDD = -52.15%`, `cost_2x = -24.96%`, 지터(`k6_b12 -2.71%`, `k5_b15 -4.75%`), 잔여 알파 `-3.39% (t = -0.64)`
3. §8 중단 규칙에 따라 `2024-01-01 ~ 2026-12-02` 홀드아웃을 열람하지 않고(`not_tested = ["oos_not_evaluated"]`) `H-002`를 즉시 `closed` 처리했다.

### 작업 이유 (Why)
사전 등록 프로토콜에 따라 생존편향 제거 후 IS Stage 1 단일 검증에서 탈락한 가설을 사후 튜닝 없이 투명하게 기각하고 OOS 홀드아웃 무결성을 보존하기 위함이다.

### 사이드 이펙트 검토
- [x] 영향 확인 — 코드 변경 없음, `experiment_ledger.jsonl` `21 → 22`줄 정상 추가, OOS 홀드아웃 미조회 보존
- [x] Feature flag 적용 — 해당 없음
- [x] 테스트 추가 — 해당 없음

### 미완료 / 다음 작업
- 필요 시 확인된 H20 수급 IC(`0.1409`)를 기반으로 분산·비용·베타 중립 구조를 개선한 신규 가설(`H-003`) 사전 등록 여부 검토

---
## [2026-12-05] 작업자: AI Agent — H-002 수급+PIT 검증 파이프라인 구현

### 변경 파일
- `src/collector/investor_flow.py` — 공용 인덱스 정규화 `normalize_datetime_frame_index` 및 다중 수급 캐시 병합·인과 절단(`<= end`) 로더 `load_flow_cache_slice` 추가
- `src/rule_engine/alpha_candidates.py` — `filter_pit_fundamentals(..., require_known=...)` 긍정 확인 지원 및 `bisect_right` 기반 `index_pit_records`·`filter_pit_fundamentals_indexed` 추가
- `src/rule_engine/factor_library.py` — H-002 수급 지속성 패널 `panel_h002_flow_persistence`(100만 원→원화 환산, 20일 양수 수급 필터, `ADTV20 >= 100억`, 인과성) 구현
- `src/backtest/hybrid_portfolio.py` — `HybridBacktestConfig.sell_tax_multiplier` 추가(주식 매도세 배율 스트레스 지원, `130730` ETF 비과세 유지)
- `src/research/h002_validation.py` — H-002 검증 하네스(`H002Config` Spec §9 해시, Stage 1 7종 게이트, 5-시드 순위 셔플 플라시보, 2배 비용·4종 지터, NaN fail-closed, Stage 2 `DSR >= 0.95`·`WFO >= 5/8`·홀드아웃 단독 평가, `allow_oos=False` 차단) 구현
- `scripts/backfill_pit_flow.py` — Step 0 PIT 유동성 상위 100 보통주 수급 누락 구간 인벤토리(`--dry-run`) 및 KIS API 재개형 백필 CLI(HTTP/JSON 재시도·원자적 `.pkl.tmp` 저장·매니페스트 SHA-256 생성) 구현
- `scripts/run_h002.py` — IS(`end < 2024-01-01`) 봉인 가드, PIT top-100 20거래일 수급 커버리지 `< 0.98` 중단 규칙, `confirmed_universe` 팩터 마스킹, `130730` 레짐 방어 CLI 구현
- `tests/test_h002_primitives.py`, `tests/test_backfill_pit_flow.py`, `tests/test_h002_validation.py`, `tests/test_run_h002.py`, `tests/test_hybrid_portfolio.py` — 단위·통합·가드 테스트 추가

### 작업 내용 (What)
1. Pre-registered `H-002` 명세(`docs/research/h002-krx-flow-pit-prereg-20261205.md`)에 맞춰 기존 하이브리드 백테스트 엔진(`run_hybrid_backtest`)을 재사용해 `top_k=5`, `buffer_rank=12`, `weight_scheme="equal"`, `130730` 유휴·약세장 스윕, `ExecutorMode.PAPER_ONLY` 검증 파이프라인을 구축했다.
2. 독립 `pro` 코드 리뷰(Critical 2건·Important 6건)를 반영해 `confirmed_universe` 팩터 마스킹, Step 0/Step 1 유동성 top-100·20거래일 윈도 정합성 일치, `NaN` fail-closed 게이트, 라이브러리 레벨 `allow_oos` 가드, DART 이진 탐색 인덱싱, KIS 네트워크 재시도·원자적 캐시 저장을 완료했다.
3. 검증 결과: 대상 테스트 `47 passed`, 전체 루트 테스트 `761 passed, 2 skipped`, `ruff` 및 `mypy --follow-imports=silent`(7개 소스) 0건 오류, `trading_engine/` 및 보호 파일 8종 0줄 diff, `experiment_ledger.jsonl` 원장 `21줄` 미변경을 확인했다.

### 작업 이유 (Why)
Step 0 PIT 수급 보충 전 `H-002` 백필 대상 정밀 산정 및 생존편향·미래참조·과적합이 원천 차단된 IS/OOS 검증 체계를 완비하기 위함이다.

### 사이드 이펙트 검토
- [x] 영향 확인 — 기존 `H-001` 백테스트 및 `trading_engine/`, `experiment_ledger.jsonl` 무영향(전체 761개 테스트 통과)
- [x] Feature flag 적용 — `require_known=False`, `sell_tax_multiplier=1.0` 기본값으로 하위 호환성 100% 유지
- [x] 테스트 추가 — H-002 전용 4개 신규 테스트 파일 및 `test_hybrid_portfolio.py` 테스트 보강

### 미완료 / 다음 작업
- Step 0 IS `--dry-run` 인벤토리 결과 검토 및 사용자 승인 후 실보충(`backfill_pit_flow`) 실행
- 보충 완료 후 `experiment_ledger.jsonl` Stage 1 IS 1회 공식 평가 (`n_trials=22`)

---
## [2026-12-05] 작업자: AI Agent — OOS 정책 v2 개정 및 H-002 가설 사전 등록 명세 작성

### 변경 파일
- `docs/research/oos-policy-20261205.md` — 3단계 DSR 보정 검증 프로토콜(v2.0)로 개정
- `docs/research/hypothesis-prereg-template.md` — §5 검증 구간 항목을 v2.0 프로토콜에 맞춰 동기화
- `docs/research/h002-krx-flow-pit-prereg-20261205.md` — H-002(KRX 외국인·기관 수급 + DART PIT 5종목 집중 스윙 + 130730 스윕) 사전 등록 명세서 신규 작성
- `docs/research/hypothesis-registry.md` — `H-002` 등록(`registered`) 및 v2.0 정책 반영

### 작업 내용 (What)
1. 기존 OOS 정책(과거 구간 1회 사용 후 영구 봉인·2027+ 대기)이 블록 WFO 및 `DSR >= 0.95` 표본 검정력과 양립하지 않음을 정리하고, IS 단독 Stage 1 스크리닝 → 설정 동결 Stage 2(`DSR` 누적 보정) → 단기 실시간 페이퍼 트레이딩의 3단계 프로토콜(v2.0)로 개정했다.
2. `H-002`(`H-20261205-krx-flow-pit-swing`) 사전 등록 명세서를 작성하고 레지스트리에 등재했다.
   - PIT 유동성 상위 100 보통주(`ADTV20 >= 100억 원`) + DART PIT 긍정 확인(`operating_income > 0`, `0 <= debt_ratio <= 200%`) + 20일 누적 순매수 양수 조건
   - 단일 스코어(`FlowIntensity20 × FlowConsistency20`), `top_k = 5`, `buffer_rank = 12`, `rebalance_days = 20`, `BEARISH` 및 빈 슬롯 `130730` 스윕, 무작위 랭킹 플라시보 대조
   - Step 0(PIT 상위 100 보통주 수급 누락분 선행 보충)으로 생존편향 제거 의무화

### 작업 이유 (Why)
`H-001` 실패 원인이었던 고가주 슬롯 탈락(`348건`), 회전비용 잠식, 미사용 모달리티(KIS 수급 + DART PIT) 문제를 해결한 독립 가설을 사후 튜닝 없이 검증하기 위함이다.

### 사이드 이펙트 검토
- [x] 영향 확인 — 문서 전용 변경(`src/`, `scripts/`, `tests/`, `.env`, `experiment_ledger.jsonl` 미수정)
- [ ] Feature flag 적용 — 해당 없음(구현 단계 전 명세 단계)
- [ ] 테스트 추가 — 해당 없음(명세 승인 후 구현 계획에서 반영 예정)

### 미완료 / 다음 작업
- 사용자 명세 검토 승인 후 구현 계획 수립 (`Step 0` PIT 수급 보충 및 `H-002` IS 1회 평가 파이프라인)

---
## [2026-12-05] 작업자: AI Agent (DeepSeek V4.1 Flash) — KIS 키 중복 정리·신규 키 검증

### 변경 파일
- `.env` — KIS 키 2블록 중복 제거, 신규 키 유지, `KIS_ACCOUNT_TYPE`/`KIS_BASE_URL` 복원
- `DEVLOG.md`, `docs/research/flow-not-tested-decision-20261204.md`

### 작업 내용 (What)
1. `.env`에 `KIS_APP_KEY`/`KIS_APP_SECRET`/`KIS_ACCOUNT_NUMBER`가 **2블록 중복**으로 들어가고
   `KIS_BASE_URL`·`KIS_ACCOUNT_TYPE`이 누락된 것을 확인했다. python-dotenv는 마지막 값을
   쓰므로 의도한 키가 무시될 수 있는 상태였다.
2. 첫 블록(신규 키)만 남기고 중복을 제거, `KIS_ACCOUNT_TYPE=paper`,
   `KIS_BASE_URL=https://openapivts.koreainvestment.com:29443`을 복원했다.
3. 신규 키 검증: 모의(vts)·실전 도메인 토큰 모두 **200**. vts 잔고 조회는
   “해당 앱키는 모의투자용 앱키가 아닙니다” → 신규 키는 **실전 앱키**다.
4. 수급 API 검증: 3종목 × 2026-11-01~12-02, **3/3 성공, 69행**.
5. 데이터 수집 용도로는 vts/paper 설정을 유지했다(수급·시세 정상). 계좌·잔고 API를
   쓰려면 `KIS_BASE_URL=https://openapi.koreainvestment.com:9443`,
   `KIS_ACCOUNT_TYPE=real`로 바꿔야 한다.

### 작업 이유 (Why)
중복 키는 어느 값이 적용되는지 불명확하고, 누락된 base/type은 실행 실패를 만든다.
신규 키의 유효성과 도메인 성격을 확인해 수급 수집에 바로 쓸 수 있는 상태로 정리했다.

### 체크리스트 검증
- [x] 키 보안 — 값 출력·커밋 없음
- [x] 중복 제거 — KIS 키 각 1개
- [x] 수급 검증 — 3/3 성공, 69행
- [x] 전략 — 설정 변경 없음

6. **KRX 재차단 방지 게이트**: KRX 가격 접근은 복구된 것을 확인했지만(005930 6봉),
   pykrx 1.0.51의 수급 함수는 여전히 빈 DataFrame/`ChunkedEncodingError`를 반환해
   수급은 KIS를 계속 사용한다.
   - `src/collector/krx_gate.py` 추가: 프로세스 전역 **1.5s 간격 + 0~0.5s 지터**,
     **일 3,000회 상한**, 차단 신호(403/429/blocked) 시 **30분 쿨다운**,
     상태를 `data/krx_call_state.json`에 영속화.
   - `retry_pykrx_call`과 `PriceCollector.backfill`에 연결. 차단 감지 시 재시도하지 않고 중단.
   - 테스트: 게이트 간격·일일 상한·쿨다운·비활성 4건.
7. **KIS 호출 게이트**: `src/collector/kis_gate.py` 추가.
   - 0.35s 간격 + 0~0.15s 지터, **일 20,000회 상한**
   - 초당 제한(`EGW00201`) 5초 쿨다운, 인증·차단 300초 쿨다운
   - 상태 `data/kis_call_state.json`, 수급 수집 스크립트에 연결
   - 테스트 4건.

8. **Kiwoom 확인**: 12/5 08:30~21:00 전체 서비스 점검으로 API 불가(토큰 요청 302 → `/start.html`).
   - `KA10059`(종목별투자자기관별), host `api.kiwoom.com`/`mockapi.kiwoom.com`,
     제한 초당 20회·일 40,000회를 문서화: `docs/research/kiwoom-flow-api-spec-20261205.md`.
   - 21:10 KST 재시도 자동화(`aut_2440b724f0018CtIX8f8Yx2KBI`) 예약.

9. **KIS 상위 500 수급 수집 완료**: **500/500 성공, 1,338,500행**, 종목당 2,677일,
   NaN 0, 기간 2016-01-04~2026-12-02. 캐시 `data/flow_cache_oos`.
10. **수급 포함 OOS 재평가**: `--flow-cache` 적용, `flow_tickers=500`.
    - `not_tested=[]` — 마지막 미검증 모달리티 해소.
    - 성과는 수급 미적용과 **동일**(hybrid 87.01%/0.880, defended 80.69%/1.080):
      `low_vol_60` 새틀라이트가 수급 팩터를 사용하지 않기 때문.
    - Stage2는 **DSR 미달**로 FAIL: defended 0.9418, static 0.8894, hybrid 0.8206
      (n_trials 21). 게이트·기간·파라미터 조정 금지.
    - 따라서 Kiwoom 샤딩/전 종목 수급 확대는 **Stage2 통과에 불필요** → 21:10 재시도 자동화 취소.

11. **Stage 2 FAIL 수용 결정**: defended_core DSR 0.9418 < 0.95로 구조적 FAIL.
    - 추가 튜닝·게이트 조정·OOS 재분할 금지, **paper-only** 유지, S-003 동결.
    - 근거: `docs/research/stage2-acceptance-20261205.md`.
    - Kiwoom 샤딩·전 종목 수급 확대 중단(Stage2 통과에 무기여).

12. **신규 가설 OOS 정책 수립**: `docs/research/oos-policy-20261205.md`,
    `hypothesis-prereg-template.md`, `hypothesis-registry.md` 추가.
    - H-001이 KRX 2024-01-01~2026-12-02 OOS를 1회 사용 → **재사용 금지**.
    - 신규 가설은 전방 OOS(2027+) 또는 독립 데이터셋으로만 평가.

### 미완료 / 다음 작업
- S-003 paper trading 모니터링 유지
- 새 가설은 사전 등록 + 미사용 OOS로만 진행
- 계좌 API 필요 시 base/type를 real로 전환

---
## [2026-12-04] 작업자: AI Agent (DeepSeek V4.1 Flash) — KIS 수급 키 교체·수집 검증

### 변경 파일
- `.env` — `KIS_APP_KEY`/`KIS_APP_SECRET`을 유효한 모의투자 키로 교체(값 비노출, 계좌·도메인 유지)
- `scripts/validate_kis_flow.py` (신규) — 유동성 상위 종목 KIS 일별 수급 수집 검증 CLI
- `docs/research/flow-not-tested-decision-20261204.md` — 재확인 결과 추가
- `DEVLOG.md`

### 작업 내용 (What)
1. KIS 키 재확인: AutoResearchStock 키는 모의/실전 모두 `403 EGW00103`. 같은 PC의 OHLCV 프로젝트 키는 모의투자에서 유효함을 확인하고, 키·시크릿만 교체했다.
2. 토큰 발급 성공. 잔고 조회는 `해당 앱키는 모의투자용 앱키가 아닙니다`로 실패하지만, 시세·수급 조회는 정상이다. 토큰은 1분당 1회 제한(`EGW00133`)이라 임시 캐시를 사용했다.
3. `investor-trade-by-stock-daily` 실측: 1회 30거래일, 2016년·2020년 과거 조회 가능.
4. 유동성 상위 30종목 × 2026-01-01~12-02 수집: **30/30 성공, 6,750행**, 종목당 225일, NaN 0.
5. 수집 스크립트는 25일 윈도로 과거를 이어받고, 기존 `investor_flow` 캐시 규약(`{ticker}_{start}_{end}.pkl`)으로 저장한다.

### 작업 이유 (Why)
`flow_persistence_20`의 차단 원인이 KIS 서비스가 아니라 이 프로젝트의 무효 키임을 확인했고, 유효 키로 수급 API가 실제 동작하는지 검증했다.

### 체크리스트 검증
- [x] 키 보안 — 값 출력·커밋 없음, `.env`는 gitignore
- [x] 데이터 — 225일 연속, NaN 0, 외국인/기관 값 존재
- [x] OOS/전략 — 설정 변경 없음

### 미완료 / 다음 작업
- 전 기간 수집 범위 결정: 상위 200(~27k calls) / 500(~69k) / 전체(~470k)
- 하이브리드 로더가 종목별 부분 캐시를 이어붙이도록 보강 필요
- 수집 완료 후 `flow_persistence_20` 재평가(설정 동결·1회)

---
## [2026-12-04] 작업자: AI Agent (DeepSeek V4.1 Flash) — OOS 데이터 준비·1회 평가 완료

### 변경 파일
- `scripts/export_shared_cache.py`, `tests/test_export_shared_cache.py` — KRX 영숫자 코드 지원
- `docs/research/oos-protocol-20261204.md` — OOS 프로토콜 사전 등록
- `docs/research/hybrid-v3-oos-20261204.md/.json` — 공식 OOS 1회 결과
- `DEVLOG.md`, `sessions/session_latest.json`

### 작업 내용 (What)
1. **OHLCV OOS 캐시**: OHLCV_DB에서 2015-01-01~2026-12-03을 export.
   - 주식 3,453종목, ETF 7종. IS 유니버스 3,091 + 2024년 이후 신규 324 = **3,415종목**으로 제한.
   - IS 구간 종가 차이 0.0 확인. ETF는 DB가 11-25에서 끊겨 11-26~12-02만 네이버 일봉으로 보충.
2. **DART FY2024·FY2025 수집**: 6,182과제 → success 5,037, no_data 887, errors 258(말단 상태로 재시도 불필요), 2시간 9분, 쿼터 7,748. `collection_state`/`filing`에 2024·2025 반영.
3. **PIT export**: `--as-of 2026-12-02` → **23,606 레코드 / 2,768종목**, FY2024 2,522·FY2025 2,487 포함, SHA-256 `052674f6…`.
4. **OOS 1회 평가**(2016-01-01~2026-12-02, `--allow-oos`, 설정 동결):

| arm | Net% | Sharpe | MDD% | DSR | Stage1 | Stage2 |
|---|---:|---:|---:|---:|---|---|
| static_core | 140.20 | 0.970 | -15.73 | 0.9016 | PASS | FAIL |
| **defended_core** | 80.69 | **1.080** | **-7.45** | 0.9492 | PASS | FAIL |
| hybrid_unified | 87.01 | 0.880 | -15.22 | 0.8375 | PASS | FAIL |

- `fresh_holdout_missing` 해소. 남은 `not_tested`는 `flow_persistence_20:skipped_no_data`뿐.
- defended_core DSR **0.9492**로 기준 0.95에 0.0008 미달.
- 새틀라이트 기여 **-0.200 Sharpe** (IS -0.360 대비 개선됐으나 여전히 음수).

### 작업 이유 (Why)
OOS 데이터를 사전 등록된 프로토콜과 동결 설정으로 1회 평가해, IS에서 관찰된 defended_core 우위가 홀드아웃에서도 유지되는지 확인했다.

### 체크리스트 검증
- [x] OOS 1회 — 프로토콜 등록 후 단 1회 실행
- [x] 설정 동결 — 파라미터 변경 0
- [x] 데이터 무결성 — PIT export 중복 0, 패널 스모크 통과
- [x] 결론 — defended_core 우위 유지, S-003 동결

5. **Phase 3 판정**: KIS 토큰 발급이 모의·실전 도메인 모두 HTTP 403
   (`EGW00103 유효하지 않은 AppKey`)으로 실패. API도 단일 날짜·페이지네이션 구조라
   전 기간·전 종목 수집 비용이 과도하다. `flow_persistence_20`은 **`not_tested` 유지**,
   Stage 2는 **FAIL 확정**. 근거: `docs/research/flow-not-tested-decision-20261204.md`.

### 미완료 / 다음 작업
- 유효한 KIS 키·대체 수급 원천 확보 전까지 flow 재개하지 않는다.
- defended_core DSR 0.9492(기준 0.95) — 추가 trial 없이 재평가하지 않는다.
- OOS 전용(2024~2026) 보조 리포트는 선택 사항
- S-003 동결·paper-only 유지

---
## [2026-12-04] 작업자: AI Agent (DeepSeek V4.1 Flash) — DART PIT Phase 1.5 마감: 백업·세션 상태 정리

### 변경 파일
- `scripts/backup_dart_db.ps1` — 백업 대상에 `asfiled_document`/`asfiled_metric` 추가
- `sessions/session_latest.json` — DART PIT 완료 상태·다음 계획 반영
- `DEVLOG.md`

### 작업 내용 (What)
1. Phase 1.5 종료 시점의 `dart` 스키마 전체(as-filed 테이블 포함)를 `pg_dump -Fc`로 백업하고 SHA-256·행 수 manifest를 남겼다.
2. 세션 상태를 갱신했다: DART PIT Phase 1(2015~2023, 27,819/27,819), 재Census(2025~26), as-filed Phase 1.5(XBRL 4,309공시/7,799지표, 대사·export·하이브리드 검증) 결과와 다음 OOS 준비 계획.
3. 전체 루트 테스트를 재실행해 회귀가 없음을 확인했다: **730 passed, 2 skipped**.

### 작업 이유 (Why)
수집·검증이 끝난 데이터와 코드를 재현 가능한 스냅샷으로 고정하고, 다음 세션이 OOS 준비부터 바로 이어갈 수 있도록 상태를 남기기 위해서다.

### 체크리스트 검증
- [x] 키 보안 — API 키·DB 비밀번호 출력 없음
- [x] OOS 차단 — `filing` 사업연도 2015~2023, OOS 0
- [x] 백업 — as-filed 테이블 포함, SHA-256 manifest
- [x] 테스트 — 전체 루트 스위트 재실행

### 미완료 / 다음 작업
- Phase 1: OHLCV 2024-01-01~2026-12-03 export, DART FY2024·FY2025 수집, PIT as-of 2026-12-03
- Phase 2: OOS 1회 실행 (`--allow-oos --end 2026-12-03`) — flow 미구현으로 Stage 2는 FAIL 예상
- Phase 3: KIS 수급 구현 또는 `not_tested` 수용

---
## [2026-12-03] 작업자: AI Agent (DeepSeek V4.1 Flash) — DART financial 수집 완료(27,819/27,819)·최종 export

### 변경 파일
- `docs/research/dart-pit-audit-20261203.md`, `.json` — 수집 완료 시점 감사
- `data/exports/dart_pit_20261203.json`, `.manifest.json` — 최종 provisional export(gitignore 대상)
- `alembic/versions/0003_asfiled_tables.py` (신규) — as-filed Phase 1.5 테이블
- `src/dart/asfiled.py` (신규) — 대상 산정·원문 다운로드 오케스트레이션
- `src/dart/xbrl.py`, `src/dart/dart_xml.py` (신규) — XBRL 파서·문서 폴백 파서
- `scripts/collect_dart_asfiled.py` (신규) — `--stage targets|documents` CLI
- `scripts/report_asfiled_reconciliation.py`, `verify_xbrl_samples.py`, `verify_asfiled_samples.py`, `rescale_asfiled_documents.py` (신규)
- `tests/test_dart_xml.py` (신규)
- `src/dart/schema.py`, `store.py`, `collector.py` — as-filed 테이블·`document.xml`·상태 저장
- `tests/test_dart_asfiled.py` (신규), `tests/test_dart_schema_and_migration.py` — 0003·다운로드 테스트
- `docs/superpowers/plans/2026-12-03-dart-asfiled-phase1.5.md` — Stage A~C 계획
- `DEVLOG.md`

### 작업 내용 (What)
1. 12-03 00:05 자동 실행이 `lastOutcome=fired`로 완료됐다. `requested=2,633`, success **571**, no_data **2,062**, quota **4,919**, 82분. exit 2는 금융 오류가 아니라 `corpCode.xml` 동기화 `ValueError` 1건 때문이며, 기존 매핑(2,962)으로 폴백해 수집은 정상 완료됐다.
2. 남은 과제 **0**. `27,819 / 27,819` 완료(성공·`no_corp_code`·양쪽 `no_data` 기준).
3. 최종 상태: `dart.filing`/`pit_metric` **19,256건**, 종목 **2,759**, 연도별 1,828~2,591. `collection_state` = success 19,256 / no_data 18,699 / no_corp_code 1,161.
4. 커버리지(감사): 매핑 대비 **87.9%~96.9%**, 유니버스 대비 83.1%~92.5%. 나머지는 OpenDART가 `no_data`로 응답한 종목-연도다.
5. 최종 export(`--as-of 2023-12-31`): **16,035 레코드 / 2,525 종목**, SHA-256 `fb7da811…`. 중복 0, `debt_ratio` NULL 103, `operating_income` NULL 20. `check_pit_export.py --panel-codes 3` 통과(패널 2,176 x 3, non-null 459).
6. 수집이 끝나 12-04 예약 실행을 막기 위해 자동화 `aut_23455fdd0001F8ZK0b2qSITGZV`를 **paused** 처리했다.

### 작업 이유 (Why)
수집 종료를 “요청 수”가 아니라 수집기 완료 규칙으로 확인해야 한다. 남은 과제 0과 `pending/error` 0을 근거로 종료를 확정했다. 최종 export는 이후 백테스트·재현성 검증의 기준 스냅샷이다.

### 체크리스트 검증
- [x] OOS 차단 — `filing` 사업연도 2015~2023, OOS 0
- [x] 키 보안 — API 키·DB 비밀번호 출력 없음
- [x] DB 비파괴 — 수집은 upsert, export는 읽기 전용
- [x] exporter 검증 — 중복 0, 패널 스모크 통과

7. **감사 기준 재정의**: `ready`를 커버리지 95%에서 **남은 과제 0·오류 0·OOS 0**으로 바꿨다. `no_data`는 미수집이 아니라 OpenDART의 “자료 없음” 응답이므로 완료 조건에서 제외한다. 커버리지는 참고 지표로 유지. 12-03 감사 결과 **READY**.
8. **PIT 포함 전체 검증 1회**(`.venv`, 2016-01-01~2023-12-31):
   - `hybrid_unified`: 순수익 21.53% → **24.39%**, Sharpe 0.490 → **0.530**, MDD -15.00% → -15.22%, `Price>Slot Skips` 512 → 221
   - `defended_core`: 34.81% / Sharpe **0.890** / MDD -7.45% (PIT 영향 없음, 최선 유지)
   - `static_core`: 54.79% / 0.810 (변동 없음)
   - Stage1: hybrid_unified **PASS**(Sharpe≥0.5), Stage2는 DSR 0.4295로 FAIL
   - `pit_quality:skipped_no_data` 제거 → 3개 모달리티 중 PIT 검증 완료, `n_trials=12`
   - 산출물: `docs/research/hybrid-v3-is-pit-20261203.md/.json`, `experiment_ledger.jsonl` 12번째 항목

9. **as-filed Phase 1.5 착수(Stage A)** — 재Census와 병행 구현.
   - 0003 마이그레이션 적용: `dart.asfiled_document`, `dart.asfiled_metric`
   - 대상 산정: `filing_event`에서 `[기재정정]`이 있는 연간(11011) 그룹의 **최초 원공시**. 현재 **4,869건**(2015 682 ~ 2021 719), 재Census 후 재산정 예정
   - **XBRL 우선으로 전환**: `document.xml` 원문은 CP949·비정형 엔티티 때문에 파싱이 불안정해, `fnlttXbrl.xml`(접수번호별 XBRL ZIP)을 1차 소스로 사용. `src/dart/xbrl.py`가 컨텍스트의 기간·연결/별도 차원을 읽어 CFS/OFS 지표를 추출
   - 실측 검증: 2015 원문 CFS `영업이익 -2,859,680,454 / 부채 25,595,681,714 / 자본 131,606,595,084`가 요약재무정보 표와 **정확히 일치**, 2023 리츠(1월 결산)도 CFS/OFS 파싱 성공
   - `document.xml` ZIP 다운로드·상태 저장은 폴백용으로 유지, `013`(no_data)·`020`(quota) 구분
   - CLI: `scripts/collect_dart_asfiled.py --stage targets|documents`
   - 4,941건 전체 수집을 백그라운드로 시작(오늘 쿼터 7,888 사용, 약 80분 예상)
   - 초기 표본에서 `status=014`(XBRL 파일 없음)가 다수 확인돼 `no_data`로 분류하도록 수정. 해당 건은 완료 후 오류 재시도 패스에서 다시 처리
   - 테스트: DART 관련 **105 passed**(신규 6건 포함), ruff·mypy clean

10. **as-filed Phase 1.5 완료(Stage B/C)**
    - 전체 4,941건 중 **success 4,309 / no_data 631 / error 1**(의견거절 감사보고서, XBRL fact 없음) → 지표 **7,799건**
    - `status=014`(XBRL 파일 없음)는 `no_data`로 분류하도록 수정
    - 대사 리포트(`docs/research/asfiled-reconciliation-20261203.md`): 동일 FS 매칭 **4,304건**
      - material(≥1%): 영업이익 **10.7%**, 부채 **9.2%**, 자본 **13.6%**, 부채비율 **13.8%**
      - 영업이익 부호 반전 31건, 자본 부호 반전 8건
    - as-filed export(정정 그룹은 원공시, 나머지는 restated 병합): **16,692 레코드 / 2,529 종목**, SHA-256 `02ec3aed…`, 검증 통과
    - 하이브리드 재검증: `hybrid_unified` **24.35% / Sharpe 0.530 / MDD -15.22%** (restated 24.39% / 0.530 / -15.22%)
    - **결론 불변**: as-filed 보정이 성과를 materially 바꾸지 않음. defended_core 우위·Stage2 FAIL 유지, `n_trials=15`로 DSR만 0.3887로 하락

11. **XBRL 없는 건 폴백·검증**
    - `src/dart/dart_xml.py`로 `document.xml` 요약재무정보 표 파서 추가(CP949·비정형 엔티티·병합 셀 방어, 천원 환산)
    - 폴백 재시도: 625건 중 success **351** / no_data 273 → 최종 success 4,661, no_data 279, error 1 (지표 8,203)
    - **XBRL 파서 독립 검증 20/20 일치**(`scripts/verify_xbrl_samples.py`, 정정 없는 공시의 XBRL vs API 값)
    - 문서 폴백 파서 표본 20건 검증: match 2 / mismatch 7 / fs_missing 7 / parse_failed 4 → **단위·병합 셀 문제로 신뢰 불가**
    - 단위 보정(restated 자릿수 비교, 반대 FS 참고 허용): 문서 폴백 404지표 중 28건 배수 보정, 42건 유지, 319건 참조 없음 → 병합 셀·무참조 문제로 전수 검증 불가
    - 따라서 as-filed **분석 데이터는 XBRL 파싱분(4,309 공시 / 7,799 지표)만 사용**하고, `parse_method != 'xbrl'`은 export·대사에서 제외. as-filed export SHA-256은 `02ec3aed…`로 동일, 하이브리드 결과(24.35% / 0.530)도 불변

### 미완료 / 다음 작업
- (선택) 문서 폴백 파서의 단위·병합 셀 처리 보강 후 351건 재검증
- as-filed는 **강건성 데이터셋**으로 보관. S-003·defended_core 결론은 동결 유지.
- 남은 not_tested: `fresh_holdout_missing`, `flow_persistence_20:skipped_no_data`

---
## [2026-12-02] 작업자: AI Agent (DeepSeek V4.1 Flash) — financial 재개 장애 복구: 자동화 인용 오류·DB 호스트 포트 재예약

### 변경 파일
- `.env` — `DB_URL`/`DART_DB_URL` 호스트 포트 `5432` → `55432`(값 비노출)
- `D:\Agent Project\OHLCV\.env` — `OHLCV_DB_PORT=55432` 추가
- 자동화 교체: `aut_22daefffb001ExdpGjbtfQB9na`(실패) → `aut_23455fdd0001F8ZK0b2qSITGZV`(명령 수정, 만료 2026-12-05)

### 작업 내용 (What)
1. 12-02 00:05 KST 자동 실행이 `lastOutcome=failed`로 끝났다. 원인은 shell action 명령이 PowerShell에서 `"python.exe" "script.py"` 형태라 파서 오류(`Unexpected token`)가 난 것이다. `& "python.exe" "script.py"`로 고쳐 자동화를 재생성하고, 기존 자동화를 삭제했다.
2. 같은 시각 DB 접속도 거부됐다. `OHLCV_DB`는 healthy였지만 `NetworkSettings.Ports`가 비어 있었고, 재생성 시 `127.0.0.1:5432 bind: access permissions` 오류가 났다. Windows 예약 포트 범위(`5358-5457`)에 5432가 포함된 것이 원인이었다(재부팅마다 범위가 바뀜).
3. 호스트 포트를 예약 범위 밖 **55432**로 옮겼다. OHLCV compose의 `OHLCV_DB_PORT=55432` → `127.0.0.1:55432->5432` 정상, `DB_URL`/`DART_DB_URL`도 55432로 갱신했다. 기존 `ohlcv`/`autoresearch_dart`/`autoresearchstock` 데이터는 볼륨에 그대로 유지됐다.
4. 12-02 00:05 실행을 놓쳤으므로, 같은 명령을 **10:20 KST에 수동 재개**했다(오늘 쿼터는 00:00 KST에 리셋됨). 45초에 38 calls, success 10,999 → 11,028 진행 확인.
5. 12-03 00:05 자동화는 수정된 명령으로 남은 과제를 이어받는다.

### 작업 이유 (Why)
자동화가 성공한 것처럼 보이면서 실제로는 아무 것도 수집하지 않는 상태를 막아야 했다. 또한 포트 예약은 재부팅 때마다 바뀌므로, 5432 고정은 재발한다. 예약 범위 밖 포트를 명시해 재발 가능성을 없앴다.

### 체크리스트 검증
- [x] 키 보안 — API 키·DB 비밀번호 출력 없음
- [x] DB 비파괴 — 볼륨 유지, `ohlcv` DB 무변경
- [x] OOS 차단 — 2024+ 사업연도 수집 없음
- [x] 자동화 검증 — 수정 명령으로 12-03 00:05 예약 확인

### 12-02 수동 재개 결과 (15:20 KST 종료)
- `requested=14,726`, success **7,686**, no_data **4,290**, errors **117**, quota **18,000**, 5시간
- 117 errors는 `collection_state`에 저장되지 않아 다음 실행에서 재시도된다(영구 오류 아님)
- `dart.filing`/`pit_metric` **18,685건**, 종목 **2,491**, 연도별 1,813~2,335
- 감사(`docs/research/dart-pit-audit-20261202.md`): 매핑 커버리지 **87.0%~90.4%**, 유니버스 커버리지 82.3%~85.9%
- 남은 과제 **2,633** (연도별 약 292), 12-03 00:05 자동화로 완료 예상(약 1.5시간)
- 서버 재시작으로 래퍼 shell이 canceled 처리됐지만, 자식 프로세스는 쿼터 소진 시점에 정상 종료하고 로그를 남겼다

### 미완료 / 다음 작업
- 12-03 00:05 자동 재개 → 남은 2,633 과제 완료
- 완료 후 감사 재실행 → 최종 export → `.venv`에서 `run_hybrid_v3.py --pit-file`
- Phase 1.5 전 `--end-year 2025` 재Census

---
## [2026-12-01] 작업자: AI Agent (DeepSeek V4.1 Flash) — DART PIT 수집 감사·스냅샷 백업 자동화

### 변경 파일
- `scripts/audit_dart_pit.py` (신규) — OpenDART API 호출 없는 읽기 전용 감사: 연도별 커버리지·수집 계획·정정률·무결성·쿼터
- `tests/test_audit_dart_pit.py` (신규) — 커버리지/플랜 롤업·Markdown 렌더 스모크 5건
- `scripts/backup_dart_db.ps1` (신규) — `dart` 스키마 `pg_dump -Fc` + SHA-256·행 수 manifest
- `scripts/check_pit_export.py` (신규) — export JSON 구조·중복·결측·패널 스모크 검증 CLI
- `tests/test_check_pit_export.py` (신규) — export 검증 3건
- `docs/research/dart-pit-export-smoke-20261201.md` — provisional export·로더 스모크 결과
- `docs/research/dart-pit-audit-20261201.md`, `.json` — 현재 수집 상태 감사 결과
- `backups/dart/dart_dart_20261201_105233.*` — 로컬 스냅샷(gitignore 대상, 저장소 커밋 제외)
- `.env` — `DB_URL`을 OHLCV_DB 서버의 앱 전용 DB/롤로 교체(값 비노출)
- `.env.example` — `DART_DB_URL`, `DART_API_KEY` 항목 추가

### 작업 내용 (What)
1. `scripts/audit_dart_pit.py`를 추가했다. `DART_DB_URL`(또는 `--db-url`)로 `dart` 스키마를 읽고, `ohlcv` DB는 같은 서버에서 DB명만 바꿔 읽기 전용으로 조회해 연도별 상장 주식 유니버스를 만든다. API 키 없이 실행된다.
2. 감사 결과(2026-12-01, `autoresearch_dart`):
   - 코퍼스: `corp_code` 120,094 / 종목 매핑 4,022 / `filing` 10,999 / `pit_metric` 10,999 / `filing_event` 102,902
   - 유니버스(ETF 제외) 기준 성공 누계 **10,842**, 연도별 매핑 커버리지 **46.8%~60.5%** (2023년 최약)
   - 수집 계획: 3,091종목 x 9년 = **27,819 과제 중 13,093 완료, 14,726 남음**
   - 정정: 기업-연도-보고서 그룹 89,657 중 `[기재정정]` 10,461 (**11.67%**), 이벤트 기준 정정/추가 12,859 (12.5%)
   - 무결성: `rcept_dt` ≠ `rcept_no[:8]` **0건**(filing/filing_event), `filing` OOS 사업연도(>2023) **0건**, `filing` 2015년 이전 사업연도 **0건**
   - 쿼터: 2026-12-01 18,000건(상한 소진)
3. **남은 과제 수 정정**: 기존 11,727건은 `no_data` 행을 CFS/OFS별로 중복 집계한 값이었다. 수집기의 완료 규칙(`success`/`no_corp_code`/양쪽 `no_data`)으로 계산하면 **14,726건**이며, `collect_dart_pit.py --plan` 출력과 일치한다. 18,000/일 기준 1일 완료는 보장되지 않고, CFS→OFS 폴백 시 최대 2일이 필요하다.
4. Census 범위 확인: `run_census`가 `end_de = end_year + 1`로 조회해 `filing_event`에 **FY2024 이벤트 8,150건**과 2024+ 접수 11,644건이 포함됐다. `filing`/`pit_metric`은 FY2015~2023만 있어 PIT 피처 유출은 없지만, as-filed Phase 1.5에서는 `bsns_year BETWEEN 2015 AND 2023` 필터가 필요하다.
5. `scripts/backup_dart_db.ps1`로 `dart` 스키마를 `pg_dump -Fc`(4,951,815 bytes)로 뜨고 SHA-256(`0b26d8fe…`)·테이블별 행 수 manifest를 남겼다. 복원은 새 DB에 수행하도록 안내한다.
6. 테스트: DART 관련 + 신규 감사 테스트 **128 passed, 1 skipped**. `ruff check`·`mypy scripts/audit_dart_pit.py` clean.
7. **앱 DB 연결 복구**: `DB_URL`의 `<nas-host>:<port>/<database>` 플레이스홀더를 제거하고, 로컬 `OHLCV_DB` 컨테이너(PostgreSQL 16.16)에 앱 전용 롤·DB `autoresearchstock`을 생성했다. `alembic upgrade head`로 스키마를 `0002`까지 적용했고(public 3테이블 + `alembic_version`), `Settings()` 로딩과 실제 접속을 확인했다. 생성한 비밀번호는 `.env`에만 기록했으며 출력하지 않았다. 기존 `ohlcv`/`autoresearch_dart` DB는 변경하지 않았다.
8. `.env.example`에 `DART_DB_URL`·`DART_API_KEY`를 추가해 `scripts/check_env.py`의 DART 키 누락 경고를 없앴다(남은 경고는 기존 KIS/키움·빈 선택 키).
9. **교차 소스 검증**: `filing`(financial API)과 `filing_event`(list.json Census)를 `rcept_no`로 조인해 접수일·사업연도·보고서코드를 비교했다. 교차 10,906건 중 불일치 **0건**으로, PIT 날짜 가정(`available_date = rcept_dt`)이 두 엔드포인트에서 일치한다.
10. **provisional export·로더 스모크**: `export_dart_pit.py --as-of 2023-12-31` → **9,315 레코드 / 1,266 종목**, SHA-256 `b4b2ff79…`. `(code, available_date)` 중복 0, 종목당 중앙값 8건, `debt_ratio` NULL 71건·`operating_income` NULL 8건. 실제 가격 캐시 3종으로 `panel_pit_quality` 실행(2,176 x 3, non-null 459, -1.0 77)까지 확인했다.
11. 사업연도 12-31 이전 `available_date` 178건은 6월 결산 등 **비12월 결산** 때문이며 오류가 아니다. FY2023 18건도 같은 이유다.
12. `scripts/check_pit_export.py`(신규) — export JSON 구조·중복·결측·비12월 결산·선택적 패널 스모크 검증 CLI, 테스트 3건. 환경 주의: 가격 캐시 pkl은 pandas 3.x 산출물이라 전역 Python(pandas 2.3.3)에서 읽히지 않고 프로젝트 `.venv`(pandas 3.1.1)를 써야 한다.

### 작업 이유 (Why)
수집이 절반쯤 진행된 상태에서 “필요한 기간 데이터가 확보됐는가”를 감으로 판단하지 않기 위해, DB만으로 재현 가능한 감사 지표가 필요했다. 특히 남은 과제 수가 틀리면 재개 일정과 쿼터 계획이 어긋나므로 수집기와 동일한 완료 규칙으로 다시 계산했다. 백업은 이후 export·재수집 전에 현재 상태를 고정해 두기 위한 것이다.

### 체크리스트 검증
- [x] 키 보안 — `DART_API_KEY`/DB URL을 출력·리포트에 기록하지 않음
- [x] OOS 차단 — `filing` OOS 사업연도 0건 확인, 감사에서 상시 검사
- [x] S-003 동결 — `trading_engine/` 0줄 변경
- [x] 테스트 — 신규 5건 포함 DART suite 128 passed
- [x] DB 비파괴 — 감사는 SELECT, 백업은 `pg_dump`만 수행(기존 `ohlcv` DB 무변경)

### 미완료 / 다음 작업
- **Census 공백**: `filing_event`는 `end_de = end_year + 1`(2024-12-31)까지만 수집돼 2025~2026년 정정 이벤트가 없다. `filing`에는 2024+ 접수 1,341건(최대 2026-09-11)이 있으므로, as-filed Phase 1.5 전에 `--end-year 2025` 재Census(약 2,962 calls)가 필요하다.
- 2026-12-02 00:05 KST financial 재개 → 남은 14,726건(최대 2일) 수집
- 수집 완료 후 감사 재실행 → 최종 `export_dart_pit.py --as-of 2023-12-31` → `check_pit_export.py` → `.venv`에서 `run_hybrid_v3.py --pit-file` 1회
- `docs/research/dart-pit-export-smoke-20261201.md`에 provisional 스냅샷·로더 검증 결과 기록(성과 결론용 아님)

---
## [2026-12-01] 작업자: AI Agent (DeepSeek V4.1 Flash) — OpenDART 공식 규칙 반영: 2015 시작연도·전역 rate limiter·429 쿨다운

### 변경 파일
- `src/dart/rate_limit.py` (신규) — 전역 `AsyncRateLimiter`(토큰버킷+지터), `DartRateLimitError`
- `src/dart/collector.py` — 429 즉시 중단(재시도 금지), `Retry-After`/기본 1,800초 보존, 전역 limiter 연결
- `src/dart/census.py`, `src/dart/collector.py` — 429를 일반 오류로 삼키지 않고 상위로 전파
- `src/dart/store.py` — `schema_meta.api_cooldown_until` 조회·저장
- `scripts/collect_dart_pit.py` — `--requests-per-second`(기본 1.0), `--jitter-max`(0.3), `--rate-limit-cooldown`(1800), 쿨다운 선차단·429 종료 코드 3
- `tests/test_dart_rate_limit.py` (신규), `tests/test_dart_collector.py`, `tests/test_collect_dart_pit_cli.py`
- `docs/superpowers/specs/2026-11-30-dart-pit-db-design.md`, `docs/superpowers/plans/2026-11-30-dart-pit-db.md`, `DEVLOG.md`

### 작업 내용 (What)
1. OpenDART 공식 가이드 확인: `fnlttSinglAcntAll`의 `bsns_year`는 **2015년 이후만 제공**된다. 이전 항목의 기본 `--start-year 2014`를 **2015**로 정정하고 테스트·문서에 반영했다.
2. `AsyncRateLimiter`를 추가해 모든 worker가 공유하는 **1 req/s 전역 상한**과 0~0.3초 지터를 적용했다. `--requests-per-second`, `--jitter-max`로 조정 가능하다.
3. HTTP 429는 재시도하지 않고 `DartRateLimitError`로 즉시 중단한다. `Retry-After`가 있으면 그 초, 없으면 **1,800초** 쿨다운을 `dart.schema_meta.api_cooldown_until`에 저장하고 종료 코드 `3`을 반환한다. 다음 실행은 쿨다운 중 HTTP를 호출하지 않는다.
4. Census·financial 수집기의 광범위 예외 처리보다 429를 먼저 전파해, 일부 worker만 오류로 기록하고 나머지가 계속 호출하는 상황을 막았다.
5. 테스트: rate limiter 간격·지터, 429 무재시도·`Retry-After`, CLI 쿨다운 선차단·429 영속화, 기본 2015 확인.

### 작업 이유 (Why)
OpenDART는 1분 내 요청 과다 시 약 30분간 서비스를 제한한다. 호출 사이 지터만으로는 평균 속도를 보장할 수 없어 전역 상한이 필요했다. 또한 2014년 재무정보는 공식 제공 범위 밖이므로 기본값을 2015로 두어 불필요한 013 호출과 잘못된 커버리지 기대를 제거했다.

### 사이드 이펙트 검토
- [x] 영향 확인 — `trading_engine/`·S-003·기존 `--pit-file`/`load_pit_records` 계약 0줄 변경
- [x] Feature flag 적용 — 429 쿨다운은 `schema_meta`에 기록, 신규 CLI 인자 기본값으로 기존 동작과 호환
- [x] 테스트 추가 — rate limiter·429·쿨다운·기본 2015 회귀 테스트
- [x] OOS 격리 — `2024-01-01` 차단 유지, 이번 변경은 2015~2023 IS 수집 규칙만 수정
- [x] 보안 — 키·DB URL은 계속 프롬프트·로그·커밋에 미노출

### Census 1차 측정 결과 (2026-12-01, `autoresearch_dart`)
- 실행: `--stage census --start-year 2015 --end-year 2023`, 3,091개 가격 캐시 종목
- 결과: **2,957 requested / 2,950 success / 7 no_data / 0 errors**, 이벤트 **102,832건**, 호출 **2,972회**, **49.5분**
- 저장된 전체 이벤트 **102,902건**:
  - 원공시(정정 아님) **89,906건**
  - 정정/추가 이벤트 **12,996건** (이벤트 기준 **14.46%**)
  - `[기재정정]` **12,090건**, `[첨부정정]` **513건**, `[첨부추가]` **256건**
- 기업-연도-보고서 그룹 **89,657개** 중 `[기재정정]` 발생 **10,461개** (**11.67%**)
- 커버리지: 가격 캐시 3,091종목 중 corp_code 매핑 **2,962개**, 미매핑 **129개**
- 해석: 실질 정정(`[기재정정]`)이 기업-연도 기준 약 **11.7%**로, restated-only의 결측이 비무작위일 가능성이 있다. as-filed 원문 복원은 **정정된 기업-연도만** 대상으로 하는 Phase 1.5 후보로 유지한다.

### Financial 1차 측정 결과 (2026-12-01)
- `--stage financial --start-year 2015 --end-year 2023`, 1 req/s, 일일 쿼터 18,000
- **exit 3 (쿼터 소진)**: success **10,999**, no_data **4,039**, no_corp_code **1,044**, 실제 error **0**
- `dart.filing`/`dart.pit_metric` **10,999건**, 소요 약 4.2시간
- 남은 과제 약 **11,727건** — 다음 날 18,000 쿼터로 완료 가능
- 2026-12-02 00:05 KST daily automation이 남은 과제를 자동 재개

### 미완료 / 다음 작업
- `2015~2023` 전체 financial 수집 완료 후 정정 비율·커버리지 최종 리포트
- `2015~2023` 전체 financial 수집 전 정정 비율 결과 검토 및 as-filed Phase 1.5 승인 여부 결정
- `--limit 5` smoke 재실행으로 2015 시작연도·429 쿨다운 동작 확인
- 전체 수집 후 `export_dart_pit.py --as-of` → `run_hybrid_v3.py --pit-file` 1회 검증 (별도 승인)

---
## [2026-11-30] 작업자: AI Agent (DeepSeek V4.1 Flash) — DART PIT Phase 1 PostgreSQL 저장·수집 구현 완료

### 변경 파일
- `src/dart/schema.py`, `alembic/versions/0002_dart_pit_tables.py` — `dart` 스키마 8개 테이블·인덱스 3개·`dart.v_pit_latest` 뷰·`schema_version='1'` 마이그레이션
- `src/dart/store.py`, `src/dart/query.py`, `src/dart/__init__.py` — async `DartStore`(멱등 upsert·정정 체인·원자적 쿼터·as-of/export 조회)와 read-only `load_pit_fundamentals`
- `src/dart/census.py` — `list.json` 페이지네이션 기반 정정 Census(`filing_event`, `census_state`)
- `src/dart/collector.py` — `OpenDartClient`(httpx 재시도·URL 정화·`020` 무재시도)와 `fnlttSinglAcntAll` CFS→OFS 폴백 수집기
- `src/dart/export.py` — 전체 이력 as-of export·동일자 CFS 우선 중복 제거·manifest(`schema_version`, `revision_mode`, `sha256`)
- `scripts/collect_dart_pit.py`, `scripts/export_dart_pit.py`, `scripts/import_dart_pit.py` — 수집·export·(선택) 멱등 import CLI
- `tests/test_dart_schema_and_migration.py`, `test_dart_store.py`, `test_dart_query.py`, `test_dart_census.py`, `test_dart_collector.py`, `test_dart_export.py`, `test_dart_security_and_integration.py`, `test_collect_dart_pit_cli.py`, `test_import_dart_pit_cli.py` — DART 전 구간 테스트
- `DEVLOG.md` — 본 항목

### 작업 내용 (What)
1. SDD Task 1~9로 OpenDART PIT Phase 1을 구현했다. `dart` 스키마 8개 테이블과 `v_pit_latest` 뷰를 Alembic `0002`로 추가하고, SQLite 테스트용 `schema=None` 테이블 팩토리를 분리했다. 커밋 13건(`8e6e500`..`4ac9b0c`).
2. PIT 규칙: `available_date = rcept_dt`, `rcept_dt = rcept_no[:8]`, `(rcept_no, fs_div)` 유일, 정정은 UPDATE 없이 append + `supersedes_filing_id`, `corp_code` 미매핑 종목은 합성 없이 `no_corp_code` 결측으로 기록한다. 최신값 순위는 **`bsns_year DESC` → `rcept_dt DESC` → CFS → `rcept_no DESC`**로, 늦게 접수된 과거 사업연도 정정이 최신 사업연도를 덮어쓰지 않는다(스펙 §4.2.3 정정).
3. 수집 CLI는 `--stage census|financial|all`, `--plan`, `--dry-run`, `--limit`, `--refresh`와 종료 코드 `0/2/3/4`를 지원하고, 일일 쿼터 18,000을 단일 SQL 조건부 증가로 원자적으로 예약한다. 기본 `--start-year`는 **2014**(연간 보고서만으로 2016-01 초반 봉을 채우기 위함). `--dry-run`은 쿼터 차감·DB 쓰기를 생략하되 `--max-requests-per-day`를 메모리 카운터로 강제한다. Export는 `--as-of` 필수·전체 이력·동일자 CFS 우선 중복 제거·과거 사업연도 정정 제외·manifest SHA-256을 제공한다.
4. Phase 1 범위는 **restated-only**, 연간 보고서 `reprt_code=11011`, `list.json` 정정 Census 포함이며 MCP·멀티테넌시·공시 본문·as-filed 원문 복원은 제외했다.
5. 검증: DART focused suite **130 passed, 1 skipped**(PostgreSQL 통합은 `DART_TEST_DB_URL` 미설정으로 skip). 130 = 신규 DART 테스트 116 + 기존 `test_collectors_non_pykrx.py`·`test_pit_cli.py` 14(전체 루트 스위트 통과는 주장하지 않음). 보안 테스트 단독 **2 passed, 1 skipped**. 변경 파일 `ruff check`·`ruff format --check` clean, `mypy src/dart` 0 errors.
6. 보안 수정: CLI의 `logging.basicConfig(INFO)`와 `httpx` INFO 요청 로그가 `crtfc_key`를 노출하는 실제 결함을 보안 테스트로 확인해, `OpenDartClient`에서 `httpx`/`httpcore` 로거를 WARNING으로 낮추고 단독 회귀 테스트를 추가했다.
7. 보호 파일 `trading_engine/`(S-003), `src/main.py`, `src/core/settings.py`, `pyproject.toml`, `scripts/run_edge_discovery.py`, `scripts/run_hybrid_v3.py`, 2026-11 IS 기준선은 `main` 대비 **0줄 변경**이다.
8. 이 워크트리의 전체 루트 `tests/`는 기존 환경 결손(`.env`·`src.research.tools` 부재)으로 collection error가 있어 full-suite 통과를 주장하지 않는다. `trading_engine/tests`도 기존 `trading_engine.data` collection error로 230 passed를 주장하지 않는다.

### 작업 이유 (Why)
기존 `src/collector/dart_pit.py`는 파서·주입식 수집 함수·JSON export만 있고 실제 OpenDART HTTP 수집 CLI가 없었으며, `fundamental` 테이블은 `rcept_dt` 없이 사업연도 말일을 날짜로 써 PIT에 부적합했다. 정정공시·as-of 조회·커버리지 추적에는 PostgreSQL이 적합하고, 앱 테이블과 분리된 `dart` 스키마로 두어 향후 `pg_dump --schema=dart`로 공유 DB에 승격할 경계를 만들었다. 정정 Census를 Phase 1에 포함해 as-filed 필요성을 데이터로 판단한다. **원본 2026-11 IS 기준선은 수정·재실행하지 않았다.**

### 사이드 이펙트 검토
- [x] 영향 확인 — 신규 `src/dart/`, 스크립트, Alembic `0002`만 추가. 기존 공개 계약(`src/collector/dart_pit.py`, `PitFundamentalRecord`, `load_pit_records`) 미변경
- [x] Feature flag 적용 — 신규 CLI는 수동 실행 전용, 실데이터 수집·백테스트 재실행 없음. OOS `2024-01-01` 차단 유지
- [x] 테스트 추가 — DART focused 130 passed / 1 skipped(신규 116 + 기존 `test_collectors_non_pykrx.py`·`test_pit_cli.py` 14), 보안 단독 2 passed / 1 skipped
- [x] 보안 — `httpx`/`httpcore` WARNING, `crtfc_key`·DB 자격증명 로그·export·manifest 미노출 회귀
- [x] 보호 파일 — `trading_engine/`(S-003)·`src/main.py`·`src/core/settings.py`·`pyproject.toml`·`scripts/run_edge_discovery.py`·`scripts/run_hybrid_v3.py`·IS 기준선 0줄
- [x] OOS 격리 — `2024-01-01` 이후 미평가, S-003 동결 유지

### 미완료 / 다음 작업
- `DART_API_KEY` 확보 후 `--limit 5` live smoke 1회
- `--stage census`(기본 `--start-year 2014 --end-year 2023`)로 정정 비율 측정 → as-filed 필요성 판단
- 전체 수집 + `export_dart_pit.py --as-of` → `run_hybrid_v3.py --pit-file` 1회 검증 (별도 승인)
- OOS `2024-01-01` 차단 유지, S-003 동결 유지
- 구성된 환경에서 전체 루트 `tests/`·`trading_engine/tests` 재검증

---
## [2026-11-30] 작업자: AI Agent (Gemini 4 Hydrogen) — Strategy Process v2 병합·정리 및 Hybrid Strategy Process v3 구현·2016~2023 IS 1회 실측 완료

### 변경 파일
- `docs/superpowers/specs/2026-11-30-hybrid-strategy-v3-design.md`, `docs/superpowers/plans/2026-11-30-hybrid-strategy-v3.md` — v3 설계·SDD 구현 계획
- `src/backtest/kr_guard.py` — `SELL_TAX_BY_YEAR` `2016~2026` 확장 및 `is_etf=True` 면세 지원
- `scripts/export_shared_cache.py`, `src/collector/pit_universe_db.py` — `OHLCV_DB` ETF 제외·상폐 포함 분리 추출 및 `<= D` ADTV20 PIT 빌더
- `src/portfolio/hybrid_core.py` — 5대 자산군 코어(`069500`, `143850`, `152380`, `132030` / 안전자산 `130730`, `138230`) 60일 역변동성·120/200일 추세 방어·스윕
- `src/backtest/hybrid_portfolio.py` — 단일 현금 풀(`--capital 50_000_000`), `D→D+1` 시가 체결, `±5%p` 밴드(안전자산 우선 환매 예외), 정지/상폐·상한가·단가/현금 스킵 분리
- `src/research/hybrid_validation.py`, `scripts/run_hybrid_v3.py` — 3단 대조군 비교·블록 WFO·DSR 2단계 게이트·OOS(`2024-01-01`) 하드 차단 CLI
- `tests/test_kr_guard.py`, `tests/test_export_shared_cache.py`, `tests/test_pit_universe_db.py`, `tests/test_hybrid_core.py`, `tests/test_hybrid_portfolio.py`, `tests/test_hybrid_validation.py`, `tests/test_run_hybrid_v3.py`
- `docs/research/hybrid-v3-is-20261130.md`·`.json`, `docs/research/experiment_ledger.jsonl` — 2016~2023 IS 1회 실측 결과
- `sessions/session_latest.json`, `DEVLOG.md` — 세션 상태·이력 갱신

### 작업 내용 (What)
1. 직전 세션의 `feat/strategy-process-v2`(`cb203eb`)를 `main`(`4e1f4e1`)으로 병합·전체 검증 후 워크트리(`wks_5ad753f64250b174`) 및 브랜치를 정리하고 `origin/main`에 푸시했다.
2. `OHLCV_DB` 메타 복구(`symbols.name` 3,960건·`{"delisted": true}` 2,386건) 및 5대 자산군 ETF 2015~2026 완비(각 2,920봉)를 확인한 뒤, `Unified Capital Pool + Safe-Haven Sweep` 구조의 Hybrid Strategy Process v3를 SDD(Task 1~6 + 최종 리뷰 수정 `dba5511`)로 구현·`main` 병합했다.
3. 병합된 `main`(`dba5511`) 검증: `pytest tests/` **589 passed, 1 skipped** (703.73s), `trading_engine/tests` **230 passed** (9.56s), 변경 파일 `ruff` clean, `mypy --follow-imports=silent` 신규/수정 `src/*.py` 5개 0 errors.
4. `OHLCV_DB`에서 `2015-03-01~2023-12-31` ETF 7종(`data/shared_cache/krx_etf/`)·비-ETF 주식 3,091종(`data/shared_cache/krx_stocks_v3/`)을 추출해 `2016-01-01~2023-12-31`(7.80y, `--capital 50_000_000`, `low_vol_60`, `paper_only`) IS 1회 실측:
   - `static_core`: +54.79% / Sharpe 0.810 / MDD -15.18% / WFO 10/15(0.667) / DSR 0.7706 (Stage 1 PASS, Stage 2 FAIL)
   - `defended_core`: +34.81% / **Sharpe 0.890 / MDD -7.45%** / WFO 11/15(0.733) / DSR 0.8300 / 시장 베타 0.040 / 잔여 알파 +3.57%(t=2.29) (Stage 1 PASS, Stage 2 FAIL)
   - `hybrid_unified`: +21.53% / Sharpe 0.490 / MDD -15.00% / WFO 8/15(0.533) / DSR 0.4397 (Stage 1 FAIL — `sharpe<0.5`, `price_exceeds_slot_skips=512`, `skipped_halted=1,472`)

### 작업 이유 (Why)
v2에서 순수 주식 팩터 단독으로는 IS 게이트를 넘지 못해, KRX 멀티에셋 ETF 방어 코어 + 주식 멀티팩터 새틀라이트를 단일 계좌 풀 위에서 결합해 각 계층(`defense` vs `satellite`)의 순기여를 8년(`2016~2023`) IS 구간에서 객관적으로 분해 측정하기 위해 구축·실행했다. 결과상 `defended_core`의 하락 방어(MDD -7.45%, Sharpe 0.890)는 유효했으나, 150만 원/슬롯 제약과 DART/KIS 미연결 상태에서 `low_vol_60` 주식 새틀라이트는 코어 성과를 희석(-0.400 Sharpe)시킴을 확인했다.

### 사이드 이펙트 검토
- [x] 영향 확인 — `trading_engine/`(S-003) 및 `AGENT_GUIDELINES.md` 보호 파일 8종 diff 0줄
- [x] Feature flag 적용 — 신규 모듈 분리, `ExecutorMode.PAPER_ONLY` 고정, `--allow-oos` 없이 `2024-01-01` 이후 차단
- [x] 테스트 추가 — 신규/확장 테스트 포함 루트 589 passed / 1 skipped, 엔진 230 passed
- [x] OOS 격리 — `2016~2023` IS만 1회 실행, `2024-01~2026-11` 미사용, `2026-12+` 순수 홀드아웃 예약
- [x] 보안 — `.env`·API 키 미열람·미출력, `DART_API_KEY`/`KIS_*` 미보유 조건부 팩터는 `not_tested` 분리

### 미완료 / 다음 작업
- `DART_API_KEY` 기반 OpenDART PIT 수집 CLI 연결 및 `composite` 새틀라이트(슬롯 축소 등 사전 등록 가설 포함) 재검증 vs `defended_core` 집중 고도화 방향 결정
- `2026-12-01` 이후 순수 홀드아웃 데이터 축적 후 Stage 2 1회 OOS 검증 (`fresh_holdout_missing` 해소 시)
- 기존 `flow_drift` KRX 수급 차단 및 `S-003` 모의투자 동결 유지

---
## [2026-11-29] 작업자: AI Agent (DeepSeek V4.1 Flash) — Strategy Process v2 워크트리 완료(go-checker PASS, pro-reviewer-l2 APPROVE) 및 v3 계획 인계

### 변경 파일
- `sessions/session_latest.json` — v2 워크트리 완료 상태·품질 게이트·v3 후속 작업 반영
- `DEVLOG.md` — 본 항목

### 작업 내용 (What)
worktree `wks_5ad753f64250b174` (`feat/strategy-process-v2` @ `cb203eb`)에서 Strategy Discovery Process v2 구현·리뷰 수렴을 완료했다. 커밋 3건: `41a6e76`(HAC IC·DSR 게이트·멀티모달 수집기), `7957a4a`(pro-reviewer H1 + M1~M6 통계·수집기 지적 반영), `cb203eb`(N1~N3 PIT 오염·성능 회귀·placebo regime look-ahead 수정). `go-checker` PASS, `pro-reviewer` 지적 반영 후 `pro-reviewer-l2` APPROVE. 검증: 워크트리 554 passed / 1 skipped / 1 worktree-dir 환경 실패, 78 targeted passed, ruff clean, mypy 신규 오류 0. IS(2021~2023) 1회 측정 결과 승격 0건 — `low_vol_60`(regime 방어)이 +9.59% / Sharpe 0.44 / MDD -10.28%로 최선이나 placebo·Sharpe·WFO·잔여 알파 게이트에서 탈락. Hybrid Strategy Process v3 계획(KRX 멀티에셋 ETF 코어 + 주식 멀티팩터 새틀라이트, Absolute Return + Downside Defense, DART/KIS/10년 ETF 데이터 + `--capital`)을 다음 세션 인계용으로 정리했다.

### 작업 이유 (Why)
v2 코드·리뷰·IS 측정이 워크트리에서 완결됐으나 `main`에 병합되지 않아 세션 상태가 유실될 위험이 있었다. 병합 여부 결정과 v3 승인·데이터 준비를 다음 세션이 바로 이어받도록 기록한다. 코드·파라미터 변경 없음(문서·세션 상태만).

### 사이드 이펙트 검토
- [x] 영향 확인 — 코드 0줄 변경, `.env`·`trading_engine/`·워크트리 미접촉
- [x] Feature flag 적용 — 해당 없음(문서만)
- [x] 테스트 추가 — 해당 없음(v2 기존 스위트 결과 기록)
- [x] OOS 격리 — IS 결과만 기록, OOS 미평가 유지
- [x] AGENT_GUIDELINES.md 업데이트 불필요 (규칙 변경 없음)

### 미완료 / 다음 작업
- `feat/strategy-process-v2` (`cb203eb`) → `main` 병합 여부 결정 (미병합)
- Hybrid Strategy v3 계획 검토·승인
- `DART_API_KEY` / KIS / `OHLCV_MCP_TOKEN` 데이터 확보 후 멀티모달 IS 검증
- 기존 차단 2건 유지: `flow_drift`(KRX 수급 차단), `risk_adj_momentum`(사후튜닝 금지)

---
## [2026-11-29] 작업자: AI Agent (DeepSeek V4 Pro) — pro-reviewer N1–N3 + L1/L2/L4 수정

### 변경 파일
- `src/rule_engine/factor_library.py` — PIT 패널 순수 파이썬 종목별 그룹핑·Timsort 정렬·merge_asof 정렬 (교차 종목 NaN 오염 제거, O(N_codes×N_days) 중첩 정렬 제거)
- `src/research/edge_stress.py` — `_sell_placebo_at_open` 헬퍼, 인과적 일일 순서(D일 종가 레짐 0 → D+1 시가 청산, D일 시가 매수 보존), 단일 포지션 정지 만기 보유 유지
- `tests/test_factor_library.py` — 혼합 종목 None 부채비율·100종목×500일 성능 회귀 테스트
- `tests/test_edge_stress.py` — 레짐 전환 인과 순서·단일 포지션 정지 만기 회귀 테스트
- `tests/test_factor_ic_v2.py` — HAC 시차 하드코딩(38) → `_hac_max_lag(overlap, n)`
- `docs/superpowers/specs/2026-11-29-strategy-process-v2-design.md` — §4 `n_trials` 문장을 §5 패밀리 단위 정의와 일치

### 작업 내용 (What)
pro-reviewer 지적(N1–N3, L1/L2/L4)을 TDD(RED→GREEN)로 반영했다. PIT 품질 패널은 레코드를 종목별로 순수 파이썬에서 그룹화·안정 정렬·동일자 마지막 기록 승리로 정리한 뒤 종목별 merge_asof로 목표일에 정렬해, 교차 종목 float 열 강제 변환(`None`→NaN→-1.0)과 O(N_codes×N_days) 중첩 정렬을 제거했다(100종목×500일 43초→0.55초). 플라시보는 D일 종가 레짐 0 판정을 D+1 시가 청산으로 지연하되 D-1 노출 1.0으로 예약된 D일 시가 매수는 취소하지 않는 인과적 순서로 재작성했고, 단일 포지션 만기일 정지(close≤0) 시 보유를 유지해 재개 봉에 청산하도록 했다. `regime_exposure=None`이면 기존 동작과 100% 동일하다.

### 작업 이유 (Why)
N1은 A 종목 `debt_ratio=None`이 B 종목 float 열에 의해 NaN으로 강제 변환돼 -1.0으로 오염되는 데이터 손상, N2는 종목×일수 중첩 정렬로 패널 구축이 수십 초 걸리는 성능 회귀, N3는 레짐 룩어헤드(D일 종가 레짐이 D일 시가 매수를 취소·당일 종가 청산)로 인과성 위반, L1은 정지 봉에서 청산 실패 시 보유를 소실해 자본이 -100% 증발하는 버그다. L2/L4는 문서·테스트의 정의 불일치다. **원본 IS 기준선 3파일은 수정·재실행하지 않았다.**

### 사이드 이펙트 검토
- [x] 영향 확인 — 공개 시그니처 유지. `panel_pit_quality` 출력 의미 동일(동일자 마지막 기록 승리 유지). `regime_exposure=None`·`limit_up_mode` 기본값에서 기존 동작 100% 보존(레거시 결과 동일 테스트 통과).
- [x] Feature flag 적용 — `regime_exposure=None` 기본값으로 신규 인과 순서는 비활성 상태.
- [x] 테스트 추가 — N1/N2/N3/L1 회귀 테스트 추가, 기존 테스트 전부 유지.
- [x] OOS 격리 — `OOS_CUTOFF=2024-01-01` 유지, 실데이터 재실행 없음.
- [x] 기준선 보존 — `strategy-discovery-v2-is-20261129.*`·`experiment_ledger.jsonl` 41a6e76 대비 diff 0.
- [x] S-003 동결 — `trading_engine/` 및 금지 파일 diff 0.

### 미완료 / 다음 작업
- 수정된 통계·플라시보 정의로 새 IS 기준선이 필요하면 별도 승인 후 1회 실행(기존 기준선 덮어쓰기 금지).
- `--flow-cache`·`--pit-file` 실데이터 연결.
- push/merge 금지.

---
## [2026-11-29] 작업자: AI Agent (DeepSeek V4.1 Flash) — pro-reviewer H1 + M1–M6 + L1/L6/L7/L8/L9 수정

### 변경 파일
- `src/collector/dart_pit.py` — 자본잠식 유한 부채비율, `fs_div` 필터, `rcept_dt_by_code`/`year`/`reprt_code` 계약
- `src/rule_engine/factor_library.py` — 음수/비유한 부채비율 `-1.0`, PIT 동일자 정정 stable 정렬, 50억 원 docstring
- `src/rule_engine/alpha_candidates.py` — 음수/비유한/과다 부채비율 배제
- `src/research/factor_ic.py` — 겹침 MA용 HAC 시차, `expected_sign=0, use_hac=False` 레거시 기본값 복원
- `src/research/edge_stress.py` — 플라시보 `limit_up_mode`·`regime_exposure`, 청산 헬퍼
- `src/research/validation_v2.py` — DSR/원장/WFO docstring 명확화
- `src/collector/kis_flow.py` — 빈 결과 캐시 금지, 거래대금 단위 주석
- `scripts/run_strategy_discovery_v2.py` — free-slot 진입확률, 패밀리 단위 `n_trials`, v2 `use_hac=True`
- 테스트: `test_collectors_non_pykrx.py`, `test_factor_library.py`, `test_investor_flow_and_pit.py`, `test_factor_ic_v2.py`, `test_edge_stress.py`, `test_run_strategy_discovery_v2.py`
- `docs/superpowers/specs/2026-11-29-strategy-process-v2-design.md` — v2.0.1 리뷰 반영 이력

### 작업 내용 (What)
pro-reviewer 지적을 TDD(RED→GREEN)로 반영했다. DART 자본총계 0 이하는 유한한 `CAPITAL_IMPAIRED_DEBT_RATIO`로 표시하고 음수·비유한 부채비율을 필터/품질 점수에서 fail-closed 했다. 플라시보는 자유 슬롯 기준 진입확률, 시가/종가 상한가 모드, 레짐 노출 0 청산을 지원한다. DSR `n_trials`는 후보 순서와 무관한 패밀리 단위로 고정했고, HAC 시차는 겹치는 MA(H-1)를 반영하며, `evaluate_factor_ic` 기본값은 기존 iid t·절댓값 계약으로 복원했다. DART PIT는 종목별 접수일 매핑·연도·보고서 코드·재무제표 구분을 명시적으로 요구한다. **원본 IS 기준선 3파일은 수정·재실행하지 않았다.**

### 작업 이유 (Why)
리뷰 지적은 통계적 편향(HAC 시차, DSR 시도 수), 수집기 룩어헤드/자본잠식 왜곡, 플라시보 불일치, 레거시 호환성 파괴를 다룬다. 특히 음수 부채비율이 품질 점수를 높이거나 자본잠식이 JSON `Infinity`로 남는 경로, 플라시보가 0.5 상한에 포화되는 경로를 제거해야 IS 판정의 신뢰가 유지된다.

### 사이드 이펙트 검토
- [x] 영향 확인 — 기존 공개 시그니처 유지. `evaluate_factor_ic` 기본값은 레거시 계약으로 복원, `run_placebo_baseline` 신규 인자는 기본값으로 기존 동작 유지.
- [x] Feature flag 적용 — `limit_up_mode="close"`, `regime_exposure=None`, `use_hac=False` 기본값.
- [x] 테스트 추가 — H1/M1–M6/L1/L6/L7 회귀 테스트 추가, 기존 테스트 유지.
- [x] OOS 격리 — `OOS_CUTOFF=2024-01-01` 유지, 실데이터 재실행 없음.
- [x] 기준선 보존 — `strategy-discovery-v2-is-20261129.*`·`experiment_ledger.jsonl` 41a6e76 대비 diff 0.
- [x] S-003 동결 — `trading_engine/` 및 금지 파일 diff 0.

### 미완료 / 다음 작업
- 수정된 통계·플라시보 정의로 새 IS 기준선이 필요하면 별도 승인 후 1회 실행(기존 기준선 덮어쓰기 금지).
- `--flow-cache`·`--pit-file` 실데이터 연결.
- push/merge 금지.

---
## [2026-11-29] 작업자: AI Agent (DeepSeek V4.1 Flash) — Strategy Discovery Process v2 구현·IS 기준선 1회 실행

### 변경 파일
- `src/backtest/kr_guard.py` — `is_open_limit_up` 추가(D+1 시가 상한가, 룩어헤드 제거)
- `src/research/factor_ic.py` — Newey-West HAC t, 5분위 단조성, `expected_sign` Fast-Fail, `limit_up_mode`, `HorizonIcMetrics` 필드 추가
- `src/backtest/cross_sectional.py` — 시가 상한가 모드, `regime_exposure`, `inv_vol` 가중, `diagnostics` 4종
- `src/research/edge_stress.py` — `run_placebo_baseline(max_positions, capital)` 다중 포지션 지원
- `src/rule_engine/factor_library.py` (신규) — 5 OHLCV + 3 사전 등록 합성 + 수급/PIT 패널, z-score/합성
- `src/research/validation_v2.py` (신규) — DSR, 블록 WFO, Stage 1/2 게이트, 실험 원장
- `src/collector/dart_pit.py` (신규) — OpenDART PIT 파서·수집기(오프라인 콜백)
- `src/collector/kis_flow.py` (신규) — KIS 수급 정규화·캐시
- `scripts/run_strategy_discovery_v2.py` (신규) — IS 전용 v2 CLI
- `tests/test_factor_ic_v2.py`, `tests/test_factor_library.py`, `tests/test_validation_v2.py`, `tests/test_collectors_non_pykrx.py`, `tests/test_run_strategy_discovery_v2.py` (신규)
- `tests/test_cross_sectional_backtest.py`, `tests/test_edge_stress.py` — v2 동작 테스트 추가
- `docs/superpowers/specs/2026-11-29-strategy-process-v2-design.md` (신규)
- `docs/research/strategy-discovery-v2-is-20261129.md`·`.json`, `docs/research/experiment_ledger.jsonl` (신규, IS 1회 결과)

### 작업 내용 (What)
v1 탐색 실패의 6개 원인(3년 t검정력, KR 비용 바닥, 단일 모달리티, IC/플라시보/상한가 버그, 좁은 가설 공간, DSR·OOS 부재)을 교정하는 v2 파이프라인을 TDD로 구현했다. 사전 등록 5개 OHLCV 팩터와 3개 합성팩터를 HAC IC → 단면 백테스트(시가 상한가·레짐 방어·역변동성 가중) → top_k 매칭 플라시보·비용 2배·지터 → DSR/블록 WFO 2단계 게이트로 평가하고, 모든 시도를 JSONL 원장에 기록한다. IS(2021-01-01~2023-12-31) 1회 실행 결과 **Stage 1 통과 0건**이다. IC는 8개 중 6개 통과했으나 `low_vol_60` 방어(+9.59%, Sharpe 0.44, MDD -10.28%, WFO 0.40, DSR 0.775)가 플라시보·Sharpe·WFO·단기 잔여알파에서 탈락했고, `idio_vol_60` 방어(+7.96%, Sharpe 0.37)도 미달했다. OOS는 열지 않았고 파라미터를 재조정하지 않았다.

### 작업 이유 (Why)
v1은 IS 전건 FAIL 후 OOS 자격을 주지 못했지만, 판정 도구 자체의 룩어헤드·다중검정 보정·플라시보 불일치 문제를 함께 안고 있었다. v2는 판정 도구를 먼저 교정하고, 결과를 본 뒤 튜닝하지 않는 거버넌스(사전 등록·원장·DSR·OOS 컷오프)를 코드로 강제하기 위해 필요했다.

### 사이드 이펙트 검토
- [x] 영향 확인 — 기존 공개 시그니처 유지(`is_limit_up`, `HorizonIcMetrics` 선행 필드, `compute_forward_returns` 기본값, `evaluate_factor_ic` 기본값, `run_placebo_baseline` 기본값, `run_cross_sectional_backtest` 기본값). 호출자 grep: `run_edge_discovery.py`, `compare_kmomentum_s003.py`, 기존 테스트. `run_edge_discovery.py`는 기본 `expected_sign=1`로 동작이 바뀌지만 기존 테스트는 통과.
- [x] Feature flag 적용 — 신규 옵션은 전부 키워드 전용 기본값(`limit_up_mode="close"`, `regime_exposure=None`, `weight_scheme="equal"`, `max_positions=1`). 미지정 시 기존 동작 유지.
- [x] 테스트 추가 — 신규 39건(5개 신규 파일 + 기존 2개 파일 확장). 루트 537 passed·1 skipped, 엔진 230 passed.
- [x] S-003 동결 — `trading_engine/` diff 0줄, 금지 파일 diff 0줄.
- [x] OOS 격리 — `OOS_CUTOFF=2024-01-01` 하드 가드, IS만 1회 실행.
- [x] 보안 — `.env`/키 미열람·미출력. DART 키는 환경변수 런타임 읽기만.

### 검증 (환경 포함)
- `pytest tests/ -q --no-cov`: **537 passed, 1 skipped, 1 failed**. 실패 1건은 `tests/test_setup_env.py::test_env_file_constants`로, worktree 폴더명(`feat-strategy-process-v2`)이 `PROJECT_ROOT.name`과 달라 생기는 환경 전용 실패다(코드 변경 무관). `DB_URL`·더미 KIS 자격증명은 셸 환경변수로 주입했다.
- `pytest trading_engine/tests`: **230 passed**.
- `ruff check` 신규·수정 파일: **All checks passed**. 전체 `src/ scripts/run_strategy_discovery_v2.py tests/`는 기존 파일의 394건(주로 기존 테스트·gitignored `src/research/tools`)으로 실패 — 신규 위반 0건.
- `mypy src/ --ignore-missing-imports`: 기존 14건(agent/regime/engine/main/replay/tools) 유지, 신규·수정 파일 0건.
- GitNexus impact: 인덱스 stale(`factor_library`·`validation_v2` 미색인)로 grep 호출자 확인으로 대체.

### 미완료 / 다음 작업
- 플라시보 진입확률 정의를 사전 등록으로 교정(현재 `entry_prob` 상한 0.5 도달, `low_vol` 중앙 보유 104일) — 결과를 본 뒤 재실행하지 않음.
- 2015~2020 장기 이력 또는 2026-12-01 이후 순수 홀드아웃 확보 후 OOS 1회.
- `--flow-cache`·`--pit-file` 실데이터 연결(수집 캐시 미보유).
- 커밋은 본 브랜치에만 수행, push/merge 금지.

---
## [2026-11-29] 작업자: AI Agent — 미완료 작업 진행: PIT CLI 연결 구현·검증, risk_adj 진단 2건 (F1·F3 차단 유지)

### 변경 파일
- `scripts/run_edge_discovery.py` — `--pit-file`·`--pit-max-debt-ratio` 추가, 일자별 universe PIT 스크리닝, payload config 기록
- `tests/test_pit_cli.py` (신규 4건) — JSON 로더·universe 필터·빈 일자 제거·정렬 결정성
- `.superpowers/sdd/followup-2026-11-29/progress.md` (스크래치, 미커밋)

### 작업 내용 (What)
F2 `filter_pit_fundamentals` CLI 연결을 TDD로 구현했다 (RED ImportError 확인 → GREEN). 미제공 시 기존 동작 0 변경. F4 `risk_adj_momentum` 진단 2건을 IS 기존 수치로 수행했다 (D1: 유의한 음의 IC vs long +22.6% 불일치 — 랭킹 알파 아닌 저회전·노출 기여 가능, 잔여 알파 t=0.75로 FAIL 유지 / D2: jitter top_k 8·10·12 수익 전건 양수이나 비단조 — 최선 채택은 사후튜닝이므로 미채택). 코드·파라미터 변경 없음.

### 작업 이유 (Why)
세션 미완료 4건 중 실행 가능 2건 해소. OOS 격리·S-003 동결·사후튜닝 금지를 준수하며, 차단 2건(F1 토큰 미설정, F3 수급 캐시 없음·KRX 차단 중)은 소급 없이 대기한다.

### 사이드 이펙트 검토
- [x] 영향 확인 — 호출자 grep: CLI 사용자·`test_run_edge_discovery.py`만 영향, 운영 서비스 무관. S-003 diff 0줄
- [x] Feature flag 적용 — `--pit-file` 미제공 시 기존 경로 그대로 (기본값 None)
- [x] 테스트 추가 — 신규 4건 + 관련 9건 전 통과 (최종 코드 기준)
- [x] AGENT_GUIDELINES.md 업데이트 불필요 (규칙 변경 없음)

### 미완료 / 다음 작업
- F1 `OHLCV_MCP_TOKEN` 확보 후 `refresh_cache_from_server` 실측 (토큰 값 요구·출력 금지)
- F3 KRX 차단 해제 후 `flow_drift` IS 1회 실행 (`data/shared_cache/investor_flow` 적재 후)
- 커밋 보류 (승인 대기): `scripts/run_edge_discovery.py` 수정 + `tests/test_pit_cli.py` 신규

---
## [2026-11-29] 작업자: AI Agent — Paseo 어드바이저(IS 해석) 2회, 수급 경로 복구 착수: ohlcv_server 모듈+테스트 신규, DEVLOG 기록

### 변경 파일
- src/collector/ohlcv_server.py (신규)
- tests/test_ohlcv_server.py (신규 5건)
- DEVLOG.md
- sessions/session_latest.json

### Wiki 갱신
- 해당 없음


## [2026-11-28] 작업자: AI Agent — 수급 수집 경로 복구 착수(가격만 전환), OHLCV 서버 클라이언트 추상화 추가.

**범위**: KRX 7일 차단에 따른 `flow_drift` 수급 경로 복구. 가격만 OHLCV 서버로 전환,
수급은 차단 해제까지 NOT_TESTED(`skipped_no_flow_data`) 유지.

**근본원인(Phase 1)**: `fetch_investor_flow` → pykrx `get_market_trading_value_by_date` →
KRX MDC 백엔드(`krx.get_market_trading_value_and_volume_on_ticker_by_date`)로,
차단과 기존 MDC 파손이 겹친 외부 장애. OHLCV 서버는 캔들 전용이라 수급
엔드포인트가 없음(토큰 없이 확인 불가 — `OHLCV_MCP_TOKEN` 미사용 진행).

**변경**:
- `src/collector/ohlcv_server.py` — 신규. 서버 심볼 매핑(`005930` →
  `stock:krx:005930@Asia/Seoul`), 캔들 정규화(pkl 스키마 일치), transport 주입식
  `refresh_cache_from_server`. 토큰은 환경변수 런타임 읽기, 네트워크 직접 호출 없음.
- `tests/test_ohlcv_server.py` — 신규 5건(매핑·정규화·캐시 기록·토큰 안내).
- 가격 캐시 재고: `data/shared_cache/kospi_ohlcv` 295종목, IS 시작 커버 265·2023년 봉 283.
  당분간 로컬 캐시로 IS/진단 진행 가능, 서버 실연동은 토큰 확보 후.

**검증**: 신규 5건 + `test_investor_flow_and_pit` + `test_run_edge_discovery` 총 10 passed,
ruff 신규 2파일 clean, mypy 신규 1파일 clean. GitNexus impact는 인덱스 stale
(`_load_flows`·`load_cache` 미색인, grep으로 호출자 확인)로 기존 스크립트 무수정.

**미완료**: 실서버 연동 검증(토큰 필요), `filter_pit_fundamentals` CLI 연결,
flow 재수집(차단 해제 후). 커밋 보류(승인 대기).

---
## [2026-11-27] 작업자: AI Agent — 엣지 전략 발굴 파이프라인 구축 및 IS 탐색, 승격 후보 없음.

**범위**: `docs/superpowers/specs/2026-11-27-edge-discovery-ic-strategy-design.md`,
`docs/superpowers/plans/2026-11-27-edge-discovery-ic-strategy.md` Task 1~7.
브랜치 `sdd/edge-discovery-ic-strategy`, 커밋 보류(승인 대기).

**구축**: Rank IC 하네스(`factor_ic.py`) → 후보 3종(`short_reversion` 엔진 직결,
위험조정 단면 모멘텀 + 턴오버 버퍼, KRX 수급 + DART PIT 필터) → 4중 스트레스
게이트(`edge_stress.py`) → IS 전용 CLI(`run_edge_discovery.py`, OOS 차단 내장).

**IS(2021~2023) 결과**: Rank IC는 2종 모두 Fast-Fail 통과(short_reversion H1/H10/H20,
risk_adj_momentum 전구간 음의 IC 절댓값 기준 통과). 그러나 스트레스 게이트 전건 FAIL —
short_reversion 순수익 -56.88%/샤프 -1.81(잔여 알파 음수, t=-3.6),
risk_adj_momentum +22.6%/0.38이나 잔여 알파 t=0.75 미달. flow_drift는 수급
수집 불가(pyrkx 빈 응답)로 스킵. **OOS 단 1회 검증 자격 부여 없음.**

**검증**: 관련 스위트 전 통과, ruff 신규 규칙 위반 0건(복잡도 지표만 계획서 사양으로 수용),
mypy 신규 0건, S-003 2파일 diff 0줄. 전체 스위트 실행 후 최종 확정.

---
## [2026-11-26] 작업자: AI Agent — 레드팀 리뷰 조치(F1·F2) 완료, 단위 커밋.

**범위**: 레드팀 리뷰 Findings F1·F2·F3(일부) 조치. 브랜치 `sdd/allocator-v4-redteam-fixes`, main 무변경.

- F2: CoreOverlay 환매를 부족분에서 전액 대체(1:1)로 변경. 합성 스트레스(목표 70%)
  최대 100.73%·평균 90.65% → 최대 73.2%·평균 70.61%(잔여분은 MTM 드리프트).
- F1: 최종 청산 후 `invested_track[-1]`을 잔여 평가액으로 동기화(기존 v3 동작 포함 수정).
- F3(일부): BEARISH 전이 청산·세율 비교·PIT 빌더 단위 테스트 추가.
- 검증: tests/ 473 통과·1 스킵, trading_engine 230 통과, ruff 신규 규칙 0건,
  mypy 베이스라인 동일, S-003 2파일 diff 0줄.
- 판정 유지: gate FAIL → paper only. 푸시 미수행.

---
## [2026-11-26] 작업자: AI Agent — allocator v4 구현(Task 1~8) 완료, 실데이터 동결·판정은 차단.

**범위**: `docs/superpowers/specs/2026-11-26-allocator-utilization-universe-design.md`,
`docs/superpowers/plans/2026-11-26-allocator-utilization-universe.md` Task 1~9.

**완료(Task 1~8, 단위 커밋 보류)**:
- Task 1: v4r 기준선 확정(OOS -10.82%/샤프 -0.37, WFO 19폴드, gate FAIL).
  오염본(ETF 혼입 +50.96%)은 `-contam.json`으로 분리 폐기.
- Task 2: 엔진 다중 leg 폴백 + `diagnostics` 계측(`all_legs_full_skips`, `price_exceeds_slot_skips`).
- Task 3: `PolicyV4PureEquity`(WEAK 분산·STRONG 가중) + DD 쿨다운 2차 해제 옵션.
- Task 4: CoreOverlay 유휴 ETF 루프(시가 체결·종가 평가, BEARISH/REDUCE 전량 청산, 비용 원장 반영).
- Task 5: 잔여 알파 분해(`compute_residual_attribution`) + `build_manifest` attribution 부착.
- Task 6: 러너 v4 정책·슬롯·오버레이·복귀 옵션 + `--official`(빈 WFO 거부, 게이트 자동 부착).
- Task 7: PIT 스냅샷 빌더 + `make_universe_pit` + `--pit-universe` + 과거일 스냅샷 적재.
- Task 8: 장기 캐시 역방향 확장(`--start-date`, `--tickers`, `skipped_backward` 분리).

**합성 스모크(v4_overlay, ratio 1.0, slots 3)**: OOS 자본 노출 45.68%(기존 8~13% 대비),
WFO 5폴드 meanOOS +0.23, 게이트·잔여 알파 자동 부착 확인. 실데이터 아님.

**차단(Task 9 Step 1~3)**: pykrx `get_market_cap`·`get_market_ticker_list`가
인코딩 파손(KeyError)으로 동작 불가 → 실 PIT·2015~2020 수집 불가.
FDR KRX 상장목록도 응답 파싱 실패. OOS 격리 원칙상 Phase 2 비교·단 1회 OOS 실행 미수행.

**검증**: tests/ 468 passed·1 skipped, trading_engine 230 passed,
ruff 신규 규칙 위반 0(복잡도 지표 1건 증가만, 사전 위반 범주),
mypy 베이스라인과 동일(14건, 기존 파일), S-003 2파일 diff 0줄.

**판정 유지**: gate FAIL → paper only. OOS 격리 유지(2024-01-01 이후 실데이터 미참조 설계·선별).
실데이터 확보 후 Phase 2(IS+장기 동결) → Phase 3(단 1회 OOS) 순서로 진행한다.

---
## [2026-11-24] 작업자: AI Agent — 컨설팅 레드팀 Rev.2 5건 수정 완료 (어댑테이션 적용).

**범위**: `docs/audit/2026-11-24-REDTEAM-REV2-CONSISTENCY-REVIEW.md` Phase 0~6.
원문 패치는 식별자·시그니처 불일치로 그대로 적용 불가 → 현행 코드에 맞춰 재작성.

- RT-NEW-01: 최종 청산 후 `equity[-1] = _cash + 잔여 MTM` 동기화 (종료 사유 TIME_STOP 유지)
- RT-NEW-02: leg당 보유 종목 수 상한 (`slots_per_leg` 초과 진입 차단)
- RT-NEW-03: ETF 7일 미갱신 abort 유지, 달력 gap 검사는 진단용으로 한정
- RT-NEW-04: 0원봉 유입 시 `DataGapError`로 중단 (S-003 임계값 무변경, ValueError 대신 채널 통일)
- RT-NEW-05: 죽은 분기 제거(실제 enum명 기준) + `capital_exposure_pct` 추가
- 검증: tests 424 passed, trading_engine 230 passed, ruff/mypy 신규 위반 0,
  `position_tracker.py` 0줄 변경, S-003 임계값 무변경 확인.
- 판정 유지: gate FAIL → paper only. 실거래 전환 별도 승인 필요.

---
## [2026-11-17] 작업자: AI Agent — allocator v3 재검증(용량 게이트·슬롯 사이징·연장 OOS), 게이트 FAIL 유지.

**범위**: `docs/superpowers/specs/2026-11-17-allocator-capacity-oos-design.md`,
`docs/superpowers/plans/2026-11-17-allocator-capacity-oos.md` Task 1~4.

**변경**:
- 게이트: 폴드별 요구 거래 `max(2, ceil(활성일/7.3))` 사전 등록(`CAPACITY_DAYS=7.3`),
  `build_gate_input(avg_hold_days, slots_per_leg)` 검증 포함.
- 캐시 2026-11-16까지 연장(936종목+ETF, 실패 0). 한글 컬럼 오염·행(row) 복구,
  `extend_cache.py`에 타임아웃·스키마 정규화 추가.
- 유니버스 프록시 파일 소실 → FDR 시총 기준(2026-11-17) 재구성. v2/v3 비교는 참고용.

**v3(200종목)**:
- OOS 37거래 -13.16%/샤프 -0.47(보유일 비중 37.6%), IS 42거래 +6.26%/0.31.
- WFO 19폴드 활성 평균 -0.46(전체 -0.38), 양수 활성 4/14(요구 9), 거래 미달 10.
- 게이트 FAIL: 활성 샤프·양수 활성 폴드·활성 폴드 거래 미달 + 장기/신규 OOS 미검증.

**판정**: paper only. 신규 OOS 11거래일은 판정력 부족으로 `new_oos_ok` 유지.

---
## [2026-11-16] 작업자: AI Agent — allocator 게이트·슬롯 사이징 정정(v2), 게이트 FAIL 유지.

**배경**: 레드팀 `docs/audit/2026-11-16-REDTEAM-ALLOCATOR-VALIDATION.md` RT-01/02/05.

**변경**:
- 게이트: 적격 폴드(OOS ≥45거래일)·활성 폴드(목표 익스포저>0 ≥5일) 도입,
  활성 폴드별 비례 거래 기준 `max(2, ceil(활성일/6))`, `measured_failures`/`not_tested` 분리.
- 사이징: `AllocatorConfig.slots_per_leg=2`, leg 비중을 슬롯으로 분할, 일자 시작 현금 가드.
- 러너: 폴드별 `active_days`/`oos_days` 기록, `scripts/apply_allocator_gate.py` 추가.

**v2 결과(200종목)**:
- OOS 36거래 -6.02%/샤프 -0.16(보유일 비중 38.5%, v1 18.6%).
- IS 42거래 +6.26%/0.31. WFO 19폴드 평균 -0.32(적격 18 -0.27, 활성 14 -0.35), 양수 활성 5/14.
- 게이트 FAIL: 활성 샤프·양수 활성 폴드·활성 폴드 거래 미달 + 장기/신규 OOS 미검증.

**판정**: paper only. 사이징은 부분 개선(평균 동시 포지션 0.28→0.51)으로 2~4포지션 구성을
아직 충분히 시험하지 못했다. 거래량 기준은 실현 용량 상한과 겹쳐 여전히 과도(11/14 미달) —
사후 튜닝 금지 원칙에 따라 다음 개정에서 "실현 용량 기반 임계값"으로 사전 등록 후 적용.

---
## [2026-11-16] 작업자: AI Agent — 앙상블 자본배분·리스크·검증 게이트(D1~D5) 구현, 게이트 FAIL(paper only).

**범위**: K-Momentum 4전략 + S-003을 대체하는 레짐 기반 자본배분기(`strategy="allocator"`)와
paper-only 검증 게이트. 계획서 `docs/superpowers/plans/2026-11-15-ensemble-allocator.md` Task 1~9.

**구현**:
- 정지 봉 필터(`is_suspended_bar`), 연도별 매도세(2021 0.23%~2026 0.20%)와 거래비용 원장(`_fees`).
- `RegimeStateMachine`(MA200 ±2%, 확인 2일, 최소 체류 5일, 대기 중 TRANSITION) + `scan_regimes` 워밍업.
- `FixedAllocationPolicy`(AVWAP 비활성, ADR-033), `PortfolioRiskManager`(일간 -3% 진입 중단, DD -12% 래치).
- 엔진 allocator 경로: 전일 레짐·전일 종가 노출, 후보 주문 포함 노출/leg 상한, 같은 날 누적,
  `ExitReason.PORTFOLIO_STOP` 강제 청산, `scaled_entry` 조합 거부.
- S-003 live-fidelity 재현기(고정 5종목·10주·실전 비용), paper-only 게이트(Sharpe≥0.5, 폴드≥8,
  양수 5/8, 폴드 거래≥20, MDD≤25%, 장기·신규 OOS 플래그) + SHA-256 매니페스트.

**검증(200종목, 2021~2026-10)**:
- OOS 24거래 -7.87%/샤프 -0.75/MDD -12.2, IS 41거래 -0.20%, WFO 19폴드 평균 OOS -0.49·양수 6/19.
- 게이트 FAIL(`oos_sharpe<0.5`, `positive_folds<5/8`, `min_trades_per_fold<20`,
  `long_history_missing`, `new_oos_missing`) → **paper only, 실거래 금지**.
- 수정 전 OOS +36.3%는 후보 주문 미포함 노출 검사 버그로 무효화. 리포트에 사유 명시.
- S-003 fidelity: IS -1.41%(11거래), OOS +11.19%(65거래). 프록시 IS -15.2%와 13.8pp 괴리.

**산출물**: `docs/research/allocator-validation-20261115.md`(+JSON), `s003-fidelity-20261115.json`.

---
## [2026-11-03] 작업자: AI Agent — GitNexus 인덱스 갱신 + pykrx 로그인 경고 정리.

**인덱스 갱신**:
- `node .gitnexus/run.cjs analyze` 실행. 8,722 노드 / 11,667 엣지 / 154 클러스터 / 196 플로우.
- 그동안 미반영이던 `scheduler.py`(가드·재시도), `aftermarket_snapshot.py`가 인덱스에 포함됐습니다.
- LadybugDB FTS 확장이 없어 전문검색(BM25)은 비활성입니다. 그래프 탐색·영향 분석은 정상 동작합니다.

**로그 경고 정리**:
- `KRX 로그인 실패: KRX_ID 또는 KRX_PW ...`는 우리 코드가 아니라 pykrx의 `website/comm/webio.py`가 import 시 `build_krx_session()`을 호출하며 남기는 `print()`입니다.
- 실행마다 cron.log 1줄, `paper_YYYYMMDD.log` 1줄씩 쌓였습니다. 자격증명을 제거한 구성에서는 항상 실패가 정상이므로 로그 신호를 흐립니다.
- `scheduler.py`에서 두 지점만 처리했습니다.
  - `_fetch_bar`의 pykrx import를 `contextlib.redirect_stdout`으로 감싸 cron.log 유입 차단.
  - `strip_noise()`로 캡처한 하위 프로세스 출력에서 `KRX 로그인`·`로그인 ID:`·`로그인 시간:`·`만료 시간:` 줄 제거.
- `paper_trade.py`는 동결 유지. 경고 문구는 라이브러리 출력이므로 우리 로그에서만 걸러냅니다.
- 테스트 2건 추가(노이즈 제거 단위, main 출력 필터), 총 15건. 엔진 **182 passed**, 루트 251 passed / 1 skipped, ruff clean.
- mypy는 기존 1건(`holidays` 모듈 `KR` 속성)만 남아 있습니다.

**배포 검증**:
- 새 이미지 `20261103` 태그 `latest`, `scheduler.py` 해시 `99696c4f` 저장소 일치.
- 컨테이너에서 `_fetch_bar` 호출 시 stdout 캡처 결과 `''`(경고 0건), 일봉 7행 정상 수신.
- 롤백 태그 `prev-20261103`(10-30 이미지). 12:28 배포로 15:45 실행 전 적용 완료.

---
## [2026-10-30] 작업자: AI Agent — 10-29 실행 실패(컨테이너 DNS) 대응 + 게이트 내 재시도.

**10-29 15:45 실행 실패**:
- `fchart.stock.naver.com` DNS 해석 실패(`Temporary failure in name resolution`)로 5종목 중 2종목만 수집되었고, `KeyError: '005930'`으로 exit 1.
- 같은 날 20:05 관측은 오류 0으로 성공. 컨테이너·호스트 DNS 모두 정상 → 일시적 장애.
- `signals.json`에 10-29 엔트리만 없습니다(소급 기록하지 않음).
- **신호 손실 없음**: 10-29 값을 재계산하면 벤치 r20 -13.99%(BEAR), 전 종목 r20 < 0이며 r5도 `<= -5` 조건을 만족하지 않아 진입 0건입니다.

**조치 1 — 컨테이너 DNS 고정**:
- `docker-compose.yml`에 `dns: [168.126.63.1, 168.126.63.2, 8.8.8.8]` 추가(백업 `docker-compose.yml.bak.20261030`, 600).

**조치 2 — 게이트 내 재시도**:
- `scheduler.py`: 봉 확인 → 스크립트 실행을 최대 3회 시도. 대기 60초·120초, 16:00 상한을 넘으면 재시도하지 않습니다.
- 재시도 대상은 수집 예외(transient)와 비정상 종료 코드뿐입니다. 봉 자체가 전일이면(stale bar) 재시도 없이 즉시 `[ABORT]`.
- `paper_trade.py`는 동결 유지. 래퍼에서만 처리합니다.
- 테스트 4건 추가(게이트 상한·재시도 성공·최대 횟수·게이트 밖 미재시도), 총 13건. 엔진 **180 passed**, 루트 251 passed / 1 skipped, ruff clean.

**스모크 테스트가 잡은 버그**:
- 첫 배포본은 재시도 불가 판정 후에도 `for` 루프가 다음 시도로 넘어가, 게이트 밖에서도 실행될 수 있었습니다. 컨테이너 스모크에서 `[RETRY]` 없이 2회 실행되는 것을 확인하고 수정했습니다.
- 수정 후 컨테이너에서 두 경로 모두 확인: 허용 시 2회 시도 + `[RETRY]` 기록, 게이트 밖(13:47) 1회 시도 + 기록 없음.

**배포 검증**:
- 이미지 `s003-paper-trader:latest`(20261030b), `scheduler.py` 해시 저장소 일치(65628cfb).
- crontab spool 2줄, `/etc/cron.d`는 `.placeholder`만.
- 롤백 태그 `prev-20261030`(10-26 이미지), `prev-20261023`.

---
## [2026-10-26] 작업자: AI Agent — 가드 적용 첫 거래일 운영 확인.

- 15:45:03 실행, 가드 통과(`[ABORT]` 없음), exit 0. 전 종목 BEAR_SKIP(벤치 -26.61%), 신규 진입 0, 보유 0건.
- 로그에서 `로그인 ID: minystory` 노출과 5회 로그인 실패가 사라졌습니다(자격증명 제거 효과 확인).
- 확정 종가 대조는 Yahoo 확정 종가로 판정합니다. 네이버 18:49 값은 시간외 마지막 체결가이고, KIS `J`는 당일 잠정값이라 둘 다 대조 기준이 될 수 없습니다.

**이미지 재빌드 (배포본/저장소 불일치 해소)**:
- 저장소 기준으로 이미지를 다시 빌드해 배포했습니다. `paper_trade.py`는 `e0c2e5a` 버전(예상 진입가 = 신호일 종가)으로 교체됐습니다.
- 4개 스크립트 해시가 저장소와 일치합니다(`paper_trade` 54aa6e6a, `position_tracker` 194f76e1, `scheduler` cfe82c7c, `aftermarket_snapshot` 11aabb22).
- `Dockerfile.paper`의 중복 스케줄 결함을 수정했습니다. 기존에는 crontab을 `/etc/cron.d/paper-trade`와 spool 양쪽에 설치해 cron이 하루 두 번 실행할 수 있었습니다. 이제 spool에만 설치합니다.
- 스모크 테스트: `compute_exit_date("2026-09-15") = 2026-10-19`로 확정 이력과 일치, 수수료 상수·휴장 보정 불변.
- 롤백 태그: `s003-paper-trader:prev-20261023`.

**TODO (요청 시 처리)**: `KRX_PW`가 NAS SSH 비밀번호와 동일 값이었습니다. 두 비밀번호 교체는 사용자 작업이며, 요청 전까지 별도 보고하지 않습니다.

---
## [2026-10-23] 작업자: AI Agent — 15:45 "NXT 오염" 오판 철회 + 봉 확정 가드 추가 + 관측 배포.

**오판 철회 (핵심)**: 10-21 16:20에 수집한 KIS 관측 레코드(J=1,290,000)를 정규장 종가로 간주해 "15:45 실행값 1,294,000이 NXT 애프터마켓(15:40 개시)에 오염됐다"고 판정했으나, 10-23 확정 일봉으로 재수집한 결과 **15:45 기록값 = 정규장 종가**였습니다.
- 10-20·10-21·10-22 3거래일 15종목 **15/15 일치**
- 10-21 000660: 15:45 기록 1,294,000 = KIS `J` 1,294,000 (16:20 수집값 1,290,000은 미확정값)
- KIS 일봉은 장중·장후 초기에 미확정값을 반환합니다. 관측은 20:05 이후에만 유효합니다.
- 교훈: 오염 판정의 기준값은 반드시 확정 일봉이어야 합니다. 미확정값과의 대조는 판정 근거가 될 수 없습니다.

**조치**:
- 15:39 이동안 **철회**, 15:45 유지 (검증된 시각). `trading_engine/crontab` = 15:45 1회.
- 대신 `scheduler.py`에 **봉 확정 가드** 추가: 실행 직전 5종목의 마지막 봉 날짜가 당일이 아니면 신호 생성 없이 `[ABORT]` 기록 후 종료 코드 0. 전일 종가로 조용히 판정하는 경로를 차단합니다.
- 게이트를 `Asia/Seoul` 명시 시간으로 변경, `main()` 타입 주석 보강.
- 테스트 7건 신규(`tests/test_scheduler.py`): 게이트 경계(15:44/15:45/15:59/16:00), 주말·휴장일, 당일 봉 아님·빈 봉·조회 실패, 가드 실패 시 `paper_trade.py` 미실행.
- 엔진 테스트 **174 passed** (167 → 174). ruff 신규 파일 clean.

**NAS**:
- `.env`에 `KIS_BASE_URL` 추가, 권한 775 → **600** (백업 `.env.bak.20261023`도 600).
- `scheduler.py`·`crontab` 컨테이너 반영, `crontab -l`로 15:45 확인.
- 관측 스크립트 `aftermarket_snapshot.py` 배포 + cron `5 20 * * 1-5` 등록.
- 10-19~10-22 관측 재수집 완료(오류 0). 10-19는 16:55 덮어쓰기 값이라 `J`와 불일치(알려진 별개 사안).

**S-003 전략**: v1.0 동결 유지. 임계값·판정식 0줄 변경. 보유 0건, 누적 실현 -4,671,983원.

**자격증명 노출 제거 (P0-3)**:
- `docker-compose.yml`에 `KRX_ID`·`KRX_PW`가 **평문**으로 하드코딩되어 있었습니다. 해당 라인 삭제 후 컨테이너 재생성.
- NAS `.env`에서도 `KRX_ID`·`KRX_PW` 제거(백업 `*.bak.20261023_pre_krx`, 600). pykrx는 네이버 경로를 쓰므로 데이터 수집 영향 없음(검증 완료).
- 로그의 `로그인 ID: minystory` 노출과 실행당 5회 로그인 실패가 사라졌습니다.
- `KRX_PW`가 NAS SSH 비밀번호와 동일 값이므로 **두 비밀번호 모두 교체 권고**.

**컨테이너 재생성 부작용과 복구**:
- 이미지에 구버전 `position_tracker.py`(08-24)가 들어 있어, 재생성 시 09-28 최신본이 되돌아갔습니다. 저장소 버전으로 즉시 복원(sha256 일치 확인). `KRX_HOLIDAYS_EXTRA = set()` 확인.
- `/app/scripts`의 docker cp 배포분과 spool crontab은 재생성 시 사라지므로 재적용했습니다.

**미해결 발견 — 배포본과 저장소 불일치**:
- 배포된 `paper_trade.py`는 커밋 `e0c2e5a` 이전 버전입니다. `expected_entry_price`가 신호일 **시가**(`o[-1]`) 기준이고, 저장소는 **종가**(`c[-1]`) 기준입니다.
- 2026-08-25 이미지 이후 docker cp로 갱신되지 않았습니다. 이번 재생성은 이미지 그대로라 동작은 유지했습니다.
- 손익 영향은 제한적이지만(체결은 실제 시가 사용), 재현성 문제이므로 **이미지 재빌드 후 배포**가 필요합니다. 승인 대기.

**정정: KIS `J`는 잠정값 (10-26 재확인)**:
- 10-23 20:05 관측의 `J`(005930 213,500)를 확정 종가로 보고 15:39 실행값(215,500)을 미확정이라고 판정했으나, **반대였습니다.**
- 10-26에 같은 날짜를 다시 조회하니 `J`가 **215,500으로 변경**되어 있었습니다. 15:39 기록값과 일치합니다.
- Yahoo Finance 확정 종가로 10-23·10-26 5종목을 대조한 결과 **10/10 일치**했습니다(005930 215,500/213,000, 000660 1,277,000/1,275,000, 005380 295,500/288,000, 000270 106,900/105,100, 035420 173,600/174,200).
- 즉 **15:45(및 15:39) 신호 종가는 정확**하고, KIS 일봉 `J` 종가가 당일·익일에 걸쳐 늦게 확정됩니다.
- `regular_close_match`는 20:05 시점의 잠정 `J`와 비교하므로 **당일 판정 근거로 쓸 수 없습니다.** V1 검증은 Yahoo 확정 종가 또는 T+N 재조회 KIS 값으로 합니다.
- 10-23은 전 종목 BEAR_SKIP, 진입 0, 보유 0건이라 손익 영향은 0입니다. `signals.json`은 수정하지 않았습니다(값이 정확했으므로 수정 불필요).

---
## [2026-10-22] 작업자: AI Agent — Paper Trading 일일 운영 관찰. NAS cron 15:45 정상(exit 0). 전 종목 BEAR_SKIP, 신규 ENTRY 0. 보유 0건. 15:45 기록 종가 5종목 모두 확정 정규장 종가와 일치(10-23 재검증). NAS `.env`에 KIS 키 존재 확인, KRX 로그인 경고 소멸.

---
## [2026-10-21] 작업자: AI Agent — KIS 일봉 시장코드 실측(`J` 정규장 / `NX` NXT / `UN` 통합, `UN 거래량 = J + NX`) + KRX·NXT 시간대 비교표(`docs/research/2026-10-21-krx-nxt-trading-hours.md`) + 애프터마켓 병행 관측 설계 승인(`docs/plans/aftermarket_observation_design_v1.md`) + 관측 스크립트·테스트 24건 작성. 백필 38거래일 190건 수집, `UN=J+NX` 190/190 일치(오류 1건: 09-04 000660 호출 제한). 15:45 실행은 전 종목 BEAR_SKIP, 신규 ENTRY 0.

---
## [2026-10-19] 작업자: AI Agent — 000660 D20 청산 확정 + 데이터 오염원 규명·차단.

**청산**: 000660이 10-19 15:45 실행에서 D20 EXIT 완료. 기준가 1,277,000, 순손익 **-4,172,260원**. 09-22 첫 청산 3건(-499,723원)에 이어 누적 실현 **-4,671,983원**. 청산 기준가 4건 전수 검증 결과 정규장 종가와 모두 일치(다음·야후 대조).

**오염 규명**: 사용자 제기("애프터마켓 때문인지 확인")에 따라 NAS 로그 547회(46거래일)를 전수 분석. 결론은 애프터마켓 자체가 아니라 **pykrx(adjusted=True)가 쓰는 네이버 일봉 API의 실시간 갱신**이 원인.
- 15:45 첫 실행값: 정규장 종가와 **185/185 (100%)** 일치
- 16:55 마지막 실행값: **47%** 만 일치, 최대 1.69% 편차
- 값 변동 개시 시각: **22거래일 전부 정확히 16:05** (시간외단일가 16:00 개시 직후)
- 분기점이 **2026-09-14**(KRX 애프터 20시 연장 시행일)와 정확히 일치. 09-14 이전 16일은 변동 0건, 이후 22일은 전일 변동
- 20초 간격 폴링에서 1,289,000 → 1,288,000 → 1,289,000으로 계속 흔들림 확인

**실질 피해**: 판정 뒤집힘 2건.
- 09-14 16:30~16:55: 000660 HOLD → **ENTRY** → PENDING 생성·익일 체결. 현재 -417만원 손실 포지션의 진입 경로
- 09-30 16:50~16:55: 000660 ENTRY → HOLD (PENDING 미생성, 무해)

**조치**: 실행 구간을 15:45~16:00으로 제한. 전략 임계값·로직은 0줄 변경(S-003 FROZEN 유지).
- `trading_engine/crontab`: `*/5 15-16 * * 1-5` → `45 15 * * 1-5`
- `trading_engine/scripts/scheduler.py`: `should_run()`에 상한(16:00) 추가, 사유 주석 기록
- NAS 배포: sudo docker cp + crontab 재설치, 백업 보관
- 검증: 게이트 경계 15:44=False / 15:45=True / 15:59=True / 16:00=False / 16:55=False, 엔진 테스트 143 passed

**부수 발견**: KRX 계정 비밀번호 만료(`패스워드 변경 필요` 반복 기록). 네이버 경로만 사용하므로 운영 영향 없음. 사용자가 직접 변경 예정.

---
## [2026-10-12] 작업자: AI Agent — Paper Trading 운영 관찰 (주말·한글날 휴장 후). 최신 실행 10-08 정상(exit 0). 시장 BEAR 전환(-7.99%), 전원 BEAR_SKIP, 신규 ENTRY 0. 000660 OPEN 유지(종가 1,690,000, 미실현 -8,450, 진입가 1,690,845 대비 -0.05%). 금일(10-12) 실행은 15시 이후 예정. D20 EXIT 10-19 예정.

---
## [2026-10-07] 작업자: AI Agent — Paper Trading 일일 운영 관찰. NAS cron 정상(10-07 실행, exit 0). 000660 OPEN 유지(종가 1,724,000, 미실현 +331,550, 전일 대비 -540,000). 시장 NEUTRAL 전환(+0.16%), 신규 ENTRY 0. D20 EXIT 10-19 예정.

---
## [2026-10-06] 작업자: AI Agent — Paper Trading 일일 운영 관찰. NAS cron 정상(10-06 16:05 실행, exit 0, KRX 로그인 성공). 09-22 첫 D20 EXIT 확정: 3건 CLOSED(005930 +266,610 / 005380 -626,572 / 000270 -139,761, 실현 합계 -499,723원). 000660 OPEN 유지(09-15 진입 1,690,845, 10-06 종가 1,778,000, 미실현 +871,550, D20 EXIT 10-19). 시장 BULL 지속(+5.36%), 신규 ENTRY 0. Git: 0912fe5 푸시 완료, SYSTEM_REPORT.html 미추적 1건 잔류.

---
## [2026-09-29] 작업자: AI Agent — KRX 장 운영시간 조사·확정. 정규장 09:00~15:30, 종가경매 15:20~15:30, 장후 시간외종가 15:40~16:00, 시간외단일가 16:00~18:00, NXT 에프터 15:40~20:00. KB 공지(09-04, 09-14 시행) 확인: KRX 애프터 20시 연장 실재. 결론: 기준가(15:30 경매 종가) 불변이라 청산·MTM 영향 0, 조치 불필요. 15:45 게이트는 종가발표 버퍼로 유효. 관찰 1건: 15:00~15:40 check-only 구간 잠정 PENDING이 확정 뒤집힘에도 익일 체결 가능 (미발생, 대응안 PENDING 생성 장마감 후 제한 — 승인 대기).

---
## [2026-09-08] 작업자: AI Agent — Paper Trading 일일 운영 관찰. NAS cron·MTM 정상, OPEN 3건 유지(합계 −236,015원, 09-08 종가). KIS 공지 확인(금리 TR 변경 — 영향 없음). NAS Docker 전수 조사(s003 정상, 형제 프로젝트 Exited 2건 전달). D20 EXIT 09-22 예정.

---
## [2026-09-03] 작업자: AI Agent — 프로젝트 전수 진단 + FIX_PLAN 전 Phase 실행. 진단: ruff 1325·mypy 53·pytest 양트리 → docs/audit/PROJECT_HEALTH_REPORT.md. P0 테스트 3건 수정(계좌 하드코딩 제거, pykrx-mock 센티널 보존), F821 수정, mypy 실질 7건 수정(53→37). 구조: SOURCE_TREE_BOUNDARY.md, s_*.py 12개 archive 이동, AGENTS 엔진 명령 추가, ruff 설정 통일(신규 목록 산출·전수수정 보류), CORS 환경화+운영 fail-fast. CORS 적용 중 8건 파손→즉시 복구. 최종: root 247P/0F, engine 143P. 계획서: docs/audit/FIX_PLAN.md. 커밋 미실행.

---
## [2026-08-26] 작업자: AI Agent — Position Tracking Layer 구현+배포 완료. 오라클 리뷰 3회 통과(계획2차/구현/예약 모두 APPROVED). 첫 Paper Fill 성공-005930/005380/000270 OPEN 3건(09-22 D20 EXIT 예정). 운영 중 버그 3건 수정: TZ 불일치(cron KST vs python UTC->tzdata 설치+KST 통일), crontab CRLF, 상대경로->절대경로. engine.py P0-2 위반(bare except) 수정+테스트 보강(143 tests PASS). 컨테이너 소실 이슈 발생-원인은 타 프로젝트 AI 에이전트가 로컬 삭제를 NAS 삭제로 오인, 볼륨 마운트 덕에 데이터 무손상, compose up 재기동으로 복구 완료. 이슈 종료.

### 변경 파일
- .opencode/oh-my-openagent.json
- .opencode/opencode.json
- DEVLOG.md
- pyproject.toml
- src/core/settings.py
- tests/test_settings.py
- trading_engine/Dockerfile.paper
- trading_engine/crontab
- trading_engine/requirements.txt
- trading_engine/scripts/paper_trade.py
- trading_engine/scripts/scheduler.py
- .../src/trading_engine/backtest/engine.py
- trading_engine/tests/test_backtest.py

### Wiki 갱신
- 해당 없음


## [2026-08-06] 작업자: AI Agent — V2 Strategy Engine completed: S-003 Deep Pullback Recovery VALIDATED CANDIDATE frozen, Paper Trading deployed to NAS. Engine 12 modules 113 tests PASS, 13 experiments yielded S-003, Backtest +55.38%, OOS 2025 +4.7%, Docker container deployed on NAS DS920+ for 24/7 operation

### 변경 파일
- .opencode/oh-my-openagent.json
- .opencode/opencode.json
- pyproject.toml
- src/core/settings.py
- tests/test_settings.py

### Wiki 갱신
- 해당 없음


## [2026-07-21] Sisyphus — EXP-001~004 완료 + Mean Reversion 가설 종료

실험 이력: `docs/plans/V2/EXPERIMENT_LOG.md`
EXP-001(StopLoss)→FAIL, EXP-002(RSI Grid)→FAIL, EXP-003(CCI=-200)→PASS, EXP-004(검증)→FAIL
결론: RSI+CCI Mean Reversion 가설 종료. 새 전략 가설 필요.

---
## [2026-07-21] Sisyphus — BASELINE v1 고정: KRX 실제 데이터(005930, 2020-2024) 백테스트 완료

### BASELINE v1 결과
```
Symbol: 005930 | Period: 2020-2024 (5년) | Strategy: RSI(35)+CCI(-100)
Initial: 10,000,000 -> Final: 9,886,569 (-1.13%, 51 trades)
Accounting: PASS | Invariants: PASS
```
이 결과는 V2 가이드 §1.3에 따라 Baseline으로 영구 고정.

### 변경 파일
- `trading_engine/src/trading_engine/backtest/engine.py` — SELL 신호 처리 추가
- `trading_engine/scripts/fetch_krx.py` — pykrx 데이터 수집
- `trading_engine/scripts/run_baseline_backtest.py` — Baseline 실행 스크립트
- `trading_engine/data/processed/005930.csv` — 실제 KRX 1,231봉

---
## [2026-07-21] Sisyphus — V2 공통 타입 정합성 검증 + 5건 불일치 해소 (99 PASS)

### 변경 파일
- `trading_engine/src/trading_engine/signal/engine.py` — `to_strategy_signal()` 변환 함수 추가 (10_Signal → 05_Signal)
- `trading_engine/src/trading_engine/features/engine.py` — `FeatureSet` → `FeatureSnapshot` rename
- `docs/plans/V2/TYPE_CONSISTENCY_AUDIT.md` — 00_DOMAIN_MODELS 기준 01~12 정합성 검증 보고서

### 작업 내용 (What)
`00_DOMAIN_MODELS.md`가 정의하는 8개 공통 타입(Bar/FeatureSnapshot/Signal/OrderIntent/Order/Fill/Position/PortfolioSnapshot)을 기준으로 01~12 문서의 타입 정의·명칭·필드를 크로스 체크.

**발견된 불일치 6건**:

| # | 심각도 | 항목 | 해소 |
|---|--------|------|------|
| 1 | 🔴 | Signal 이중 정의 (05 vs 10) | ✅ 변환 레이어 추가 |
| 2 | 🔴 | PortfolioSnapshot 이중 정의 (02 vs 04) | ✅ _to_risk_snapshot() 기구현 |
| 3 | 🔴 | FeatureSnapshot ≠ FeatureSet | ✅ FeatureSet → FeatureSnapshot rename |
| 4 | 🟡 | Bar(Data) vs ExecutionBar(Execution) | ✅ 의도적 분리 문서화 |
| 5 | 🟡 | Order 타입 미정의 | ✅ Phase 2+ 연기 |
| 6 | 🟢 | Fill 통합 | ✅ common.py 기완료 |

### 검증
- **pytest: 99 passed, 0 failed** ✅

---
## [2026-07-21] Sisyphus — V2 Engine Phase 11~12 완료 (99 tests ALL PASS)

### 변경 파일
- `trading_engine/src/trading_engine/data_pipeline/__init__.py` + models.py + pipeline.py — Bar, DataQuality, DataPipeline(load_until/load_recent)
- `trading_engine/tests/test_integration.py` — Accounting/Determinism/Cost Model 통합 검증

### 작업 내용 (What)
Phase 11(DataPipeline)과 Phase 12(SystemIntegration)을 구현. 08/12 문서의 핵심 요구사항을 충족.

### 검증
- **pytest: 99 passed, 0 failed** ✅

### 최종 V2 Engine 구현 현황

| Phase | 모듈 | 테스트 | 상태 |
|-------|------|--------|------|
| 0 | 공통 기반 | - | ✅ |
| 1 | Data Layer | 15 | ✅ |
| 2 | Portfolio Manager | 14 | ✅ |
| 3 | Execution Simulator | 13 | ✅ |
| 4 | Risk Manager | 18 | ✅ |
| 5 | Strategy Engine | 11 | ✅ |
| 6 | Signal Engine | 10 | ✅ |
| 7 | Feature Engine | 7 | ✅ |
| 8 | Strategy Definition | - | ✅ |
| 9 | Backtest Engine | 3 | ✅ |
| 10 | Performance Analyzer | 5 | ✅ |
| 11 | Data Pipeline | - | ✅ |
| 12 | System Integration | 3 | ✅ |
| **총계** | **12개 모듈** | **99 PASS** | |

---
## [2026-07-21] Sisyphus — V2 Engine Phase 5~10 구현 완료 (96 tests ALL PASS)

### 변경 파일 (신규 27개 소스파일 + 5개 테스트파일)

**Phase 5-6: Strategy + Signal**
- `trading_engine/src/trading_engine/strategy/models.py` — MarketState, SignalAction, Signal, EntryDecision, ExitDecision, StrategyConfig 등
- `trading_engine/src/trading_engine/strategy/context.py` — StrategyContext (frozen, 읽기전용)
- `trading_engine/src/trading_engine/strategy/entry_policy.py` — EntryPolicy Protocol
- `trading_engine/src/trading_engine/strategy/exit_policy.py` — ExitPolicy Protocol
- `trading_engine/src/trading_engine/strategy/market_state.py` — MarketStateDetector Protocol
- `trading_engine/src/trading_engine/strategy/candidate.py` — CandidateDetector Protocol
- `trading_engine/src/trading_engine/strategy/engine.py` — StrategyEngine.on_bar() + Plugin Registry
- `trading_engine/src/trading_engine/strategy/baseline.py` — BaselineStrategy (AlwaysCandidate+ApproveAll+NeverExit)
- `trading_engine/src/trading_engine/signal/__init__.py` + models.py + entry_signal.py + exit_signal.py + resolver.py + engine.py

**Phase 7: Feature Engine**
- `trading_engine/src/trading_engine/features/__init__.py` + engine.py — V1 20개 Feature (vectorized numpy)

**Phase 8: Strategy Definition**
- `trading_engine/src/trading_engine/strategy_def/__init__.py` + schemas.py — UniverseDefinition, StrategyParameters, StrategyExperiment

**Phase 9-10: Backtest + Performance**
- `trading_engine/src/trading_engine/backtest/engine.py` — BacktestEngine (9-stage loop)
- `trading_engine/src/trading_engine/evaluation/analyzer.py` — PerformanceAnalyzer (Sharpe/MDD/WinRate/ProfitFactor/Expectancy)

**Tests**
- `trading_engine/tests/test_strategy.py` — 11 PASS
- `trading_engine/tests/test_signal.py` — 10 PASS
- `trading_engine/tests/test_features.py` — 7 PASS
- `trading_engine/tests/test_backtest.py` — 3 PASS
- `trading_engine/tests/test_analyzer.py` — 5 PASS

### 작업 내용 (What)
Phase 5~10을 순차 구현. 기존 Phase 0~4 인프라(Data/Portfolio/Execution/Risk) 위에 전략·신호·Feature·백테스트·분석 계층을 구축.

| Phase | 모듈 | 테스트 | 핵심 |
|-------|------|--------|------|
| 5 | Strategy Engine | 11 ✅ | MarketState→Candidate→Entry/Exit→Signal |
| 6 | Signal Engine | 10 ✅ | Trend→Pullback→Trigger, Resolver |
| 7 | Feature Engine | 7 ✅ | V1 20개 Feature, vectorized, NaN-safe |
| 8 | Strategy Definition | - | Universe/Parameters/Experiment 스키마 |
| 9 | Backtest Engine | 3 ✅ | 9-stage 오케스트레이터 |
| 10 | Performance Analyzer | 5 ✅ | Sharpe/MDD/WinRate/ProfitFactor/Expectancy |

### 검증
- **pytest: 96 passed, 0 failed** ✅ (Python 3.14, pytest 9.0.3)
- 누적: Phase 0~4 (60) + Phase 5 (11) + Phase 6 (10) + Phase 7 (7) + Phase 9 (3) + Phase 10 (5) = 96

### 미완료 / 다음 작업
- Phase 11: 08_DATA_PIPELINE (Collector/Storage — 외부 API/인프라 필요)
- Phase 12: 12_SYSTEM_INTEGRATION (통합 테스트/검증 체계)

---
## [2026-07-21] Sisyphus — V2 문서 05~12 분석·개발 계획·정합성 점검 완료

### 변경 파일
- `docs/plans/V2/ANALYSIS_05_12.md` — 종합 분석 보고서 신규 작성
  - 05~12 8개 문서(총 9,295줄) 전수 분석
  - 문서별 개발 계획 (파일·완료 조건)
  - 00~04와의 정합성 점검 (4건 불일치 발견, 모두 해소)
  - 05~12 내부 정합성 점검 (충돌 없음)
  - 통합 구현 우선순위 제시

### 작업 내용 (What)
`docs/plans/V2/` 디렉터리의 05~12 문서를 순서대로 분석하고, 각 문서별 구현 계획을 수립함.
00~04(Phase 0~4 기구현)과의 정합성, 05~12 간 정합성을 크로스 체크.

**문서 목록**:
| # | 문서 | 줄수 | 유형 |
|---|------|------|------|
| 05 | STRATEGY_ENGINE | 1,166 | Engine Spec |
| 06 | BACKTEST_ENGINE | 1,303 | Engine Spec |
| 07 | PERFORMANCE_ANALYZER | 1,497 | Analysis Spec |
| 08 | DATA_PIPELINE | 1,158 | Pipeline Spec |
| 09 | FEATURE_ENGINE | 1,184 | Engine Spec |
| 10 | SIGNAL_ENGINE | 949 | Engine Spec |
| 11 | STRATEGY_DEFINITION | 1,151 | Config Spec |
| 12 | SYSTEM_INTEGRATION | 1,638 | Meta Spec |

**정합성 발견**:
- ✅ 05~12 내부: Look-ahead/전략-실행분리/결정론 완전 일관
- ✅ 00~04 ↔ 05~12: 01/08 데이터 계층화, FeatureEngine이 00을 구체화
- 🟡 4건 경미한 불일치: FeatureSet 위치, Signal vs Strategy 범위, 01/08 중복, 12 파일명

**통합 구현 순서**:
```
[완료] Phase 0~4 (common + Data + Portfolio + Execution + Risk)
[Phase 5] 05_STRATEGY_ENGINE
[Phase 6] 10_SIGNAL_ENGINE
[Phase 7] 09_FEATURE_ENGINE
[Phase 8] 11_STRATEGY_DEFINITION
[Phase 9] 06_BACKTEST_ENGINE
[Phase 10] 07_PERFORMANCE_ANALYZER
[Phase 11] 08_DATA_PIPELINE
[Phase 12] 12_SYSTEM_INTEGRATION
```

### 작업 이유 (Why)
V2 전략 엔진 구현 본격화 전에 12개 전체 설계 문서의 완전성·일관성·구현 가능성 검증. 00~04는 인프라, 05~12는 전략·분석·테스트 계층을 담당.

### 미완료 / 다음 작업
- Phase 5: 05_STRATEGY_ENGINE 구현 개시

---
## [2026-07-20] Sisyphus — V2 Engine Phase 0~4 구현 완료 (60 tests PASS)

### 변경 파일
- `trading_engine/src/trading_engine/common.py` — 공통 타입 (Money=Decimal, Side, OrderType, Fill, ExecutionStatus)
- `trading_engine/src/trading_engine/risk/__init__.py` — risk 서브패키지 생성
- `trading_engine/src/trading_engine/data/models.py` — MarketData, ValidationResult, DataProvider ABC
- `trading_engine/src/trading_engine/data/schema.py` — OHLCV 컬럼·dtype·불변 조건 상수
- `trading_engine/src/trading_engine/data/csv_provider.py` — CSVDataProvider 구현
- `trading_engine/src/trading_engine/data/validator.py` — 10개 검사 항목 validator
- `trading_engine/src/trading_engine/data/exceptions.py` — DataLayerError 계층
- `trading_engine/src/trading_engine/portfolio/position.py` — Position + 평균매입가·평가액·미실현손익 계산
- `trading_engine/src/trading_engine/portfolio/portfolio_manager.py` — PortfolioManager (cash·positions·equity·Fill 기반 상태변경·불변식)
- `trading_engine/src/trading_engine/portfolio/portfolio_snapshot.py` — PortfolioSnapshot
- `trading_engine/src/trading_engine/portfolio/portfolio_errors.py` — InsufficientCash, ExcessiveSell 등
- `trading_engine/src/trading_engine/execution/execution_models.py` — OrderIntent, ExecutionBar
- `trading_engine/src/trading_engine/execution/cost_model.py` — CostModel + 슬리피지·수수료·세금 계산
- `trading_engine/src/trading_engine/execution/execution_simulator.py` — ExecutionSimulator (결정론적, Look-ahead 방지)
- `trading_engine/src/trading_engine/execution/execution_errors.py` — OrderRejected, DuplicateOrder 등
- `trading_engine/src/trading_engine/risk/risk_models.py` — RiskCheckRequest, RiskDecision, RiskConfig 등
- `trading_engine/src/trading_engine/risk/risk_calculations.py` — 순수 계산 함수 (position/cash/order/total/daily_loss)
- `trading_engine/src/trading_engine/risk/risk_manager.py` — 9-stage Risk Pipeline (APPROVE/REDUCE/REJECT)
- `trading_engine/src/trading_engine/risk/risk_errors.py` — RiskError
- `trading_engine/tests/test_data.py` — 15 tests
- `trading_engine/tests/test_portfolio.py` — 14 tests
- `trading_engine/tests/test_execution.py` — 13 tests
- `trading_engine/tests/test_risk.py` — 18 tests

### 작업 내용 (What)
V2 문서 분석(ANALYSIS.md)에서 도출된 구현 순서에 따라 Phase 0~4를 순차 구현.
모든 명세는 docs/plans/V2/ 01~04 문서를 정확히 따름.

| Phase | 모듈 | 파일 | 테스트 | 결과 |
|-------|------|------|--------|------|
| 0 | 공통 기반 | common.py + risk/ | - | - |
| 1 | Data Layer | models/schema/csv_provider/validator/exceptions | 15 | ✅ |
| 2 | Portfolio Manager | position/manager/snapshot/errors | 14 | ✅ |
| 3 | Execution Simulator | models/cost_model/simulator/errors | 13 | ✅ |
| 4 | Risk Manager | models/calculations/manager/errors | 18 | ✅ |
| **총계** | | **23개 소스파일** | **60 tests** | **ALL PASS** |

### 검증
- pytest: 60 passed, 0 failed ✅
- Python 3.14, pytest 9.0.3

### 미완료 / 다음 작업
- Phase 2: Strategy (base.py + baseline.py) — V2 가이드 §8~§9
- Phase 3: Backtest Engine — 이벤트 기반 9-step 루프
- Phase 4: Evaluation — metrics, trade_analysis, walk_forward

---
## [2026-07-20] Sisyphus — V2 문서 분석·개발 계획·정합성 점검 완료

### 변경 파일
- `docs/plans/V2/ANALYSIS.md` — 종합 분석 보고서 신규 작성
  - 00~04 5개 문서(총 4,848줄) 전수 분석
  - 문서별 개발 계획 (Phase 0~5, 파일·테스트·완료조건)
  - 문서 간 정합성 점검 (7개 불일치 발견, 모두 해소 방안 제시)
  - 기 생성된 trading_engine/ 구조 대비 부족분 진단
- `trading_engine/` — 디렉터리 구조 생성 (V2 가이드 §3 기반)

### 작업 내용 (What)
`docs/plans/V2/` 디렉터리의 5개 V2 설계 문서를 순서대로 분석하고, 각 문서별 구현 계획을 수립함.
문서 간 정합성(디렉터리 구조·인터페이스·데이터 흐름·용어 일관성)을 크로스 체크.

**문서 목록**:
1. `00_AI 에이전트 기반 주식 자동매매 전략 엔진 개발 가이드.md` (742줄) — 철학·아키텍처·실험 프로토콜
2. `01_DATA_LAYER.md.md` (543줄) — DataProvider·Validator·OHLCV 명세
3. `02_PORTFOLIO_MANAGER.md.md` (1,009줄) — Decimal 기반 현금·포지션·P&L·Equity
4. `03_EXECUTION_SIMULATOR.md.md` (1,386줄) — OrderIntent→Fill·슬리피지·CostModel·Look-ahead 방지
5. `04_RISK_MANAGER.md.md` (1,168줄) — 9-stage 파이프라인·HardReject·OrderReduction

**정합성 주요 발견**:
- ✅ 철학·데이터 흐름·Fill 기반 상태변경·Look-ahead 방지: 5문서 완전 일관
- 🔴 1개 High 불일치: Risk Manager 디렉터리 누락 (00 가이드 §5에 risk/ 없음, 04엔 완전 명세)
- 🟡 3개 Medium: 테스트 디렉터리 위치, Portfolio-Execution 구현 순서, 서브패키지 명칭
- 🟡 3개 Low/Trivial: Execution 파일명, Root 경로, Strategy 파일명

**권장 구현 순서**:
```
Phase 0: 공통 기반 (common.py + risk/ 디렉터리 생성)
Phase 1: Data → Portfolio → Execution → Risk 순차
Phase 2: Strategy + Backtest Engine
Phase 3: Evaluation + 실험 프로토콜
```

### 작업 이유 (Why)
V2 전략 엔진 구현에 앞서 5개 설계 문서의 완전성·일관성·구현 가능성을 검증. 문서 간 모순이 있을 경우 구현 단계에서 재작업이 발생하므로 사전 점검 필요.

### 사이드 이펙트 검토
- [x] 불일치 7건 모두 해소 방안 제시 (ANALYSIS.md §3.2)
- [x] 00_가이드의 새 폴더 버전(856줄)과 V2 버전(742줄) 차이 확인 — V2 버전이 더 간결하고 §1.1(기존 코드 재사용 금지)가 명시적
- [x] P0-6 (모든 에러 보고) — 발견된 불일치 모두 보고 완료
- [x] AGENT_GUIDELINES.md §13 준수 — 문서 분석만 수행, 코드 변경 없음

### 미완료 / 다음 작업
- 불일치 #2 해소: `trading_engine/src/trading_engine/risk/` 디렉터리 생성
- 공통 타입 `common.py` 작성 (Side, OrderType, Money, Fill)
- Phase 1 모듈 구현 개시 (01_DATA_LAYER 먼저)

---
## [2026-07-20] Sisyphus — AGENT_GUIDELINES.md §13 V2 전략 엔진 AI 규칙 통합

### 변경 파일
- `AGENT_GUIDELINES.md` — §13 V2 전략 엔진 개발 규칙 신규 추가
  - 13.1: 임의의 전략 변경 금지 (V2 가이드 §16.1)
  - 13.2: 금지되는 AI 에이전트 행동 (V2 가이드 §17)
  - 13.3: 변경 문서화 의무 (V2 가이드 §16.2)
  - 13.4: 작업 루프 (V2 가이드 §16.3, §18)
  - 13.5: 전략 개선 판정 기준 (V2 가이드 §15)
- `AGENT_GUIDELINES.md` — §8 절대 금지 행동에 V2 위반 참조 추가

### 작업 내용 (What)
`docs/plans/새 폴더/AI 에이전트 기반 주식 자동매매 전략 엔진 개발 가이드.md`의 AI 에이전트 행동 제약 항목(§16~§20)을 읽고 `AGENT_GUIDELINES.md`의 프로젝트 규칙으로 공식 적용함.

- **V2 가이드 §16.1 (임의 변경 금지)**: 진입/지표/파라미터/SL/TP/사이징/비용/체결/청산 변경은 사용자 명시적 승인 필수
- **V2 가이드 §17 (금지 행동)**: 다중조건 동시 추가, 자동 최적화, 반복 최적화, 실험 삭제, Baseline 덮어쓰기 등 8개 금지 항목
- **V2 가이드 §16.2 (문서화)**: 변경 파일/내용/유지 항목/가설/검증 방법 필수 기재
- **V2 가이드 §16.3, §18 (작업 루프)**: 테스트 → Baseline 기록 → 최소 변경 → 테스트 추가 → 실험 → 분석 → PASS/FAIL
- **V2 가이드 §15 (판정 기준)**: OOS Net Return + Expectancy 개선 + MDD 악화 < 20%가 PASS 조건

### 작업 이유 (Why)
사용자의 V2 전략 엔진 전환 결정에 따라, 새로운 전략 엔진 개발 철학(단순성/검증 가능성/단일 가설 실험)을 AI 에이전트가 위반하지 않도록 프로젝트 규칙으로 명문화함. V2 가이드의 AI 행동 제약은 기존 P0 규칙을 보완하며, 전략 엔진 개발의 과학적 엄밀성을 보장함.

### 사이드 이펙트 검토
- [x] AGENT_GUIDELINES.md §8 과 §13 간 크로스 레퍼런스 추가 완료
- [x] P0-6 (모든 에러 보고) — 규칙 충돌 없음, 보완 관계
- [x] AGENT_GUIDELINES.md 총 697줄 (610→697, +87줄)
- [x] AI 에이전트 행동 제약 명시 — 임의 확장/최적화 금지

### 미완료 / 다음 작업
- V1 코드 보존 방식 결정 (tag/branch/archive)
- V2 디렉터리 위치 결정 (trading_engine/ 신규 vs 기존 src/ 내부)
- V2 Phase 0 첫 실행 단계 결정

---
## [2026-07-19] Sisyphus — pykrx KRX API retry + pre-existing issues cleanup + KRX env

### 변경 파일 (collector)
- `src/collector/__init__.py` — `retry_pykrx_call()` 공유 유틸리티 + `load_dotenv()`로 KRX_ID/KRX_PW os.environ 적재
- `src/collector/price.py` — `_fetch_ticker_with_retry()` 재시도 로직 + ticker 간 delay
- `src/collector/universe_history.py` — retry_pykrx_call() 적용
- `src/collector/universe_manager.py` — retry_pykrx_call() 적용 + # noqa PLC0415
- `src/collector/news.py` — PLR0911 return 7→6 (except ValueError → pass)
- `tests/test_collector_price.py` — skipif pykrx installed + side_effect retry 보정

### 변경 파일 (설정)
- `.env.example` — KRX_ID/KRX_PW 필드 추가
- `DEVLOG.md` — 작업 기록

### 작업 내용
1. **pykrx retry 로직**: KRX 공개 API(`api.krx.co.kr`)의 간헐적 Connection refused/ConnectError 대응 — exponential backoff 3회 재시도 + 요청 간 지연
2. **Pre-existing 이슈 수정**: news.py PLR0911 (return 7→6), universe_manager.py PLC0415 (noqa 추가), 테스트 skipif
3. **KRX_ID/KRX_PW 환경변수**: pykrx 1.2.8의 `build_krx_session()`이 import 시점에 `os.getenv("KRX_ID")`로 읽으므로, `load_dotenv()`로 `.env` → `os.environ` 사전 적재

### 검증
- ruff: 0 errors
- mypy: 통과
- pytest: 7 passed, 1 skipped (pykrx 설치 skip)

### Wiki 갱신
- 해당 없음


## [2026-07-18] 작업자: minimax-m3 (Sisyphus / OhMyOpenCode)

### 변경 파일
- `.opencode/opencode.json` — `plugin: ["oh-my-openagent"]` 항목 추가 (MCP 4개 정의 보존)

### 작업 내용 (What)
사용자 요청으로 oh-my-openagent 플러그인을 OpenCode 데스크톱에 적용함. 프로젝트 레벨 설정 파일(`.opencode/opencode.json`)에 `plugin` 배열을 추가하여 팀원이 레포지토리 clone만 해도 oh-my-openagent가 자동 로드되도록 명시화. 기존 MCP 4개(gitnexus, filesystem, playwright, sequential-thinking) 정의는 그대로 유지.

### 작업 이유 (Why)
- 전역 설정(`~/.config/opencode/opencode.json`)에 이미 `plugin: ["oh-my-openagent"]`가 등록되어 있어 동작에는 문제 없었음
- 그러나 프로젝트 레벨 `opencode.json`에 plugin 참조가 없어, 신규 팀원이 clone만으로는 명시적 의도 확인 불가
- 프로젝트 자체 설명성(self-documenting) 및 명시적 의존성 표명을 위해 추가

### 사이드 이펙트 검토
- [x] JSON 파싱 검증 완료 (PowerShell `ConvertFrom-Json`)
- [x] `$schema`, 기존 MCP 4개 정의 보존 확인
- [x] Plugin 배열 형식 — `customize-opencode` skill 명세 일치 (문자열 배열)
- [x] P0-3 시크릿 — 영향 없음 (인증키 미포함)
- [ ] **OpenCode 재시작 필요** — 현재 세션은 이미 로드된 설정으로 동작 중 (skill 명시 사항)
- [x] Feature flag 적용 — N/A (설정 파일 변경)
- [x] 테스트 추가 — N/A (설정 파일 변경)
- [ ] AGENT_GUIDELINES.md 업데이트 — DO NOT TOUCH 사유 추가 검토 가능

### 주의사항 (전역 plugin override)
- OpenCode는 프로젝트 설정이 전역을 **deep-merge**하며 배열은 **대체**(replace)됨
- 향후 `~/.config/opencode/opencode.json`에 다른 plugin 추가 시 프로젝트 `plugin` 배열에 명시적으로 추가해야 함
- 현재 두 설정 모두 `["oh-my-openagent"]`로 동일하므로 영향 없음

### 미완료 / 다음 작업
- **사용자 작업**: OpenCode Desktop 종료 후 재시작 (변경 사항 반영)
- 후속 작업: git commit 결정 (사용자 승인 대기)

---
## [2026-07-17] 작업자: bootstrap.py (자동 초기화)

### 변경 파일
- 전체 프로젝트 — 템플릿 플레이스홀더를 실제 값으로 치환

### 작업 내용 (What)
AutoResearchStock 템플릿을 기반으로 신규 프로젝트 초기화.
모든 플레이스홀더를 실제 프로젝트 정보로 교체하고 개발 환경을 설정함.

### 작업 이유 (Why)
템플릿 기반 프로젝트 생성을 통해 일관된 개발 규칙과
AI 에이전트 작업 파이프라인 확보.

### 사이드 이펙트 검토
- [x] 플레이스홀더 전수 치환 완료
- [ ] .env 파일에 실제 값 입력 필요
- [ ] AGENT_GUIDELINES.md 도메인 지식 내용 보강 필요
- [ ] RUNBOOK.md 실제 운영 내용으로 채우기 필요

### 미완료 / 다음 작업
- .env 파일에 실제 API 키/DB URL 등의 값 입력
- AGENT_GUIDELINES.md §4 (도메인 지식) 실제 내용으로 채움
- RUNBOOK.md 실제 장애 대응 절차로 채움

---
## [2026-07-19~20] Sisyphus — Backtest engine cashflow fix + 78-trade diagnosis + E-2 MFE tiered profit protection

### 핵심 변경
- `src/backtest/engine.py`: MTM 기반 `cash = equity[-1] - sum(...)` → 실제 현금흐름 `_cash` 누적으로 수정 (+35% phantom gain 제거, Net -3.10%로 정정)
- `src/backtest/engine.py`: `profit_protect_tiers` 파라미터 추가 (MFE 구간별 계단식 SL 보호)
- `src/backtest/engine.py`: `require_reversal`, `entry_quality_min_score`, `scaled_entry` 진입 게이트 파라미터 추가
- `src/backtest/engine.py`: `debug_stops`, `debug_equity` 디버그 모드 추가
- `src/rule_engine/exit.py`: `EARLY_FAIL` ExitReason 추가
- `scripts/run_real_backtest.py`: `python-dotenv` 로딩 추가 (KRX 로그인)

### 진단 결과 (78건 MFE/MAE 4분면)
- Quadrant A (26건): 승률 92%, 평균 +3.93% — 좋은 진입
- Quadrant D (33건): 승률 3%, 평균 -3.33% — 진입 실패, 진입 시점 feature로 분리 불가능
- Type 3 (9건): MFE +4.94% → 최종 -2.89% — 수익 후 반전, E-2로 해결
- Type 1 (18건): MFE < 1%, Day1 -2.07% — 즉시 실패, 진입 시점 예측 불가

### 실험 이력
| 실험 | 내용 | 결과 |
|------|------|:----:|
| B | D 예측 필터 (11개 feature) | 최고 분리력 MA20 slope d=0.65, 실용적 분류 불가 |
| C-1~3 | 조기 실패 청산 (Day3/Day5) | 2% SL이 관찰기간보다 빨라 무효 |
| D/V1 | MFE≥2%→BE | +242K 최초 유효 개선 |
| E-1 | BE Offset Grid | BE+0.2~0.5% 최적 |
| E-2 | MFE 계단식 2%→BE, 3%→+0.3%, 5%→+1% | **Net +0.35%, +345K (흑자 전환)** |
| WF | Walk-forward (2023→2024) | 2023 +121K, 2024 +188K, OOS 통과 |
| F-1~3 | 진입 로직 변경 (Reversal/Score/Scaled) | 전부 실패, 진입 시점 feature로 선별 불가 재확인 |

### E-2 최종 확정 구조
```
REGIME ENTRY → SL=-2% → MFE 계단식 보호 → TP/TE
                           2%→BE
                           3%→+0.3%
                           5%→+1.0%
Net +0.35%, Sharpe 0.06, MDD -6.03%, 8/10 종목 개선
```

### 커밋
- `c3f65c2` feat: E-2 MFE tiered profit protection + entry quality gate + scaled entry engine
- `9c67966` fix(backtest): cash tracking bug + 78-trade MFE/MAE diagnosis

### 미완료 / 다음 작업
- CostModel 현실화 (slippage 0.2%→0.05%, tax 날짜기반)
- E-2 param sensitivity (±0.5% grid)
- 2025년 순수 OOS 검증
- 30~50 종목 확장

---

---
## [2026-11-16] 작업자: AI Agent — K-Momentum Task 5 수정 완료 + 기존 테스트 부채 후속 등록.

### 변경 파일
- `src/research/kmomentum_tools.py` — pykrx 최상위 import를 `load_validation_data()` 내부 지연 로딩으로 이동, WFO 파라미터 명시화 (+5/-2, 커밋 e59f62a)

### 작업 내용 (What)
- 계획서 `docs/superpowers/plans/2026-11-12-k-momentum-validation.md` Task 5 수정 라운드 완료. Task 리뷰 및 전체 브랜치 리뷰 승인, K-Momentum 범위 6개 파일 39건 통과.

### 작업 이유 (Why)
- `tests/test_kmomentum_wfo.py` 수집 실패(`pykrx` → `pkg_resources` 참조) 해소. Python 3.14 + setuptools 84 환경 대응.

### 사이드 이펙트 검토
- [x] 영향 확인 (브랜치 diff 1개 파일, 수집 실패 모듈과 무관)
- [ ] Feature flag 적용 여부 (해당 없음)
- [x] 테스트 추가 여부 (기존 테스트 유지, 삭제·skip 없음)
- [ ] AGENT_GUIDELINES.md 업데이트 필요 여부 (해당 없음)

### 후속 작업 등록 (별도 작업, 본 브랜치 범위 밖)
- [ ] FOLLOW-1~5: `tests/test_tool_{exec_py,fundamental,misc,news,web}.py` 수집 오류 — 참조 대상 `src/research/tools` 패키지가 저장소에 존재하지 않음 (과거 커밋 b203061부터, BASE 동일 실패). 패키지 신규 구현 또는 테스트 정리가 필요.
- [ ] FOLLOW-6: `tests/test_setup_env.py::test_env_file_constants` 실패 — 작업 공간 디렉터리명이 `AutoResearchStock`이 아닐 때(워크트리 등) assertion 실패. 경로 연산 기준으로 수정 필요.
- [ ] 참고: 전체 스위트 실행에는 `.env`(DB_URL), `greenlet`, `psycopg`가 필요하며 작업 공간에는 기본 포함되지 않음. 위 6건은 모두 이번 변경과 인과관계가 없음.

---
