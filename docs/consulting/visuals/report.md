# AutoResearchStock A to Z 파이프라인

전체 워크플로우는 준비·수집에서 검증, 실행 코어, 모의 운영, 기록까지 26단계로 이어진다. 판단은 D일 종가로 하고 체결은 D+1 시가로 한다.

![연구에서 검증, 모의 운영까지 이어지는 전체 워크플로우](01_workflow_overview.png)
*Sources: AGENT_GUIDELINES.md §P0; docs/research/data-collection-rule-20261220.md; docs/research/core-engine-architecture-spec-20261218.md; DEVLOG.md 2026-12-31*

검증은 Step0부터 Stage 2까지 다섯 관문을 순서대로 통과해야 OOS를 한 번 열 수 있다.

![검증은 다섯 관문을 순서대로 통과해야 OOS를 한 번 열 수 있다](02_validation_gates.png)
*Sources: docs/research/step0-g0-standard.md; docs/research/oos-policy-20261205.md; src/research/validation_v2.py; src/research/g0_checks.py*

하루 운영은 개장 페이즈(집행), 장중 동기화, 마감 페이즈(결정 큐 적재) 순서로 돈다.

![하루 운영은 개장 집행, 장중 동기화, 마감 결정의 순서로 돈다](03_live_daily_timeline.png)
*Sources: scripts/run_live_trading.py; src/executor/live_open_phase.py; src/executor/live_close_phase.py; docker-compose.live.yml*

단계별 상세(아키텍처·기능·규칙)는 report.html의 A to Z 표에 있다.
