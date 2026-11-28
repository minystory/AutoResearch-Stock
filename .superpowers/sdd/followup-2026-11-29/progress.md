# SDD ledger — plan: docs/superpowers/plans/2026-11-27-edge-discovery-ic-strategy.md (follow-up 2026-11-29)

## Setup
- Spec: `docs/superpowers/specs/2026-11-27-edge-discovery-ic-strategy-design.md` (authority).
- Executor: inline (executing-plans + tdd + verification-before-completion loaded).
- Branch: `sdd/edge-discovery-ic-strategy` (main 아님, 격리됨).
- BASE: follow-up 시작 전 `git rev-parse HEAD` = eb6e6af (chore save) — Task별 BASE는 각 작업 시작 시 기록.
- Pre-flight: 원본 plan Task 1~7 complete 확인 (progress.md). follow-up 4건 중 2건 실행 가능, 2건 차단.

## Triage (2026-11-29 KST)
- F1 OHLCV 실서버 연동 검증: BLOCKED — `OHLCV_MCP_TOKEN` 미설정 (venv 확인: TOKEN_MISSING). `require_token` 안내 동작은 기존 테스트로 커버. 실측은 토큰 확보 후.
- F2 `filter_pit_fundamentals` CLI 연결: READY — 함수는 존재, CLI 미연결 (grep: `run_edge_discovery.py`에 `filter_pit` 언급 0건). 최소 연결: `--pit-file` + `--pit-max-debt-ratio` 추가, 일자별 universe 필터.
- F3 KRX 해제 후 `flow_drift` IS: BLOCKED — `data/shared_cache/investor_flow` 없음, KRX 7일 차단 중 (11-28 기준). 수급 캐시 없이 `skipped_no_flow_data` 유지가 정상.
- F4 `risk_adj_momentum` 진단 1~2건: READY — IS 캐시 295종목 존재, OOS 격리·S-003 동결·사후튜닝 금지 준수하며 IS-only 진단만 수행.

## Seams (TDD)
- Seam 1: `scripts/run_edge_discovery.py::main` CLI (`--pit-file`, `--pit-max-debt-ratio`) — 무엇을 잡는가: PIT 파일 제공 시 universe가 일자별 `filter_pit_fundamentals`로 축소됨. 무엇을 놓치는가: PIT 파일 형식 오류 시 메시지 품질.
- Seam 2: `load_pit_records(path)` — 무엇을 잡는가: JSON → `PitFundamentalRecord` 변환·검증. 무엇을 놓치는가: DART 원본 정합성 (범위 밖).

## Ruling: PIT 필터 적용 위치 — universe 일자별 축소
- 발견: `run_edge_discovery`는 `make_universe` 후 `universe`를 `run_backtest`·`run_cross_sectional_backtest`에 그대로 전달하고, cross_sectional은 `universe.get(day)` 멤버만 랭킹한다.
- 결정: `--pit-file` 제공 시 `universe[day] = filter_pit_fundamentals(universe[day], records, day)`로 축소. score 패널은 그대로 두고 universe로만 차단 (PIT가 진입 후보 제외라는 설계 §3.2(C)에 부합, 기존 동작 미제공 시 0 변경).
- 비용: universe 축소가 short_reversion까지 함께 영향을 주나 PIT 부정 스크리닝이 전 후보 공통 tail-risk 제외라는 설계에 정합. 오적용 시 IS 리포트에만 영향, S-003·OOS 무영향.

## Ruling: PIT 파일 형식 — JSON 리스트 고정
- 결정: `[{code, available_date: YYYY-MM-DD, operating_income: float|null, debt_ratio: float|null}]`. CSV·Parquet 미지원 (최소 연결, 파서 분기 금지).
- 비용: 대용량 DART 덤프 사용 시 변환 스크립트 별도 필요. 잘못된 형식은 `SystemExit(2)` + 사유 출력 (argparse 관례).

## Ruling: PLR0915 수용 — 기존 복잡도 규칙, 신규 위반 0건
- `ruff check scripts/run_edge_discovery.py`는 PLR0915 1건만 보고 (main statements 초과).
- 원본 plan ledger에도 동일 규칙이 74 statements로 기록되어 있었고, 이번 연결은 helper 추출로 main 증가를 +1 호출로 억제 (B904 해소됨, 테스트 파일 ruff clean).
- DEVLOG 11-27~28 관례대로 복잡도 지표는 계획서 사양으로 수용, 신규 규칙 위반 0건으로 판정.

## Progress
- [x] F2: CLI 연결 (RED→GREEN 확인)
  - RED: `tests/test_pit_cli.py` 신규 4건 → `ImportError: apply_pit_universe_filter` 확인.
  - GREEN: `load_pit_records` + `apply_pit_universe_filter` + `_universe_with_pit_filter` + `--pit-file/--pit-max-debt-ratio` + payload config 기록 구현.
  - tests: 최종 코드 `test_pit_cli + test_investor_flow_and_pit` 7 passed (0.74s) + `test_run_edge_discovery` 2 passed (181.95s, 최종 코드 재실행 완료) = 관련 9건 전 통과.
  - 미제공 시 기존 동작 0 변경 (기존 CLI 테스트 회귀 목적).
  - ruff: `tests/test_pit_cli.py` clean, `scripts/run_edge_discovery.py` PLR0915 기존 1건만 (신규 규칙 0건). mypy: 해당 파일 신규 오류 0건.
  - S-003 diff 0줄 확인 (`paper_trade.py`, `position_tracker.py` 무변경).
- [x] F4-D1: IC 부호 vs long 성과 불일치 (IS-only, 코드 변경 없음)
  - 근거: `edge-discovery-is-20261127.json` risk_adj IC H1~H20 -0.021~-0.043 (t -3.2~-7.3, 유의한 음수)이나 Q5-Q1 bps는 -3.58/+1.95/+2.05/-5.53으로 0 근처·부호 불일치.
  - long top_k=10 백테스트 +22.6%/0.38 (233 trades, avg_hold 42.9d)은 시장(102110 IS -4.29%, 금번 실측) 및 placebo 중앙값(-45.81%/-0.29) 대비 초과이나, attribution 잔여 알파 t=0.75<2.0으로 FAIL 유지.
  - 해석: 단기 횡단면 랭킹 엣지가 아니라 저회전(버퍼)·노출·시장 타이밍 기여 가능성 — 랭킹 알파로 승격할 근거 없음. 판정 유지 (FAIL), 파라미터 변경 없음.
- [x] F4-D2: top_k 민감도 (IS-only 기존 jitter 재해석, 신규 실행 없음)
  - 근거: 동일 JSON jitter profits top_k 8→5,351,016 / 10→2,259,641 / 12→3,631,771 — 전부 양수이나 비단조 (10 최소, 약 2.4배 스프레드).
  - 해석: 부호 안정·크기 민감. 최선(8) 채택은 사후튜닝이므로 명시적 미채택. residual_alpha FAIL이 지배적이므로 승격 없음.
- BLOCKED F1: `OHLCV_MCP_TOKEN` 미설정 (TOKEN_MISSING 실측). 토큰 값 요구·출력 금지 (P0-A). 설정 후 `refresh_cache_from_server` 실측 필요.
- BLOCKED F3: `data/shared_cache/investor_flow` 없음 + KRX 차단 중 → `flow_drift` IS는 `skipped_no_flow_data` 유지가 정상. 차단 해제 후 1회 실행.
