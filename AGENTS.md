# AutoResearchStock

> **규칙 파일 (.opencode/rules.md)**: 이 프로젝트의 모든 AI 에이전트 행동 규칙은 `.opencode/rules.md`에 통합되어 있습니다.
>
> 신규 프로젝트 생성 시 이 템플릿에서 복사하여 사용하십시오.
> `AutoResearchStock`과 같은 플레이스홀더를 실제 프로젝트 정보로 교체하세요.

---

## ⚡ Phase 0: Auto-Initialization Trigger

이 프로젝트가 **템플릿에서 막 복사된 상태**라면, 아래 조건이 감지됩니다:

**감지 조건**: `README.md` 파일에 `AutoResearchStock` 문자열이 존재하지 않는가?
- ✅ 예 → **미초기화 상태**. 즉시 초기화 절차를 진행하십시오.
- ❌ 아니오 → **이미 초기화됨**. 정상 작업 진행.

### 초기화 절차 (AI 에이전트 자동 수행)

```
1. 사용자 확인: "템플릿 상태가 감지되었습니다. 자동 초기화를 진행할까요?"
2. 확인 시: python scripts/bootstrap.py 실행
3. bootstrap.py가 모든 {PLACEHOLDER}를 사용자 입력값으로 치환
4. .env.example → .env 복사
5. opencode.json name 필드 자동 설정
6. 초기화 검증: common-ai-rules.md §7 체크리스트 확인 (잔여 플레이스홀더·타 프로젝트 참조 점검)
7. 검증 완료 후 DEVLOG.md 첫 항목 기록
```

> AI 에이전트는 이 섹션을 읽는 즉시 미초기화 상태를 감지하고
> 사용자 승인 하에 자동으로 초기화를 수행해야 합니다.

---

### ⚠️ 템플릿 동기화 주의사항 (Sync Warning)

`scripts/sync_template.py`로 템플릿 변경사항을 기존 프로젝트에 전파할 때,
**`AGENTS.md`** 와 **`.opencode/rules.md`** 는 프로젝트별 고유 내용을 포함하고 있으므로 **자동 덮어쓰기되지 않습니다.**
이 두 파일은 Phase 0 / §0 섹션만 마커 기반으로 동기화되며, 나머지 프로젝트 고유 내용은 수동 병합이 필요합니다.

> `agent_knowledge/shared/rules/` 아래 공통 규칙 파일은 자동 동기화됩니다.

---

## ⚡ 세션 시작 절차 (MANDATORY — 첫 응답 전 실행)

사용자의 첫 메시지에 응답하기 전에 아래 절차를 **반드시 순서대로** 실행하십시오.

```
[1] READ sessions/session_latest.json
    → 이전 세션 작업 내용·핵심 결정·실패·현재 상태 파악
    → 이 파일 하나로 전체 컨텍스트 복원 가능

[2] READ DEVLOG.md 상단 (최근 1~2개 항목)
    → 최근 작업 이력과 변경 파일 목록 확인

[3] READ agent_knowledge/WIKI_INDEX.md
    → 현재 태스크와 관련된 Wiki 문서 검색·로딩

[4] READ AGENT_GUIDELINES.md §P0 (P0 규칙)
    → 절대 위반 불가 규칙 확인

[5] READ agent_knowledge/shared/rules/ROUTING.md
    → 현재 태스크가 어떤 규칙 카테고리에 해당하는지 결정

[6] READ ROUTING.md 결정 트리가 가리키는 규칙 파일
    (common-ai-rules.md / coding-standards.md / documentation.md 중 1+)

[7] 사용자에게 "컨텍스트 복원 완료" 보고 후 작업 시작
    → 예: "이전 세션: AGENT_GUIDELINES.md 개선, CI 워크플로우 추가 상태.
            현재 21개 커밋 origin/main 푸시 완료, 작업 시작합니다."
```

> **읽은 파일 목록을 작업 시작 전 사용자에게 보고하십시오.**
> 예: "규칙 로딩 완료: ROUTING.md → Session Termination 확인"
> `P0 규칙`은 `AGENT_GUIDELINES.md §P0`에 정의되어 있습니다.

---

## Tech Stack

- Python 3.13+, FastAPI, SQLAlchemy 2.0, PostgreSQL 16
- Ruff (lint/format), mypy (type check), pytest (test)
- Docker Compose (deployment), Prometheus + Grafana (monitoring)

## Commands

| Task | Command |
|------|---------|
| Run tests | `python -m pytest tests/ -x -q` |
| Run engine tests | `PYTHONPATH=trading_engine/src python -m pytest trading_engine/tests -q --no-cov -p no:cacheprovider -o addopts=""` |
| Lint check | `python -m ruff check src/` |
| Format | `python -m ruff format src/` |
| Type check | `python -m mypy src/ --ignore-missing-imports` |
| Run all checks | `python -m pytest tests/ -x -q && python -m ruff check src/ && python -m mypy src/ --ignore-missing-imports` |

> **백테스트·가격 캐시**: `data/shared_cache/*.pkl`은 pandas 3.x로 작성됐다. 전역 Python(pandas 2.3.3)에서는 `pd.read_pickle`이 `NotImplementedError`로 실패하므로, `run_hybrid_v3.py`·`check_pit_export.py --panel-codes` 등 패널 실행은 `.venv/Scripts/python.exe`를 사용한다.

## 데이터 수집 규칙 (MANDATORY — ADR-038)

외부 API 데이터 수집(OpenDART, KIS, KRX/Naver 보조 포함) 시 아래 정본 규칙을 **반드시** 따른다.

- 정본: `docs/research/data-collection-rule-20261220.md` / 결정: `docs/decisions/ADR-038.md`
- **운영자 승인 후 실행** 및 데이터 수집 단계 OOS(`2024+`) 수익률·자산곡선 미열람.
- **OpenDART**: 일일 안전 상한 `18,000`회(`src/collector/dart_quota.py::DailyCallLedger` 또는 `dart.api_call_log`), 실제 HTTP 시도마다 카운트. 상한 도달 시 즉시 중단·체크포인트 보존. `HTTP 429`는 재시도 금지(`DartRateLimitError`), `status=020` 무재시도(`DartQuotaApiError`), 전역 rate limiter(또는 최소 `0.5s` 간격) 경유.
- **KIS**: 모든 호출은 `src/collector/kis_gate.py::KisCallGate` 경유(`0.35s` 간격 + 지터, 일 `20,000`회 상한, 스로틀/차단 쿨다운).
- **OHLCV 공유 DB/데이터 사용**: OHLCV 데이터를 사용하기 전에 `D:\Agent Project\OHLCV\docs\agent-usage\README.md`를 읽고, 사용 후 `D:\Agent Project\OHLCV\docs\agent-usage/`에 사용기록(`YYYYMMDDTHHMMSSZ-AutoResearchStock-<slug>.md`)을 작성해 `OHLCV` 저장소에 트레일러와 함께 `--only` 커밋한다. *(코드 수정·컨테이너 재기동은 `D:\Agent Project\OHLCV\docs\agent-ledger\README.md` 참조)*
- **시크릿**: `DART_API_KEY`·`KIS_*`·DB 비밀번호는 `.env`에서만 읽고 로그·원장·manifest·채팅에 출력 금지(`P0-A`).
- **기록**: 수집 전 예상 호출 수, 수집 후 실제 호출 수·원장·커버리지·SHA-256 manifest·PIT 불변성 감사를 `DEVLOG.md`와 `docs/research/`에 기록.

## 가설 생성 규칙 (MANDATORY — ADR-039)

- **모든 신규 가설은 `CCI9` 기반 진입(Entry) 신호 + 추가 요소(필터·오버레이·유니버스·자산 등) 형태로만 생성한다.**
- **진입 지표 비의존 청산 (`CCI` 청산 사용 절대 금지)**: 매수 체결 이후 청산(Exit) 단계에는 `CCI`(`CCI9`·`cci_fast`·`cci_slow`)를 포함해 **매수 진입 시점 판단에 사용한 어떤 진입 지표·신호도 사용하지 않는다**. 진입 모듈과 청산 모듈은 완전히 직교(Orthogonal) 분리하며, 신규·개선 청산(손절·익절·트레일링·추세이탈 포함)은 진입 전략과 무관하게 가격·`ATR`·거래량·`Donchian` 기반 공통 기계적 청산(`TrendTrailingExitPolicy` 등)만 사용한다(레거시 동결 파일 `cci_tuned_fr_b60_*` 제외).
- **청산 2분리 원칙 (손실 청산 vs 수익 청산 엄격 분리)**: 청산 로직은 반드시 **① 진입 후 손실 청산(최소 손실 방어)**과 **② 진입 후 수익 청산(최대 이익 회수)** 2가지로 엄격히 분리한다. 손실 청산 규칙(손절·투매방어·손실 정체 청산)은 **수익권(`pnl > 비용버퍼/본절기준`) 포지션을 침범해 청산해서는 안 되며**, 두 구간의 목표·지표·발동 조건을 독립 설계한다.
- 기존 생성 가설(`H-001`~`H-025`, 미등록 Step0 실패 트랙 포함)은 제외 목록으로 재사용·재명명·파라미터 변경 금지.
- 신규 가설 ID는 `H-026`부터 부여하며, 사전 등록 시 `docs/research/hypothesis-generation-rule-20261220.md` 체크리스트와 `ADR-037`·`ADR-038`·OOS 정책을 준수한다.

## Conventions

- Python 3.11+ type annotations required (`from __future__ import annotations`)
- Line length: 100
- `structlog` for logging, never `print()`
- SQLAlchemy 2.0 style queries (no legacy `Query` API)
- Commit messages follow Conventional Commits (`feat:`, `fix:`, `chore:`, etc.)

<!-- gitnexus:start -->
# GitNexus — Code Intelligence

This project is indexed by GitNexus as **AutoResearch-Stock** (26032 symbols, 40866 relationships, 300 execution flows). Use the GitNexus MCP tools to understand code, assess impact, and navigate safely.

> Index stale? Run `node .gitnexus/run.cjs analyze` from the project root — it auto-selects an available runner. No `.gitnexus/run.cjs` yet? `npx gitnexus analyze` (npm 11 crash → `npm i -g gitnexus`; #1939).

## Always Do

- **MUST run impact analysis before editing any symbol.** Before modifying a function, class, or method, run `impact({target: "symbolName", direction: "upstream"})` and report the blast radius (direct callers, affected processes, risk level) to the user.
- **MUST run `detect_changes()` before committing** to verify your changes only affect expected symbols and execution flows. For regression review, compare against the default branch: `detect_changes({scope: "compare", base_ref: "main"})`.
- **MUST warn the user** if impact analysis returns HIGH or CRITICAL risk before proceeding with edits.
- When exploring unfamiliar code, use `query({search_query: "concept"})` to find execution flows instead of grepping. It returns process-grouped results ranked by relevance.
- When you need full context on a specific symbol — callers, callees, which execution flows it participates in — use `context({name: "symbolName"})`.
- For security review, `explain({target: "fileOrSymbol"})` lists taint findings (source→sink flows; needs `analyze --pdg`).

## Never Do

- NEVER edit a function, class, or method without first running `impact` on it.
- NEVER ignore HIGH or CRITICAL risk warnings from impact analysis.
- NEVER rename symbols with find-and-replace — use `rename` which understands the call graph.
- NEVER commit changes without running `detect_changes()` to check affected scope.

## Resources

| Resource | Use for |
|----------|---------|
| `gitnexus://repo/AutoResearch-Stock/context` | Codebase overview, check index freshness |
| `gitnexus://repo/AutoResearch-Stock/clusters` | All functional areas |
| `gitnexus://repo/AutoResearch-Stock/processes` | All execution flows |
| `gitnexus://repo/AutoResearch-Stock/process/{name}` | Step-by-step execution trace |

## CLI

| Task | Read this skill file |
|------|---------------------|
| Understand architecture / "How does X work?" | `.claude/skills/gitnexus/gitnexus-exploring/SKILL.md` |
| Blast radius / "What breaks if I change X?" | `.claude/skills/gitnexus/gitnexus-impact-analysis/SKILL.md` |
| Trace bugs / "Why is X failing?" | `.claude/skills/gitnexus/gitnexus-debugging/SKILL.md` |
| Rename / extract / split / refactor | `.claude/skills/gitnexus/gitnexus-refactoring/SKILL.md` |
| Tools, resources, schema reference | `.claude/skills/gitnexus/gitnexus-guide/SKILL.md` |
| Index, status, clean, wiki CLI commands | `.claude/skills/gitnexus/gitnexus-cli/SKILL.md` |

<!-- gitnexus:end -->
