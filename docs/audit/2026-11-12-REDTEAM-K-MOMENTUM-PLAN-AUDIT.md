# Redteam Diagnosis — K-Momentum Validation Plan (실 적용 관점)

- 작성일: 2026-11-12
- 대상 계획서: `docs/superpowers/plans/2026-11-12-k-momentum-validation.md`
- 근거 문서: `MyPC/국제-주식투자-대회-우승-전략-분석-및-한국-주식시장-적용-방안.md` (§1~§9), `docs/research/k-momentum-implementation-references.md` (§3~§6)
- 감사 방식: plan-review, 읽기 전용 정적 검토 + 선별적 실행 2건
- 독립 검증: `not_performed` (단일 세션)
- 판정: **FAIL** (확정 결함 5건. 본 판정은 리뷰 판정이며 정확성의 보장이 아님)

## 1. Verdict — FAIL

계획대로 실행하면 첫날부터 깨지거나(F1), 실행돼도 제안서가 아닌 것을 검증합니다(F2~F5). 확정 결함 5건을 해소하기 전에는 착수하지 마십시오.

## 2. Scope

- 모드: plan-review (구현 전 설계 검증). 변경 리뷰·감사·수정검증 아님.
- 기준: 작업트리 현 상태. 계획서 전체(Task 1~5 + 2026-11-12 패치분), 제안서 §1~§9 전문, 참조 문서 §3.1~§3.5·§4~§6·Apppendix 6.
- 코드 대조: `src/backtest/engine.py` (게이트·시그니처·비용 호출점), `src/backtest/summary.py` (BacktestSummary/BacktestOutput/compute_summary/empty_output), `src/backtest/walk_forward.py` (`build_wf_windows` 시그니처), `src/research/agent.py` (Tool 프로토콜), `src/indicators/technical.py` (함수 규약), `src/rule_engine/exit.py` (청산 우선순위), `pyproject.toml` (pytest/ruff/mypy 설정).
- 제외(NOT_REVIEWED): `collector/universe_history.py` 내부 구현 (get_universe_at_date 존재만 확인), `scripts/` 러너들, DART 관련 코드 (없음), 제안서 §9 외부 링크 유효성, 참조 문서 §1~§2 스킬 목록 실체 (인용으로만 취급).

## 3. Findings — 확정 결함 (Confirmed)

### F1. 전 Task 검증 단계 실행 불가 — coverage gate [High]

- 위치: 계획서 Task 1~5 Step 2/4 (`pytest tests/test_*.py -v` 10여 곳), 원인: `pyproject.toml` addopts `--cov-fail-under=50`.
- 트리거: 계획대로 단일 테스트 파일 실행.
- 증거: `tests/test_backtest_engine.py` 단독 실행 → `12 passed` + `FAIL Required test coverage of 50% not reached. Total coverage: 11.52%`, exit 1 (2026-11-12 실행).
- 영향: 모든 "Expected: PASS"가 거짓이 됨. TDD Red→Green 사이클이 성립하지 않음.
- 조치: 실행 명령에 `--no-cov -p no:cacheprovider -o addopts=""` 추가 또는 전체 스위트 실행으로 변경.

### F2. Growth 검증물이 제안서와 다른 전략 [High]

- 위치: 계획서 Task 3 Growth 조건 vs 제안서 §5 Growth 진입 조건.
- 트리거: 계획대로 구현·검증 완료 후 "Growth Breakout 검증"으로 보고.
- 증거: 제안서 핵 = 분기 매출 ≥15%·영업이익 ≥20% (point-in-time). 계획 조건 = `close>MA50>MA150, 20일고가돌파, RVOL>=1.5, RSI<=75` (재무 0개). DART는 "인터페이스만 예약".
- 영향: 검증되는 것은 CAN SLIM 기반 Growth가 아니라 가격 모멘텀 프록시. 투자 판단 오독 유발.
- 조치: (a) Task 3 범위를 "가격액션 하위집합 검증"으로 명명하고 Growth 본검증 분리, 또는 (b) DART as-of 조인을 이번 플랜에 포함.

### F3. AVWAP 앵커 생산자 부재 — 전략 실행 불가 [High]

- 위치: 계획서 Task 2 `anchored_vwap(df, anchor_idx)` + Task 3 사용부.
- 트리거: 실데이터 적용 시 `anchor_idx` 공급원 없음.
- 증거: 앵커 탐지 모듈/Task가 계획서 어디에도 없음. 제안서 §5 앵커 = 이벤트(실적발표·수주·정책) — 재무/공시 영역이라 범위 밖. 테스트 픽스처는 리터럴 인덱스로 우회 가능하나 실전 입력이 정의되지 않음.
- 영향: AVWAP 전략이 end-to-end로 동작하지 않음 (우선순위 1위 전략).
- 조치: 계산 가능한 앵커 규칙(신고점·갭·거래량 급증)을 Task 2에 명시하거나, "앵커 수동 지정" 스코프로 축소.

### F4. 청산이 타 전략 것 — 검증물이 하이브리드 [High]

- 위치: 계획서 Task 4 ("기존 CCI 경로 default 유지") vs 제안서 §5 청산 규칙.
- 트리거: 4전략 진입 신호를 기존 청산 엔진에 통과시켜 MDD/Profit Factor 산출.
- 증거: 기존 `exit.py` = 역추세/CCI 시스템 (OVERSOLD 진입 전제, CCI±150·3% SL·20일 타임스톱). 제안서 청산(ATR 손절·20EMA 추적·AVWAP 이탈)은 계획서에 없음. 손익 = 진입×청산 조합의 산물이므로 측정값은 제안 전략의 것이 아님.
- 영향: MDD/Profit Factor가 하이브리드 시스템의 수치. 전략 채택 판단 근거로 무효.
- 조치: 전략별 청산 규칙을 Task 3/4에 추가, 또는 검증 스코프를 "진입 신호 품질"로 축소하고 P&L 지표 주장 삭제.

### F5. 리서치 도구에 데이터 공급 없음 [High]

- 위치: 계획서 Task 5 `KmomentumBacktestTool.execute(query="strategy=vcp")`, WFO 도구 동일.
- 트리거: 도구 호출 시 `prices`/`universe` 획득 경로 없음.
- 증거: Tool 프로토콜 정합성(`name/description/execute`)은 확인. 그러나 데이터 소스(pykrx 실시간 수집 vs 캐시 parquet vs 날짜 파라미터)가 인터페이스 어디에도 없음. Task 4 테스트는 픽스처로 우회하나, 도구 자체는 호출 불가능한 껍데기.
- 영향: Task 5(검증 루프의 최종 산출물)가 동작하지 않음.
- 조치: 도구 인터페이스에 데이터 획득 방식 명시.

## 4. Findings — 중간 결함

### F6. VCP 수축 횟수 3개 문서 불일치 [Medium]

- 제안서 "최근 3회 이상" vs 계획서 "수축>=2" vs 참조 문서 "2~4회". 백테스트 포함 기준이 달라짐. 하나로 통일. (참조 문서 ChartMill 원전은 "전형 2~4회"이므로 2도 근거는 있음 — 결정 후 3문서 일치시킬 것.)

### F7. 연도별 비용 배선 미정의 [Medium]

- `CostModel.sell_cost(price)` 호출점 4곳에 연도 정보 없음. Task 4 "CostModel에 연도별 세율 적용"은 구현 지시가 아님. 예: 매도일 연도로 `CostModel` 재생성 후 주입.
- 제약 병기: `BacktestSummary` 필드 추가 시 `empty_output`의 positional 생성(9인자)과 충돌하지 않으려면 기본값付き末尾 추가. `to_dict()` 반영 포함.

### F8. 국면·업종·수급 게이트 전부 누락 [Medium]

- 제안서 §4-3(3단계 분석)·§4-4(수급 가점)·§8(국면별 활성화표)이 계획서에 없음. 참조 문서 §5.6도 KR 매핑표 유지를 요구.
- 검증 자체는 가능하나 "실제 적용" 목표에는 하락장 노출이 무방비. 최소한 백테스트 리포트에 국면 조건부 성과 분해를 추가할 것.

## 5. Findings — 경미 (기록용, 착수 후 수정 가능)

- `get_sell_tax_rate(market, …)`의 `market` 인자 미사용 (시장구분 없음 명시와 모순).
- `MA50/MA150` SMA/EMA 미지정 (참조 문서는 `df.ta.sma`, 계획 Task 2는 `ema`만 정의).
- VI `고저폭 8%` 분모 미정의. `adjust_buy_price` 호출자 미지정 (Task 4 슬리피지 가산과 연결 필요).
- `vcp_tightness` 반환 키 미명세 (테스트에서 `contractions`/`last_contraction_pct` 추론).
- 상한가 임계 `0.299` 허용오차 근거 없음 (±30% 제한이면 0.30이 자연스러움 — 주석 1줄 권장).
- Review Focus "상한가 추격—Task 1 테스트가 핀" 문구 부정확 (실제 핀은 Task 4 이연 테스트).

## 6. Validation

- 실행한 것 (정확한 출력과 함께 기록):
  1. `pytest tests/test_backtest_engine.py -q` (repo addopts 그대로) → `12 passed` + `FAIL Required test coverage of 50% not reached. Total coverage: 11.52%`, exit 1. → F1 확정.
  2. 패치 수치 검증: `12950/9960-1 >= 0.299` → True, `12950/10000-1 >= 0.299` → False. → 패치된 Task 1 테스트 정합.
- 실행하지 않은 것: 제안서 외부 링크 유효성, KIS/pykrx 실제 데이터 수집, 전체 테스트 스위트 (계획 검증에 불필요).
- 독립 검증: `not_performed`. 본 보고서는 단일 세션 추론이며, 별도 세션 교차검토 없이 작성됨.
- 반증 시도 (기각됨): "addopts가 단일 파일 실행에도 50%를 넘길 수 있지 않나" → 실행 결과 11.52%로 기각. "Growth 재무 조건이 Task 3 어딘가에 있나" → 전문 검색 결과 없음으로 기각. "앵커 탐지가 Task 2 어딘가에 있나" → `anchor_idx`는 입력일 뿐 탐지 로직 없음으로 기각.

## 7. Coverage gaps

- `collector/universe_history.py` 내부: `get_universe_at_date` 존재만 확인, 상장폐지 포함 여부 미확인 (계획서 Task 4 Step 0 게이트가 다루므로 감사 범위에서 제외).
- `scripts/` 러너 10여 개의 `run_backtest` 호출부: kwargs 호출이라 시그니처 확장 안전성은 확인, 개별 러너의 옵션 전달 여부는 미확인.
- 제안서 §9 외부 URL 유효성: 클릭 검증 안 함.
- 참조 문서 §1~§2 스킬 표: 계획서 의존성으로만 취급, 스킬 실체 검증 안 함.

## 8. Next actions (우선순)

1. F1 실행 명령 수정 (전 Task, 기계적 — 즉시 가능).
2. F5 도구 데이터 소스 결정 (Task 5 설계 전제).
3. F4 청산 규칙 포함 여부 결정 — 스코프 축소 vs Task 3/4 확장 (제안서 §5 청산표가 원천).
4. F2 Growth 명칭/범위 결정 — 프록시 명시 vs 재무 포함 (제안서 §5 재무 조건이 원천).
5. F3 앵커 규칙 명시 (제안서 §5 이벤트 목록 중 계산 가능한 것).
6. F6 숫자 통일, F7 배선 명세 (+제약 병기), F8 국면 분해 리포트.
7. 그 후 Task 0(게이트)→Task 1 순으로 착수 가능.
8. 착수 후: 경미 항목 6건 정리.

## 9. 참고: 본 감사 이전 패치분 검증 상태 (2026-11-12)

- #2 Task 1 인터페이스 (`prev_close` 인자) — 정합. 테스트 수치 실행 검증 완료.
- #3 `out.trades` 비교 버그 2건 (`>= 0`, `== 0`) → `len()` 수정 — 정합.
- #4 ProfitFactor 정의 추가 — Task 4 Step 3 명세 정합. 단, `empty_output` positional 생성과의 충돌 제약은 본 보고서 F7에 병기 (패치 시점 이후 발견).
- A 아키텍처 1줄 (외부 엔진 미채택 사유) — 타당.
- B Step 0 생존편향 게이트 — 타당. 단, 게이트 통과 기준(상장폐지 포함 여부 확인 방법)이 `universe_history` 미검토로 인해 감사 범위 밖 (Coverage gaps 참조).
