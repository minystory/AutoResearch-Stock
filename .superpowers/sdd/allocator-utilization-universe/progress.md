# SDD ledger — plan: docs/superpowers/plans/2026-11-26-allocator-utilization-universe.md

## Ruling: 인라인 실행 — 직접 수행 우선 — 서브에이전트 미사용
- 계획서가 subagent-driven-development를 요구하나, 사용자 상시 제약(조사·리뷰 작업 서브에이전트 위임 금지, 직접 수행)이 상위 지시이므로 인라인으로 전 Task를 직접 실행한다.
- 잘못됐을 경우 비용: 병렬화 이점 상실, 순차 실행으로 소요 시간 증가.

## Ruling: Task 1 기준선 완료로 간주 — 재실행 생략
- 계획서 전제(`allocator-validation-20261126.json`의 `wfo: []`, `gate` 누락)와 달리, 현재 파일은 v4 교정 재검증 완료 상태(`wfo` 19폴드, `gate` FAIL 부착, 지문 `722084f0…`)이다.
- 오염본은 `-contam.json`으로 분리 보관했고, 리포트 `allocator-validation-20261126.md`가 v3 대비 변동 원인을 기록했으므로 Task 1 Step 2 재실행은 생략하고 테스트 통과 확인만 수행한다.
- 잘못됐을 경우 비용: 기준선과 계획서 명령어 간 불일치. 재현 명령은 리포트 §7에 보존된다.

## Ruling: 설계서 §2.1 수치는 오염본 기준 — v4 교정 수치로 대체
- 설계서가 인용한 OOS `+50.96%`는 ETF 혼입 오염본 수치로 무효 폐기됐다. 교정본 OOS `-10.82%`(Sharpe `-0.37`)를 공식 기준선으로 사용한다.
- Phase 2 정책 비교는 IS+장기 구간만으로 수행하고 OOS는 Phase 3에서 단 1회만 실행한다(사전 등록 원칙 유지).

## Ruling: gitnexus 도구 부재 — grep 기반 영향도 확인으로 대체
- 실행 환경에 gitnexus MCP 도구가 없으므로, 심볼 수정 전 `grep`으로 호출부를 직접 확인하고 리더기에 기록한다.

## Ruling: Task 9 Steps 1~3 차단 — 실데이터 수집 불가, 합성 스모크로 대체
- pykrx `get_market_cap`이 인코딩 파손(KeyError)으로 실패했고, FDR KRX 상장목록도
  응답 파싱 실패다. 실 PIT 스냅샷·2015~2020 pykrx 수집 불가.
- OOS 격리 원칙상 실데이터 확보 전에는 Phase 2 비교·단 1회 OOS 실행을 수행하지 않는다.
- 합성 2종목으로 v4_overlay 공식 파이프라인을 검증했다(OOS 자본 노출 45.68%, 게이트·잔여 알파 부착).
  실데이터 확보 후 Phase 2(IS+장기 동결) → Phase 3(단 1회 OOS) 순서로 진행한다.
- 잘못됐을 경우 비용: 합성 검증은 메커니즘 확인용이며 실효성 근거가 아니다.

## Ruling: F2 수정 검증 완료 — 구조적 초과 해소
- 동일 합성 스트레스(목표 70%): 수정 전 최대 100.73%·평균 90.65% →
  수정 후 최대 73.2%·평균 70.61%. 잔여 초과분은 MTM 드리프트(원가 기준 규율은 유지).
- F1: `invested[-1] == 0.0` 확인. mypy·ruff·S-003 모두 베이스라인 동일.
- 부족분만 환매하면 주식+ETF 합산이 목표를 초과한다(합성 측정 평균 90.65%).
  주식 매수분만큼 ETF를 1:1로 대체 환매해 합산 노출을 목표에 묶는다(단, 보유분 상한).
- 계획서 문구(부족분)와 다르나, 계획서 공식(미투자 잔여분 보충)의 의도에 부합한다.
- pykrx `get_market_cap`이 인코딩 파손(KeyError)으로 실패했고, FDR KRX 상장목록도
  응답 파싱 실패다. 실 PIT 스냅샷·2015~2020 pykrx 수집 불가.
- OOS 격리 원칙상 실데이터 확보 전에는 Phase 2 비교·단 1회 OOS 실행을 수행하지 않는다.
- 합성 2종목으로 v4_overlay 공식 파이프라인을 검증했다(OOS 자본 노출 45.68%, 게이트·잔여 알파 부착).
  실데이터 확보 후 Phase 2(IS+장기 동결) → Phase 3(단 1회 OOS) 순서로 진행한다.
- 잘못됐을 경우 비용: 합성 검증은 메커니즘 확인용이며 실효성 근거가 아니다.

## Ruling: ruff 복잡도 지표 1건 증가 수용
- `compare_kmomentum_s003.py` main() 분기·명령행 5종이 계획서 필수 요구사항이라
  사전 위반 범주(PLR0912/0913/0915/0917)의 수치만 증가했다. 신규 규칙 위반 0건.
- main() 구조 개편은 v3 동결 경로 파손 위험이 있어 범위 밖으로 둔다.

## Progress
- [x] Task 1: 기준선 확인 (wfo 19 + gate FAIL 존재, 관련 테스트 30개 통과)
- [x] Task 2: 엔진 다중 leg 폴백 + 진단 카운터 (테스트 3개 추가, 관련 스위트 49개 통과, 커밋 보류)
- [x] Task 3: PolicyV4PureEquity + DD 복귀 옵션 (테스트 3개 추가, ruff·mypy 신규 오류 0건, 커밋 보류)
- [x] Task 4: CoreOverlay ETF 루프 (테스트 3개 추가, 관련 스위트 61개 통과, ruff·mypy 신규 오류 0건, 커밋 보류)
- [x] Task 5: 잔여 알파 + 동적 용량 게이트 (테스트 2개 추가, 관련 34개 통과, 신규 오류 0건, 커밋 보류)
- [x] Task 6: 러너 v4 정책·180일 WFO·자동 게이트 (테스트 2개 추가, 관련 34개 통과, 신규 오류 0건, 커밋 보류)
- [x] Task 7: PIT 유니버스 (테스트 2개 추가, 관련 11개 통과, 신규 오류 0건, 커밋 보류)
- [x] Task 8: 장기 캐시 역방향 확장 (테스트 2개 추가, 관련 10개 통과, 신규 오류 0건, 커밋 보류)
- [x] Task 9: 품질 게이트·DEVLOG (부분: 합성 스모크·전체 게이트 완료, 실데이터 Step 1~3 차단)

## Task 9 completion
- tests/ 468 passed·1 skipped, trading_engine 230 passed.
- ruff 신규 규칙 위반 0건(복잡도 지표 1건 증가, 사전 위반 범주·수용 기록).
- mypy 베이스라인과 동일. S-003 2파일 diff 0줄.
- DEVLOG.md 상단에 v4 결과·차단 사유 기록.
- 커밋 완료(브랜치 `sdd/allocator-v4-redteam-fixes`, main 무변경, 푸시 미수행):
  4f1cd4b fix(backtest), 7b738b1 feat(portfolio), fba80db feat(research),
  40b2711 feat(scripts), 0e26663 docs(research), c7e0777 docs(DEVLOG 후속).
  src 6파일(backtest/engine·summary, collector/universe_history,
  portfolio/allocation·risk, research/allocator_validation),
  scripts 수정 2파일(compare_kmomentum_s003·extend_cache) + 신규 1파일(build_pit_universe),
  tests 수정 5파일 + 신규 3파일(allocator_overlay·compare_runner_gate·pit_universe),
  docs(v4 리포트·유니버스·오염본·DEVLOG·원장). `.opencode/*.json` 변경분은 환경발생, 손대지 않음.

## Task 2 completion
- `src/backtest/summary.py`: `BacktestOutput.diagnostics` 추가.
- `src/backtest/engine.py`: 만석 leg 사전 필터링 폴백, `all_legs_full_skips`·`price_exceeds_slot_skips` 계측, 결과에 진단 포함.
- 잔여 ruff PLR0917 1건·mypy 6건은 기존 오류(베이스라인 동일).
- 커밋 보류(사용자 상시 제약: 명시적 지시 없이 커밋 금지).
