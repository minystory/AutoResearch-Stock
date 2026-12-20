# WIKI INDEX (LLM Knowledge Base)

## 1. Purpose
이 문서는 AutoResearchStock 프로젝트에 참여하는 모든 AI 에이전트(Claude, OpenCode 등)가 가장 먼저 읽어야 하는 **지식 라우팅 맵(Routing Map)**입니다.
불필요한 컨텍스트 로딩을 방지하기 위해, 현재 수행 중인 태스크와 관련된 문서만 선택적으로 읽으세요 (Lazy Loading).

## 2. Directory Map

### Domain Knowledge (`wiki/domain/`)
비즈니스 로직, 도메인 규칙, API 제약사항 등
- (프로젝트별 도메인 문서를 여기에 추가)

### Architecture (`wiki/architecture/`)
시스템 아키텍처, 데이터 흐름, 상태 전이도 등
- (프로젝트별 아키텍처 문서를 여기에 추가)

### Meta (`wiki/meta/`)
Wiki 유지보수 규칙 및 프로토콜
- [update_protocol.md](./wiki/meta/update_protocol.md) : Wiki 업데이트 규칙

### Rules (`shared/rules/`)
AI 에이전트 행동 규칙 — **모든 에이전트가 반드시 숙지**
- [ROUTING.md](./shared/rules/ROUTING.md) : 규칙 작성 위치 결정 트리
- [common-ai-rules.md](./shared/rules/common-ai-rules.md) : 응답 언어, 시간 표기, 협업 원칙, GitNexus 규칙, 작업 기록 의무
- [coding-standards.md](./shared/rules/coding-standards.md) : 코드 품질, 금지 행동, 설정 파라미터, 커밋 메시지
- [documentation.md](./shared/rules/documentation.md) : DEVLOG 서식, ADR 기준, Wiki·MCP 유지보수
- [session-termination.md](./shared/rules/session-termination.md) : 세션 종료 프로토콜

### Shared Knowledge (`shared/`)
프로젝트 간 공유 지식 — 템플릿, 개념, 모범 사례 참조
- [ai_infrastructure/index.md](./shared/ai_infrastructure/index.md) : AI 인프라 관련 공유 지식
- [dev_tooling/index.md](./shared/dev_tooling/index.md) : 개발 도구 설정 및 모범 사례
- [troubleshooting/INDEX.md](./shared/troubleshooting/INDEX.md) : 문제 해결 지식 인덱스 (에러 발생 시 최우선 검색)
- [templates/index.md](./shared/templates/index.md) : 재사용 가능한 문서 템플릿 (ADR, Wiki 등)
- [meta/index.md](./shared/meta/index.md) : Shared Knowledge 유지보수 규칙

### Raw Sources (`raw/`)
원본 문서 저장소 (불변, LLM 읽기전용)
- [index.md](./raw/index.md) : raw/ 디렉토리 개요 및 규칙

### Log
- [log.md](./log.md) : Wiki 작업 이력 (append-only)

### Runbooks (`wiki/runbooks/`)
알려진 문제 해결 가이드 및 점검 절차
- [opencode_troubleshooting.md](./wiki/runbooks/opencode_troubleshooting.md) : OpenCode 실행 오류 문제 해결 가이드

### MCP (`wiki/mcp/`)
MCP(Model Context Protocol) 서버 및 도구 레퍼런스
- [MCP_INDEX.md](./wiki/mcp/MCP_INDEX.md) : MCP 서버/도구 목록 및 사용 가이드

---

## 3. How to use this Wiki
1. 에이전트는 태스크를 부여받으면 이 WIKI_INDEX.md를 가장 먼저 읽습니다.
2. 현재 태스크 해결에 필요한 카테고리를 찾습니다.
3. 해당 문서의 절대 경로를 사용하여 Read 도구로 상세 내용을 읽습니다.
4. 문서 내에 명시된 GitNexus 쿼리(gitnexus_query)를 활용해 코드 의존성을 파악합니다.

## 4. Load Trigger Keywords (Lazy Loading Guide)
태스크 분석 시 다음 키워드가 포함되어 있으면 관련 문서를 로드하십시오.

| 키워드/패턴 | 로드할 문서 |
|:-----------|:-----------|
| `Orchestra-FI-Stock` (미치환 플레이스홀더 감지) | `README.md` §Auto-Initialization Trigger |
| `세션 종료`, `세션종료` | `.opencode/rules.md` §11 (Session Termination Protocol) |
| `ADR`, `아키텍처 결정` | `docs/decisions/ADR-NNN.md` |
| `DEVLOG`, `작업 기록` | `DEVLOG.md` |
| `런북`, `장애 대응`, `runbook` | `wiki/runbooks/` 관련 문서 |
| `OpenCode`, `opencode`, `4 of 5 requests failed`, `Unexpected server error`, `ConfigInvalidError`, `unrecognized_key` | `wiki/runbooks/opencode_troubleshooting.md` |
| `에러`, `error`, `장애`, `fail` (최초 발생 시) | `shared/troubleshooting/INDEX.md` (우선 검색) |
| `응답 언어`, `한국어 규칙`, `언어` | `shared/rules/common-ai-rules.md` §1 |
| `시간 표기`, `KST`, `Asia/Seoul` | `shared/rules/common-ai-rules.md` §2 |
| `협업`, `위임`, `todo` | `shared/rules/common-ai-rules.md` §3 |
| `GitNexus`, `gitnexus_impact`, `gitnexus_query`, `gitnexus_rename` | `shared/rules/common-ai-rules.md` §4, `wiki/mcp/MCP_INDEX.md` |
| `DEVLOG`, `작업 기록` | `shared/rules/documentation.md` §1 |
| `ADR`, `아키텍처 결정` | `shared/rules/documentation.md` §2, `docs/decisions/` |
| `세션 종료`, `세션종료` | `shared/rules/session-termination.md` |
| `코드 품질`, `lint`, `ruff`, `mypy`, `pytest`, `타입 힌트` | `shared/rules/coding-standards.md` |
| `커밋 메시지`, `conventional commit` | `shared/rules/coding-standards.md` |
| `데이터 수집`, `OpenDART 호출`, `KIS 호출`, `rate limit`, `쿼터`, `KisCallGate` | `docs/research/data-collection-rule-20261220.md`, `docs/decisions/ADR-038.md` |
| `신규 가설`, `가설 생성`, `CCI9 + 추가`, `ADR-039`, `H-026` | `docs/research/hypothesis-generation-rule-20261220.md`, `docs/decisions/ADR-039.md` |

## 5. Troubleshooting Protocol (에러 발생 시 AI 행동 규칙)

AI 에이전트가 **처음 보는 에러/장애**를 만났을 때 아래 프로토콜을 **반드시** 따라야 합니다.
이 프로토콜을 위반할 경우 중복 분석으로 인한 토큰 낭비가 발생합니다.

```
[에러/장애 발생]
    │
    ▼
① shared/troubleshooting/INDEX.md 검색
   └─ 증상 키워드로 매칭 (에러 메시지, 스택 트레이스 일부)
    │
    ├─ 매칭 있음 → 기존 해결 절차 수행 → 검증 → 종료 (분석 생략)
    │
    └─ 매칭 없음 (최초 발견)
         │
         ▼
    ② 직접 원인 분석
         │
         ▼
    ③ 해결
         │
         ▼
    ④ 문서화 (의무):
       a. shared/troubleshooting/{category}/{id}.md 생성 (템플릿 사용)
       b. shared/troubleshooting/INDEX.md에 등록
       c. WIKI_INDEX.md §4에 Trigger Keyword 추가
       d. Template 프로젝트에도 동일 문서 추가
         │
         ▼
    ⑤ "해결 완료" 보고
```

### 예외
- 단순 오타/구문 오류 등 trivial한 문제는 INDEX.md 등록 생략 가능
- 단, 동일 문제가 2회 이상 반복되면 반드시 등록
| `MCP`, `도구`, `tool`, `어떤 MCP`, `어떤 도구` | `wiki/mcp/MCP_INDEX.md` |
| `gitnexus_impact`, `gitnexus_context`, `gitnexus_query`, `gitnexus_rename` | `wiki/mcp/MCP_INDEX.md` §GitNexus |
| `context7_query-docs`, `context7_resolve-library-id` | `wiki/mcp/MCP_INDEX.md` §Context7 |
| `ast_grep_search`, `ast_grep_replace` | `wiki/mcp/MCP_INDEX.md` §AST |
| `lsp_diagnostics`, `lsp_find_references`, `lsp_goto_definition` | `wiki/mcp/MCP_INDEX.md` §LSP |
| `websearch`, `webfetch` | `wiki/mcp/MCP_INDEX.md` §Web Search |
