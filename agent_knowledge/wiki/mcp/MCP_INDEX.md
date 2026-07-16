# MCP (Model Context Protocol) Reference

> 이 문서는 Orchestra-FI-Stock 프로젝트에서 사용 가능한 모든 MCP 서버와 도구를 정리합니다.
> AI 에이전트는 작업 시작 전 이 문서를 참고하여 사용 가능한 도구를 파악하십시오.

---

## MCP란?

MCP(Model Context Protocol)는 AI 에이전트가 외부 도구, 데이터 소스, API에
표준화된 방식으로 접근할 수 있게 해주는 프로토콜입니다.
OpenCode, Claude Code 등 MCP 클라이언트에서 실행됩니다.

## MCP 설정 위치

- **글로벌 (모든 프로젝트 공용)**: `~/.config/opencode/opencode.json`
- **프로젝트별**: `.opencode/opencode.json`

<!-- MCP-AUTO-DISCOVERED:START -->
### 1. gitnexus (project)


- **설정**: project (`.opencode/opencode.json`)
- **명령어**: `gitnexus.cmd mcp`
- **기능**: 코드 인텔리전스 — 심볼 검색, 호출 그래프 탐색, 영향도 분석, 실행 흐름 추적
- **스킬 파일 위치**: `agent_knowledge/shared/skills/gitnexus/`

#### 제공 도구

| 도구 | 설명 |
|------|------|
| `gitnexus_impact` | 특정 심볼 변경 시 영향받는 코드(호출자/피호출자) 분석 |
| `gitnexus_context` | 심볼의 360도 뷰: 호출자, 피호출자, 실행 흐름 |
| `gitnexus_query` | 개념 기반 실행 흐름 검색 |
| `gitnexus_rename` | 호출 그래프를 고려한 안전한 심볼 이름 변경 |
| `gitnexus_detect_changes` | 변경사항이 예상 범위 내에 있는지 검증 |

#### 제공 리소스

| 리소스 URI | 내용 |
|-----------|------|
| `gitnexus://repo/{name}/context` | 코드베이스 개요, 인덱스 신선도 확인 |
| `gitnexus://repo/{name}/clusters` | 기능 영역(클러스터) 목록 |
| `gitnexus://repo/{name}/process/{name}` | 실행 흐름 추적 |

#### 사용 상황

- ✅ 새 프로젝트 코드 탐색 시 (`gitnexus://repo/.../context`)
- ✅ 특정 기능의 실행 흐름 이해 시 (`process` 리소스)
- ✅ 함수/클래스 변경 전 영향도 분석 시 (`gitnexus_impact`)
- ✅ 버그 추적 시 (`gitnexus_context` + `process`)
- ✅ 리팩토링 시 (`gitnexus_rename`)
- ❌ 단순 파일 읽기/수정 (LSP 도구 사용)

---

### 2. filesystem (project)

- **상태**: ⚠️ 자동 등록됨 (세부 내용 확인 필요)
- **설정**: project (`.opencode/opencode.json`)
- **명령어**: `npx -y @modelcontextprotocol/server-filesystem D:\Agent Project\Orchestra-FI-Stock`
- **기능**: ⚠️ 자동 등록됨 — 내용 입력 필요

#### 제공 도구
| 도구 | 설명 |
|------|------|
| ⚠️ 자동 감지 불가 | `opencode.json`은 MCP 명령어만 포함 |

#### 사용 상황
- ⚠️ LLM이 추론하여 채우거나 직접 입력

---

### 3. knowledge (global)

- **상태**: ⚠️ 자동 등록됨 (세부 내용 확인 필요)
- **설정**: global (`~/.config/opencode/opencode.json`)
- **명령어**: ``
- **기능**: ⚠️ 자동 등록됨 — 내용 입력 필요

#### 제공 도구
| 도구 | 설명 |
|------|------|
| ⚠️ 자동 감지 불가 | `opencode.json`은 MCP 명령어만 포함 |

#### 사용 상황
- ⚠️ LLM이 추론하여 채우거나 직접 입력

---

### 4. playwright (project)

- **상태**: ⚠️ 자동 등록됨 (세부 내용 확인 필요)
- **설정**: project (`.opencode/opencode.json`)
- **명령어**: `npx @playwright/mcp@latest`
- **기능**: ⚠️ 자동 등록됨 — 내용 입력 필요

#### 제공 도구
| 도구 | 설명 |
|------|------|
| ⚠️ 자동 감지 불가 | `opencode.json`은 MCP 명령어만 포함 |

#### 사용 상황
- ⚠️ LLM이 추론하여 채우거나 직접 입력

---

### 5. sequential-thinking (project)

- **상태**: ⚠️ 자동 등록됨 (세부 내용 확인 필요)
- **설정**: project (`.opencode/opencode.json`)
- **명령어**: `C:\Users\jismm\AppData\Local\Python\bin\python.exe -m mcp_sequential_thinking.server`
- **기능**: ⚠️ 자동 등록됨 — 내용 입력 필요

#### 제공 도구
| 도구 | 설명 |
|------|------|
| ⚠️ 자동 감지 불가 | `opencode.json`은 MCP 명령어만 포함 |

#### 사용 상황
- ⚠️ LLM이 추론하여 채우거나 직접 입력

---
<!-- MCP-AUTO-DISCOVERED:END -->

## Built-in Tools (OpenCode 내장)

### 2. Codegraph (OpenCode 내장)

- **설정**: OpenCode에 내장 (별도 설정 불필요, `.codegraph/` 디렉토리 존재 시 자동 인덱싱)
- **기능**: 코드베이스 구조 분석 및 인덱싱 — 심볼 검색, 호출 그래프, 영향도 분석

#### 제공 도구

| 도구 | 설명 |
|------|------|
| `codegraph_search` | 코드베이스 시맨틱 검색 |

#### 사용 상황

- ✅ 프로젝트 인덱싱 후 심볼/호출 관계 탐색
- ✅ 코드베이스 구조 파악
- ❌ 인덱스 없으면 사용 불가 (`.codegraph/` 디렉토리 필요)

---

### 3. Context7 (OpenCode 내장)

- **설정**: OpenCode에 내장 (별도 설정 불필요)
- **기능**: 외부 라이브러리/프레임워크의 공식 문서 및 코드 예제 검색

#### 제공 도구

| 도구 | 설명 |
|------|------|
| `context7_resolve-library-id` | 라이브러리명을 Context7 ID로 변환 |
| `context7_query-docs` | 문서 및 코드 예제 쿼리 |

#### 사용 상황

- ✅ 익숙하지 않은 라이브러리(예: FastAPI, SQLAlchemy) 문서 검색
- ✅ 특정 API의 최신 사용법 확인
- ✅ 버전별 변경 사항 확인
- ❌ 간단한 문법 확인 (공식 문서 직접 참조)

---

### 4. GitHub Code Search (OpenCode 내장)

- **설정**: OpenCode에 내장 (별도 설정 불필요)
- **기능**: 100만 개 이상의 공개 GitHub 저장소에서 실제 코드 예제 검색

#### 제공 도구

| 도구 | 설명 |
|------|------|
| `grep_app_searchGitHub` | 공개 GitHub 저장소 코드 검색 (언어/저장소/경로 필터 가능) |

#### 사용 상황

- ✅ 특정 라이브러리 패턴의 실제 사용 예제 검색
- ✅ 베스트 프랙티스 코드 예제 확인
- ✅ 특정 오류 패턴 검색
- ❌ 일반 웹 검색 (websearch 사용)

---

### 5. Web Search / Web Fetch (OpenCode 내장)

- **설정**: OpenCode에 내장 (별도 설정 불필요)
- **기능**: 웹 검색 및 웹 페이지 콘텐츠 가져오기

#### 제공 도구

| 도구 | 설명 |
|------|------|
| `websearch` | 실시간 웹 검색 (Exa 검색 엔진) |
| `webfetch` | URL 콘텐츠 가져오기 (마크다운/텍스트/HTML 변환) |

#### 사용 상황

- ✅ 최신 뉴스, 트렌드 확인
- ✅ API 공식 문서 직접 확인
- ✅ 기술 블로그, 포럼 검색
- ✅ 라이브러리 이슈, 토론 확인
- ❌ 코드 내부 탐색 (GitNexus 사용)

---

### 6. AST 도구 (OpenCode 내장)

- **설정**: OpenCode에 내장 (별도 설정 불필요)
- **기능**: AST(Abstract Syntax Tree) 기반 코드 패턴 매칭 및 변환
- **지원 언어**: 25개 언어 (Python, TypeScript, JavaScript, Go, Rust, Java 등)

#### 제공 도구

| 도구 | 설명 |
|------|------|
| `ast_grep_search` | AST 패턴 검색 (메타변수 `$VAR`, `$$$` 지원) |
| `ast_grep_replace` | AST 기반 코드 변환 (패턴 + rewrite 조합) |

#### 사용 상황

- ✅ 복잡한 코드 패턴 검색 (단순 grep으로 찾기 어려운 구조)
- ✅ 일괄 리팩토링 (특정 패턴 전체 변환)
- ✅ 코드 스타일 일관성 검사
- ❌ 단순 문자열 검색 (grep 도구 사용)

---

### 7. LSP 도구 (OpenCode 내장)

- **설정**: OpenCode에 내장 (별도 설정 불필요)
- **기능**: Language Server Protocol 기반 코드 분석

#### 제공 도구

| 도구 | 설명 |
|------|------|
| `lsp_diagnostics` | 파일/디렉토리의 오류, 경고, 힌트 확인 |
| `lsp_symbols` | 파일 심볼 목록 (document/workspace 범위) |
| `lsp_find_references` | 심볼의 모든 참조 검색 |
| `lsp_goto_definition` | 심볼 정의 위치로 이동 |
| `lsp_rename` | 심볼 이름 변경 (워크스페이스 전체) |
| `lsp_prepare_rename` | 이름 변경 가능 여부 확인 |

#### 사용 상황

- ✅ 타입 오류, 린트 오류 확인
- ✅ 심볼 정의로 이동
- ✅ 심볼 참조 검색 (파일/워크스페이스 전체)
- ✅ 심볼 이름 변경
- ❌ 개념 기반 검색 (GitNexus `gitnexus_query` 사용)

---

### 8. Playwright (로컬 MCP)

- **설정**: `.opencode/opencode.json`에 등록 (`npx @playwright/mcp@latest`로 자동 설치)
- **기능**: 브라우저 자동화 — 웹 페이지 네비게이션, 클릭, 스크린샷, 폼 입력, JavaScript 실행

#### 제공 도구

| 도구 | 설명 |
|------|------|
| `browser_navigate` | URL로 이동 |
| `browser_snapshot` | 페이지 접근성 스냅샷 (시각적 분석보다 정확) |
| `browser_click` | 요소 클릭 |
| `browser_type` | 텍스트 입력 |
| `browser_fill_form` | 여러 폼 필드 일괄 입력 |
| `browser_take_screenshot` | 페이지 스크린샷 |
| `browser_evaluate` | JavaScript 실행 |
| `browser_tabs` | 탭 관리 (목록/생성/닫기/선택) |
| `browser_network_requests` | 네트워크 요청 목록 |
| `browser_console_messages` | 콘솔 메시지 확인 |
| `browser_wait_for` | 텍스트 출현/소멸 또는 시간 대기 |

#### 사용 상황

- ✅ 웹 페이지 UI 확인 및 디버깅
- ✅ 로그인 필요 페이지 자동화
- ✅ E2E 테스트 실행
- ✅ 웹 스크래핑 (JavaScript 렌더링 필요 시)
- ❌ 단순 HTML 가져오기 (`webfetch` 사용)

---

### 9. Sequential Thinking (로컬 MCP)

- **설정**: `.opencode/opencode.json`에 등록, `tools/mcp-sequential-thinking/`에 설치 필요
- **설치**: `git clone https://github.com/arben-adm/mcp-sequential-thinking tools/mcp-sequential-thinking && cd tools/mcp-sequential-thinking && uv pip install -e .`
- **기능**: 구조적 사고 — 복잡한 문제를 단계별로 분해하고 사고 과정을 추적/관리

#### 제공 도구

| 도구 | 설명 |
|------|------|
| `sequential_thinking` | 단계적 사고 실행 — 문제 분석, 가설 생성, 검증 단계 추적 |

#### 사용 상황

- ✅ 복잡한 문제를 구조적으로 분해할 때
- ✅ 다단계 추론이 필요한 아키텍처 설계
- ✅ 디버깅 시 체계적 가설 검증
- ❌ 단순 질문/응답 (일반 채팅으로 충분)

---

## 도구 선택 가이드

| 작업 유형 | 추천 도구 |
|:---------|:---------|
| 코드베이스 구조 분석 | Codegraph (`codegraph_search`) |
| 코드 구조/실행 흐름 이해 | GitNexus (`gitnexus_context`, `gitnexus_query`) |
| 변경 전 영향도 분석 | GitNexus (`gitnexus_impact`) |
| 타입/린트 오류 확인 | LSP (`lsp_diagnostics`) |
| 심볼 참조/이동 | LSP (`lsp_find_references`, `lsp_goto_definition`) |
| 일괄 리팩토링 | AST (`ast_grep_search` + `ast_grep_replace`) |
| 라이브러리 문서 확인 | Context7 (`context7_query-docs`) |
| 실제 코드 예제 확인 | GitHub Code Search (`grep_app_searchGitHub`) |
| 외부 정보/뉴스 확인 | Web Search (`websearch`, `webfetch`) |
| 브라우저 자동화 / E2E 테스트 | Playwright (`browser_navigate`, `browser_snapshot`, `browser_click`) |
| 복잡한 문제 구조적 분석 | Sequential Thinking (`sequential_thinking`) |
| 파일 내용 검색 | grep (OpenCode 기본) |
