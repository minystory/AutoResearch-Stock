# Orchestra-FI-Stock

> **규칙 파일 (.opencode/rules.md)**: 이 프로젝트의 모든 AI 에이전트 행동 규칙은 `.opencode/rules.md`에 통합되어 있습니다.
>
> 신규 프로젝트 생성 시 이 템플릿에서 복사하여 사용하십시오.
> `Orchestra-FI-Stock`과 같은 플레이스홀더를 실제 프로젝트 정보로 교체하세요.

---

## ⚡ Phase 0: Auto-Initialization Trigger

이 프로젝트가 **템플릿에서 막 복사된 상태**라면, 아래 조건이 감지됩니다:

**감지 조건**: `README.md` 파일에 `Orchestra-FI-Stock` 문자열이 존재하는가?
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

## Tech Stack

- Python 3.13+, FastAPI, SQLAlchemy 2.0, PostgreSQL 16
- Ruff (lint/format), mypy (type check), pytest (test)
- Docker Compose (deployment), Prometheus + Grafana (monitoring)

## Commands

| Task | Command |
|------|---------|
| Run tests | `python -m pytest tests/ -x -q` |
| Lint check | `python -m ruff check src/` |
| Format | `python -m ruff format src/` |
| Type check | `python -m mypy src/ --ignore-missing-imports` |
| Run all checks | `python -m pytest tests/ -x -q && python -m ruff check src/ && python -m mypy src/ --ignore-missing-imports` |

## Conventions

- Python 3.11+ type annotations required (`from __future__ import annotations`)
- Line length: 100
- `structlog` for logging, never `print()`
- SQLAlchemy 2.0 style queries (no legacy `Query` API)
- Commit messages follow Conventional Commits (`feat:`, `fix:`, `chore:`, etc.)

<!-- gitnexus:start -->
# GitNexus — Code Intelligence

This project is indexed by GitNexus as **Orchestra-FI-Stock** (967 symbols, 1128 relationships, 9 execution flows). Use the GitNexus MCP tools to understand code, assess impact, and navigate safely.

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
| `gitnexus://repo/Orchestra-FI-Stock/context` | Codebase overview, check index freshness |
| `gitnexus://repo/Orchestra-FI-Stock/clusters` | All functional areas |
| `gitnexus://repo/Orchestra-FI-Stock/processes` | All execution flows |
| `gitnexus://repo/Orchestra-FI-Stock/process/{name}` | Step-by-step execution trace |

## CLI

| Task | Read this skill file |
|------|---------------------|
| Understand architecture / "How does X work?" | `agent_knowledge/shared/skills/gitnexus/gitnexus-exploring/SKILL.md` |
| Blast radius / "What breaks if I change X?" | `agent_knowledge/shared/skills/gitnexus/gitnexus-impact-analysis/SKILL.md` |
| Trace bugs / "Why is X failing?" | `agent_knowledge/shared/skills/gitnexus/gitnexus-debugging/SKILL.md` |
| Rename / extract / split / refactor | `agent_knowledge/shared/skills/gitnexus/gitnexus-refactoring/SKILL.md` |
| Tools, resources, schema reference | `agent_knowledge/shared/skills/gitnexus/gitnexus-guide/SKILL.md` |
| Index, status, clean, wiki CLI commands | `agent_knowledge/shared/skills/gitnexus/gitnexus-cli/SKILL.md` |

<!-- gitnexus:end -->
