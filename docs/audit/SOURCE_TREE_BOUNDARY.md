# 소스 트리 경계 — `src/` vs `trading_engine/src/`

**작성일**: 2026-09-03 · **상태**: 확정 (FIX_PLAN Phase 4a)

## 규칙

| 트리 | 역할 | 신규 코드 |
|------|------|----------|
| `src/` | FastAPI 서비스 + 레거시 엔진 (backtest/broker/collector/core/database/executor/indicators/portfolio/regime/research/rule_engine) | 서비스 계층만 (API·DB·브로커·수집·리서치). 퀀트 로직 금지 |
| `trading_engine/src/trading_engine/` | 현행 퀀트 엔진 (backtest/data/evaluation/execution/features/risk/signal/strategy) | 퀀트 로직은 전부 여기 |

## 동명 모듈 주의 (8개 중복)

`backtest`, `broker`, `collector`, `executor`, `indicators`, `portfolio`, `regime`, `research`가 양쪽에 존재하며 **서로 다른 API**다 (예: `backtest.engine`이 양쪽에 있고 시그니처 상이).

- import 시 패키지 경로를 항상 명시: `src.backtest...` vs `trading_engine...`.
- 테스트 실행은 트리별 분리: 루트 `pytest tests`, 엔진 `pytest trading_engine/tests` (+ `PYTHONPATH=trading_engine/src`).
- 테스트 커맨드는 `AGENTS.md` Commands 표 참조 (엔진은 `-o addopts=""`로 루트 커버리지 게이트 우회).

## README 정정 메모

루트 README의 `libs/`, `services/` 디렉토리는 현재 존재하지 않는다 (스캐폴드 미생성). 생성 시 이 문서 규칙을 따른다.
