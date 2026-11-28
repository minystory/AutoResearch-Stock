# SDD ledger — plan: docs/superpowers/plans/2026-11-27-edge-discovery-ic-strategy.md

## Setup
- Spec: `docs/superpowers/specs/2026-11-27-edge-discovery-ic-strategy-design.md` (read, authority).
- Executor: inline (executing-plans + test-driven-development loaded).
- Branch: `sdd/edge-discovery-ic-strategy` (main 아님, 격리됨).
- BASE: TBD per task (task-start 상당: 각 Task 착수 시 `git rev-parse HEAD` 기록).

## Ruling: 서브에이전트 미사용 — 직접 수행
- 계획서 요구(subagent-driven-development)와 무관하게 사용자 상시 제약(직접 수행)이 상위.
  executing-plans + TDD로 인라인 실행, 최종 리뷰는 self-review로 수행하고 한계를 보고한다.

## Ruling: gitnexus 도구 부재 — grep 기반 영향도 확인으로 대체
- 실행 환경에 gitnexus MCP가 없다. 심볼 수정 전 `grep`으로 호출부를 직접 확인한다.

## Ruling: Task 커밋 보류 — 사용자 승인 후 일괄 또는 단위 커밋
- 계획서 Step 5의 커밋 단계와 사용자 상시 제약(명시적 지시 없이 커밋 금지)이 충돌.
  구현·테스트까지 수행하고 커밋은 보류, 최종 보고 시 승인 요청한다.

## Ruling: Task 7 Step 2 수급 실수집은 차단 시 생략
- pykrx가 본 환경에서 파손 상태(전 세션 KeyError, 본 세션 실측: 빈 DataFrame 반환).
  `fetch_investor_flow`는 설계대로 loud 실패(ValueError)하고 `_load_flows`가
  건너뛴다. Step 2 생략 확정, Step 1 결과(flow_drift 스킵 기록)로 리포트를 확정한다.

## Pre-flight: 공유 인터페이스 점검 (생산→소비 순서, 충돌 없음)
| 생산 Task | 소비 Task | 내용 | 판정 |
|---|---|---|---|
| T1 `factor_ic` | T6 runner | `evaluate_factor_ic`, `FactorIcReport` | 순서대로 진행, 충돌 없음 |
| T2 `alpha_candidates` (reversion 3함수) | T3(같은 파일에 momentum 추가), T4(같은 파일에 flow 추가), T6 | 동일 파일 순차 확장 | 충돌 없음 (Task 순서 준수) |
| T3 `cross_sectional` | T6 | `run_cross_sectional_backtest` | 충돌 없음 |
| T4 `investor_flow` | T6 | flow 캐시/스코어 | pykrx 실측은 Task 7 Step 2에서만, 단위 테스트는 모킹 |
| T5 `edge_stress` | T6 | `evaluate_edge_stress` | 충돌 없음 |
| T2 engine 분기 | T6 (소비만) | `strategy="short_reversion"` | 기존 분기 무변경, 충돌 없음 |

## 환경 검증 (세션 내 실측)
- `ma(df, period)`, `rsi(df, period)` 존재 (`src/indicators/technical.py`).
- `is_limit_up(df_row, prev_close)`, `get_sell_tax_rate(year)` 존재 (`kr_guard.py`).
- `CostModel` (`engine.py`), engine 전략 allowlist + `_KM_EXIT` + s003/allocator 분기 확인.
- 공유 캐시 295종목, 2021-01-04~2026-11-23 → IS(2021~2023) 커버됨.
- `.venv\Scripts\python.exe` 사용 (계획서 명령 준수).

## Ruling: 공시 미확보 종목 통과 — 부정적 스크리닝 의미 준수
- 초기 구현은 미확보 종목 배제(fail-closed)였으나, 계획서 스케치(asof 이전
  공시 없으면 "통과")와 Review Focus(미래 레코드 배제만 요구)가 우선이다.
  부정적 스크리닝은 입증된 악재만 제외하므로 미확보는 통과시킨다.

## Ruling: PIT 기록·규칙 파일 책임 분리
- `PitFundamentalRecord` + 수집/캐시 I/O는 `investor_flow.py`(데이터 계층),
  `score_flow_drift` + `filter_pit_fundamentals`는 `alpha_candidates.py`(규칙 계층).
  테스트 임포트를 이에 맞춰 배치한다.

## Ruling: Fast-Fail 부호 기준 — 스펙 §3.1 abs() 준수
- 계획서 Task 1 스케치는 역상관→False를 기대하지만, 스펙 §3.1 공식은
  `abs(mean_ic) >= 0.02 and abs(ic_t_stat) >= 2.0`으로 부호 무관 판정이다.
  스펙을 기준으로 abs()를 구현하고, 테스트는 예측 양의 상관→True·0 스코어→False로 검증.
  부호 반전 활용은 Layer 2 후보 설계 시점 판단으로 둔다.

## Ruling: 복잡도 지표 수용 — cross_sectional (Task 6 선례와 동일)
- `run_cross_sectional_backtest`의 PLR0913(9개 인자)·PLR0915는 계획서 지정 인터페이스
  그대로 구현한 결과이며, engine.py의 기존 위반과 동급이다. 기능 분해로 지표를
  낮추면 계획서 시그니처에서 벗어나므로 수용한다. 신규 규칙 위반 0건.

## Ruling: 인덱스 타입 통일 + 일자 기록 보장
- `pd.Timestamp(day) in DatetimeIndex`는 True지만 `date in DatetimeIndex`는
  False다. 러너 패널(`_score_panel`, `_flow_panel`) 키를 `pd.Timestamp`로 통일하고,
  `evaluate_factor_ic`·`cross_sectional` 조회도 Timestamp 기준으로 맞췄다.
- 리밸런스일에 패널이 없어도 일자 기록(equity/invested append)은 건너뛰지 않는다.
  기존 `continue`는 기록 누락 → `build_equity_curve` 길이 불일치를 유발했다.

## Ruling: 복잡도 지표 수용 — run_edge_discovery main (Task 6 선례와 동일)
- `main()`의 PLR0915(74 statements)는 계획서 지정 CLI·파이프라인을 그대로
  구현한 결과이며, engine.py·cross_sectional.py의 기존 위반과 동급이다.
  신규 규칙 위반 0건. B023은 기본값 바인딩 def로 해소, T201은 sys.stdout으로 통일.

## Ruling: 엔진 short_reversion 청산 분기 UnboundLocalError 수정
- 파이프라인 종단 테스트에서 발견: `exit_short_reversion` HOLD 반환 시
  `km_action` 미바인딩으로 후행 `if km_action == "EXIT"`에서 크래시.
  Task 2 테스트는 진입이 최종일에 몰려 청산 분기를 타지 않아 미검출(블라인드 스팟).
- 수정: 해당 분기에서 `km_action = "HOLD"` 명시 바인딩 + HOLD·TIME_STOP 관통
  회귀 테스트(`test_short_reversion_holds_through_bars_and_time_stops`) 추가.

## Progress
- [x] Task 1: Rank IC 하네스 (22cdea8)
- [x] Task 2+3+4: 후보 계층 일괄 — 공유 모듈(alpha_candidates.py)로 계획서 단위 분리 불가 (048bcff)
- [x] Task 5: 4중 스트레스 게이트 (7641dde)
- [x] Task 6: 탐색 CLI (390edd0)
- [x] Task 7: IS 실행 + 품질 게이트 + 트랙 문서 (659983d)
- 푸시 완료: origin/sdd/edge-discovery-ic-strategy (main 무변경)
